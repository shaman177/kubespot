"""Unit and API tests covering every rule in safety/rules.yaml."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from services.safety.engine import SafetyEngine
from services.safety.main import create_app


def _engine() -> SafetyEngine:
    eng = SafetyEngine()
    eng.reset_window()
    return eng


def test_approves_valid_batch_schedule():
    eng = _engine()
    res = eng.validate(
        {
            "action_type": "schedule",
            "source": "scheduler",
            "target_node": "worker-1",
            "workload": {"namespace": "default", "name": "batch-1", "workload_class": "batch"},
            "requested_resources": {"cpu_cores": 0.5, "memory_mb": 256},
            "context": {
                "node_roles": ["worker"],
                "current_cpu_pct": 40.0,
                "current_memory_pct": 45.0,
                "allocatable_cpu_cores": 4.0,
                "used_cpu_cores": 1.5,
                "allocatable_memory_mb": 8192.0,
                "used_memory_mb": 3000.0,
            },
        }
    )
    assert res["verdict"] == "approved"
    assert res["reason_code"] == "approved"


def test_rejects_protected_control_plane_node():
    eng = _engine()
    res = eng.validate(
        {
            "action_type": "schedule",
            "target_node": "control-plane",
            "workload": {"namespace": "default", "workload_class": "batch"},
            "context": {"node_roles": ["control-plane"]},
        }
    )
    assert res["verdict"] == "rejected"
    assert res["reason_code"] == "protected_node"


def test_rejects_batch_in_protected_namespace():
    eng = _engine()
    res = eng.validate(
        {
            "action_type": "admit",
            "source": "agent",
            "target_node": "worker-1",
            "workload": {"namespace": "kube-system", "workload_class": "batch"},
        }
    )
    assert res["verdict"] == "rejected"
    assert res["reason_code"] == "namespace_disallowed"


def test_rejects_actual_capacity_and_reservation_breach():
    eng = _engine()
    # Even if AI/ML says ok, actual current capacity > ceiling or reservation is breached
    res_ceiling = eng.validate(
        {
            "action_type": "admit",
            "source": "agent",
            "target_node": "worker-1",
            "workload": {"namespace": "default", "workload_class": "batch"},
            "context": {"current_cpu_pct": 95.0, "current_memory_pct": 50.0},
        }
    )
    assert res_ceiling["verdict"] == "rejected"
    assert res_ceiling["reason_code"] == "insufficient_current_capacity"

    # Batch leaving < 10% CPU reserve
    res_reserve = eng.validate(
        {
            "action_type": "schedule",
            "target_node": "worker-1",
            "workload": {"namespace": "default", "workload_class": "batch"},
            "requested_resources": {"cpu_cores": 1.0, "memory_mb": 256},
            "context": {
                "allocatable_cpu_cores": 4.0,
                "used_cpu_cores": 2.8,  # remaining after 1.0 = 0.2 = 5% < 10%
                "allocatable_memory_mb": 8192.0,
                "used_memory_mb": 1024.0,
            },
        }
    )
    assert res_reserve["verdict"] == "rejected"
    assert res_reserve["reason_code"] == "reservation_breach"


def test_reclaim_rules_protect_critical_ns_non_interruptible_deadline_and_rate_limit():
    eng = _engine()

    # 1. Protected namespace victim
    r1 = eng.validate(
        {
            "action_type": "reclaim",
            "victims": [{"namespace": "kube-system", "name": "coredns", "workload_class": "batch", "interruptible": True}],
        }
    )
    assert r1["reason_code"] == "protected_namespace"

    # 2. Critical class victim
    r2 = eng.validate(
        {
            "action_type": "reclaim",
            "victims": [{"namespace": "default", "name": "prod", "workload_class": "critical", "interruptible": True}],
        }
    )
    assert r2["reason_code"] == "protected_workload"

    # 3. Non-interruptible victim
    r3 = eng.validate(
        {
            "action_type": "reclaim",
            "victims": [{"namespace": "default", "name": "stateful", "workload_class": "batch", "interruptible": False}],
        }
    )
    assert r3["reason_code"] == "non_interruptible_victim"

    # 4. Imminent deadline victim (< 120s)
    r4 = eng.validate(
        {
            "action_type": "reclaim",
            "victims": [
                {
                    "namespace": "default",
                    "name": "urgent-batch",
                    "workload_class": "batch",
                    "interruptible": True,
                    "deadline_at": (datetime.now(UTC) + timedelta(seconds=30)).isoformat(),
                }
            ],
        }
    )
    assert r4["reason_code"] == "deadline_at_risk"

    # 5. Eviction window rate limit (max 3 per window)
    victim = {"namespace": "default", "name": "b1", "workload_class": "batch", "interruptible": True}
    assert eng.validate({"action_type": "reclaim", "victims": [victim, victim]})["verdict"] == "approved"
    assert eng.validate({"action_type": "reclaim", "victims": [victim]})["verdict"] == "approved"
    r5 = eng.validate({"action_type": "reclaim", "victims": [victim]})
    assert r5["verdict"] == "rejected"
    assert r5["reason_code"] == "eviction_rate_limit_exceeded"


def test_safety_http_endpoint(monkeypatch):
    monkeypatch.setattr("services.safety.main.post_internal", lambda *_a, **_kw: (True, 200, {}))
    client = TestClient(create_app())
    assert client.get("/healthz").status_code == 200
    assert client.get("/rules").json()["version"] == "1.0.0"
    resp = client.post(
        "/validate",
        json={
            "action_type": "schedule",
            "source": "agent",
            "target_node": "worker-1",
            "workload": {"namespace": "kube-system", "workload_class": "batch"},
        },
    )
    assert resp.status_code == 200
    assert resp.json()["verdict"] == "rejected"
    assert resp.json()["reason_code"] == "namespace_disallowed"


def test_safety_rate_limit_persists_across_engine_restart(tmp_path):
    from backend.app import db as backend_db
    from services.safety.engine import DatabaseEvictionRateStore

    backend_db.configure_database(f"sqlite:///{tmp_path / 'safety_persist.db'}")
    backend_db.init_db()

    victim = {"namespace": "default", "name": "b1", "workload_class": "batch", "interruptible": True}
    eng1 = SafetyEngine(eviction_store=DatabaseEvictionRateStore(lambda: backend_db.SessionLocal()))
    eng1.reset_window()
    assert eng1.validate({"action_type": "reclaim", "victims": [victim, victim]})["verdict"] == "approved"
    assert eng1.validate({"action_type": "reclaim", "victims": [victim]})["verdict"] == "approved"
    assert eng1.recent_evictions() == 3

    # Simulate process restart with a brand-new SafetyEngine instance
    eng2 = SafetyEngine(eviction_store=DatabaseEvictionRateStore(lambda: backend_db.SessionLocal()))
    assert eng2.recent_evictions() == 3
    blocked = eng2.validate({"action_type": "reclaim", "victims": [victim]})
    assert blocked["verdict"] == "rejected"
    assert blocked["reason_code"] == "eviction_rate_limit_exceeded"
