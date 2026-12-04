import codecs
import csv
import io
import unittest
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

import httpx

from app.config import Settings
from app.main import create_app
from app.reports import encode_report_csv
from app.reports_store import ReportRow

ORIGIN = "http://127.0.0.1:8000"
CODE = "fixture-admin"
EXPIRES = datetime(2099, 12, 4, tzinfo=UTC)


class ReportRequestTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        settings = Settings((), None, None, None, CODE)
        with patch.object(Settings, "load", return_value=settings):
            app = create_app()
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=ORIGIN,
        ))
        self.base = f"/api/v1/admin/sessions/{uuid4()}/report"
        self.detail = f"{self.base}/{uuid4()}"
        self.correction = f"{self.detail}/corrections"

    async def test_no_cookie_or_expired_session_has_no_report_access(self):
        requests = [("GET", self.base), ("GET", self.detail), ("GET", self.base + ".csv"), ("POST", self.correction)]
        for cookie in (None, "a" * 43):
            if cookie is not None:
                self.client.cookies.set("va_admin", cookie)
            with patch("app.admin.session_query", return_value=None) as find:
                for method, path in requests:
                    response = await self.client.request(method, path, headers={"Origin": ORIGIN})
                    self.assertEqual(response.status_code, 401)
                    self.assertEqual(response.json()["error"]["error_code"], "ADMIN_ACCESS_REQUIRED")
                    self.assertEqual(response.headers["Cache-Control"], "no-store")
                self.assertEqual(find.await_count, 0 if cookie is None else len(requests))

    async def test_mutation_origin_and_correction_field_validation(self):
        self.client.cookies.set("va_admin", "a" * 43)
        headers = {"Idempotency-Key": str(uuid4())}
        payload = {"status": "HADIR", "reason": "Alasan fixture"}
        with patch("app.admin.session_query", return_value=(uuid4(), EXPIRES)):
            for origin in ({}, {"Origin": "https://wrong.example"}):
                response = await self.client.post(self.correction, headers=headers | origin, json=payload)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json()["error"]["error_code"], "ORIGIN_FORBIDDEN")
            headers["Origin"] = ORIGIN
            for field, value in (("status", "BELUM_HADIR"), ("reason", "  "), ("reason", "x" * 501), ("reason", "NUL\0")):
                response = await self.client.post(self.correction, headers=headers, json=payload | {field: value})
                self.assertEqual(response.status_code, 422)
                self.assertEqual(response.json()["error"]["details"], {"field": field})
            no_key = await self.client.post(self.correction, headers={"Origin": ORIGIN}, json=payload)
            self.assertEqual(no_key.json()["error"]["error_code"], "IDEMPOTENCY_KEY_REQUIRED")
            for query in ("?limit=0", "?offset=-1", "?q=" + "x" * 61):
                self.assertEqual((await self.client.get(self.base + query)).status_code, 422)


class ReportCSVTests(unittest.TestCase):
    def test_round_trip_quoting_unicode_newlines_and_leading_zeroes(self):
        name = 'Ayu, "Éka"\nKelas'
        rows = [ReportRow(uuid4(), "0012345678", name, None, None, None)]
        rows.append(ReportRow(uuid4(), "0098765432", "B", "HADIR", datetime(2026, 12, 4, 8, tzinfo=UTC), "voice"))
        encoded = encode_report_csv(rows)
        self.assertTrue(encoded.startswith(codecs.BOM_UTF8))
        parsed = list(csv.reader(io.StringIO(encoded.decode("utf-8-sig"), newline="")))
        self.assertEqual(parsed, [
            ["nim", "nama", "status", "waktu_wib", "sumber"],
            ["0012345678", name, "BELUM_HADIR", "", ""],
            ["0098765432", "B", "HADIR", "2026-12-04T15:00:00+07:00", "voice"],
        ])

    def test_formula_prefixes_are_neutralized_in_csv_only(self):
        names = ["=1+1", "+1", "-1", "@SUM(1,1)", "\tname", "\nname", "\rname", " \ufeff＝1"]
        rows = [ReportRow(uuid4(), "0012345678", name, None, None, None) for name in names]
        parsed = list(csv.reader(io.StringIO(encode_report_csv(rows).decode("utf-8-sig"), newline="")))[1:]
        self.assertEqual([row[1] for row in parsed], ["'" + name for name in names])
        self.assertEqual([row.name for row in rows], names)
