"""SSE fanout and integration against a disposable PostgreSQL on loopback."""

import asyncio
import json
import os
import secrets
import socket
import unittest
from contextlib import asynccontextmanager, redirect_stdout
from datetime import timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import httpx
import psycopg
import uvicorn
from psycopg.conninfo import make_conninfo

from app.admin import token_hash
from app.config import Settings
from app.events import EventHub, REPORT, SESSIONS, STUDENTS, notify
from app.main import create_app
from app.sessions import WIB

PORT = os.environ.get("VOICEATTEND_TEST_PG_PORT")
CODE = "local-realtime-fixture"


async def subscribe(hub, admin_id=None):
    async with asyncio.timeout(4):
        while not hub.ready:
            await asyncio.sleep(0.01)
    return hub.subscribe(admin_id)


async def wait_for_signal(subscriber, expected):
    async with asyncio.timeout(4):
        while (await subscriber.queue.get()) != expected:
            pass


class FanoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_capacity_overflow_and_shutdown_close_subscriptions(self):
        hub = EventHub()
        self.assertIsNone(hub.subscribe(None))
        hub.ready = True
        streams = [hub.subscribe(None) for _ in range(32)]
        self.assertNotIn(None, streams)
        self.assertIsNone(hub.subscribe(None))
        subscriber = streams[0]
        for _ in range(subscriber.queue.maxsize + 5):
            hub.publish(SESSIONS)
        self.assertEqual(subscriber.queue.qsize(), 1)
        self.assertIsNone(await subscriber.queue.get())
        hub.unsubscribe(subscriber)
        self.assertIsNotNone(hub.subscribe(None))
        hub.offline()
        self.assertFalse(hub.ready)
        self.assertTrue(all(item.queue.qsize() == 1 for item in hub.subscribers))


