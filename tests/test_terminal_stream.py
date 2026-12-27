"""Tests for live scheduler terminal ring buffer, redaction, deduplication, filtering, and API."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app import db as backend_db
from backend.app.main import create_app
from backend.app.sse import broker
from backend.app.terminal import TerminalBuffer, redact_sensitive, terminal_buffer
from kubespot_common.config import settings


def test_terminal_redaction_dedup_and_filtering():
    assert "[REDACTED]" in redact_sensitive("Authorization: Bearer secret-dev-token-123")
    assert "[REDACTED]" in redact_sensitive("GEMINI_API_KEY=AIzaFakeSecretKey password=hunter2")

    buf = TerminalBuffer(maxlen=5)
    assert buf.append({"event_id": "dup-1", "category": "WATCH", "message": "first"}) is not None
    assert buf.append({"event_id": "dup-1", "category": "WATCH", "message": "duplicate"}) is None

    for i in range(6):
        buf.append({"event_id": f"e-{i}", "category": "BIND" if i % 2 == 0 else "EVICT", "message": f"msg {i}"})

    all_events = buf.list(limit=10)
    assert len(all_events) == 5
    evicts = buf.list(limit=10, category="EVICT")
    assert all(e["category"] == "EVICT" for e in evicts)


def test_terminal_internal_ingest_and_public_api_sse(tmp_path, monkeypatch):
    backend_db.configure_database(f"sqlite:///{tmp_path / 'term.db'}")
    backend_db.init_db()
    terminal_buffer.clear()

    published: list[tuple[str, dict]] = []
    orig = broker.publish

    def spy(ev: str, data: dict):
        published.append((ev, data))
        orig(ev, data)

    monkeypatch.setattr(broker, "publish", spy)

    with TestClient(create_app()) as client:
        hdr = {"Authorization": f"Bearer {settings.internal_token}"}
        r = client.post(
            "/internal/v1/terminal",
            headers=hdr,
            json={
                "event_id": "term-abc",
                "category": "BIND",
                "source": "scheduler",
                "workload": "default/api-gateway-prod",
                "node": "worker-1",
                "operation": "CoreV1Api.create_namespaced_pod_binding",
                "outcome": "bound",
                "correlation_id": "sched-123",
                "message": "Bound with Bearer token-should-redact",
            },
        )
        assert r.status_code == 200
        assert r.json()["accepted"] is True
        assert "[REDACTED]" in r.json()["event"]["message"]

        # Duplicate event_id ignored cleanly
        r_dup = client.post(
            "/internal/v1/terminal",
            headers=hdr,
            json={"event_id": "term-abc", "category": "BIND", "message": "dup"},
        )
        assert r_dup.json()["accepted"] is False

        pub = client.get("/api/v1/terminal?category=BIND").json()["events"]
        assert len(pub) == 1
        assert pub[0]["workload"] == "default/api-gateway-prod"
        assert any(ev == "terminal" for ev, _ in published)
