"""Tests for F6 Python reclamation controller (ranking, safety rejection, PDB 429, release timeout, full cycle)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
import requests
from fastapi.testclient import TestClient
from kubernetes.client.rest import ApiException

from backend.app import db as backend_db
from backend.app.main import create_app
from backend.app.routers.internal import get_db_safety_engine
from controller.reclaimer import KubeSpotReclaimer, plan_for_pod, rank_victims
from controller.scheduler import KubeSpotScheduler
from kubespot_common.config import KubeSpotSettings


def _node(name: str, ip: str, cpu: str = "2", mem: str = "4096Mi"):
    return SimpleNamespace(
        metadata=SimpleNamespace(name=name, labels={}),
        spec=SimpleNamespace(unschedulable=False, taints=[]),
        status=SimpleNamespace(
            addresses=[SimpleNamespace(type="InternalIP", address=ip)],
            conditions=[SimpleNamespace(type="Ready", status="True")],
            allocatable={"cpu": cpu, "memory": mem},
            node_info=SimpleNamespace(kubelet_version="v1.36.4"),
        ),
    )


def _pod(
    name: str,
    *,
    ns: str = "default",
    node_name: str | None = None,
    phase: str = "Running",
    cpu: str = "1",
    mem: str = "1024Mi",
    w_class: str = "batch",
    priority: str = "10",
    interruptible: str = "true",
    checkpointable: str = "false",
    deadline: str | None = None,
    owners=None,
):
    ann = {
        "kubespot.io/class": w_class,
        "kubespot.io/priority": priority,
        "kubespot.io/interruptible": interruptible,
        "kubespot.io/checkpointable": checkpointable,
    }
    if deadline:
        ann["kubespot.io/deadline"] = deadline
    return SimpleNamespace(
        metadata=SimpleNamespace(
            name=name,
            namespace=ns,
            uid=f"uid-{ns}-{name}",
            labels={},
            annotations=ann,
            deletion_timestamp=None,
            owner_references=owners or [],
        ),
        spec=SimpleNamespace(
            scheduler_name="kubespot-scheduler",
            node_name=node_name,
            tolerations=[],
            node_selector=None,
            affinity=None,
            overhead=None,
            init_containers=[],
            containers=[
                SimpleNamespace(resources=SimpleNamespace(requests={"cpu": cpu, "memory": mem}))
            ],
        ),
        status=SimpleNamespace(phase=phase, container_statuses=[]),
    )


class _ReclaimFakeK8s:
    def __init__(self, nodes, pods, *, evict_error: Exception | None = None, remove_on_evict: bool = True):
        self._nodes = nodes
        self._pods = pods
        self.evict_error = evict_error
        self.remove_on_evict = remove_on_evict
        self.evicted: list[tuple[str, str]] = []
        self.bindings: list[tuple[str, str, str]] = []

    def list_node(self):
        return SimpleNamespace(items=self._nodes)

    def list_pod_for_all_namespaces(self):
        return SimpleNamespace(items=self._pods)

    def create_namespaced_pod_eviction(self, name: str, namespace: str, body, _preload_content: bool = True):
        if self.evict_error is not None:
            raise self.evict_error
        self.evicted.append((namespace, name))
        if self.remove_on_evict:
            self._pods = [
                p for p in self._pods if not (p.metadata.namespace == namespace and p.metadata.name == name)
            ]

    def create_namespaced_pod_binding(self, name: str, namespace: str, body, _preload_content: bool = True):
        target = body.target.name
        self.bindings.append((namespace, name, target))
        for p in self._pods:
            if p.metadata.name == name and p.metadata.namespace == namespace:
                p.spec.node_name = target
                p.status.phase = "Running"


class _BackendBridge:
    def __init__(self, client: TestClient) -> None:
        self.client = client

    def get(self, url: str, params=None, timeout: float = 3.0):
        raise requests.ConnectionError("prom offline")

    def post(self, url: str, json=None, headers=None, timeout: float = 5.0):
        if "/predict" in url:
            raise requests.ConnectionError("ml offline")
        if "/internal/v1/" in url:
            rel = "/internal/v1/" + url.split("/internal/v1/", 1)[1]
            r = self.client.post(rel, json=json, headers=headers)
            return _Resp(r.json(), r.status_code)
        raise AssertionError(url)

    def patch(self, url: str, json=None, headers=None, timeout: float = 5.0):
        rel = "/internal/v1/" + url.split("/internal/v1/", 1)[1]
        r = self.client.patch(rel, json=json, headers=headers)
        return _Resp(r.json(), r.status_code)


class _Resp:
    def __init__(self, body: dict, status_code: int = 200) -> None:
        self._body = body
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def json(self) -> dict:
        return self._body


@pytest.fixture()
def api(tmp_path):
    backend_db.configure_database(f"sqlite:///{tmp_path / 'reclaim_test.db'}")
    backend_db.init_db()
    with TestClient(create_app()) as client:
        get_db_safety_engine().reset_window()
        yield client


def test_rank_victims_respects_eligibility_and_cost_order():
    ds_owner = [SimpleNamespace(kind="DaemonSet")]
    pods = [
        _pod("kube-dns", ns="kube-system", node_name="worker-1"),
        _pod("ds-agent", node_name="worker-1", owners=ds_owner),
        _pod("prod-db", node_name="worker-1", w_class="critical", priority="100"),
        _pod("pinned-job", node_name="worker-1", interruptible="false"),
        _pod("batch-hi", node_name="worker-1", priority="40", checkpointable="false"),
        _pod("batch-ckpt", node_name="worker-1", priority="30", checkpointable="true"),
        _pod("batch-low-nonckpt", node_name="worker-1", priority="5", checkpointable="false"),
    ]
    ranked = rank_victims(pods)
    assert [v.name for v in ranked] == ["batch-ckpt", "batch-low-nonckpt", "batch-hi"]


def test_reclaim_safety_rejection_prevents_eviction(api: TestClient):
    nodes = [_node("worker-1", "172.18.0.2", cpu="2", mem="4096Mi")]
    # Imminent deadline victim passes node filter ranking but must be blocked by Safety Engine
    imminent = (datetime.now(UTC) + timedelta(seconds=30)).isoformat()
    pods = [
        _pod("urgent-batch", node_name="worker-1", cpu="1.5", mem="2048Mi", deadline=imminent),
        _pod("prod-api", node_name="worker-1", cpu="0.5", mem="1024Mi", w_class="critical", priority="100"),
        _pod("crit-pending", node_name=None, phase="Pending", cpu="1.5", mem="2048Mi", w_class="critical", priority="100"),
    ]
    k8s = _ReclaimFakeK8s(nodes, pods)
    rec = KubeSpotReclaimer(
        core_v1=k8s,
        cfg=KubeSpotSettings(),
        http=_BackendBridge(api),
        poll_interval_seconds=0.01,
        verify_timeout_seconds=0.1,
    )
    outcomes = rec.reconcile_once()
    assert len(outcomes) == 1
    assert outcomes[0]["status"] == "rejected"
    assert outcomes[0]["reason_code"] == "deadline_at_risk"
    assert k8s.evicted == []

    actions = api.get("/api/v1/actions").json()["actions"]
    assert len(actions) == 1
    assert actions[0]["status"] == "rejected"


def test_reclaim_pdb_429_blocks_eviction(api: TestClient):
    nodes = [_node("worker-1", "172.18.0.2", cpu="2", mem="4096Mi")]
    pods = [
        _pod("batch-pdb", node_name="worker-1", cpu="1.5", mem="2048Mi", checkpointable="true"),
        _pod("crit-pending", node_name=None, phase="Pending", cpu="1.5", mem="2048Mi", w_class="critical", priority="100"),
    ]
    k8s = _ReclaimFakeK8s(nodes, pods, evict_error=ApiException(status=429, reason="Too Many Requests"))
    rec = KubeSpotReclaimer(
        core_v1=k8s,
        cfg=KubeSpotSettings(),
        http=_BackendBridge(api),
        poll_interval_seconds=0.01,
        verify_timeout_seconds=0.1,
    )
    res = rec.reconcile_once()[0]
    assert res["status"] == "rejected"
    assert res["reason_code"] == "pdb_blocked"


def test_reclaim_release_verification_timeout(api: TestClient):
    nodes = [_node("worker-1", "172.18.0.2", cpu="2", mem="4096Mi")]
    pods = [
        _pod("stubborn-batch", node_name="worker-1", cpu="1.5", mem="2048Mi", checkpointable="true"),
        _pod("crit-pending", node_name=None, phase="Pending", cpu="1.5", mem="2048Mi", w_class="critical", priority="100"),
    ]
    k8s = _ReclaimFakeK8s(nodes, pods, remove_on_evict=False)
    rec = KubeSpotReclaimer(
        core_v1=k8s,
        cfg=KubeSpotSettings(),
        http=_BackendBridge(api),
        poll_interval_seconds=0.02,
        verify_timeout_seconds=0.05,
    )
    res = rec.reconcile_once()[0]
    assert res["status"] == "failed"
    assert res["reason_code"] == "capacity_release_timeout"


def test_full_reclaim_evict_verify_and_schedule_critical_pod(api: TestClient):
    nodes = [
        _node("worker-1", "172.18.0.2", cpu="2", mem="4096Mi"),
        _node("worker-2", "172.18.0.3", cpu="2", mem="4096Mi"),
    ]
    pods = [
        _pod("b-nonckpt", node_name="worker-1", cpu="1.5", mem="2048Mi", priority="10", checkpointable="false"),
        _pod("b-ckpt", node_name="worker-2", cpu="1.5", mem="2048Mi", priority="10", checkpointable="true"),
        _pod("crit-1", node_name=None, phase="Pending", cpu="1.5", mem="2048Mi", w_class="critical", priority="100"),
    ]
    plan = plan_for_pod(nodes, pods, pods[-1])
    assert plan is not None
    assert plan.target_node == "worker-2"
    assert [v.name for v in plan.victims] == ["b-ckpt"]

    k8s = _ReclaimFakeK8s(nodes, pods)
    bridge = _BackendBridge(api)
    rec = KubeSpotReclaimer(
        core_v1=k8s,
        cfg=KubeSpotSettings(),
        http=bridge,
        poll_interval_seconds=0.01,
        verify_timeout_seconds=1.0,
    )
    reclaim_out = rec.reconcile_once()
    assert len(reclaim_out) == 1
    assert reclaim_out[0]["status"] == "executed"
    assert k8s.evicted == [("default", "b-ckpt")]

    sched = KubeSpotScheduler(core_v1=k8s, cfg=KubeSpotSettings(), http=bridge)
    sched_out = sched.run_once()
    assert len(sched_out) == 1
    assert sched_out[0]["status"] == "scheduled"
    assert sched_out[0]["selected_node"] == "worker-2"
    assert k8s.bindings == [("default", "crit-1", "worker-2")]

    actions = api.get("/api/v1/actions").json()["actions"]
    assert actions[0]["status"] == "executed"
    steps = [s["step"] for s in actions[0]["timeline"]]
    assert steps == ["proposed", "approved", "evicted", "verified"]
