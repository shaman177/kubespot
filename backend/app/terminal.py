"""Bounded, redacted, SSE-streamed live scheduler operations terminal buffer."""

from __future__ import annotations

import re
import threading
import uuid
from collections import deque
from datetime import UTC, datetime
from typing import Any

from backend.app.sse import broker

TERMINAL_CATEGORIES = (
    "WATCH",
    "FILTER",
    "SCORE",
    "FORECAST",
    "SAFETY",
    "BIND",
    "RECLAIM",
    "EVICT",
    "VERIFY",
    "RESCHEDULE",
    "ERROR",
)

_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_KEYVAL_SECRET_RE = re.compile(
    r"(?i)\b(api[_-]?key|token|password|secret|gemini_api_key|internal_token)\s*([=:])\s*\S+"
)


def redact_sensitive(text: str) -> str:
    """Redact bearer tokens, passwords, and API keys from terminal messages."""
    if not text:
        return ""
    cleaned = _BEARER_RE.sub(r"\1[REDACTED]", text)
    cleaned = _KEYVAL_SECRET_RE.sub(r"\1\2[REDACTED]", cleaned)
    return cleaned


class TerminalBuffer:
    """Thread-safe bounded ring buffer with duplicate suppression and SSE fan-out."""

    def __init__(self, maxlen: int = 300) -> None:
        self._maxlen = maxlen
        self._lock = threading.Lock()
        self._events: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._seen_order: deque[str] = deque(maxlen=maxlen * 2)
        self._seen_set: set[str] = set()

    def append(self, event: dict[str, Any], *, publish: bool = True) -> dict[str, Any] | None:
        cat = str(event.get("category") or "WATCH").upper()
        if cat not in TERMINAL_CATEGORIES:
            cat = "WATCH"
        eid = str(event.get("event_id") or f"term-{uuid.uuid4().hex[:12]}")

        entry: dict[str, Any] = {
            "event_id": eid,
            "ts": str(event.get("ts") or datetime.now(UTC).isoformat()),
            "category": cat,
            "source": str(event.get("source") or "controller"),
            "workload": redact_sensitive(str(event.get("workload") or "-")),
            "node": redact_sensitive(str(event.get("node") or "-")),
            "operation": redact_sensitive(str(event.get("operation") or "-")),
            "outcome": redact_sensitive(str(event.get("outcome") or "-")),
            "correlation_id": redact_sensitive(str(event.get("correlation_id") or "-")),
            "message": redact_sensitive(str(event.get("message") or "")),
        }

        with self._lock:
            if eid in self._seen_set:
                return None
            if len(self._seen_order) >= self._seen_order.maxlen:  # type: ignore[operator]
                oldest = self._seen_order.popleft()
                self._seen_set.discard(oldest)
            self._seen_order.append(eid)
            self._seen_set.add(eid)
            self._events.append(entry)

        if publish:
            broker.publish("terminal", entry)
        return entry

    def list(self, *, limit: int = 150, category: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._events)
        if category and category.upper() != "ALL":
            wanted = category.upper()
            items = [e for e in items if e["category"] == wanted]
        if limit > 0:
            items = items[-limit:]
        return items

    def clear(self) -> None:
        with self._lock:
            self._events.clear()
            self._seen_order.clear()
            self._seen_set.clear()


terminal_buffer = TerminalBuffer(maxlen=300)
