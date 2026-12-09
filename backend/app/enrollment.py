"""Public voice enrollment and the minimal student picker."""

import asyncio
import hashlib
import io
import json
import re
import wave
from dataclasses import dataclass

import numpy as np
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .api import APIError, NO_STORE, pagination, validation_error
from .audio import MAX_AUDIO_BYTES, SAMPLE_RATE, Samples, prepare_audio
from .connections import storage_status
from .enrollment_speech import PROMPTS, speech_issue, words
from .enrollment_storage import upload_recording
from .enrollment_store import EnrollmentStore, Recording, enrollment_unavailable
from .model import ModelInferenceError, ModelUnavailable
from .multipart import multipart_request_body, read_multipart
from .operations import IDEMPOTENCY_OPENAPI, Reservation, idempotency_key

router = APIRouter(prefix="/api/v1", tags=["enrollment"])
MAX_BODY_BYTES = 61_000_000
AUDIO_FIELDS = ("audio_1", "audio_2", "audio_3")
TEXT_FIELDS = {"name", "nim", "consent_accepted", "consent_version"}
CONSENT_VERSION = "demo-v1"
CONSENT_TEXT = (
    "Saya setuju profil suara saya digunakan untuk verifikasi kehadiran pada demo VoiceAttend. "
    "Saya setuju tiga rekaman suara saya disimpan di penyimpanan privat selama proyek demo "
    "untuk eksperimen model."
)


@dataclass(frozen=True)
class EnrollmentForm:
    name: str
    nim: str
    consent_version: str
    clips: tuple[bytearray, ...]


def field_text(parts: dict[str, bytearray], field: str) -> str:
    if field not in parts:
        raise validation_error(field)
    try:
        text = parts[field].decode("utf-8")
    except UnicodeDecodeError:
        raise validation_error(field) from None
    if "\0" in text:
        raise validation_error(field)
    return text


async def read_enrollment(request: Request) -> EnrollmentForm:
    parts = await read_multipart(
        request, audio_fields=set(AUDIO_FIELDS), text_fields=TEXT_FIELDS,
        max_body=MAX_BODY_BYTES, max_audio=MAX_AUDIO_BYTES, invalid_field=validation_error,
    )
    name = field_text(parts, "name").strip()
    if not 1 <= len(name) <= 60:
        raise validation_error("name")
    if not words(name):
        raise validation_error("name", "Nama harus memuat huruf atau angka yang dapat diucapkan.")
    nim = field_text(parts, "nim")
    if not re.fullmatch(r"[0-9]{10}", nim):
        raise validation_error("nim")
    if parts.get("consent_accepted") != b"true":
        raise APIError(422, "CONSENT_REQUIRED", "Persetujuan harus diberikan.")
    version = field_text(parts, "consent_version")
    for field in AUDIO_FIELDS:
        if field not in parts:
            raise validation_error(field)
    return EnrollmentForm(name, nim, version, tuple(parts[field] for field in AUDIO_FIELDS))


def fingerprint(form: EnrollmentForm) -> bytes:
    canonical = {
        "name": form.name,
        "nim": form.nim,
        "consent_accepted": True,
        "consent_version": form.consent_version,
        "audio": [hashlib.sha256(clip).hexdigest() for clip in form.clips],
    }
    return hashlib.sha256(json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode()).digest()


def encode_wav(samples: Samples, key: str, duration_ms: int) -> tuple[Recording, bytes]:
    pcm = np.clip(np.rint(np.clip(samples, -1, 1) * 32768), -32768, 32767).astype("<i2")
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        wav.writeframes(pcm.tobytes())
    data = output.getvalue()
    return Recording(key, len(data), duration_ms, hashlib.sha256(data).hexdigest()), data


async def prepare_clips(form: EnrollmentForm):
    prepared = []
    issues = {}
    for slot, clip in zip(PROMPTS, form.clips, strict=True):
        try:
            samples, quality = await prepare_audio(clip)
        except APIError as error:
            code = error.body["error_code"]
            if code in {"AUDIO_UNREADABLE", "AUDIO_FORMAT_UNSUPPORTED"}:
                raise APIError(error.status, code, error.body["message"], details={"slots": {slot: [code]}}) from None
            raise
        if not quality.accepted:
            issues[slot] = quality.issues
        prepared.append((samples, quality.duration_ms))
    if issues:
        raise APIError(
            422, "AUDIO_QUALITY_FAILED", "Satu atau lebih rekaman belum lolos pemeriksaan kualitas.",
            details={"slots": issues},
        )
    return prepared


