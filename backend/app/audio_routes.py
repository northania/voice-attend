from dataclasses import asdict

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from python_multipart import MultipartParser
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import parse_options_header

from .api import APIError, NO_STORE
from .audio import MAX_AUDIO_BYTES, audio_too_large, prepare_audio

router = APIRouter(prefix="/api/v1/audio", tags=["audio"])
MAX_BODY_BYTES = 21_000_000
MAX_HEADER_BYTES = 8192


def required_audio() -> APIError:
    return APIError(
        422, "VALIDATION_ERROR", "Satu file audio diperlukan.", details={"field": "audio"},
    )


def invalid_multipart() -> APIError:
    return APIError(400, "INVALID_REQUEST", "Body multipart tidak valid.")


async def read_audio_upload(request: Request) -> bytearray:
    content_type, options = parse_options_header(request.headers.get("content-type"))
    if content_type.lower() != b"multipart/form-data":
        raise APIError(415, "UNSUPPORTED_CONTENT_TYPE", "Permintaan harus memakai multipart/form-data.")
    boundary = options.get(b"boundary", b"")
    if not 1 <= len(boundary) <= 70 or b"\r" in boundary or b"\n" in boundary:
        raise invalid_multipart()

    raw_length = request.headers.get("content-length")
    if raw_length is not None:
        if not raw_length.isascii() or not raw_length.isdecimal() or len(raw_length) > 20:
            raise invalid_multipart()
        if int(raw_length) > MAX_BODY_BYTES:
            raise audio_too_large()

    upload = bytearray()
    header_field = bytearray()
    header_value = bytearray()
    part_count = header_bytes = 0
    disposition = None
    complete = False

    def on_part_begin():
        nonlocal part_count
        part_count += 1
        if part_count != 1:
            raise required_audio()

    def append_header(buffer, data, start, end):
        nonlocal header_bytes
        header_bytes += end - start
        if header_bytes > MAX_HEADER_BYTES:
            raise invalid_multipart()
        buffer.extend(memoryview(data)[start:end])

    def on_header_end():
        nonlocal disposition
        if header_field.lower() == b"content-disposition":
            if disposition is not None:
                raise invalid_multipart()
            disposition = parse_options_header(bytes(header_value))
        header_field.clear()
        header_value.clear()

    def on_headers_finished():
        if disposition is None:
            raise required_audio()
        kind, fields = disposition
        if kind.lower() != b"form-data" or fields.get(b"name") != b"audio" or b"filename" not in fields:
            raise required_audio()

    def on_part_data(data, start, end):
        if len(upload) + end - start > MAX_AUDIO_BYTES:
            raise audio_too_large()
        upload.extend(memoryview(data)[start:end])

    def on_end():
        nonlocal complete
        complete = True

    parser = MultipartParser(boundary, {
        "on_part_begin": on_part_begin,
        "on_header_field": lambda *args: append_header(header_field, *args),
        "on_header_value": lambda *args: append_header(header_value, *args),
        "on_header_end": on_header_end,
        "on_headers_finished": on_headers_finished,
        "on_part_data": on_part_data,
        "on_end": on_end,
    })
    received = 0
    try:
        async for chunk in request.stream():
            received += len(chunk)
            if received > MAX_BODY_BYTES:
                raise audio_too_large()
            parser.write(chunk)
        parser.finalize()
    except MultipartParseError:
        raise invalid_multipart() from None
    if not complete:
        raise invalid_multipart()
    if part_count != 1:
        raise required_audio()
    return upload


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
