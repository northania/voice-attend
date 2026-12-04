import asyncio
import re
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, time
from typing import Annotated, NamedTuple
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import psycopg
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from .admin import require_admin, require_mutation_origin
from .api import APIError, NO_STORE, read_json
from .operations import idempotency_key, parse_uuid, run_operation

router = APIRouter(prefix="/api/v1", tags=["sessions"])
AdminSession = Annotated[tuple[UUID, datetime], Depends(require_admin)]
WIB = ZoneInfo("Asia/Jakarta")
STATUSES = {"scheduled", "active", "closed"}
SESSION_COLUMNS = "id, meeting_number, session_date, starts_at, ends_at, closed_at"
# Shared with future enrollment finalization and verification admission.
SESSION_TIMELINE_LOCK = 0x564F494345415454


class Session(NamedTuple):
    id: UUID
    meeting_number: int
    session_date: date
    starts_at: datetime
    ends_at: datetime
    closed_at: datetime | None

    @property
    def effective_end(self) -> datetime:
        return self.closed_at if self.closed_at is not None else self.ends_at

    def status(self, now: datetime) -> str:
        if self.closed_at is not None:
            return "closed"
        if now < self.starts_at:
            return "scheduled"
        return "active" if now < self.effective_end else "closed"

    def public_data(self, now: datetime) -> dict:
        return {
            "id": str(self.id),
            "meeting_number": self.meeting_number,
            "session_date": self.session_date.isoformat(),
            "starts_at": utc_string(self.starts_at),
            "ends_at": utc_string(self.ends_at),
            "effective_end": utc_string(self.effective_end),
            "status": self.status(now),
        }


def utc_string(timestamp: datetime) -> str:
    return timestamp.astimezone(UTC).isoformat().replace("+00:00", "Z")


def validation_error(field: str, message: str = "Input tidak valid.") -> APIError:
    return APIError(422, "VALIDATION_ERROR", message, details={"field": field})


def not_found() -> APIError:
    return APIError(404, "SESSION_NOT_FOUND", "Sesi tidak ditemukan.")


def session_uuid(value: str) -> UUID:
    try:
        return parse_uuid(value)
    except ValueError:
        raise validation_error("session_id") from None


def pagination(request: Request) -> tuple[int, int]:
    values = []
    for name, default in (("limit", 50), ("offset", 0)):
        raw = request.query_params.get(name)
        if raw is None:
            values.append(default)
            continue
        if not re.fullmatch(r"[0-9]+", raw):
            raise validation_error(name)
        try:
            values.append(int(raw))
        except ValueError:
            raise validation_error(name) from None
    limit, offset = values
    if not 1 <= limit <= 100:
        raise validation_error("limit")
    return limit, offset


def parse_day(value: object) -> date:
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise validation_error("session_date", "Tanggal harus valid dan memakai format YYYY-MM-DD.")


def parse_time(value: object, field: str) -> time:
    if isinstance(value, str) and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
        return time.fromisoformat(value)
    raise validation_error(field, "Jam harus memakai format HH:mm dalam WIB.")


def parse_creation(payload: object) -> tuple[int, date, datetime, datetime]:
    if not isinstance(payload, dict):
        raise validation_error("body")
    meeting = payload.get("meeting_number")
    if type(meeting) is not int or not 1 <= meeting <= 2_147_483_647:
        raise validation_error("meeting_number")
    day = parse_day(payload.get("session_date"))
    start = parse_time(payload.get("start_time"), "start_time")
    end = parse_time(payload.get("end_time"), "end_time")
    if len(payload) != 4:
        raise validation_error("body")
    if end <= start:
        raise validation_error("end_time", "Jam selesai harus sesudah jam mulai pada tanggal yang sama.")
    return meeting, day, datetime.combine(day, start, WIB), datetime.combine(day, end, WIB)


@asynccontextmanager
async def session_connection(request: Request):
    pool = request.app.state.database
    try:
        if pool is None:
            raise APIError(503, "SERVICE_UNAVAILABLE", "Operasi sesi belum dapat dikonfirmasi.")
        async with asyncio.timeout(8), pool.connection() as db:
            yield db
    except (
        psycopg.OperationalError, psycopg.InterfaceError, psycopg.errors.UndefinedTable,
        psycopg.errors.InsufficientPrivilege, OSError, TimeoutError,
    ):
        raise APIError(503, "SERVICE_UNAVAILABLE", "Operasi sesi belum dapat dikonfirmasi.") from None
    except psycopg.Error:
        raise APIError(500, "INTERNAL_ERROR", "Operasi sesi gagal.") from None


async def database_now(db: psycopg.AsyncConnection) -> datetime:
    cursor = await db.execute("SELECT clock_timestamp()")
    return (await cursor.fetchone())[0]


def detail_data(session: Session, now: datetime) -> dict:
    return {"data": {"session": session.public_data(now), "server_now": utc_string(now)}}


