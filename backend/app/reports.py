"""Admin attendance summaries, corrections and Excel-friendly CSV export."""

import csv
from io import StringIO
from unicodedata import category
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response

from .admin import require_mutation_origin
from .api import NO_STORE, pagination, read_json, utc_string, validation_error
from .events import REPORT, notify
from .operations import IDEMPOTENCY_OPENAPI, idempotency_key, parse_uuid, run_operation
from .reports_store import (
    ReportRow, correct_attendance, participant_history, participant_row, report_rows, report_snapshot, session_snapshot,
)
from .sessions import WIB, AdminSession, session_connection, session_uuid

router = APIRouter(prefix="/api/v1/admin/sessions", tags=["reports"])
CORRECTION_SCOPE = "admin:attendance:correction"


def parse_student_id(value: str) -> UUID:
    try:
        return parse_uuid(value)
    except ValueError:
        raise validation_error("student_id") from None


@router.get("/{session_id}/report")
async def get_report(request: Request, session_id: str, _admin: AdminSession) -> JSONResponse:
    sid = session_uuid(session_id)
    limit, offset = pagination(request)
    query = request.query_params.get("q", "")
    if len(query) > 60 or "\0" in query:
        raise validation_error("q")
    async with report_snapshot(request) as db:
        session, now = await session_snapshot(db, sid)
        rows = await report_rows(db, session, now, query=query, limit=limit + 1, offset=offset)
    return JSONResponse({"data": {
        "session": session.public_data(now),
        "items": [row.to_data() for row in rows[:limit]],
        "next_offset": offset + limit if len(rows) > limit else None,
        "server_now": utc_string(now),
    }}, headers=NO_STORE)


@router.get("/{session_id}/report/{student_id}")
async def get_report_detail(request: Request, session_id: str, student_id: str, _admin: AdminSession) -> JSONResponse:
    sid, student = session_uuid(session_id), parse_student_id(student_id)
    async with report_snapshot(request) as db:
        session, now = await session_snapshot(db, sid)
        row = await participant_row(db, session, now, student)
        history = await participant_history(db, row, sid)
    return JSONResponse({"data": history}, headers=NO_STORE)


def correction_fields(payload: object) -> tuple[str, str]:
    if not isinstance(payload, dict):
        raise validation_error("body")
    status = payload.get("status")
    if status not in ("HADIR", "TIDAK_HADIR"):
        raise validation_error("status")
    value = payload.get("reason")
    reason = value.strip() if isinstance(value, str) else ""
    if not 1 <= len(reason) <= 500 or any(
        character == "\0" or 0xD800 <= ord(character) <= 0xDFFF for character in reason
    ):
        raise validation_error("reason")
    if set(payload) != {"status", "reason"}:
        raise validation_error("body")
    return status, reason


@router.post(
    "/{session_id}/report/{student_id}/corrections",
    status_code=201, openapi_extra=IDEMPOTENCY_OPENAPI,
)
async def post_correction(request: Request, session_id: str, student_id: str, admin: AdminSession) -> JSONResponse:
    require_mutation_origin(request)
    sid, student = session_uuid(session_id), parse_student_id(student_id)
    key = idempotency_key(request)
    status, reason = correction_fields(await read_json(request))
    payload = {"session_id": str(sid), "student_id": str(student), "status": status, "reason": reason}

    async with session_connection(request) as db:
        async def mutate(_operation_id):
            response = await correct_attendance(db, sid, student, admin[0], status, reason)
            await notify(db, REPORT, sid)
            return response

        response_status, body = await run_operation(db, CORRECTION_SCOPE, key, payload, mutate)
    return JSONResponse(body, status_code=response_status, headers=NO_STORE)


def spreadsheet_name(name: str) -> str:
    first = next((character for character in name if not character.isspace() and category(character) not in ("Cc", "Cf")), "")
    if name.startswith(("\t", "\r", "\n")) or first in ("=", "+", "-", "@", "＝", "＋", "－", "＠"):
        return "'" + name
    return name


def encode_report_csv(rows: list[ReportRow]) -> bytes:
    output = StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(("nim", "nama", "status", "waktu_wib", "sumber"))
    for row in rows:
        time_wib = row.recorded_at.astimezone(WIB).isoformat(timespec="seconds") if row.recorded_at else ""
        writer.writerow((row.nim, spreadsheet_name(row.name), row.status or "BELUM_HADIR", time_wib, row.source or ""))
    return output.getvalue().encode("utf-8-sig")


@router.get(
    "/{session_id}/report.csv", response_class=Response,
    responses={200: {
        "content": {"text/csv": {"schema": {"type": "string"}}},
        "headers": {"Content-Disposition": {"schema": {"type": "string"}}},
    }},
)
async def export_report(request: Request, session_id: str, _admin: AdminSession) -> Response:
    sid = session_uuid(session_id)
    async with report_snapshot(request) as db:
        session, now = await session_snapshot(db, sid)
        rows = await report_rows(db, session, now)
    return Response(
        encode_report_csv(rows), media_type="text/csv",
        headers={**NO_STORE, "Content-Disposition": f'attachment; filename="attendance-{sid}.csv"'},
    )
