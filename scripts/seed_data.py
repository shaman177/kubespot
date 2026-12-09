"""Seed realistic development/demo data into Backend API for live UI verification."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from kubespot_common.config import settings
from kubespot_common.http import post_internal


def seed_backend(base_url: str | None = None) -> dict[str, int]:
    """Push 3 worker nodes, sample pods, metrics, 30+ forecast checks, decisions, and reclamations."""
    if base_url:
        import os

        os.environ["KUBESPOT_BACKEND_URL"] = base_url

    now = datetime.now(UTC)

    # 1. Nodes (1 control-plane + 3 workers)
    nodes = [
        {
            "name": "kubespot-control-plane",
            "internal_ip": "172.18.0.2",
            "ready": True,
            "unschedulable": False,
            "status": "Ready",
            "roles": "control-plane",
            "kubelet_version": "v1.31.2",
            "cpu_allocatable_cores": 4.0,
            "memory_allocatable_mb": 8192.0,
            "labels": {"node-role.kubernetes.io/control-plane": ""},
            "taints": [{"key": "node-role.kubernetes.io/control-plane", "effect": "NoSchedule"}],
        },
        *[
            {
                "name": f"kubespot-worker-{i}",
                "internal_ip": f"172.18.0.{i+2}",
                "ready": True,
                "unschedulable": False,
                "status": "Ready",
                "roles": "worker",
                "kubelet_version": "v1.31.2",
                "cpu_allocatable_cores": 4.0,
                "memory_allocatable_mb": 8192.0,
                "labels": {"node-role.kubernetes.io/worker": "", "zone": f"az-{i}"},
                "taints": [],
            }
            for i in (1, 2, 3)
        ],
    ]
    post_internal("/internal/v1/nodes/sync", {"nodes": nodes})

    # 2. Pods
    workloads = [
        {
            "namespace": "default",
            "name": "prod-checkout-api",
            "node_name": "kubespot-worker-1",
            "phase": "Running",
            "ready": "1/1",
            "scheduler_name": "kubespot",
            "workload_class": "critical",
            "priority": 100,
            "interruptible": False,
            "checkpointable": False,
            "cpu_requested_cores": 0.5,
            "memory_requested_mb": 512.0,
        },
        {
            "namespace": "default",
            "name": "etl-batch-01",
            "node_name": "kubespot-worker-2",
            "phase": "Running",
            "ready": "1/1",
            "scheduler_name": "kubespot",
            "workload_class": "batch",
            "priority": 15,
            "interruptible": True,
            "checkpointable": True,
            "cpu_requested_cores": 1.0,
            "memory_requested_mb": 1024.0,
        },
        {
            "namespace": "default",
            "name": "ml-feature-job",
            "node_name": "kubespot-worker-3",
            "phase": "Running",
            "ready": "1/1",
            "scheduler_name": "kubespot",
            "workload_class": "batch",
            "priority": 20,
            "interruptible": True,
            "checkpointable": False,
            "cpu_requested_cores": 0.75,
            "memory_requested_mb": 512.0,
        },
    ]
    post_internal("/internal/v1/workloads/sync", {"workloads": workloads, "replace_all": True})

    # 3. Node metrics & forecasts
    samples = [
        {
            "node_name": "kubespot-control-plane",
            "cpu_pct": 14.2,
            "cpu_1m_ago_pct": 13.8,
            "cpu_5m_avg_pct": 14.0,
            "memory_pct": 31.4,
            "memory_5m_avg_pct": 31.0,
            "ram_avail_mb": 5618.0,
            "pod_count": 7,
            "source": "prometheus",
        },
        {
            "node_name": "kubespot-worker-1",
            "cpu_pct": 42.5,
            "cpu_1m_ago_pct": 38.0,
            "cpu_5m_avg_pct": 36.2,
            "memory_pct": 48.1,
            "memory_5m_avg_pct": 47.0,
            "ram_avail_mb": 4251.0,
            "pod_count": 6,
            "source": "prometheus",
        },
        {
            "node_name": "kubespot-worker-2",
            "cpu_pct": 28.4,
            "cpu_1m_ago_pct": 31.2,
            "cpu_5m_avg_pct": 33.5,
            "memory_pct": 39.2,
            "memory_5m_avg_pct": 40.1,
            "ram_avail_mb": 4980.0,
            "pod_count": 4,
            "source": "prometheus",
        },
        {
            "node_name": "kubespot-worker-3",
            "cpu_pct": 21.8,
            "cpu_1m_ago_pct": 20.5,
            "cpu_5m_avg_pct": 22.0,
            "memory_pct": 34.0,
            "memory_5m_avg_pct": 33.8,
            "ram_avail_mb": 5406.0,
            "pod_count": 3,
            "source": "prometheus",
        },
    ]
    post_internal("/internal/v1/metrics", {"samples": samples})

    for idx, (n_name, p_cpu, p_mem) in enumerate(
        [
            ("kubespot-worker-1", 49.3, 50.2),
            ("kubespot-worker-2", 24.6, 38.5),
            ("kubespot-worker-3", 23.1, 34.9),
        ]
    ):
        post_internal(
            "/internal/v1/forecasts",
            {
                "node_name": n_name,
                "created_at": (now - timedelta(minutes=10 - idx)).isoformat(),
                "target_at": (now - timedelta(minutes=5 - idx)).isoformat(),
                "predicted_cpu_pct": p_cpu,
                "predicted_memory_pct": p_mem,
                "spare_cpu_pct": round(100.0 - p_cpu, 2),
                "spare_memory_mb": round(8192.0 * (1.0 - p_mem / 100.0), 1),
                "model_name": "xgboost",
                "model_version": "xgboost-v2",
                "source": "real",
            },
        )

    # 4. 32 forecast evaluation checks (real model vs baseline)
    for i in range(16):
        t_at = (now - timedelta(minutes=20 - i)).isoformat()
        actual_cpu = 26.0 + (i % 5) * 2.4
        xgb_pred = actual_cpu + (1.2 if i % 2 == 0 else -1.5)
        base_pred = actual_cpu + (4.5 if i % 2 == 0 else -5.1)
        for m_name, pred in (("xgboost", xgb_pred), ("baseline", base_pred)):
            post_internal(
                "/internal/v1/forecast-evaluations",
                {
                    "node_name": f"kubespot-worker-{(i % 3) + 1}",
                    "target_at": t_at,
                    "evaluated_at": now.isoformat(),
                    "model_name": m_name,
                    "predicted_cpu_pct": round(pred, 2),
                    "actual_cpu_pct": round(actual_cpu, 2),
                    "cpu_abs_error": round(abs(actual_cpu - pred), 2),
                    "predicted_memory_pct": 38.0,
                    "actual_memory_pct": 39.2 if m_name == "xgboost" else 42.1,
                    "memory_abs_error": 1.2 if m_name == "xgboost" else 4.1,
                    "source": "real",
                },
            )

    # 5. Decisions & Reclamation
    cid = str(uuid.uuid4())
    post_internal(
        "/internal/v1/decisions",
        {
            "decision_id": "dec-seed-001",
            "correlation_id": cid,
            "pod_namespace": "default",
            "pod_name": "prod-checkout-api",
            "status": "scheduled",
            "selected_node": "kubespot-worker-3",
            "winning_score": 84.6,
            "scoring_mode": "ml",
            "tie_break_rule": "highest_score",
            "safety_verdict": "approved",
            "safety_reason": "Action schedule approved by safety rules v1.0.0",
            "duration_ms": 18.4,
            "candidates": [
                {
                    "node_name": "kubespot-worker-3",
                    "cpu_now": 21.8,
                    "predicted_cpu_5m": 23.1,
                    "ram_avail_mb": 5406.0,
                    "pod_count": 3,
                    "suitability_score": 84.6,
                    "scoring_mode": "ml",
                    "score_parts": {
                        "priority": 100.0,
                        "deadline": 70.0,
                        "fairness": 88.0,
                        "efficiency": 74.0,
                        "interruption_cost": 0.0,
                        "total": 84.6,
                    },
                },
                {
                    "node_name": "kubespot-worker-2",
                    "cpu_now": 28.4,
                    "predicted_cpu_5m": 24.6,
                    "ram_avail_mb": 4980.0,
                    "pod_count": 4,
                    "suitability_score": 80.1,
                    "scoring_mode": "ml",
                    "score_parts": {
                        "priority": 100.0,
                        "deadline": 70.0,
                        "fairness": 84.0,
                        "efficiency": 69.0,
                        "interruption_cost": 0.0,
                        "total": 80.1,
                    },
                },
            ],
            "filtered_out": [
                {
                    "node_name": "kubespot-control-plane",
                    "reason": "untolerated taint (node-role.kubernetes.io/control-plane=:NoSchedule)",
                }
            ],
        },
    )

    post_internal(
        "/internal/v1/actions",
        {
            "action_id": "reclaim-seed-001",
            "correlation_id": cid,
            "action_type": "reclaim",
            "source_component": "reclaimer",
            "target_workload": "default/prod-checkout-api",
            "target_node": "kubespot-worker-2",
            "requested_resources": {"cpu_cores": 1.5, "memory_mb": 1024, "victims": ["default/etl-batch-01"]},
            "status": "executed",
            "safety_reason_code": "capacity_released",
            "safety_reason": "Verified capacity released on kubespot-worker-2",
            "timeline": [
                {"step": "proposed", "ts": (now - timedelta(seconds=25)).isoformat(), "detail": "Ranked 1 checkpointable victim: default/etl-batch-01"},
                {"step": "approved", "ts": (now - timedelta(seconds=22)).isoformat(), "detail": "Safety Engine approved eviction (within 3/window limit)"},
                {"step": "evicted", "ts": (now - timedelta(seconds=18)).isoformat(), "detail": "Evicted default/etl-batch-01 via Kubernetes Eviction API"},
                {"step": "verified", "ts": (now - timedelta(seconds=10)).isoformat(), "detail": "Confirmed kubespot-worker-2 has sufficient capacity"},
            ],
        },
    )

    return {"nodes": len(nodes), "workloads": len(workloads), "checks": 32}


if __name__ == "__main__":
    print(seed_backend(settings.backend_url))