@unittest.skipUnless(PORT, "Disposable loopback PostgreSQL fixture not configured")
class RealtimePostgresTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        dsn = make_conninfo(
            host="localhost", hostaddr="127.0.0.1", port=int(PORT), dbname="postgres",
            user="voiceattend_app", password=os.environ["VOICEATTEND_TEST_PG_PASSWORD"],
            sslrootcert=os.environ["VOICEATTEND_TEST_PG_CA"],
        )
        self.settings = Settings((), dsn, None, None, CODE)
        with patch.object(Settings, "load", return_value=self.settings):
            self.app = create_app()
        self.enterContext(patch("app.events.POLL_SECONDS", 0.08))
        self.enterContext(patch("app.event_routes.HEARTBEAT_SECONDS", 0.3))
        sock = self.enterContext(socket.socket())
        sock.bind(("127.0.0.1", 0))
        self.origin = f"http://127.0.0.1:{sock.getsockname()[1]}"
        self.server = uvicorn.Server(uvicorn.Config(
            self.app, log_config=None, access_log=False, lifespan="on", timeout_graceful_shutdown=1,
        ))
        task = asyncio.create_task(self.server.serve(sockets=[sock]))

        async def shutdown():
            self.server.should_exit = True
            await asyncio.wait_for(task, 5)

        self.addAsyncCleanup(shutdown)
        self.hub = None
        async with asyncio.timeout(5):
            while not self.server.started or not self.app.state.events.ready:
                await asyncio.sleep(0.02)
        self.hub = self.app.state.events
        self.pool = self.app.state.database
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            base_url=f"{self.origin}/api/v1", headers={"Origin": self.origin}, trust_env=False,
        ))
        self.assertEqual((await self.client.post("/admin/access", json={"code": CODE})).status_code, 200)

    @asynccontextmanager
    async def stream(self, path):
        async with self.client.stream("GET", path) as response:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["content-type"], "text/event-stream; charset=utf-8")
            self.assertEqual(response.headers["cache-control"], "no-store")
            lines = response.aiter_lines()
            self.assertEqual(await anext(lines), "retry: 2000")
            self.assertEqual(await anext(lines), "")
            name, data = await self.event(lines)
            self.assertEqual(name, "sync")
            self.assertEqual(list(data), ["server_now"])
            yield lines

    async def event(self, lines):
        async with asyncio.timeout(4):
            name = (await anext(lines)).removeprefix("event: ")
            data = json.loads((await anext(lines)).removeprefix("data: "))
            self.assertEqual(await anext(lines), "")
            return name, data

    async def next_change(self, lines):
        async with asyncio.timeout(4):
            while True:
                item = await self.event(lines)
                if item[0] != "sync":
                    return item

    async def wait_until(self, predicate):
        async with asyncio.timeout(3):
            while not predicate():
                await asyncio.sleep(0.01)

    async def test_transactional_routes_privacy_replay_and_disconnect(self):
        async with self.stream("/events") as public, self.stream("/admin/events") as admin:
            async with self.pool.connection() as db:
                now, = await (await db.execute("SELECT statement_timestamp()")).fetchone()
            payload = {
                "meeting_number": secrets.randbelow(10**8) + 1,
                "session_date": (now.astimezone(WIB).date() + timedelta(days=1)).isoformat(),
                "start_time": "10:00", "end_time": "11:00",
            }
            headers = {"Idempotency-Key": str(uuid4())}
            entered, release = asyncio.Event(), asyncio.Event()

            async def pause(db, channel):
                await notify(db, channel)
                entered.set()
                await release.wait()

            with patch("app.sessions.notify", side_effect=pause):
                create = asyncio.create_task(self.client.post("/admin/sessions", json=payload, headers=headers))
                try:
                    await asyncio.wait_for(entered.wait(), 3)
                    self.assertEqual((await self.event(public))[0], "sync")
                finally:
                    release.set()
                    created = await create
            self.assertEqual(created.status_code, 201)
            self.assertEqual(await self.next_change(public), ("sessions.changed", {}))
            self.assertEqual(await self.next_change(admin), ("sessions.changed", {}))
            replay = await self.client.post("/admin/sessions", json=payload, headers=headers)
            self.assertEqual(replay.json(), created.json())
            self.assertEqual((await self.event(public))[0], "sync")

            async def abort(db, channel):
                await notify(db, channel)
                raise psycopg.OperationalError("fixture rollback")

            changed = payload | {"meeting_number": payload["meeting_number"] + 1}
            with patch("app.sessions.notify", side_effect=abort):
                rejected = await self.client.post(
                    "/admin/sessions", json=changed, headers={"Idempotency-Key": str(uuid4())},
                )
            self.assertEqual(rejected.status_code, 503)
            self.assertEqual((await self.event(public))[0], "sync")
            self.assertEqual((await self.event(admin))[0], "sync")

            sid = created.json()["data"]["session"]["id"]
            async with self.pool.connection() as db, db.transaction():
                await db.execute("SELECT pg_notify(%s, %s)", (REPORT, sid))
                await notify(db, STUDENTS)
            self.assertEqual(await self.next_change(public), ("students.changed", {}))
            self.assertEqual(await self.next_change(admin), ("report.changed", {"session_id": sid}))
            self.assertEqual((await self.event(public))[0], "sync")
            self.assertEqual((await self.event(admin))[0], "sync")

        await self.wait_until(lambda: not self.hub.subscribers)
        async with self.stream("/events"):
            sessions = await self.client.get("/sessions")
            self.assertIn(sid, [item["id"] for item in sessions.json()["data"]["items"]])

    async def test_admin_revocation_and_expiry_close_stream(self):
        async with httpx.AsyncClient(base_url=self.origin, trust_env=False) as anonymous:
            self.assertEqual((await anonymous.get("/api/v1/admin/events")).status_code, 401)
        async with self.stream("/admin/events") as admin:
            self.assertEqual((await self.client.delete("/admin/access")).status_code, 204)
            self.assertEqual(await self.next_change(admin), ("admin.locked", {}))
            with self.assertRaises(StopAsyncIteration):
                await self.event(admin)
        self.assertEqual((await self.client.get("/admin/events")).status_code, 401)

        self.assertEqual((await self.client.post("/admin/access", json={"code": CODE})).status_code, 200)
        # Wait past a short-lived fixture session, keeping the original HTTP stream open.
        expiring_token = secrets.token_urlsafe(32)
        async with self.pool.connection() as db:
            expiry = await db.execute(
                """
                INSERT INTO voiceattend.admin_sessions (id, token_hash, created_at, expires_at)
                VALUES (%s, %s, statement_timestamp(), statement_timestamp() + interval '1 second')
                RETURNING expires_at
                """,
                (uuid4(), token_hash(expiring_token)),
            )
            self.assertIsNotNone(await expiry.fetchone())
        async with httpx.AsyncClient(
            base_url=f"{self.origin}/api/v1", trust_env=False, headers={"Cookie": f"va_admin={expiring_token}"},
        ) as expiring:
            async with expiring.stream("GET", "/admin/events") as response:
                self.assertEqual(response.status_code, 200)
                body = await response.aread()
            self.assertIn(b"event: sync", body)
            self.assertTrue(body.endswith(b"event: admin.locked\ndata: {}\n\n"))
            self.assertEqual((await expiring.get("/admin/events")).status_code, 401)

    async def test_database_time_transitions_and_listen_recovery(self):
        async with self.stream("/events") as public:
            sid = uuid4()
            async with self.pool.connection() as db:
                now, = await (await db.execute("SELECT statement_timestamp()")).fetchone()
                start = now + timedelta(seconds=1)
                end = start + timedelta(seconds=1)
                await db.execute(
                    """
                    INSERT INTO voiceattend.sessions
                        (id, meeting_number, session_date, starts_at, ends_at, created_at)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (sid, secrets.randbelow(10**8) + 1, start.astimezone(WIB).date(), start, end, now),
                )
            for status in ("scheduled", "active", "closed"):
                if status != "scheduled":
                    self.assertEqual(await self.next_change(public), ("sessions.changed", {}))
                response = await self.client.get(f"/sessions/{sid}")
                self.assertEqual(response.json()["data"]["session"]["status"], status)

            async with self.pool.connection() as db:
                await db.execute(
                    """
                    SELECT pg_terminate_backend(pid) FROM pg_stat_activity
                    WHERE usename = current_user AND application_name = 'voiceattend-realtime'
                    """,
                )
            with self.assertRaises(StopAsyncIteration):
                await self.next_change(public)
        await self.wait_until(lambda: self.hub.ready)
        async with self.stream("/events"):
            response = await self.client.get(f"/sessions/{sid}")
            self.assertEqual(response.json()["data"]["session"]["status"], "closed")

    async def test_documented_cmd_mutation_uses_real_origin_validation(self):
        document = Path(__file__).resolve().parents[2] / "docs" / "realtime-testing.md"
        snippet = document.read_text(encoding="utf-8").split("```python\n", 1)[1].split("```", 1)[0]
        guide = {"__name__": "guide"}
        exec(compile(snippet, str(document), "exec"), guide)
        guide["ORIGIN"] = self.origin

        def run():
            with patch.object(Settings, "load", return_value=self.settings), redirect_stdout(StringIO()) as output:
                with httpx.Client(base_url=f"{self.origin}/api/v1", trust_env=False) as client:
                    with self.assertRaises(httpx.HTTPStatusError) as denied:
                        guide["open_panel"](client)
                    self.assertEqual(denied.exception.response.status_code, 403)
                    self.assertEqual(denied.exception.response.json()["error"]["error_code"], "ORIGIN_FORBIDDEN")
                with patch("builtins.input", side_effect=[str(secrets.randbelow(10**8) + 1), "BUAT"]):
                    guide["main"]("create")

                with patch("builtins.input", return_value="KUNCI"):
                    guide["main"]("admin-lock")
                return output.getvalue()

        async with self.stream("/events") as public:
            output = await asyncio.to_thread(run)
            self.assertEqual(await self.next_change(public), ("sessions.changed", {}))
        self.assertIn("Buat sesi 201", output)
        self.assertIn("Stream 200 text/event-stream", output)
        self.assertIn("event: sync", output)
        self.assertIn("event: admin.locked", output)
        self.assertEqual(output.count("Kunci panel 204"), 3)
        self.assertNotIn(CODE, output)

    async def test_server_shutdown_releases_open_stream_and_listener(self):
        async with self.stream("/events") as public:
            self.server.should_exit = True
            with self.assertRaises((StopAsyncIteration, httpx.RemoteProtocolError)):
                await self.next_change(public)
        await self.wait_until(lambda: not self.hub.ready and not self.hub.subscribers)
