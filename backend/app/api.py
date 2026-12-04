import json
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
