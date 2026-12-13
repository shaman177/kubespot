"""Prometheus + Kubernetes API collector for KubeSpot Monitoring Service (:8001).

Unavailable metrics are always stored as None (JSON null) with an explicit
``unavailable_reason``—never coerced to 0.
"""

from __future__ import annotations

import logging
import math
from datetime import UTC, datetime, timedelta
from typing import Any

import requests

from kubespot_common.config import settings
from kubespot_common.http import post_internal
from placement import allocatable_resources, get, requested_resources

LOG = logging.getLogger("kubespot.monitoring.collector")

CPU_NOW_QUERY = '100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[1m])) * 100)'
CPU_1M_QUERY = '100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[1m] offset 1m)) * 100)'
CPU_5M_QUERY = '100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100)'
RAM_AVAIL_QUERY = "node_memory_MemAvailable_bytes / 1024 / 1024"
MEM_USED_PCT_QUERY = (
    "100 * (1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes))"
)
MEM_5M_AVG_PCT_QUERY = (
    "100 * (1 - (avg_over_time(node_memory_MemAvailable_bytes[5m]) "
    "/ avg_over_time(node_memory_MemTotal_bytes[5m])))"
)


def query_prometheus(promql: str) -> tuple[dict[str, float], str | None]:
    """Query Prometheus and return ``(instance_map, error_reason)``."""
    try:
        resp = requests.get(
            settings.prometheus_url,
            params={"query": promql},
            timeout=settings.http_timeout,
        )
        resp.raise_for_status()
        results = resp.json().get("data", {}).get("result", [])
    except Exception as exc:  # noqa: BLE001
        return {}, f"prometheus unreachable: {exc}"

    values: dict[str, float] = {}
    for item in results:
        try:
            val = float(item["value"][1])
        except (KeyError, IndexError, TypeError, ValueError):
            continue
        if math.isfinite(val):
            values[str(item.get("metric", {}).get("instance", ""))] = val
    if not values:
        return {}, "prometheus returned no series"
    return values, None


def lookup_node_metric(
    series: dict[str, float], internal_ip: str | None, node_name: str
) -> float | None:
    keys: list[str] = []
    if internal_ip:
        templated = settings.prometheus_instance_template.format(
            ip=internal_ip,
            port=settings.node_exporter_port,
            node=node_name,
        )
        keys.extend([templated, f"{internal_ip}:{settings.node_exporter_port}", internal_ip])
    keys.append(node_name)
    for k in keys:
        if k in series:
            return series[k]
    return None


def parse_deadline(raw: str | None) -> str | None:
    if not raw:
        return None
    text = raw.strip()
    if text.isdigit():
        return (datetime.now(UTC) + timedelta(seconds=int(text))).isoformat()
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.isoformat()
    except ValueError:
        return None


def extract_workload_metadata(pod: Any) -> dict[str, Any]:
    meta = get(pod, "metadata")
    spec = get(pod, "spec")
    status = get(pod, "status")
    labels = dict(get(meta, "labels", None) or {})
    annotations = dict(get(meta, "annotations", None) or {})
    merged = {**labels, **annotations}

    w_class = str(merged.get("kubespot.io/class", "batch")).lower()
    if w_class not in ("critical", "batch"):
        w_class = "batch"

    default_prio = "100" if w_class == "critical" else "10"
    try:
        priority = int(merged.get("kubespot.io/priority", default_prio))
    except (TypeError, ValueError):
        priority = int(default_prio)

    interruptible_default = "false" if w_class == "critical" else "true"
    interruptible = str(
        merged.get("kubespot.io/interruptible", interruptible_default)
    ).lower() in ("true", "1", "yes")
    checkpointable = str(merged.get("kubespot.io/checkpointable", "false")).lower() in (
        "true",
        "1",
        "yes",
    )

    containers = get(status, "container_statuses", None) or get(
        status, "containerStatuses", None
    ) or []
    ready_count = sum(1 for c in containers if get(c, "ready"))
    restarts = sum(int(get(c, "restart_count", None) or get(c, "restartCount", 0) or 0) for c in containers)
    req = requested_resources(pod)

    return {
        "namespace": str(get(meta, "namespace", "default")),
        "name": str(get(meta, "name", "")),
        "uid": get(meta, "uid"),
        "node_name": get(spec, "node_name") or get(spec, "nodeName"),
        "phase": str(get(status, "phase", "Pending") or "Pending"),
        "ready": f"{ready_count}/{len(containers)}" if containers else "-",
        "restarts": restarts,
        "scheduler_name": get(spec, "scheduler_name") or get(spec, "schedulerName"),
        "workload_class": w_class,
        "priority": priority,
        "deadline_at": parse_deadline(merged.get("kubespot.io/deadline")),
        "interruptible": interruptible,
        "checkpointable": checkpointable,
        "cpu_requested_cores": round(req["cpu"], 4),
        "memory_requested_mb": round(req["memory"] / (2**20), 2),
        "labels": labels,
        "annotations": annotations,
    }


