"""Tests for KubeSpot Backend API, auth, DB persistence, SSE, and audit export."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.app import db as backend_db
from backend.app.main import create_app
from backend.app.sse import EventBroker
from kubespot_common.config import settings


@pytest.fixture()
def api(tmp_path):
    db_file = tmp_path / "kubespot_test.db"
    backend_db.configure_database(f"sqlite:///{db_file}")
    backend_db.init_db()
    app = create_app()
    with TestClient(app) as client:
        yield client


def auth_headers(cid: str = "corr-test-123") -> dict[str, str]:
    return {
        "Authorization": f"Bearer {settings.internal_token}",
        "X-Correlation-ID": cid,
    }


def test_ops_endpoints_and_correlation_id(api: TestClient):
    r_health = api.get("/healthz", headers={"X-Correlation-ID": "cid-abc"})
    assert r_health.status_code == 200
    assert r_health.headers["X-Correlation-ID"] == "cid-abc"
    assert r_health.json()["service"] == "backend"

    r_ready = api.get("/readyz")
    assert r_ready.status_code == 200
    assert r_ready.json()["status"] == "ready"

    r_metrics = api.get("/metrics")
    assert r_metrics.status_code == 200
    assert "kubespot_http_requests_total" in r_metrics.text


def test_internal_auth_and_error_envelope(api: TestClient):
    r_missing = api.post("/internal/v1/nodes/sync", json={"nodes": []})
    assert r_missing.status_code == 401
    assert r_missing.json()["error"]["code"] == "unauthorized"

    r_wrong = api.post(
        "/internal/v1/nodes/sync",
        json={"nodes": []},
        headers={"Authorization": "Bearer wrong-token"},
    )
    assert r_wrong.status_code == 403
    assert r_wrong.json()["error"]["code"] == "forbidden"

    r_404 = api.get("/api/v1/decisions/does-not-exist")
    assert r_404.status_code == 404
    assert r_404.json()["error"]["code"] == "not_found"


def test_nodes_workloads_metrics_null_handling(api: TestClient):
    assert (
        api.post(
            "/internal/v1/nodes/sync",
            headers=auth_headers(),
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
        api.post(
            "/internal/v1/workloads/sync",
            headers=auth_headers(),
            json={
                "workloads": [
                    {
                        "namespace": "default",
                        "name": "prod-api",
                        "node_name": "worker-1",
                        "phase": "Running",
                        "scheduler_name": "kubespot",
                        "workload_class": "critical",
                        "priority": 100,
                        "interruptible": False,
                        "cpu_requested_cores": 0.5,
                        "memory_requested_mb": 256.0,
                    }
                ]
            },
        ).status_code
        == 200
    )

    # Metric with unavailable memory stored as null + reason, never zero
    assert (
        api.post(
            "/internal/v1/metrics",
            headers=auth_headers(),
            json={
                "samples": [
                    {
                        "node_name": "worker-1",
                        "cpu_pct": 24.5,
                        "memory_pct": None,
                        "unavailable_reason": "prometheus memory query missing",
                        "source": "prometheus",
                    }
                ]
            },
        ).status_code
        == 200
    )

    nodes = api.get("/api/v1/nodes").json()["nodes"]
    assert len(nodes) == 1
    assert nodes[0]["metrics"]["cpu_pct"] == 24.5
    assert nodes[0]["metrics"]["memory_pct"] is None
    assert nodes[0]["metrics"]["unavailable_reason"] == "prometheus memory query missing"

    pods = api.get("/api/v1/pods").json()["pods"]
    assert len(pods) == 1
    assert pods[0]["workload_class"] == "critical"


def test_forecasts_evaluation_decisions_actions_and_audit_csv(api: TestClient):
    now = datetime.now(UTC)
    target = now + timedelta(minutes=5)

    f_resp = api.post(
        "/internal/v1/forecasts",
        headers=auth_headers(),
        json={
            "node_name": "worker-1",
            "target_at": target.isoformat(),
            "predicted_cpu_pct": 31.2,
            "predicted_memory_pct": 45.0,
            "spare_cpu_pct": 68.8,
            "spare_memory_mb": 4500.0,
            "model_name": "xgboost",
            "model_version": "xgboost-v2",
            "source": "real",
        },
    )
    assert f_resp.status_code == 200
    fid = f_resp.json()["id"]

    for model_name, err in (("xgboost", 2.0), ("baseline", 6.0)):
        r = api.post(
            "/internal/v1/forecast-evaluations",
            headers=auth_headers(),
            json={
                "forecast_id": fid,
                "node_name": "worker-1",
                "target_at": target.isoformat(),
                "model_name": model_name,
                "predicted_cpu_pct": 31.2,
                "actual_cpu_pct": 31.2 + err,
                "cpu_abs_error": err,
                "source": "real",
            },
        )
        assert r.status_code == 200

    eval_data = api.get("/api/v1/evaluation").json()
    assert eval_data["summary"]["total_checks"] == 2
    assert eval_data["models"]["xgboost"]["cpu_mae"] == 2.0
    assert eval_data["models"]["baseline"]["cpu_mae"] == 6.0

    dec_resp = api.post(
        "/internal/v1/decisions",
        headers=auth_headers("cid-dec-1"),
        json={
            "decision_id": "dec-1",
            "correlation_id": "cid-dec-1",
            "pod_namespace": "default",
            "pod_name": "batch-1",
            "status": "scheduled",
            "selected_node": "worker-1",
            "winning_score": 82.4,
            "scoring_mode": "ml",
            "candidates": [{"node_name": "worker-1", "score": 82.4}],
        },
    )
    assert dec_resp.status_code == 200
    assert api.get("/api/v1/decisions/dec-1").json()["selected_node"] == "worker-1"

    act_resp = api.post(
        "/internal/v1/actions",
        headers=auth_headers("cid-act-1"),
        json={
            "action_id": "act-1",
            "correlation_id": "cid-act-1",
            "action_type": "reclaim",
            "source_component": "reclaimer",
            "target_workload": "default/batch-1",
            "target_node": "worker-1",
            "status": "proposed",
        },
    )
    assert act_resp.status_code == 200
    patch_resp = api.patch(
        "/internal/v1/actions/act-1",
        headers=auth_headers("cid-act-1"),
        json={"status": "executed", "safety_reason": "approved by rules"},
    )
    assert patch_resp.status_code == 200
    actions = api.get("/api/v1/actions").json()["actions"]
    assert len(actions[0]["timeline"]) == 2

    audit = api.get("/api/v1/audit?q=batch-1").json()
    assert audit["total"] >= 2

    csv_resp = api.get("/api/v1/audit/export")
    assert csv_resp.status_code == 200
    assert "text/csv" in csv_resp.headers["content-type"]
    assert "correlation_id,actor,event_type" in csv_resp.text


def test_sse_broker_publishes_formatted_frames():
    broker = EventBroker()

    async def run_once() -> list[str]:
        gen = broker.subscribe()
        first = await anext(gen)
        broker.publish("decision", {"decision_id": "d-42"})
        second = await anext(gen)
        await gen.aclose()
        return [first, second]

    frames = asyncio.run(run_once())
    assert "event: connected" in frames[0]
    assert "event: decision" in frames[1]
    assert "d-42" in frames[1]
