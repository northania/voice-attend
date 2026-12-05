"""Opt-in tests for a disposable loopback PostgreSQL with the existing schema.

Set VOICEATTEND_TEST_PG_PORT, VOICEATTEND_TEST_PG_PASSWORD and VOICEATTEND_TEST_PG_CA
for the fixture's voiceattend_app login and localhost certificate. These tests
insert fixture rows. The application DATABASE_URL is never used.
"""

import asyncio
import os
import secrets
import unittest
from datetime import date, datetime, time, timedelta
from unittest.mock import patch
from uuid import uuid4

import httpx
import psycopg
from psycopg.conninfo import make_conninfo

from app.config import Settings
from app.connections import database_status
from app.events import STUDENTS, notify
from app.main import create_app
from app.sessions import SESSION_TIMELINE_LOCK, WIB, insert_session
from test_realtime import subscribe
from test_sessions import ADMIN, BASE, PUBLIC

PORT = os.environ.get("VOICEATTEND_TEST_PG_PORT")
CODE = "postgres-fixture-only"


@unittest.skipUnless(PORT, "Disposable loopback PostgreSQL fixture not configured")
class SessionPostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        dsn = make_conninfo(
            host="localhost", hostaddr="127.0.0.1", port=int(PORT), dbname="postgres",
            user="voiceattend_app", password=os.environ["VOICEATTEND_TEST_PG_PASSWORD"],
            sslrootcert=os.environ["VOICEATTEND_TEST_PG_CA"],
        )
        with patch.object(Settings, "load", return_value=Settings((), dsn, None, None, CODE)):
            self.app = create_app()
        await self.enterAsyncContext(self.app.router.lifespan_context(self.app))
        self.pool = self.app.state.database
        self.assertEqual(await database_status(self.pool), "ready")
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url=BASE, headers={"Origin": BASE},
        ))
        self.assertEqual((await self.client.post("/api/v1/admin/access", json={"code": CODE})).status_code, 200)
        async with self.pool.connection() as db:
            self.now = (await (await db.execute("SELECT clock_timestamp()")).fetchone())[0].astimezone(WIB)
        self.payload = {
            "meeting_number": 1 + secrets.randbelow(2**31 - 1),
            "session_date": (self.now.date() + timedelta(days=1)).isoformat(),
            "start_time": "00:05",
            "end_time": "01:05",
        }

    async def post(self, path, payload, key=None):
        return await self.client.post(
            path, json=payload, headers={"Idempotency-Key": str(key or uuid4())},
        )

    async def fixture_session(self, day: date):
        start = datetime.combine(day, time.min, WIB)
        end = datetime.combine(day, time.max, WIB)
        sid = uuid4()
        async with self.pool.connection() as db:
            await db.execute(
                """
                INSERT INTO voiceattend.sessions
                    (id, meeting_number, session_date, starts_at, ends_at, created_at)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (sid, 1 + secrets.randbelow(2**31 - 1), day, start, end, start - timedelta(hours=1)),
            )
        return sid

    async def wait_for_reservation(self, key):
        async with asyncio.timeout(3):
            while True:
                async with self.pool.connection() as db:
                    result = await db.execute(
                        "SELECT 1 FROM voiceattend.api_operations WHERE key = %s AND state = 'running'",
                        (key,),
                    )
                    if await result.fetchone():
                        return
                await asyncio.sleep(0.01)

    async def test_create_read_filters_replay_after_reopen_and_duplicate(self):
        key = uuid4()
        created = await self.post(ADMIN, self.payload, key)
        self.assertEqual(created.status_code, 201)
        data = created.json()["data"]
        session = data["session"]
        sid = session["id"]
        self.assertEqual(session["starts_at"], f"{self.now.date()}T17:05:00Z")
        self.assertEqual(session["status"], "scheduled")
        self.assertEqual(session["ends_at"], session["effective_end"])
        self.assertEqual((await self.client.delete("/api/v1/admin/access")).status_code, 204)
        self.assertEqual((await self.post(ADMIN, self.payload, key)).status_code, 401)

        projection = {"id", "meeting_number", "session_date", "starts_at", "ends_at", "effective_end", "status"}
        details = await self.client.get(f"{PUBLIC}/{sid}")
        self.assertEqual(set(details.json()["data"]["session"]), projection)
        page = await self.client.get(f"{PUBLIC}?status=scheduled&limit=100")
        self.assertIn(session, page.json()["data"]["items"])
        empty = await self.client.get(f"{PUBLIC}?offset={2**64}")
        self.assertEqual(empty.json()["data"]["items"], [])
        self.assertEqual((await self.client.get(f"{PUBLIC}/{uuid4()}")).status_code, 404)

        self.assertEqual((await self.client.post("/api/v1/admin/access", json={"code": CODE})).status_code, 200)
        reordered = dict(reversed(list(self.payload.items())))
        self.assertEqual((await self.post(ADMIN, reordered, key)).json(), created.json())
        reused = await self.post(ADMIN, self.payload | {"end_time": "01:20"}, key)
        self.assertEqual(reused.json()["error"]["error_code"], "IDEMPOTENCY_KEY_REUSED")
        duplicate = await self.post(ADMIN, self.payload)
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(duplicate.json()["error"]["error_code"], "SESSION_ALREADY_EXISTS")
        past = await self.post(ADMIN, self.payload | {"session_date": (self.now.date() - timedelta(days=1)).isoformat()})
        self.assertEqual(past.status_code, 422)
        self.assertEqual(past.json()["error"]["details"]["field"], "start_time")

    async def test_schedules_natural_end_and_final_manual_close(self):
        if self.now.hour == 23 and self.now.minute == 59:
            self.skipTest("Wait until the WIB day boundary passes to seed an active fixture.")
        active = await self.fixture_session(self.now.date())
        ended = await self.fixture_session(self.now.date() - timedelta(days=1))
        scheduled = await self.fixture_session(self.now.date() + timedelta(days=1))
        self.assertEqual((await self.client.get(f"{PUBLIC}/{active}")).json()["data"]["session"]["status"], "active")
        close_path = f"{ADMIN}/{active}/close"
        subscriber = await subscribe(self.app.state.events)
        key = uuid4()
        closed, simultaneous_close = await asyncio.gather(
            self.post(close_path, {}, key), self.post(close_path, {}),
        )
        self.assertEqual(closed.status_code, 200)
        self.assertEqual(simultaneous_close.status_code, 200)
        session = closed.json()["data"]["session"]
        self.assertEqual(session["status"], "closed")
        self.assertLess(session["effective_end"], session["ends_at"])
        self.assertEqual(simultaneous_close.json()["data"]["session"], session)
        self.assertEqual((await self.post(close_path, {}, key)).json(), closed.json())
        self.assertEqual((await self.post(close_path, {})).json()["data"]["session"], session)
        async with self.pool.connection() as db:
            await notify(db, STUDENTS)
        self.assertEqual(await asyncio.wait_for(subscriber.queue.get(), 3), ("sessions.changed", {}))
        self.assertEqual(await asyncio.wait_for(subscriber.queue.get(), 3), ("students.changed", {}))

        ended_result = await self.post(f"{ADMIN}/{ended}/close", {})
        ended_session = ended_result.json()["data"]["session"]
        self.assertEqual(ended_session["effective_end"], ended_session["ends_at"])
        close_early_key = uuid4()
        early = await self.post(f"{ADMIN}/{scheduled}/close", {}, close_early_key)
        self.assertEqual(early.status_code, 409)
        self.assertEqual(early.json()["error"]["error_code"], "SESSION_NOT_STARTED")
        self.assertEqual((await self.post(f"{ADMIN}/{scheduled}/close", {}, close_early_key)).json(), early.json())
        self.assertEqual((await self.post(f"{ADMIN}/{uuid4()}/close", {})).status_code, 404)
        async with self.pool.connection() as db:
            with self.assertRaises(psycopg.errors.CheckViolation):
                await db.execute(
                    "UPDATE voiceattend.sessions SET closed_at = NULL, closed_by = NULL WHERE id = %s", (active,),
                )

    async def test_concurrent_keys_and_conflicting_payloads(self):
        key = uuid4()
        day = date.fromisoformat(self.payload["session_date"])
        async with asyncio.TaskGroup() as tasks:
            async with self.pool.connection() as db, db.transaction():
                await db.execute(
                    "SELECT pg_advisory_xact_lock(%s, %s)", (day.toordinal(), self.payload["meeting_number"]),
                )
                first = tasks.create_task(self.post(ADMIN, self.payload, key))
                await self.wait_for_reservation(key)
                in_progress = await self.post(ADMIN, self.payload, key)
                self.assertEqual(in_progress.json()["error"]["error_code"], "REQUEST_IN_PROGRESS")
                conflicting = await self.post(ADMIN, self.payload | {"end_time": "02:00"}, key)
                self.assertEqual(conflicting.json()["error"]["error_code"], "IDEMPOTENCY_KEY_REUSED")
                second = tasks.create_task(self.post(ADMIN, self.payload))

        self.assertEqual(sorted([first.result().status_code, second.result().status_code]), [201, 409])
        replay = await self.post(ADMIN, self.payload, key)
        self.assertEqual(replay.json(), first.result().json())

    async def test_rollback_expired_lease_takeover_and_expired_key(self):
        key = uuid4()

        async def fail_after_insert(*args):
            await insert_session(*args)
            raise psycopg.OperationalError("fixture database failure")

        with patch("app.sessions.insert_session", fail_after_insert):
            failed = await self.post(ADMIN, self.payload, key)
        self.assertEqual(failed.status_code, 503)
        self.assertNotIn("fixture database failure", failed.text)
        async with self.pool.connection() as db:
            await db.execute(
                "UPDATE voiceattend.api_operations SET lease_until = created_at + interval '1 microsecond' WHERE key = %s",
                (key,),
            )
        self.assertEqual((await self.post(ADMIN, self.payload, key)).status_code, 201)
        async with self.pool.connection() as db:
            stored = await db.execute("SELECT fence, state FROM voiceattend.api_operations WHERE key = %s", (key,))
            self.assertEqual(await stored.fetchone(), (2, "done"))
            expired_key = uuid4()
            await db.execute(
                """
                INSERT INTO voiceattend.api_operations
                    (id, scope, key, request_hash, state, fence, created_at, expires_at, cleanup_pending)
                VALUES (%s, 'admin:sessions:create', %s, %s, 'done', 1,
                    statement_timestamp() - interval '25 hours', statement_timestamp() - interval '1 hour', false)
                """,
                (uuid4(), expired_key, bytes(32)),
            )
        expired = await self.post(ADMIN, self.payload, expired_key)
        self.assertEqual(expired.json()["error"]["error_code"], "IDEMPOTENCY_KEY_EXPIRED")

        await self.post(ADMIN, self.payload)
        async with self.pool.connection() as db:
            purged = await db.execute("SELECT 1 FROM voiceattend.api_operations WHERE key = %s", (expired_key,))
            self.assertIsNone(await purged.fetchone())
