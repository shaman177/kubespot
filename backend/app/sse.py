"""In-process async pub/sub broker for Server-Sent Events (/api/v1/stream)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any


class EventBroker:
    """Thread-safe broadcast broker for connected SSE dashboard clients."""

    def __init__(self) -> None:
        self._subscribers: set[tuple[asyncio.AbstractEventLoop | None, asyncio.Queue[dict[str, Any]]]] = set()
        self._seq: int = 0

    @staticmethod
    def _enqueue(queue: asyncio.Queue[dict[str, Any]], envelope: dict[str, Any]) -> None:
        try:
            queue.put_nowait(envelope)
        except asyncio.QueueFull:
            pass

    def publish(self, event_type: str, data: dict[str, Any]) -> None:
        self._seq += 1
        envelope = {
            "id": self._seq,
            "type": event_type,
            "ts": datetime.now(UTC).isoformat(),
            "data": data,
        }
        stale: list[tuple[asyncio.AbstractEventLoop | None, asyncio.Queue[dict[str, Any]]]] = []
        for sub in list(self._subscribers):
            loop, queue = sub
            try:
                if loop is not None and loop.is_running():
                    loop.call_soon_threadsafe(self._enqueue, queue, envelope)
                else:
                    queue.put_nowait(envelope)
            except (RuntimeError, asyncio.QueueFull):
                stale.append(sub)
        for sub in stale:
            self._subscribers.discard(sub)

    async def subscribe(self) -> AsyncIterator[str]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=256)
        sub = (loop, queue)
        self._subscribers.add(sub)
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
            self._subscribers.discard(sub)


broker = EventBroker()
