"""Short PostgreSQL transactions for verification admission and finalization."""

import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import datetime
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from .api import APIError, utc_string
from .audio import AudioQuality
from .events import REPORT, notify
from .operations import Reservation, in_progress, reserve
from .sessions import SESSION_COLUMNS, SESSION_TIMELINE_LOCK, Session, database_now, not_found
from .verification_score import Decision

SCOPE = "public:verification"
LEASE_SECONDS = 120
logger = logging.getLogger(__name__)


def verification_unavailable() -> APIError:
    return APIError(503, "VERIFICATION_UNAVAILABLE", "Hasil verifikasi belum dapat dikonfirmasi.")


@dataclass(frozen=True)
class Attempt:
    id: UUID
    submitted_at: datetime


async def lock_operation(db, reservation: Reservation) -> datetime:
    cursor = await db.execute(
        """
        SELECT least(lease_until, expires_at)
        FROM voiceattend.api_operations
        WHERE id = %s AND scope = %s AND fence = %s AND state = 'running'
            AND lease_until > clock_timestamp() AND expires_at > clock_timestamp()
        FOR UPDATE NOWAIT
        """,
        (reservation.id, SCOPE, reservation.fence),
    )
    row = await cursor.fetchone()
    if row is None:
        raise in_progress()
    return row[0]


async def lock_attendance_pair(db, session_id: UUID, student_id: UUID) -> None:
    # Manual corrections take the same pair lock, including when
    # neither writer has created an attendance row yet.
    await db.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        (f"voiceattend:attendance:{session_id}:{student_id}",),
    )


async def record_attendance(db, session_id: UUID, student_id: UUID, now: datetime) -> tuple[str, datetime]:
    cursor = await db.execute(
        """
        INSERT INTO voiceattend.attendance (session_id, student_id, status, source, recorded_at, updated_at)
        VALUES (%s, %s, 'HADIR', 'voice', %s, %s)
        ON CONFLICT (session_id, student_id) DO NOTHING RETURNING recorded_at
        """,
        (session_id, student_id, now, now),
    )
    row = await cursor.fetchone()
    if row is not None:
        return "saved", row[0]
    cursor = await db.execute(
        "SELECT recorded_at FROM voiceattend.attendance WHERE session_id = %s AND student_id = %s",
        (session_id, student_id),
    )
    return "already_recorded", (await cursor.fetchone())[0]


async def finish_operation(db, reservation: Reservation, status: int, body: dict) -> None:
    await db.execute(
        """
        UPDATE voiceattend.api_operations
        SET state = 'done', lease_until = NULL, http_status = %s, response_body = %s
        WHERE id = %s AND scope = %s AND fence = %s
        """,
        (status, Jsonb(body), reservation.id, SCOPE, reservation.fence),
    )


