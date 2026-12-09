"""Verification against a disposable PostgreSQL fixture, with mocked inference."""

import asyncio
import os
import unittest
from datetime import datetime, time, timedelta
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import psycopg
from psycopg.conninfo import make_conninfo

from app.challenges import ISSUE_SCOPE, claim
from app.config import Settings
from app.connections import database_status
from app.main import create_app
from app.model import ModelUnavailable
from app.sessions import WIB
from app.stt import stt_busy
from app.verification_score import decide
from app.verification_store import SCOPE, VerificationStore, verification_unavailable
from test_realtime import subscribe, wait_for_signal
from test_verification import AUDIO, BASE, FIXTURE_KEY, PASSED, REJECTED

PORT = os.environ.get("VOICEATTEND_TEST_PG_PORT")


@unittest.skipUnless(PORT, "Disposable loopback PostgreSQL fixture not configured")
class VerificationPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        dsn = make_conninfo(
            host="localhost", hostaddr="127.0.0.1", port=int(PORT), dbname="postgres",
            user="voiceattend_app", password=os.environ["VOICEATTEND_TEST_PG_PASSWORD"],
            sslrootcert=os.environ["VOICEATTEND_TEST_PG_CA"],
        )
        settings = Settings((), dsn, None, None, "fixture-admin", challenge_key=FIXTURE_KEY)
        with patch.object(Settings, "load", return_value=settings):
            self.app = create_app()
        await self.enterAsyncContext(self.app.router.lifespan_context(self.app))
        self.db = self.app.state.database
        self.assertEqual(await database_status(self.db), "ready")
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url=BASE, headers={"Origin": BASE},
        ))
        self.app.state.model = AsyncMock()
        self.app.state.stt = AsyncMock(status="ready")
        self.app.state.stt.code.return_value = "000111"
        self.enterContext(patch("app.challenges.randbelow", return_value=111))
        self.decode = self.enterContext(patch("app.verification.prepare_audio", return_value=PASSED))
        self.score = self.enterContext(patch("app.verification.score_profiles", return_value=decide(0.8, 0.2)))
        async with self.db.connection() as db:
            self.now = (await (await db.execute("SELECT clock_timestamp()")).fetchone())[0].astimezone(WIB)
        if self.now.hour == 23 and self.now.minute == 59:
            self.skipTest("Active-session fixture needs at least a minute before the WIB day boundary.")
        self.sid = await self.seed_session(self.now.date())
        self.student = await self.seed_student(self.now - timedelta(hours=1))

    async def seed_session(self, day, *, end=None):
        sid = uuid4()
        start = datetime.combine(day, time.min, WIB)
        end = end or datetime.combine(day, time.max, WIB)
        async with self.db.connection() as db:
            await db.execute(
                """
                INSERT INTO voiceattend.sessions (id, meeting_number, session_date, starts_at, ends_at, created_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (sid, uuid4().int % (2**30) + 1, day, start, end, start - timedelta(hours=1)),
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
                (sid, f"{uuid4().int % 10**10:010d}", at, at),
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

    async def issue(self, key=None, *, sid=None, student=None):
        return await self.client.post(
            f"/api/v1/sessions/{sid or self.sid}/spoken-challenges",
            json={"student_id": str(student or self.student)}, headers={"Idempotency-Key": str(key or uuid4())},
        )

    async def new_challenge(self):
        response = await self.issue()
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()["data"]["challenge_id"]

    async def verify(self, challenge, key=None, *, sid=None, student=None, audio=AUDIO):
        return await self.client.post(
            f"/api/v1/sessions/{sid or self.sid}/verifications",
            data={"student_id": str(student or self.student), "challenge_id": str(challenge)},
            files={"audio": ("fixture", audio)},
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
            challenge, key = uuid4(), uuid4()
            issued = await self.issue(sid=sid, student=student)
            self.assertEqual((issued.status_code, issued.json()["error"]["error_code"]), (status, code))
            response = await self.verify(challenge, key, sid=sid, student=student)
            self.assertEqual(response.status_code, status)
            self.assertEqual(response.json()["error"]["error_code"], code)
            self.assertEqual((await self.verify(challenge, key, sid=sid, student=student)).json(), response.json())
        self.assertFalse(await self.attempts())
        self.decode.assert_not_awaited()

    async def test_quality_failure_and_rejected_decisions_keep_separate_attempts(self):
        subscriber = await subscribe(self.app.state.events, uuid4())
        self.decode.return_value = REJECTED
        invalid = await self.verify(await self.new_challenge())
        self.assertEqual(invalid.status_code, 200)
        await wait_for_signal(subscriber, ("report.changed", {"session_id": str(self.sid)}))
        self.assertIsNone(invalid.json()["data"]["model_result"])
        self.assertEqual(invalid.json()["data"]["code_check"], "not_run")
        self.app.state.stt.code.assert_not_awaited()
        self.app.state.model.embedding.assert_not_awaited()
        self.decode.return_value = PASSED
        for result in (decide(0.19, 1), decide(0.30, 0.04)):
            self.score.return_value = result
            attempt = await self.verify(await self.new_challenge())
            data = attempt.json()["data"]
            self.assertEqual(data["model_result"], result.result)
            self.assertEqual(data["attendance_state"], "not_recorded")
            self.assertIsNone(data["attendance_recorded_at"])
        self.assertEqual([row[2] for row in await self.attempts()], ["quality_rejected", "decided", "decided"])
        self.assertFalse(await self.attendance())

    async def test_issue_replay_is_encrypted_and_supersession_checks_the_pair(self):
        key = uuid4()
        first = await self.issue(key)
        self.assertEqual(first.status_code, 201)
        self.assertEqual(first.headers["cache-control"], "no-store")
        data = first.json()["data"]
        self.assertEqual(data["code"], "000111")
        self.assertEqual(datetime.fromisoformat(data["expires_at"]) - datetime.fromisoformat(data["server_now"]), timedelta(minutes=2))
        stored, = await self.query(
            """SELECT c.code_envelope, a.response_body FROM voiceattend.spoken_challenges c
               JOIN voiceattend.api_operations a ON a.id = c.issue_operation_id WHERE a.scope = %s AND a.key = %s""",
            (ISSUE_SCOPE, key),
        )
        self.assertNotIn(b"000111", stored[0])
        self.assertNotIn("code", stored[1]["data"])
        other_student = await self.seed_student(self.now - timedelta(hours=1))
        other_session = await self.seed_session(self.now.date())
        for fields in ({"sid": other_session}, {"student": other_student}):
            denied = await self.verify(data["challenge_id"], **fields)
            self.assertEqual(denied.json()["error"]["error_code"], "CHALLENGE_NOT_FOUND")
            reused = await self.issue(key, **fields)
            self.assertEqual(reused.json()["error"]["error_code"], "IDEMPOTENCY_KEY_REUSED")
        await self.new_challenge()
        self.app.state.stt.status = "unavailable"
        self.assertEqual((await self.issue(key)).json(), first.json())
        superseded = await self.verify(data["challenge_id"])
        self.assertEqual(superseded.json()["error"]["error_code"], "CHALLENGE_SUPERSEDED")
        self.assertFalse(await self.attempts())

    async def test_concurrent_issue_replay_and_distinct_submit_keys_claim_once(self):
        issue_key = uuid4()
        responses = await asyncio.gather(self.issue(issue_key), self.issue(issue_key))
        issued = await self.issue(issue_key)
        self.assertEqual(issued.status_code, 201)
        for response in responses:
            if response.status_code == 201:
                self.assertEqual(response.json(), issued.json())
            else:
                self.assertEqual(response.json()["error"]["error_code"], "REQUEST_IN_PROGRESS")
        cid = issued.json()["data"]["challenge_id"]
        outcomes = await asyncio.gather(self.verify(cid), self.verify(cid))
        self.assertEqual(sorted(response.status_code for response in outcomes), [200, 409])
        loser = next(response for response in outcomes if response.status_code == 409)
        self.assertEqual(loser.json()["error"]["error_code"], "CHALLENGE_ALREADY_CLAIMED")
        self.assertEqual(len(await self.attempts()), 1)
        self.assertEqual(len(await self.attendance()), 1)

    async def test_issue_uses_session_end_and_replays_after_lost_acknowledgement(self):
        end = min(self.now + timedelta(seconds=45), datetime.combine(self.now.date(), time.max, WIB))
        sid = await self.seed_session(self.now.date(), end=end)
        key = uuid4()

        async def commit_then_disconnect(*args, **kwargs):
            from app.operations import run_operation

            await run_operation(*args, **kwargs)
            raise psycopg.OperationalError("fixture lost issuance response")

        with patch("app.challenges.run_operation", side_effect=commit_then_disconnect):
            self.assertEqual((await self.issue(key, sid=sid)).status_code, 503)
        replay = await self.issue(key, sid=sid)
        self.assertEqual(replay.status_code, 201)
        self.assertEqual(datetime.fromisoformat(replay.json()["data"]["expires_at"]), end)
        self.assertEqual(await self.query(
            "SELECT count(*) FROM voiceattend.spoken_challenges WHERE session_id = %s", (sid,),
        ), [(1,)])

    async def test_before_expiry_admission_can_retry_after_expiry_and_session_close(self):
        with patch("app.challenges.timedelta", return_value=timedelta(seconds=1)):
            challenge = await self.new_challenge()
        key = uuid4()
        self.app.state.stt.code.side_effect = stt_busy()
        failed = await self.verify(challenge, key)
        self.assertEqual(failed.json()["error"]["error_code"], "STT_BUSY")
        self.app.state.model.embedding.assert_not_awaited()
        original, = await self.attempts()
        await asyncio.sleep(1.05)
        await self.close()
        self.app.state.stt.code.side_effect = None
        recovered = await self.verify(challenge, key)
        self.assertEqual(recovered.status_code, 200)
        self.assertEqual(recovered.json()["data"]["attempt_id"], str(original[0]))
        result, = await self.attempts()
        self.assertEqual(result[1], original[1])

    async def test_expiry_and_rollback_do_not_consume_an_unadmitted_challenge(self):
        with patch("app.challenges.timedelta", return_value=timedelta(milliseconds=1)):
            too_late = await self.new_challenge()
        response = await self.verify(too_late)
        self.assertEqual(response.json()["error"]["error_code"], "CHALLENGE_EXPIRED")
        self.assertFalse(await self.attempts())

        challenge, key = await self.new_challenge(), uuid4()

        async def claim_then_fail(*args):
            await claim(*args)
            raise psycopg.OperationalError("fixture rollback after claim")

        with patch("app.verification_store.claim", side_effect=claim_then_fail):
            self.assertEqual((await self.verify(challenge, key)).status_code, 503)
        state, = await self.query("SELECT state FROM voiceattend.spoken_challenges WHERE id = %s", (challenge,))
        self.assertEqual(state, ("issued",))
        self.assertFalse(await self.attempts())
        self.assertEqual((await self.verify(challenge, key)).status_code, 200)

    async def test_concurrent_and_retry_preserve_one_attendance(self):
        first_key, second_key = uuid4(), uuid4()
        first_challenge = await self.new_challenge()
        started, release = asyncio.Event(), asyncio.Event()

        async def delayed_model(_):
            started.set()
            await release.wait()

        self.app.state.model.embedding.side_effect = delayed_model
        async with asyncio.TaskGroup() as tasks:
            processing = tasks.create_task(self.verify(first_challenge, first_key))
            try:
                await asyncio.wait_for(started.wait(), 3)
                second_challenge = await self.new_challenge()
                concurrent = tasks.create_task(self.verify(second_challenge, second_key))
            finally:
                release.set()
        first, second = processing.result(), concurrent.result()
        self.assertEqual((first.status_code, second.status_code), (200, 200))
        values = [response.json()["data"] for response in (first, second)]
        self.assertEqual({data["attendance_state"] for data in values}, {"saved", "already_recorded"})
        self.assertEqual(values[0]["attendance_recorded_at"], values[1]["attendance_recorded_at"])
        self.assertNotEqual(values[0]["attempt_id"], values[1]["attempt_id"])
        self.assertEqual(set(values[0]), {"attempt_id", "quality", "code_check", "model_result", "attendance_state", "attendance_recorded_at"})
        self.assertEqual((await self.verify(first_challenge, first_key)).json(), first.json())
        conflict = await self.verify(first_challenge, first_key, audio=b"different bytes")
        self.assertEqual(conflict.json()["error"]["error_code"], "IDEMPOTENCY_KEY_REUSED")
        conflict = await self.verify(second_challenge, first_key)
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
        challenge = await self.new_challenge()
        async with asyncio.TaskGroup() as tasks:
            processing = tasks.create_task(self.verify(challenge, key))
            try:
                await asyncio.wait_for(started.wait(), 3)
                retry = await self.verify(challenge, key)
                self.assertEqual(retry.json()["error"]["error_code"], "REQUEST_IN_PROGRESS")
                closed_at = await self.close()
                late = await self.verify(uuid4())
                self.assertEqual(late.json()["error"]["error_code"], "SESSION_NOT_ACTIVE")
            finally:
                release.set()
        self.assertEqual(processing.result().status_code, 200)
        self.assertEqual(processing.result().json()["data"]["attendance_state"], "already_recorded")
        row = (await self.attempts())[0]
        self.assertLessEqual(row[1], closed_at)
        self.assertGreaterEqual(row[3], closed_at)
        self.assertEqual((await self.attendance())[0], ("TIDAK_HADIR", "manual", self.now))
        self.assertEqual((await self.verify(challenge, key)).json(), processing.result().json())

    async def test_model_failure_and_db_rollback_and_lost_acknowledgement(self):
        key = uuid4()
        challenge = await self.new_challenge()
        self.app.state.model.embedding.side_effect = ModelUnavailable("fixture model unavailable")
        failed = await self.verify(challenge, key)
        self.assertEqual(failed.status_code, 503)
        original = (await self.attempts())[0]
        self.assertEqual(original[2], "failed")
        self.assertFalse(await self.attendance())

        self.app.state.model.embedding.side_effect = None
        with patch("app.verification_store.finish_operation", side_effect=psycopg.OperationalError("fixture rollback")):
            rolled_back = await self.verify(challenge, key)
        self.assertEqual(rolled_back.status_code, 503)
        self.assertFalse(await self.attendance())
        self.assertEqual((await self.attempts())[0][:2], original[:2])

        complete = VerificationStore.complete

        async def commit_then_disconnect(store, *args):
            await complete(store, *args)
            raise verification_unavailable()

        with patch.object(VerificationStore, "complete", commit_then_disconnect):
            uncertain = await self.verify(challenge, key)
        self.assertEqual(uncertain.status_code, 503)
        self.assertEqual(len(await self.attendance()), 1)
        recovered = await self.verify(challenge, key)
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
        challenge = await self.new_challenge()
        running = asyncio.create_task(self.verify(challenge, key))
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
        replay = await self.verify(challenge, key)
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json()["data"]["attempt_id"], str(original[0]))
        self.assertEqual((await self.attempts())[0][:2], original[:2])
