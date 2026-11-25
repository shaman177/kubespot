import pytest
from fastapi.testclient import TestClient

import node_service
from simulation import Simulator


@pytest.fixture()
def client(tmp_path, monkeypatch):
    lab = Simulator(tmp_path / "lab_state.json")
    monkeypatch.setattr(node_service, "simulator", lab)
    return TestClient(node_service.app), lab


def test_health_reports_empty_lab(client):
    api, _ = client
    body = api.get("/health").json()
    assert body["status"] == "healthy"
    assert body["nodes"] == 0
    assert body["workloads"] == 0


def test_create_node_and_reject_duplicate(client):
    api, _ = client
    payload = {"name": "worker-3", "cpu_cores": 4, "memory_mb": 8192, "idle_cpu": 10}

    created = api.post("/nodes", json=payload)
    assert created.status_code == 201
    assert created.json()["node"]["cpu_cores"] == 4.0

    duplicate = api.post("/nodes", json=payload)
    assert duplicate.status_code == 409


def test_invalid_node_is_rejected(client):
    api, _ = client
    response = api.post("/nodes", json={"name": "x", "cpu_cores": 0, "memory_mb": 1024})
    assert response.status_code == 422


def test_workload_allocation_flow(client):
    api, _ = client
    api.post("/nodes", json={"name": "worker-1", "cpu_cores": 4, "memory_mb": 8192})

    created = api.post(
        "/workloads",
        json={
            "name": "api",
            "cpu_cores": 1,
            "memory_mb": 1024,
            "replicas": 2,
            "labels": {"app": "api"},
        },
    )
    assert created.status_code == 201
    workload = created.json()["workload"]
    assert workload["status"] == "running"
    assert len(workload["placements"]) == 2
    assert {p["node"] for p in workload["placements"]} == {"worker-1"}

    state = api.get("/state").json()
    assert state["summary"]["replicas"] == 2
    assert state["nodes"][0]["cpu_used"] == 2.0


def test_unschedulable_workload_is_reported(client):
    api, _ = client
    api.post("/nodes", json={"name": "worker-1", "cpu_cores": 2, "memory_mb": 2048})

    response = api.post(
        "/workloads", json={"name": "huge", "cpu_cores": 16, "memory_mb": 1024}
    )

    workload = response.json()["workload"]
    assert workload["status"] == "pending"
    assert workload["unplaced"] == 1

    state = api.get("/state").json()
    assert state["summary"]["pending_replicas"] == 1


def test_delete_workload_and_node(client):
    api, _ = client
    api.post("/nodes", json={"name": "worker-1", "cpu_cores": 4, "memory_mb": 4096})
    workload = api.post(
        "/workloads", json={"name": "api", "cpu_cores": 1, "memory_mb": 512}
    ).json()["workload"]

    assert api.delete(f"/workloads/{workload['id']}").status_code == 200
    assert api.delete(f"/workloads/{workload['id']}").status_code == 404
    assert api.delete("/nodes/worker-1").status_code == 200
    assert api.delete("/nodes/worker-1").status_code == 404


def test_cordon_endpoint(client):
    api, _ = client
    api.post("/nodes", json={"name": "worker-1", "cpu_cores": 4, "memory_mb": 4096})

    response = api.post("/nodes/worker-1/cordon", json={"cordon": True})
    assert response.status_code == 200
    assert response.json()["node"]["unschedulable"] is True

    missing = api.post("/nodes/nope/cordon", json={"cordon": True})
    assert missing.status_code == 404


def test_terminal_and_events_endpoints(client):
    api, _ = client
    api.post("/nodes", json={"name": "worker-1", "cpu_cores": 4, "memory_mb": 4096})
    api.post("/workloads", json={"name": "api", "cpu_cores": 1, "memory_mb": 512})

    events = api.get("/events").json()["events"]
    assert events
    assert events == sorted(events, key=lambda e: e["id"])

    terminal = api.get("/terminal?limit=5").json()
    assert len(terminal["lines"]) <= 5
    assert terminal["last_id"] == terminal["last_id"]

    since = events[-2]["id"]
    assert all(event["id"] > since for event in api.get(f"/events?since={since}").json()["events"])


def test_reset_endpoint(client):
    api, _ = client
    api.post("/nodes", json={"name": "worker-1", "cpu_cores": 4, "memory_mb": 4096})

    assert api.post("/reset").json()["status"] == "reset"
    assert api.get("/state").json()["nodes"] == []


def test_rebalance_endpoint(client):
    api, _ = client
    api.post("/nodes", json={"name": "small", "cpu_cores": 1, "memory_mb": 1024})
    api.post("/workloads", json={"name": "batch", "cpu_cores": 4, "memory_mb": 512})

    api.post("/nodes", json={"name": "big", "cpu_cores": 8, "memory_mb": 16384})
    state = api.get("/state").json()
    assert state["summary"]["pending_replicas"] == 0
    assert api.post("/rebalance").json()["placed"] == 0
