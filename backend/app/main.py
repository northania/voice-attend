from collections import deque
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .admin import router as admin_router
from .api import APIError, api_error_response
from .config import Settings
from .connections import open_connections
from .health import router as health_router
from .sessions import router as sessions_router


def create_app() -> FastAPI:
    settings = Settings.load()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with open_connections(settings) as connections:
            app.state.database, app.state.storage = connections
            yield

    app = FastAPI(title="VoiceAttend API", lifespan=lifespan)
    app.state.settings = settings
    app.state.admin_attempts = deque()
    app.add_exception_handler(APIError, api_error_response)
    if settings.frontend_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.frontend_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["Content-Type", "Idempotency-Key"],
            expose_headers=["Retry-After"],
        )
    app.include_router(health_router)
    app.include_router(admin_router)
    app.include_router(sessions_router)
    return app
