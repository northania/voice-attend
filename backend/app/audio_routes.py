from dataclasses import asdict

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .api import APIError, NO_STORE
from .audio import MAX_AUDIO_BYTES, prepare_audio
from .multipart import read_multipart

router = APIRouter(prefix="/api/v1/audio", tags=["audio"])
MAX_BODY_BYTES = 21_000_000


def required_audio(_field: str) -> APIError:
    return APIError(
        422, "VALIDATION_ERROR", "Satu file audio diperlukan.", details={"field": "audio"},
    )


async def read_audio_upload(request: Request) -> bytearray:
    parts = await read_multipart(
        request, audio_fields={"audio"}, text_fields=set(),
        max_body=MAX_BODY_BYTES, max_audio=MAX_AUDIO_BYTES,
        invalid_field=required_audio,
    )
    if "audio" not in parts:
        raise required_audio("audio")
    return parts["audio"]


@router.post(
    "/quality",
    openapi_extra={"requestBody": {
        "required": True,
        "content": {"multipart/form-data": {"schema": {
            "type": "object",
            "required": ["audio"],
            "properties": {"audio": {"type": "string", "format": "binary"}},
        }}},
    }},
)
async def audio_quality(request: Request) -> JSONResponse:
    upload = await read_audio_upload(request)
    _, quality = await prepare_audio(upload)
    return JSONResponse({"data": asdict(quality)}, headers=NO_STORE)
