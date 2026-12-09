"""Regression checks for the upload schema and cross-origin downloads."""

import unittest
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

import httpx

from app.admin import require_admin
from app.config import Settings
from app.main import create_app

ORIGIN = "http://127.0.0.1:5173"
API = "http://127.0.0.1:8000"
PREFIX = "/api/v1"


def create_test_app():
    with patch.object(Settings, "load", return_value=Settings((ORIGIN,), None, None, None, None)):
        return create_app()


class HandoffSchemaTests(unittest.TestCase):
    def test_multipart_and_retry_headers_are_discoverable(self):
        paths = create_test_app().openapi()["paths"]
        uploads = {
            "/audio/quality": ({"audio"}, set()),
            "/enrollments": ({"audio_1", "audio_2", "audio_3"}, {"name", "nim", "consent_accepted", "consent_version"}),
            "/sessions/{session_id}/verifications": ({"audio"}, {"student_id", "challenge_id"}),
        }
        for path, (files, fields) in uploads.items():
            with self.subTest(path=path):
                body = paths[PREFIX + path]["post"]["requestBody"]
                self.assertTrue(body["required"])
                schema = body["content"]["multipart/form-data"]["schema"]
                self.assertEqual(set(schema["required"]), files | fields)
                for field in files:
                    self.assertEqual(schema["properties"][field], {"type": "string", "format": "binary"})
                for field in fields:
                    self.assertEqual(schema["properties"][field]["type"], "string")

        for path in (
            "/enrollments", "/sessions/{session_id}/verifications", "/sessions/{session_id}/spoken-challenges",
            "/admin/sessions", "/admin/sessions/{session_id}/close",
            "/admin/sessions/{session_id}/report/{student_id}/corrections",
        ):
            with self.subTest(path=path):
                parameters = paths[PREFIX + path]["post"]["parameters"]
                key = next(parameter for parameter in parameters if parameter["name"] == "Idempotency-Key")
                self.assertEqual((key["in"], key["required"], key["schema"]["format"]), ("header", True, "uuid"))

    def test_non_json_success_media_types(self):
        paths = create_test_app().openapi()["paths"]
        for path, expected in (
            ("/events", "text/event-stream"), ("/admin/events", "text/event-stream"),
            ("/admin/sessions/{session_id}/report.csv", "text/csv"),
        ):
            with self.subTest(path=path):
                response = paths[PREFIX + path]["get"]["responses"]["200"]
                self.assertEqual(set(response["content"]), {expected})


class HandoffCorsTests(unittest.IsolatedAsyncioTestCase):
    async def test_csv_filename_is_exposed_to_the_allowed_origin(self):
        app = create_test_app()
        now = datetime.now(UTC)
        session_id = uuid4()

        async def active_admin():
            return uuid4(), now

        @asynccontextmanager
        async def snapshot(_request):
            yield object()

        app.dependency_overrides[require_admin] = active_admin
        with (
            patch("app.reports.report_snapshot", snapshot),
            patch("app.reports.session_snapshot", return_value=(object(), now)),
            patch("app.reports.report_rows", return_value=[]),
        ):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=API) as client:
                path = f"{PREFIX}/admin/sessions/{session_id}/report.csv"
                response = await client.get(path, headers={"Origin": ORIGIN})
                denied = await client.get(path, headers={"Origin": "https://different.example"})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "text/csv; charset=utf-8")
        self.assertEqual(response.headers["content-disposition"], f'attachment; filename="attendance-{session_id}.csv"')
        self.assertEqual(response.headers["access-control-allow-origin"], ORIGIN)
        self.assertEqual(response.headers["access-control-allow-credentials"], "true")
        self.assertIn("Content-Disposition", response.headers["access-control-expose-headers"].split(", "))
        self.assertNotIn("access-control-allow-origin", denied.headers)
