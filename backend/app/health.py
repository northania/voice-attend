import asyncio

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from .connections import database_status, storage_status

router = APIRouter(prefix="/api/v1/health", tags=["health"])
HEALTH_HEADERS = {"Cache-Control": "no-store"}


@router.get("/live")
async def liveness() -> JSONResponse:
    return JSONResponse({"data": {"status": "ok"}}, headers=HEALTH_HEADERS)


@router.get("", responses={503: {"description": "Kesiapan dependensi belum terkonfirmasi"}})
async def readiness(request: Request) -> JSONResponse:
    database, storage = await asyncio.gather(
        database_status(request.app.state.database),
        storage_status(request.app.state.storage),
    )
    model = request.app.state.model
    stt = request.app.state.stt.status if request.app.state.settings.challenge_key else "not_configured"
    details = {"database": database, "storage": storage, "model": model.status, "stt": stt}
    if database == storage == stt == "ready" and (model.device is None or model.status == "ready"):
        return JSONResponse({"data": {"status": "ok", "details": details}}, headers=HEALTH_HEADERS)
    return JSONResponse(
        {
            "error": {
                "error_code": "SERVICE_UNAVAILABLE",
                "message": "Kesiapan dependensi belum terkonfirmasi.",
                "details": details,
            }
        },
        status_code=503,
        headers=HEALTH_HEADERS,
    )
