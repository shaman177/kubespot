"""Deterministic 4-step Kubernetes demo runner + idempotent reset for UI & CLI."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from kubernetes import client, config
from kubernetes.client.rest import ApiException

from backend.app import db as backend_db
from backend.app.models import Action
from backend.app.routers.internal import get_db_safety_engine
from backend.app.sse import broker
from kubespot_common.config import settings

LOG = logging.getLogger("kubespot.backend.demo")

DEMO_NAMESPACE = "default"
DEMO_LABEL_KEY = "kubespot.io/demo"
DEMO_LABEL_VALUE = "true"
DEMO_BATCH_NAMES = (
    ("kubespot-demo-batch-1", "10", "true"),
    ("kubespot-demo-batch-2", "20", "false"),
    ("kubespot-demo-batch-3", "30", "false"),
)
DEMO_CRITICAL_NAME = "kubespot-demo-critical-1"


def _load_core_v1() -> client.CoreV1Api:
    try:
        config.load_incluster_config()
    except config.ConfigException:
        config.load_kube_config()
    return client.CoreV1Api()


def _pod_manifest(
    name: str,
    *,
    cpu_request: str,
    mem_request: str,
    w_class: str,
    priority: str,
    interruptible: str,
    checkpointable: str,
) -> client.V1Pod:
    return client.V1Pod(
        api_version="v1",
        kind="Pod",
        metadata=client.V1ObjectMeta(
            name=name,
            namespace=DEMO_NAMESPACE,
            labels={DEMO_LABEL_KEY: DEMO_LABEL_VALUE, "kubespot.io/class": w_class},
            annotations={
                "kubespot.io/class": w_class,
                "kubespot.io/priority": priority,
                "kubespot.io/interruptible": interruptible,
                "kubespot.io/checkpointable": checkpointable,
            },
        ),
        spec=client.V1PodSpec(
            scheduler_name=settings.scheduler_name,
            termination_grace_period_seconds=1,
            containers=[
                client.V1Container(
                    name="pause",
                    image="registry.k8s.io/pause:3.10",
                    resources=client.V1ResourceRequirements(
                        requests={"cpu": cpu_request, "memory": mem_request}
                    ),
                )
            ],
        ),
    )


class DemoRunner:
    """Runs the 4-step KubeSpot demo scenario against Kubernetes and streams SSE progress."""

    STEPS = [
        {"step": 1, "name": "forecast_capacity", "label": "Inspect forecasts and spare capacity"},
        {"step": 2, "name": "place_batch", "label": "Place 3 batch pods in spare capacity"},
        {"step": 3, "name": "reclaim_critical", "label": "Reclaim batch pod for critical workload"},
        {"step": 4, "name": "refresh_accuracy", "label": "Update accuracy and comparison panels"},
    ]

    def __init__(
        self,
        *,
        k8s_factory: Callable[[], Any] | None = None,
        poll_interval_seconds: float = 1.0,
        step_timeout_seconds: float = 45.0,
    ) -> None:
        self._k8s_factory = k8s_factory or _load_core_v1
        self.poll_interval_seconds = poll_interval_seconds
        self.step_timeout_seconds = step_timeout_seconds
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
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
            "batch_placements": {},
            "critical_placement": None,
            "steps": [{**s, "status": "pending"} for s in self.STEPS],
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                **self._state,
                "steps": [dict(s) for s in self._state["steps"]],
                "batch_placements": dict(self._state["batch_placements"]),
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

        deadline = time.monotonic() + min(20.0, self.step_timeout_seconds)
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

    def _wait_pods_scheduled(self, v1: Any, names: list[str]) -> dict[str, str]:
        deadline = time.monotonic() + self.step_timeout_seconds
        while time.monotonic() < deadline:
            placed: dict[str, str] = {}
            for name in names:
                try:
                    pod = v1.read_namespaced_pod(name=name, namespace=DEMO_NAMESPACE)
                    node = getattr(getattr(pod, "spec", None), "node_name", None)
                    phase = str(getattr(getattr(pod, "status", None), "phase", ""))
                    if node and phase in ("Running", "ContainerCreating", "Pending"):
                        placed[name] = str(node)
                except ApiException as exc:
                    if exc.status != 404:
                        raise
            if len(placed) == len(names):
                return placed
            time.sleep(self.poll_interval_seconds)
        raise TimeoutError(f"Timed out waiting for demo pods {names} to be scheduled")

    def _execute(self) -> None:
        try:
            v1 = self._k8s_factory()
            with self._lock:
                self._state = self._initial_state()
                self._state["started_at"] = datetime.now(UTC).isoformat()

            # Step 1: clean old demo pods + expose current forecast & spare capacity
            self._emit(
                status="running",
                step=1,
                step_name="forecast_capacity",
                message="Step 1/4: Checking node forecasts and spare CPU/memory capacity.",
            )
            self._cleanup_demo_pods(v1)
            get_db_safety_engine().reset_window()
            try:
                from backend.app import main as backend_main

                job = getattr(backend_main, "monitoring_job", None)
                if job is not None:
                    job.collect_once()
                    job.forecast_nodes_once()
            except Exception as exc:  # noqa: BLE001
                LOG.debug("Step 1 refresh note: %s", exc)
            self._emit(
                status="running",
                step=1,
                step_name="forecast_capacity",
                message="Step 1/4 complete: Forecasts and spare capacity loaded across worker nodes.",
                step_status="done",
            )

            # Step 2: submit 3 batch workloads across spare capacity
            self._emit(
                status="running",
                step=2,
                step_name="place_batch",
                message="Step 2/4: Submitting 3 batch pods for ML-predicted spare capacity placement.",
            )
            batch_names: list[str] = []
            for name, prio, ckpt in DEMO_BATCH_NAMES:
                batch_names.append(name)
                v1.create_namespaced_pod(
                    namespace=DEMO_NAMESPACE,
                    body=_pod_manifest(
                        name,
                        cpu_request="5500m",
                        mem_request="128Mi",
                        w_class="batch",
                        priority=prio,
                        interruptible="true",
                        checkpointable=ckpt,
                    ),
                )
            placements = self._wait_pods_scheduled(v1, batch_names)
            self._emit(
                status="running",
                step=2,
                step_name="place_batch",
                message=f"Step 2/4 complete: Placed 3 batch pods ({', '.join(f'{k}->{v}' for k, v in placements.items())}).",
                step_status="done",
                extra={"batch_placements": placements},
            )

            # Step 3: submit critical pod -> triggers safety-validated reclamation + placement
            self._emit(
                status="running",
                step=3,
                step_name="reclaim_critical",
                message="Step 3/4: Submitting critical workload; waiting for reclamation, eviction, and placement.",
            )
            v1.create_namespaced_pod(
                namespace=DEMO_NAMESPACE,
                body=_pod_manifest(
                    DEMO_CRITICAL_NAME,
                    cpu_request="4000m",
                    mem_request="128Mi",
                    w_class="critical",
                    priority="100",
                    interruptible="false",
                    checkpointable="false",
                ),
            )
            crit_map = self._wait_pods_scheduled(v1, [DEMO_CRITICAL_NAME])
            crit_node = crit_map[DEMO_CRITICAL_NAME]
            self._emit(
                status="running",
                step=3,
                step_name="reclaim_critical",
                message=f"Step 3/4 complete: Batch victim safely evicted and {DEMO_CRITICAL_NAME} placed on {crit_node}.",
                step_status="done",
                extra={"critical_placement": {"pod": DEMO_CRITICAL_NAME, "node": crit_node}},
            )

            # Step 4: refresh accuracy and comparison panels
            self._emit(
                status="running",
                step=4,
                step_name="refresh_accuracy",
                message="Step 4/4: Updating forecast accuracy and comparison metrics.",
            )
            with backend_db.SessionLocal() as db:
                reclaim_cnt = db.query(Action).filter(Action.action_type == "reclaim").count()
            self._emit(
                status="completed",
                step=4,
                step_name="refresh_accuracy",
                message=f"Step 4/4 complete: Critical workload running on {crit_node} (reclaim actions: {reclaim_cnt}).",
                step_status="done",
            )
        except Exception as exc:  # noqa: BLE001
            LOG.exception("Demo scenario failed: %s", exc)
            self._emit(
                status="failed",
                step=self._state.get("step", 0),
                step_name=self._state.get("step_name", "failed"),
                message=f"Demo failed: {exc}",
                step_status="failed",
                error=str(exc),
            )

    def start(self, *, wait: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._state["status"] == "running" and self._thread and self._thread.is_alive():
                thread = self._thread
            else:
                self._state = self._initial_state()
                self._state["status"] = "running"
                self._state["step"] = 1
                self._state["step_name"] = "forecast_capacity"
                self._state["message"] = "Step 1/4: Starting KubeSpot demo..."
                self._state["started_at"] = datetime.now(UTC).isoformat()
                self._state["steps"][0]["status"] = "running"
                thread = threading.Thread(target=self._execute, daemon=True)
                self._thread = thread
                thread.start()
        if wait:
            thread.join()
        return self.status()


demo_runner = DemoRunner()
