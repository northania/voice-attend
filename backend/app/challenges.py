"""Issuance and single-use admission for spoken attendance challenges."""

from datetime import datetime, timedelta
from secrets import randbelow, token_bytes
from uuid import UUID, uuid4

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .api import APIError, NO_STORE, read_json, utc_string, validation_error
from .operations import IDEMPOTENCY_OPENAPI, ResponseData, idempotency_key, in_progress, parse_uuid, run_operation
from .sessions import (
    SESSION_COLUMNS, SESSION_TIMELINE_LOCK, Session, database_now, not_found, session_connection, session_uuid,
)
from .stt import stt_unavailable

ISSUE_SCOPE = "public:spoken-challenge:issue"
CODE_VERSION = b"\x01"
router = APIRouter(prefix="/api/v1/sessions", tags=["verification"])


def code_context(challenge: UUID, session: UUID, student: UUID) -> bytes:
    return b"voiceattend:spoken-challenge:" + CODE_VERSION + challenge.bytes + session.bytes + student.bytes


def encrypt_code(key: bytes | None, code: str, challenge: UUID, session: UUID, student: UUID) -> bytes:
    if key is None:
        raise stt_unavailable()
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        nonce = token_bytes(12)
        ciphertext = AESGCM(key).encrypt(nonce, code.encode("ascii"), code_context(challenge, session, student))
        return CODE_VERSION + nonce + ciphertext
    except (ValueError, ImportError):
        raise stt_unavailable() from None


def decrypt_code(key: bytes | None, envelope: bytes | None, challenge: UUID, session: UUID, student: UUID) -> str:
    if key is None or envelope is None or envelope[:1] != CODE_VERSION:
        raise stt_unavailable()
    try:
        from cryptography.exceptions import InvalidTag
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError:
        raise stt_unavailable() from None
    try:
        plaintext = AESGCM(key).decrypt(envelope[1:13], envelope[13:], code_context(challenge, session, student))
        return plaintext.decode("ascii")
    except (InvalidTag, ValueError):
        raise stt_unavailable() from None


def parse_identifier(value: object, field: str) -> UUID:
    if isinstance(value, str):
        try:
            return parse_uuid(value)
        except ValueError:
            pass
    raise validation_error(field)


def inactive_session() -> APIError:
    return APIError(409, "SESSION_NOT_ACTIVE", "Sesi absensi tidak aktif.")


async def eligible_session(db, session_id: UUID, student_id: UUID) -> Session:
    # Shares the timeline lock with close and enrollment finalization.
    await db.execute("SELECT pg_advisory_xact_lock(%s)", (SESSION_TIMELINE_LOCK,))
    cursor = await db.execute(f"SELECT {SESSION_COLUMNS} FROM voiceattend.sessions WHERE id = %s", (session_id,))
    row = await cursor.fetchone()
    if row is None:
        raise not_found()
    session = Session(*row)
    now = await database_now(db)
    if session.status(now) != "active":
        raise inactive_session()
    cursor = await db.execute(
        "SELECT 1 FROM voiceattend.students WHERE id = %s AND registered_at <= %s AND registered_at < %s",
        (student_id, now, session.effective_end),
    )
    if await cursor.fetchone() is None:
        raise APIError(404, "STUDENT_NOT_FOUND", "Mahasiswa tidak ditemukan untuk sesi ini.")
    return session


async def issue(db, operation_id: UUID, session_id: UUID, student_id: UUID, encryption_key: bytes) -> ResponseData:
    session = await eligible_session(db, session_id, student_id)
    now = await database_now(db)
    if session.status(now) != "active":
        raise inactive_session()
    challenge = uuid4()
    expiry = min(now + timedelta(minutes=2), session.effective_end)
    envelope = encrypt_code(encryption_key, f"{randbelow(1_000_000):06d}", challenge, session_id, student_id)
    await db.execute(
        """
        UPDATE voiceattend.spoken_challenges SET state = 'superseded'
        WHERE session_id = %s AND student_id = %s AND state = 'issued'
        """,
        (session_id, student_id),
    )
    await db.execute(
        """
        INSERT INTO voiceattend.spoken_challenges
            (id, session_id, student_id, issued_at, expires_at, state, issue_operation_id, code_envelope)
        VALUES (%s, %s, %s, %s, %s, 'issued', %s, %s)
        """,
        (challenge, session_id, student_id, now, expiry, operation_id, envelope),
    )
    # api_operations never contains the plaintext (including on replay).
    return 201, {"data": {"challenge_id": str(challenge), "expires_at": utc_string(expiry), "server_now": utc_string(now)}}


