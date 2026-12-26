"""Stream SSE dos eventos da aplicação."""

import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.api.deps import get_event_bus
from app.services.events import Event, EventBus

router = APIRouter(prefix="/api/events", tags=["events"])

KEEPALIVE_SECONDS = 15.0


def format_sse(event: Event) -> str:
    # `json.dumps` escapa quebras de linha (e não ASCII): sempre uma linha `data:`.
    data = {**event.data, "type": event.type, "timestamp": event.timestamp}
    return f"event: {event.type}\ndata: {json.dumps(data, default=str)}\n\n"


async def event_stream(bus: EventBus, keepalive: float) -> AsyncIterator[str]:
    with bus.subscribe() as queue:
        yield ": connected\n\n"
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), keepalive)
            except TimeoutError:
                yield ": keep-alive\n\n"
                continue
            if event is None:  # aplicação encerrando
                return
            yield format_sse(event)


@router.get("")
async def events(
    request: Request, bus: EventBus = Depends(get_event_bus)
) -> StreamingResponse:
    keepalive = getattr(request.app.state, "sse_keepalive_seconds", KEEPALIVE_SECONDS)
    return StreamingResponse(
        event_stream(bus, keepalive),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