async def save_enrollment(
    request: Request, store: EnrollmentStore, attempt: Reservation, form: EnrollmentForm,
) -> dict:
    if form.consent_version != CONSENT_VERSION:
        raise APIError(
            409, "CONSENT_VERSION_MISMATCH", "Tampilkan naskah persetujuan terbaru.",
            details={"consent_version": CONSENT_VERSION},
        )
    await store.assert_new_nim(form.nim)
    prepared = await prepare_clips(form)
    issues = {}
    for slot, (samples, _) in zip(PROMPTS, prepared, strict=True):
        await store.renew(attempt)
        transcript = await request.app.state.stt.transcribe(samples)
        issue = speech_issue(slot, transcript)
        if issue:
            issues[slot] = [issue]
    if issues:
        raise APIError(
            422, "AUDIO_SPEECH_MISMATCH", "Ucapan pada satu atau lebih rekaman belum sesuai panduan.",
            details={"slots": issues},
        )

    await store.renew(attempt)
    try:
        vector = await request.app.state.model.voiceprint(tuple(samples for samples, _ in prepared))
    except (ModelUnavailable, ModelInferenceError):
        raise enrollment_unavailable() from None

    client = request.app.state.storage
    if client is None or await storage_status(client) != "ready":
        raise enrollment_unavailable()

    prefix = f"enrollments/{attempt.id}/{attempt.fence}"
    keys = tuple(f"{prefix}/K{index:02}.wav" for index in range(1, 4))
    await store.renew(attempt, keys)

    recordings = []
    for key, (samples, duration_ms) in zip(keys, prepared, strict=True):
        recording, data = await asyncio.to_thread(encode_wav, samples, key, duration_ms)
        await store.renew(attempt)
        await upload_recording(client, key, data)
        recordings.append(recording)

    return await store.finalize(
        attempt, name=form.name, nim=form.nim, consent_version=form.consent_version,
        consent_text=CONSENT_TEXT, vector=vector.tolist(), recordings=recordings,
    )


@router.post(
    "/enrollments", status_code=201,
    openapi_extra={
        **IDEMPOTENCY_OPENAPI,
        "requestBody": multipart_request_body(AUDIO_FIELDS, {
            "name": {"type": "string", "minLength": 1, "maxLength": 60},
            "nim": {"type": "string", "pattern": "^[0-9]{10}$"},
            "consent_accepted": {"type": "string", "enum": ["true"]},
            "consent_version": {"type": "string", "enum": [CONSENT_VERSION]},
        }),
    },
)
async def enroll(request: Request) -> JSONResponse:
    key = idempotency_key(request)
    form = await read_enrollment(request)
    store = EnrollmentStore(request.app.state.database)
    attempt = await store.reserve(key, await asyncio.to_thread(fingerprint, form))
    if isinstance(attempt, tuple):
        status, body = attempt
        return JSONResponse(body, status_code=status, headers=NO_STORE)

    try:
        result = await save_enrollment(request, store, attempt, form)
    except APIError as error:
        if error.status >= 500 and error.body["error_code"] not in {"STT_BUSY", "STT_UNAVAILABLE"}:
            failure = enrollment_unavailable()
        elif error.body["error_code"] == "REQUEST_IN_PROGRESS":
            raise
        else:
            failure = error
        # If the final commit succeeded but acknowledgement was lost, this
        # fenced update cannot change the already committed response.
        await store.finish_failure(attempt, failure)
        raise failure from None

    return JSONResponse(result, status_code=201, headers=NO_STORE)


@router.get("/enrollments/prompts")
async def enrollment_prompts() -> JSONResponse:
    return JSONResponse({"data": {"slots": [
        {"code": code, "template": template} for code, template in PROMPTS.items()
    ]}}, headers=NO_STORE)


@router.get("/students")
async def list_students(request: Request) -> JSONResponse:
    limit, offset = pagination(request)
    query = request.query_params.get("q", "")
    if len(query) > 60 or "\0" in query:
        raise validation_error("q")
    store = EnrollmentStore(request.app.state.database)
    try:
        async with store.connection() as db:
            cursor = await db.execute(
                """
                SELECT id, nim, name FROM voiceattend.students
                WHERE strpos(lower(name), lower(%s)) > 0 OR strpos(nim, %s) > 0
                ORDER BY name, nim, id LIMIT %s OFFSET %s
                """,
                (query, query, limit + 1, min(offset, 2**63 - 1)),
            )
            rows = await cursor.fetchall()
    except APIError:
        raise APIError(503, "SERVICE_UNAVAILABLE", "Daftar mahasiswa belum tersedia.") from None
    return JSONResponse({"data": {
        "items": [{"id": str(sid), "nim": nim, "name": name} for sid, nim, name in rows[:limit]],
        "next_offset": offset + limit if len(rows) > limit else None,
    }}, headers=NO_STORE)
