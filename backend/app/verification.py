"""Public verification for a selected student and attendance session."""

import asyncio
import hashlib
from contextlib import suppress
from uuid import UUID

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .api import APIError, NO_STORE, validation_error
from .audio import MAX_AUDIO_BYTES, prepare_audio
from .audio_routes import MAX_BODY_BYTES
from .challenges import decrypt_code, parse_identifier
from .model import ModelInferenceError, ModelUnavailable
from .multipart import multipart_request_body, read_multipart
from .operations import IDEMPOTENCY_OPENAPI, idempotency_key
from .sessions import session_uuid
from .spoken_challenge import matches_code
from .verification_score import score_profiles
from .verification_store import VerificationStore, verification_unavailable

router = APIRouter(prefix="/api/v1/sessions", tags=["verification"])


def parse_text_identifier(value: bytes, field: str) -> UUID:
    try:
        return parse_identifier(value.decode("ascii"), field)
    except UnicodeError:
        raise validation_error(field) from None


def fingerprint(session_id: UUID, student_id: UUID, challenge_id: UUID, audio: bytearray) -> bytes:
    digest = hashlib.sha256(session_id.bytes + student_id.bytes + challenge_id.bytes)
    digest.update(audio)
    return digest.digest()


@router.post(
    "/{session_id}/verifications",
    openapi_extra={
        **IDEMPOTENCY_OPENAPI,
        "requestBody": multipart_request_body(("audio",), {
            "student_id": {"type": "string", "format": "uuid"},
            "challenge_id": {"type": "string", "format": "uuid"},
        }),
    },
)
async def verify_attendance(request: Request, session_id: str) -> JSONResponse:
    sid = session_uuid(session_id)
    key = idempotency_key(request)
    parts = await read_multipart(
        request, audio_fields={"audio"}, text_fields={"student_id", "challenge_id"},
        max_body=MAX_BODY_BYTES, max_audio=MAX_AUDIO_BYTES, invalid_field=validation_error,
    )
    student_id = parse_text_identifier(parts.get("student_id", b""), "student_id")
    challenge_id = parse_text_identifier(parts.get("challenge_id", b""), "challenge_id")
    if "audio" not in parts:
        raise validation_error("audio")
    audio = parts["audio"]

    store = VerificationStore(request.app.state.database)
    reservation = await store.reserve(key, await asyncio.to_thread(fingerprint, sid, student_id, challenge_id, audio))
    if isinstance(reservation, tuple):
        status, body = reservation
        return JSONResponse(body, status_code=status, headers=NO_STORE)

    quality = None
    code_check = "not_run"
    try:
        attempt = await store.admit(reservation, sid, student_id, challenge_id)
        samples, quality = await prepare_audio(audio)
        decision = None
        if quality.accepted:
            expected = decrypt_code(request.app.state.settings.challenge_key, attempt.code_envelope, challenge_id, sid, student_id)
            observed = await request.app.state.stt.code(samples)
            if observed is None:
                code_check = "unreadable"
            elif matches_code(observed, expected):
                code_check = "matched"
            else:
                code_check = "mismatch"
        if code_check == "matched":
            try:
                embedding = await request.app.state.model.embedding(samples)
                profiles = await store.profiles()
                decision = await asyncio.to_thread(score_profiles, embedding, student_id, profiles)
            except (ModelUnavailable, ModelInferenceError):
                raise verification_unavailable() from None
        body = await store.complete(reservation, attempt, sid, student_id, quality, decision, code_check)
    except APIError as error:
        if error.body["error_code"] == "REQUEST_IN_PROGRESS":
            raise
        if error.status >= 500:
            failure = error if error.body["error_code"] in {"STT_UNAVAILABLE", "STT_BUSY"} else verification_unavailable()
            with suppress(APIError):
                await store.fail(reservation, failure, quality, code_matched=code_check == "matched")
            raise failure from None
        await store.fail(reservation, error, quality)
        raise

    return JSONResponse(body, headers=NO_STORE)
