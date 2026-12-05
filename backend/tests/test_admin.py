import hashlib
import json
import unittest
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import httpx
import psycopg

from app.config import Settings
from app.main import create_app

PATH = "/api/v1/admin/access"
LOCAL = "http://127.0.0.1:8000"
FRONTEND = "http://127.0.0.1:5173"
HTTPS = "https://voiceattend.example"
CODE = "kode-fiktif-ü"
EXPIRES = datetime(2099, 12, 4, 8, tzinfo=UTC)


class AdminTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        with patch.object(Settings, "load", return_value=Settings((FRONTEND,), None, None, None, CODE)):
            self.app = create_app()
        self.connection = AsyncMock()
        self.connection.execute.return_value = self.cursor = AsyncMock()
        self.cursor.fetchone.return_value = None
        self.pool = MagicMock()
        self.pool.connection.return_value.__aenter__.return_value = self.connection
        self.app.state.database = self.pool
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url=LOCAL, headers={"Origin": LOCAL},
        )
        self.addAsyncCleanup(self.client.aclose)

    def assert_error(self, response, status, error_code):
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.json()["error"]["error_code"], error_code)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertNotIn("set-cookie", response.headers)

    async def test_validates_body_without_echoing_input(self):
        for code in ("", " ", "x" * 129, 123, None, "\ud800"):
            with self.subTest(code=code):
                self.assert_error(
                    await self.client.post(
                        PATH, content=json.dumps({"code": code}), headers={"Content-Type": "application/json"},
                    ),
                    422, "VALIDATION_ERROR",
                )
        for content in (b'{"code":"fixture-payload"', b"[" * 4097):
            result = await self.client.post(PATH, content=content, headers={"Content-Type": "application/json"})
            self.assert_error(result, 400, "INVALID_REQUEST")
            self.assertNotIn("fixture-payload", result.text)
        self.assert_error(await self.client.post(PATH, data={"code": CODE}), 415, "UNSUPPORTED_CONTENT_TYPE")
        self.connection.execute.assert_not_awaited()

    async def test_wrong_code_rate_limit_expires(self):
        with patch("app.admin.monotonic", return_value=100) as now:
            for _ in range(5):
                self.assert_error(await self.client.post(PATH, json={"code": "wrong"}), 401, "INVALID_ADMIN_CODE")
            limited = await self.client.post(PATH, json={"code": CODE}, headers={"Origin": FRONTEND})
            self.assert_error(limited, 429, "TOO_MANY_ATTEMPTS")
            self.assertEqual(limited.headers["retry-after"], "60")
            self.assertIn("Retry-After", limited.headers["access-control-expose-headers"].split(", "))
            self.connection.execute.assert_not_awaited()
            now.return_value = 160
            self.assert_error(await self.client.post(PATH, json={"code": "wrong"}), 401, "INVALID_ADMIN_CODE")

    async def test_without_admin_code(self):
        self.app.state.settings = Settings((), None, None, None, None)
        self.client.cookies.set("va_admin", "a" * 43)
        self.assert_error(await self.client.post(PATH, json={"code": CODE}), 503, "SERVICE_UNAVAILABLE")
        self.assert_error(await self.client.get(PATH), 401, "ADMIN_ACCESS_REQUIRED")
        self.connection.execute.assert_not_awaited()

    async def test_login_hashes_token_checks_access_and_reuses_session(self):
        session_id = uuid4()
        self.cursor.fetchone.side_effect = [(EXPIRES,), (session_id, EXPIRES), (session_id, EXPIRES)]
        login = await self.client.post(PATH, json={"code": CODE})
        self.assertEqual(login.status_code, 200)
        self.assertEqual(login.headers["cache-control"], "no-store")
        self.assertEqual(login.json(), {"data": {"active": True, "expires_at": "2099-12-04T08:00:00Z"}})
        cookie = login.headers["set-cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=strict", cookie)
        self.assertIn("Path=/api/v1/admin", cookie)
        self.assertNotIn("Secure", cookie)
        token = login.cookies["va_admin"]
        self.assertNotIn(token, login.text)
        self.assertNotIn(CODE, login.text)
        sql, params = self.connection.execute.await_args.args
        self.assertIn("interval '8 hours'", sql)
        self.assertEqual(params[1], hashlib.sha256(token.encode()).digest())

        check = await self.client.get(PATH)
        self.assertEqual(check.json(), login.json())
        retry = await self.client.post(PATH, json={"code": CODE})
        self.assertEqual(retry.json(), login.json())
        self.assertEqual(retry.cookies["va_admin"], token)
        self.assertEqual(retry.headers["set-cookie"], cookie)
        sql, _ = self.connection.execute.await_args.args
        self.assertIn("SELECT id, expires_at", sql)

    async def test_missing_invalid_and_expired_cookies(self):
        self.assert_error(await self.client.get(PATH), 401, "ADMIN_ACCESS_REQUIRED")
        self.client.cookies.set("va_admin", "invalid")
        self.assert_error(await self.client.get(PATH), 401, "ADMIN_ACCESS_REQUIRED")
        self.connection.execute.assert_not_awaited()
        self.client.cookies.set("va_admin", "a" * 43)
        self.assert_error(await self.client.get(PATH), 401, "ADMIN_ACCESS_REQUIRED")
        sql, _ = self.connection.execute.await_args.args
        self.assertIn("expires_at > statement_timestamp()", sql)
        self.assertIn("revoked_at IS NULL", sql)

    async def test_lock_revokes_and_clears_secure_cookie_then_rejects_replay(self):
        self.client.base_url = HTTPS
        self.client.headers["Origin"] = HTTPS
        self.cursor.fetchone.side_effect = [(EXPIRES,), (uuid4(),), None, None]
        login = await self.client.post(PATH, json={"code": CODE})
        self.assertIn("Secure", login.headers["set-cookie"])
        token = login.cookies["va_admin"]
        lock = await self.client.delete(PATH)
        self.assertEqual(lock.status_code, 204)
        self.assertEqual(lock.content, b"")
        self.assertEqual(lock.headers["cache-control"], "no-store")
        for attribute in ("Max-Age=0", "Secure", "HttpOnly", "SameSite=strict", "Path=/api/v1/admin"):
            self.assertIn(attribute, lock.headers["set-cookie"])
        self.assertNotIn("va_admin", self.client.cookies)
        sql, params = self.connection.execute.await_args.args
        self.assertIn("UPDATE voiceattend.admin_sessions", sql)
        self.assertEqual(params[0], hashlib.sha256(token.encode()).digest())
        replay = {"Cookie": f"va_admin={token}"}
        self.assert_error(await self.client.get(PATH, headers=replay), 401, "ADMIN_ACCESS_REQUIRED")
        self.assertEqual((await self.client.delete(PATH, headers=replay)).status_code, 204)
        self.assertEqual((await self.client.delete(PATH)).status_code, 204)
        self.assertEqual(self.connection.execute.await_count, 4)

    async def test_database_failure_fails_closed_and_preserves_cookie_for_lock_retry(self):
        self.connection.execute.side_effect = psycopg.OperationalError("private upstream error")
        result = await self.client.post(PATH, json={"code": CODE})
        self.assert_error(result, 503, "SERVICE_UNAVAILABLE")
        self.assertNotIn("private upstream error", result.text)
        self.client.cookies.set("va_admin", "a" * 43)
        self.assert_error(await self.client.get(PATH), 503, "SERVICE_UNAVAILABLE")
        self.assert_error(await self.client.delete(PATH), 503, "SERVICE_UNAVAILABLE")
        self.assertIn("va_admin", self.client.cookies)

    async def test_origin_checks_and_cors(self):
        self.client.headers.pop("Origin")
        for origin in (None, "null", "http://untrusted.example"):
            headers = {"Origin": origin} if origin is not None else {}
            self.assert_error(await self.client.post(PATH, json={"code": CODE}, headers=headers), 403, "ORIGIN_FORBIDDEN")
            self.assert_error(await self.client.delete(PATH, headers=headers), 403, "ORIGIN_FORBIDDEN")
        for method in ("POST", "DELETE"):
            headers = {"Origin": FRONTEND, "Access-Control-Request-Method": method,
                       "Access-Control-Request-Headers": "content-type"}
            preflight = await self.client.options(PATH, headers=headers)
            self.assertEqual(preflight.status_code, 200)
            self.assertEqual(preflight.headers["access-control-allow-origin"], FRONTEND)
            self.assertEqual(preflight.headers["access-control-allow-credentials"], "true")
            self.assertNotIn("access-control-allow-origin", (
                await self.client.options(PATH, headers=dict(headers, Origin="https://untrusted.example"))
            ).headers)
        self.assertEqual((await self.client.delete(PATH, headers={"Origin": FRONTEND})).status_code, 204)
        self.connection.execute.assert_not_awaited()
