"""Integration tests against real PostgreSQL + pgvector (docker compose test profile)."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from backend.app import db as backend_db
from backend.app.main import create_app
from kubespot_common.config import settings
from services.rag.embeddings import embed_text
from services.safety.engine import DatabaseEvictionRateStore, SafetyEngine

pytestmark = pytest.mark.postgres

DEFAULT_PG_TEST_URL = "postgresql+psycopg://kubespot:kubespot_dev_password@127.0.0.1:5433/kubespot_test"


def _pg_url() -> str:
    return os.getenv("KUBESPOT_TEST_DATABASE_URL", DEFAULT_PG_TEST_URL)


def _auth_headers(cid: str = "pg-test-corr") -> dict[str, str]:
    return {
        "Authorization": f"Bearer {settings.internal_token}",
        "X-Correlation-ID": cid,
    }


@pytest.fixture()
def pg_api(monkeypatch):
    url = _pg_url()
    eng = create_engine(
        url,
        pool_pre_ping=True,
        future=True,
        connect_args={"connect_timeout": 2},
    )
    try:
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"PostgreSQL test instance not reachable at {url}: {exc}")

    # Clean schema so Alembic migration path is verified from scratch
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    eng.dispose()

    monkeypatch.setenv("KUBESPOT_DATABASE_URL", url)
    alembic_cfg = Config(str(Path(settings.root) / "backend" / "alembic.ini"))
    alembic_cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(alembic_cfg, "head")
    # Second run must be idempotent
    command.upgrade(alembic_cfg, "head")

    backend_db.configure_database(url)
    app = create_app()
    with TestClient(app) as client:
        yield client, url


def test_alembic_schema_and_pgvector_extension(pg_api):
    _client, url = pg_api
    eng = create_engine(url)
    with eng.connect() as conn:
        ext = conn.execute(
            text("SELECT extname FROM pg_extension WHERE extname = 'vector'")
        ).scalar_one_or_none()
        tables = {
            row[0]
            for row in conn.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
                )
            ).all()
        }
    eng.dispose()
    assert ext == "vector"
    expected = {
        "nodes",
        "metric_samples",
        "forecasts",
        "forecast_evaluations",
        "workloads",
        "decisions",
        "actions",
        "audit_log",
        "policies",
        "policy_chunks",
        "evaluation_runs",
        "cluster_events",
        "safety_eviction_events",
        "alembic_version",
    }
    assert expected.issubset(tables)


def test_backend_roundtrip_on_postgres(pg_api):
    client, _url = pg_api
    ready = client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json()["details"]["dialect"] == "postgresql"

    assert (
        client.post(
            "/internal/v1/nodes/sync",
            headers=_auth_headers(),
            json={
                "nodes": [
                    {
                        "name": "worker-1",
                        "internal_ip": "172.18.0.2",
                        "ready": True,
                        "cpu_allocatable_cores": 4.0,
                        "memory_allocatable_mb": 8192.0,
                    }
                ]
            },
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/internal/v1/metrics",
            headers=_auth_headers(),
            json={
                "samples": [
                    {
                        "node_name": "worker-1",
                        "cpu_pct": 31.2,
                        "memory_pct": None,
                        "unavailable_reason": "prometheus memory query missing",
                        "source": "prometheus",
                    }
                ]
            },
        ).status_code
        == 200
    )
    nodes = client.get("/api/v1/nodes").json()["nodes"]
    assert len(nodes) == 1
    assert nodes[0]["metrics"]["cpu_pct"] == pytest.approx(31.2)
    assert nodes[0]["metrics"]["memory_pct"] is None

    now = datetime.now(UTC)
    assert (
        client.post(
            "/internal/v1/decisions",
            headers=_auth_headers(),
            json={
                "decision_id": "dec-pg-1",
                "correlation_id": "corr-pg-1",
                "pod_namespace": "default",
                "pod_name": "batch-pg",
                "status": "scheduled",
                "selected_node": "worker-1",
                "winning_score": 188.4,
                "scoring_mode": "ml",
                "candidates": [{"node": "worker-1", "score": 188.4}],
                "created_at": now.isoformat(),
            },
        ).status_code
        == 200
    )
    dec = client.get("/api/v1/decisions/dec-pg-1").json()
    assert dec["selected_node"] == "worker-1"
    csv_resp = client.get("/api/v1/audit/export")
    assert csv_resp.status_code == 200
    assert "corr-pg-1" in csv_resp.text
    assert "default/batch-pg" in csv_resp.text


def test_pgvector_insert_and_similarity_query(pg_api):
    client, _url = pg_api
    c1 = "Deadline-critical production workloads must never be evicted during reclamation."
    c2 = "Spot batch workloads can be checkpointed and preempted when critical demand spikes."
    c3 = "Node exporter collects CPU and memory metrics from Kubernetes worker nodes."

    sync_resp = client.post(
        "/internal/v1/policies/sync",
        headers=_auth_headers(),
        json={
            "policies": [
                {
                    "slug": "reclamation-policy",
                    "title": "Reclamation Policy",
                    "category": "reclamation",
                    "file_path": "policies/reclamation-policy.md",
                    "content_hash": "abc123",
                    "content": f"{c1}\n\n{c2}",
                    "chunks": [
                        {
                            "doc_id": "reclamation-policy",
                            "source": "policies/reclamation-policy.md",
                            "kind": "policy",
                            "chunk_index": 0,
                            "content": c1,
                            "embedding": embed_text(c1),
                        },
                        {
                            "doc_id": "reclamation-policy",
                            "source": "policies/reclamation-policy.md",
                            "kind": "policy",
                            "chunk_index": 1,
                            "content": c2,
                            "embedding": embed_text(c2),
                        },
                    ],
                },
                {
                    "slug": "telemetry-policy",
                    "title": "Telemetry Policy",
                    "category": "monitoring",
                    "file_path": "policies/telemetry-policy.md",
                    "content_hash": "def456",
                    "content": c3,
                    "chunks": [
                        {
                            "doc_id": "telemetry-policy",
                            "source": "policies/telemetry-policy.md",
                            "kind": "policy",
                            "chunk_index": 0,
                            "content": c3,
                            "embedding": embed_text(c3),
                        }
                    ],
                },
            ],
            "decision_chunks": [],
        },
    )
    assert sync_resp.status_code == 200
    assert sync_resp.json()["chunks"] == 3

    query_resp = client.post(
        "/api/v1/policies/search",
        json={
            "embedding": embed_text("May we evict deadline critical workloads?"),
            "top_k": 3,
        },
    )
    assert query_resp.status_code == 200
    chunks = query_resp.json()["chunks"]
    assert len(chunks) == 3
    assert chunks[0]["source"] == "policies/reclamation-policy.md"
    assert chunks[0]["distance"] <= chunks[1]["distance"] <= chunks[2]["distance"]


def test_safety_rate_limit_persists_across_restart_postgres(pg_api):
    client, _url = pg_api
    victim = {
        "namespace": "default",
        "name": "batch-pg",
        "workload_class": "batch",
        "interruptible": True,
        "deadline_at": (datetime.now(UTC) + timedelta(hours=2)).isoformat(),
    }

    assert (
        client.post("/internal/v1/safety/evictions/reset", headers=_auth_headers()).status_code
        == 200
    )

    eng1 = SafetyEngine(eviction_store=DatabaseEvictionRateStore(lambda: backend_db.SessionLocal()))
    assert eng1.validate({"action_type": "reclaim", "victims": [victim, victim]})["verdict"] == "approved"
    assert eng1.validate({"action_type": "reclaim", "victims": [victim]})["verdict"] == "approved"
    assert eng1.recent_evictions() == 3

    # Simulate service restart: new SafetyEngine + HTTP safety endpoint in Backend both see the persisted window
    eng2 = SafetyEngine(eviction_store=DatabaseEvictionRateStore(lambda: backend_db.SessionLocal()))
    assert eng2.recent_evictions() == 3
    blocked = eng2.validate({"action_type": "reclaim", "victims": [victim]})
    assert blocked["verdict"] == "rejected"
    assert blocked["reason_code"] == "eviction_rate_limit_exceeded"

    http_blocked = client.post(
        "/internal/v1/safety/validate",
        headers=_auth_headers(),
        json={"action_type": "reclaim", "victims": [victim]},
    )
    assert http_blocked.status_code == 200
    assert http_blocked.json()["verdict"] == "rejected"
    assert http_blocked.json()["reason_code"] == "eviction_rate_limit_exceeded"


def test_rag_policy_engine_sync_and_query_on_postgres(pg_api, monkeypatch):
    from services.rag.engine import RagPolicyEngine
    from services.rag.vector_store import PgVectorStore

    client, _url = pg_api

    def fake_post_internal(path: str, json_body: dict, timeout: float = 5.0):
        resp = client.post(path, headers=_auth_headers(), json=json_body)
        return resp.status_code < 400, resp.status_code, resp.json()

    def fake_request_json(method: str, url: str, json_body=None, timeout: float = 5.0, retries: int = 0):
        if "/api/v1/" in url:
            rel = "/api/v1/" + url.split("/api/v1/", 1)[1]
            resp = client.request(method, rel, json=json_body)
            return resp.status_code < 400, resp.status_code, resp.json()
        return False, 503, {"error": "offline"}

    monkeypatch.setattr("services.rag.vector_store.post_internal", fake_post_internal)
    monkeypatch.setattr("services.rag.vector_store.request_json", fake_request_json)
    monkeypatch.setattr("services.rag.engine.request_json", fake_request_json)

    rag = RagPolicyEngine(store=PgVectorStore())
    stats = rag.reindex()
    assert stats["policies_count"] >= 16
    assert stats["chunks"] >= 16
    ret = rag.retrieve("How does reclamation protect critical workloads and deadlines?", top_k=3)
    hits = ret["all_candidates"]
    assert len(hits) == 3
    assert all("distance" in h and "source" in h for h in hits)
