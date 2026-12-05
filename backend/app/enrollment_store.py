"""PostgreSQL persistence for enrollment and its durable Storage cleanup journal."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID, uuid4

import psycopg
from psycopg.types.json import Jsonb

from .api import APIError, utc_string
from .events import REPORT, STUDENTS, notify
from .model import MODEL_REVISION, PIPELINE_VERSION
from .operations import Reservation, in_progress, reserve
from .sessions import SESSION_TIMELINE_LOCK, database_now

SCOPE = "public:enrollments:create"
LEASE_SECONDS = 120


@dataclass(frozen=True)
class Recording:
    key: str
    byte_size: int
    duration_ms: int
    sha256: str


def enrollment_unavailable() -> APIError:
    return APIError(503, "ENROLLMENT_UNAVAILABLE", "Pendaftaran belum dapat dikonfirmasi.")


def duplicate_nim() -> APIError:
    return APIError(409, "NIM_ALREADY_EXISTS", "NIM sudah terdaftar.")


class EnrollmentStore:
    def __init__(self, pool):
        self.pool = pool

    @asynccontextmanager
    async def connection(self):
        if self.pool is None:
            raise enrollment_unavailable()
        try:
            async with asyncio.timeout(8), self.pool.connection() as db:
                yield db
        except psycopg.errors.LockNotAvailable:
            raise in_progress() from None
        except (psycopg.Error, TimeoutError, OSError):
            raise enrollment_unavailable() from None

    async def reserve(self, key: UUID, digest: bytes):
        async with self.connection() as db:
            return await reserve(db, SCOPE, key, digest, lease_seconds=LEASE_SECONDS)

    async def assert_new_nim(self, nim: str) -> None:
        async with self.connection() as db:
            cursor = await db.execute("SELECT 1 FROM voiceattend.students WHERE nim = %s", (nim,))
            if await cursor.fetchone():
                raise duplicate_nim()

    async def renew(self, attempt: Reservation, keys: tuple[str, ...] = ()) -> None:
        # Journal the candidate paths before any upload. Earlier generations
        # remain in this array until the recovery worker can retire them.
        async with self.connection() as db:
            cursor = await db.execute(
                """
                UPDATE voiceattend.api_operations
                SET lease_until = clock_timestamp() + make_interval(secs => %s),
                    cleanup_keys = cleanup_keys || %s::text[],
                    cleanup_pending = cleanup_pending OR %s
                WHERE id = %s AND scope = %s AND fence = %s AND state = 'running'
                    AND lease_until > clock_timestamp() AND expires_at > clock_timestamp()
                """,
                (LEASE_SECONDS, list(keys), bool(keys), attempt.id, SCOPE, attempt.fence),
            )
            if cursor.rowcount != 1:
                raise in_progress()

    async def finish_failure(self, attempt: Reservation, failure: APIError) -> None:
        async with self.connection() as db:
            if failure.status >= 500:
                await db.execute(
                    """
                    UPDATE voiceattend.api_operations SET state = 'retryable', lease_until = NULL
                    WHERE id = %s AND scope = %s AND fence = %s AND state = 'running'
                    """,
                    (attempt.id, SCOPE, attempt.fence),
                )
            else:
                cursor = await db.execute(
                    """
                    UPDATE voiceattend.api_operations
                    SET state = 'done', lease_until = NULL, http_status = %s, response_body = %s
                    WHERE id = %s AND scope = %s AND fence = %s AND state = 'running'
                        AND lease_until > clock_timestamp() AND expires_at > clock_timestamp()
                    """,
                    (failure.status, Jsonb({"error": failure.body}), attempt.id, SCOPE, attempt.fence),
                )
                if cursor.rowcount != 1:
                    raise in_progress()

    async def finalize(
        self, attempt: Reservation, *, name: str, nim: str, consent_version: str,
        consent_text: str, vector: list[float], recordings: list[Recording],
    ) -> dict:
        async with self.connection() as db, db.transaction():
            cursor = await db.execute(
                """
                SELECT created_at, expires_at, lease_until, cleanup_keys
                FROM voiceattend.api_operations
                WHERE id = %s AND scope = %s AND fence = %s AND state = 'running'
                FOR UPDATE NOWAIT
                """,
                (attempt.id, SCOPE, attempt.fence),
            )
            operation = await cursor.fetchone()
            keys = {recording.key for recording in recordings}
            if operation is None or not keys.issubset(operation[3]):
                raise in_progress()

            # Enrollment and session closure use the same transaction lock.
            # Only this transaction determines the public registration time.
            await db.execute("SELECT pg_advisory_xact_lock(%s)", (SESSION_TIMELINE_LOCK,))
            now = await database_now(db)
            consent_at, expires_at, lease_until, journal = operation
            if now >= min(expires_at, lease_until):
                raise in_progress()

            student_id = uuid4()
            inserted = await db.execute(
                """
                INSERT INTO voiceattend.students
                    (id, nim, name, registered_at, consent_at, consent_version, consent_text)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (nim) DO NOTHING
                """,
                (student_id, nim, name, now, min(now, consent_at), consent_version, consent_text),
            )
            if inserted.rowcount != 1:
                raise duplicate_nim()

            await db.execute(
                """
                INSERT INTO voiceattend.voice_profiles
                    (student_id, embedding, model_revision, pipeline_version, created_at)
                VALUES (%s, %s::real[], %s, %s, %s)
                """,
                (student_id, vector, MODEL_REVISION, PIPELINE_VERSION, now),
            )
            async with db.cursor() as cursor:
                await cursor.executemany(
                    """
                    INSERT INTO voiceattend.enrollment_recordings
                        (student_id, slot, operation_id, object_key, media_type,
                         byte_size, duration_ms, sha256, created_at)
                    VALUES (%s, %s, %s, %s, 'audio/wav', %s, %s, %s, %s)
                    """,
                    [
                        (student_id, slot, attempt.id, recording.key, recording.byte_size,
                         recording.duration_ms, recording.sha256, now)
                        for slot, recording in enumerate(recordings, start=1)
                    ],
                )
            result = {"data": {
                "student": {"id": str(student_id), "nim": nim, "name": name},
                "registered_at": utc_string(now),
            }}
            remaining = [key for key in journal if key not in keys]
            await db.execute(
                """
                UPDATE voiceattend.api_operations
                SET state = 'done', lease_until = NULL, http_status = 201, response_body = %s,
                    cleanup_pending = %s, cleanup_keys = %s
                WHERE id = %s AND scope = %s AND fence = %s
                """,
                (Jsonb(result), bool(remaining), remaining, attempt.id, SCOPE, attempt.fence),
            )
            await notify(db, STUDENTS)
            await db.execute(
                """
                SELECT pg_notify(%s, id::text) FROM voiceattend.sessions
                WHERE starts_at <= %s AND ends_at > %s AND closed_at IS NULL
                """,
                (REPORT, now, now),
            )
        return result

    async def recovery_page(self, after: UUID | None) -> list[UUID]:
        async with self.connection() as db:
            cursor = await db.execute(
                """
                SELECT id FROM voiceattend.api_operations
                WHERE scope = %s AND (%s::uuid IS NULL OR id > %s)
                    AND ((cleanup_pending AND (state <> 'running' OR lease_until <= statement_timestamp()))
                         OR (expires_at <= statement_timestamp() AND http_status IS NOT NULL))
                ORDER BY id LIMIT 16
                """,
                (SCOPE, after, after),
            )
            return [row[0] for row in await cursor.fetchall()]

    async def recoverable_keys(self, operation_id: UUID) -> tuple[list[str], bool]:
        async with self.connection() as db, db.transaction():
            cursor = await db.execute(
                """
                SELECT state, lease_until > clock_timestamp(), expires_at <= clock_timestamp()
                FROM voiceattend.api_operations WHERE id = %s AND scope = %s
                FOR UPDATE SKIP LOCKED
                """,
                (operation_id, SCOPE),
            )
            row = await cursor.fetchone()
            if row is None or row[1]:
                return [], False
            state, _, expired = row
            if expired:
                await db.execute(
                    """
                    UPDATE voiceattend.api_operations SET response_body = NULL, http_status = NULL
                    WHERE id = %s AND scope = %s AND http_status IS NOT NULL
                    """,
                    (operation_id, SCOPE),
                )
            if state == "running":
                await db.execute(
                    "UPDATE voiceattend.api_operations SET state = 'retryable', lease_until = NULL WHERE id = %s",
                    (operation_id,),
                )
            if expired:
                await db.execute(
                    "UPDATE voiceattend.api_operations SET http_status = NULL, response_body = NULL WHERE id = %s",
                    (operation_id,),
                )
            # Do not trust the journal alone. A confirmed database reference
            # wins, including if a prior client did not see the commit result.
            cursor = await db.execute(
                """
                SELECT candidate
                FROM voiceattend.api_operations op CROSS JOIN LATERAL unnest(op.cleanup_keys) AS candidate
                WHERE op.id = %s AND NOT EXISTS (
                    SELECT 1 FROM voiceattend.enrollment_recordings r WHERE r.object_key = candidate
                )
                """,
                (operation_id,),
            )
            return [row[0] for row in await cursor.fetchall()], expired

    async def retire_keys(self, operation_id: UUID, keys: list[str]) -> None:
        async with self.connection() as db:
            await db.execute(
                """
                UPDATE voiceattend.api_operations op
                SET cleanup_keys = remaining.keys, cleanup_pending = cardinality(remaining.keys) > 0
                FROM (
                    SELECT ARRAY(
                        SELECT candidate FROM unnest(cleanup_keys) AS candidate
                        WHERE NOT candidate = ANY(%s::text[])
                    ) AS keys
                    FROM voiceattend.api_operations WHERE id = %s AND scope = %s
                ) remaining
                WHERE op.id = %s AND op.scope = %s AND op.expires_at <= clock_timestamp()
                """,
                (keys, operation_id, SCOPE, operation_id, SCOPE),
            )
