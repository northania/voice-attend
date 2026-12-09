"""Report and correction transactions on a disposable PostgreSQL via loopback."""

import asyncio
import csv
import io
import os
import secrets
import unittest
from contextlib import redirect_stdout
from datetime import datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID, uuid4

import httpx
import psycopg
from psycopg.conninfo import make_conninfo

from app.admin import token_hash
from app.audio import AudioQuality
from app.challenges import ISSUE_SCOPE, issue
from app.config import Settings
from app.connections import database_status
from app.main import create_app
from app.operations import run_operation
from app.reports import CORRECTION_SCOPE
from app.reports_store import correct_attendance
from app.sessions import WIB
from app.verification_score import decide
from app.verification_store import VerificationStore, lock_attendance_pair, verification_unavailable
from test_reports import CODE, ORIGIN
from test_realtime import subscribe, wait_for_signal
from test_verification import FIXTURE_KEY

PORT = os.environ.get("VOICEATTEND_TEST_PG_PORT")


@unittest.skipUnless(PORT, "Disposable loopback PostgreSQL fixture not configured")
class ReportsPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        dsn = make_conninfo(
            host="localhost", hostaddr="127.0.0.1", port=int(PORT), dbname="postgres",
            user="voiceattend_app", password=os.environ["VOICEATTEND_TEST_PG_PASSWORD"],
            sslrootcert=os.environ["VOICEATTEND_TEST_PG_CA"],
        )
        with patch.object(Settings, "load", return_value=Settings((), dsn, None, None, CODE)):
            app = create_app()
        self.app = app
        await self.enterAsyncContext(app.router.lifespan_context(app))
        self.pool = app.state.database
        self.assertEqual(await database_status(self.pool), "ready")
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=ORIGIN, headers={"Origin": ORIGIN},
        ))
        self.assertEqual((await self.client.post("/api/v1/admin/access", json={"code": CODE})).status_code, 200)
        rows = await self.rows(
            """
            SELECT id, clock_timestamp() FROM voiceattend.admin_sessions
            WHERE token_hash = %s
            """,
            (token_hash(self.client.cookies["va_admin"]),),
        )
        self.admin_id, now = rows[0]
        self.now = now.astimezone(WIB)
        self.prefix = uuid4().hex[:8]

    async def rows(self, query, args=()):
        async with self.pool.connection() as db:
            return await (await db.execute(query, args)).fetchall()

    async def admit_verification(self, store, sid, student):
        async with self.pool.connection() as db:
            async def mutate(operation_id):
                return await issue(db, operation_id, sid, student, FIXTURE_KEY)

            status, body = await run_operation(db, ISSUE_SCOPE, uuid4(), {}, mutate, referenced=True)
        self.assertEqual(status, 201)
        reservation = await store.reserve(uuid4(), bytes(32))
        attempt = await store.admit(reservation, sid, student, UUID(body["data"]["challenge_id"]))
        return reservation, attempt

    async def seed_session(self, day, *, closed_at=None, starts=time.min, ends=time.max):
        sid = uuid4()
        start = datetime.combine(day, starts, WIB)
        end = datetime.combine(day, ends, WIB)
        async with self.pool.connection() as db:
            await db.execute(
                """
                INSERT INTO voiceattend.sessions (
                    id, meeting_number, session_date, starts_at, ends_at, created_at, closed_at, closed_by
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (sid, secrets.randbelow(2**30) + 1, day, start, end, start - timedelta(hours=1),
                 closed_at, self.admin_id if closed_at is not None else None),
            )
        return sid

    async def seed_student(self, label, at):
        sid, operation = uuid4(), uuid4()
        nim = f"{secrets.randbelow(10**9):010}"
        async with self.pool.connection() as db, db.transaction():
            await db.execute(
                """
                INSERT INTO voiceattend.api_operations
                    (id, scope, key, request_hash, state, fence, created_at, expires_at, cleanup_pending)
                VALUES (%s, 'fixture:reports', %s, %s, 'done', 1, %s, %s, false)
                """,
                (operation, uuid4(), bytes(32), at, at + timedelta(days=1)),
            )
            await db.execute(
                """
                INSERT INTO voiceattend.students (id, nim, name, registered_at, consent_at, consent_version, consent_text)
                VALUES (%s, %s, %s, %s, %s, 'demo-v1', 'Fixture consent')
                """,
                (sid, nim, f"{self.prefix} {label}", at, at),
            )
            await db.execute(
                """
                INSERT INTO voiceattend.voice_profiles (student_id, embedding, model_revision, pipeline_version, created_at)
                VALUES (%s, %s::real[], 'fixture-model', 'fixture-pipeline', %s)
                """,
                (sid, [1.0] + [0.0] * 191, at),
            )
            await db.execute(
                """
                INSERT INTO voiceattend.enrollment_recordings
                    (student_id, slot, operation_id, object_key, media_type, byte_size, duration_ms, sha256, created_at)
                SELECT %s, slot, %s, %s || slot, 'audio/wav', 64044, 2000, %s, %s
                FROM generate_series(1, 3) AS slot
                """,
                (sid, operation, f"fixture/{sid}/", "0" * 64, at),
            )
        return sid, nim

    def report(self, sid, student=None):
        path = f"/api/v1/admin/sessions/{sid}/report"
        return f"{path}/{student}" if student is not None else path

    async def correct(self, sid, student, status="HADIR", reason="Alasan fixture", key=None):
        return await self.client.post(
            self.report(sid, student) + "/corrections", json={"status": status, "reason": reason},
            headers={"Idempotency-Key": str(key or uuid4())},
        )

    async def read_report(self, sid, **params):
        response = await self.client.get(self.report(sid), params=params)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["data"]

    async def test_read_uses_effective_end_and_csv_has_same_roster(self):
        day = self.now.date() - timedelta(days=1)
        start = datetime.combine(day, time(9), WIB)
        closed = start + timedelta(hours=2)
        sid = await self.seed_session(day, closed_at=closed, starts=time(9), ends=time(19))
        before, nim = await self.seed_student("Ayu", start - timedelta(minutes=10))
        during, _ = await self.seed_student('Béa, "kelas"\nbaris', start + timedelta(minutes=10))
        at_end, _ = await self.seed_student("Batas", closed)
        after, _ = await self.seed_student("Terlambat", closed + timedelta(minutes=1))

        first = await self.read_report(sid, q=self.prefix.upper(), limit=1)
        second = await self.read_report(sid, q=self.prefix, limit=1, offset=first["next_offset"])
        self.assertEqual(first["next_offset"], 1)
        self.assertIsNone(second["next_offset"])
        self.assertEqual(first["session"]["status"], "closed")
        self.assertIn("server_now", first)
        self.assertEqual([page["items"][0]["student"]["id"] for page in (first, second)], [str(before), str(during)])
        unseen = first["items"][0]["attendance"]
        self.assertEqual(unseen, {"status": "BELUM_HADIR", "recorded_at": None, "source": None})
        self.assertEqual((await self.read_report(sid, q=nim))["items"], first["items"])
        self.assertEqual((await self.read_report(sid, q="%"))["items"], [])
        self.assertFalse(await self.rows("SELECT 1 FROM voiceattend.attendance WHERE session_id = %s", (sid,)))
        for excluded in (at_end, after):
            response = await self.client.get(self.report(sid, excluded))
            self.assertEqual(response.json()["error"]["error_code"], "PARTICIPANT_NOT_FOUND")

        response = await self.client.get(self.report(sid) + ".csv")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Type"], "text/csv; charset=utf-8")
        self.assertEqual(response.headers["Content-Disposition"], f'attachment; filename="attendance-{sid}.csv"')
        rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"), newline="")))
        roster = [row for row in rows if row["nama"].startswith(self.prefix)]
        self.assertEqual([row["nama"] for row in roster], [f"{self.prefix} Ayu", f'{self.prefix} Béa, "kelas"\nbaris'])
        self.assertEqual(roster[0]["nim"], nim)
        self.assertEqual(roster[0]["status"], "BELUM_HADIR")
        self.assertEqual(roster[0]["waktu_wib"], "")
        self.assertEqual(roster[0]["sumber"], "")

        future = await self.seed_session(self.now.date() + timedelta(days=1))
        self.assertEqual((await self.read_report(future))["items"], [])
        empty = await self.client.get(self.report(future) + ".csv")
        self.assertEqual(empty.content.decode("utf-8-sig"), "nim,nama,status,waktu_wib,sumber\r\n")
        missing = await self.client.get(self.report(uuid4()) + ".csv")
        self.assertEqual(missing.json()["error"]["error_code"], "SESSION_NOT_FOUND")

    async def test_closed_correction_preserves_first_time_and_audits_same_status(self):
        subscriber = await subscribe(self.app.state.events, self.admin_id)
        day = self.now.date() - timedelta(days=1)
        boundary = datetime.combine(day, time(12), WIB)
        sid = await self.seed_session(day, closed_at=boundary)
        student, _ = await self.seed_student("Sesuai", boundary - timedelta(minutes=1))
        outsider, _ = await self.seed_student("Bukan peserta", boundary)
        key = uuid4()
        first = await self.correct(sid, student, reason="  Catatan awal  ", key=key)
        self.assertEqual(first.status_code, 201, first.text)
        await wait_for_signal(subscriber, ("report.changed", {"session_id": str(sid)}))
        data = first.json()["data"]
        self.assertEqual(data["attendance"]["source"], "manual")
        self.assertIsNone(data["correction"]["previous_status"])
        self.assertEqual(data["correction"]["reason"], "Catatan awal")
        self.assertEqual((await self.correct(sid, student, reason="Catatan awal", key=key)).json(), first.json())
        conflict = await self.correct(sid, student, "TIDAK_HADIR", reason="Catatan awal", key=key)
        self.assertEqual(conflict.json()["error"]["error_code"], "IDEMPOTENCY_KEY_REUSED")

        changed = (await self.correct(sid, student, "TIDAK_HADIR")).json()["data"]
        self.assertEqual(changed["attendance"]["recorded_at"], data["attendance"]["recorded_at"])
        self.assertEqual(changed["correction"]["previous_status"], "HADIR")
        same = (await self.correct(sid, student, "TIDAK_HADIR", reason="Konfirmasi ulang")).json()["data"]
        self.assertEqual((same["correction"]["previous_status"], same["correction"]["new_status"]), ("TIDAK_HADIR", "TIDAK_HADIR"))
        self.assertEqual(same["correction"]["reason"], "Konfirmasi ulang")

        details = (await self.client.get(self.report(sid, student))).json()["data"]
        self.assertEqual(details["row"]["attendance"], changed["attendance"])
        self.assertEqual(len(details["corrections"]), 3)
        self.assertEqual(details["corrections"][0]["id"], same["correction"]["id"])
        self.assertEqual(details["attempts"], [])
        self.assertEqual(
            await self.rows("SELECT DISTINCT admin_session_id FROM voiceattend.attendance_corrections WHERE session_id = %s", (sid,)),
            [(self.admin_id,)],
        )
        self.assertEqual((await self.correct(sid, outsider)).json()["error"]["error_code"], "PARTICIPANT_NOT_FOUND")
        self.assertEqual((await self.correct(uuid4(), student)).json()["error"]["error_code"], "SESSION_NOT_FOUND")
        scheduled = await self.seed_session(self.now.date() + timedelta(days=1))
        self.assertEqual((await self.correct(scheduled, student)).json()["error"]["error_code"], "SESSION_NOT_STARTED")

    async def test_concurrent_corrections_and_replay_have_a_single_audit_per_key(self):
        sid = await self.seed_session(self.now.date() - timedelta(days=1))
        student, _ = await self.seed_student("Serentak", self.now - timedelta(days=2))
        first, second = await asyncio.gather(
            self.correct(sid, student, "HADIR"), self.correct(sid, student, "TIDAK_HADIR"),
        )
        self.assertEqual((first.status_code, second.status_code), (201, 201))
        chain = await self.rows(
            """
            SELECT previous_status, new_status FROM voiceattend.attendance_corrections
            WHERE session_id = %s ORDER BY created_at, id
            """,
            (sid,),
        )
        self.assertIsNone(chain[0][0])
        self.assertEqual(chain[1][0], chain[0][1])
        key = uuid4()
        a, b = await asyncio.gather(
            self.correct(sid, student, key=key), self.correct(sid, student, key=key),
        )
        self.assertIn(201, {a.status_code, b.status_code})
        successful = a if a.status_code == 201 else b
        if a.status_code == b.status_code:
            self.assertEqual(a.json(), b.json())
        else:
            pending = b if a.status_code == 201 else a
            self.assertEqual(pending.json()["error"]["error_code"], "REQUEST_IN_PROGRESS")
        self.assertEqual((await self.correct(sid, student, key=key)).json(), successful.json())
        self.assertEqual(
            await self.rows("SELECT count(*) FROM voiceattend.attendance_corrections WHERE session_id = %s", (sid,)),
            [(3,)],
        )

    async def test_rollback_keeps_correction_attendance_and_idempotency_consistent(self):
        sid = await self.seed_session(self.now.date() - timedelta(days=1))
        student, _ = await self.seed_student("Rollback", self.now - timedelta(days=2))
        key = uuid4()

        async def fail_after_audit(*args):
            await correct_attendance(*args)
            raise psycopg.OperationalError("fixture rollback after audit")

        with patch("app.reports.correct_attendance", side_effect=fail_after_audit):
            failed = await self.correct(sid, student, key=key)
        self.assertEqual(failed.status_code, 503)
        self.assertNotIn("fixture rollback", failed.text)
        self.assertFalse(await self.rows("SELECT 1 FROM voiceattend.attendance WHERE session_id = %s", (sid,)))
        self.assertFalse(await self.rows("SELECT 1 FROM voiceattend.attendance_corrections WHERE session_id = %s", (sid,)))
        async with self.pool.connection() as db:
            await db.execute(
                """
                UPDATE voiceattend.api_operations SET lease_until = created_at + interval '1 microsecond'
                WHERE scope = %s AND key = %s
                """,
                (CORRECTION_SCOPE, key),
            )
        self.assertEqual((await self.correct(sid, student, key=key)).status_code, 201)

    async def test_correction_and_verification_use_the_same_pair_lock(self):
        if self.now.hour == 23 and self.now.minute == 59:
            self.skipTest("Active-session fixture needs at least one minute before local midnight.")
        sid = await self.seed_session(self.now.date())
        student, _ = await self.seed_student("Verifikasi serentak", self.now - timedelta(minutes=1))
        verification = VerificationStore(self.pool)
        reservation, attempt = await self.admit_verification(verification, sid, student)
        correction_locked, verification_waiting, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def hold_correction(db, *pair):
            await lock_attendance_pair(db, *pair)
            correction_locked.set()
            await release.wait()

        async def wait_verification(db, *pair):
            verification_waiting.set()
            await lock_attendance_pair(db, *pair)

        with (
            patch("app.reports_store.lock_attendance_pair", side_effect=hold_correction),
            patch("app.verification_store.lock_attendance_pair", side_effect=wait_verification),
        ):
            async with asyncio.TaskGroup() as tasks:
                correction = tasks.create_task(self.correct(sid, student, "TIDAK_HADIR"))
                try:
                    await asyncio.wait_for(correction_locked.wait(), 3)
                    automatic = tasks.create_task(verification.complete(
                        reservation, attempt, sid, student,
                        AudioQuality(True, 3000, []), decide(0.9, 0.2), "matched",
                    ))
                    await asyncio.wait_for(verification_waiting.wait(), 3)
                finally:
                    release.set()
        self.assertEqual(correction.result().status_code, 201)
        self.assertEqual(automatic.result()["data"]["attendance_state"], "already_recorded")
        details = (await self.client.get(self.report(sid, student))).json()["data"]
        self.assertEqual(details["row"]["attendance"]["status"], "TIDAK_HADIR")
        self.assertEqual(details["row"]["attendance"]["source"], "manual")
        self.assertEqual(details["attempts"][0]["model_result"], "HADIR")
        self.assertNotIn("claim_score", details["attempts"][0])

    async def test_detail_limits_history_and_failed_attempt_does_not_change_attendance(self):
        if self.now.hour == 23 and self.now.minute == 59:
            self.skipTest("Active-session fixture needs at least one minute before local midnight.")
        sid = await self.seed_session(self.now.date())
        student, _ = await self.seed_student("Riwayat", self.now - timedelta(minutes=1))
        store = VerificationStore(self.pool)
        reservation, attempt = await self.admit_verification(store, sid, student)
        await store.complete(reservation, attempt, sid, student, AudioQuality(True, 2000, []), decide(0.8, 0.2), "matched")
        for _ in range(20):
            next_reservation, _ = await self.admit_verification(store, sid, student)
            await store.fail(next_reservation, verification_unavailable(), None)
        initial = (await self.client.get(self.report(sid, student))).json()["data"]
        self.assertEqual(initial["row"]["attendance"]["source"], "voice")
        self.assertEqual(initial["row"]["attendance"]["status"], "HADIR")
        self.assertEqual(len(initial["attempts"]), 20)
        self.assertTrue(all(item["state"] == "failed" for item in initial["attempts"]))
        for i in range(21):
            response = await self.correct(sid, student, reason=f"Konfirmasi fixture {i}")
            self.assertEqual(response.status_code, 201, response.text)
        detail = (await self.client.get(self.report(sid, student))).json()["data"]
        self.assertEqual(detail["row"]["attendance"]["recorded_at"], initial["row"]["attendance"]["recorded_at"])
        self.assertEqual(len(detail["corrections"]), 20)
        self.assertEqual(detail["corrections"][0]["reason"], "Konfirmasi fixture 20")
        self.assertEqual(detail["corrections"][-1]["reason"], "Konfirmasi fixture 1")

    async def test_legacy_and_spoken_challenge_attempts_have_distinct_results(self):
        sid = await self.seed_session(self.now.date())
        student, _ = await self.seed_student("Riwayat lama", self.now - timedelta(minutes=1))
        async with self.pool.connection() as db:
            await db.execute(
                """
                INSERT INTO voiceattend.verification_attempts
                    (id, operation_id, session_id, student_id, submitted_at, finished_at, state,
                     quality_passed, model_result, reason_code)
                SELECT %s, operation_id, %s, student_id, %s, %s, 'decided', true, 'TOLAK', 'LOW_SCORE'
                FROM voiceattend.enrollment_recordings WHERE student_id = %s AND slot = 1
                """,
                (uuid4(), sid, self.now, self.now, student),
            )
        store = VerificationStore(self.pool)
        reservation, attempt = await self.admit_verification(store, sid, student)
        await store.complete(reservation, attempt, sid, student, AudioQuality(True, 3000, []), None, "mismatch")
        detail = (await self.client.get(self.report(sid, student))).json()["data"]
        current, legacy = detail["attempts"]
        self.assertEqual((legacy["model_result"], legacy["code_check"]), ("TOLAK", None))
        self.assertEqual((current["model_result"], current["code_check"]), (None, "mismatch"))
        self.assertEqual(current["state"], "challenge_rejected")
        self.assertNotIn("challenge_id", current)


    async def test_documented_cmd_client_through_real_asgi(self):
        sid = await self.seed_session(self.now.date() - timedelta(days=1))
        _, nim = await self.seed_student("Panduan", self.now - timedelta(days=2))
        document = Path(__file__).resolve().parents[2] / "docs" / "reports-testing.md"
        snippet = document.read_text(encoding="utf-8").split("```python\n", 1)[1].split("```", 1)[0]
        code = compile(snippet, str(document), "exec")
        sessions = await self.client.get("/api/v1/sessions", params={"limit": 50})
        sessions.raise_for_status()
        choice, session = next(
            (index, item) for index, item in enumerate(sessions.json()["data"]["items"], start=1)
            if item["id"] == str(sid)
        )
        loop = asyncio.get_running_loop()
        real_client = httpx.Client

        async def forward(request, headers):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app)) as client:
                return await client.request(request.method, str(request.url), headers=headers, content=request.content)

        def execute_guide(directory, *, remove_origin=False, confirm=True):
            output = io.StringIO()
            requests = []
            attempts = []

            def dispatch(request):
                headers = httpx.Headers(request.headers)
                if remove_origin:
                    headers.pop("Origin", None)
                if request.url.path.endswith("/corrections"):
                    attempts.append((headers["Idempotency-Key"], request.content))
                if len(attempts) == 1 and request.url.path.endswith("/corrections"):
                    response = httpx.Response(503)
                else:
                    response = asyncio.run_coroutine_threadsafe(forward(request, headers), loop).result(timeout=10)
                requests.append((request.method, request.url.path, response.status_code))
                return httpx.Response(response.status_code, headers=response.headers.raw, content=response.content)

            def client_factory(**options):
                return real_client(**options, transport=httpx.MockTransport(dispatch))

            with (
                patch.object(Settings, "load", return_value=self.app.state.settings),
                patch("httpx.Client", side_effect=client_factory),
                patch("tempfile.gettempdir", return_value=directory),
                patch("builtins.input", side_effect=[
                    str(choice), nim, "TIDAK_HADIR", "Alasan panduan", "KOREKSI" if confirm else "", "YA",
                ]),
                redirect_stdout(output),
            ):
                if remove_origin:
                    with self.assertRaises(httpx.HTTPStatusError) as error:
                        exec(code, {})
                    self.assertEqual(error.exception.response.json()["error"]["error_code"], "ORIGIN_FORBIDDEN")
                elif not confirm:
                    with self.assertRaisesRegex(SystemExit, "Koreksi dibatalkan"):
                        exec(code, {})
                else:
                    exec(code, {})
            return output.getvalue(), requests, attempts

        with TemporaryDirectory() as directory:
            _, denied, attempts = await asyncio.to_thread(execute_guide, directory, remove_origin=True)
            self.assertEqual(denied, [("POST", "/api/v1/admin/access", 403)])
            self.assertFalse(attempts)
            _, cancelled, attempts = await asyncio.to_thread(execute_guide, directory, confirm=False)
            self.assertEqual(cancelled[-1], ("DELETE", "/api/v1/admin/access", 204))
            self.assertFalse(attempts)
            self.assertEqual(list(Path(directory).iterdir()), [])

            output, requests, attempts = await asyncio.to_thread(execute_guide, directory)
            saved_csv, = Path(directory).glob("voiceattend-rekap-*.csv")
            self.assertIn(str(saved_csv), output)
            with saved_csv.open(encoding="utf-8-sig", newline="") as file:
                row = next(row for row in csv.DictReader(file) if row["nim"] == nim)
            self.assertEqual((row["nim"], row["status"], row["sumber"]), (nim, "TIDAK_HADIR", "manual"))

        self.assertIn(
            f"{choice} Tanggal {session['session_date']} Pertemuan {session['meeting_number']} Status closed", output,
        )
        self.assertIn("status sebelum koreksi BELUM_HADIR", output)
        self.assertIn("Penyimpanan belum terkonfirmasi 503", output)
        self.assertEqual(len(attempts), 3)
        self.assertEqual(len(set(attempts)), 1)
        self.assertIn("Replay identik True ID audit sama True", output)
        self.assertIn("Kolom, NIM, status, dan sumber CSV cocok", output)
        self.assertNotIn(nim, output)
        self.assertNotIn(CODE, output)
        self.assertNotIn("Alasan panduan", output)
        self.assertEqual(requests[-1], ("DELETE", "/api/v1/admin/access", 204))
        self.assertEqual(
            await self.rows("SELECT count(*) FROM voiceattend.attendance_corrections WHERE session_id = %s", (sid,)),
            [(1,)],
        )
