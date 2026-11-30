"""Verify scheduling, safety validation, and reclamation workflows run with LLM/Agent off."""

from __future__ import annotations

from fastapi.testclient import TestClient

from backend.app import db as backend_db
from backend.app.main import create_app as create_backend_app
from kubespot_common.config import settings
from services.ml.main import create_app as create_ml_app
from services.safety.engine import SafetyEngine
from services.safety.main import create_app as create_safety_app


def test_scheduling_and_reclamation_pipeline_works_with_llm_disabled(tmp_path, monkeypatch):
    # Ensure LLM / Agent are completely disabled
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("KUBESPOT_OLLAMA_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("KUBESPOT_AGENT_URL", "http://127.0.0.1:1")

    db_file = tmp_path / "offline_pipeline.db"
    backend_db.configure_database(f"sqlite:///{db_file}")
    backend_db.init_db()
    backend_client = TestClient(create_backend_app())
    ml_client = TestClient(create_ml_app(enable_loop=False))

    eng = SafetyEngine()
    eng.reset_window()
    monkeypatch.setattr("services.safety.main.engine", eng)
    monkeypatch.setattr("services.safety.main.post_internal", lambda *_a, **_kw: (True, 200, {}))
    safety_client = TestClient(create_safety_app())

    headers = {
        "Authorization": f"Bearer {settings.internal_token}",
        "X-Correlation-ID": "cid-no-llm",
    }

    # 1. ML prediction works deterministically without any LLM
    pred = ml_client.post(
        "/predict",
        json={
            "node_name": "worker-1",
            "cpu_now": 25.0,
            "cpu_1m_ago": 22.0,
            "cpu_5m_avg": 24.0,
            "ram_avail_mb": 5120.0,
            "pod_count": 3,
        },
    )
    assert pred.status_code == 200

    # 2. Safety validation approves valid batch placement & reclamation without LLM
    val_sched = safety_client.post(
        "/validate",
        json={
            "action_type": "schedule",
            "source": "scheduler",
            "target_node": "worker-1",
            "workload": {"namespace": "default", "name": "batch-1", "workload_class": "batch"},
            "requested_resources": {"cpu_cores": 1.0, "memory_mb": 512.0},
            "context": {
                "allocatable_cpu_cores": 4.0,
                "used_cpu_cores": 1.0,
                "allocatable_memory_mb": 8192.0,
                "used_memory_mb": 2048.0,
            },
        },
    )
    assert val_sched.status_code == 200
    assert val_sched.json()["verdict"] == "approved"

    val_reclaim = safety_client.post(
        "/validate",
        json={
            "action_type": "reclaim",
            "source": "reclaimer",
            "target_node": "worker-1",
            "workload": {"namespace": "default", "name": "critical-api", "workload_class": "critical"},
            "victims": [
                {
                    "namespace": "default",
                    "name": "batch-1",
                    "workload_class": "batch",
                    "interruptible": True,
                }
            ],
        },
    )
    assert val_reclaim.status_code == 200
    assert val_reclaim.json()["verdict"] == "approved"

    # 3. Backend records decision & executed reclamation action cleanly
    assert (
        backend_client.post(
            "/internal/v1/decisions",
            headers=headers,
            json={
                "decision_id": "dec-nollm-1",
                "correlation_id": "cid-no-llm",
                "pod_namespace": "default",
                "pod_name": "critical-api",
                "status": "scheduled",
                "selected_node": "worker-1",
                "winning_score": 88.5,
                "scoring_mode": "ml",
                "safety_verdict": "approved",
            },
        ).status_code
        == 200
    )
    assert (
        backend_client.post(
            "/internal/v1/actions",
            headers=headers,
            json={
                "action_id": "reclaim-nollm-1",
                "correlation_id": "cid-no-llm",
                "action_type": "reclaim",
                "source_component": "reclaimer",
                "target_workload": "default/critical-api",
                "target_node": "worker-1",
                "status": "executed",
                "safety_reason_code": "approved",
            },
        ).status_code
        == 200
    )
    assert len(backend_client.get("/api/v1/decisions").json()["decisions"]) == 1
    assert len(backend_client.get("/api/v1/actions").json()["actions"]) == 1
