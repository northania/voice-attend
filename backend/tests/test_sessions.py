import unittest
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

import httpx

from app.admin import require_admin
from app.config import Settings
from app.main import create_app
from app.sessions import Session, parse_creation

BASE = "http://127.0.0.1:8000"
FRONTEND = "http://127.0.0.1:5173"
PUBLIC = "/api/v1/sessions"
ADMIN = "/api/v1/admin/sessions"
PAYLOAD = {
    "meeting_number": 1,
    "session_date": "2090-02-24",
    "start_time": "00:05",
    "end_time": "01:20",
}


class SessionTimeTests(unittest.TestCase):
    def test_wib_conversion_and_inclusive_start_exclusive_end(self):
        meeting, day, start, end = parse_creation(PAYLOAD)
        self.assertEqual((meeting, day), (1, date(2090, 2, 24)))
        self.assertEqual(start.astimezone(UTC), datetime(2090, 2, 23, 17, 5, tzinfo=UTC))
        self.assertEqual(end.astimezone(UTC), datetime(2090, 2, 23, 18, 20, tzinfo=UTC))

        session = Session(uuid4(), meeting, day, start, end, None)
        tick = timedelta(microseconds=1)
        self.assertEqual(session.status(start - tick), "scheduled")
        self.assertEqual(session.status(start), "active")
        self.assertEqual(session.status(end - tick), "active")
        self.assertEqual(session.status(end), "closed")
        self.assertEqual(session.status(end + tick), "closed")

        manual = session._replace(closed_at=start + tick)
        self.assertEqual(manual.status(start + tick), "closed")
        self.assertEqual(manual.status(start), "closed")
        self.assertEqual(manual.effective_end, start + tick)


class SessionRequestTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        settings = Settings((FRONTEND,), None, None, None, "fixture-code")
        with patch.object(Settings, "load", return_value=settings):
            self.app = create_app()
        self.app.state.database = None
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url=BASE)
        self.addAsyncCleanup(self.client.aclose)
        self.headers = {"Origin": BASE, "Idempotency-Key": str(uuid4())}

    def allow_admin(self):
        self.app.dependency_overrides[require_admin] = lambda: (uuid4(), datetime.now(UTC))

    def assert_error(self, response, status, code):
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.json()["error"]["error_code"], code)
        self.assertEqual(response.headers["cache-control"], "no-store")

    async def test_mutations_require_admin_and_origin_before_reserving(self):
        for path, payload in ((ADMIN, PAYLOAD), (f"{ADMIN}/{uuid4()}/close", {})):
            response = await self.client.post(path, headers=self.headers, json=payload)
            self.assert_error(response, 401, "ADMIN_ACCESS_REQUIRED")

        self.allow_admin()
        for headers in ({}, {"Origin": "null"}, {"Origin": "https://other.example"}):
            response = await self.client.post(ADMIN, headers=headers, json=PAYLOAD)
            self.assert_error(response, 403, "ORIGIN_FORBIDDEN")

        response = await self.client.options(
            ADMIN,
            headers={
                "Origin": FRONTEND, "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type,idempotency-key",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["access-control-allow-origin"], FRONTEND)
        self.assertIn("Idempotency-Key", response.headers["access-control-allow-headers"])

    async def test_create_payload_validation_does_not_use_database(self):
        self.allow_admin()
        for field, value in (
            ("meeting_number", True), ("meeting_number", 0), ("meeting_number", "2"),
            ("meeting_number", 2**31), ("session_date", "2090-02-29"),
            ("session_date", "2090-2-24"), ("start_time", "0:05"), ("start_time", "24:00"),
            ("end_time", "00:05"), ("end_time", "00:04"),
        ):
            with self.subTest(field=field, value=value):
                response = await self.client.post(ADMIN, headers=self.headers, json=PAYLOAD | {field: value})
                self.assert_error(response, 422, "VALIDATION_ERROR")
                self.assertEqual(response.json()["error"]["details"], {"field": field})

        response = await self.client.post(ADMIN, headers=self.headers, content=b"{}")
        self.assert_error(response, 415, "UNSUPPORTED_CONTENT_TYPE")
        response = await self.client.post(
            ADMIN, headers=self.headers | {"Content-Type": "application/json"}, content=b"{",
        )
        self.assert_error(response, 400, "INVALID_REQUEST")

    async def test_keys_and_database_unavailability(self):
        self.allow_admin()
        for headers, error in (
            ({"Origin": BASE}, "IDEMPOTENCY_KEY_REQUIRED"),
            (self.headers | {"Idempotency-Key": "invalid"}, "IDEMPOTENCY_KEY_INVALID"),
        ):
            response = await self.client.post(ADMIN, headers=headers, json=PAYLOAD)
            self.assert_error(response, 400, error)
        for path, payload in ((ADMIN, PAYLOAD), (f"{ADMIN}/{uuid4()}/close", {})):
            response = await self.client.post(path, headers=self.headers, json=payload)
            self.assert_error(response, 503, "SERVICE_UNAVAILABLE")

    async def test_read_validation_and_unavailable_database(self):
        for query in ("status=upcoming", "limit=0", "limit=101", "offset=-1", "offset=1.5"):
            response = await self.client.get(f"{PUBLIC}?{query}")
            self.assert_error(response, 422, "VALIDATION_ERROR")
        self.assert_error(await self.client.get(f"{PUBLIC}/bad"), 422, "VALIDATION_ERROR")
        self.assert_error(await self.client.get(PUBLIC), 503, "SERVICE_UNAVAILABLE")
