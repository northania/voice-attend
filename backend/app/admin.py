import asyncio
import hashlib
import hmac
import json
import re
import secrets
from collections import deque
from datetime import UTC, datetime
from math import ceil
from time import monotonic
from typing import Annotated
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])
COOKIE_NAME = "va_admin"
COOKIE_PATH = "/api/v1/admin"
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
NO_STORE = {"Cache-Control": "no-store"}
ATTEMPT_LIMIT = 5
ATTEMPT_WINDOW = 60
MAX_REQUEST_BYTES = 4096


class AdminError(Exception):
    def __init__(self, status: int, code: str, message: str, *, details=None, retry_after=None):
        self.status = status
        self.body = {"error_code": code, "message": message, "details": details or {}}
        self.retry_after = retry_after


async def admin_error_response(_request: Request, error: AdminError) -> JSONResponse:
    headers = dict(NO_STORE)
    if error.retry_after is not None:
        headers["Retry-After"] = str(error.retry_after)
    return JSONResponse({"error": error.body}, status_code=error.status, headers=headers)


def require_mutation_origin(request: Request) -> None:
    url = request.url
    allowed = {*request.app.state.settings.frontend_origins, f"{url.scheme}://{url.netloc}"}
    origins = request.headers.getlist("origin")
    if (
        len(origins) != 1
        or origins[0] not in allowed
        or (url.scheme != "https" and url.hostname not in LOOPBACK_HOSTS)
    ):
        raise AdminError(403, "ORIGIN_FORBIDDEN", "Origin permintaan tidak diizinkan.")


async def read_code(request: Request) -> bytes:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise AdminError(415, "UNSUPPORTED_CONTENT_TYPE", "Permintaan harus memakai JSON.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_REQUEST_BYTES:
            raise AdminError(400, "INVALID_REQUEST", "Ukuran permintaan tidak valid.")
        data.extend(chunk)
    try:
        payload = json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        raise AdminError(400, "INVALID_REQUEST", "JSON tidak valid.") from None
    code = payload.get("code") if isinstance(payload, dict) else None
    if isinstance(code, str) and 1 <= len(code) <= 128 and code.strip():
        try:
            return code.encode("utf-8")
        except UnicodeEncodeError:
            pass
    raise AdminError(422, "VALIDATION_ERROR", "Kode harus berisi 1–128 karakter.", details={"field": "code"})


def check_code(attempts: deque[float], supplied: bytes, configured: str) -> None:
    now = monotonic()
    while attempts and now - attempts[0] >= ATTEMPT_WINDOW:
        attempts.popleft()
    if len(attempts) >= ATTEMPT_LIMIT:
        raise AdminError(
            429, "TOO_MANY_ATTEMPTS", "Terlalu banyak percobaan kode.",
            retry_after=ceil(ATTEMPT_WINDOW - (now - attempts[0])),
        )
    expected_hash = hashlib.sha256(configured.encode("utf-8")).digest()
    if not hmac.compare_digest(hashlib.sha256(supplied).digest(), expected_hash):
        attempts.append(now)
        raise AdminError(401, "INVALID_ADMIN_CODE", "Kode admin keliru.")


def cookie_token(request: Request) -> str | None:
    token = request.cookies.get(COOKIE_NAME, "")
    return token if re.fullmatch(r"[A-Za-z0-9_-]{43}", token) else None


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode("ascii")).digest()


def database_unavailable() -> AdminError:
    return AdminError(503, "SERVICE_UNAVAILABLE", "Akses admin belum dapat dikonfirmasi.")


async def session_query(request: Request, sql: str, params: tuple) -> tuple | None:
    database = request.app.state.database
    if database is None:
        raise database_unavailable()
    try:
        async with asyncio.timeout(5), database.connection() as connection:
            cursor = await connection.execute(sql, params)
            return await cursor.fetchone()
    except (psycopg.Error, TimeoutError, OSError):
        raise database_unavailable() from None


async def find_session(request: Request, token: str) -> tuple[UUID, datetime] | None:
    return await session_query(
        request,
        """
        SELECT id, expires_at FROM voiceattend.admin_sessions
        WHERE token_hash = %s AND revoked_at IS NULL AND expires_at > statement_timestamp()
        """,
        (token_hash(token),),
    )


async def require_admin(request: Request) -> tuple[UUID, datetime]:
    """Return the active panel session for protected endpoints."""
    token = cookie_token(request)
    if request.app.state.settings.admin_code and token:
        session = await find_session(request, token)
        if session is not None:
            return session
    raise AdminError(401, "ADMIN_ACCESS_REQUIRED", "Akses dosen diperlukan.")


def access_response(expires_at: datetime) -> JSONResponse:
    return JSONResponse(
        {"data": {"active": True, "expires_at": expires_at.astimezone(UTC).isoformat().replace("+00:00", "Z")}},
        headers=NO_STORE,
    )


def cookie_attributes(request: Request) -> dict:
    return {"path": COOKIE_PATH, "httponly": True, "secure": request.url.scheme == "https", "samesite": "strict"}


@router.post("/access", dependencies=[Depends(require_mutation_origin)])
async def open_access(request: Request) -> JSONResponse:
    configured = request.app.state.settings.admin_code
    if not configured:
        raise AdminError(503, "SERVICE_UNAVAILABLE", "Akses dosen belum dikonfigurasi.")
    supplied = await read_code(request)
    check_code(request.app.state.admin_attempts, supplied, configured)

    token = cookie_token(request)
    session = await find_session(request, token) if token else None
    if session is not None:
        _, expires_at = session
    else:
        token = secrets.token_urlsafe(32)
        row = await session_query(
            request,
            """
            INSERT INTO voiceattend.admin_sessions (id, token_hash, created_at, expires_at)
            VALUES (%s, %s, statement_timestamp(), statement_timestamp() + interval '8 hours')
            RETURNING expires_at
            """,
            (uuid4(), token_hash(token)),
        )
        if row is None:
            raise database_unavailable()
        (expires_at,) = row

    response = access_response(expires_at)
    response.set_cookie(COOKIE_NAME, token, expires=expires_at.astimezone(UTC), **cookie_attributes(request))
    return response


@router.get("/access")
async def get_access(session: Annotated[tuple[UUID, datetime], Depends(require_admin)]) -> JSONResponse:
    return access_response(session[1])


@router.delete("/access", status_code=204, dependencies=[Depends(require_mutation_origin)])
async def lock_access(request: Request) -> Response:
    token = cookie_token(request)
    if token:
        await session_query(
            request,
            """
            UPDATE voiceattend.admin_sessions
            SET revoked_at = greatest(created_at, clock_timestamp())
            WHERE token_hash = %s AND revoked_at IS NULL AND expires_at > clock_timestamp()
            RETURNING id
            """,
            (token_hash(token),),
        )
    response = Response(status_code=204, headers=NO_STORE)
    response.delete_cookie(COOKIE_NAME, **cookie_attributes(request))
    return response