def extract_node_info(node: Any) -> dict[str, Any]:
    meta = get(node, "metadata")
    spec = get(node, "spec")
    status = get(node, "status")
    labels = dict(get(meta, "labels", None) or {})
    roles = [
        k.split("/", 1)[1] for k in labels if k.startswith("node-role.kubernetes.io/")
    ]
    internal_ip = None
    for addr in get(status, "addresses", None) or []:
        if get(addr, "type") == "InternalIP":
            internal_ip = str(get(addr, "address"))
            break

    ready = False
    for cond in get(status, "conditions", None) or []:
        if get(cond, "type") == "Ready":
            ready = get(cond, "status") == "True"
            break

    alloc = allocatable_resources(node)
    taints = [
        {
            "key": get(t, "key"),
            "value": get(t, "value"),
            "effect": get(t, "effect"),
        }
        for t in (get(spec, "taints", None) or [])
    ]
    node_info = get(status, "node_info") or get(status, "nodeInfo")
    return {
        "name": str(get(meta, "name", "")),
        "internal_ip": internal_ip,
        "ready": ready,
        "unschedulable": bool(get(spec, "unschedulable", False)),
        "status": "Ready" if ready else "NotReady",
        "roles": ", ".join(roles) or "worker",
        "kubelet_version": get(node_info, "kubelet_version") or get(node_info, "kubeletVersion"),
        "cpu_allocatable_cores": round(alloc["cpu"], 4),
        "memory_allocatable_mb": round(alloc["memory"] / (2**20), 2),
        "labels": labels,
        "taints": taints,
    }


