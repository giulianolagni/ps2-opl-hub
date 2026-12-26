"""Barramento de eventos em memória (pub/sub) para o stream SSE.

Publicar nunca bloqueia: cada assinante tem uma fila limitada e, quando ela enche,
o evento mais antigo é descartado. `asyncio.Queue` não é segura entre threads:
publique somente a partir do event loop.
"""

import asyncio
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

DEFAULT_QUEUE_SIZE = 256


@dataclass(frozen=True)
class Event:
    type: str
    data: Mapping[str, Any]
    timestamp: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


class EventBus:
    def __init__(self, queue_size: int = DEFAULT_QUEUE_SIZE) -> None:
        self.queue_size = queue_size
        self._subscribers: set[asyncio.Queue[Event | None]] = set()
        self._closed = False

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    @contextmanager
    def subscribe(self) -> Iterator["asyncio.Queue[Event | None]"]:
        """Fila de um assinante; `None` nela significa que o barramento foi encerrado."""
        queue: asyncio.Queue[Event | None] = asyncio.Queue(self.queue_size)
        if self._closed:
            queue.put_nowait(None)
        self._subscribers.add(queue)
        try:
            yield queue
        finally:
            self._subscribers.discard(queue)

    def publish(self, event_type: str, data: Mapping[str, Any]) -> Event:
        event = Event(event_type, dict(data))
        for queue in self._subscribers:
            self._offer(queue, event)
        return event

    def close(self) -> None:
        """Libera os assinantes para o servidor poder encerrar."""
        self._closed = True
        for queue in self._subscribers:
            self._offer(queue, None)

    @staticmethod
    def _offer(queue: "asyncio.Queue[Event | None]", item: Event | None) -> None:
        if queue.full():
            queue.get_nowait()
        queue.put_nowait(item)
