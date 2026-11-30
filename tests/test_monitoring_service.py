"""Tests for Monitoring Service (:8001): null metric preservation, metadata extraction, and endpoints."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from services.monitoring import collector as mon_col
from services.monitoring.main import create_app


def _fake_k8s_client():
    node = {
        "metadata": {
            "name": "worker-1",
            "labels": {"node-role.kubernetes.io/worker": ""},
        },
        "spec": {"unschedulable": False, "taints": []},
        "status": {
            "addresses": [{"type": "InternalIP", "address": "172.18.0.2"}],
            "conditions": [{"type": "Ready", "status": "True"}],
            "allocatable": {"cpu": "4", "memory": "8Gi"},
            "nodeInfo": {"kubeletVersion": "v1.31.0"},
        },
    }
    pod = {
        "metadata": {
            "namespace": "default",
            "name": "prod-api",
            "uid": "uid-1",
            "labels": {"kubespot.io/class": "critical", "kubespot.io/priority": "100"},
            "annotations": {
                "kubespot.io/interruptible": "false",
                "kubespot.io/checkpointable": "false",
            },
        },
        "spec": {
            "nodeName": "worker-1",
            "schedulerName": "kubespot",
            "containers": [
                {"name": "app", "resources": {"requests": {"cpu": "250m", "memory": "256Mi"}}}
            ],
        },
        "status": {
            "phase": "Running",
            "containerStatuses": [{"ready": True, "restartCount": 0}],
        },
    }
    event = {
        "metadata": {"namespace": "default"},
        "involvedObject": {"namespace": "default", "kind": "Pod", "name": "prod-api"},
        "type": "Normal",
        "reason": "Scheduled",
        "message": "Bound prod-api to worker-1",
        "lastTimestamp": "2026-11-30T10:00:00Z",
    }

    return SimpleNamespace(
        list_node=lambda: SimpleNamespace(items=[node]),
        list_pod_for_all_namespaces=lambda: SimpleNamespace(items=[pod]),
        list_event_for_all_namespaces=lambda: SimpleNamespace(items=[event]),
    )


def test_unavailable_metrics_are_stored_as_null_with_reason(monkeypatch):
    col = mon_col.ClusterCollector()
    monkeypatch.setattr(col, "_k8s_client", _fake_k8s_client)
    # Simulate Prometheus down / empty
    monkeypatch.setattr(
        mon_col,
        "query_prometheus",
        lambda _q: ({}, "prometheus unreachable: connection refused"),
    )

    res = col.collect_once(push_to_backend=False)
    assert res["ok"] is True
    assert res["nodes"] == 1
    sample = col.last_metrics[0]
    assert sample["cpu_pct"] is None
    assert sample["memory_pct"] is None
    assert sample["ram_avail_mb"] is None
    assert "prometheus unreachable" in sample["unavailable_reason"]
    assert sample["pod_count"] == 1

    pod = col.last_pods[0]
    assert pod["workload_class"] == "critical"
    assert pod["priority"] == 100
    assert pod["interruptible"] is False


def test_monitoring_http_endpoints(monkeypatch):
    app = create_app(enable_loop=False)
    client = TestClient(app)
    assert client.get("/healthz").status_code == 200
    assert client.get("/metrics").status_code == 200
    assert "nodes" in client.get("/metrics/nodes").json()
    assert "pods" in client.get("/metrics/pods").json()
    assert "events" in client.get("/events").json()
