"""Deterministic rule evaluation for every scheduler, reclaimer, and agent action."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import yaml  # type: ignore[import-untyped]

from kubespot_common.config import settings


def load_rules(path: Path | None = None) -> dict[str, Any]:
    rules_path = path or settings.safety_rules_path
    with rules_path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Invalid safety rules file: {rules_path}")
    return data


def _parse_deadline(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), UTC)
    text = str(value).strip()
    if text.isdigit():
        return datetime.now(UTC)  # relative seconds not yet anchored
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


class EvictionRateStore(Protocol):
    """Backing store for sliding-window eviction rate limits."""

    def count_recent(self, window_seconds: float, now: float) -> int: ...

    def record(
        self,
        count: int,
        now: float,
        *,
        action_id: str | None = None,
        workload: str = "",
        target_node: str | None = None,
        correlation_id: str | None = None,
    ) -> None: ...

    def reset(self) -> None: ...


class InMemoryEvictionRateStore:
    """In-memory rate-limit store for isolated unit tests."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._eviction_times: list[float] = []

    def count_recent(self, window_seconds: float, now: float) -> int:
        cutoff = now - window_seconds
        with self._lock:
            self._eviction_times = [t for t in self._eviction_times if t >= cutoff]
            return len(self._eviction_times)

    def record(
        self,
        count: int,
        now: float,
        *,
        action_id: str | None = None,
        workload: str = "",
        target_node: str | None = None,
        correlation_id: str | None = None,
    ) -> None:
        with self._lock:
            self._eviction_times.extend([now] * count)

    def reset(self) -> None:
        with self._lock:
            self._eviction_times.clear()


class DatabaseEvictionRateStore:
    """PostgreSQL/SQLAlchemy-persisted eviction rate-limit store (survives restarts)."""

    def __init__(self, session_factory: Callable[[], Any]) -> None:
        self._session_factory = session_factory

    def count_recent(self, window_seconds: float, now: float) -> int:
        from sqlalchemy import func, select

        from backend.app.models import SafetyEvictionEvent

        cutoff = datetime.fromtimestamp(now - window_seconds, UTC)
        with self._session_factory() as db:
            count = db.scalar(
                select(func.count(SafetyEvictionEvent.id)).where(
                    SafetyEvictionEvent.created_at >= cutoff
                )
            )
            return int(count or 0)

    def record(
        self,
        count: int,
        now: float,
        *,
        action_id: str | None = None,
        workload: str = "",
        target_node: str | None = None,
        correlation_id: str | None = None,
    ) -> None:
        from backend.app.models import SafetyEvictionEvent

        ts = datetime.fromtimestamp(now, UTC)
        with self._session_factory() as db:
            for _ in range(count):
                db.add(
                    SafetyEvictionEvent(
                        created_at=ts,
                        action_id=action_id,
                        workload=workload,
                        target_node=target_node,
                        correlation_id=correlation_id,
                    )
                )
            db.commit()

    def reset(self) -> None:
        from sqlalchemy import delete

        from backend.app.models import SafetyEvictionEvent

        with self._session_factory() as db:
            db.execute(delete(SafetyEvictionEvent))
            db.commit()