async def claim(
    db, challenge_id: UUID, session_id: UUID, student_id: UUID, operation_id: UUID, deadline: datetime,
) -> tuple[datetime, bytes | None]:
    session = await eligible_session(db, session_id, student_id)
    cursor = await db.execute(
        """
        SELECT state, expires_at, code_envelope FROM voiceattend.spoken_challenges
        WHERE id = %s AND session_id = %s AND student_id = %s FOR UPDATE
        """,
        (challenge_id, session_id, student_id),
    )
    row = await cursor.fetchone()
    if row is None:
        raise APIError(404, "CHALLENGE_NOT_FOUND", "Tantangan tidak ditemukan untuk pilihan ini.")
    state, expiry, envelope = row
    now = await database_now(db)
    if now >= deadline:
        raise in_progress()
    if session.status(now) != "active":
        raise inactive_session()
    if state == "superseded":
        raise APIError(409, "CHALLENGE_SUPERSEDED", "Tantangan sudah diganti.")
    if state == "claimed":
        raise APIError(409, "CHALLENGE_ALREADY_CLAIMED", "Tantangan sudah digunakan.")
    if now >= expiry:
        raise APIError(409, "CHALLENGE_EXPIRED", "Waktu pengiriman tantangan habis.")
    updated = await db.execute(
        """
        UPDATE voiceattend.spoken_challenges SET state = 'claimed', claimed_operation_id = %s
        WHERE id = %s AND state = 'issued'
        """,
        (operation_id, challenge_id),
    )
    if updated.rowcount != 1:
        raise in_progress()
    return now, envelope


async def purge_expired_codes(db):
    # Issue and submit have separate replay clocks. Do not clear a code if
    # an admitted operation can still recover, even after the issue window.
    await db.execute(
        """
        WITH expired AS (
            SELECT c.id FROM voiceattend.spoken_challenges c
            JOIN voiceattend.api_operations issued ON issued.id = c.issue_operation_id
            LEFT JOIN voiceattend.api_operations claimed ON claimed.id = c.claimed_operation_id
            WHERE c.code_envelope IS NOT NULL AND c.expires_at <= statement_timestamp()
                AND issued.expires_at <= statement_timestamp()
                AND (claimed.id IS NULL OR claimed.expires_at <= statement_timestamp())
            ORDER BY c.expires_at LIMIT 32 FOR UPDATE OF c SKIP LOCKED
        )
        UPDATE voiceattend.spoken_challenges SET code_envelope = NULL WHERE id IN (SELECT id FROM expired)
        """,
    )


@router.post(
    "/{session_id}/spoken-challenges", status_code=201,
    openapi_extra={**IDEMPOTENCY_OPENAPI, "requestBody": {
        "required": True, "content": {"application/json": {"schema": {
            "type": "object", "required": ["student_id"], "additionalProperties": False,
            "properties": {"student_id": {"type": "string", "format": "uuid"}},
        }}},
    }},
)
async def post_challenge(request: Request, session_id: str) -> JSONResponse:
    sid = session_uuid(session_id)
    key = idempotency_key(request)
    payload = await read_json(request)
    if not isinstance(payload, dict) or set(payload) - {"student_id"}:
        raise validation_error("body")
    student = parse_identifier(payload.get("student_id"), "student_id")
    encryption_key = request.app.state.settings.challenge_key
    async with session_connection(request) as db:
        async def mutate(operation_id):
            if request.app.state.stt.status != "ready" or encryption_key is None:
                raise stt_unavailable()
            return await issue(db, operation_id, sid, student, encryption_key)

        status, body = await run_operation(db, ISSUE_SCOPE, key, {
            "session_id": str(sid), "student_id": str(student),
        }, mutate, referenced=True)
        if status == 201:
            challenge_id = UUID(body["data"]["challenge_id"])
            cursor = await db.execute("SELECT code_envelope FROM voiceattend.spoken_challenges WHERE id = %s", (challenge_id,))
            row = await cursor.fetchone()
            code = decrypt_code(encryption_key, row[0] if row else None, challenge_id, sid, student)
            body = {"data": {**body["data"], "code": code}}
    return JSONResponse(body, status_code=status, headers=NO_STORE)
