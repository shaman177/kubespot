"""KubeSpot Python reclamation controller (rank victims -> Safety validate -> Eviction API -> verify release)."""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import requests
from kubernetes import client
from kubernetes.client.rest import ApiException

import placement
from controller.scheduler import ControllerStats, _pod_annotations_labels, emit_terminal_event
from kubespot_common.config import KubeSpotSettings, settings

LOG = logging.getLogger("kubespot.controller.reclaimer")

PROTECTED_NAMESPACES = frozenset({"kube-system", "kubespot", "monitoring", "local-path-storage"})


@dataclass(frozen=True)
class VictimCandidate:
    pod: Any
    namespace: str
    name: str
    node_name: str
    priority: int
    checkpointable: bool
    interruptible: bool
    cpu_cores: float
    memory_mb: float
    deadline: str | None
    cost: float


@dataclass(frozen=True)
class ReclamationPlan:
    target_node: str
    victims: list[VictimCandidate]
    total_cost: float


def is_critical_pending_pod(pod: Any, scheduler_name: str) -> bool:
    spec = getattr(pod, "spec", None)
    status = getattr(pod, "status", None)
    if spec is None or status is None:
        return False
    if getattr(spec, "scheduler_name", None) != scheduler_name:
        return False
    if getattr(spec, "node_name", None):
        return False
    if str(getattr(status, "phase", "")) != "Pending":
        return False
    ann, labels = _pod_annotations_labels(pod)
    meta = {**labels, **ann}
    w_class = str(meta.get("kubespot.io/class") or "").strip().lower()
    if w_class == "critical":
        return True
    raw_prio = meta.get("kubespot.io/priority")
    if raw_prio is not None:
        try:
            return int(float(raw_prio)) >= 80
        except ValueError:
            return False
    return False


def rank_victims(pods_on_node: list[Any]) -> list[VictimCandidate]:
    """Rank eligible batch pods: checkpointable first -> lowest priority -> lowest cost."""
    candidates: list[VictimCandidate] = []
    for pod in pods_on_node:
        meta_obj = getattr(pod, "metadata", None)
        status_obj = getattr(pod, "status", None)
        spec_obj = getattr(pod, "spec", None)
        if meta_obj is None or status_obj is None or spec_obj is None:
            continue
        if getattr(meta_obj, "deletion_timestamp", None) is not None:
            continue
        phase = str(getattr(status_obj, "phase", ""))
        if phase in ("Succeeded", "Failed"):
            continue
        ns = str(getattr(meta_obj, "namespace", "default"))
        if ns in PROTECTED_NAMESPACES:
            continue
        owners = getattr(meta_obj, "owner_references", None) or []
        if any(getattr(ref, "kind", "") in ("DaemonSet", "Node") for ref in owners):
            continue

        ann, labels = _pod_annotations_labels(pod)
        meta = {**labels, **ann}
        w_class = str(meta.get("kubespot.io/class") or "batch").strip().lower()
        if w_class == "critical":
            continue
        int_raw = str(meta.get("kubespot.io/interruptible") or "true").strip().lower()
        interruptible = int_raw != "false"
        if not interruptible:
            continue

        checkpointable = str(meta.get("kubespot.io/checkpointable") or "false").strip().lower() == "true"
        try:
            priority = int(float(meta["kubespot.io/priority"])) if "kubespot.io/priority" in meta else 10
        except ValueError:
            priority = 10

        req = placement.requested_resources(pod)
        cost = float(priority) + (0.0 if checkpointable else 50.0)
        candidates.append(
            VictimCandidate(
                pod=pod,
                namespace=ns,
                name=str(meta_obj.name),
                node_name=str(getattr(spec_obj, "node_name", "") or ""),
                priority=priority,
                checkpointable=checkpointable,
                interruptible=interruptible,
                cpu_cores=round(float(req.get("cpu") or 0.0), 4),
                memory_mb=round(float(req.get("memory") or 0.0) / (2**20), 2),
                deadline=meta.get("kubespot.io/deadline"),
                cost=cost,
            )
        )

    candidates.sort(
        key=lambda v: (
            0 if v.checkpointable else 1,
            v.priority,
            v.cost,
            f"{v.namespace}/{v.name}",
        )
    )
    return candidates


