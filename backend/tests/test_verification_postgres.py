"""Verification against a disposable PostgreSQL fixture, with mocked inference."""

import asyncio
import os
import secrets
import unittest
from datetime import datetime, time, timedelta
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import psycopg
from psycopg.conninfo import make_conninfo

from app.config import Settings
from app.connections import database_status
from app.main import create_app
from app.model import ModelUnavailable
from app.sessions import WIB
from app.verification_score import decide
from app.verification_store import SCOPE, VerificationStore, verification_unavailable
from test_realtime import subscribe, wait_for_signal
from test_verification import AUDIO, BASE, PASSED, REJECTED

PORT = os.environ.get("VOICEATTEND_TEST_PG_PORT")


@unittest.skipUnless(PORT, "Disposable loopback PostgreSQL fixture not configured")
class VerificationPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        dsn = make_conninfo(
            host="localhost", hostaddr="127.0.0.1", port=int(PORT), dbname="postgres",
            user="voiceattend_app", password=os.environ["VOICEATTEND_TEST_PG_PASSWORD"],
            sslrootcert=os.environ["VOICEATTEND_TEST_PG_CA"],
        )
        with patch.object(Settings, "load", return_value=Settings((), dsn, None, None, "fixture-admin")):
            self.app = create_app()
        await self.enterAsyncContext(self.app.router.lifespan_context(self.app))
        self.db = self.app.state.database
        self.assertEqual(await database_status(self.db), "ready")
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url=BASE, headers={"Origin": BASE},
        ))
        self.app.state.model = AsyncMock()
        self.decode = self.enterContext(patch("app.verification.prepare_audio", return_value=PASSED))
        self.score = self.enterContext(patch("app.verification.score_profiles", return_value=decide(0.8, 0.2)))
        async with self.db.connection() as db:
            self.now = (await (await db.execute("SELECT clock_timestamp()")).fetchone())[0].astimezone(WIB)
        if self.now.hour == 23 and self.now.minute == 59:
            self.skipTest("Active-session fixture needs at least a minute before the WIB day boundary.")
        self.sid = await self.seed_session(self.now.date())
        self.student = await self.seed_student(self.now - timedelta(hours=1))

    async def seed_session(self, day):
        sid = uuid4()
        start = datetime.combine(day, time.min, WIB)
        end = datetime.combine(day, time.max, WIB)
        async with self.db.connection() as db:
            await db.execute(
                """
                INSERT INTO voiceattend.sessions (id, meeting_number, session_date, starts_at, ends_at, created_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (sid, secrets.randbelow(2**30) + 1, day, start, end, start - timedelta(hours=1)),
            )
        return sid

    async def seed_student(self, at):
        sid, operation = uuid4(), uuid4()
        async with self.db.connection() as db, db.transaction():
            await db.execute(
                """
                INSERT INTO voiceattend.api_operations
                    (id, scope, key, request_hash, state, fence, created_at, expires_at, cleanup_pending)
                VALUES (%s, 'fixture:verification', %s, %s, 'done', 1, %s, %s, false)
                """,
                (operation, uuid4(), bytes(32), at, at + timedelta(days=1)),
            )
            await db.execute(
                """
                INSERT INTO voiceattend.students (id, nim, name, registered_at, consent_at, consent_version, consent_text)
                VALUES (%s, %s, 'Fixture', %s, %s, 'demo-v1', 'Fixture consent')
                """,
                (sid, f"{secrets.randbelow(10**10):010d}", at, at),
            )
            await db.execute(
                """
                INSERT INTO voiceattend.voice_profiles (student_id, embedding, model_revision, pipeline_version, created_at)
                VALUES (%s, %s::real[], 'fixture-model', 'fixture-pipeline', %s)
                """,
                (sid, [1.0] + [0.0] * 191, at),
            )
            for slot in (1, 2, 3):
                await db.execute(
                    """
                    INSERT INTO voiceattend.enrollment_recordings
                        (student_id, slot, operation_id, object_key, media_type, byte_size, duration_ms, sha256, created_at)
                    VALUES (%s, %s, %s, %s, 'audio/wav', 64044, 2000, %s, %s)
                    """,
                    (sid, slot, operation, f"fixture/{sid}/{slot}", "0" * 64, at),
                )
        return sid

    async def verify(self, key=None, *, sid=None, student=None, audio=AUDIO):
        return await self.client.post(
            f"/api/v1/sessions/{sid or self.sid}/verifications",
            data={"student_id": str(student or self.student)}, files={"audio": ("fixture", audio)},
            headers={"Idempotency-Key": str(key or uuid4())},
        )

    async def query(self, sql, params):
        async with self.db.connection() as db:
            return await (await db.execute(sql, params)).fetchall()

    async def attempts(self):
        return await self.query(
            """
            SELECT id, submitted_at, state, finished_at FROM voiceattend.verification_attempts
            WHERE session_id = %s ORDER BY submitted_at
            """,
            (self.sid,),
        )

    async def attendance(self):
        return await self.query(
            "SELECT status, source, recorded_at FROM voiceattend.attendance WHERE session_id = %s AND student_id = %s",
            (self.sid, self.student),
        )

    async def close(self):
        self.assertEqual((await self.client.post("/api/v1/admin/access", json={"code": "fixture-admin"})).status_code, 200)
        response = await self.client.post(
            f"/api/v1/admin/sessions/{self.sid}/close", json={}, headers={"Idempotency-Key": str(uuid4())},
        )
        self.assertEqual(response.status_code, 200, response.json())
        return datetime.fromisoformat(response.json()["data"]["session"]["effective_end"])

    async def test_missing_and_ineligible_and_closed_sessions_leave_no_attempt(self):
        tomorrow = await self.seed_session(self.now.date() + timedelta(days=1))
        yesterday = await self.seed_session(self.now.date() - timedelta(days=1))
        future_student = await self.seed_student(self.now + timedelta(minutes=20))
        for sid, student, status, code in (
            (uuid4(), self.student, 404, "SESSION_NOT_FOUND"),
            (self.sid, uuid4(), 404, "STUDENT_NOT_FOUND"),
            (self.sid, future_student, 404, "STUDENT_NOT_FOUND"),
            (tomorrow, self.student, 409, "SESSION_NOT_ACTIVE"),
            (yesterday, self.student, 409, "SESSION_NOT_ACTIVE"),
        ):
            key = uuid4()
            response = await self.verify(key, sid=sid, student=student)
            self.assertEqual(response.status_code, status)
            self.assertEqual(response.json()["error"]["error_code"], code)
            self.assertEqual((await self.verify(key, sid=sid, student=student)).json(), response.json())
        self.assertFalse(await self.attempts())
        self.decode.assert_not_awaited()

    async def test_quality_failure_and_rejected_decisions_keep_separate_attempts(self):
        subscriber = await subscribe(self.app.state.events, uuid4())
        self.decode.return_value = REJECTED
        invalid = await self.verify()
        self.assertEqual(invalid.status_code, 200)
        await wait_for_signal(subscriber, ("report.changed", {"session_id": str(self.sid)}))
        self.assertIsNone(invalid.json()["data"]["model_result"])
        self.app.state.model.embedding.assert_not_awaited()
        self.decode.return_value = PASSED
        for result in (decide(0.19, 1), decide(0.30, 0.04)):
            self.score.return_value = result
            attempt = await self.verify()
            data = attempt.json()["data"]
            self.assertEqual(data["model_result"], result.result)
            self.assertEqual(data["attendance_state"], "not_recorded")
            self.assertIsNone(data["attendance_recorded_at"])
        self.assertEqual([row[2] for row in await self.attempts()], ["quality_rejected", "decided", "decided"])
        self.assertFalse(await self.attendance())

    async def test_concurrent_and_retry_preserve_one_attendance(self):
        first_key, second_key = uuid4(), uuid4()
        first, second = await asyncio.gather(self.verify(first_key), self.verify(second_key))
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        values = [response.json()["data"] for response in (first, second)]
        self.assertEqual({data["attendance_state"] for data in values}, {"saved", "already_recorded"})
        self.assertEqual(values[0]["attendance_recorded_at"], values[1]["attendance_recorded_at"])
        self.assertNotEqual(values[0]["attempt_id"], values[1]["attempt_id"])
        self.assertEqual(set(values[0]), {"attempt_id", "quality", "model_result", "attendance_state", "attendance_recorded_at"})
        self.assertEqual((await self.verify(first_key)).json(), first.json())
        conflict = await self.verify(first_key, audio=b"different bytes")
        self.assertEqual(conflict.json()["error"]["error_code"], "IDEMPOTENCY_KEY_REUSED")
        self.assertEqual(len(await self.attempts()), 2)
        self.assertEqual(len(await self.attendance()), 1)

    async def test_manual_record_is_preserved_and_admitted_attempt_finishes_after_close(self):
        async with self.db.connection() as db:
            await db.execute(
                """
                INSERT INTO voiceattend.attendance (session_id, student_id, status, source, recorded_at, updated_at)
                VALUES (%s, %s, 'TIDAK_HADIR', 'manual', %s, %s)
                """,
                (self.sid, self.student, self.now, self.now),
            )
        started, release = asyncio.Event(), asyncio.Event()

        async def delayed_model(_):
            started.set()
            await release.wait()
            return None

        self.app.state.model.embedding.side_effect = delayed_model
        key = uuid4()
        async with asyncio.TaskGroup() as tasks:
            processing = tasks.create_task(self.verify(key))
            try:
                await asyncio.wait_for(started.wait(), 3)
                retry = await self.verify(key)
                self.assertEqual(retry.json()["error"]["error_code"], "REQUEST_IN_PROGRESS")
                closed_at = await self.close()
                late = await self.verify()
                self.assertEqual(late.json()["error"]["error_code"], "SESSION_NOT_ACTIVE")
            finally:
                release.set()
        self.assertEqual(processing.result().status_code, 200)
        self.assertEqual(processing.result().json()["data"]["attendance_state"], "already_recorded")
        row = (await self.attempts())[0]
        self.assertLessEqual(row[1], closed_at)
        self.assertGreaterEqual(row[3], closed_at)
        self.assertEqual((await self.attendance())[0], ("TIDAK_HADIR", "manual", self.now))
        self.assertEqual((await self.verify(key)).json(), processing.result().json())

    async def test_model_failure_and_db_rollback_and_lost_acknowledgement(self):
        key = uuid4()
        self.app.state.model.embedding.side_effect = ModelUnavailable("fixture model unavailable")
        failed = await self.verify(key)
        self.assertEqual(failed.status_code, 503)
        original = (await self.attempts())[0]
        self.assertEqual(original[2], "failed")
        self.assertFalse(await self.attendance())

        self.app.state.model.embedding.side_effect = None
        with patch("app.verification_store.finish_operation", side_effect=psycopg.OperationalError("fixture rollback")):
            rolled_back = await self.verify(key)
        self.assertEqual(rolled_back.status_code, 503)
        self.assertFalse(await self.attendance())
        self.assertEqual((await self.attempts())[0][:2], original[:2])

        complete = VerificationStore.complete

        async def commit_then_disconnect(store, *args):
            await complete(store, *args)
            raise verification_unavailable()

        with patch.object(VerificationStore, "complete", commit_then_disconnect):
            uncertain = await self.verify(key)
        self.assertEqual(uncertain.status_code, 503)
        self.assertEqual(len(await self.attendance()), 1)
        recovered = await self.verify(key)
        self.assertEqual(recovered.status_code, 200)
        self.assertEqual(recovered.json()["data"]["attempt_id"], str(original[0]))
        self.assertEqual(len(await self.attempts()), 1)

    async def test_cancelled_attempt_recovers_original_admission(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def wait_for_model(_):
            started.set()
            await release.wait()

        self.app.state.model.embedding.side_effect = wait_for_model
        key = uuid4()
        running = asyncio.create_task(self.verify(key))
        try:
            await asyncio.wait_for(started.wait(), 3)
            running.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await running
        finally:
            release.set()
        original = (await self.attempts())[0]
        self.assertEqual(original[2], "pending")
        await self.close()
        async with self.db.connection() as db:
            await db.execute(
                """
                UPDATE voiceattend.api_operations SET lease_until = created_at + interval '1 microsecond'
                WHERE scope = %s AND key = %s
                """,
                (SCOPE, key),
            )
        await VerificationStore(self.db).recover_expired()
        self.assertEqual((await self.attempts())[0][2], "failed")
        self.app.state.model.embedding.side_effect = None
        replay = await self.verify(key)
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json()["data"]["attempt_id"], str(original[0]))
        self.assertEqual((await self.attempts())[0][:2], original[:2])
