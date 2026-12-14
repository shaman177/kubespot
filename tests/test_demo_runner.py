"""Tests for F8 deterministic 4-step demo runner API, idempotent reset, and SSE events."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from backend.app import db as backend_db
from backend.app.demo import DemoRunner
from backend.app.main import create_app
from backend.app.sse import broker


class _FakeDemoK8s:
    def __init__(self) -> None:
        self.pods: dict[str, object] = {}
        self.deleted_calls: int = 0

    def list_namespaced_pod(self, namespace: str, label_selector: str | None = None):
        return SimpleNamespace(items=list(self.pods.values()))

    def create_namespaced_pod(self, namespace: str, body):
        name = body.metadata.name
        node = {
            "kubespot-demo-batch-1": "kubespot-cluster-worker",
            "kubespot-demo-batch-2": "kubespot-cluster-worker2",
            "kubespot-demo-batch-3": "kubespot-cluster-worker3",
            "kubespot-demo-critical-1": "kubespot-cluster-worker",
        }.get(name, "kubespot-cluster-worker")
        pod = SimpleNamespace(
            metadata=SimpleNamespace(name=name, namespace=namespace),
            spec=SimpleNamespace(node_name=node),
            status=SimpleNamespace(phase="Running"),
        )
        self.pods[name] = pod
        return pod

    def read_namespaced_pod(self, name: str, namespace: str):
        return self.pods[name]

    def delete_namespaced_pod(self, name: str, namespace: str, grace_period_seconds: int = 0):
        self.deleted_calls += 1
        self.pods.pop(name, None)


def test_demo_runner_4_steps_sse_and_idempotent_reset(tmp_path, monkeypatch):
    backend_db.configure_database(f"sqlite:///{tmp_path / 'f8_demo.db'}")
    backend_db.init_db()

    fake_k8s = _FakeDemoK8s()
    runner = DemoRunner(
        k8s_factory=lambda: fake_k8s,
        poll_interval_seconds=0.01,
        step_timeout_seconds=2.0,
    )
    monkeypatch.setattr("backend.app.demo.demo_runner", runner)

    published: list[tuple[str, dict]] = []
    orig_publish = broker.publish

    def spy_publish(event_type: str, data: dict):
        published.append((event_type, data))
        orig_publish(event_type, data)

    monkeypatch.setattr(broker, "publish", spy_publish)

    with TestClient(create_app()) as client:
        # Initial status
        st0 = client.get("/api/v1/demo/status").json()
        assert st0["status"] == "idle"
        assert st0["step"] == 0

        # Run full scenario synchronously via wait=true
        res = client.post("/api/v1/demo/run?wait=true").json()
        assert res["status"] == "completed"
        assert res["step"] == 4
        assert len(res["batch_placements"]) == 3
        assert res["critical_placement"]["pod"] == "kubespot-demo-critical-1"
        assert all(s["status"] == "done" for s in res["steps"])

        # SSE stream received demo-step and state events
        event_types = [t for t, _ in published]
        assert "demo-step" in event_types
        assert "state" in event_types

        # /api/v1/state includes demo block
        assert client.get("/api/v1/state").json()["demo"]["status"] == "completed"

        # Reset twice (idempotent)
        r1 = client.post("/api/v1/demo/reset")
        assert r1.status_code == 200
        assert r1.json()["status"] == "idle"
        assert r1.json()["deleted_pods"] == 4

        r2 = client.post("/api/v1/demo/reset")
        assert r2.status_code == 200
        assert r2.json()["status"] == "idle"
        assert r2.json()["deleted_pods"] == 0
