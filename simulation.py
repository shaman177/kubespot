"""Capacity lab: create nodes, submit workloads, let KubeSopt allocate them.

kind cannot add nodes to a running cluster, so the lab models node capacity in
its own state file and drives the *same* placement filters and scoring formula
as the real scheduler. Nodes and workloads are represented as small
Kubernetes-shaped dicts, which is why ``placement.node_filter_reason`` can be
reused unchanged.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path

from placement import node_filter_reason
from scoring import SCORE_EPSILON, best_by_score, clamp_cpu, suitability_score

MIB = 2**20
SAMPLE_WINDOW = 12
MAX_EVENTS = 500
DEFAULT_STATE_PATH = Path(__file__).resolve().parent / "lab_state.json"

Predictor = Callable[[dict[str, float]], tuple[float, str]]


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def momentum_prediction(metrics: dict[str, float]) -> tuple[float, str]:
    """Deterministic stand-in for the model when the ML service is unreachable.

    Projects current CPU forward along its recent slope, damped towards the
    5-minute mean so a single burst does not dominate the score.
    """
    cpu_now = float(metrics["cpu_now"])
    trend = cpu_now - float(metrics["cpu_1m_ago"])
    drift = cpu_now - float(metrics["cpu_5m_avg"])
    return clamp_cpu(cpu_now + 0.5 * trend + 0.25 * drift), "simulated"


def node_to_k8s(node: dict) -> dict:
    """Present a lab node in the shape the placement filters expect."""
    return {
        "metadata": {
            "name": node["name"],
            "labels": dict(node.get("labels") or {}),
        },
        "spec": {
            "taints": list(node.get("taints") or []),
            "unschedulable": bool(node.get("unschedulable")),
        },
        "status": {
            "conditions": [{"type": "Ready", "status": "True"}],
            "allocatable": {
                "cpu": float(node["cpu_cores"]),
                "memory": f"{int(node['memory_mb'])}Mi",
            },
        },
    }


def workload_to_k8s(workload: dict) -> dict:
    """Present one workload replica as a pod for the placement filters."""
    return {
        "metadata": {
            "name": workload.get("name", "workload"),
            "labels": dict(workload.get("labels") or {}),
        },
        "spec": {
            "containers": [
                {
                    "name": "app",
                    "resources": {
                        "requests": {
                            "cpu": float(workload["cpu_cores"]),
                            "memory": f"{int(workload['memory_mb'])}Mi",
                        }
                    },
                }
            ],
            "tolerations": list(workload.get("tolerations") or []),
            "node_selector": dict(workload.get("node_selector") or {}),
        },
        "status": {"phase": "Pending"},
    }


def replicas_on(state: dict, node_name: str) -> list[dict]:
    """Workload replica records currently placed on a node."""
    records = []
    for workload in state["workloads"].values():
        for placement in workload["placements"]:
            if placement["node"] == node_name:
                records.append(
                    {
                        **workload,
                        "cpu_cores": workload["cpu_cores"],
                        "memory_mb": workload["memory_mb"],
                    }
                )
    return records


def node_usage(state: dict, node_name: str) -> dict[str, float]:
    used_cpu = 0.0
    used_mem = 0.0
    pods = 0
    for workload in state["workloads"].values():
        for placement in workload["placements"]:
            if placement["node"] != node_name:
                continue
            used_cpu += float(workload["cpu_cores"])
            used_mem += float(workload["memory_mb"])
            pods += 1
    return {"cpu_cores": used_cpu, "memory_mb": used_mem, "pod_count": pods}


def node_snapshot(state: dict, node: dict) -> dict:
    usage = node_usage(state, node["name"])
    cpu_capacity = float(node["cpu_cores"])
    mem_capacity = float(node["memory_mb"])
    cpu_pct = (usage["cpu_cores"] / cpu_capacity * 100) if cpu_capacity else 0.0
    mem_pct = (usage["memory_mb"] / mem_capacity * 100) if mem_capacity else 0.0
    return {
        "name": node["name"],
        "cpu_cores": round(cpu_capacity, 2),
        "memory_mb": round(mem_capacity, 0),
        "cpu_used": round(usage["cpu_cores"], 3),
        "memory_used_mb": round(usage["memory_mb"], 1),
        "cpu_free": round(max(0.0, cpu_capacity - usage["cpu_cores"]), 3),
        "memory_free_mb": round(max(0.0, mem_capacity - usage["memory_mb"]), 1),
        "cpu_percent": round(min(100.0, cpu_pct), 1),
        "memory_percent": round(min(100.0, mem_pct), 1),
        "pods": usage["pod_count"],
        "labels": dict(node.get("labels") or {}),
        "taints": list(node.get("taints") or []),
        "unschedulable": bool(node.get("unschedulable")),
        "idle_cpu": node.get("idle_cpu", 5.0),
        "samples": list(node.get("samples") or []),
        "created_at": node.get("created_at"),
    }


def utilisation_percent(node: dict, state: dict, extra_cpu: float = 0.0) -> float:
    usage = node_usage(state, node["name"])
    capacity = float(node["cpu_cores"]) or 1.0
    return clamp_cpu(
        float(node.get("idle_cpu", 5.0))
        + (usage["cpu_cores"] + extra_cpu) / capacity * 100
    )


def evaluate(
    state: dict,
    workload: dict,
    predictor: Predictor | None = None,
) -> tuple[list[dict], list[dict]]:
    """Return ``(candidates, rejected)`` for one replica of ``workload``."""
    predictor = predictor or momentum_prediction
    cpu = float(workload["cpu_cores"])
    memory = float(workload["memory_mb"])
    pod = workload_to_k8s(workload)

    candidates: list[dict] = []
    rejected: list[dict] = []

    for node in state["nodes"].values():
        existing = [
            workload_to_k8s(item) for item in replicas_on(state, node["name"])
        ]
        reason = node_filter_reason(node_to_k8s(node), pod, existing)
        if reason:
            rejected.append({"node_name": node["name"], "reason": reason})
            continue

        usage = node_usage(state, node["name"])
        cpu_now = utilisation_percent(node, state, extra_cpu=cpu)
        samples = node.get("samples") or []
        cpu_1m_ago = float(samples[-1]) if samples else cpu_now
        window = samples[-5:] + [cpu_now]
        cpu_5m_avg = sum(window) / len(window)
        ram_avail_mb = max(
            0.0, float(node["memory_mb"]) - usage["memory_mb"] - memory
        )
        pod_count = int(usage["pod_count"]) + 1

        predicted_cpu, mode = predictor(
            {
                "cpu_now": cpu_now,
                "cpu_1m_ago": cpu_1m_ago,
                "cpu_5m_avg": cpu_5m_avg,
                "ram_avail_mb": ram_avail_mb,
                "pod_count": float(pod_count),
            }
        )
        predicted_cpu = clamp_cpu(predicted_cpu)
        candidates.append(
            {
                "node_name": node["name"],
                "cpu_now": round(cpu_now, 2),
                "cpu_1m_ago": round(cpu_1m_ago, 2),
                "cpu_5m_avg": round(cpu_5m_avg, 2),
                "cpu_slope": round(cpu_now - cpu_1m_ago, 2),
                "predicted_cpu_5m": round(predicted_cpu, 2),
                "ram_avail_mb": round(ram_avail_mb, 1),
                "pod_count": pod_count,
                "suitability_score": round(
                    suitability_score(predicted_cpu, ram_avail_mb, pod_count), 2
                ),
                "scoring_mode": mode,
            }
        )
    return candidates, rejected


def choose(candidates: list[dict]) -> dict | None:
    """Highest score; ties prefer fewer pods, then the smaller node name."""
    if not candidates:
        return None
    top = max(float(c["suitability_score"]) for c in candidates)
    tied = [
        c
        for c in candidates
        if abs(float(c["suitability_score"]) - top) <= SCORE_EPSILON
    ]
    if len(tied) > 1:
        return best_by_score(tied)
    return tied[0]


def apply_placement(state: dict, workload: dict, placement: dict) -> None:
    workload["placements"].append(placement)
    node = state["nodes"].get(placement["node"])
    if node is None:
        return
    samples = list(node.get("samples") or [])
    samples.append(utilisation_percent(node, state))
    node["samples"] = samples[-SAMPLE_WINDOW:]


class Simulator:
    """Thread-safe, file-backed capacity lab."""

    def __init__(self, path: Path | str | None = None, predictor: Predictor | None = None):
        self.path = Path(path or os.getenv("KUBESOPT_LAB_STATE") or DEFAULT_STATE_PATH)
        self.predictor = predictor or momentum_prediction
        self._lock = threading.RLock()
        self.state = self._load()

    # ------------------------------------------------------------------ state
    def _empty_state(self) -> dict:
        return {"nodes": {}, "workloads": {}, "events": [], "next_event_id": 1}

    def _load(self) -> dict:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return self._empty_state()
        if not isinstance(raw, dict):
            return self._empty_state()
        state = self._empty_state()
        state["nodes"] = raw.get("nodes") or {}
        state["workloads"] = raw.get("workloads") or {}
        state["events"] = list(raw.get("events") or [])[-MAX_EVENTS:]
        state["next_event_id"] = int(raw.get("next_event_id") or 1)
        return state

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.state, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    # ----------------------------------------------------------------- events
    def log(self, level: str, message: str, source: str = "lab") -> dict:
        event = {
            "id": self.state["next_event_id"],
            "ts": now_iso(),
            "level": level,
            "source": source,
            "message": message,
        }
        self.state["next_event_id"] += 1
        self.state["events"].append(event)
        self.state["events"] = self.state["events"][-MAX_EVENTS:]
        return event

    def events_since(self, since: int = 0) -> list[dict]:
        return [e for e in self.state["events"] if int(e["id"]) > int(since)]

    # ------------------------------------------------------------------ nodes
    def add_node(
        self,
        name: str,
        cpu_cores: float,
        memory_mb: float,
        labels: dict[str, str] | None = None,
        taints: list[dict] | None = None,
        idle_cpu: float = 5.0,
    ) -> dict:
        with self._lock:
            name = name.strip()
            if not name:
                raise ValueError("node name is required")
            if name in self.state["nodes"]:
                raise ValueError(f"node {name!r} already exists")
            if cpu_cores <= 0 or memory_mb <= 0:
                raise ValueError("cpu_cores and memory_mb must be positive")

            node = {
                "name": name,
                "cpu_cores": float(cpu_cores),
                "memory_mb": float(memory_mb),
                "labels": dict(labels or {}),
                "taints": list(taints or []),
                "idle_cpu": clamp_cpu(idle_cpu),
                "unschedulable": False,
                "samples": [clamp_cpu(idle_cpu)],
                "created_at": now_iso(),
            }
            self.state["nodes"][name] = node
            self.log(
                "ok",
                f"node {name} joined: {cpu_cores:g} cores / {memory_mb / 1024:.1f} GiB"
                f" (idle {node['idle_cpu']:.0f}%)",
                source="node",
            )
            if node["labels"]:
                self.log("info", f"node {name} labels: {node['labels']}", source="node")
            retried = self._rebalance_locked()
            self.save()
            return node_snapshot(self.state, node) | {"retried": retried}

    def remove_node(self, name: str) -> bool:
        with self._lock:
            node = self.state["nodes"].get(name)
            if node is None:
                return False
            evicted = 0
            for workload in self.state["workloads"].values():
                kept = []
                for placement in workload["placements"]:
                    if placement["node"] == name:
                        evicted += 1
                    else:
                        kept.append(placement)
                workload["placements"] = kept
                workload["unplaced"] = workload["replicas"] - len(kept)
                workload["status"] = (
                    "running" if workload["unplaced"] == 0 else "pending"
                )
            del self.state["nodes"][name]
            self.log(
                "warn",
                f"node {name} removed; {evicted} replica(s) became pending",
                source="node",
            )
            self.save()
            return True

    def set_cordon(self, name: str, cordon: bool) -> dict:
        with self._lock:
            node = self.state["nodes"].get(name)
            if node is None:
                raise KeyError(name)
            node["unschedulable"] = bool(cordon)
            self.log(
                "warn" if cordon else "ok",
                f"node {name} {'cordoned' if cordon else 'uncordoned'}",
                source="node",
            )
            retried = 0 if cordon else self._rebalance_locked()
            self.save()
            return node_snapshot(self.state, node) | {"retried": retried}

    # -------------------------------------------------------------- workloads
    def submit(
        self,
        name: str,
        cpu_cores: float,
        memory_mb: float,
        replicas: int = 1,
        labels: dict[str, str] | None = None,
        tolerations: list[dict] | None = None,
        node_selector: dict[str, str] | None = None,
    ) -> dict:
        with self._lock:
            if cpu_cores <= 0 or memory_mb <= 0:
                raise ValueError("cpu_cores and memory_mb must be positive")
            replicas = max(1, int(replicas))
            workload_id = uuid.uuid4().hex[:8]
            workload = {
                "id": workload_id,
                "name": name.strip() or f"workload-{workload_id}",
                "cpu_cores": float(cpu_cores),
                "memory_mb": float(memory_mb),
                "replicas": replicas,
                "labels": dict(labels or {}),
                "tolerations": list(tolerations or []),
                "node_selector": dict(node_selector or {}),
                "placements": [],
                "unplaced": replicas,
                "status": "pending",
                "created_at": now_iso(),
            }
            self.log(
                "info",
                f"workload {workload['name']} submitted: {replicas}x "
                f"{cpu_cores:g} cores / {memory_mb:.0f} MiB",
                source="workload",
            )
            # Register before placing so later replicas see earlier ones in
            # node_usage() and cannot oversubscribe the same node.
            self.state["workloads"][workload_id] = workload
            self._place_workload(workload)
            self.save()
            return workload

    def _place_workload(
        self, workload: dict, first_index: int = 0, count: int | None = None
    ) -> None:
        if count is None:
            count = workload["replicas"] - len(workload["placements"])
        for replica in range(first_index, first_index + max(0, count)):
            candidates, rejected = evaluate(self.state, workload, self.predictor)
            best = choose(candidates)
            if best is None:
                workload["last_rejections"] = rejected
                self.log(
                    "error",
                    f"replica {replica} of {workload['name']} cannot be placed: "
                    + "; ".join(f"{r['node_name']}: {r['reason']}" for r in rejected),
                    source="scheduler",
                )
                continue
            placement = {
                "replica": replica,
                "node": best["node_name"],
                "score": best["suitability_score"],
                "predicted_cpu_5m": best["predicted_cpu_5m"],
                "candidates": candidates,
                "rejected": rejected,
                "mode": best["scoring_mode"],
            }
            apply_placement(self.state, workload, placement)
            self.log(
                "ok",
                f"{workload['name']} replica {replica} -> {best['node_name']} "
                f"(score {best['suitability_score']}, predicted "
                f"{best['predicted_cpu_5m']}% CPU in 5m, {best['scoring_mode']})",
                source="scheduler",
            )
        placed = len(workload["placements"])
        workload["unplaced"] = workload["replicas"] - placed
        workload["status"] = "running" if workload["unplaced"] == 0 else "pending"

    def delete_workload(self, workload_id: str) -> bool:
        with self._lock:
            workload = self.state["workloads"].pop(workload_id, None)
            if workload is None:
                return False
            self.log(
                "warn",
                f"workload {workload['name']} deleted; "
                f"{len(workload['placements'])} replica(s) released",
                source="workload",
            )
            self._rebalance_locked()
            self.save()
            return True

    def _rebalance_locked(self) -> int:
        """Retry every unplaced replica; returns how many were newly placed."""
        placed = 0
        for workload in self.state["workloads"].values():
            missing = workload["replicas"] - len(workload["placements"])
            if missing <= 0:
                continue
            start = (
                max(p["replica"] for p in workload["placements"]) + 1
                if workload["placements"]
                else 0
            )
            before = len(workload["placements"])
            self._place_workload(workload, first_index=start, count=missing)
            placed += len(workload["placements"]) - before
            workload["unplaced"] = workload["replicas"] - len(workload["placements"])
            workload["status"] = (
                "running" if workload["unplaced"] == 0 else "pending"
            )
        if placed:
            self.log(
                "ok", f"rebalance placed {placed} pending replica(s)", source="scheduler"
            )
        return placed

    def rebalance(self) -> int:
        with self._lock:
            placed = self._rebalance_locked()
            self.save()
            return placed

    # ---------------------------------------------------------------- reading
    def nodes(self) -> list[dict]:
        with self._lock:
            return [
                node_snapshot(self.state, node)
                for node in sorted(
                    self.state["nodes"].values(), key=lambda n: n["name"]
                )
            ]

    def workloads(self) -> list[dict]:
        with self._lock:
            return [
                {
                    "id": workload["id"],
                    "name": workload["name"],
                    "cpu_cores": workload["cpu_cores"],
                    "memory_mb": workload["memory_mb"],
                    "replicas": workload["replicas"],
                    "status": workload["status"],
                    "unplaced": workload["unplaced"],
                    "placements": workload["placements"],
                    "labels": workload["labels"],
                    "tolerations": workload["tolerations"],
                    "node_selector": workload["node_selector"],
                    "created_at": workload["created_at"],
                }
                for workload in sorted(
                    self.state["workloads"].values(),
                    key=lambda w: w["created_at"],
                )
            ]

    def snapshot(self) -> dict:
        with self._lock:
            nodes = self.nodes()
            workloads = self.workloads()
            total_cpu = sum(n["cpu_cores"] for n in nodes)
            used_cpu = sum(n["cpu_used"] for n in nodes)
            total_mem = sum(n["memory_mb"] for n in nodes)
            used_mem = sum(n["memory_used_mb"] for n in nodes)
            return {
                "nodes": nodes,
                "workloads": workloads,
                "summary": {
                    "nodes": len(nodes),
                    "workloads": len(workloads),
                    "replicas": sum(w["replicas"] for w in workloads),
                    "pending_replicas": sum(w["unplaced"] for w in workloads),
                    "cpu_total": round(total_cpu, 2),
                    "cpu_used": round(used_cpu, 3),
                    "cpu_percent": round(
                        (used_cpu / total_cpu * 100) if total_cpu else 0.0, 1
                    ),
                    "memory_total_mb": round(total_mem, 0),
                    "memory_used_mb": round(used_mem, 1),
                    "memory_percent": round(
                        (used_mem / total_mem * 100) if total_mem else 0.0, 1
                    ),
                },
                "events": self.state["events"][-200:],
            }

    def reset(self) -> None:
        with self._lock:
            self.state = self._empty_state()
            self.log("warn", "lab reset: all nodes and workloads removed", source="lab")
            self.save()


def format_event(event: dict) -> str:
    """Single line for the monitoring terminal."""
    ts = str(event.get("ts", ""))[11:19]
    level = str(event.get("level", "info")).upper().ljust(5)
    source = str(event.get("source", "lab")).ljust(9)
    return f"{ts} {level} [{source}] {event.get('message', '')}"


def render_report(snapshot: dict) -> str:
    """Compact text report used by the CLI terminal."""
    lines = []
    summary = snapshot["summary"]
    lines.append(
        f"nodes {summary['nodes']} | workloads {summary['workloads']} | "
        f"replicas {summary['replicas']} | pending {summary['pending_replicas']}"
    )
    lines.append(
        f"CPU {summary['cpu_used']:g}/{summary['cpu_total']:g} cores "
        f"({summary['cpu_percent']}%) | RAM "
        f"{summary['memory_used_mb']:.0f}/{summary['memory_total_mb']:.0f} MiB "
        f"({summary['memory_percent']}%)"
    )
    for node in snapshot["nodes"]:
        flag = " CORDONED" if node["unschedulable"] else ""
        lines.append(
            f"  {node['name']:<22} CPU {node['cpu_percent']:5.1f}% "
            f"MEM {node['memory_percent']:5.1f}% pods {node['pods']:<3}{flag}"
        )
    return "\n".join(lines)


def summarize_placements(workload: dict) -> Iterable[str]:
    for placement in workload["placements"]:
        yield (
            f"{workload['name']}#{placement['replica']} -> {placement['node']} "
            f"score {placement['score']}"
        )


__all__ = [
    "Simulator",
    "choose",
    "evaluate",
    "format_event",
    "momentum_prediction",
    "node_snapshot",
    "node_usage",
    "render_report",
    "summarize_placements",
]
