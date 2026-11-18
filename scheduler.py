"""KubeSopt: a predictive Kubernetes scheduler.

Watches Pending pods that opt in with ``schedulerName: kubesopt-scheduler``,
filters nodes using standard Kubernetes rules, scores the survivors with the
XGBoost service (Prometheus telemetry), then binds the pod and writes a
structured decision record for the RAG assistant.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import time
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

import requests
from kubernetes import client, config, watch

from config import settings
from placement import get, node_filter_reason, requested_resources
from scoring import SCORE_EPSILON, clamp_cpu, heuristic_score

LOG = logging.getLogger("kubesopt.scheduler")

CPU_NOW_QUERY = (
    '100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[1m])) * 100)'
)
CPU_1M_QUERY = (
    '100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[1m] offset 1m)) * 100)'
)
CPU_5M_QUERY = (
    '100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100)'
)
RAM_QUERY = "node_memory_MemAvailable_bytes / 1024 / 1024"

# Re-attempt an unchanged Pending pod after this many seconds.
RETRY_AFTER_SECONDS = 30.0


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def node_ip(node: Any) -> str | None:
    for address in get(get(node, "status"), "addresses", None) or []:
        if get(address, "type") == "InternalIP":
            return get(address, "address")
    return None


def node_name(node: Any) -> str:
    return str(get(get(node, "metadata"), "name", "unknown"))


def query_prometheus(promql: str) -> dict[str, float]:
    try:
        response = requests.get(
            settings.prometheus_url, params={"query": promql}, timeout=settings.http_timeout
        )
        response.raise_for_status()
        results = response.json().get("data", {}).get("result", [])
    except Exception as exc:  # noqa: BLE001 - telemetry must never crash scheduling
        LOG.warning("Prometheus query failed: %s", exc)
        return {}

    values: dict[str, float] = {}
    for item in results:
        try:
            value = float(item["value"][1])
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        if math.isfinite(value):
            values[str(item["metric"].get("instance", ""))] = value
    return values


def metric_for_node(metrics: dict[str, float], ip: str, name: str) -> float | None:
    for key in (
        f"{ip}:{settings.node_exporter_port}",
        f"{ip}",
        name,
    ):
        if key in metrics:
            return metrics[key]
    return None


def collect_telemetry() -> dict[str, dict[str, float]]:
    return {
        "cpu_now": query_prometheus(CPU_NOW_QUERY),
        "cpu_1m_ago": query_prometheus(CPU_1M_QUERY),
        "cpu_5m_avg": query_prometheus(CPU_5M_QUERY),
        "ram_avail_mb": query_prometheus(RAM_QUERY),
    }


def pods_by_node(v1: client.CoreV1Api) -> dict[str, list[Any]]:
    grouped: dict[str, list[Any]] = {}
    for pod in v1.list_pod_for_all_namespaces().items:
        assigned = get(get(pod, "spec"), "node_name")
        if assigned:
            grouped.setdefault(assigned, []).append(pod)
    return grouped


def call_ml_service(payload: dict) -> dict | None:
    try:
        response = requests.post(
            settings.ml_service_url, json=payload, timeout=settings.http_timeout
        )
        response.raise_for_status()
        body = response.json()
        float(body["predicted_cpu_5m"])
        float(body["suitability_score"])
        return body
    except Exception as exc:  # noqa: BLE001 - fall back to the local heuristic
        LOG.warning("ML service unreachable (%s); using heuristic score.", exc)
        return None


def build_candidate(
    node: Any, ip: str, pod: Any, pods_on_node: list[Any], telemetry: dict
) -> dict:
    name = node_name(node)
    cpu_now = metric_for_node(telemetry["cpu_now"], ip, name)
    if cpu_now is None:
        cpu_now = 15.0
    cpu_1m_ago = metric_for_node(telemetry["cpu_1m_ago"], ip, name)
    if cpu_1m_ago is None:
        cpu_1m_ago = cpu_now
    cpu_5m_avg = metric_for_node(telemetry["cpu_5m_avg"], ip, name)
    if cpu_5m_avg is None:
        cpu_5m_avg = cpu_now
    ram_avail_mb = metric_for_node(telemetry["ram_avail_mb"], ip, name)
    if ram_avail_mb is None:
        ram_avail_mb = 2048.0
    pod_count = len(pods_on_node)

    payload = {
        "node_name": name,
        "cpu_now": cpu_now,
        "cpu_1m_ago": cpu_1m_ago,
        "cpu_5m_avg": cpu_5m_avg,
        "ram_avail_mb": ram_avail_mb,
        "pod_count": pod_count,
    }
    ml_result = call_ml_service(payload)

    if ml_result is None:
        predicted_cpu = clamp_cpu(cpu_now)
        slope = cpu_now - cpu_1m_ago
        score = heuristic_score(cpu_now, ram_avail_mb, pod_count)
        scoring_mode = "heuristic"
    else:
        predicted_cpu = clamp_cpu(float(ml_result["predicted_cpu_5m"]))
        slope = float(ml_result.get("cpu_slope", cpu_now - cpu_1m_ago))
        score = float(ml_result["suitability_score"])
        scoring_mode = "ml"

    return {
        "node_name": name,
        "ip": ip,
        "cpu_now": round(cpu_now, 2),
        "cpu_1m_ago": round(cpu_1m_ago, 2),
        "cpu_5m_avg": round(cpu_5m_avg, 2),
        "cpu_slope": round(slope, 2),
        "predicted_cpu_5m": round(predicted_cpu, 2),
        "ram_avail_mb": round(ram_avail_mb, 1),
        "pod_count": pod_count,
        "suitability_score": round(score, 2),
        "scoring_mode": scoring_mode,
        "requested_cpu_cores": round(requested_resources(pod)["cpu"], 4),
        "requested_memory_mb": round(
            requested_resources(pod)["memory"] / 2**20, 1
        ),
    }


def choose_best_node(
    candidates: list[dict], last_selected: dict[str, float] | None = None
) -> tuple[dict | None, dict]:
    """Pick the top score, then break ties by least-recently-selected node."""
    if not candidates:
        return None, {"rule": "no_candidates", "tied_nodes": []}

    last_selected = last_selected or {}
    top_score = max(float(c["suitability_score"]) for c in candidates)
    tied = [
        c
        for c in candidates
        if abs(float(c["suitability_score"]) - top_score) <= SCORE_EPSILON
    ]

    if len(tied) == 1:
        return tied[0], {
            "rule": "highest_score",
            "tied_nodes": [tied[0]["node_name"]],
        }

    tied.sort(
        key=lambda c: (
            last_selected.get(c["node_name"], -1.0),
            int(c.get("pod_count", 0)),
            str(c["node_name"]),
        )
    )
    return tied[0], {
        "rule": "least_recently_selected_then_fewest_pods",
        "tied_nodes": [c["node_name"] for c in tied],
    }


def append_log(entry: dict) -> None:
    settings.log_file.parent.mkdir(parents=True, exist_ok=True)
    with settings.log_file.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


def pick_and_bind(
    v1: client.CoreV1Api,
    pod: Any,
    last_selected: dict[str, float],
    dry_run: bool = False,
) -> dict | None:
    pod_name = get(get(pod, "metadata"), "name")
    namespace = get(get(pod, "metadata"), "namespace", "default")
    grouped = pods_by_node(v1)
    telemetry = collect_telemetry()

    candidates: list[dict] = []
    filtered: list[dict] = []
    for node in v1.list_node().items:
        name = node_name(node)
        ip = node_ip(node)
        if not ip:
            filtered.append({"node_name": name, "reason": "no InternalIP advertised"})
            continue
        reason = node_filter_reason(node, pod, grouped.get(name, []))
        if reason:
            filtered.append({"node_name": name, "reason": reason})
            continue
        candidates.append(build_candidate(node, ip, pod, grouped.get(name, []), telemetry))

    best, tie_info = choose_best_node(candidates, last_selected)
    entry: dict[str, Any] = {
        "timestamp": datetime.now(UTC).isoformat(),
        "pod": f"{namespace}/{pod_name}",
        "status": "unschedulable",
        "selected_node": None,
        "winning_score": None,
        "tie_break": tie_info,
        "candidates": candidates,
        "filtered_out": filtered,
        "dry_run": dry_run,
    }

    if best is None:
        LOG.error("No node can host %s/%s", namespace, pod_name)
        append_log(entry)
        return entry

    entry["selected_node"] = best["node_name"]
    entry["winning_score"] = best["suitability_score"]
    LOG.info(
        "Selected %s for %s/%s (score %.2f, %s)",
        best["node_name"],
        namespace,
        pod_name,
        best["suitability_score"],
        best["scoring_mode"],
    )
    for candidate in candidates:
        LOG.info(
            "  %-28s CPU %6.2f%% -> %6.2f%% | RAM %7.0f MB | pods %2d | score %7.2f",
            candidate["node_name"],
            candidate["cpu_now"],
            candidate["predicted_cpu_5m"],
            candidate["ram_avail_mb"],
            candidate["pod_count"],
            candidate["suitability_score"],
        )

    last_selected[best["node_name"]] = time.monotonic()

    if dry_run:
        entry["status"] = "dry_run"
        append_log(entry)
        return entry

    try:
        bind_pod(v1, pod_name, namespace, best["node_name"])
        entry["status"] = "scheduled"
    except Exception as exc:  # noqa: BLE001 - record and retry later
        LOG.error("Failed to bind %s/%s: %s", namespace, pod_name, exc)
        entry["status"] = "bind_failed"
        entry["error"] = str(exc)
    append_log(entry)
    return entry


def bind_pod(v1: client.CoreV1Api, pod_name: str, namespace: str, node: str) -> None:
    current = v1.read_namespaced_pod(pod_name, namespace)
    if get(get(current, "spec"), "node_name") or get(
        get(current, "status"), "phase"
    ) != "Pending":
        raise RuntimeError("pod is no longer Pending and unbound")

    target = client.V1ObjectReference(kind="Node", api_version="v1", name=node)
    body = client.V1Binding(
        target=target, metadata=client.V1ObjectMeta(name=pod_name)
    )
    v1.create_namespaced_binding(
        namespace=namespace, body=body, _preload_content=False
    )


def is_kubesopt_pod(pod: Any) -> bool:
    spec = get(pod, "spec")
    return (
        get(spec, "scheduler_name") == settings.scheduler_name
        and not get(spec, "node_name")
        and get(get(pod, "status"), "phase") == "Pending"
    )


def pending_pods(v1: client.CoreV1Api) -> Iterable[Any]:
    return v1.list_pod_for_all_namespaces(
        field_selector="status.phase=Pending"
    ).items


def run(v1: client.CoreV1Api, once: bool = False, dry_run: bool = False) -> None:
    last_selected: dict[str, float] = {}
    recent_attempts: dict[str, float] = {}

    def attempt(pod: Any) -> None:
        if not is_kubesopt_pod(pod):
            return
        uid = str(get(get(pod, "metadata"), "uid", get(get(pod, "metadata"), "name")))
        now = time.monotonic()
        if now - recent_attempts.get(uid, -RETRY_AFTER_SECONDS) < RETRY_AFTER_SECONDS:
            return
        recent_attempts[uid] = now
        pick_and_bind(v1, pod, last_selected, dry_run=dry_run)

    for pod in pending_pods(v1):
        attempt(pod)
    if once:
        return

    LOG.info(
        "Watching for Pending pods with schedulerName=%s (dry_run=%s)",
        settings.scheduler_name,
        dry_run,
    )
    while True:
        try:
            watcher = watch.Watch()
            for event in watcher.stream(
                v1.list_pod_for_all_namespaces,
                field_selector="status.phase=Pending",
                timeout_seconds=120,
            ):
                attempt(event["object"])
            for pod in pending_pods(v1):
                attempt(pod)
        except KeyboardInterrupt:
            LOG.info("Shutting down.")
            return
        except Exception as exc:  # noqa: BLE001 - watch expiry/API hiccup
            LOG.warning("Watch interrupted (%s); resyncing in 5s.", exc)
            time.sleep(5)
            for pod in pending_pods(v1):
                attempt(pod)


def build_client() -> client.CoreV1Api:
    try:
        config.load_incluster_config()
        LOG.info("Using in-cluster service account credentials.")
    except Exception:  # noqa: BLE001 - local development
        config.load_kube_config()
        LOG.info("Using local kubeconfig.")
    return client.CoreV1Api()


def main() -> None:
    parser = argparse.ArgumentParser(description="KubeSopt predictive scheduler")
    parser.add_argument("--once", action="store_true", help="schedule current Pending pods and exit")
    parser.add_argument("--dry-run", action="store_true", help="score and log without binding")
    parser.add_argument("--log-level", default="INFO")
    args = parser.parse_args()

    setup_logging(args.log_level)
    run(build_client(), once=args.once, dry_run=args.dry_run or settings.dry_run)


if __name__ == "__main__":
    main()