class ClusterCollector:
    """Collects nodes, pods, metrics, and events and forwards them to Backend."""

    def __init__(self) -> None:
        self.last_nodes: list[dict[str, Any]] = []
        self.last_metrics: list[dict[str, Any]] = []
        self.last_pods: list[dict[str, Any]] = []
        self.last_events: list[dict[str, Any]] = []
        self.last_error: str | None = None
        self.k8s_available: bool = False
        self._seen_events: set[tuple[str, str, str]] = set()

    def _k8s_client(self) -> Any | None:
        try:
            from kubernetes import client, config

            try:
                config.load_incluster_config()
            except Exception:  # noqa: BLE001
                config.load_kube_config()
            return client.CoreV1Api()
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"kubernetes api unavailable: {exc}"
            self.k8s_available = False
            return None

    def collect_once(self, *, push_to_backend: bool = True) -> dict[str, Any]:
        v1 = self._k8s_client()
        if v1 is None:
            return {
                "ok": False,
                "error": self.last_error,
                "nodes": 0,
                "pods": 0,
                "metrics": 0,
            }

        self.k8s_available = True
        self.last_error = None
        raw_nodes = v1.list_node().items
        raw_pods = v1.list_pod_for_all_namespaces().items
        raw_events = v1.list_event_for_all_namespaces().items

        nodes = [extract_node_info(n) for n in raw_nodes]
        pods = [extract_workload_metadata(p) for p in raw_pods]

        pods_per_node: dict[str, int] = {}
        for p in pods:
            if p["node_name"] and p["phase"] not in ("Succeeded", "Failed"):
                pods_per_node[p["node_name"]] = pods_per_node.get(p["node_name"], 0) + 1

        cpu_now_map, cpu_err = query_prometheus(CPU_NOW_QUERY)
        cpu_1m_map, _ = query_prometheus(CPU_1M_QUERY)
        cpu_5m_map, _ = query_prometheus(CPU_5M_QUERY)
        ram_avail_map, ram_err = query_prometheus(RAM_AVAIL_QUERY)
        mem_pct_map, mem_err = query_prometheus(MEM_USED_PCT_QUERY)
        mem_5m_map, _ = query_prometheus(MEM_5M_AVG_PCT_QUERY)

        now_iso = datetime.now(UTC).isoformat()
        metrics: list[dict[str, Any]] = []
        for n in nodes:
            name = n["name"]
            ip = n["internal_ip"]
            cpu_now = lookup_node_metric(cpu_now_map, ip, name)
            cpu_1m = lookup_node_metric(cpu_1m_map, ip, name)
            cpu_5m = lookup_node_metric(cpu_5m_map, ip, name)
            ram_avail = lookup_node_metric(ram_avail_map, ip, name)
            mem_pct = lookup_node_metric(mem_pct_map, ip, name)
            mem_5m = lookup_node_metric(mem_5m_map, ip, name)

            reasons: list[str] = []
            if cpu_now is None:
                reasons.append(cpu_err or f"missing CPU sample for {name}")
            if mem_pct is None or ram_avail is None:
                reasons.append(mem_err or ram_err or f"missing memory sample for {name}")

            metrics.append(
                {
                    "node_name": name,
                    "ts": now_iso,
                    "cpu_pct": round(cpu_now, 2) if cpu_now is not None else None,
                    "cpu_1m_ago_pct": round(cpu_1m, 2) if cpu_1m is not None else None,
                    "cpu_5m_avg_pct": round(cpu_5m, 2) if cpu_5m is not None else None,
                    "memory_pct": round(mem_pct, 2) if mem_pct is not None else None,
                    "memory_5m_avg_pct": round(mem_5m, 2) if mem_5m is not None else None,
                    "ram_avail_mb": round(ram_avail, 1) if ram_avail is not None else None,
                    "pod_count": pods_per_node.get(name, 0),
                    "unavailable_reason": "; ".join(reasons) if reasons else None,
                    "source": "prometheus" if not reasons else "partial",
                }
            )

        events: list[dict[str, Any]] = []
        new_events: list[dict[str, Any]] = []
        for ev in raw_events[-50:]:
            inv = get(ev, "involved_object") or get(ev, "involvedObject")
            meta = get(ev, "metadata")
            ts = (
                get(ev, "last_timestamp")
                or get(ev, "lastTimestamp")
                or get(meta, "creation_timestamp")
                or get(meta, "creationTimestamp")
            )
            ts_str = ts.isoformat() if hasattr(ts, "isoformat") else str(ts or now_iso)
            obj = f"{get(inv, 'kind', '')}/{get(inv, 'name', '')}".strip("/")
            reason = str(get(ev, "reason", ""))
            msg = str(get(ev, "message", ""))[:300]
            item = {
                "ts": ts_str,
                "namespace": str(get(inv, "namespace") or get(meta, "namespace") or "default"),
                "event_type": str(get(ev, "type", "Normal")),
                "involved_object": obj or "Cluster",
                "reason": reason,
                "message": msg,
                "source": "kubernetes",
            }
            events.append(item)
            key = (ts_str, obj, reason)
            if key not in self._seen_events:
                self._seen_events.add(key)
                new_events.append(item)

        self.last_nodes = nodes
        self.last_pods = pods
        self.last_metrics = metrics
        self.last_events = events

        if push_to_backend:
            post_internal("/internal/v1/nodes/sync", {"nodes": nodes})
            post_internal(
                "/internal/v1/workloads/sync", {"workloads": pods, "replace_all": True}
            )
            post_internal("/internal/v1/metrics", {"samples": metrics})
            if new_events:
                post_internal("/internal/v1/events", {"events": new_events})

        return {
            "ok": True,
            "nodes": len(nodes),
            "pods": len(pods),
            "metrics": len(metrics),
            "new_events": len(new_events),
        }
