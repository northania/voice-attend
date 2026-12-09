"""Attendance report snapshots and manual corrections in PostgreSQL."""

from contextlib import asynccontextmanager
from datetime import datetime
from typing import NamedTuple
from uuid import UUID, uuid4

from .api import APIError, utc_string
from .sessions import SESSION_COLUMNS, SESSION_TIMELINE_LOCK, Session, not_found, session_connection
from .verification_store import lock_attendance_pair

REPORT_SELECT = """
    SELECT s.id, s.nim, s.name, a.status, a.recorded_at, a.source
    FROM voiceattend.students s
    LEFT JOIN voiceattend.attendance a ON a.student_id = s.id AND a.session_id = %s
    WHERE s.registered_at <= %s AND s.registered_at < %s
"""
HISTORY_LIMIT = 20


def attendance_data(status: str | None, recorded_at: datetime | None, source: str | None) -> dict:
    return {
        "status": status if status is not None else "BELUM_HADIR",
        "recorded_at": utc_string(recorded_at) if recorded_at is not None else None,
        "source": source,
    }


class ReportRow(NamedTuple):
    student_id: UUID
    nim: str
    name: str
    status: str | None
    recorded_at: datetime | None
    source: str | None

    def to_data(self) -> dict:
        return {
            "student": {"id": str(self.student_id), "nim": self.nim, "name": self.name},
            "attendance": attendance_data(self.status, self.recorded_at, self.source),
        }


def participant_not_found() -> APIError:
    return APIError(404, "PARTICIPANT_NOT_FOUND", "Mahasiswa tidak termasuk peserta sesi ini.")


@asynccontextmanager
async def report_snapshot(request):
    async with session_connection(request) as db, db.transaction():
        await db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        yield db


async def session_snapshot(db, session_id: UUID) -> tuple[Session, datetime]:
    cursor = await db.execute(
        f"SELECT clock_timestamp(), {SESSION_COLUMNS} FROM voiceattend.sessions WHERE id = %s",
        (session_id,),
    )
    row = await cursor.fetchone()
    if row is None:
        raise not_found()
    return Session(*row[1:]), row[0]


async def report_rows(
    db, session: Session, now: datetime, *, query: str = "", limit: int | None = None, offset: int = 0,
) -> list[ReportRow]:
    if session.status(now) == "scheduled":
        return []
    cursor = await db.execute(
        REPORT_SELECT + """
        AND (strpos(lower(s.name), lower(%s)) > 0 OR strpos(s.nim, %s) > 0)
        ORDER BY s.name, s.nim, s.id
        LIMIT %s OFFSET %s
        """,
        (session.id, now, session.effective_end, query, query, limit, min(offset, 2**63 - 1)),
    )
    return [ReportRow(*row) for row in await cursor.fetchall()]


async def participant_row(db, session: Session, now: datetime, student_id: UUID) -> ReportRow:
    if session.status(now) == "scheduled":
        raise participant_not_found()
    cursor = await db.execute(
        REPORT_SELECT + " AND s.id = %s", (session.id, now, session.effective_end, student_id),
    )
    row = await cursor.fetchone()
    if row is None:
        raise participant_not_found()
    return ReportRow(*row)


def correction_data(
    correction_id: UUID, previous_status: str | None, status: str, reason: str, created_at: datetime,
) -> dict:
    return {
        "id": str(correction_id),
        "previous_status": previous_status,
        "new_status": status,
        "reason": reason,
        "created_at": utc_string(created_at),
    }


async def participant_history(db, row: ReportRow, session_id: UUID) -> dict:
    cursor = await db.execute(
        """
        SELECT id, submitted_at, finished_at, state, quality_passed, model_result, reason_code, code_check
        FROM voiceattend.verification_attempts
        WHERE session_id = %s AND student_id = %s
        ORDER BY submitted_at DESC, id DESC LIMIT %s
        """,
        (session_id, row.student_id, HISTORY_LIMIT),
    )
    attempts = [
        {
            "id": str(attempt_id),
            "submitted_at": utc_string(submitted_at),
            "finished_at": utc_string(finished_at) if finished_at is not None else None,
            "state": state,
            "quality_passed": quality_passed,
            "model_result": model_result,
            "reason_code": reason_code,
            "code_check": code_check,
        }
        for attempt_id, submitted_at, finished_at, state, quality_passed, model_result, reason_code, code_check
        in await cursor.fetchall()
    ]
    cursor = await db.execute(
        """
        SELECT id, previous_status, new_status, reason, created_at
        FROM voiceattend.attendance_corrections
        WHERE session_id = %s AND student_id = %s
        ORDER BY created_at DESC, id DESC LIMIT %s
        """,
        (session_id, row.student_id, HISTORY_LIMIT),
    )
    return {
        "row": row.to_data(),
        "attempts": attempts,
        "corrections": [correction_data(*correction) for correction in await cursor.fetchall()],
    }


async def correct_attendance(
    db, session_id: UUID, student_id: UUID, admin_id: UUID, status: str, reason: str,
) -> tuple[int, dict]:
    # Keep the order consistent with verification finalization. Acquire the
    # timeline lock only after obtaining the pair lock.
    await lock_attendance_pair(db, session_id, student_id)
    await db.execute("SELECT pg_advisory_xact_lock(%s)", (SESSION_TIMELINE_LOCK,))
    session, now = await session_snapshot(db, session_id)
    if session.status(now) == "scheduled":
        raise APIError(409, "SESSION_NOT_STARTED", "Sesi belum dimulai.")
    previous = await participant_row(db, session, now, student_id)

    cursor = await db.execute(
        """
        INSERT INTO voiceattend.attendance AS a (session_id, student_id, status, source, recorded_at, updated_at)
        VALUES (%s, %s, %s, 'manual', %s, %s)
        ON CONFLICT (session_id, student_id) DO UPDATE
        SET status = EXCLUDED.status, source = EXCLUDED.source,
            updated_at = greatest(a.updated_at, EXCLUDED.updated_at)
        RETURNING status, recorded_at, source
        """,
        (session_id, student_id, status, now, now),
    )
    current = attendance_data(*(await cursor.fetchone()))
    correction_id = uuid4()
    await db.execute(
        """
        INSERT INTO voiceattend.attendance_corrections (
            id, session_id, student_id, admin_session_id, previous_status, new_status, reason, created_at
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (correction_id, session_id, student_id, admin_id, previous.status, status, reason, now),
    )
    return 201, {"data": {
        "attendance": current,
        "correction": correction_data(correction_id, previous.status, status, reason, now),
    }}
