"""Read named multipart fields with independent body, upload and field limits."""

from collections.abc import Callable

from fastapi import Request
from python_multipart import MultipartParser
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import parse_options_header

from .api import APIError
from .audio import audio_too_large

MAX_HEADER_BYTES = 8192
MAX_TEXT_BYTES = 1024


def multipart_request_body(audio_fields: tuple[str, ...], text_fields: dict | None = None) -> dict:
    properties = {
        **(text_fields or {}),
        **{field: {"type": "string", "format": "binary"} for field in audio_fields},
    }
    return {
        "required": True,
        "content": {"multipart/form-data": {"schema": {
            "type": "object", "required": sorted(properties),
            "properties": properties, "additionalProperties": False,
        }}},
    }


def invalid_multipart() -> APIError:
    return APIError(400, "INVALID_REQUEST", "Body multipart tidak valid.")


async def read_multipart(
    request: Request, *, audio_fields: set[str], text_fields: set[str],
    max_body: int, max_audio: int, invalid_field: Callable[[str], APIError],
) -> dict[str, bytearray]:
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
        if int(raw_length) > max_body:
            raise audio_too_large()

    fields = {name.encode(): name for name in audio_fields | text_fields}
    values: dict[str, bytearray] = {}
    header_field = bytearray()
    header_value = bytearray()
    header_bytes = 0
    disposition = None
    field = ""
    complete = False

    def on_part_begin():
        nonlocal disposition, header_bytes
        disposition = None
        header_bytes = 0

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
        nonlocal field
        if disposition is None:
            raise invalid_field("body")
        kind, parameters = disposition
        field = fields.get(parameters.get(b"name"), "")
        if kind.lower() != b"form-data" or not field or field in values:
            raise invalid_field(field or "body")
        if (b"filename" in parameters) != (field in audio_fields):
            raise invalid_field(field)
        values[field] = bytearray()

    def on_part_data(data, start, end):
        buffer = values[field]
        if field in audio_fields:
            if len(buffer) + end - start > max_audio:
                raise audio_too_large()
        elif len(buffer) + end - start > MAX_TEXT_BYTES:
            raise invalid_field(field)
        buffer.extend(memoryview(data)[start:end])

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
            if received > max_body:
                raise audio_too_large()
            parser.write(chunk)
        parser.finalize()
    except MultipartParseError:
        raise invalid_multipart() from None
    if not complete:
        raise invalid_multipart()
    return values
