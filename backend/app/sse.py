"""In-process async pub/sub broker for Server-Sent Events (/api/v1/stream)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any


class EventBroker:
    """Broadcasts JSON events to connected SSE dashboard clients."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self._seq: int = 0

    def publish(self, event_type: str, data: dict[str, Any]) -> None:
        self._seq += 1
        envelope = {
            "id": self._seq,
            "type": event_type,
            "ts": datetime.now(UTC).isoformat(),
            "data": data,
        }
        stale: list[asyncio.Queue[dict[str, Any]]] = []
        for queue in self._subscribers:
            try:
                queue.put_nowait(envelope)
            except asyncio.QueueFull:
                stale.append(queue)
        for queue in stale:
            self._subscribers.discard(queue)

    async def subscribe(self) -> AsyncIterator[str]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        self._subscribers.add(queue)
        try:
            yield f"event: connected\ndata: {json.dumps({'ts': datetime.now(UTC).isoformat()})}\n\n"
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=15.0)
                    payload = json.dumps(item, default=str, ensure_ascii=False)
                    yield f"id: {item['id']}\nevent: {item['type']}\ndata: {payload}\n\n"
                except TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            self._subscribers.discard(queue)


broker = EventBroker()
