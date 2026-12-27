"""Tests for the 7-workload dynamic-capacity demo runner, rescheduling, and idempotent reset."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import placement
from backend.app import db as backend_db
from backend.app.demo import DemoRunner, build_demo_pod_manifest, compute_demo_plan
from backend.app.main import create_app
from backend.app.models import Action
from backend.app.sse import broker
from backend.app.terminal import terminal_buffer


def _make_node(name: str, cpu: str = "8", mem: str = "8192Mi", *, control_plane: bool = False):
    taints = (
        [SimpleNamespace(key="node-role.kubernetes.io/control-plane", effect="NoSchedule")]
        if control_plane
        else []
    )
    return SimpleNamespace(
        metadata=SimpleNamespace(name=name, labels={}),
        spec=SimpleNamespace(unschedulable=False, taints=taints),
        status=SimpleNamespace(
            conditions=[SimpleNamespace(type="Ready", status="True")],
            allocatable={"cpu": cpu, "memory": mem},
        ),
    )


class _DynamicFakeDemoK8s:
    """Simulates a 3-worker cluster, KubeSpot placement spread, and 2 reclamations."""

    def __init__(self, worker_cpu: str = "8") -> None:
        self.nodes = [
            _make_node("cp-1", "4", "4096Mi", control_plane=True),
            _make_node("worker-1", worker_cpu, "8192Mi"),
            _make_node("worker-2", worker_cpu, "8192Mi"),
            _make_node("worker-3", worker_cpu, "8192Mi"),
        ]
        self.pods: dict[str, object] = {}
        self.deleted_calls: int = 0
        self.evicted_for_crit = 0

    def list_node(self):
        return SimpleNamespace(items=list(self.nodes))

    def list_pod_for_all_namespaces(self):
        return SimpleNamespace(items=list(self.pods.values()))

    def list_namespaced_pod(self, namespace: str, label_selector: str | None = None):
        return SimpleNamespace(items=list(self.pods.values()))

    def create_namespaced_pod(self, namespace: str, body):
        name = body.metadata.name
        node_map = {
            "etl-nightly-batch": "worker-1",
            "log-compactor-batch": "worker-2",
            "ml-feature-backfill": "worker-3",
            "report-renderer-std": "worker-1",
            "cache-warmer-std": "worker-2",
            "api-gateway-prod": "worker-1",
            "payment-engine-critical": "worker-2",
            "etl-nightly-batch-restarted": "worker-3",
        }
        # Simulate real reclamation removing lowest-priority victims before critical pods bind
        if name == "api-gateway-prod" and "etl-nightly-batch" in self.pods:
            self.pods.pop("etl-nightly-batch", None)
            self._record_fake_reclaim(name, "worker-1", "default/etl-nightly-batch")
        if name == "payment-engine-critical" and "log-compactor-batch" in self.pods:
            self.pods.pop("log-compactor-batch", None)
            self._record_fake_reclaim(name, "worker-2", "default/log-compactor-batch")

        pod = SimpleNamespace(
            metadata=SimpleNamespace(
                name=name,
                namespace=namespace,
                labels=dict(body.metadata.labels or {}),
                annotations=dict(body.metadata.annotations or {}),
            ),
            spec=SimpleNamespace(
                node_name=node_map.get(name, "worker-3"),
                containers=body.spec.containers,
            ),
            status=SimpleNamespace(
                phase="Running",
                container_statuses=[SimpleNamespace(ready=True, restart_count=0)],
            ),
        )
        self.pods[name] = pod
        return pod

    def _record_fake_reclaim(self, crit_name: str, node: str, victim: str) -> None:
        self.evicted_for_crit += 1
        with backend_db.SessionLocal() as db:
            db.add(
                Action(
                    action_id=f"reclaim-fake-{self.evicted_for_crit}",
                    correlation_id=f"corr-{self.evicted_for_crit}",
                    action_type="reclaim",
                    source_component="reclaimer",
                    target_workload=f"default/{crit_name}",
                    target_node=node,
                    requested_resources={"victims": [victim]},
                    status="executed",
                    safety_reason_code="capacity_released",
                    safety_reason=f"Confirmed freed capacity on {node}",
                    timeline=[],
                )
            )
            db.commit()

    def read_namespaced_pod(self, name: str, namespace: str):
        if name not in self.pods:
            from kubernetes.client.rest import ApiException

            raise ApiException(status=404, reason="Not Found")
        return self.pods[name]

    def delete_namespaced_pod(self, name: str, namespace: str, grace_period_seconds: int = 0):
        self.deleted_calls += 1
        self.pods.pop(name, None)


def test_compute_demo_plan_adapts_to_different_cluster_sizes():
    big_nodes = [_make_node("cp", "4", control_plane=True), _make_node("w1", "8"), _make_node("w2", "8"), _make_node("w3", "8")]
    small_nodes = [_make_node("cp", "2", control_plane=True), _make_node("w1", "4"), _make_node("w2", "4"), _make_node("w3", "4")]

    big_plan = compute_demo_plan(big_nodes, [])
    small_plan = compute_demo_plan(small_nodes, [])
    big_batch = next(w for w in big_plan["workloads"] if w.name == "etl-nightly-batch")
    small_batch = next(w for w in small_plan["workloads"] if w.name == "etl-nightly-batch")
    assert big_batch.cpu_cores > small_batch.cpu_cores
    assert all(not w.checkpointable for w in big_plan["workloads"])
    assert not next(w for w in big_plan["workloads"] if w.name == "cache-warmer-std").interruptible

    # Insufficient worker count fails cleanly with explicit error
    with pytest.raises(RuntimeError, match="at least 2 Ready schedulable worker nodes"):
        compute_demo_plan([_make_node("cp", "4", control_plane=True), _make_node("w1", "8")], [])


def test_build_demo_pod_manifest_load_modes_keep_valid_requests_and_limits():
    spec = compute_demo_plan(
        [_make_node("w1", "8"), _make_node("w2", "8"), _make_node("w3", "8")], []
    )["workloads"][0]
    p_none = build_demo_pod_manifest(spec, load_mode="none")
    p_low = build_demo_pod_manifest(spec, load_mode="low")
    req_none = placement.requested_resources(p_none)
    assert req_none["cpu"] == pytest.approx(spec.cpu_cores, abs=0.01)
    assert p_low.spec.containers[0].command is not None
    assert p_low.spec.containers[0].readiness_probe is not None


def test_demo_runner_7_workloads_reclaims_protected_reschedule_and_reset(tmp_path, monkeypatch):
    backend_db.configure_database(f"sqlite:///{tmp_path / 'demo7.db'}")
    backend_db.init_db()
    terminal_buffer.clear()

    fake_k8s = _DynamicFakeDemoK8s()
    runner = DemoRunner(
        k8s_factory=lambda: fake_k8s,
        poll_interval_seconds=0.01,
        step_timeout_seconds=3.0,
    )
    monkeypatch.setattr("backend.app.demo.demo_runner", runner)

    published: list[tuple[str, dict]] = []
    orig_publish = broker.publish

    def spy_publish(event_type: str, data: dict):
        published.append((event_type, data))
        orig_publish(event_type, data)

    monkeypatch.setattr(broker, "publish", spy_publish)

    with TestClient(create_app()) as client:
        st0 = client.get("/api/v1/demo/status").json()
        assert st0["status"] == "idle"

        res = client.post("/api/v1/demo/run?wait=true&load_mode=none").json()
        assert res["status"] == "completed"
        assert res["step"] == 4
        assert len(res["batch_placements"]) == 5
        assert res["critical_placements"] == {
            "api-gateway-prod": "worker-1",
            "payment-engine-critical": "worker-2",
        }
        assert res["verified_reclaim_actions"] == 2
        assert "default/cache-warmer-std@worker-2" in res["protected_workloads"]
        assert "etl-nightly-batch-restarted" in res["rescheduled_workloads"]
        assert all(s["status"] == "done" for s in res["steps"])

        term_events = client.get("/api/v1/terminal").json()["events"]
        assert any(e["category"] == "RESCHEDULE" and e["outcome"] == "restarted_no_checkpoint" for e in term_events)
        assert "demo-step" in [t for t, _ in published]

        r1 = client.post("/api/v1/demo/reset").json()
        assert r1["status"] == "idle"
        assert r1["deleted_pods"] == 6  # 5 survivors + 1 restarted pod (2 victims already evicted)

        r2 = client.post("/api/v1/demo/reset").json()
        assert r2["status"] == "idle"
        assert r2["deleted_pods"] == 0