def plan_for_pod(
    nodes: list[Any], all_pods: list[Any], critical_pod: Any
) -> ReclamationPlan | None:
    """Find minimum-cost node and victim prefix to free capacity for a critical pod."""
    by_node: dict[str, list[Any]] = {}
    for p in all_pods:
        node_name = getattr(getattr(p, "spec", None), "node_name", None)
        if node_name:
            by_node.setdefault(str(node_name), []).append(p)

    # Do not reclaim if any node already fits the pod without eviction
    for n in nodes:
        n_name = str(n.metadata.name)
        if placement.node_filter_reason(n, critical_pod, by_node.get(n_name, [])) is None:
            return None

    best_plan: ReclamationPlan | None = None
    for n in nodes:
        n_name = str(n.metadata.name)
        if placement.node_is_unschedulable(n) or not placement.node_is_ready(n):
            continue
        if placement.untolerated_taints(n, critical_pod):
            continue
        # Ensure non-capacity filters (nodeSelector/affinity) pass
        base_node_pods = by_node.get(n_name, [])
        ranked = rank_victims(base_node_pods)
        if not ranked:
            continue

        selected: list[VictimCandidate] = []
        remaining = list(base_node_pods)
        total_cost = 0.0
        for victim in ranked:
            selected.append(victim)
            total_cost += victim.cost
            remaining = [
                p
                for p in remaining
                if not (
                    str(p.metadata.namespace) == victim.namespace
                    and str(p.metadata.name) == victim.name
                )
            ]
            if placement.node_filter_reason(n, critical_pod, remaining) is None:
                if best_plan is None or total_cost < best_plan.total_cost:
                    best_plan = ReclamationPlan(
                        target_node=n_name,
                        victims=selected,
                        total_cost=total_cost,
                    )
                break
    return best_plan


