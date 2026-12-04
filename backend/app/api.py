import json
import re
from datetime import UTC, datetime
from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

NO_STORE = {"Cache-Control": "no-store"}
MAX_REQUEST_BYTES = 4096


class APIError(Exception):
    def __init__(self, status: int, code: str, message: str, *, details=None, retry_after=None):
        self.status = status
        self.body = {"error_code": code, "message": message, "details": details or {}}
        self.retry_after = retry_after


async def api_error_response(_request: Request, error: APIError) -> JSONResponse:
    headers = dict(NO_STORE)
    if error.retry_after is not None:
        headers["Retry-After"] = str(error.retry_after)
    return JSONResponse({"error": error.body}, status_code=error.status, headers=headers)


async def read_json(request: Request) -> Any:
    media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "application/json":
        raise APIError(415, "UNSUPPORTED_CONTENT_TYPE", "Permintaan harus memakai JSON.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_REQUEST_BYTES:
            raise APIError(400, "INVALID_REQUEST", "Ukuran permintaan tidak valid.")
        data.extend(chunk)
    try:
        return json.loads(data.decode("utf-8"))
    except (ValueError, RecursionError):
        raise APIError(400, "INVALID_REQUEST", "JSON tidak valid.") from None


def utc_string(timestamp: datetime) -> str:
    return timestamp.astimezone(UTC).isoformat().replace("+00:00", "Z")


def validation_error(field: str, message: str = "Input tidak valid.") -> APIError:
    return APIError(422, "VALIDATION_ERROR", message, details={"field": field})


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