@router.get("/sessions")
async def list_sessions(request: Request) -> JSONResponse:
    limit, offset = pagination(request)
    status = request.query_params.get("status")
    if status is not None and status not in STATUSES:
        raise validation_error("status")

    async with session_connection(request) as db:
        cursor = await db.execute(
            f"""
            WITH snapshot AS (SELECT statement_timestamp() AS now)
            SELECT snapshot.now, page.*
            FROM snapshot
            LEFT JOIN LATERAL (
                SELECT {SESSION_COLUMNS}
                FROM voiceattend.sessions
                WHERE %s::text IS NULL OR %s = CASE
                    WHEN closed_at IS NOT NULL THEN 'closed'
                    WHEN starts_at > snapshot.now THEN 'scheduled'
                    WHEN ends_at > snapshot.now THEN 'active'
                    ELSE 'closed'
                END
                ORDER BY starts_at DESC, id
                LIMIT %s OFFSET %s
            ) page ON true
            ORDER BY page.starts_at DESC, page.id
            """,
            (status, status, limit + 1, min(offset, 2**63 - 1)),
        )
        rows = await cursor.fetchall()

    now = rows[0][0]
    items = [Session(*row[1:]).public_data(now) for row in rows[:limit] if row[1] is not None]
    next_offset = offset + limit if len(rows) > limit else None
    return JSONResponse(
        {"data": {"items": items, "next_offset": next_offset, "server_now": utc_string(now)}},
        headers=NO_STORE,
    )


@router.get("/sessions/{session_id}")
async def get_session(request: Request, session_id: str) -> JSONResponse:
    sid = session_uuid(session_id)
    async with session_connection(request) as db:
        cursor = await db.execute(
            f"SELECT statement_timestamp(), {SESSION_COLUMNS} FROM voiceattend.sessions WHERE id = %s",
            (sid,),
        )
        row = await cursor.fetchone()
    if row is None:
        raise not_found()
    return JSONResponse(detail_data(Session(*row[1:]), row[0]), headers=NO_STORE)


async def insert_session(
    db: psycopg.AsyncConnection, meeting: int, day: date, starts_at: datetime, ends_at: datetime,
) -> tuple[int, dict]:
    # The natural key can be locked even before a session row exists. Take the
    # timestamp after waiting for any concurrent creator of the same meeting.
    await db.execute("SELECT pg_advisory_xact_lock(%s, %s)", (day.toordinal(), meeting))
    now = await database_now(db)
    if starts_at <= now:
        raise validation_error("start_time", "Jam mulai harus sesudah waktu server.")
    cursor = await db.execute(
        f"""
        INSERT INTO voiceattend.sessions (id, meeting_number, session_date, starts_at, ends_at, created_at)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT ON CONSTRAINT sessions_date_meeting_unique DO NOTHING
        RETURNING {SESSION_COLUMNS}
        """,
        (uuid4(), meeting, day, starts_at, ends_at, now),
    )
    row = await cursor.fetchone()
    if row is None:
        raise APIError(409, "SESSION_ALREADY_EXISTS", "Nomor pertemuan sudah tersedia pada tanggal tersebut.")
    return 201, detail_data(Session(*row), now)


@router.post("/admin/sessions", status_code=201)
async def create_session(request: Request, _admin: AdminSession) -> JSONResponse:
    require_mutation_origin(request)
    key = idempotency_key(request)
    payload = await read_json(request)
    meeting, day, starts_at, ends_at = parse_creation(payload)
    async with session_connection(request) as db:
        async def mutate():
            return await insert_session(db, meeting, day, starts_at, ends_at)

        status, body = await run_operation(db, "admin:sessions:create", key, payload, mutate)
    return JSONResponse(body, status_code=status, headers=NO_STORE)


async def finish_session(db: psycopg.AsyncConnection, sid: UUID, admin_id: UUID) -> tuple[int, dict]:
    await db.execute("SELECT pg_advisory_xact_lock(%s)", (SESSION_TIMELINE_LOCK,))
    cursor = await db.execute(
        f"SELECT {SESSION_COLUMNS} FROM voiceattend.sessions WHERE id = %s FOR UPDATE", (sid,),
    )
    row = await cursor.fetchone()
    if row is None:
        raise not_found()

    session = Session(*row)
    now = await database_now(db)
    status = session.status(now)
    if status == "scheduled":
        raise APIError(409, "SESSION_NOT_STARTED", "Sesi belum dimulai.")
    if status == "active":
        await db.execute(
            "UPDATE voiceattend.sessions SET closed_at = %s, closed_by = %s WHERE id = %s",
            (now, admin_id, sid),
        )
        session = session._replace(closed_at=now)
    return 200, detail_data(session, now)


@router.post("/admin/sessions/{session_id}/close")
async def close_session(request: Request, session_id: str, admin: AdminSession) -> JSONResponse:
    require_mutation_origin(request)
    key = idempotency_key(request)
    sid = session_uuid(session_id)
    if await read_json(request) != {}:
        raise validation_error("body")

    async with session_connection(request) as db:
        async def mutate():
            return await finish_session(db, sid, admin[0])

        status, body = await run_operation(db, "admin:sessions:close", key, {"session_id": str(sid)}, mutate)
    return JSONResponse(body, status_code=status, headers=NO_STORE)
