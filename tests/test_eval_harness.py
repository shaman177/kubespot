"""Unit tests for the F10 evaluation harness aggregation and report generator."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from eval.run_scenario import (
    SCENARIO_NAME,
    aggregate_scheduler_runs,
    render_evaluation_report,
    run_single_repeat,
)


def _sample_runs() -> list[dict]:
    return [
        {
            "run_id": "eval-default-r1",
            "scenario_name": SCENARIO_NAME,
            "scheduler_type": "default",
            "repeat_index": 1,
            "cpu_util_avg_pct": 10.0,
            "mem_util_avg_pct": 30.0,
            "idle_capacity_used_pct": 68.75,
            "deadline_miss_rate": 100.0,
            "prod_scheduling_latency_ms": None,
            "reclamation_time_ms": None,
            "forecast_cpu_mae": None,
            "forecast_cpu_rmse": None,
            "forecast_mem_mae": None,
            "forecast_mem_rmse": None,
            "raw_metrics": {"critical_node": None},
        },
        {
            "run_id": "eval-default-r2",
            "scenario_name": SCENARIO_NAME,
            "scheduler_type": "default",
            "repeat_index": 2,
            "cpu_util_avg_pct": 12.0,
            "mem_util_avg_pct": 31.0,
            "idle_capacity_used_pct": 68.75,
            "deadline_miss_rate": 100.0,
            "prod_scheduling_latency_ms": None,
            "reclamation_time_ms": None,
            "forecast_cpu_mae": None,
            "forecast_cpu_rmse": None,
            "forecast_mem_mae": None,
            "forecast_mem_rmse": None,
            "raw_metrics": {"critical_node": None},
        },
        {
            "run_id": "eval-kubespot-r1",
            "scenario_name": SCENARIO_NAME,
            "scheduler_type": "kubespot",
            "repeat_index": 1,
            "cpu_util_avg_pct": 11.5,
            "mem_util_avg_pct": 30.5,
            "idle_capacity_used_pct": 62.5,
            "deadline_miss_rate": 0.0,
            "prod_scheduling_latency_ms": 6200.0,
            "reclamation_time_ms": 4800.0,
            "forecast_cpu_mae": 5.2,
            "forecast_cpu_rmse": 9.8,
            "forecast_mem_mae": 1.1,
            "forecast_mem_rmse": 1.6,
            "raw_metrics": {"critical_node": "kubespot-cluster-worker3"},
        },
        {
            "run_id": "eval-kubespot-r2",
            "scenario_name": SCENARIO_NAME,
            "scheduler_type": "kubespot",
            "repeat_index": 2,
            "cpu_util_avg_pct": 13.5,
            "mem_util_avg_pct": 31.5,
            "idle_capacity_used_pct": 62.5,
            "deadline_miss_rate": 0.0,
            "prod_scheduling_latency_ms": 7400.0,
            "reclamation_time_ms": 5400.0,
            "forecast_cpu_mae": 5.4,
            "forecast_cpu_rmse": 10.0,
            "forecast_mem_mae": 1.2,
            "forecast_mem_rmse": 1.7,
            "raw_metrics": {"critical_node": "kubespot-cluster-worker2"},
        },
    ]


def test_aggregate_scheduler_runs_reports_mean_and_full_spread() -> None:
    agg = aggregate_scheduler_runs(_sample_runs())
    assert agg["default"]["count"] == 2
    assert agg["kubespot"]["count"] == 2
    assert "11.00 % (min 10.00, max 12.00)" == agg["default"]["cpu_util_avg_pct"]
    assert "6800.0 ms (min 6200.0, max 7400.0)" == agg["kubespot"]["prod_scheduling_latency_ms"]
    assert "5100.0 ms (min 4800.0, max 5400.0)" == agg["kubespot"]["reclamation_time_ms"]


def test_render_evaluation_report_formats_table_and_all_runs() -> None:
    md = render_evaluation_report(_sample_runs())
    assert "# KubeSpot Evaluation Report" in md
    assert "Default kube-scheduler" in md
    assert "KubeSpot" in md
    assert "`eval-default-r1`" in md
    assert "`eval-kubespot-r2`" in md
    assert "kubespot-cluster-worker3" in md


def test_run_single_repeat_with_mocked_k8s_and_backend() -> None:
    pods: dict[str, SimpleNamespace] = {}

    class _FakeV1:
        def list_namespaced_pod(self, namespace: str, label_selector: str = ""):
            return SimpleNamespace(items=list(pods.values()))

        def delete_namespaced_pod(self, name: str, namespace: str, grace_period_seconds: int = 0):
            pods.pop(name, None)

        def create_namespaced_pod(self, namespace: str, body):
            name = body.metadata.name
            node = "worker-1" if "batch" in name else "worker-2"
            pods[name] = SimpleNamespace(
                metadata=SimpleNamespace(name=name),
                spec=SimpleNamespace(node_name=node, containers=body.spec.containers),
                status=SimpleNamespace(phase="Running"),
            )

        def read_namespaced_pod(self, name: str, namespace: str):
            return pods[name]

    def _fake_request(method: str, url: str, **kwargs):
        if "/api/v1/nodes" in url:
            return True, 200, {
                "nodes": [
                    {
                        "name": "worker-1",
                        "roles": "worker",
                        "cpu_allocatable_cores": 8.0,
                        "metrics": {"cpu_pct": 12.0, "memory_pct": 30.0},
                    }
                ]
            }
        if "/api/v1/evaluation" in url:
            return True, 200, {
                "summary": {"cpu_mae": 4.2, "cpu_rmse": 6.1, "memory_mae": 1.0, "memory_rmse": 1.4},
                "models": {"xgboost": {"cpu_mae": 4.0, "cpu_rmse": 5.9, "memory_mae": 1.0, "memory_rmse": 1.3}},
            }
        if "/api/v1/actions" in url:
            return True, 200, {
                "actions": [
                    {
                        "created_at": "2099-01-01T00:00:00+00:00",
                        "timeline": [
                            {"step": "proposed", "ts": "2099-01-01T00:00:00+00:00"},
                            {"step": "verified", "ts": "2099-01-01T00:00:02.500000+00:00"},
                        ],
                    }
                ]
            }
        return True, 200, {}

    with patch("eval.run_scenario.request_json", side_effect=_fake_request):
        row = run_single_repeat(
            v1=_FakeV1(),
            backend_url="http://127.0.0.1:8080",
            scheduler_type="kubespot",
            repeat_index=1,
            deadline_seconds=2.0,
        )

    assert row["scheduler_type"] == "kubespot"
    assert row["deadline_miss_rate"] == 0.0
    assert row["reclamation_time_ms"] == 2500.0
    assert row["forecast_cpu_mae"] == 4.0
    assert pods == {}
