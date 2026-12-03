from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import Settings
from .health import router as health_router


def create_app() -> FastAPI:
    settings = Settings.load()
    app = FastAPI(title="VoiceAttend API")
    app.state.settings = settings
    if settings.frontend_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.frontend_origins,
            allow_credentials=True,
            allow_methods=["GET"],
        )
    app.include_router(health_router)
    return app
