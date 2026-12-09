import asyncio
from collections import deque
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .admin import router as admin_router
from .api import APIError, api_error_response
from .audio_routes import router as audio_router
from .audio_temp import recover_audio_files
from .challenges import router as challenge_router
from .config import Settings
from .connections import open_connections
from .enrollment import router as enrollment_router
from .enrollment_storage import recover_enrollments
from .enrollment_store import EnrollmentStore
from .event_routes import router as event_router
from .events import EventHub, listen
from .health import router as health_router
from .model import ModelService
from .reports import router as reports_router
from .sessions import router as sessions_router
from .stt import STTService
from .verification import router as verification_router
from .verification_store import VerificationStore, recover_verifications


def create_app() -> FastAPI:
    settings = Settings.load()
    model = ModelService(settings.model_device, settings.model_cache_dir)
    stt = STTService(settings.stt_device, settings.stt_cache_dir)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.events = EventHub()
        async with open_connections(settings) as connections:
            app.state.database, app.state.storage = connections
            database, storage = connections
            tasks = [asyncio.create_task(job) for job in (model.initialize(), stt.initialize(), recover_audio_files())]
            if database is not None:
                tasks.append(asyncio.create_task(recover_verifications(VerificationStore(database))))
                tasks.append(asyncio.create_task(listen(database, app.state.events)))
            if database is not None and storage is not None:
                tasks.append(asyncio.create_task(recover_enrollments(EnrollmentStore(database), storage)))
            try:
                yield
            finally:
                app.state.events.offline()
                for task in tasks:
                    task.cancel()
                for task in tasks:
                    with suppress(asyncio.CancelledError):
                        await task

    app = FastAPI(title="VoiceAttend API", lifespan=lifespan)
    app.state.settings = settings
    app.state.model = model
    app.state.stt = stt
    app.state.admin_attempts = deque()
    app.add_exception_handler(APIError, api_error_response)
    if settings.frontend_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.frontend_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["Content-Type", "Idempotency-Key"],
            expose_headers=["Retry-After", "Content-Disposition"],
        )
    app.include_router(health_router)
    app.include_router(admin_router)
    app.include_router(audio_router)
    app.include_router(enrollment_router)
    app.include_router(sessions_router)
    app.include_router(reports_router)
    app.include_router(challenge_router)
    app.include_router(verification_router)
    app.include_router(event_router)
    return app
