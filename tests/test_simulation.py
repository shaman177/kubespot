import json

import pytest

from simulation import (
    Simulator,
    choose,
    evaluate,
    format_event,
    momentum_prediction,
    node_snapshot,
    node_usage,
    render_report,
)


def build(tmp_path) -> Simulator:
    return Simulator(tmp_path / "lab_state.json")


def test_node_capacity_is_reported(tmp_path):
    sim = build(tmp_path)
    sim.add_node("worker-1", cpu_cores=4, memory_mb=8192, idle_cpu=10)
    snapshot = sim.nodes()[0]

    assert snapshot["name"] == "worker-1"
    assert snapshot["cpu_free"] == 4.0
    assert snapshot["memory_free_mb"] == 8192.0
    assert snapshot["cpu_percent"] == 0.0
    assert snapshot["idle_cpu"] == 10.0


def test_workload_is_allocated_to_the_best_node(tmp_path):
    sim = build(tmp_path)
    sim.add_node("worker-1", cpu_cores=4, memory_mb=8192, idle_cpu=10)
    sim.add_node("worker-2", cpu_cores=4, memory_mb=8192, idle_cpu=40)

    workload = sim.submit("api", cpu_cores=1, memory_mb=1024, replicas=1)

    assert workload["status"] == "running"
    assert workload["placements"][0]["node"] == "worker-1"
    usage = node_usage(sim.state, "worker-1")
    assert usage["cpu_cores"] == 1.0
    assert usage["memory_mb"] == 1024.0
    assert usage["pod_count"] == 1


def test_replicas_spread_across_nodes(tmp_path):
    sim = build(tmp_path)
    sim.add_node("worker-1", cpu_cores=2, memory_mb=4096, idle_cpu=5)
    sim.add_node("worker-2", cpu_cores=2, memory_mb=4096, idle_cpu=5)

    workload = sim.submit("web", cpu_cores=1, memory_mb=1024, replicas=2)

    nodes = {p["node"] for p in workload["placements"]}
    assert workload["status"] == "running"
    assert len(workload["placements"]) == 2
    assert len(nodes) == 2


def test_oversized_workload_stays_pending(tmp_path):
    sim = build(tmp_path)
    sim.add_node("worker-1", cpu_cores=2, memory_mb=4096)

    workload = sim.submit("huge", cpu_cores=8, memory_mb=1024, replicas=1)

    assert workload["status"] == "pending"
    assert workload["unplaced"] == 1
    assert workload["placements"] == []
    reasons = {r["reason"] for r in workload["last_rejections"]}
    assert any("insufficient CPU" in reason for reason in reasons)


def test_adding_a_node_rebalances_pending_workloads(tmp_path):
    sim = build(tmp_path)
    sim.add_node("small", cpu_cores=1, memory_mb=1024)
    workload = sim.submit("batch", cpu_cores=4, memory_mb=2048, replicas=1)
    assert workload["status"] == "pending"

    sim.add_node("big", cpu_cores=8, memory_mb=16384)

    stored = sim.state["workloads"][workload["id"]]
    assert stored["status"] == "running"
    assert stored["placements"][0]["node"] == "big"


def test_taint_blocks_unless_tolerated(tmp_path):
    sim = build(tmp_path)
    sim.add_node(
        "gpu",
        cpu_cores=8,
        memory_mb=16384,
        taints=[{"key": "dedicated", "value": "gpu", "effect": "NoSchedule"}],
    )

    rejected = sim.submit("plain", cpu_cores=1, memory_mb=512)
    assert rejected["status"] == "pending"

    tolerated = sim.submit(
        "trainer",
        cpu_cores=1,
        memory_mb=512,
        tolerations=[
            {"key": "dedicated", "operator": "Equal", "value": "gpu", "effect": "NoSchedule"}
        ],
    )
    assert tolerated["status"] == "running"
    assert tolerated["placements"][0]["node"] == "gpu"


def test_node_selector_is_enforced(tmp_path):
    sim = build(tmp_path)
    sim.add_node("a", cpu_cores=4, memory_mb=4096, labels={"zone": "a"})
    sim.add_node("b", cpu_cores=4, memory_mb=4096, labels={"zone": "b"})

    workload = sim.submit(
        "zoned", cpu_cores=1, memory_mb=512, node_selector={"zone": "b"}
    )

    assert workload["placements"][0]["node"] == "b"


def test_cordon_blocks_and_uncordon_rebalances(tmp_path):
    sim = build(tmp_path)
    sim.add_node("worker-1", cpu_cores=4, memory_mb=4096)
    sim.set_cordon("worker-1", True)

    workload = sim.submit("pending", cpu_cores=1, memory_mb=512)
    assert workload["status"] == "pending"

    sim.set_cordon("worker-1", False)
    stored = sim.state["workloads"][workload["id"]]
    assert stored["status"] == "running"
    assert stored["placements"][0]["node"] == "worker-1"


