"""Public and admin invalidation streams."""

import asyncio
import json
from datetime import datetime
from typing import Annotated
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from .admin import require_admin
from .api import APIError, utc_string
from .events import MAX_STREAMS

router = APIRouter(prefix="/api/v1", tags=["realtime"])
HEARTBEAT_SECONDS = 30
SSE_RESPONSES = {
    200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}},
    503: {"description": "REALTIME_UNAVAILABLE"},
}


def unavailable() -> APIError:
    return APIError(503, "REALTIME_UNAVAILABLE", "Kanal realtime belum siap.", retry_after=2)


def frame(name: str, payload: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(payload, separators=(',', ':'))}\n\n"


async def sync_frame(request: Request) -> str:
    async with asyncio.timeout(5), request.app.state.database.connection() as db:
        cursor = await db.execute("SELECT statement_timestamp()")
        (now,) = await cursor.fetchone()
    return frame("sync", {"server_now": utc_string(now)})


class EventResponse(StreamingResponse):
    async def stream_response(self, send) -> None:
        # Close the generator even if the client disconnects while an ASGI send
        # is blocked (the generator is then suspended at yield).
        async def send_with_deadline(message):
            async with asyncio.timeout(5):
                await send(message)

        try:
            await super().stream_response(send_with_deadline)
        finally:
            await self.body_iterator.aclose()


def open_stream(request: Request, admin_id: UUID | None = None) -> EventResponse:
    hub = request.app.state.events
    if not hub.ready or len(hub.subscribers) >= MAX_STREAMS:
        raise unavailable()

    async def stream():
        subscriber = hub.subscribe(admin_id)
        if subscriber is None:
            return
        loop = asyncio.get_running_loop()
        heartbeat = loop.time()
        try:
            yield "retry: 2000\n\n"
            while True:
                remaining = heartbeat - loop.time()
                if remaining <= 0:
                    event = ("sync", {})
                else:
                    try:
                        event = await asyncio.wait_for(subscriber.queue.get(), remaining)
                    except TimeoutError:
                        continue
                if event is None:
                    return
                name, payload = event
                if admin_id is not None:
                    try:
                        await require_admin(request)
                    except APIError as error:
                        if error.status == 401:
                            yield frame("admin.locked", {})
                        return
                if name == "admin.locked":
                    # The committed revocation is authoritative. Ignore stale or
                    # unrelated notifications if PostgreSQL still validates access.
                    # Reconnect because the subscriber queue has been discarded.
                    return
                if name == "sync":
                    yield await sync_frame(request)
                    heartbeat = loop.time() + HEARTBEAT_SECONDS
                else:
                    yield frame(name, payload)
        except (psycopg.Error, OSError, TimeoutError):
            return
        finally:
            hub.unsubscribe(subscriber)

    return EventResponse(
        stream(), media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/events", response_class=StreamingResponse, responses=SSE_RESPONSES)
async def public_events(request: Request) -> EventResponse:
    return open_stream(request)


@router.get("/admin/events", response_class=StreamingResponse, responses=SSE_RESPONSES)
async def admin_events(
    request: Request, session: Annotated[tuple[UUID, datetime], Depends(require_admin)],
) -> EventResponse:
    return open_stream(request, session[0])
