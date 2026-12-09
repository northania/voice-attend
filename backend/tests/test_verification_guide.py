"""Run the documented client through the real ASGI admin routes."""

import asyncio
import json
from contextlib import asynccontextmanager, redirect_stdout
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx

from app.config import Settings
from app.main import create_app

GUIDE = Path(__file__).resolve().parents[2] / "docs" / "verification-testing.md"
ORIGIN = "http://127.0.0.1:8000"
CODE = "fixture-admin-code"
NIM = "0000000042"
NOW = "2026-12-04T12:00:30Z"
START = "2026-12-04T12:02:00Z"


@asynccontextmanager
async def session_connection(_request):
    yield None  # Only session persistence is mocked; route dependencies still run.


class VerificationGuideTests(TestCase):
    def run_guide(self, *, remove_origin=False):
        code = GUIDE.read_text(encoding="utf-8").split("```python\n", 1)[1].split("```", 1)[0]
        student_id, session_id, admin_id = (str(uuid4()) for _ in range(3))
        session = {"id": session_id, "starts_at": START, "status": "scheduled"}
        expires_at = datetime(2099, 12, 4, tzinfo=UTC)
        admin_sql = AsyncMock(side_effect=[(expires_at,), (admin_id, expires_at), (admin_id, expires_at), (admin_id,)])
        admin_responses = []
        verification_keys = []
        challenge_keys = []
        challenge_ids = []
        output = StringIO()

        async def run_operation(_db, scope, *_args):
            if scope == "admin:sessions:create":
                return 201, {"data": {"session": session}}
            self.assertEqual(scope, "admin:sessions:close")
            return 200, {"data": {"session": session | {"status": "closed"}}}

        async def call_admin(request, headers):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as asgi:
                return await asgi.request(
                    request.method, str(request.url), headers=headers, content=request.content,
                )

        def dispatch(request):
            path = request.url.path.removeprefix("/api/v1")
            self.assertEqual(request.url.netloc.decode(), "127.0.0.1:8000")
            if path.startswith("/admin/"):
                headers = httpx.Headers(request.headers)
                if remove_origin:
                    headers.pop("Origin", None)
                response = asyncio.run(call_admin(request, headers))
                admin_responses.append((request.method, path, response))
                return httpx.Response(response.status_code, headers=response.headers.raw, content=response.content)
            if path == "/students":
                self.assertNotIn(NIM, str(request.url))
                return httpx.Response(200, json={"data": {
                    "items": [{"id": student_id, "nim": NIM}], "next_offset": None,
                }})
            if path == "/sessions":
                return httpx.Response(200, json={"data": {"items": [], "next_offset": None, "server_now": NOW}})
            if path == f"/sessions/{session_id}":
                return httpx.Response(200, json={"data": {
                    "session": session | {"status": "active"}, "server_now": NOW,
                }})
            if path == f"/sessions/{session_id}/spoken-challenges":
                self.assertEqual(json.loads(request.content), {"student_id": student_id})
                cid = str(uuid4())
                challenge_keys.append(request.headers["Idempotency-Key"])
                challenge_ids.append(cid)
                return httpx.Response(201, json={"data": {
                    "challenge_id": cid, "code": "000111", "expires_at": NOW,
                }})
            self.assertEqual(path, f"/sessions/{session_id}/verifications")
            self.assertIn(student_id.encode(), request.content)
            self.assertIn(challenge_ids[-1].encode(), request.content)
            self.assertNotIn(b"000111", request.content)
            verification_keys.append(request.headers["Idempotency-Key"])
            return httpx.Response(200, json={"data": {
                "quality": {"accepted": True, "issues": []},
                "code_check": "matched", "model_result": "ULANGI", "attendance_state": "not_recorded",
            }})

        real_client = httpx.Client
        settings = Settings((), None, None, None, CODE)
        with patch.object(Settings, "load", return_value=settings):
            app = create_app()
            with TemporaryDirectory() as temp:
                clips = [Path(temp) / name for name in ("first.wav", "second.wav")]
                for clip in clips:
                    clip.write_bytes(b"synthetic fixture")

                def client_factory(**options):
                    return real_client(**options, transport=httpx.MockTransport(dispatch))

                with (
                    patch("httpx.Client", side_effect=client_factory),
                    patch("builtins.input", side_effect=[NIM, str(clips[0]), "YA", "sama", str(clips[1])]),
                    patch("time.sleep"),
                    patch("app.admin.session_query", admin_sql),
                    patch("app.sessions.session_connection", session_connection),
                    patch("app.sessions.run_operation", side_effect=run_operation),
                    redirect_stdout(output),
                ):
                    script = compile(code, str(GUIDE), "exec")
                    if remove_origin:
                        with self.assertRaises(httpx.HTTPStatusError) as error:
                            exec(script, {})
                        self.assertEqual(error.exception.response.status_code, 403)
                    else:
                        exec(script, {})

        if remove_origin:
            admin_sql.assert_not_awaited()
        else:
            self.assertEqual(admin_sql.await_count, 4)
            self.assertEqual(len(verification_keys), 3)
            self.assertEqual(verification_keys[0], verification_keys[1])
            self.assertNotEqual(verification_keys[1], verification_keys[2])
            self.assertEqual(len(set(challenge_keys)), 2)
            self.assertFalse(set(challenge_keys) & set(verification_keys))
            self.assertIn("Keputusan model ULANGI", output.getvalue())
            self.assertIn("Respons replay sama True", output.getvalue())
            cookie_value = admin_responses[0][2].cookies["va_admin"]
            self.assertNotIn(cookie_value, output.getvalue())
        for private in (CODE, NIM, student_id, *map(str, clips)):
            self.assertNotIn(private, output.getvalue())
        return admin_responses

    def test_documented_origin_passes_real_admin_checks(self):
        responses = self.run_guide()
        self.assertEqual(
            [(method, path.rsplit("/", 1)[-1], response.status_code) for method, path, response in responses],
            [("POST", "access", 200), ("POST", "sessions", 201), ("POST", "close", 200), ("DELETE", "access", 204)],
        )

    def test_missing_origin_is_rejected_before_admin_persistence(self):
        [(method, path, response)] = self.run_guide(remove_origin=True)
        self.assertEqual((method, path, response.status_code), ("POST", "/admin/access", 403))
        self.assertEqual(response.json()["error"]["error_code"], "ORIGIN_FORBIDDEN")