def test_deleting_workload_releases_capacity(tmp_path):
    sim = build(tmp_path)
    sim.add_node("worker-1", cpu_cores=2, memory_mb=2048)
    workload = sim.submit("api", cpu_cores=1, memory_mb=1024)

    assert sim.delete_workload(workload["id"])
    assert node_usage(sim.state, "worker-1")["cpu_cores"] == 0.0
    assert sim.state["workloads"] == {}


def test_deleting_node_evicts_replicas(tmp_path):
    sim = build(tmp_path)
    sim.add_node("worker-1", cpu_cores=4, memory_mb=4096)
    workload = sim.submit("api", cpu_cores=1, memory_mb=512)

    assert sim.remove_node("worker-1")
    stored = sim.state["workloads"][workload["id"]]
    assert stored["status"] == "pending"
    assert stored["unplaced"] == 1


def test_state_persists_across_instances(tmp_path):
    path = tmp_path / "lab_state.json"
    first = Simulator(path)
    first.add_node("worker-1", cpu_cores=4, memory_mb=4096)
    first.submit("api", cpu_cores=1, memory_mb=512)

    second = Simulator(path)

    assert [node["name"] for node in second.nodes()] == ["worker-1"]
    assert second.nodes()[0]["pods"] == 1
    assert len(second.workloads()) == 1
    assert json.loads(path.read_text(encoding="utf-8"))["nodes"]


def test_duplicate_and_invalid_nodes_are_rejected(tmp_path):
    sim = build(tmp_path)
    sim.add_node("worker-1", cpu_cores=4, memory_mb=4096)

    with pytest.raises(ValueError, match="already exists"):
        sim.add_node("worker-1", cpu_cores=4, memory_mb=4096)
    with pytest.raises(ValueError, match="positive"):
        sim.add_node("worker-2", cpu_cores=0, memory_mb=4096)


def test_events_are_monotonic_and_renderable(tmp_path):
    sim = build(tmp_path)
    sim.add_node("worker-1", cpu_cores=4, memory_mb=4096)
    sim.submit("api", cpu_cores=1, memory_mb=512)

    events = sim.events_since(0)
    ids = [event["id"] for event in events]
    assert ids == sorted(ids)
    assert len(ids) == len(set(ids))
    assert "node worker-1 joined" in format_event(events[0])
    assert "-> worker-1" in events[-1]["message"]


def test_predictor_injection_changes_scoring_mode(tmp_path):
    sim = Simulator(tmp_path / "lab_state.json", predictor=lambda m: (99.0, "stub"))
    sim.add_node("worker-1", cpu_cores=4, memory_mb=4096)
    workload = sim.submit("api", cpu_cores=1, memory_mb=512)

    placement = workload["placements"][0]
    assert placement["mode"] == "stub"
    assert placement["predicted_cpu_5m"] == 99.0
    assert placement["candidates"][0]["scoring_mode"] == "stub"


def test_momentum_prediction_is_bounded():
    high, mode = momentum_prediction(
        {"cpu_now": 99.0, "cpu_1m_ago": 10.0, "cpu_5m_avg": 10.0, "ram_avail_mb": 1, "pod_count": 0}
    )
    low, _ = momentum_prediction(
        {"cpu_now": 1.0, "cpu_1m_ago": 90.0, "cpu_5m_avg": 90.0, "ram_avail_mb": 1, "pod_count": 0}
    )
    assert mode == "simulated"
    assert high == 100.0
    assert low == 0.0


def test_choose_prefers_fewer_pods_on_ties():
    best = choose(
        [
            {"node_name": "b", "suitability_score": 100.0, "pod_count": 4},
            {"node_name": "a", "suitability_score": 100.0, "pod_count": 2},
        ]
    )
    assert best["node_name"] == "a"


def test_reset_clears_everything(tmp_path):
    sim = build(tmp_path)
    sim.add_node("worker-1", cpu_cores=4, memory_mb=4096)
    sim.submit("api", cpu_cores=1, memory_mb=512)

    sim.reset()

    assert sim.nodes() == []
    assert sim.workloads() == []
    assert "lab reset" in sim.state["events"][-1]["message"]


def test_report_contains_capacity_lines(tmp_path):
    sim = build(tmp_path)
    sim.add_node("worker-1", cpu_cores=4, memory_mb=4096)
    sim.submit("api", cpu_cores=1, memory_mb=512)

    report = render_report(sim.snapshot())

    assert "nodes 1" in report
    assert "worker-1" in report
    assert "CPU" in report


def test_evaluate_reports_rejections_for_unschedulable_nodes(tmp_path):
    sim = build(tmp_path)
    sim.add_node("worker-1", cpu_cores=4, memory_mb=4096)
    sim.set_cordon("worker-1", True)
    node = sim.state["nodes"]["worker-1"]

    candidates, rejected = evaluate(
        sim.state, {"name": "x", "cpu_cores": 1, "memory_mb": 128, "labels": {}}
    )

    assert candidates == []
    assert rejected[0]["node_name"] == "worker-1"
    assert "unschedulable" in rejected[0]["reason"]
    assert node_snapshot(sim.state, node)["unschedulable"] is True