class SafetyEngine:
    """Pure deterministic validator backed by versioned YAML rules."""

    def __init__(
        self,
        rules_path: Path | None = None,
        eviction_store: EvictionRateStore | None = None,
    ) -> None:
        self.rules_path = rules_path or settings.safety_rules_path
        self.rules = load_rules(self.rules_path)
        self._lock = threading.Lock()
        self.eviction_store: EvictionRateStore = eviction_store or InMemoryEvictionRateStore()

    def reload(self) -> None:
        self.rules = load_rules(self.rules_path)

    def reset_window(self) -> None:
        with self._lock:
            self.eviction_store.reset()

    def _window_seconds(self) -> float:
        return float((self.rules.get("reclamation") or {}).get("window_seconds", 300))

    def recent_evictions(self) -> int:
        with self._lock:
            return self.eviction_store.count_recent(self._window_seconds(), time.time())

    def validate(self, req: dict[str, Any]) -> dict[str, Any]:
        action_type = str(req.get("action_type", "")).lower()
        workload = dict(req.get("workload") or {})
        context = dict(req.get("context") or {})
        victims = list(req.get("victims") or [])
        requested = dict(req.get("requested_resources") or {})
        target_node = req.get("target_node")

        checks: list[dict[str, Any]] = []
        version = str(self.rules.get("version", "1.0.0"))

        def reject(code: str, msg: str) -> dict[str, Any]:
            return {
                "verdict": "rejected",
                "reason_code": code,
                "message": msg,
                "checks": checks,
                "rules_version": version,
            }

        if action_type not in ("schedule", "reclaim", "admit"):
            checks.append({"rule": "valid_action_type", "passed": False, "detail": f"unknown action_type={action_type!r}"})
            return reject("invalid_action_type", f"Unsupported action_type: {action_type!r}")
        checks.append({"rule": "valid_action_type", "passed": True, "detail": action_type})

        ns = str(workload.get("namespace", "default"))
        w_class = str(workload.get("workload_class") or workload.get("class") or "batch").lower()
        protected_ns = set(self.rules.get("protected_namespaces") or [])
        ns_rules = self.rules.get("namespaces") or {}

        # Rule: node role protection (e.g. control-plane)
        node_roles = set(context.get("node_roles") or [])
        protected_roles = set(self.rules.get("protected_node_roles") or [])
        role_hit = node_roles & protected_roles
        if role_hit and not workload.get("tolerate_control_plane", False):
            checks.append({"rule": "protected_node_role", "passed": False, "detail": f"node {target_node} has protected role {sorted(role_hit)}"})
            return reject("protected_node", f"Target node {target_node} carries protected role {sorted(role_hit)}")
        checks.append({"rule": "protected_node_role", "passed": True, "detail": "ok"})

        if action_type in ("schedule", "admit"):
            # Rule: namespace restrictions for batch workloads
            denied_batch = set(ns_rules.get("denied_for_batch") or [])
            if w_class == "batch" and ns in denied_batch:
                checks.append({"rule": "namespace_batch_policy", "passed": False, "detail": f"batch disallowed in namespace {ns}"})
                return reject("namespace_disallowed", f"Batch workloads are disallowed in protected namespace {ns!r}")
            checks.append({"rule": "namespace_batch_policy", "passed": True, "detail": ns})

            # Rule: actual current capacity & minimum node reservations (never trust forecast alone)
            res = self.rules.get("reservations") or {}
            min_cpu_res = float(res.get("min_cpu_reserve_pct", 10.0))
            min_mem_res = float(res.get("min_memory_reserve_pct", 10.0))
            max_cur_cpu = float(res.get("max_current_cpu_pct", 92.0))
            max_cur_mem = float(res.get("max_current_memory_pct", 92.0))

            cur_cpu_pct = context.get("current_cpu_pct")
            cur_mem_pct = context.get("current_memory_pct")
            alloc_cpu = float(context.get("allocatable_cpu_cores") or 0.0)
            used_cpu = float(context.get("used_cpu_cores") or 0.0)
            req_cpu = float(requested.get("cpu_cores") or workload.get("cpu_requested_cores") or 0.0)
            alloc_mem = float(context.get("allocatable_memory_mb") or 0.0)
            used_mem = float(context.get("used_memory_mb") or 0.0)
            req_mem = float(requested.get("memory_mb") or workload.get("memory_requested_mb") or 0.0)

            if cur_cpu_pct is not None and float(cur_cpu_pct) > max_cur_cpu and w_class != "critical":
                checks.append({"rule": "current_cpu_ceiling", "passed": False, "detail": f"current CPU {cur_cpu_pct:.1f}% > {max_cur_cpu:.1f}%"})
                return reject("insufficient_current_capacity", f"Node {target_node} current CPU {cur_cpu_pct:.1f}% exceeds safety ceiling {max_cur_cpu:.1f}%")
            if cur_mem_pct is not None and float(cur_mem_pct) > max_cur_mem and w_class != "critical":
                checks.append({"rule": "current_memory_ceiling", "passed": False, "detail": f"current memory {cur_mem_pct:.1f}% > {max_cur_mem:.1f}%"})
                return reject("insufficient_current_capacity", f"Node {target_node} current memory {cur_mem_pct:.1f}% exceeds safety ceiling {max_cur_mem:.1f}%")

            if alloc_cpu > 0:
                projected_free_cpu_pct = ((alloc_cpu - (used_cpu + req_cpu)) / alloc_cpu) * 100.0
                if used_cpu + req_cpu > alloc_cpu + 1e-6:
                    checks.append({"rule": "actual_cpu_capacity", "passed": False, "detail": f"{used_cpu + req_cpu:.2f} > {alloc_cpu:.2f} cores"})
                    return reject("insufficient_current_capacity", f"Requested CPU exceeds actual allocatable capacity on {target_node}")
                if w_class == "batch" and projected_free_cpu_pct < min_cpu_res:
                    checks.append({"rule": "min_cpu_reservation", "passed": False, "detail": f"free CPU {projected_free_cpu_pct:.1f}% < reserve {min_cpu_res:.1f}%"})
                    return reject("reservation_breach", f"Batch placement would breach {min_cpu_res:.1f}% CPU reservation on {target_node}")
            checks.append({"rule": "actual_cpu_capacity_and_reserve", "passed": True, "detail": "ok"})

            if alloc_mem > 0:
                projected_free_mem_pct = ((alloc_mem - (used_mem + req_mem)) / alloc_mem) * 100.0
                if used_mem + req_mem > alloc_mem + 1e-3:
                    checks.append({"rule": "actual_memory_capacity", "passed": False, "detail": f"{used_mem + req_mem:.0f}Mi > {alloc_mem:.0f}Mi"})
                    return reject("insufficient_current_capacity", f"Requested memory exceeds actual allocatable capacity on {target_node}")
                if w_class == "batch" and projected_free_mem_pct < min_mem_res:
                    checks.append({"rule": "min_memory_reservation", "passed": False, "detail": f"free memory {projected_free_mem_pct:.1f}% < reserve {min_mem_res:.1f}%"})
                    return reject("reservation_breach", f"Batch placement would breach {min_mem_res:.1f}% memory reservation on {target_node}")
            checks.append({"rule": "actual_memory_capacity_and_reserve", "passed": True, "detail": "ok"})

        if action_type == "reclaim":
            reclaim_cfg = self.rules.get("reclamation") or {}
            max_victims = int(reclaim_cfg.get("max_victims_per_action", 4))
            max_evictions = int(reclaim_cfg.get("max_evictions_per_window", 3))
            require_interruptible = bool(reclaim_cfg.get("require_interruptible", True))
            disallow_critical = bool(reclaim_cfg.get("disallow_critical_class", True))
            denied_reclaim_ns = set(ns_rules.get("denied_for_reclaim") or []) | protected_ns
            min_deadline_buf = int((self.rules.get("deadlines") or {}).get("min_deadline_buffer_seconds", 120))

            if not victims:
                checks.append({"rule": "victims_present", "passed": False, "detail": "no victim pods specified"})
                return reject("no_victims", "Reclamation requires at least one victim pod")
            if len(victims) > max_victims:
                checks.append({"rule": "max_victims_per_action", "passed": False, "detail": f"{len(victims)} > {max_victims}"})
                return reject("too_many_victims", f"Cannot evict {len(victims)} pods in one action (max {max_victims})")
            checks.append({"rule": "victim_count_bound", "passed": True, "detail": f"{len(victims)} <= {max_victims}"})

            now_dt = datetime.now(UTC)
            for victim in victims:
                v_ns = str(victim.get("namespace", "default"))
                v_name = str(victim.get("name", "unknown"))
                v_class = str(victim.get("workload_class") or victim.get("class") or "batch").lower()
                v_interruptible = bool(victim.get("interruptible", v_class != "critical"))

                if v_ns in denied_reclaim_ns:
                    checks.append({"rule": "protected_namespace", "passed": False, "detail": f"{v_ns}/{v_name} is in protected namespace"})
                    return reject("protected_namespace", f"Cannot reclaim pod {v_ns}/{v_name} from protected namespace {v_ns}")
                if disallow_critical and v_class == "critical":
                    checks.append({"rule": "protected_workload", "passed": False, "detail": f"{v_ns}/{v_name} is critical"})
                    return reject("protected_workload", f"Cannot reclaim critical workload {v_ns}/{v_name}")
                if require_interruptible and not v_interruptible:
                    checks.append({"rule": "interruption_tolerance", "passed": False, "detail": f"{v_ns}/{v_name} is non-interruptible"})
                    return reject("non_interruptible_victim", f"Workload {v_ns}/{v_name} has interruptible=false")

                dl = _parse_deadline(victim.get("deadline_at") or victim.get("deadline"))
                if dl is not None:
                    remaining = (dl - now_dt).total_seconds()
                    if remaining < min_deadline_buf:
                        checks.append({"rule": "deadline_protection", "passed": False, "detail": f"{v_ns}/{v_name} deadline in {remaining:.0f}s < {min_deadline_buf}s"})
                        return reject("deadline_at_risk", f"Victim {v_ns}/{v_name} deadline is within {min_deadline_buf}s")

            checks.append({"rule": "victim_eligibility", "passed": True, "detail": "all victims eligible"})

            now_ts = time.time()
            window_s = self._window_seconds()
            with self._lock:
                recent_count = self.eviction_store.count_recent(window_s, now_ts)
                if recent_count + len(victims) > max_evictions:
                    checks.append(
                        {
                            "rule": "max_evictions_per_window",
                            "passed": False,
                            "detail": f"{recent_count}+{len(victims)} > {max_evictions}",
                        }
                    )
                    return reject(
                        "eviction_rate_limit_exceeded",
                        f"Evicting {len(victims)} pod(s) would exceed max {max_evictions} evictions per window",
                    )
                if not context.get("dry_run", False):
                    victim_names = ",".join(
                        f"{v.get('namespace', 'default')}/{v.get('name', 'unknown')}"
                        for v in victims
                    )[:250]
                    self.eviction_store.record(
                        len(victims),
                        now_ts,
                        action_id=req.get("action_id"),
                        workload=victim_names,
                        target_node=str(target_node) if target_node else None,
                        correlation_id=req.get("correlation_id"),
                    )
            checks.append({"rule": "max_evictions_per_window", "passed": True, "detail": f"within {max_evictions} limit"})

        return {
            "verdict": "approved",
            "reason_code": "approved",
            "message": f"Action {action_type} approved by safety rules v{version}",
            "checks": checks,
            "rules_version": version,
        }
