"""Deterministic 7-workload dynamic-capacity Kubernetes demo runner + idempotent reset."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from kubernetes import client, config
from kubernetes.client.rest import ApiException

import placement
from backend.app import db as backend_db
from backend.app.models import Action
from backend.app.routers.internal import get_db_safety_engine
from backend.app.sse import broker
from backend.app.terminal import terminal_buffer
from kubespot_common.config import settings

LOG = logging.getLogger("kubespot.backend.demo")

DEMO_NAMESPACE = "default"
DEMO_LABEL_KEY = "kubespot.io/demo"
DEMO_LABEL_VALUE = "true"
VALID_LOAD_MODES = ("none", "low", "medium")
LOAD_IMAGE = "kubespot-controller:dev"
PAUSE_IMAGE = "registry.k8s.io/pause:3.10"


@dataclass(frozen=True)
class DemoWorkloadSpec:
    name: str
    workload_class: str
    priority: int
    interruptible: bool
    checkpointable: bool
    cpu_cores: float
    memory_mb: int
    deadline_seconds: int | None = None
    phase: str = "initial"


def _load_core_v1() -> client.CoreV1Api:
    try:
        config.load_incluster_config()
    except config.ConfigException:
        config.load_kube_config()
    return client.CoreV1Api()


def _round_cpu(cores: float, minimum: float = 0.15) -> float:
    rounded = round(round(cores * 20.0) / 20.0, 2)
    return max(minimum, rounded)


def _format_cpu(cores: float) -> str:
    return f"{max(100, int(round(cores * 1000)))}m"


def _is_schedulable_worker(node: Any) -> bool:
    if not placement.node_is_ready(node) or placement.node_is_unschedulable(node):
        return False
    taints = getattr(getattr(node, "spec", None), "taints", None) or []
    for t in taints:
        if getattr(t, "key", "") == "node-role.kubernetes.io/control-plane" and getattr(
            t, "effect", ""
        ) in ("NoSchedule", "NoExecute"):
            return False
    return True


def _pod_labels(pod: Any) -> dict[str, str]:
    return dict(getattr(getattr(pod, "metadata", None), "labels", None) or {})


def compute_demo_plan(nodes: list[Any], existing_pods: list[Any]) -> dict[str, Any]:
    """Dynamically size the 7 demo workloads from live cluster capacity and existing pods."""
    workers = [n for n in nodes if _is_schedulable_worker(n)]
    if len(workers) < 2:
        raise RuntimeError(
            f"Cluster needs at least 2 Ready schedulable worker nodes; found {len(workers)}."
        )

    worker_stats: list[dict[str, float | str]] = []
    for w in workers:
        name = str(w.metadata.name)
        alloc = placement.allocatable_resources(w)
        alloc_cpu = float(alloc.get("cpu") or 0.0)
        alloc_mem_mb = float(alloc.get("memory") or 0.0) / (2**20)

        non_demo_pods = [
            p
            for p in existing_pods
            if getattr(getattr(p, "spec", None), "node_name", None) == name
            and _pod_labels(p).get(DEMO_LABEL_KEY) != DEMO_LABEL_VALUE
            and str(getattr(getattr(p, "status", None), "phase", "")) not in ("Succeeded", "Failed")
        ]
        used = placement.used_resources(non_demo_pods)
        used_cpu = float(used.get("cpu") or 0.0)
        used_mem_mb = float(used.get("memory") or 0.0) / (2**20)
        worker_stats.append(
            {
                "name": name,
                "alloc_cpu": round(alloc_cpu, 3),
                "used_cpu": round(used_cpu, 3),
                "free_cpu": round(max(0.0, alloc_cpu - used_cpu), 3),
                "alloc_mem_mb": round(alloc_mem_mb, 1),
                "free_mem_mb": round(max(0.0, alloc_mem_mb - used_mem_mb), 1),
            }
        )

    min_free_cpu = min(float(w["free_cpu"]) for w in worker_stats)
    max_free_cpu = max(float(w["free_cpu"]) for w in worker_stats)
    min_alloc_cpu = min(float(w["alloc_cpu"]) for w in worker_stats)
    max_used_cpu = max(float(w["used_cpu"]) for w in worker_stats)
    min_free_mem_mb = min(float(w["free_mem_mb"]) for w in worker_stats)

    if min_free_cpu < 1.2 or min_free_mem_mb < 384.0:
        raise RuntimeError(
            f"Insufficient free capacity across workers (min_free_cpu={min_free_cpu:.2f}, "
            f"min_free_mem_mb={min_free_mem_mb:.0f}Mi)."
        )

    # Size batch ~0.445 * min_alloc_cpu (3.55 on 8-core) so on Kind nodes with kube-system/monitoring
    # daemons two batch pods exceed the 10% SafetyEngine reserve (forcing 1 batch per worker in
    # Step 2 and >= 2 verified reclamations in Step 3), while adapting cleanly across cluster sizes.
    max_batch_plus_std = max(0.3, 0.88 * min_alloc_cpu - max_used_cpu)
    batch_cpu = _round_cpu(
        min(0.47 * min_free_cpu, 0.445 * min_alloc_cpu, 0.56 * max_batch_plus_std)
    )
    std_cpu = _round_cpu(min(0.27 * min_free_cpu, max(0.20, max_batch_plus_std - batch_cpu - 0.15)))

    # Ensure critical pods exceed remaining free CPU on every worker after Step 2 (against max_free_cpu),
    # while fitting on any worker after evicting one batch pod alongside at most one standard pod.
    free_after_one_batch = max_free_cpu - batch_cpu
    free_after_evict_with_std = min_free_cpu - std_cpu
    crit1_cpu = _round_cpu(
        min(free_after_evict_with_std - 0.10, max(0.58 * min_free_cpu, free_after_one_batch + 0.35))
    )
    crit2_cpu = _round_cpu(
        min(free_after_evict_with_std, max(crit1_cpu + 0.15, free_after_one_batch + 0.50))
    )
    if crit1_cpu <= free_after_one_batch:
        crit1_cpu = _round_cpu(free_after_one_batch + 0.25)
        crit2_cpu = _round_cpu(free_after_one_batch + 0.40)

    mem_scale = 1.0 if min_free_mem_mb >= 1024.0 else max(0.35, min_free_mem_mb / 1024.0)
    batch_mem = max(64, int(round(128 * mem_scale)))
    std_mem = max(64, int(round(96 * mem_scale)))
    crit_mem = max(64, int(round(128 * mem_scale)))

    # Always set checkpointable=False because KubeSpot does not implement CRIU/checkpointing.
    workloads = [
        DemoWorkloadSpec("etl-nightly-batch", "batch", 10, True, False, batch_cpu, batch_mem, None, "initial_batch"),
        DemoWorkloadSpec("log-compactor-batch", "batch", 20, True, False, batch_cpu, batch_mem, None, "initial_batch"),
        DemoWorkloadSpec("ml-feature-backfill", "batch", 35, True, False, batch_cpu, batch_mem, 1800, "initial_batch"),
        DemoWorkloadSpec("report-renderer-std", "standard", 55, True, False, std_cpu, std_mem, 900, "initial_std"),
        DemoWorkloadSpec("cache-warmer-std", "standard", 65, False, False, std_cpu, std_mem, None, "initial_std"),
        DemoWorkloadSpec("api-gateway-prod", "critical", 95, False, False, crit1_cpu, crit_mem, 60, "critical"),
        DemoWorkloadSpec("payment-engine-critical", "critical", 100, False, False, crit2_cpu, crit_mem, 30, "critical"),
    ]
    return {
        "worker_count": len(workers),
        "workers": worker_stats,
        "min_free_cpu": round(min_free_cpu, 3),
        "min_free_mem_mb": round(min_free_mem_mb, 1),
        "workloads": workloads,
    }


def build_demo_pod_manifest(
    spec: DemoWorkloadSpec,
    *,
    pod_name: str | None = None,
    load_mode: str = "low",
    extra_annotations: dict[str, str] | None = None,
) -> client.V1Pod:
    """Construct a Kubernetes V1Pod for a demo workload with optional bounded CPU duty cycle."""
    name = pod_name or spec.name
    cpu_qty = _format_cpu(spec.cpu_cores)
    mem_qty = f"{spec.memory_mb}Mi"
    mode = load_mode if load_mode in VALID_LOAD_MODES else "low"

    annotations: dict[str, str] = {
        "kubespot.io/class": spec.workload_class,
        "kubespot.io/priority": str(spec.priority),
        "kubespot.io/interruptible": "true" if spec.interruptible else "false",
        "kubespot.io/checkpointable": "true" if spec.checkpointable else "false",
        "kubespot.io/load-mode": mode,
    }
    if spec.deadline_seconds is not None:
        deadline_dt = datetime.now(UTC) + timedelta(seconds=int(spec.deadline_seconds))
        annotations["kubespot.io/deadline"] = deadline_dt.isoformat()
    if extra_annotations:
        annotations.update(extra_annotations)

    if mode == "none":
        container = client.V1Container(
            name="workload",
            image=PAUSE_IMAGE,
            image_pull_policy="IfNotPresent",
            resources=client.V1ResourceRequirements(
                requests={"cpu": cpu_qty, "memory": mem_qty},
                limits={"cpu": cpu_qty, "memory": mem_qty},
            ),
        )
    else:
        work_sec = 0.06 if mode == "low" else 0.14
        sleep_sec = round(1.0 - work_sec, 2)
        script = (
            "import time; from pathlib import Path; "
            "Path('/tmp/ready').write_text('ok'); "
            "x=0.0\n"
            "while True:\n"
            f"  end=time.monotonic()+{work_sec}\n"
            "  while time.monotonic()<end:\n"
            "    x=(x+1.0001)%1000.0\n"
            f"  time.sleep({sleep_sec})\n"
        )
        container = client.V1Container(
            name="workload",
            image=LOAD_IMAGE,
            image_pull_policy="IfNotPresent",
            command=["python", "-c", script],
            readiness_probe=client.V1Probe(
                _exec=client.V1ExecAction(command=["test", "-f", "/tmp/ready"]),
                initial_delay_seconds=1,
                period_seconds=2,
            ),
            resources=client.V1ResourceRequirements(
                requests={"cpu": cpu_qty, "memory": mem_qty},
                limits={"cpu": cpu_qty, "memory": mem_qty},
            ),
        )

    return client.V1Pod(
        api_version="v1",
        kind="Pod",
        metadata=client.V1ObjectMeta(
            name=name,
            namespace=DEMO_NAMESPACE,
            labels={
                DEMO_LABEL_KEY: DEMO_LABEL_VALUE,
                "kubespot.io/class": spec.workload_class,
            },
            annotations=annotations,
        ),
        spec=client.V1PodSpec(
            scheduler_name=settings.scheduler_name,
            termination_grace_period_seconds=1,
            containers=[container],
        ),
    )


def _pod_is_running_and_ready(pod: Any) -> tuple[str | None, bool]:
    node = getattr(getattr(pod, "spec", None), "node_name", None)
    status = getattr(pod, "status", None)
    phase = str(getattr(status, "phase", ""))
    if not node or phase != "Running":
        return None, False
    c_statuses = getattr(status, "container_statuses", None) or []
    if c_statuses:
        ready = all(bool(getattr(cs, "ready", False)) for cs in c_statuses)
        return str(node), ready
    return str(node), True


class DemoRunner:
    """Runs the 7-workload KubeSpot demo scenario against Kubernetes and streams SSE progress."""

    STEPS = [
        {"step": 1, "name": "forecast_capacity", "label": "Inspect forecasts & cluster headroom"},
        {"step": 2, "name": "place_workloads", "label": "Place 5 batch & standard workloads"},
        {"step": 3, "name": "reclaim_critical", "label": "Reclaim for 2 critical workloads"},
        {"step": 4, "name": "reschedule_and_verify", "label": "Reschedule batch & verify state"},
    ]

    def __init__(
        self,
        *,
        k8s_factory: Callable[[], Any] | None = None,
        poll_interval_seconds: float = 1.0,
        step_timeout_seconds: float = 65.0,
    ) -> None:
        self._k8s_factory = k8s_factory or _load_core_v1
        self.poll_interval_seconds = poll_interval_seconds
        self.step_timeout_seconds = step_timeout_seconds
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._cancel_event = threading.Event()
        self._state: dict[str, Any] = self._initial_state()

    def _initial_state(self) -> dict[str, Any]:
        return {
            "status": "idle",
            "step": 0,
            "total_steps": 4,
            "step_name": "idle",
            "message": "Cluster ready. Run demo to start.",
            "started_at": None,
            "finished_at": None,
            "error": None,
            "load_mode": "low",
            "cluster_plan": None,
            "batch_placements": {},
            "critical_placements": {},
            "protected_workloads": [],
            "rescheduled_workloads": {},
            "verified_reclaim_actions": 0,
            "steps": [{**s, "status": "pending"} for s in self.STEPS],
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                **self._state,
                "steps": [dict(s) for s in self._state["steps"]],
                "batch_placements": dict(self._state["batch_placements"]),
                "critical_placements": dict(self._state["critical_placements"]),
                "protected_workloads": list(self._state["protected_workloads"]),
                "rescheduled_workloads": dict(self._state["rescheduled_workloads"]),
            }

    def _emit(
        self,
        *,
        status: str,
        step: int,
        step_name: str,
        message: str,
        step_status: str = "running",
        error: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        now = datetime.now(UTC).isoformat()
        with self._lock:
            self._state["status"] = status
            self._state["step"] = step
            self._state["step_name"] = step_name
            self._state["message"] = message
            self._state["error"] = error
            if status in ("completed", "failed"):
                self._state["finished_at"] = now
            for item in self._state["steps"]:
                if item["step"] < step:
                    item["status"] = "done"
                elif item["step"] == step:
                    item["status"] = step_status
                elif step == 0:
                    item["status"] = "pending"
            if extra:
                self._state.update(extra)
            snapshot = {
                **self._state,
                "steps": [dict(s) for s in self._state["steps"]],
                "batch_placements": dict(self._state["batch_placements"]),
                "critical_placements": dict(self._state["critical_placements"]),
                "protected_workloads": list(self._state["protected_workloads"]),
                "rescheduled_workloads": dict(self._state["rescheduled_workloads"]),
            }

        broker.publish("demo-step", snapshot)
        broker.publish("state", {"reason": f"demo:{step_name}", "step": step, "status": status})

    def _cleanup_demo_pods(self, v1: Any) -> int:
        deleted = 0
        try:
            pods = list(
                v1.list_namespaced_pod(
                    namespace=DEMO_NAMESPACE,
                    label_selector=f"{DEMO_LABEL_KEY}={DEMO_LABEL_VALUE}",
                ).items
                or []
            )
        except Exception as exc:  # noqa: BLE001
            LOG.warning("Failed listing demo pods during reset: %s", exc)
            pods = []

        for p in pods:
            try:
                v1.delete_namespaced_pod(
                    name=p.metadata.name,
                    namespace=DEMO_NAMESPACE,
                    grace_period_seconds=0,
                )
                deleted += 1
            except ApiException as exc:
                if exc.status != 404:
                    raise

        deadline = time.monotonic() + min(25.0, self.step_timeout_seconds)
        while time.monotonic() < deadline:
            remaining = list(
                v1.list_namespaced_pod(
                    namespace=DEMO_NAMESPACE,
                    label_selector=f"{DEMO_LABEL_KEY}={DEMO_LABEL_VALUE}",
                ).items
                or []
            )
            if not remaining:
                break
            time.sleep(min(0.5, self.poll_interval_seconds))
        return deleted

    def reset(self) -> dict[str, Any]:
        self._cancel_event.set()
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)

        deleted = 0
        try:
            v1 = self._k8s_factory()
            deleted = self._cleanup_demo_pods(v1)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("Demo pod cleanup skipped (cluster unreachable?): %s", exc)

        get_db_safety_engine().reset_window()
        with self._lock:
            self._state = self._initial_state()
        self._emit(
            status="idle",
            step=0,
            step_name="idle",
            message="Cluster ready. Run demo to start.",
            step_status="pending",
        )
        return {**self.status(), "deleted_pods": deleted}

    def _wait_pods_ready(self, v1: Any, names: list[str]) -> dict[str, str]:
        deadline = time.monotonic() + self.step_timeout_seconds
        while time.monotonic() < deadline:
            if self._cancel_event.is_set():
                raise RuntimeError("Demo cancelled by reset")
            placed: dict[str, str] = {}
            for name in names:
                try:
                    pod = v1.read_namespaced_pod(name=name, namespace=DEMO_NAMESPACE)
                    node, is_ready = _pod_is_running_and_ready(pod)
                    if node and is_ready:
                        placed[name] = node
                except ApiException as exc:
                    if exc.status != 404:
                        raise
            if len(placed) == len(names):
                return placed
            time.sleep(self.poll_interval_seconds)
        raise TimeoutError(f"Timed out waiting for demo pods {names} to become Running and Ready")

    def _wait_pod_absent(self, v1: Any, name: str, timeout_s: float = 20.0) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            try:
                v1.read_namespaced_pod(name=name, namespace=DEMO_NAMESPACE)
            except ApiException as exc:
                if exc.status == 404:
                    return True
            time.sleep(min(0.5, self.poll_interval_seconds))
        return False

    def _execute(self, load_mode: str) -> None:
        try:
            v1 = self._k8s_factory()
            self._emit(
                status="running",
                step=1,
                step_name="forecast_capacity",
                message="Step 1/4: Inspecting live worker capacity, allocations, and 5m forecasts.",
            )
            self._cleanup_demo_pods(v1)

            try:
                from backend.app import main as backend_main

                job = getattr(backend_main, "monitoring_job", None)
                if job is not None:
                    job.collect_once()
                    job.forecast_nodes_once()
            except Exception as exc:  # noqa: BLE001
                LOG.debug("Step 1 refresh note: %s", exc)

            nodes = list(v1.list_node().items or [])
            all_pods = list(v1.list_pod_for_all_namespaces().items or [])
            plan = compute_demo_plan(nodes, all_pods)
            specs: list[DemoWorkloadSpec] = plan["workloads"]
            spec_by_name = {s.name: s for s in specs}

            plan_summary = {
                "worker_count": plan["worker_count"],
                "min_free_cpu": plan["min_free_cpu"],
                "min_free_mem_mb": plan["min_free_mem_mb"],
                "load_mode": load_mode,
                "workloads": [
                    {
                        "name": s.name,
                        "class": s.workload_class,
                        "priority": s.priority,
                        "cpu_cores": s.cpu_cores,
                        "interruptible": s.interruptible,
                    }
                    for s in specs
                ],
            }
            self._emit(
                status="running",
                step=1,
                step_name="forecast_capacity",
                message=(
                    f"Step 1/4 complete: Sized 7 workloads across {plan['worker_count']} workers "
                    f"(min free CPU {plan['min_free_cpu']:.2f} cores, load={load_mode})."
                ),
                step_status="done",
                extra={"cluster_plan": plan_summary, "load_mode": load_mode},
            )

            # Step 2: Place 3 batch + 2 standard workloads across worker nodes
            self._emit(
                status="running",
                step=2,
                step_name="place_workloads",
                message="Step 2/4: Submitting 3 batch and 2 standard workloads (cache-warmer-std protected).",
            )
            wave_batch = [s for s in specs if s.phase == "initial_batch"]
            for s in wave_batch:
                v1.create_namespaced_pod(
                    namespace=DEMO_NAMESPACE,
                    body=build_demo_pod_manifest(s, load_mode=load_mode),
                )
            batch_map = self._wait_pods_ready(v1, [s.name for s in wave_batch])

            wave_std = [s for s in specs if s.phase == "initial_std"]
            for s in wave_std:
                v1.create_namespaced_pod(
                    namespace=DEMO_NAMESPACE,
                    body=build_demo_pod_manifest(s, load_mode=load_mode),
                )
            std_map = self._wait_pods_ready(v1, [s.name for s in wave_std])
            initial_placements = {**batch_map, **std_map}

            self._emit(
                status="running",
                step=2,
                step_name="place_workloads",
                message=(
                    "Step 2/4 complete: Placed 5 workloads ("
                    + ", ".join(f"{k}->{v}" for k, v in initial_placements.items())
                    + ")."
                ),
                step_status="done",
                extra={"batch_placements": initial_placements},
            )

            # Step 3: Submit 2 critical workloads sequentially to trigger >=2 real reclamations
            self._emit(
                status="running",
                step=3,
                step_name="reclaim_critical",
                message="Step 3/4: Submitting critical workloads; verifying ranked eviction and placement.",
            )
            with backend_db.SessionLocal() as db:
                reclaim_before = db.query(Action).filter(
                    Action.action_type == "reclaim", Action.status == "executed"
                ).count()

            crit_placements: dict[str, str] = {}
            for cname in ("api-gateway-prod", "payment-engine-critical"):
                if self._cancel_event.is_set():
                    raise RuntimeError("Demo cancelled by reset")
                cspec = spec_by_name[cname]
                v1.create_namespaced_pod(
                    namespace=DEMO_NAMESPACE,
                    body=build_demo_pod_manifest(cspec, load_mode=load_mode),
                )
                cmap = self._wait_pods_ready(v1, [cname])
                crit_placements[cname] = cmap[cname]

            # Confirm cache-warmer-std (interruptible=false) remained Running & Ready untouched
            cache_pod = v1.read_namespaced_pod(name="cache-warmer-std", namespace=DEMO_NAMESPACE)
            cache_node, cache_ready = _pod_is_running_and_ready(cache_pod)
            if not cache_node or not cache_ready:
                raise RuntimeError("Protected workload cache-warmer-std was unexpectedly disrupted")

            with backend_db.SessionLocal() as db:
                reclaim_after = db.query(Action).filter(
                    Action.action_type == "reclaim", Action.status == "executed"
                ).count()
            verified_reclaims = max(0, reclaim_after - reclaim_before)

            self._emit(
                status="running",
                step=3,
                step_name="reclaim_critical",
                message=(
                    f"Step 3/4 complete: {verified_reclaims} verified reclamation(s); "
                    f"critical pods ready ({crit_placements}); cache-warmer-std protected on {cache_node}."
                ),
                step_status="done",
                extra={
                    "critical_placements": crit_placements,
                    "protected_workloads": [f"default/cache-warmer-std@{cache_node}"],
                    "verified_reclaim_actions": verified_reclaims,
                },
            )

            # Step 4: Cold-restart an interrupted batch workload onto remaining/freed capacity if available
            self._emit(
                status="running",
                step=4,
                step_name="reschedule_and_verify",
                message="Step 4/4: Checking spare capacity to reschedule interrupted batch workload.",
            )
            rescheduled: dict[str, str] = {}
            evicted_victim: DemoWorkloadSpec | None = None
            for cand_name in ("etl-nightly-batch", "log-compactor-batch"):
                try:
                    v1.read_namespaced_pod(name=cand_name, namespace=DEMO_NAMESPACE)
                except ApiException as exc:
                    if exc.status == 404:
                        evicted_victim = spec_by_name[cand_name]
                        break

            if evicted_victim is not None:
                live_nodes = list(v1.list_node().items or [])
                live_pods = list(v1.list_pod_for_all_namespaces().items or [])
                restart_name = f"{evicted_victim.name}-restarted"
                restart_pod = build_demo_pod_manifest(
                    evicted_victim,
                    pod_name=restart_name,
                    load_mode=load_mode,
                    extra_annotations={
                        "kubespot.io/rescheduled-from": f"{DEMO_NAMESPACE}/{evicted_victim.name}",
                        "kubespot.io/reschedule-mode": "cold_restart_no_checkpoint",
                    },
                )
                safety = get_db_safety_engine()

                def _node_can_restart(node_obj: Any) -> bool:
                    n_name = str(getattr(getattr(node_obj, "metadata", None), "name", ""))
                    node_pods = [
                        p
                        for p in live_pods
                        if getattr(getattr(p, "spec", None), "node_name", None) == n_name
                    ]
                    if placement.node_filter_reason(node_obj, restart_pod, node_pods) is not None:
                        return False
                    alloc = placement.allocatable_resources(node_obj)
                    used = placement.used_resources(node_pods)
                    verdict = safety.validate(
                        {
                            "action_type": "schedule",
                            "target_node": n_name,
                            "workload": {
                                "namespace": DEMO_NAMESPACE,
                                "name": restart_name,
                                "workload_class": evicted_victim.workload_class,
                            },
                            "requested_resources": {
                                "cpu_cores": evicted_victim.cpu_cores,
                                "memory_mb": float(evicted_victim.memory_mb),
                            },
                            "context": {
                                "allocatable_cpu_cores": float(alloc.get("cpu") or 0.0),
                                "used_cpu_cores": float(used.get("cpu") or 0.0),
                                "allocatable_memory_mb": float(alloc.get("memory") or 0.0) / (2**20),
                                "used_memory_mb": float(used.get("memory") or 0.0) / (2**20),
                                "dry_run": True,
                            },
                        }
                    )
                    return verdict.get("verdict") == "approved"

                feasible = any(_node_can_restart(n) for n in live_nodes)
                if feasible:
                    v1.create_namespaced_pod(namespace=DEMO_NAMESPACE, body=restart_pod)
                    rmap = self._wait_pods_ready(v1, [restart_name])
                    rescheduled[restart_name] = rmap[restart_name]
                    terminal_buffer.append(
                        {
                            "category": "RESCHEDULE",
                            "source": "demo",
                            "workload": f"{DEMO_NAMESPACE}/{restart_name}",
                            "node": rmap[restart_name],
                            "operation": "CoreV1Api.create_namespaced_pod (cold_restart)",
                            "outcome": "restarted_no_checkpoint",
                            "correlation_id": "demo-reschedule",
                            "message": (
                                f"Cold-restarted interrupted {evicted_victim.name} onto {rmap[restart_name]} "
                                "(fresh container start; checkpointing not implemented)"
                            ),
                        }
                    )

            self._emit(
                status="completed",
                step=4,
                step_name="reschedule_and_verify",
                message=(
                    f"Step 4/4 complete: Critical pods Running & Ready ({crit_placements}); "
                    f"verified reclamations={verified_reclaims}; protected=cache-warmer-std; "
                    f"rescheduled={rescheduled or 'none (no spare slot)'}."
                ),
                step_status="done",
                extra={"rescheduled_workloads": rescheduled},
            )
        except Exception as exc:  # noqa: BLE001
            LOG.exception("Demo scenario failed: %s", exc)
            terminal_buffer.append(
                {
                    "category": "ERROR",
                    "source": "demo",
                    "workload": "-",
                    "node": "-",
                    "operation": "DemoRunner._execute",
                    "outcome": "failed",
                    "correlation_id": "demo-error",
                    "message": str(exc),
                }
            )
            self._emit(
                status="failed",
                step=self._state.get("step", 0),
                step_name=self._state.get("step_name", "failed"),
                message=f"Demo failed: {exc}",
                step_status="failed",
                error=str(exc),
            )

    def start(self, *, wait: bool = False, load_mode: str = "low") -> dict[str, Any]:
        mode = load_mode if load_mode in VALID_LOAD_MODES else "low"
        with self._lock:
            if self._state["status"] == "running" and self._thread and self._thread.is_alive():
                thread = self._thread
            else:
                self._cancel_event.clear()
                self._state = self._initial_state()
                self._state["status"] = "running"
                self._state["step"] = 1
                self._state["step_name"] = "forecast_capacity"
                self._state["load_mode"] = mode
                self._state["message"] = "Step 1/4: Starting 7-workload KubeSpot demo..."
                self._state["started_at"] = datetime.now(UTC).isoformat()
                self._state["steps"][0]["status"] = "running"
                thread = threading.Thread(target=self._execute, args=(mode,), daemon=True)
                self._thread = thread
                thread.start()
        if wait:
            thread.join()
        return self.status()


demo_runner = DemoRunner()
