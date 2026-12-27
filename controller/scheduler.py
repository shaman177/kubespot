"""KubeSpot in-cluster Python scheduler (filter, ML/fallback weighted score, safety gate, bind+409 retry)."""

from __future__ import annotations

import logging
import time
import uuid
from datetime import UTC, datetime
from typing import Any

import requests
from kubernetes import client
from kubernetes.client.rest import ApiException

import placement
import scoring
from kubespot_common.config import KubeSpotSettings, settings

LOG = logging.getLogger("kubespot.controller.scheduler")

CPU_NOW_QUERY = '100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[1m])) * 100)'
CPU_1M_QUERY = '100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[1m] offset 1m)) * 100)'
CPU_5M_QUERY = '100 - (avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[5m])) * 100)'
RAM_QUERY = "node_memory_MemAvailable_bytes / 1024 / 1024"
MEM_PCT_QUERY = "100 * (1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes))"


def _node_internal_ip(node: Any) -> str:
    for addr in getattr(getattr(node, "status", None), "addresses", None) or []:
        if getattr(addr, "type", "") == "InternalIP":
            return str(getattr(addr, "address", "") or "")
    return ""


def _node_roles(node: Any) -> list[str]:
    labels = getattr(getattr(node, "metadata", None), "labels", None) or {}
    roles = [
        k.split("/", 1)[1]
        for k in labels
        if k.startswith("node-role.kubernetes.io/")
    ]
    return roles or ["worker"]


def _node_ready(node: Any) -> bool:
    for cond in getattr(getattr(node, "status", None), "conditions", None) or []:
        if getattr(cond, "type", "") == "Ready":
            return str(getattr(cond, "status", "")) == "True"
    return False


def _pod_annotations_labels(pod: Any) -> tuple[dict[str, str], dict[str, str]]:
    meta = getattr(pod, "metadata", None)
    return dict(getattr(meta, "annotations", None) or {}), dict(getattr(meta, "labels", None) or {})


def emit_terminal_event(
    http: requests.Session,
    cfg: KubeSpotSettings,
    *,
    category: str,
    source: str,
    workload: str,
    node: str,
    operation: str,
    outcome: str,
    correlation_id: str,
    message: str,
    event_id: str | None = None,
) -> None:
    """Post a structured real-operation event to Backend /internal/v1/terminal."""
    url = cfg.backend_url.rstrip("/") + "/internal/v1/terminal"
    payload = {
        "event_id": event_id or f"term-{uuid.uuid4().hex[:12]}",
        "ts": datetime.now(UTC).isoformat(),
        "category": category,
        "source": source,
        "workload": workload,
        "node": node,
        "operation": operation,
        "outcome": outcome,
        "correlation_id": correlation_id,
        "message": message,
    }
    try:
        http.post(
            url,
            json=payload,
            headers={
                "Authorization": f"Bearer {cfg.internal_token}",
                "X-Correlation-ID": correlation_id,
                "Content-Type": "application/json",
            },
            timeout=min(float(cfg.http_timeout), 2.0),
        )
    except Exception:  # noqa: BLE001
        return


class ControllerStats:
    """In-memory counters exposed via controller /readyz and /metrics."""

    def __init__(self) -> None:
        self.decisions_total = 0
        self.scheduled_total = 0
        self.unschedulable_total = 0
        self.bind_failed_total = 0
        self.bind_retries_total = 0
        self.safety_rejected_total = 0
        self.reclaims_total = 0
        self.last_sync_ts: float = 0.0


