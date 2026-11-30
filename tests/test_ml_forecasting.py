"""Tests for ML Forecasting Service (:8000): CPU+Memory, baseline vs XGBoost, fallback, and evaluation."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from services.ml import forecaster
from services.ml.main import create_app


def test_train_and_predict_cpu_memory_with_baseline_and_fallback(tmp_path, monkeypatch):
    cpu_path = tmp_path / "cpu.joblib"
    mem_path = tmp_path / "mem.joblib"
    meta_path = tmp_path / "meta.json"

    frame = forecaster.generate_synthetic_multimetric(n_samples=300, seed=7)
    meta = forecaster.train_models(
        frame,
        source="synthetic",
        cpu_model_path=cpu_path,
        mem_model_path=mem_path,
        meta_path=meta_path,
    )
    assert meta["source"] == "synthetic"
    assert "xgboost" in meta["held_out"]["cpu"]
    assert "baseline" in meta["held_out"]["cpu"]
    assert "xgboost" in meta["held_out"]["memory"]

    patched = dataclasses.replace(
        forecaster.settings,
        model_path=cpu_path,
        mem_model_path=mem_path,
        model_meta_path=meta_path,
        min_history_samples=6,
    )
    monkeypatch.setattr(forecaster, "settings", patched)
    monkeypatch.setattr("services.ml.main.settings", patched)

    eng = forecaster.ForecastEngine()
    monkeypatch.setattr("services.ml.main.engine", eng)
    client = TestClient(create_app(enable_loop=False))

    resp = client.post(
        "/predict",
        json={
            "node_name": "worker-1",
            "cpu_now": 35.0,
            "cpu_1m_ago": 30.0,
            "cpu_5m_avg": 28.0,
            "ram_avail_mb": 4096.0,
            "memory_now_pct": 50.0,
            "memory_5m_avg_pct": 48.0,
            "allocatable_memory_mb": 8192.0,
            "pod_count": 5,
            "history_count": 12,
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["model"] == "xgboost"
    assert body["source"] == "synthetic"
    assert 0.0 <= body["predicted_cpu_5m"] <= 100.0
    assert 0.0 <= body["predicted_memory_5m"] <= 100.0
    assert body["spare_cpu_pct"] == round(100.0 - body["predicted_cpu_5m"], 2)
    assert body["spare_memory_mb"] > 0
    assert "predicted_cpu_5m" in body["baseline"]

    # Insufficient history triggers explicit fallback
    fb = client.post(
        "/predict",
        json={
            "node_name": "worker-1",
            "cpu_now": 35.0,
            "cpu_1m_ago": 30.0,
            "cpu_5m_avg": 28.0,
            "ram_avail_mb": 4096.0,
            "pod_count": 5,
            "history_count": 2,
        },
    )
    assert fb.status_code == 200
    assert fb.json()["model"] == "fallback"
    assert fb.json()["source"] == "fallback"

    assert client.get("/models").status_code == 200
    assert client.get("/healthz").status_code == 200


def test_due_forecast_evaluation_posts_xgboost_and_baseline(monkeypatch):
    posted: list[tuple[str, dict]] = []

    def fake_post(path, payload, **_kwargs):
        posted.append((path, payload))
        return True, 200, {"id": len(posted)}

    monkeypatch.setattr(forecaster, "post_internal", fake_post)

    eng = forecaster.ForecastEngine()
    eng.pending_forecasts.append(
        {
            "forecast_id": 10,
            "node_name": "worker-1",
            "target_at": datetime.now(UTC) - timedelta(seconds=5),
            "model_name": "xgboost",
            "predicted_cpu_pct": 30.0,
            "predicted_memory_pct": 40.0,
            "baseline_cpu_pct": 25.0,
            "baseline_memory_pct": 42.0,
            "source": "real",
        }
    )

    count = eng.evaluate_due(actuals_by_node={"worker-1": {"cpu_pct": 34.0, "memory_pct": 43.0}})
    assert count == 1
    assert len(posted) == 2
    assert posted[0][1]["model_name"] == "xgboost"
    assert posted[0][1]["cpu_abs_error"] == 4.0
    assert posted[1][1]["model_name"] == "baseline"
    assert posted[1][1]["cpu_abs_error"] == 9.0
