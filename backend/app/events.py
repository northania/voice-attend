"""Transactional invalidations and bounded, process-local SSE fanout."""

import asyncio
import logging
from dataclasses import dataclass, field
from uuid import UUID

import psycopg

STUDENTS = "voiceattend_students"
SESSIONS = "voiceattend_sessions"
REPORT = "voiceattend_report"
REVOKED = "voiceattend_admin_revoked"
CHANNELS = (STUDENTS, SESSIONS, REPORT, REVOKED)
POLL_SECONDS = 2
MAX_STREAMS = 32
logger = logging.getLogger(__name__)


async def notify(db, channel: str, identifier: UUID | None = None) -> None:
    await db.execute("SELECT pg_notify(%s, %s)", (channel, str(identifier) if identifier else ""))


@dataclass(eq=False)
class Subscriber:
    admin_id: UUID | None
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=16))
    ended: bool = False

    def end(self, event=None) -> None:
        self.ended = True
        while not self.queue.empty():
            self.queue.get_nowait()
        self.queue.put_nowait(event)


class EventHub:
    def __init__(self):
        self.ready = False
        self.subscribers: set[Subscriber] = set()

    def subscribe(self, admin_id: UUID | None) -> Subscriber | None:
        if not self.ready or len(self.subscribers) >= MAX_STREAMS:
            return None
        subscriber = Subscriber(admin_id)
        self.subscribers.add(subscriber)
        return subscriber

    def unsubscribe(self, subscriber: Subscriber) -> None:
        self.subscribers.discard(subscriber)

    def offline(self) -> None:
        self.ready = False
        for subscriber in self.subscribers:
            subscriber.end()

    def publish(self, channel: str, payload: str = "") -> None:
        identifier = None
        if channel in (REPORT, REVOKED):
            try:
                identifier = UUID(payload)
            except ValueError:
                return
        if channel == REVOKED:
            for subscriber in self.subscribers:
                if subscriber.admin_id == identifier:
                    subscriber.end(("admin.locked", {}))
            return
        for subscriber in self.subscribers:
            if subscriber.ended:
                continue
            if channel == STUDENTS and subscriber.admin_id is None:
                event = ("students.changed", {})
            elif channel == SESSIONS:
                event = ("sessions.changed", {})
            elif channel == REPORT and subscriber.admin_id is not None:
                event = ("report.changed", {"session_id": str(identifier)})
            else:
                continue
            if subscriber.queue.full():
                subscriber.end()
            else:
                subscriber.queue.put_nowait(event)


async def session_clock(db, previous):
    async with asyncio.timeout(5):
        cursor = await db.execute(
            """
            WITH stamp AS (SELECT statement_timestamp() AS now)
            SELECT now, EXISTS (
                SELECT 1 FROM voiceattend.sessions
                WHERE closed_at IS NULL
                    AND ((starts_at > %s AND starts_at <= now) OR (ends_at > %s AND ends_at <= now))
            )
            FROM stamp
            """,
            (previous, previous),
        )
        return await cursor.fetchone()


async def listen(pool, hub: EventHub) -> None:
    while True:
        try:
            # LISTEN requires a stable session. This connection is separate from the
            # request pool and is shared by all SSE clients in this process.
            options = pool.kwargs | {"application_name": "voiceattend-realtime"}
            async with await psycopg.AsyncConnection.connect(pool.conninfo, **options) as db:
                async with asyncio.timeout(5):
                    for channel in CHANNELS:
                        await db.execute(f"LISTEN {channel}")
                previous, _ = await session_clock(db, None)
                hub.ready = True
                while True:
                    async for message in db.notifies(timeout=POLL_SECONDS):
                        hub.publish(message.channel, message.payload)
                    previous, changed = await session_clock(db, previous)
                    if changed:
                        hub.publish(SESSIONS)
        except (psycopg.Error, OSError, TimeoutError):
            logger.warning("Kanal realtime PostgreSQL terputus.")
        finally:
            hub.offline()
        await asyncio.sleep(POLL_SECONDS)
