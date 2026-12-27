"""Tests for true DB evaluation counts, allocation separation, real-data ML retraining, and adaptive model selection."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.app import db as backend_db
from backend.app.main import create_app
from backend.app.models import Forecast, ForecastEvaluation, MetricSample, Node, Workload
from kubespot_common.config import settings
from services.ml.forecaster import ForecastEngine, build_real_training_frame, train_models


def test_build_real_training_frame_chronological_and_missing_safe():
    t0 = datetime(2026, 12, 27, 10, 0, tzinfo=UTC)
    samples = []
    for i in range(60):
        ts = t0 + timedelta(seconds=i * 30)
        samples.append(
            {
                "node_name": "worker-1",
                "ts": ts.isoformat(),
                "cpu_pct": None if i == 10 else 15.0 + (i % 7),
                "cpu_1m_ago_pct": 14.5,
                "cpu_5m_avg_pct": 15.0,
                "memory_pct": 32.0 + (i % 4),
                "memory_5m_avg_pct": 32.0,
                "ram_avail_mb": 4800.0,
                "pod_count": 6,
            }
        )
    # Reverse input order to ensure builder sorts chronologically without leakage
    frame = build_real_training_frame(list(reversed(samples)), horizon_seconds=300, tolerance_seconds=45)
    assert len(frame) >= 40
    assert list(frame["ts"]) == sorted(frame["ts"])
    assert not frame["future_cpu_5m"].isna().any()


def test_chronological_train_split_and_adaptive_model_selection(tmp_path, monkeypatch):
    t0 = datetime(2026, 12, 27, 10, 0, tzinfo=UTC)
    samples = [
        {
            "node_name": "worker-1",
            "ts": (t0 + timedelta(seconds=i * 30)).isoformat(),
            "cpu_pct": 18.0 + (i % 5) * 0.5,
            "cpu_1m_ago_pct": 18.0,
            "cpu_5m_avg_pct": 18.5,
            "memory_pct": 35.0,
            "memory_5m_avg_pct": 35.0,
            "ram_avail_mb": 4500.0,
            "pod_count": 5,
        }
        for i in range(80)
    ]
    frame = build_real_training_frame(samples, horizon_seconds=300, tolerance_seconds=45)
    c_path = tmp_path / "cpu.joblib"
    m_path = tmp_path / "mem.joblib"
    mt_path = tmp_path / "meta.json"
    meta = train_models(frame, source="real", cpu_model_path=c_path, mem_model_path=m_path, meta_path=mt_path)
    assert meta["source"] == "real"
    assert meta["split_strategy"] == "chronological_70_15_15"
    assert meta["eval_sample_count"] > 0
    assert "baseline" in meta["held_out"]["cpu"]

    monkeypatch.setattr(settings, "model_path", c_path) if False else None
    eng = ForecastEngine()
    eng._cpu_model = __import__("joblib").load(c_path)
    eng._mem_model = __import__("joblib").load(m_path)
    eng._meta = meta

    # Not enough comparable pairs -> stays on xgboost
    small = [
        {"node_name": "w1", "target_at": f"t{i}", "model_name": m, "cpu_abs_error": e}
        for i in range(5)
        for m, e in (("xgboost", 6.0), ("baseline", 1.5))
    ]
    st1 = eng.update_model_selection(small, now=t0, min_pairs=10, hysteresis=0.25, cooldown_seconds=120)
    assert st1["active_model"] == "xgboost"

    # Enough comparable pairs where baseline beats xgboost -> switches to baseline
    better_base = [
        {"node_name": "w1", "target_at": f"t{i}", "model_name": m, "cpu_abs_error": e}
        for i in range(15)
        for m, e in (("xgboost", 6.0), ("baseline", 1.5))
    ]
    st2 = eng.update_model_selection(better_base, now=t0 + timedelta(seconds=10), min_pairs=10, hysteresis=0.25, cooldown_seconds=120)
    assert st2["active_model"] == "baseline"

    pred = eng.predict(
        {
            "node_name": "w1",
            "cpu_now": 20.0,
            "cpu_1m_ago": 19.0,
            "cpu_5m_avg": 19.5,
            "ram_avail_mb": 4000.0,
            "pod_count": 6,
            "history_count": 25,
        }
    )
    assert pred["model"] == "baseline"

    # Within cooldown -> does not flip back prematurely even if xgboost wins
    better_xgb = [
        {"node_name": "w1", "target_at": f"t{i}", "model_name": m, "cpu_abs_error": e}
        for i in range(15)
        for m, e in (("xgboost", 1.0), ("baseline", 5.0))
    ]
    st3 = eng.update_model_selection(better_xgb, now=t0 + timedelta(seconds=30), min_pairs=10, hysteresis=0.25, cooldown_seconds=120)
    assert st3["active_model"] == "baseline"

    # After cooldown -> switches back to xgboost cleanly
    st4 = eng.update_model_selection(better_xgb, now=t0 + timedelta(seconds=200), min_pairs=10, hysteresis=0.25, cooldown_seconds=120)
    assert st4["active_model"] == "xgboost"


def test_evaluation_uncapped_counts_and_node_allocation_separation(tmp_path):
    backend_db.configure_database(f"sqlite:///{tmp_path / 'counts_alloc.db'}")
    backend_db.init_db()
    now = datetime.now(UTC)

    with backend_db.SessionLocal() as db:
        db.add(
            Node(
                name="worker-1",
                ready=True,
                status="Ready",
                roles="worker",
                cpu_allocatable_cores=8.0,
                memory_allocatable_mb=8192.0,
            )
        )
        db.add(
            MetricSample(
                node_name="worker-1",
                ts=now,
                cpu_pct=12.5,
                memory_pct=31.0,
                ram_avail_mb=5600.0,
                pod_count=1,
                source="prometheus",
            )
        )
        db.add(
            Workload(
                namespace="default",
                name="big-pause-pod",
                node_name="worker-1",
                phase="Running",
                ready="1/1",
                workload_class="batch",
                priority=10,
                cpu_requested_cores=4.0,
                memory_requested_mb=1024.0,
            )
        )
        # Insert 215 evaluation rows (>200 limit) to verify DB count is NOT capped at 200
        for idx in range(215):
            f = Forecast(
                node_name="worker-1",
                created_at=now,
                target_at=now,
                predicted_cpu_pct=14.0,
                predicted_memory_pct=31.0,
                spare_cpu_pct=86.0,
                spare_memory_mb=5600.0,
                model_name="xgboost",
                source="real",
            )
            db.add(f)
            db.flush()
            db.add(
                ForecastEvaluation(
                    forecast_id=f.id,
                    node_name="worker-1",
                    target_at=now,
                    evaluated_at=now,
                    model_name="xgboost" if idx % 2 == 0 else "baseline",
                    predicted_cpu_pct=14.0,
                    actual_cpu_pct=12.5,
                    cpu_abs_error=1.5,
                    source="real" if idx >= 10 else "synthetic",
                )
            )
        db.commit()

    with TestClient(create_app()) as client:
        nodes = client.get("/api/v1/nodes").json()["nodes"]
        w1 = nodes[0]
        # Requested = 4.0/8.0 = 50% allocated, while real Prometheus utilization remains 12.5%
        assert w1["allocation"]["cpu_requested_cores"] == pytest.approx(4.0)
        assert w1["allocation"]["cpu_requested_pct"] == pytest.approx(50.0)
        assert w1["allocation"]["cpu_unallocated_cores"] == pytest.approx(4.0)
        assert w1["metrics"]["cpu_pct"] == pytest.approx(12.5)

        ev = client.get("/api/v1/evaluation?limit=200").json()
        assert ev["summary"]["total_forecasts"] == 215
        assert ev["summary"]["total_checks"] == 215
        assert ev["summary"]["real_checks"] == 205
        assert ev["summary"]["displayed_samples"] == 200