class KubeSpotReclaimer:
    """Watches unschedulable critical pods, validates reclamation via Safety, evicts via Eviction API."""

    def __init__(
        self,
        core_v1: client.CoreV1Api,
        cfg: KubeSpotSettings | None = None,
        http: requests.Session | None = None,
        stats: ControllerStats | None = None,
        poll_interval_seconds: float | None = None,
        verify_timeout_seconds: float | None = None,
        cooldown_seconds: float = 20.0,
    ) -> None:
        self.core_v1 = core_v1
        self.cfg = cfg or settings
        self.http = http or requests.Session()
        self.stats = stats or ControllerStats()
        self.poll_interval_seconds = (
            poll_interval_seconds
            if poll_interval_seconds is not None
            else min(float(self.cfg.reclaim_poll_seconds), 2.0)
        )
        self.verify_timeout_seconds = (
            verify_timeout_seconds
            if verify_timeout_seconds is not None
            else float(self.cfg.reclaim_verify_timeout_seconds)
        )
        self.cooldown_seconds = cooldown_seconds
        self._recent_attempts: dict[str, float] = {}

    def _headers(self, cid: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.cfg.internal_token}",
            "X-Correlation-ID": cid,
            "Content-Type": "application/json",
        }

    def _create_action(self, payload: dict[str, Any], cid: str) -> None:
        url = self.cfg.backend_url.rstrip("/") + "/internal/v1/actions"
        try:
            self.http.post(
                url,
                json=payload,
                headers=self._headers(cid),
                timeout=float(self.cfg.http_timeout),
            )
        except Exception as exc:  # noqa: BLE001
            LOG.debug("Create action failed: %s", exc)

    def _patch_action(
        self,
        action_id: str,
        cid: str,
        *,
        status: str,
        reason_code: str,
        reason: str,
        step: str,
        detail: str,
    ) -> None:
        url = self.cfg.backend_url.rstrip("/") + f"/internal/v1/actions/{action_id}"
        try:
            self.http.patch(
                url,
                json={
                    "status": status,
                    "safety_reason_code": reason_code,
                    "safety_reason": reason,
                    "timeline_step": {
                        "step": step,
                        "ts": datetime.now(UTC).isoformat(),
                        "detail": detail,
                    },
                },
                headers=self._headers(cid),
                timeout=float(self.cfg.http_timeout),
            )
        except Exception as exc:  # noqa: BLE001
            LOG.debug("Patch action %s failed: %s", action_id, exc)

    def _validate_safety(
        self,
        action_id: str,
        cid: str,
        critical_pod: Any,
        plan: ReclamationPlan,
    ) -> tuple[bool, str, str]:
        victims_payload = [
            {
                "namespace": v.namespace,
                "name": v.name,
                "workload_class": "batch",
                "priority": v.priority,
                "interruptible": v.interruptible,
                "checkpointable": v.checkpointable,
                "deadline_at": v.deadline,
            }
            for v in plan.victims
        ]
        url = self.cfg.backend_url.rstrip("/") + "/internal/v1/safety/validate"
        try:
            resp = self.http.post(
                url,
                json={
                    "action_id": action_id,
                    "correlation_id": cid,
                    "action_type": "reclaim",
                    "source": "reclaimer",
                    "target_node": plan.target_node,
                    "workload": {
                        "namespace": str(critical_pod.metadata.namespace),
                        "name": str(critical_pod.metadata.name),
                        "workload_class": "critical",
                    },
                    "victims": victims_payload,
                    "context": {"dry_run": self.cfg.dry_run},
                },
                headers=self._headers(cid),
                timeout=float(self.cfg.http_timeout),
            )
            resp.raise_for_status()
            body = resp.json()
            verdict = str(body.get("verdict") or "rejected")
            code = str(body.get("reason_code") or verdict)
            msg = str(body.get("message") or code)
            return verdict == "approved", code, msg
        except Exception as exc:  # noqa: BLE001
            return False, "safety_unavailable", f"Safety validation failed: {exc}"

    def _evict_pod(self, victim: VictimCandidate) -> None:
        eviction = client.V1Eviction(
            api_version="policy/v1",
            kind="Eviction",
            metadata=client.V1ObjectMeta(name=victim.name, namespace=victim.namespace),
        )
        try:
            self.core_v1.create_namespaced_pod_eviction(
                name=victim.name,
                namespace=victim.namespace,
                body=eviction,
                _preload_content=False,
            )
        except TypeError:
            self.core_v1.create_namespaced_pod_eviction(
                name=victim.name,
                namespace=victim.namespace,
                body=eviction,
            )

    def _verify_capacity_released(
        self, target_node: str, critical_pod: Any, victims: list[VictimCandidate]
    ) -> tuple[bool, str]:
        victim_keys = {(v.namespace, v.name) for v in victims}
        deadline = time.monotonic() + max(0.0, self.verify_timeout_seconds)
        while True:
            try:
                nodes = list(self.core_v1.list_node().items or [])
                node_obj = next(
                    (
                        n
                        for n in nodes
                        if n.metadata is not None and str(n.metadata.name) == target_node
                    ),
                    None,
                )
                all_pods = list(self.core_v1.list_pod_for_all_namespaces().items or [])
            except Exception as exc:  # noqa: BLE001
                node_obj = None
                all_pods = []
                last_err = str(exc)
            else:
                last_err = ""

            if node_obj is not None:
                node_pods = [
                    p
                    for p in all_pods
                    if getattr(getattr(p, "spec", None), "node_name", None) == target_node
                    and str(getattr(getattr(p, "status", None), "phase", ""))
                    not in ("Succeeded", "Failed")
                ]
                victims_still_present = any(
                    p.metadata is not None
                    and (str(p.metadata.namespace), str(p.metadata.name)) in victim_keys
                    for p in node_pods
                )
                if not victims_still_present and placement.capacity_reason(node_obj, critical_pod, node_pods) is None:
                    return True, f"Confirmed freed capacity on {target_node}"

            if time.monotonic() >= deadline:
                detail = f" ({last_err})" if last_err else ""
                return (
                    False,
                    f"Timed out after {self.verify_timeout_seconds:.1f}s waiting for capacity release on {target_node}{detail}",
                )
            time.sleep(self.poll_interval_seconds)

    def execute_plan(self, critical_pod: Any, plan: ReclamationPlan) -> dict[str, Any]:
        action_id = f"reclaim-{uuid.uuid4().hex[:10]}"
        cid = f"recl-{uuid.uuid4().hex[:10]}"
        target_workload = f"{critical_pod.metadata.namespace}/{critical_pod.metadata.name}"
        req = placement.requested_resources(critical_pod)
        victim_names = [f"{v.namespace}/{v.name}" for v in plan.victims]

        self._create_action(
            {
                "action_id": action_id,
                "correlation_id": cid,
                "action_type": "reclaim",
                "source_component": "reclaimer",
                "target_workload": target_workload,
                "target_node": plan.target_node,
                "requested_resources": {
                    "cpu_cores": round(float(req.get("cpu") or 0.0), 4),
                    "memory_mb": round(float(req.get("memory") or 0.0) / (2**20), 2),
                    "victims": victim_names,
                },
                "status": "proposed",
                "timeline": [
                    {
                        "step": "proposed",
                        "ts": datetime.now(UTC).isoformat(),
                        "detail": f"Ranked {len(victim_names)} victim(s) on {plan.target_node}: {', '.join(victim_names)}",
                    }
                ],
            },
            cid,
        )
        victim_desc = ", ".join(
            f"{v.namespace}/{v.name}(prio={v.priority},cost={v.cost:.0f})" for v in plan.victims
        )
        emit_terminal_event(
            self.http,
            self.cfg,
            category="RECLAIM",
            source="reclaimer",
            workload=target_workload,
            node=plan.target_node,
            operation="reclaimer.plan_for_pod",
            outcome="proposed",
            correlation_id=cid,
            message=f"Selected victim(s): {victim_desc} on {plan.target_node}",
        )

        approved, code, reason = self._validate_safety(action_id, cid, critical_pod, plan)
        if not approved:
            self._patch_action(
                action_id,
                cid,
                status="rejected",
                reason_code=code,
                reason=reason,
                step="rejected",
                detail=reason,
            )
            emit_terminal_event(
                self.http,
                self.cfg,
                category="RECLAIM",
                source="reclaimer",
                workload=target_workload,
                node=plan.target_node,
                operation="POST /internal/v1/safety/validate",
                outcome=code,
                correlation_id=cid,
                message=f"Reclamation rejected: {reason}",
            )
            return {"action_id": action_id, "status": "rejected", "reason_code": code, "reason": reason}

        self._patch_action(
            action_id,
            cid,
            status="approved",
            reason_code=code,
            reason=reason,
            step="approved",
            detail=reason,
        )

        if self.cfg.dry_run:
            self._patch_action(
                action_id,
                cid,
                status="executed",
                reason_code="dry_run",
                reason="Dry-run skipped eviction",
                step="dry_run",
                detail="Dry-run complete",
            )
            return {"action_id": action_id, "status": "executed", "reason_code": "dry_run"}

        for v in plan.victims:
            if v.checkpointable:
                LOG.info("Checkpointable victim %s/%s marked for graceful eviction", v.namespace, v.name)
            try:
                self._evict_pod(v)
                emit_terminal_event(
                    self.http,
                    self.cfg,
                    category="EVICT",
                    source="reclaimer",
                    workload=f"{v.namespace}/{v.name}",
                    node=plan.target_node,
                    operation="CoreV1Api.create_namespaced_pod_eviction (policy/v1)",
                    outcome="eviction_accepted",
                    correlation_id=cid,
                    message=f"Evicted interruptible workload for {target_workload}",
                )
            except ApiException as exc:
                is_pdb = exc.status == 429
                fail_status = "rejected" if is_pdb else "failed"
                fail_code = "pdb_blocked" if is_pdb else "eviction_failed"
                detail = f"Eviction blocked by PodDisruptionBudget (429) for {v.namespace}/{v.name}" if is_pdb else f"Eviction failed ({exc.status}) for {v.namespace}/{v.name}: {exc.reason}"
                self._patch_action(
                    action_id,
                    cid,
                    status=fail_status,
                    reason_code=fail_code,
                    reason=detail,
                    step=fail_code,
                    detail=detail,
                )
                emit_terminal_event(
                    self.http,
                    self.cfg,
                    category="ERROR",
                    source="reclaimer",
                    workload=f"{v.namespace}/{v.name}",
                    node=plan.target_node,
                    operation="CoreV1Api.create_namespaced_pod_eviction (policy/v1)",
                    outcome=fail_code,
                    correlation_id=cid,
                    message=detail,
                )
                return {"action_id": action_id, "status": fail_status, "reason_code": fail_code, "reason": detail}

        self._patch_action(
            action_id,
            cid,
            status="validated",
            reason_code="evicted",
            reason=f"Eviction API accepted {', '.join(victim_names)}",
            step="evicted",
            detail=f"Evicted {', '.join(victim_names)} via policy/v1 Eviction API",
        )

        released, verify_msg = self._verify_capacity_released(
            plan.target_node, critical_pod, plan.victims
        )
        if not released:
            self._patch_action(
                action_id,
                cid,
                status="failed",
                reason_code="capacity_release_timeout",
                reason=verify_msg,
                step="verify_timeout",
                detail=verify_msg,
            )
            emit_terminal_event(
                self.http,
                self.cfg,
                category="ERROR",
                source="reclaimer",
                workload=target_workload,
                node=plan.target_node,
                operation="reclaimer._verify_capacity_released",
                outcome="capacity_release_timeout",
                correlation_id=cid,
                message=verify_msg,
            )
            return {
                "action_id": action_id,
                "status": "failed",
                "reason_code": "capacity_release_timeout",
                "reason": verify_msg,
            }

        self._patch_action(
            action_id,
            cid,
            status="executed",
            reason_code="capacity_released",
            reason=verify_msg,
            step="verified",
            detail=verify_msg,
        )
        emit_terminal_event(
            self.http,
            self.cfg,
            category="VERIFY",
            source="reclaimer",
            workload=target_workload,
            node=plan.target_node,
            operation="reclaimer._verify_capacity_released",
            outcome="capacity_released",
            correlation_id=cid,
            message=verify_msg,
        )
        self.stats.reclaims_total += 1
        LOG.info(
            "Reclaimed %s for %s by evicting %s",
            plan.target_node,
            target_workload,
            ", ".join(victim_names),
        )
        return {
            "action_id": action_id,
            "status": "executed",
            "reason_code": "capacity_released",
            "target_node": plan.target_node,
            "victims": victim_names,
        }

    def reconcile_once(self) -> list[dict[str, Any]]:
        nodes = list(self.core_v1.list_node().items or [])
        all_pods = list(self.core_v1.list_pod_for_all_namespaces().items or [])
        outcomes: list[dict[str, Any]] = []
        now_ts = time.monotonic()

        for pod in all_pods:
            if not is_critical_pending_pod(pod, self.cfg.scheduler_name) or pod.metadata is None:
                continue
            key = f"{pod.metadata.namespace}/{pod.metadata.name}"
            if now_ts - self._recent_attempts.get(key, -1e9) < self.cooldown_seconds:
                continue
            plan = plan_for_pod(nodes, all_pods, pod)
            if plan is None or not plan.victims:
                continue
            self._recent_attempts[key] = now_ts
            outcomes.append(self.execute_plan(pod, plan))
        return outcomes
