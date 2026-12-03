from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/v1/health", tags=["health"])


@router.get("/live")
async def liveness() -> JSONResponse:
    return JSONResponse({"data": {"status": "ok"}}, headers={"Cache-Control": "no-store"})


@router.get("", status_code=503, responses={503: {"description": "Kesiapan dependensi belum terkonfirmasi"}})
async def readiness(request: Request) -> JSONResponse:
    settings = request.app.state.settings
    return JSONResponse(
        {
            "error": {
                "error_code": "SERVICE_UNAVAILABLE",
                "message": "Kesiapan dependensi belum terkonfirmasi.",
                "details": {
                    "database": "not_checked" if settings.database_url else "not_configured",
                    "storage": (
                        "not_checked"
                        if settings.supabase_url and settings.supabase_storage_key
                        else "not_configured"
                    ),
                    "model": "not_checked",
                },
            }
        },
        status_code=503,
        headers={"Cache-Control": "no-store"},
    )
