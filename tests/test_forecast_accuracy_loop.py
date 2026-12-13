"""Unit tests for F5 automatic monitoring/forecasting job, fake clock, evaluation maths, and short-history fallback."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from backend.app import db as backend_db
from backend.app.loops import MonitoringForecastJob
from backend.app.main import create_app
from backend.app.models import MetricSample, Node
from services.ml import forecaster


class _FakeClock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> datetime:
        self.now = self.now + timedelta(seconds=seconds)
        return self.now


class _FakeCollector:
    def __init__(self, session_factory) -> None:
        self.calls = 0
        self.session_factory = session_factory
        self.k8s_available = True
        self.last_error = None

    def collect_once(self, *, push_to_backend: bool = True) -> dict:
        self.calls += 1
        with self.session_factory() as db:
            for idx, name in enumerate(("worker-1", "worker-2", "worker-3"), start=1):
                if db.get(Node, name) is None:
                    db.add(
                        Node(
                            name=name,
                            internal_ip=f"172.18.0.{idx + 1}",
                            ready=True,
                            unschedulable=False,
                            status="Ready",
                            roles="worker",
                            cpu_allocatable_cores=4.0,
                            memory_allocatable_mb=8192.0,
                            labels={},
                            taints=[],
                        )
                    )
                db.add(
                    MetricSample(
                        node_name=name,
                        cpu_pct=20.0 + idx * 5.0,
                        cpu_1m_ago_pct=19.0 + idx * 5.0,
                        cpu_5m_avg_pct=18.0 + idx * 5.0,
                        memory_pct=30.0 + idx * 4.0,
                        memory_5m_avg_pct=29.0 + idx * 4.0,
                        ram_avail_mb=5000.0,
                        pod_count=2,
                        source="prometheus",
                    )
                )
            db.commit()
        return {"ok": True, "nodes": 3, "metrics": 3}


def test_fake_clock_schedules_forecast_every_60s(tmp_path):
    backend_db.configure_database(f"sqlite:///{tmp_path / 'f5_loop.db'}")
    backend_db.init_db()

    clock = _FakeClock(datetime(2026, 12, 13, 12, 0, 0, tzinfo=UTC))
    collector = _FakeCollector(lambda: backend_db.SessionLocal())
    ml_calls: list[dict] = []

    def fake_http(method: str, url: str, json_body=None, timeout: float = 4.0, retries: int = 0):
        ml_calls.append(dict(json_body or {}))
        return True, 200, {"predicted_cpu_5m": 25.0}

    job = MonitoringForecastJob(
        collector=collector,
        clock=clock,
        http_request=fake_http,
        session_factory=lambda: backend_db.SessionLocal(),
        forecast_interval_seconds=60.0,
    )

    # t=0: collects and triggers 3 node forecasts
    r0 = job.tick()
    assert r0["forecasts_sent"] == 3
    assert len(ml_calls) == 3
    assert all(call["record"] is True and call["history_count"] == 1 for call in ml_calls)

    # t=+15s and +45s: collects metrics, does not re-trigger forecast yet
    clock.advance(15)
    assert job.tick()["forecasts_sent"] == 0
    clock.advance(30)
    assert job.tick()["forecasts_sent"] == 0
    assert collector.calls == 3
    assert len(ml_calls) == 3

    # t=+60s: next 60s window triggers 3 more forecasts with updated history_count
    clock.advance(15)
    r60 = job.tick()
    assert r60["forecasts_sent"] == 3
    assert len(ml_calls) == 6
    assert ml_calls[-1]["history_count"] == 4


def test_evaluation_maths_null_memory_and_fake_clock(monkeypatch, tmp_path):
    posted: list[dict] = []

    def fake_post(path: str, payload: dict, **_kw):
        posted.append(payload)
        return True, 200, {"id": len(posted)}

    monkeypatch.setattr(forecaster, "post_internal", fake_post)

    # Test short-history fallback inside ForecastEngine
    patched = dataclasses.replace(forecaster.settings, min_history_samples=6)
    monkeypatch.setattr(forecaster, "settings", patched)

    eng = forecaster.ForecastEngine()
    fb = eng.predict(
        {
            "node_name": "worker-1",
            "cpu_now": 28.0,
            "cpu_1m_ago": 24.0,
            "cpu_5m_avg": 22.0,
            "ram_avail_mb": 5120.0,
            "pod_count": 3,
            "history_count": 3,
        },
        record=False,
    )
    assert fb["model"] == "fallback"
    assert fb["source"] == "fallback"

    t0 = datetime(2026, 12, 13, 12, 0, 0, tzinfo=UTC)
    eng.pending_forecasts.append(
        {
            "forecast_id": 101,
            "node_name": "worker-1",
            "target_at": t0 + timedelta(seconds=300),
            "model_name": "xgboost",
            "predicted_cpu_pct": 31.5,
            "predicted_memory_pct": 42.0,
            "baseline_cpu_pct": 28.0,
            "baseline_memory_pct": 40.0,
            "source": "synthetic",
        }
    )

    # Before target_at: nothing evaluated
    assert (
        eng.evaluate_due(
            actuals_by_node={"worker-1": {"cpu_pct": 35.0, "memory_pct": None}},
            now=t0 + timedelta(seconds=299),
        )
        == 0
    )

    # At target_at with missing memory: memory fields remain None, CPU abs error computed
    assert (
        eng.evaluate_due(
            actuals_by_node={"worker-1": {"cpu_pct": 35.5, "memory_pct": None}},
            now=t0 + timedelta(seconds=300),
        )
        == 1
    )
    assert len(posted) == 2
    assert posted[0]["model_name"] == "xgboost"
    assert posted[0]["cpu_abs_error"] == 4.0
    assert posted[0]["actual_memory_pct"] is None
    assert posted[0]["memory_abs_error"] is None
    assert posted[1]["model_name"] == "baseline"
    assert posted[1]["cpu_abs_error"] == 7.5
    assert posted[0]["source"] == "real"


def test_evaluation_endpoint_aggregates_mae_rmse(tmp_path):
    backend_db.configure_database(f"sqlite:///{tmp_path / 'f5_eval.db'}")
    backend_db.init_db()
    with TestClient(create_app()) as client:
        headers = {"Authorization": f"Bearer {forecaster.settings.internal_token}"}
        for errs in ((3.0, 2.0), (5.0, 4.0)):
            client.post(
                "/internal/v1/forecast-evaluations",
                headers=headers,
                json={
                    "node_name": "worker-1",
                    "target_at": datetime.now(UTC).isoformat(),
                    "model_name": "xgboost",
                    "predicted_cpu_pct": 30.0,
                    "actual_cpu_pct": 30.0 + errs[0],
                    "cpu_abs_error": errs[0],
                    "predicted_memory_pct": 40.0,
                    "actual_memory_pct": 40.0 + errs[1],
                    "memory_abs_error": errs[1],
                    "source": "real",
                },
            )
        summary = client.get("/api/v1/evaluation").json()["summary"]
        assert summary["total_checks"] == 2
        assert summary["real_checks"] == 2
        assert summary["cpu_mae"] == 4.0
        # rmse([3, 5]) = sqrt((9+25)/2) = sqrt(17) = 4.123
        assert summary["cpu_rmse"] == 4.123
        assert summary["memory_mae"] == 3.0
