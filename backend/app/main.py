from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import Settings
from .connections import open_connections
from .health import router as health_router


def create_app() -> FastAPI:
    settings = Settings.load()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with open_connections(settings) as connections:
            app.state.database, app.state.storage = connections
            yield

    app = FastAPI(title="VoiceAttend API", lifespan=lifespan)
    if settings.frontend_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.frontend_origins,
            allow_credentials=True,
            allow_methods=["GET"],
        )
    app.include_router(health_router)
    return app