class VerificationStore:
    def __init__(self, pool):
        self.pool = pool

    @asynccontextmanager
    async def connection(self):
        if self.pool is None:
            raise verification_unavailable()
        try:
            async with asyncio.timeout(8), self.pool.connection() as db:
                yield db
        except psycopg.errors.LockNotAvailable:
            raise in_progress() from None
        except (psycopg.Error, TimeoutError, OSError):
            raise verification_unavailable() from None

    async def reserve(self, key: UUID, digest: bytes):
        async with self.connection() as db:
            return await reserve(db, SCOPE, key, digest, lease_seconds=LEASE_SECONDS)

    async def admit(self, reservation: Reservation, session_id: UUID, student_id: UUID) -> Attempt:
        async with self.connection() as db, db.transaction():
            deadline = await lock_operation(db, reservation)
            cursor = await db.execute(
                "SELECT id, submitted_at, state FROM voiceattend.verification_attempts WHERE operation_id = %s",
                (reservation.id,),
            )
            existing = await cursor.fetchone()
            if existing is not None:
                attempt_id, submitted_at, state = existing
                if state == "failed":
                    await db.execute(
                        """
                        UPDATE voiceattend.verification_attempts
                        SET state = 'pending', finished_at = NULL, quality_passed = NULL,
                            reason_code = NULL, duration_ms = NULL
                        WHERE id = %s
                        """,
                        (attempt_id,),
                    )
                elif state != "pending":
                    raise verification_unavailable()
                return Attempt(attempt_id, submitted_at)

            await db.execute("SELECT pg_advisory_xact_lock(%s)", (SESSION_TIMELINE_LOCK,))
            cursor = await db.execute(
                f"SELECT {SESSION_COLUMNS} FROM voiceattend.sessions WHERE id = %s", (session_id,),
            )
            row = await cursor.fetchone()
            if row is None:
                raise not_found()
            session = Session(*row)
            now = await database_now(db)
            if now >= deadline:
                raise in_progress()
            if session.status(now) != "active":
                raise APIError(409, "SESSION_NOT_ACTIVE", "Sesi absensi tidak aktif.")
            cursor = await db.execute(
                """
                SELECT 1 FROM voiceattend.students
                WHERE id = %s AND registered_at <= %s AND registered_at < %s
                """,
                (student_id, now, session.effective_end),
            )
            if await cursor.fetchone() is None:
                raise APIError(404, "STUDENT_NOT_FOUND", "Mahasiswa tidak ditemukan untuk sesi ini.")
            attempt = Attempt(uuid4(), now)
            await db.execute(
                """
                INSERT INTO voiceattend.verification_attempts
                    (id, operation_id, session_id, student_id, submitted_at, state)
                VALUES (%s, %s, %s, %s, %s, 'pending')
                """,
                (attempt.id, reservation.id, session_id, student_id, attempt.submitted_at),
            )
            return attempt

    async def profiles(self) -> list[tuple[UUID, list[float]]]:
        async with self.connection() as db:
            cursor = await db.execute("SELECT student_id, embedding FROM voiceattend.voice_profiles")
            return await cursor.fetchall()

    async def complete(
        self, reservation: Reservation, attempt: Attempt, session_id: UUID, student_id: UUID,
        quality: AudioQuality, decision: Decision | None,
    ) -> dict:
        async with self.connection() as db, db.transaction():
            deadline = await lock_operation(db, reservation)
            accepted = decision is not None and decision.result == "HADIR"
            if accepted:
                await lock_attendance_pair(db, session_id, student_id)
            now = await database_now(db)
            if now >= deadline:
                raise in_progress()
            finished_at = max(now, attempt.submitted_at)
            attendance_state, recorded_at = "not_recorded", None
            if accepted:
                attendance_state, recorded_at = await record_attendance(db, session_id, student_id, finished_at)

            updated = await db.execute(
                """
                UPDATE voiceattend.verification_attempts
                SET finished_at = %s, state = %s, quality_passed = %s, model_result = %s,
                    claim_score = %s, margin = %s, reason_code = %s, duration_ms = %s
                WHERE id = %s AND operation_id = %s AND state = 'pending'
                """,
                (
                    finished_at, "decided" if decision else "quality_rejected", quality.accepted,
                    decision.result if decision else None, decision.claim_score if decision else None,
                    decision.margin if decision else None, decision.reason if decision else "AUDIO_QUALITY_FAILED",
                    quality.duration_ms, attempt.id, reservation.id,
                ),
            )
            if updated.rowcount != 1:
                raise verification_unavailable()
            body = {"data": {
                "attempt_id": str(attempt.id),
                "quality": asdict(quality),
                "model_result": decision.result if decision else None,
                "attendance_state": attendance_state,
                "attendance_recorded_at": utc_string(recorded_at) if recorded_at else None,
            }}
            await finish_operation(db, reservation, 200, body)
            await notify(db, REPORT, session_id)
        return body

    async def fail(
        self, reservation: Reservation, error: APIError, quality: AudioQuality | None,
    ) -> None:
        async with self.connection() as db, db.transaction():
            # When commit acknowledgement is lost, a completed row cannot
            # pass the ownership check and its replay remains authoritative.
            await lock_operation(db, reservation)
            updated = await db.execute(
                """
                UPDATE voiceattend.verification_attempts
                SET state = 'failed', finished_at = greatest(clock_timestamp(), submitted_at),
                    quality_passed = %s, reason_code = %s, duration_ms = %s
                WHERE operation_id = %s AND state = 'pending'
                RETURNING session_id
                """,
                (quality.accepted if quality else None, error.body["error_code"],
                 quality.duration_ms if quality else None, reservation.id),
            )
            row = await updated.fetchone()
            if row is not None:
                await notify(db, REPORT, row[0])
            if error.status >= 500:
                await db.execute(
                    """
                    UPDATE voiceattend.api_operations SET state = 'retryable', lease_until = NULL
                    WHERE id = %s AND scope = %s AND fence = %s
                    """,
                    (reservation.id, SCOPE, reservation.fence),
                )
            else:
                await finish_operation(db, reservation, error.status, {"error": error.body})

    async def recover_expired(self) -> None:
        async with self.connection() as db, db.transaction():
            recovered = await db.execute(
                """
                WITH expired AS (
                    SELECT id FROM voiceattend.api_operations
                    WHERE scope = %s AND state = 'running' AND lease_until <= statement_timestamp()
                    LIMIT 32 FOR UPDATE SKIP LOCKED
                ), released AS (
                    UPDATE voiceattend.api_operations
                    SET state = 'retryable', lease_until = NULL
                    WHERE id IN (SELECT id FROM expired) RETURNING id
                )
                UPDATE voiceattend.verification_attempts
                SET state = 'failed', finished_at = greatest(clock_timestamp(), submitted_at),
                    reason_code = 'PROCESSING_INTERRUPTED'
                WHERE operation_id IN (SELECT id FROM released) AND state = 'pending'
                RETURNING session_id
                """,
                (SCOPE,),
            )
            for session_id in {row[0] for row in await recovered.fetchall()}:
                await notify(db, REPORT, session_id)
            await db.execute(
                """
                WITH expired AS (
                    SELECT id FROM voiceattend.api_operations
                    WHERE scope = %s AND http_status IS NOT NULL AND expires_at <= statement_timestamp()
                    LIMIT 32 FOR UPDATE SKIP LOCKED
                )
                UPDATE voiceattend.api_operations SET http_status = NULL, response_body = NULL
                WHERE id IN (SELECT id FROM expired)
                """,
                (SCOPE,),
            )


async def recover_verifications(store: VerificationStore) -> None:
    while True:
        try:
            await store.recover_expired()
        except APIError:
            logger.warning("Pemulihan operasi verifikasi tertunda.")
        await asyncio.sleep(15)
