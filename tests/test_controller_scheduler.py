"""Integration tests for Python controller scheduler (bind, 409 retry, unschedulable, ML/Prom fallback, /state)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import requests
from fastapi.testclient import TestClient
from kubernetes.client.rest import ApiException

import scoring
from backend.app import db as backend_db
from backend.app.main import create_app
from controller.scheduler import ControllerStats, KubeSpotScheduler
from kubespot_common.config import KubeSpotSettings


def _node(name: str, ip: str, cpu: str = "4", mem: str = "8192Mi", ready: bool = True, role: str = "worker"):
    labels = {f"node-role.kubernetes.io/{role}": ""} if role != "worker" else {}
    return SimpleNamespace(
        metadata=SimpleNamespace(name=name, labels=labels),
        spec=SimpleNamespace(unschedulable=False, taints=[]),
        status=SimpleNamespace(
            addresses=[SimpleNamespace(type="InternalIP", address=ip)],
            conditions=[SimpleNamespace(type="Ready", status="True" if ready else "False")],
            allocatable={"cpu": cpu, "memory": mem},
            node_info=SimpleNamespace(kubelet_version="v1.36.4"),
        ),
    )


def _pod(
    name: str,
    *,
    ns: str = "default",
    scheduler_name: str = "kubespot-scheduler",
    node_name: str | None = None,
    phase: str = "Pending",
    cpu: str = "200m",
    mem: str = "256Mi",
    w_class: str = "batch",
    priority: str | None = None,
):
    ann = {"kubespot.io/class": w_class}
    if priority is not None:
        ann["kubespot.io/priority"] = priority
    return SimpleNamespace(
        metadata=SimpleNamespace(name=name, namespace=ns, uid=f"uid-{name}", labels={}, annotations=ann),
        spec=SimpleNamespace(
            scheduler_name=scheduler_name,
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


class _FakeCoreV1:
    def __init__(self, nodes, pods):
        self._nodes = nodes
        self._pods = pods
        self.bindings: list[tuple[str, str, str]] = []
        self.bind_side_effects: list[Exception | None] = []
        self.reread_node_name: str | None = None

    def list_node(self):
        return SimpleNamespace(items=self._nodes)

    def list_pod_for_all_namespaces(self):
        return SimpleNamespace(items=self._pods)

    def read_namespaced_pod(self, name: str, namespace: str):
        for p in self._pods:
            if p.metadata.name == name and p.metadata.namespace == namespace:
                if self.reread_node_name is not None:
                    p.spec.node_name = self.reread_node_name
                return p
        raise ApiException(status=404, reason="Not Found")

    def create_namespaced_pod_binding(self, name: str, namespace: str, body, _preload_content: bool = True):
        if self.bind_side_effects:
            effect = self.bind_side_effects.pop(0)
            if effect is not None:
                raise effect
        target = body.target.name
        self.bindings.append((namespace, name, target))
        for p in self._pods:
            if p.metadata.name == name and p.metadata.namespace == namespace:
                p.spec.node_name = target
                p.status.phase = "Running"


class _BridgeHTTP:
    """Routes controller HTTP calls to Backend TestClient, with configurable ML & Prometheus stubs."""

    def __init__(self, client: TestClient, *, ml_up: bool = True, prom_up: bool = True) -> None:
        self.client = client
        self.ml_up = ml_up
        self.prom_up = prom_up

    def get(self, url: str, params=None, timeout: float = 3.0):
        if "9090" in url or "/api/v1/query" in url:
            if not self.prom_up:
                raise requests.ConnectionError("prometheus unreachable")
            q = (params or {}).get("query", "")
            if "MemAvailable" in q and "MemTotal" not in q:
                data = [
                    {"metric": {"instance": "172.18.0.2:9100"}, "value": [0, "5000"]},
                    {"metric": {"instance": "172.18.0.3:9100"}, "value": [0, "6500"]},
                ]
            elif "MemTotal" in q:
                data = [
                    {"metric": {"instance": "172.18.0.2:9100"}, "value": [0, "40.0"]},
                    {"metric": {"instance": "172.18.0.3:9100"}, "value": [0, "20.0"]},
                ]
            else:
                data = [
                    {"metric": {"instance": "172.18.0.2:9100"}, "value": [0, "45.0"]},
                    {"metric": {"instance": "172.18.0.3:9100"}, "value": [0, "15.0"]},
                ]
            return _FakeResp({"status": "success", "data": {"result": data}})
        raise AssertionError(f"Unexpected GET {url}")

    def post(self, url: str, json=None, headers=None, timeout: float = 5.0):
        if "/predict" in url:
            if not self.ml_up:
                raise requests.ConnectionError("ml unreachable")
            cpu_now = float((json or {}).get("cpu_now", 20.0))
            mem_now = float((json or {}).get("memory_now_pct", 25.0))
            return _FakeResp(
                {
                    "predicted_cpu_5m": round(cpu_now + 2.0, 2),
                    "predicted_memory_5m": round(mem_now + 1.0, 2),
                    "spare_cpu_pct": round(100.0 - (cpu_now + 2.0), 2),
                    "spare_memory_mb": float((json or {}).get("ram_avail_mb", 4096.0)),
                }
            )
        if "/internal/v1/" in url:
            rel = "/internal/v1/" + url.split("/internal/v1/", 1)[1]
            resp = self.client.post(rel, json=json, headers=headers)
            return _FakeResp(resp.json(), status_code=resp.status_code)
        raise AssertionError(f"Unexpected POST {url}")


class _FakeResp:
    def __init__(self, body: dict, status_code: int = 200) -> None:
        self._body = body
        self.status_code = status_code

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def json(self) -> dict:
        return self._body


@pytest.fixture()
def backend_client(tmp_path):
    backend_db.configure_database(f"sqlite:///{tmp_path / 'ctrl_test.db'}")
    backend_db.init_db()
    app = create_app()
    with TestClient(app) as client:
        yield client


def test_weighted_scoring_and_tie_break():
    parts_a = scoring.compute_weighted_score(
        annotations={"kubespot.io/class": "batch", "kubespot.io/checkpointable": "true"},
        labels={},
        pod_count=1,
        spare_cpu_pct=80.0,
        spare_memory_mb=6000.0,
        allocatable_memory_mb=8192.0,
        predicted_cpu_5m=20.0,
    )
    parts_b = scoring.compute_weighted_score(
        annotations={"kubespot.io/class": "batch"},
        labels={},
        pod_count=5,
        spare_cpu_pct=40.0,
        spare_memory_mb=3000.0,
        allocatable_memory_mb=8192.0,
        predicted_cpu_5m=60.0,
    )
    assert parts_a["total"] > parts_b["total"]
    assert parts_a["interruption_cost"] < parts_b["interruption_cost"]

    tied = [
        {"node_name": "worker-1", "pod_count": 2, "suitability_score": 60.00},
        {"node_name": "worker-2", "pod_count": 2, "suitability_score": 60.02},
    ]
    winner, info = scoring.choose_best_node(tied, last_selected={"worker-1": 100.0})
    assert winner is not None and winner["node_name"] == "worker-2"
    assert info["rule"] == "least_recently_selected"


def test_controller_binds_and_updates_state_and_decisions(backend_client: TestClient):
    nodes = [_node("worker-1", "172.18.0.2"), _node("worker-2", "172.18.0.3")]
    pod = _pod("batch-a")
    k8s = _FakeCoreV1(nodes, [pod])
    sched = KubeSpotScheduler(core_v1=k8s, cfg=KubeSpotSettings(), http=_BridgeHTTP(backend_client))

    results = sched.run_once()
    assert len(results) == 1
    assert results[0]["status"] == "scheduled"
    assert results[0]["selected_node"] == "worker-2"
    assert results[0]["scoring_mode"] == "ml"
    assert len(results[0]["candidates"]) == 2
    assert "score_parts" in results[0]["candidates"][0]
    assert k8s.bindings == [("default", "batch-a", "worker-2")]

    decs = backend_client.get("/api/v1/decisions").json()["decisions"]
    assert len(decs) == 1
    assert decs[0]["decision_id"] == results[0]["decision_id"]

    state = backend_client.get("/api/v1/state").json()
    assert state["cluster"]["nodes"] == 2
    assert len(state["decisions"]) == 1
    assert "services" in state


def test_controller_409_retry_succeeds_and_double_409_records_bind_failed(backend_client: TestClient):
    nodes = [_node("worker-1", "172.18.0.2"), _node("worker-2", "172.18.0.3")]
    pod_ok = _pod("retry-ok")
    k8s_ok = _FakeCoreV1(nodes, [pod_ok])
    k8s_ok.bind_side_effects = [ApiException(status=409, reason="Conflict"), None]
    stats = ControllerStats()
    sched = KubeSpotScheduler(
        core_v1=k8s_ok, cfg=KubeSpotSettings(), http=_BridgeHTTP(backend_client), stats=stats
    )
    res_ok = sched.run_once()[0]
    assert res_ok["status"] == "scheduled"
    assert stats.bind_retries_total == 1

    pod_fail = _pod("retry-fail")
    k8s_fail = _FakeCoreV1(nodes, [pod_fail])
    k8s_fail.bind_side_effects = [
        ApiException(status=409, reason="Conflict"),
        ApiException(status=409, reason="Conflict"),
    ]
    sched_fail = KubeSpotScheduler(
        core_v1=k8s_fail, cfg=KubeSpotSettings(), http=_BridgeHTTP(backend_client), stats=stats
    )
    res_fail = sched_fail.run_once()[0]
    assert res_fail["status"] == "bind_failed"
    assert "409" in res_fail["safety_reason"]


def test_controller_unschedulable_pod_recorded(backend_client: TestClient):
    nodes = [_node("worker-1", "172.18.0.2", cpu="2"), _node("worker-2", "172.18.0.3", cpu="2")]
    huge_pod = _pod("too-big", cpu="16")
    k8s = _FakeCoreV1(nodes, [huge_pod])
    sched = KubeSpotScheduler(core_v1=k8s, cfg=KubeSpotSettings(), http=_BridgeHTTP(backend_client))

    res = sched.run_once()[0]
    assert res["status"] == "unschedulable"
    assert res["selected_node"] is None
    assert len(res["filtered_out"]) == 2
    assert k8s.bindings == []


def test_controller_ml_down_and_prometheus_down_fallbacks(backend_client: TestClient):
    nodes = [_node("worker-1", "172.18.0.2"), _node("worker-2", "172.18.0.3")]

    pod_no_ml = _pod("no-ml")
    sched_no_ml = KubeSpotScheduler(
        core_v1=_FakeCoreV1(nodes, [pod_no_ml]),
        cfg=KubeSpotSettings(),
        http=_BridgeHTTP(backend_client, ml_up=False, prom_up=True),
    )
    res_ml = sched_no_ml.run_once()[0]
    assert res_ml["status"] == "scheduled"
    assert res_ml["scoring_mode"] == "fallback"

    pod_no_prom = _pod("no-prom")
    sched_no_prom = KubeSpotScheduler(
        core_v1=_FakeCoreV1(nodes, [pod_no_prom]),
        cfg=KubeSpotSettings(),
        http=_BridgeHTTP(backend_client, ml_up=True, prom_up=False),
    )
    res_prom = sched_no_prom.run_once()[0]
    assert res_prom["status"] == "scheduled"
    assert all(c["prometheus_available"] is False for c in res_prom["candidates"])