class KubeSpotScheduler:
    """Watches pending pods for schedulerName and binds via placement + weighted scoring + safety."""

    def __init__(
        self,
        core_v1: client.CoreV1Api,
        cfg: KubeSpotSettings | None = None,
        http: requests.Session | None = None,
        stats: ControllerStats | None = None,
        unschedulable_cooldown_seconds: float = 15.0,
    ) -> None:
        self.core_v1 = core_v1
        self.cfg = cfg or settings
        self.http = http or requests.Session()
        self.stats = stats or ControllerStats()
        self.unschedulable_cooldown_seconds = unschedulable_cooldown_seconds
        self.last_selected: dict[str, float] = {}
        self._unschedulable_attempts: dict[str, float] = {}

    def is_target_pod(self, pod: Any) -> bool:
        spec = getattr(pod, "spec", None)
        status = getattr(pod, "status", None)
        if spec is None or status is None:
            return False
        if getattr(spec, "scheduler_name", None) != self.cfg.scheduler_name:
            return False
        if getattr(spec, "node_name", None):
            return False
        return str(getattr(status, "phase", "")) == "Pending"

    def _internal_headers(self, correlation_id: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.cfg.internal_token}",
            "X-Correlation-ID": correlation_id,
            "Content-Type": "application/json",
        }

    def query_prometheus(self, query: str) -> dict[str, float] | None:
        try:
            resp = self.http.get(
                self.cfg.prometheus_url,
                params={"query": query},
                timeout=min(float(self.cfg.http_timeout), 3.0),
            )
            resp.raise_for_status()
            payload = resp.json()
            out: dict[str, float] = {}
            for row in (payload.get("data") or {}).get("result") or []:
                inst = str((row.get("metric") or {}).get("instance") or "")
                val = row.get("value") or []
                if inst and len(val) >= 2:
                    out[inst] = float(val[1])
            return out
        except Exception as exc:  # noqa: BLE001
            LOG.debug("Prometheus query failed (%s): %s", query[:40], exc)
            return None

    def fetch_prometheus_snapshot(self) -> dict[str, dict[str, float] | None]:
        return {
            "cpu_now": self.query_prometheus(CPU_NOW_QUERY),
            "cpu_1m": self.query_prometheus(CPU_1M_QUERY),
            "cpu_5m": self.query_prometheus(CPU_5M_QUERY),
            "ram_avail_mb": self.query_prometheus(RAM_QUERY),
            "mem_pct": self.query_prometheus(MEM_PCT_QUERY),
        }

    def lookup_node_metric(
        self, metric_map: dict[str, float] | None, node_ip: str, node_name: str
    ) -> float | None:
        if not metric_map:
            return None
        port = str(self.cfg.node_exporter_port)
        formatted = self.cfg.prometheus_instance_template.format(
            ip=node_ip, port=port, node=node_name
        )
        for key in (formatted, f"{node_ip}:{port}", node_ip, node_name):
            if key and key in metric_map:
                return float(metric_map[key])
        for inst, val in metric_map.items():
            if node_ip and inst.startswith(f"{node_ip}:"):
                return float(val)
        return None

    def _predict_ml(
        self,
        node_name: str,
        features: dict[str, float],
        memory_now_pct: float,
    ) -> dict[str, Any] | None:
        url = self.cfg.ml_service_url.rstrip("/").removesuffix("/predict") + "/predict"
        try:
            resp = self.http.post(
                url,
                json={
                    "node_name": node_name,
                    "cpu_now": features["cpu_now"],
                    "cpu_1m_ago": features["cpu_1m_ago"],
                    "cpu_5m_avg": features["cpu_5m_avg"],
                    "ram_avail_mb": features["ram_avail_mb"],
                    "pod_count": int(features["pod_count"]),
                    "memory_now_pct": memory_now_pct,
                    "memory_5m_avg_pct": memory_now_pct,
                    "record": False,
                },
                timeout=min(float(self.cfg.http_timeout), 3.0),
            )
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, dict) and "predicted_cpu_5m" in data:
                return data
        except Exception as exc:  # noqa: BLE001
            LOG.warning("ML service unavailable for %s, using fallback heuristic: %s", node_name, exc)
        return None

    def evaluate_node(
        self,
        node: Any,
        pod: Any,
        pods_on_node: list[Any],
        prom_snapshot: dict[str, dict[str, float] | None],
    ) -> tuple[dict[str, Any] | None, str | None]:
        node_name = str(node.metadata.name)
        reason = placement.node_filter_reason(node, pod, pods_on_node)
        if reason is not None:
            return None, reason

        node_ip = _node_internal_ip(node)
        alloc = placement.allocatable_resources(node)
        used = placement.used_resources(pods_on_node)
        alloc_cpu = max(float(alloc.get("cpu") or 0.0), 0.1)
        alloc_mem_mb = max(float(alloc.get("memory") or 0.0) / (2**20), 1.0)
        used_mem_mb = float(used.get("memory") or 0.0) / (2**20)
        pod_count = sum(
            1
            for p in pods_on_node
            if str(getattr(getattr(p, "status", None), "phase", "")) not in ("Succeeded", "Failed")
        )

        cpu_now = self.lookup_node_metric(prom_snapshot.get("cpu_now"), node_ip, node_name)
        cpu_1m = self.lookup_node_metric(prom_snapshot.get("cpu_1m"), node_ip, node_name)
        cpu_5m = self.lookup_node_metric(prom_snapshot.get("cpu_5m"), node_ip, node_name)
        ram_avail_mb = self.lookup_node_metric(prom_snapshot.get("ram_avail_mb"), node_ip, node_name)
        mem_pct = self.lookup_node_metric(prom_snapshot.get("mem_pct"), node_ip, node_name)

        prom_available = cpu_now is not None and ram_avail_mb is not None
        if cpu_now is None:
            cpu_now = scoring.clamp_cpu((float(used.get("cpu") or 0.0) / alloc_cpu) * 100.0)
        if cpu_1m is None:
            cpu_1m = cpu_now
        if cpu_5m is None:
            cpu_5m = cpu_now
        if ram_avail_mb is None:
            ram_avail_mb = max(0.0, alloc_mem_mb - used_mem_mb)
        if mem_pct is None:
            mem_pct = scoring.clamp_cpu((used_mem_mb / alloc_mem_mb) * 100.0)

        feat_vec = scoring.build_features(
            cpu_now=cpu_now,
            cpu_1m_ago=cpu_1m,
            cpu_5m_avg=cpu_5m,
            ram_avail_mb=ram_avail_mb,
            pod_count=pod_count,
        )
        features = {
            "cpu_now": feat_vec[0],
            "cpu_1m_ago": feat_vec[1],
            "cpu_5m_avg": feat_vec[2],
            "cpu_slope": feat_vec[3],
            "ram_avail_mb": feat_vec[4],
            "pod_count": feat_vec[5],
        }
        ml_out = self._predict_ml(node_name, features, mem_pct)

        if ml_out is not None:
            pred_cpu = scoring.clamp_cpu(float(ml_out["predicted_cpu_5m"]))
            pred_mem = scoring.clamp_cpu(float(ml_out.get("predicted_memory_5m", mem_pct)))
            spare_cpu = scoring.clamp_cpu(float(ml_out.get("spare_cpu_pct", 100.0 - pred_cpu)))
            spare_mem_mb = max(0.0, float(ml_out.get("spare_memory_mb", ram_avail_mb)))
            scoring_mode = "ml"
        else:
            pred_cpu = scoring.clamp_cpu(cpu_now)
            pred_mem = scoring.clamp_cpu(mem_pct)
            spare_cpu = scoring.clamp_cpu(100.0 - pred_cpu)
            spare_mem_mb = max(0.0, ram_avail_mb)
            scoring_mode = "fallback"

        ann, labels = _pod_annotations_labels(pod)
        score_parts = scoring.compute_weighted_score(
            annotations=ann,
            labels=labels,
            pod_count=pod_count,
            spare_cpu_pct=spare_cpu,
            spare_memory_mb=spare_mem_mb,
            allocatable_memory_mb=alloc_mem_mb,
            predicted_cpu_5m=pred_cpu,
            w_priority=self.cfg.weight_priority,
            w_deadline=self.cfg.weight_deadline,
            w_fairness=self.cfg.weight_fairness,
            w_efficiency=self.cfg.weight_efficiency,
            w_interruption=self.cfg.weight_interruption,
        )

        candidate = {
            "node_name": node_name,
            "ip": node_ip,
            "cpu_now": round(cpu_now, 2),
            "cpu_1m_ago": round(cpu_1m, 2),
            "cpu_5m_avg": round(cpu_5m, 2),
            "cpu_slope": round(features["cpu_slope"], 2),
            "predicted_cpu_5m": round(pred_cpu, 2),
            "predicted_memory_5m": round(pred_mem, 2),
            "spare_cpu_pct": round(spare_cpu, 2),
            "spare_memory_mb": round(spare_mem_mb, 1),
            "ram_avail_mb": round(ram_avail_mb, 1),
            "mem_now_pct": round(mem_pct, 2),
            "allocatable_cpu_cores": round(alloc_cpu, 3),
            "used_cpu_cores": round(float(used.get("cpu") or 0.0), 3),
            "allocatable_memory_mb": round(alloc_mem_mb, 1),
            "used_memory_mb": round(used_mem_mb, 1),
            "node_roles": _node_roles(node),
            "pod_count": pod_count,
            "suitability_score": score_parts["total"],
            "score_parts": score_parts,
            "scoring_mode": scoring_mode,
            "prometheus_available": prom_available,
        }
        return candidate, None

    def _validate_safety(
        self,
        pod: Any,
        candidate: dict[str, Any],
        correlation_id: str,
    ) -> tuple[bool, str, str]:
        ann, labels = _pod_annotations_labels(pod)
        meta = {**labels, **ann}
        req = placement.requested_resources(pod)
        payload = {
            "correlation_id": correlation_id,
            "action_type": "schedule",
            "source": "controller",
            "target_node": candidate["node_name"],
            "workload": {
                "namespace": pod.metadata.namespace,
                "name": pod.metadata.name,
                "workload_class": meta.get("kubespot.io/class", "batch"),
                "tolerate_control_plane": any(
                    getattr(t, "key", "") == "node-role.kubernetes.io/control-plane"
                    for t in (getattr(pod.spec, "tolerations", None) or [])
                ),
            },
            "requested_resources": {
                "cpu_cores": round(float(req.get("cpu") or 0.0), 4),
                "memory_mb": round(float(req.get("memory") or 0.0) / (2**20), 2),
            },
            "context": {
                "node_roles": candidate.get("node_roles", ["worker"]),
                "current_cpu_pct": candidate["cpu_now"],
                "current_memory_pct": candidate["mem_now_pct"],
                "allocatable_cpu_cores": candidate["allocatable_cpu_cores"],
                "used_cpu_cores": candidate["used_cpu_cores"],
                "allocatable_memory_mb": candidate["allocatable_memory_mb"],
                "used_memory_mb": candidate["used_memory_mb"],
                "dry_run": self.cfg.dry_run,
            },
        }
        url = self.cfg.backend_url.rstrip("/") + "/internal/v1/safety/validate"
        try:
            resp = self.http.post(
                url,
                json=payload,
                headers=self._internal_headers(correlation_id),
                timeout=float(self.cfg.http_timeout),
            )
            resp.raise_for_status()
            body = resp.json()
            verdict = str(body.get("verdict") or "rejected")
            reason = str(body.get("message") or body.get("reason_code") or verdict)
            return verdict == "approved", verdict, reason
        except Exception as exc:  # noqa: BLE001
            LOG.warning("Safety validation endpoint unreachable (%s); rejecting conservatively", exc)
            return False, "rejected", f"safety validation unreachable: {exc}"

    def _create_binding(self, namespace: str, pod_name: str, node_name: str) -> None:
        binding = client.V1Binding(
            metadata=client.V1ObjectMeta(name=pod_name, namespace=namespace),
            target=client.V1ObjectReference(kind="Node", api_version="v1", name=node_name),
        )
        try:
            self.core_v1.create_namespaced_pod_binding(
                name=pod_name,
                namespace=namespace,
                body=binding,
                _preload_content=False,
            )
        except TypeError:
            self.core_v1.create_namespaced_pod_binding(
                name=pod_name,
                namespace=namespace,
                body=binding,
            )

    def _bind_with_retry(self, pod: Any, node_name: str) -> tuple[str, str | None, str]:
        ns = str(pod.metadata.namespace)
        name = str(pod.metadata.name)
        if self.cfg.dry_run:
            return "scheduled", node_name, f"Dry-run binding to {node_name}"

        try:
            self._create_binding(ns, name, node_name)
            return "scheduled", node_name, f"Bound to {node_name}"
        except ApiException as first_exc:
            if first_exc.status != 409:
                return "bind_failed", None, f"Kubernetes bind error {first_exc.status}: {first_exc.reason}"

            self.stats.bind_retries_total += 1
            LOG.warning("409 Conflict binding %s/%s -> %s; re-reading pod and retrying once", ns, name, node_name)
            try:
                fresh = self.core_v1.read_namespaced_pod(name=name, namespace=ns)
            except ApiException as read_exc:
                if read_exc.status == 404:
                    return "bind_failed", None, "Pod deleted during 409 bind retry"
                return "bind_failed", None, f"Pod re-read failed after 409: {read_exc.status}"

            existing_node = getattr(getattr(fresh, "spec", None), "node_name", None)
            if existing_node:
                return "scheduled", str(existing_node), f"Pod already bound to {existing_node} on re-read"

            try:
                self._create_binding(ns, name, node_name)
                return "scheduled", node_name, f"Bound to {node_name} after 409 retry"
            except ApiException as retry_exc:
                return (
                    "bind_failed",
                    None,
                    f"409 bind_failed after retry ({retry_exc.status}): {retry_exc.reason}",
                )

    def _post_decision(self, payload: dict[str, Any], correlation_id: str) -> None:
        url = self.cfg.backend_url.rstrip("/") + "/internal/v1/decisions"
        try:
            resp = self.http.post(
                url,
                json=payload,
                headers=self._internal_headers(correlation_id),
                timeout=float(self.cfg.http_timeout),
            )
            resp.raise_for_status()
        except Exception as exc:  # noqa: BLE001
            LOG.warning("Failed posting decision %s to backend: %s", payload.get("decision_id"), exc)

    def sync_cluster_snapshot(
        self,
        nodes: list[Any],
        all_pods: list[Any],
        correlation_id: str | None = None,
    ) -> None:
        cid = correlation_id or f"sync-{uuid.uuid4().hex[:8]}"
        headers = self._internal_headers(cid)
        node_rows = []
        for n in nodes:
            alloc = placement.allocatable_resources(n)
            ready = _node_ready(n)
            unsched = bool(getattr(getattr(n, "spec", None), "unschedulable", False))
            status = "SchedulingDisabled" if unsched else ("Ready" if ready else "NotReady")
            taints = [
                {
                    "key": getattr(t, "key", ""),
                    "value": getattr(t, "value", "") or "",
                    "effect": getattr(t, "effect", ""),
                }
                for t in (getattr(getattr(n, "spec", None), "taints", None) or [])
            ]
            node_rows.append(
                {
                    "name": str(n.metadata.name),
                    "internal_ip": _node_internal_ip(n) or None,
                    "ready": ready,
                    "unschedulable": unsched,
                    "status": status,
                    "roles": ",".join(_node_roles(n)),
                    "kubelet_version": getattr(
                        getattr(getattr(n, "status", None), "node_info", None),
                        "kubelet_version",
                        None,
                    ),
                    "cpu_allocatable_cores": round(float(alloc.get("cpu") or 0.0), 3),
                    "memory_allocatable_mb": round(float(alloc.get("memory") or 0.0) / (2**20), 1),
                    "labels": dict(getattr(n.metadata, "labels", None) or {}),
                    "taints": taints,
                }
            )

        pod_rows = []
        for p in all_pods:
            ann, labels = _pod_annotations_labels(p)
            meta = {**labels, **ann}
            req = placement.requested_resources(p)
            c_statuses = getattr(getattr(p, "status", None), "container_statuses", None) or []
            ready_cnt = sum(1 for cs in c_statuses if bool(getattr(cs, "ready", False)))
            ready_str = f"{ready_cnt}/{len(c_statuses)}" if c_statuses else "-"
            restarts = sum(int(getattr(cs, "restart_count", 0) or 0) for cs in c_statuses)
            w_class = str(meta.get("kubespot.io/class") or "batch").lower()
            raw_prio = meta.get("kubespot.io/priority")
            try:
                prio = int(float(raw_prio)) if raw_prio is not None else (100 if w_class == "critical" else 20)
            except ValueError:
                prio = 100 if w_class == "critical" else 20
            pod_rows.append(
                {
                    "namespace": str(p.metadata.namespace),
                    "name": str(p.metadata.name),
                    "uid": str(getattr(p.metadata, "uid", "") or "") or None,
                    "node_name": getattr(p.spec, "node_name", None),
                    "phase": str(getattr(p.status, "phase", "Unknown") or "Unknown"),
                    "ready": ready_str,
                    "restarts": restarts,
                    "scheduler_name": getattr(p.spec, "scheduler_name", None),
                    "workload_class": w_class,
                    "priority": prio,
                    "interruptible": str(meta.get("kubespot.io/interruptible", w_class != "critical")).lower() == "true",
                    "checkpointable": str(meta.get("kubespot.io/checkpointable", "false")).lower() == "true",
                    "cpu_requested_cores": round(float(req.get("cpu") or 0.0), 4),
                    "memory_requested_mb": round(float(req.get("memory") or 0.0) / (2**20), 2),
                    "labels": labels,
                    "annotations": ann,
                }
            )

        base = self.cfg.backend_url.rstrip("/")
        try:
            self.http.post(f"{base}/internal/v1/nodes/sync", json={"nodes": node_rows}, headers=headers, timeout=3.0)
            self.http.post(f"{base}/internal/v1/workloads/sync", json={"workloads": pod_rows}, headers=headers, timeout=3.0)
            self.stats.last_sync_ts = time.time()
        except Exception as exc:  # noqa: BLE001
            LOG.debug("Cluster snapshot sync skipped: %s", exc)

    def schedule_pod(
        self,
        pod: Any,
        nodes: list[Any],
        all_pods: list[Any],
        prom_snapshot: dict[str, dict[str, float] | None],
    ) -> dict[str, Any]:
        started = time.perf_counter()
        ns = str(pod.metadata.namespace)
        name = str(pod.metadata.name)
        pod_key = f"{ns}/{name}"
        decision_id = f"dec-{uuid.uuid4().hex[:12]}"
        correlation_id = f"sched-{uuid.uuid4().hex[:10]}"

        candidates: list[dict[str, Any]] = []
        filtered_out: list[dict[str, str]] = []
        for node in nodes:
            node_name = str(node.metadata.name)
            pods_on_node = [
                p for p in all_pods if getattr(getattr(p, "spec", None), "node_name", None) == node_name
            ]
            cand, filter_reason = self.evaluate_node(node, pod, pods_on_node, prom_snapshot)
            if cand is not None:
                candidates.append(cand)
            else:
                filtered_out.append({"node_name": node_name, "reason": filter_reason or "filtered"})

        if not candidates:
            now_ts = time.time()
            last_fail = self._unschedulable_attempts.get(pod_key, 0.0)
            record = {
                "decision_id": decision_id,
                "correlation_id": correlation_id,
                "created_at": datetime.now(UTC).isoformat(),
                "pod_namespace": ns,
                "pod_name": name,
                "status": "unschedulable",
                "selected_node": None,
                "winning_score": None,
                "scoring_mode": "fallback",
                "tie_break_rule": "no_candidates",
                "safety_verdict": "skipped",
                "safety_reason": "No feasible candidate nodes after filtering",
                "candidates": [],
                "filtered_out": filtered_out,
                "duration_ms": round((time.perf_counter() - started) * 1000.0, 2),
            }
            if now_ts - last_fail >= self.unschedulable_cooldown_seconds:
                self._unschedulable_attempts[pod_key] = now_ts
                self.stats.decisions_total += 1
                self.stats.unschedulable_total += 1
                self._post_decision(record, correlation_id)
                reasons_summary = ", ".join(
                    f"{f['node_name']}:{f['reason']}" for f in filtered_out[:3]
                )
                emit_terminal_event(
                    self.http,
                    self.cfg,
                    category="FILTER",
                    source="scheduler",
                    workload=pod_key,
                    node="-",
                    operation="placement.node_filter_reason",
                    outcome=f"0/{len(nodes)} eligible",
                    correlation_id=correlation_id,
                    message=f"Pending capacity check failed ({reasons_summary})",
                )
            return record

        winner, tie_info = scoring.choose_best_node(candidates, self.last_selected)
        assert winner is not None
        winning_node = str(winner["node_name"])
        winning_score = float(winner["suitability_score"])
        mode = "ml" if any(c["scoring_mode"] == "ml" for c in candidates) else "fallback"

        emit_terminal_event(
            self.http,
            self.cfg,
            category="FILTER",
            source="scheduler",
            workload=pod_key,
            node=winning_node,
            operation="placement.node_filter_reason",
            outcome=f"{len(candidates)}/{len(nodes)} eligible",
            correlation_id=correlation_id,
            message=(
                f"Candidates={[c['node_name'] for c in candidates]}; "
                f"filtered={len(filtered_out)}"
            ),
        )
        score_summary = " ".join(
            f"{c['node_name']}:{float(c['suitability_score']):.1f}"
            for c in sorted(candidates, key=lambda x: -float(x["suitability_score"]))
        )
        emit_terminal_event(
            self.http,
            self.cfg,
            category="SCORE",
            source="scheduler",
            workload=pod_key,
            node=winning_node,
            operation="scoring.compute_weighted_score",
            outcome=f"winner={winning_node} ({winning_score:.1f})",
            correlation_id=correlation_id,
            message=f"mode={mode} tie={tie_info['rule']} scores=[{score_summary}]",
        )

        approved, verdict, safety_reason = self._validate_safety(pod, winner, correlation_id)
        if not approved:
            self.stats.decisions_total += 1
            self.stats.safety_rejected_total += 1
            record = {
                "decision_id": decision_id,
                "correlation_id": correlation_id,
                "created_at": datetime.now(UTC).isoformat(),
                "pod_namespace": ns,
                "pod_name": name,
                "status": "safety_rejected",
                "selected_node": None,
                "winning_score": winning_score,
                "scoring_mode": mode,
                "tie_break_rule": tie_info["rule"],
                "safety_verdict": verdict,
                "safety_reason": safety_reason,
                "candidates": candidates,
                "filtered_out": filtered_out,
                "duration_ms": round((time.perf_counter() - started) * 1000.0, 2),
            }
            self._post_decision(record, correlation_id)
            emit_terminal_event(
                self.http,
                self.cfg,
                category="ERROR",
                source="scheduler",
                workload=pod_key,
                node=winning_node,
                operation="POST /internal/v1/safety/validate",
                outcome="safety_rejected",
                correlation_id=correlation_id,
                message=safety_reason,
            )
            return record

        status, bound_node, bind_detail = self._bind_with_retry(pod, winning_node)
        self.stats.decisions_total += 1
        if status == "scheduled" and bound_node:
            self.last_selected[bound_node] = time.time()
            self._unschedulable_attempts.pop(pod_key, None)
            self.stats.scheduled_total += 1
            ann_map, _lbls = _pod_annotations_labels(pod)
            is_resched = bool(ann_map.get("kubespot.io/rescheduled-from"))
            emit_terminal_event(
                self.http,
                self.cfg,
                category="RESCHEDULE" if is_resched else "BIND",
                source="scheduler",
                workload=pod_key,
                node=bound_node,
                operation="CoreV1Api.create_namespaced_pod_binding",
                outcome="restarted_no_checkpoint" if is_resched else "bound",
                correlation_id=correlation_id,
                message=(
                    f"{bind_detail} ({ann_map.get('kubespot.io/reschedule-mode', 'cold_restart')}; checkpointing not implemented)"
                    if is_resched
                    else f"{bind_detail} (score={winning_score:.1f}, mode={mode})"
                ),
            )
        else:
            self.stats.bind_failed_total += 1
            emit_terminal_event(
                self.http,
                self.cfg,
                category="ERROR",
                source="scheduler",
                workload=pod_key,
                node=winning_node,
                operation="CoreV1Api.create_namespaced_pod_binding",
                outcome="bind_failed",
                correlation_id=correlation_id,
                message=bind_detail,
            )

        record = {
            "decision_id": decision_id,
            "correlation_id": correlation_id,
            "created_at": datetime.now(UTC).isoformat(),
            "pod_namespace": ns,
            "pod_name": name,
            "status": status,
            "selected_node": bound_node,
            "winning_score": winning_score if status == "scheduled" else None,
            "scoring_mode": mode,
            "tie_break_rule": tie_info["rule"],
            "safety_verdict": verdict,
            "safety_reason": f"{safety_reason} ({bind_detail})" if status != "scheduled" else safety_reason,
            "candidates": candidates,
            "filtered_out": filtered_out,
            "duration_ms": round((time.perf_counter() - started) * 1000.0, 2),
        }
        self._post_decision(record, correlation_id)
        LOG.info(
            "Pod %s -> status=%s node=%s mode=%s score=%s tie=%s",
            pod_key,
            status,
            bound_node,
            mode,
            winning_score,
            tie_info["rule"],
        )
        return record

    def run_once(self) -> list[dict[str, Any]]:
        nodes = list(self.core_v1.list_node().items or [])
        all_pods = list(self.core_v1.list_pod_for_all_namespaces().items or [])
        self.sync_cluster_snapshot(nodes, all_pods)

        pending = [p for p in all_pods if self.is_target_pod(p)]
        if not pending:
            return []

        # Queue ordering: critical class first, then priority, then tighter deadline urgency
        def _sort_key(p: Any) -> tuple[int, float, float, str]:
            ann, labels = _pod_annotations_labels(p)
            is_crit = str({**labels, **ann}.get("kubespot.io/class") or "").lower() == "critical"
            return (
                0 if is_crit else 1,
                -scoring.pod_priority_score(ann, labels),
                -scoring.pod_deadline_urgency(ann, labels),
                str(p.metadata.name),
            )

        pending.sort(key=_sort_key)
        watch_cid = f"watch-{uuid.uuid4().hex[:8]}"
        pod_names_csv = ", ".join(
            f"{p.metadata.namespace}/{p.metadata.name}"
            for p in pending[:6]
            if p.metadata is not None
        )
        emit_terminal_event(
            self.http,
            self.cfg,
            category="WATCH",
            source="scheduler",
            workload=f"{len(pending)} pending pod(s)",
            node="-",
            operation="CoreV1Api.list_pod_for_all_namespaces",
            outcome="queued",
            correlation_id=watch_cid,
            message=f"Pending pods for {self.cfg.scheduler_name}: {pod_names_csv}",
        )
        prom_snapshot = self.fetch_prometheus_snapshot()
        results: list[dict[str, Any]] = []
        for pod in pending:
            res = self.schedule_pod(pod, nodes, all_pods, prom_snapshot)
            results.append(res)
            if res["status"] == "scheduled" and res["selected_node"] and pod.spec is not None:
                pod.spec.node_name = res["selected_node"]
        return results
