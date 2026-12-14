"""Evaluation harness comparing default kube-scheduler vs KubeSpot on Kind."""

from __future__ import annotations

import argparse
import math
import statistics
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kubernetes import client, config
from kubernetes.client.rest import ApiException

ROOT = Path(__file__).resolve().parent.parent
SHARED = ROOT / "shared"
for p in (str(SHARED), str(ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from kubespot_common.config import settings  # noqa: E402
from kubespot_common.http import request_json  # noqa: E402


def _post_internal(base_url: str, path: str, payload: dict[str, Any]) -> tuple[bool, int, Any]:
    return request_json(
        "POST",
        base_url.rstrip("/") + path,
        json_body=payload,
        bearer_token=settings.internal_token,
    )

EVAL_NAMESPACE = "default"
EVAL_LABEL_KEY = "kubespot.io/eval"
EVAL_LABEL_VALUE = "true"
SCENARIO_NAME = "batch_fill_plus_critical_reclaim"

BATCH_SPECS = (
    ("kubespot-eval-batch-1", "5500m", "256Mi", "10", "true"),
    ("kubespot-eval-batch-2", "5500m", "256Mi", "20", "false"),
    ("kubespot-eval-batch-3", "5500m", "256Mi", "30", "false"),
)
CRITICAL_SPEC = ("kubespot-eval-critical-1", "4000m", "256Mi", "100", "false")


def _load_core_v1() -> client.CoreV1Api:
    try:
        config.load_kube_config()
    except config.ConfigException:
        config.load_incluster_config()
    return client.CoreV1Api()


def _parse_cpu_cores(qty: str | None) -> float:
    if not qty:
        return 0.0
    s = str(qty).strip()
    if s.endswith("m"):
        return float(s[:-1]) / 1000.0
    return float(s)


def _eval_pod_manifest(
    name: str,
    *,
    scheduler_name: str,
    cpu_request: str,
    mem_request: str,
    w_class: str,
    priority: str,
    interruptible: str,
    checkpointable: str,
    deadline_seconds: int | None = None,
) -> client.V1Pod:
    annotations = {
        "kubespot.io/class": w_class,
        "kubespot.io/priority": priority,
        "kubespot.io/interruptible": interruptible,
        "kubespot.io/checkpointable": checkpointable,
    }
    if deadline_seconds is not None:
        annotations["kubespot.io/deadline-seconds"] = str(deadline_seconds)

    return client.V1Pod(
        api_version="v1",
        kind="Pod",
        metadata=client.V1ObjectMeta(
            name=name,
            namespace=EVAL_NAMESPACE,
            labels={EVAL_LABEL_KEY: EVAL_LABEL_VALUE, "kubespot.io/class": w_class},
            annotations=annotations,
        ),
        spec=client.V1PodSpec(
            scheduler_name=scheduler_name,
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


def cleanup_eval_pods(v1: Any, timeout_seconds: float = 45.0) -> None:
    """Delete any evaluation pods and wait until none remain in Kubernetes."""
    selector = f"{EVAL_LABEL_KEY}={EVAL_LABEL_VALUE}"
    try:
        pods = list(v1.list_namespaced_pod(namespace=EVAL_NAMESPACE, label_selector=selector).items or [])
    except Exception:  # noqa: BLE001
        pods = []

    for p in pods:
        try:
            v1.delete_namespaced_pod(
                name=p.metadata.name,
                namespace=EVAL_NAMESPACE,
                grace_period_seconds=0,
            )
        except ApiException as exc:
            if exc.status != 404:
                raise

    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        rem = list(v1.list_namespaced_pod(namespace=EVAL_NAMESPACE, label_selector=selector).items or [])
        if not rem:
            return
        time.sleep(1.0)
    raise TimeoutError(f"Timed out waiting for eval pods to terminate: {[p.metadata.name for p in rem]}")


def _wait_pods_running(v1: Any, names: list[str], timeout_seconds: float) -> dict[str, dict[str, Any]]:
    deadline = time.monotonic() + timeout_seconds
    statuses: dict[str, dict[str, Any]] = {}
    while time.monotonic() < deadline:
        all_ok = True
        for name in names:
            try:
                pod = v1.read_namespaced_pod(name=name, namespace=EVAL_NAMESPACE)
                phase = pod.status.phase if pod.status else None
                node = pod.spec.node_name if pod.spec else None
                statuses[name] = {"phase": phase, "node": node}
                if not node or phase != "Running":
                    all_ok = False
            except ApiException:
                all_ok = False
        if all_ok:
            return statuses
        time.sleep(1.0)
    return statuses


def _fetch_backend_metrics(backend_url: str) -> tuple[dict[str, Any], dict[str, Any]]:
    ok_n, _, nodes_body = request_json("GET", f"{backend_url}/api/v1/nodes", timeout=5.0)
    ok_e, _, eval_body = request_json("GET", f"{backend_url}/api/v1/evaluation?limit=200", timeout=5.0)
    return (nodes_body if ok_n and isinstance(nodes_body, dict) else {}), (
        eval_body if ok_e and isinstance(eval_body, dict) else {}
    )


def _worker_util_averages(nodes_body: dict[str, Any]) -> tuple[float | None, float | None, float]:
    nodes = nodes_body.get("nodes") or []
    workers = [n for n in nodes if "control-plane" not in (n.get("roles") or "")]
    if not workers:
        workers = nodes
    cpu_vals = [
        float(n["metrics"]["cpu_pct"])
        for n in workers
        if isinstance(n.get("metrics"), dict) and n["metrics"].get("cpu_pct") is not None
    ]
    mem_vals = [
        float(n["metrics"]["memory_pct"])
        for n in workers
        if isinstance(n.get("metrics"), dict) and n["metrics"].get("memory_pct") is not None
    ]
    total_worker_cores = sum(float(n.get("cpu_allocatable_cores") or 0.0) for n in workers)
    return (
        round(sum(cpu_vals) / len(cpu_vals), 2) if cpu_vals else None,
        round(sum(mem_vals) / len(mem_vals), 2) if mem_vals else None,
        total_worker_cores,
    )


def run_single_repeat(
    *,
    v1: Any,
    backend_url: str,
    scheduler_type: str,
    repeat_index: int,
    deadline_seconds: float = 25.0,
) -> dict[str, Any]:
    """Execute one benchmark repeat and return an EvaluationRunIn-compatible payload."""
    k8s_scheduler = (
        settings.scheduler_name if scheduler_type == "kubespot" else "default-scheduler"
    )
    run_id = f"eval-{scheduler_type}-r{repeat_index}-{uuid.uuid4().hex[:8]}"
    cleanup_eval_pods(v1)
    if scheduler_type == "kubespot":
        _post_internal(backend_url, "/internal/v1/safety/evictions/reset", {})

    started_at = datetime.now(UTC)

    # Phase 1: submit 3 batch workloads occupying spare worker capacity
    batch_names: list[str] = []
    for name, cpu, mem, prio, chk in BATCH_SPECS:
        batch_names.append(name)
        v1.create_namespaced_pod(
            namespace=EVAL_NAMESPACE,
            body=_eval_pod_manifest(
                name,
                scheduler_name=k8s_scheduler,
                cpu_request=cpu,
                mem_request=mem,
                w_class="batch",
                priority=prio,
                interruptible="true",
                checkpointable=chk,
            ),
        )
    batch_statuses = _wait_pods_running(v1, batch_names, timeout_seconds=45.0)
    batch_nodes = {name: info.get("node") for name, info in batch_statuses.items()}

    # Phase 2: submit critical workload requiring 4000m CPU (exceeds remaining spare per worker)
    crit_name, crit_cpu, crit_mem, crit_prio, crit_chk = CRITICAL_SPEC
    crit_submit_mono = time.monotonic()
    v1.create_namespaced_pod(
        namespace=EVAL_NAMESPACE,
        body=_eval_pod_manifest(
            crit_name,
            scheduler_name=k8s_scheduler,
            cpu_request=crit_cpu,
            mem_request=crit_mem,
            w_class="critical",
            priority=crit_prio,
            interruptible="false",
            checkpointable=crit_chk,
            deadline_seconds=int(deadline_seconds),
        ),
    )

    crit_placed_mono: float | None = None
    crit_node: str | None = None
    crit_phase: str | None = None
    poll_deadline = crit_submit_mono + deadline_seconds
    while time.monotonic() < poll_deadline:
        try:
            cpod = v1.read_namespaced_pod(name=crit_name, namespace=EVAL_NAMESPACE)
            crit_phase = cpod.status.phase if cpod.status else None
            crit_node = cpod.spec.node_name if cpod.spec else None
            if crit_node and crit_phase == "Running":
                crit_placed_mono = time.monotonic()
                break
        except ApiException:
            pass
        time.sleep(0.5)

    # Measure running evaluation pods' CPU utilization of worker allocatable cores
    running_eval_cores = 0.0
    active_pods = list(
        v1.list_namespaced_pod(
            namespace=EVAL_NAMESPACE, label_selector=f"{EVAL_LABEL_KEY}={EVAL_LABEL_VALUE}"
        ).items
        or []
    )
    for p in active_pods:
        phase = p.status.phase if p.status else None
        if phase == "Running" and p.spec and p.spec.node_name:
            for c in p.spec.containers or []:
                req = (c.resources.requests or {}) if c.resources else {}
                running_eval_cores += _parse_cpu_cores(req.get("cpu"))

    nodes_body, eval_body = _fetch_backend_metrics(backend_url)
    cpu_avg, mem_avg, total_worker_cores = _worker_util_averages(nodes_body)
    idle_used_pct = (
        round((running_eval_cores / total_worker_cores) * 100.0, 2)
        if total_worker_cores > 0
        else None
    )

    prod_latency_ms = (
        round((crit_placed_mono - crit_submit_mono) * 1000.0, 1)
        if crit_placed_mono is not None
        else None
    )
    deadline_miss_rate = 0.0 if crit_placed_mono is not None else 100.0

    # Query backend /api/v1/actions for measured reclamation duration if KubeSpot evicted a victim
    reclaim_time_ms: float | None = None
    if scheduler_type == "kubespot":
        ok_a, _, act_body = request_json("GET", f"{backend_url}/api/v1/actions?limit=15", timeout=5.0)
        if ok_a and isinstance(act_body, dict):
            for act in act_body.get("actions") or []:
                started_iso = act.get("created_at")
                if not started_iso:
                    continue
                act_dt = datetime.fromisoformat(str(started_iso).replace("Z", "+00:00"))
                if act_dt < started_at:
                    continue
                timeline = act.get("timeline") or []
                t_prop = next((t["ts"] for t in timeline if t.get("step") == "proposed"), None)
                t_ver = next((t["ts"] for t in timeline if t.get("step") == "verified"), None)
                if t_prop and t_ver:
                    dt0 = datetime.fromisoformat(str(t_prop).replace("Z", "+00:00"))
                    dt1 = datetime.fromisoformat(str(t_ver).replace("Z", "+00:00"))
                    reclaim_time_ms = round(max(0.0, (dt1 - dt0).total_seconds() * 1000.0), 1)
                    break

    eval_summary = eval_body.get("summary") or {}
    models = eval_body.get("models") or {}
    xgb = models.get("xgboost") or models.get("xgboost_heuristic") or {}
    forecast_cpu_mae = (
        xgb.get("cpu_mae") if xgb.get("cpu_mae") is not None else eval_summary.get("cpu_mae")
    )
    forecast_cpu_rmse = (
        xgb.get("cpu_rmse") if xgb.get("cpu_rmse") is not None else eval_summary.get("cpu_rmse")
    )
    forecast_mem_mae = (
        xgb.get("memory_mae") if xgb.get("memory_mae") is not None else eval_summary.get("memory_mae")
    )
    forecast_mem_rmse = (
        xgb.get("memory_rmse")
        if xgb.get("memory_rmse") is not None
        else eval_summary.get("memory_rmse")
    )

    finished_at = datetime.now(UTC)
    cleanup_eval_pods(v1)

    return {
        "run_id": run_id,
        "scenario_name": SCENARIO_NAME,
        "scheduler_type": scheduler_type,
        "repeat_index": repeat_index,
        "started_at": started_at.isoformat(),
        "finished_at": finished_at.isoformat(),
        "cpu_util_avg_pct": cpu_avg,
        "mem_util_avg_pct": mem_avg,
        "idle_capacity_used_pct": idle_used_pct,
        "deadline_miss_rate": deadline_miss_rate,
        "prod_scheduling_latency_ms": prod_latency_ms,
        "reclamation_time_ms": reclaim_time_ms,
        "forecast_cpu_mae": forecast_cpu_mae if scheduler_type == "kubespot" else None,
        "forecast_cpu_rmse": forecast_cpu_rmse if scheduler_type == "kubespot" else None,
        "forecast_mem_mae": forecast_mem_mae if scheduler_type == "kubespot" else None,
        "forecast_mem_rmse": forecast_mem_rmse if scheduler_type == "kubespot" else None,
        "raw_metrics": {
            "batch_nodes": batch_nodes,
            "critical_node": crit_node,
            "critical_phase": crit_phase,
            "running_eval_cores": running_eval_cores,
            "total_worker_cores": total_worker_cores,
            "deadline_seconds": deadline_seconds,
        },
    }


def _stat_summary(values: list[float], unit: str, decimals: int = 2) -> str:
    if not values:
        return "—"
    mean = statistics.fmean(values)
    lo = min(values)
    hi = max(values)
    if len(values) == 1 or math.isclose(lo, hi, rel_tol=1e-9, abs_tol=1e-9):
        return f"{mean:.{decimals}f} {unit}".strip()
    return f"{mean:.{decimals}f} {unit} (min {lo:.{decimals}f}, max {hi:.{decimals}f})".strip()


def aggregate_scheduler_runs(runs: list[dict[str, Any]], scenario: str = SCENARIO_NAME) -> dict[str, dict[str, Any]]:
    """Aggregate stored EvaluationRun rows by scheduler_type without cherry-picking."""
    filtered = [r for r in runs if r.get("scenario_name") == scenario] if scenario else list(runs)
    grouped: dict[str, list[dict[str, Any]]] = {"default": [], "kubespot": []}
    for r in filtered:
        st = r.get("scheduler_type")
        if st in grouped:
            grouped[st].append(r)

    metrics = [
        ("cpu_util_avg_pct", "%", 2),
        ("mem_util_avg_pct", "%", 2),
        ("idle_capacity_used_pct", "%", 2),
        ("deadline_miss_rate", "%", 1),
        ("prod_scheduling_latency_ms", "ms", 1),
        ("reclamation_time_ms", "ms", 1),
        ("forecast_cpu_mae", "%", 3),
        ("forecast_cpu_rmse", "%", 3),
        ("forecast_mem_mae", "%", 3),
        ("forecast_mem_rmse", "%", 3),
    ]
    out: dict[str, dict[str, Any]] = {}
    for sched, items in grouped.items():
        if not items:
            continue
        summary: dict[str, Any] = {"count": len(items), "runs": items}
        for key, unit, dec in metrics:
            vals = [float(x[key]) for x in items if x.get(key) is not None]
            summary[key] = _stat_summary(vals, unit, dec)
            summary[f"{key}_values"] = vals
        out[sched] = summary
    return out


def render_evaluation_report(runs: list[dict[str, Any]], *, scenario: str = SCENARIO_NAME) -> str:
    """Render reports/evaluation_report.md strictly from stored PostgreSQL rows."""
    agg = aggregate_scheduler_runs(runs, scenario=scenario)
    now_str = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")

    lines = [
        "# KubeSpot Evaluation Report",
        "",
        f"Generated from stored PostgreSQL `evaluation_runs` rows at {now_str}.",
        f"Scenario: `{scenario}` (3 batch pods @ `5500m` CPU + 1 critical pod @ `4000m` CPU on 3-worker Kind cluster).",
        "",
        "## Summary (Mean and Full Spread Across All Repeats)",
        "",
        "| Metric | Default kube-scheduler | KubeSpot |",
        "| --- | --- | --- |",
    ]

    d = agg.get("default", {})
    k = agg.get("kubespot", {})
    metric_rows = [
        ("Repeats", str(d.get("count", 0)), str(k.get("count", 0))),
        ("Node CPU util avg", d.get("cpu_util_avg_pct", "—"), k.get("cpu_util_avg_pct", "—")),
        ("Node memory util avg", d.get("mem_util_avg_pct", "—"), k.get("mem_util_avg_pct", "—")),
        ("Idle worker CPU capacity used", d.get("idle_capacity_used_pct", "—"), k.get("idle_capacity_used_pct", "—")),
        ("Critical deadline miss rate", d.get("deadline_miss_rate", "—"), k.get("deadline_miss_rate", "—")),
        ("Critical scheduling latency", d.get("prod_scheduling_latency_ms", "—"), k.get("prod_scheduling_latency_ms", "—")),
        ("Reclamation duration", d.get("reclamation_time_ms", "—"), k.get("reclamation_time_ms", "—")),
        ("Forecast CPU MAE", d.get("forecast_cpu_mae", "—"), k.get("forecast_cpu_mae", "—")),
        ("Forecast CPU RMSE", d.get("forecast_cpu_rmse", "—"), k.get("forecast_cpu_rmse", "—")),
        ("Forecast Mem MAE", d.get("forecast_mem_mae", "—"), k.get("forecast_mem_mae", "—")),
        ("Forecast Mem RMSE", d.get("forecast_mem_rmse", "—"), k.get("forecast_mem_rmse", "—")),
    ]
    for label, dv, kv in metric_rows:
        lines.append(f"| {label} | {dv} | {kv} |")

    lines.extend(
        [
            "",
            "## Individual Recorded Runs",
            "",
            "| Run ID | Scheduler | Repeat | Idle Cap Used (%) | Deadline Miss (%) | Prod Latency (ms) | Reclaim (ms) | CPU MAE (%) | Critical Node |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
        ]
    )

    relevant = [r for r in runs if not scenario or r.get("scenario_name") == scenario]
    relevant.sort(key=lambda r: (r.get("scheduler_type", ""), int(r.get("repeat_index") or 0)))
    for r in relevant:
        raw = r.get("raw_metrics") or {}
        crit = raw.get("critical_node") or "pending"
        idle = f"{r['idle_capacity_used_pct']:.2f}" if r.get("idle_capacity_used_pct") is not None else "—"
        miss = f"{r['deadline_miss_rate']:.1f}" if r.get("deadline_miss_rate") is not None else "—"
        lat = f"{r['prod_scheduling_latency_ms']:.1f}" if r.get("prod_scheduling_latency_ms") is not None else "—"
        rec = f"{r['reclamation_time_ms']:.1f}" if r.get("reclamation_time_ms") is not None else "—"
        mae = f"{r['forecast_cpu_mae']:.3f}" if r.get("forecast_cpu_mae") is not None else "—"
        lines.append(
            f"| `{r['run_id']}` | `{r['scheduler_type']}` | {r['repeat_index']} | {idle} | {miss} | {lat} | {rec} | {mae} | `{crit}` |"
        )

    lines.append("")
    return "\n".join(lines)


def run_evaluation_suite(
    *,
    repeats: int = 3,
    backend_url: str | None = None,
    report_path: Path | None = None,
    deadline_seconds: float = 25.0,
) -> Path:
    base = (backend_url or settings.backend_url).rstrip("/")
    out_path = report_path or (ROOT / "reports" / "evaluation_report.md")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    v1 = _load_core_v1()

    for sched in ("default", "kubespot"):
        for r in range(1, repeats + 1):
            print(f"[eval] Running {sched} repeat {r}/{repeats}...", flush=True)
            payload = run_single_repeat(
                v1=v1,
                backend_url=base,
                scheduler_type=sched,
                repeat_index=r,
                deadline_seconds=deadline_seconds,
            )
            ok, code, resp = _post_internal(base, "/internal/v1/evaluation-runs", payload)
            if not ok:
                raise RuntimeError(f"Failed storing evaluation run {payload['run_id']}: {code} {resp}")
            print(
                f"[eval] Stored {payload['run_id']}: miss={payload['deadline_miss_rate']}% "
                f"latency={payload['prod_scheduling_latency_ms']}ms reclaim={payload['reclamation_time_ms']}ms",
                flush=True,
            )

    ok, code, stored = request_json(
        "GET", f"{base}/api/v1/evaluation-runs?scenario={SCENARIO_NAME}", timeout=10.0
    )
    if not ok or not isinstance(stored, dict):
        raise RuntimeError(f"Failed reading stored evaluation runs: {code} {stored}")
    report_text = render_evaluation_report(stored.get("runs") or [])
    out_path.write_text(report_text, encoding="utf-8")
    print(f"[eval] Wrote {out_path}", flush=True)
    return out_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Run KubeSpot vs default-scheduler benchmark suite.")
    parser.add_argument("--repeats", type=int, default=3, help="Repeats per scheduler (default: 3)")
    parser.add_argument("--deadline-seconds", type=float, default=25.0)
    parser.add_argument("--backend-url", default=None)
    parser.add_argument("--report", default=None)
    args = parser.parse_args()

    run_evaluation_suite(
        repeats=args.repeats,
        backend_url=args.backend_url,
        report_path=Path(args.report) if args.report else None,
        deadline_seconds=args.deadline_seconds,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
