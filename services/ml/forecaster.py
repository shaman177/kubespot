"""CPU and Memory 5-minute forecasting with Baseline + XGBoost models and accuracy tracking."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import train_test_split
from xgboost import XGBRegressor

from kubespot_common.config import settings
from kubespot_common.http import post_internal, request_json
from scoring import FEATURE_NAMES, build_features, clamp_cpu, suitability_score

LOG = logging.getLogger("kubespot.ml.forecaster")

MEM_FEATURES: tuple[str, ...] = (
    "memory_now_pct",
    "memory_5m_avg_pct",
    "cpu_now",
    "pod_count",
)


def baseline_predict_cpu(cpu_now: float, cpu_1m_ago: float, cpu_5m_avg: float) -> float:
    """Damped moving-average / momentum baseline for CPU % 5 minutes ahead."""
    slope = float(cpu_now) - float(cpu_1m_ago)
    pred = 0.65 * float(cpu_now) + 0.35 * float(cpu_5m_avg) + 0.35 * slope
    return clamp_cpu(pred)


def baseline_predict_memory(memory_now_pct: float, memory_5m_avg_pct: float) -> float:
    """Damped moving-average baseline for memory % 5 minutes ahead."""
    drift = float(memory_now_pct) - float(memory_5m_avg_pct)
    pred = float(memory_now_pct) + 0.3 * drift
    return clamp_cpu(pred)


def generate_synthetic_multimetric(
    n_samples: int = 6000, seed: int = 42
) -> pd.DataFrame:
    """Deterministic synthetic bootstrap dataset for CPU and memory 5m ahead."""
    rng = np.random.default_rng(seed)

    cpu_5m_avg = rng.uniform(5.0, 75.0, n_samples)
    trend = rng.normal(0.0, 4.5, n_samples)
    cpu_1m_ago = np.clip(
        cpu_5m_avg + trend * 0.6 + rng.normal(0, 1.5, n_samples), 1.0, 98.0
    )
    cpu_now = np.clip(
        cpu_1m_ago + trend * 0.8 + rng.normal(0, 1.5, n_samples), 1.0, 99.0
    )
    cpu_slope = cpu_now - cpu_1m_ago
    ram_avail_mb = np.clip(
        8192 - (cpu_now * 55) + rng.normal(0, 400, n_samples), 256, 8000
    )
    pod_count = np.clip(
        np.round((cpu_now / 6.0) + rng.integers(1, 5, n_samples)), 1, 30
    )

    congestion_penalty = np.where(cpu_now > 65.0, (cpu_now - 65.0) * 0.35, 0.0)
    future_cpu_5m = np.clip(
        cpu_now
        + (cpu_slope * 1.4)
        + (pod_count * 0.25)
        + congestion_penalty
        + rng.normal(0, 2.2, n_samples),
        1.0,
        100.0,
    )

    memory_5m_avg_pct = np.clip(
        100.0 * (1.0 - ram_avail_mb / 8192.0) + rng.normal(0, 2.0, n_samples), 5.0, 95.0
    )
    mem_drift = (cpu_slope * 0.35) + rng.normal(0, 1.5, n_samples)
    memory_now_pct = np.clip(memory_5m_avg_pct + mem_drift, 5.0, 97.0)
    future_memory_5m = np.clip(
        memory_now_pct
        + 0.45 * (memory_now_pct - memory_5m_avg_pct)
        + 0.15 * pod_count
        + rng.normal(0, 1.4, n_samples),
        5.0,
        99.0,
    )

    return pd.DataFrame(
        {
            "cpu_now": cpu_now,
            "cpu_1m_ago": cpu_1m_ago,
            "cpu_5m_avg": cpu_5m_avg,
            "cpu_slope": cpu_slope,
            "ram_avail_mb": ram_avail_mb,
            "pod_count": pod_count,
            "memory_now_pct": memory_now_pct,
            "memory_5m_avg_pct": memory_5m_avg_pct,
            "future_cpu_5m": future_cpu_5m,
            "future_memory_5m": future_memory_5m,
        }
    )


def _eval_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> dict[str, float]:
    return {
        "mae": round(float(mean_absolute_error(y_true, y_pred)), 4),
        "rmse": round(float(np.sqrt(mean_squared_error(y_true, y_pred))), 4),
        "r2": round(float(r2_score(y_true, y_pred)), 6),
    }


def train_models(
    frame: pd.DataFrame | None = None,
    *,
    source: str = "synthetic",
    cpu_model_path: Path | None = None,
    mem_model_path: Path | None = None,
    meta_path: Path | None = None,
) -> dict[str, Any]:
    """Train CPU and memory XGBoost models and compute baseline vs XGBoost metrics."""
    if frame is None:
        frame = generate_synthetic_multimetric()
        source = "synthetic"

    x_cpu = frame[FEATURE_NAMES]
    y_cpu = frame["future_cpu_5m"]
    xc_train, xc_test, yc_train, yc_test = train_test_split(
        x_cpu, y_cpu, test_size=0.2, random_state=42
    )

    cpu_model = XGBRegressor(
        n_estimators=150,
        max_depth=5,
        learning_rate=0.08,
        subsample=0.85,
        random_state=42,
    )
    cpu_model.fit(xc_train, yc_train)
    cpu_xgb_pred = cpu_model.predict(xc_test)
    cpu_base_pred = np.array(
        [
            baseline_predict_cpu(row.cpu_now, row.cpu_1m_ago, row.cpu_5m_avg)
            for row in xc_test.itertuples()
        ]
    )

    x_mem = frame[list(MEM_FEATURES)]
    y_mem = frame["future_memory_5m"]
    xm_train, xm_test, ym_train, ym_test = train_test_split(
        x_mem, y_mem, test_size=0.2, random_state=42
    )

    mem_model = XGBRegressor(
        n_estimators=120,
        max_depth=4,
        learning_rate=0.08,
        subsample=0.85,
        random_state=42,
    )
    mem_model.fit(xm_train, ym_train)
    mem_xgb_pred = mem_model.predict(xm_test)
    mem_base_pred = np.array(
        [
            baseline_predict_memory(row.memory_now_pct, row.memory_5m_avg_pct)
            for row in xm_test.itertuples()
        ]
    )

    c_path = cpu_model_path or settings.model_path
    m_path = mem_model_path or settings.mem_model_path
    mt_path = meta_path or settings.model_meta_path

    c_path.parent.mkdir(parents=True, exist_ok=True)
    m_path.parent.mkdir(parents=True, exist_ok=True)
    mt_path.parent.mkdir(parents=True, exist_ok=True)

    joblib.dump(cpu_model, c_path)
    joblib.dump(mem_model, m_path)

    cpu_xgb_metrics = _eval_metrics(yc_test.to_numpy(), cpu_xgb_pred)
    cpu_base_metrics = _eval_metrics(yc_test.to_numpy(), cpu_base_pred)
    mem_xgb_metrics = _eval_metrics(ym_test.to_numpy(), mem_xgb_pred)
    mem_base_metrics = _eval_metrics(ym_test.to_numpy(), mem_base_pred)

    meta = {
        "model_version": "xgboost-v2",
        "trained_at": datetime.now(UTC).isoformat(),
        "dataset": source,
        "source": source,
        "rows": int(len(frame)),
        "features": list(FEATURE_NAMES),
        "memory_features": list(MEM_FEATURES),
        "target": "future_cpu_5m,future_memory_5m",
        "rmse_cpu_percent": cpu_xgb_metrics["rmse"],
        "r2": cpu_xgb_metrics["r2"],
        "held_out": {
            "cpu": {"xgboost": cpu_xgb_metrics, "baseline": cpu_base_metrics},
            "memory": {"xgboost": mem_xgb_metrics, "baseline": mem_base_metrics},
        },
    }
    mt_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


class ForecastEngine:
    """Manages loaded CPU/memory models, predictions, fallback, and accuracy evaluation."""

    def __init__(self) -> None:
        self._cpu_model: Any = None
        self._mem_model: Any = None
        self._meta: dict[str, Any] = {}
        self.pending_forecasts: list[dict[str, Any]] = []

    def ensure_loaded(self) -> None:
        if self._cpu_model is None and settings.model_path.exists():
            self._cpu_model = joblib.load(settings.model_path)
        if self._mem_model is None and settings.mem_model_path.exists():
            self._mem_model = joblib.load(settings.mem_model_path)
        if not self._meta and settings.model_meta_path.exists():
            try:
                self._meta = json.loads(
                    settings.model_meta_path.read_text(encoding="utf-8")
                )
            except (OSError, json.JSONDecodeError):
                self._meta = {}

    def reload(self) -> None:
        self._cpu_model = None
        self._mem_model = None
        self._meta = {}
        self.ensure_loaded()

    def meta(self) -> dict[str, Any]:
        self.ensure_loaded()
        return self._meta or {
            "model_version": "untrained",
            "dataset": "unknown",
            "source": "unknown",
            "features": list(FEATURE_NAMES),
        }

    def predict(self, payload: dict[str, Any], *, record: bool = False) -> dict[str, Any]:
        self.ensure_loaded()
        node_name = str(payload["node_name"])
        cpu_now = float(payload["cpu_now"])
        cpu_1m_ago = float(payload["cpu_1m_ago"])
        cpu_5m_avg = float(payload["cpu_5m_avg"])
        ram_avail_mb = float(payload["ram_avail_mb"])
        pod_count = int(payload["pod_count"])
        alloc_mem_mb = float(payload.get("allocatable_memory_mb") or max(ram_avail_mb * 1.25, 8192.0))
        mem_now_pct = payload.get("memory_now_pct")
        if mem_now_pct is None:
            mem_now_pct = clamp_cpu(100.0 * (1.0 - min(ram_avail_mb, alloc_mem_mb) / max(alloc_mem_mb, 1.0)))
        else:
            mem_now_pct = clamp_cpu(float(mem_now_pct))
        mem_5m_avg_pct = clamp_cpu(float(payload.get("memory_5m_avg_pct") or mem_now_pct))
        history_count = payload.get("history_count")

        base_cpu = baseline_predict_cpu(cpu_now, cpu_1m_ago, cpu_5m_avg)
        base_mem = baseline_predict_memory(mem_now_pct, mem_5m_avg_pct)

        insufficient_history = (
            history_count is not None and int(history_count) < settings.min_history_samples
        )
        models_missing = self._cpu_model is None

        if insufficient_history or models_missing:
            pred_cpu = base_cpu
            pred_mem = base_mem
            model_used = "fallback"
            model_version = "fallback-insufficient-history" if insufficient_history else "fallback-no-model"
            source = "fallback"
        else:
            cpu_row = np.array(
                [
                    build_features(
                        cpu_now=cpu_now,
                        cpu_1m_ago=cpu_1m_ago,
                        cpu_5m_avg=cpu_5m_avg,
                        ram_avail_mb=ram_avail_mb,
                        pod_count=pod_count,
                    )
                ]
            )
            pred_cpu = clamp_cpu(float(self._cpu_model.predict(cpu_row)[0]))
            if self._mem_model is not None:
                mem_row = np.array([[mem_now_pct, mem_5m_avg_pct, cpu_now, float(pod_count)]])
                pred_mem = clamp_cpu(float(self._mem_model.predict(mem_row)[0]))
            else:
                pred_mem = base_mem
            model_used = "xgboost"
            model_version = str(self._meta.get("model_version", "xgboost-v2"))
            source = str(self._meta.get("source") or self._meta.get("dataset") or "real")

        spare_cpu_pct = round(max(0.0, 100.0 - pred_cpu), 2)
        spare_memory_mb = round(max(0.0, alloc_mem_mb * (1.0 - pred_mem / 100.0)), 1)
        score = suitability_score(pred_cpu, ram_avail_mb, pod_count)

        now = datetime.now(UTC)
        target_at = now + timedelta(seconds=settings.forecast_horizon_seconds)

        baseline_block: dict[str, float] = {
            "predicted_cpu_5m": round(base_cpu, 2),
            "predicted_memory_5m": round(base_mem, 2),
            "suitability_score": round(suitability_score(base_cpu, ram_avail_mb, pod_count), 2),
        }
        result = {
            "node_name": node_name,
            "model": model_used,
            "model_version": model_version,
            "source": source,
            "cpu_now": round(cpu_now, 2),
            "cpu_slope": round(cpu_now - cpu_1m_ago, 2),
            "predicted_cpu_5m": round(pred_cpu, 2),
            "predicted_memory_5m": round(pred_mem, 2),
            "spare_cpu_pct": spare_cpu_pct,
            "spare_memory_mb": spare_memory_mb,
            "ram_avail_mb": round(ram_avail_mb, 1),
            "pod_count": pod_count,
            "suitability_score": round(score, 2),
            "target_at": target_at.isoformat(),
            "baseline": baseline_block,
        }

        if record:
            cid = payload.get("correlation_id")
            ok, _, body = post_internal(
                "/internal/v1/forecasts",
                {
                    "node_name": node_name,
                    "created_at": now.isoformat(),
                    "target_at": target_at.isoformat(),
                    "horizon_seconds": settings.forecast_horizon_seconds,
                    "predicted_cpu_pct": result["predicted_cpu_5m"],
                    "predicted_memory_pct": result["predicted_memory_5m"],
                    "spare_cpu_pct": spare_cpu_pct,
                    "spare_memory_mb": spare_memory_mb,
                    "model_name": model_used,
                    "model_version": model_version,
                    "source": source,
                    "correlation_id": cid,
                },
            )
            forecast_id = body.get("id") if ok and isinstance(body, dict) else None
            self.pending_forecasts.append(
                {
                    "forecast_id": forecast_id,
                    "node_name": node_name,
                    "target_at": target_at,
                    "model_name": model_used,
                    "predicted_cpu_pct": result["predicted_cpu_5m"],
                    "predicted_memory_pct": result["predicted_memory_5m"],
                    "baseline_cpu_pct": baseline_block["predicted_cpu_5m"],
                    "baseline_memory_pct": baseline_block["predicted_memory_5m"],
                    "source": source,
                }
            )
        return result

    def evaluate_due(
        self,
        actuals_by_node: dict[str, dict[str, float | None]] | None = None,
        now: datetime | None = None,
    ) -> int:
        """Compare due forecasts against actual node CPU/memory and persist evaluations."""
        now = now or datetime.now(UTC)
        still_pending: list[dict[str, Any]] = []
        evaluated = 0

        if actuals_by_node is None:
            actuals_by_node = {}
            ok, _, body = request_json(
                "GET", settings.backend_url.rstrip("/") + "/api/v1/nodes", timeout=3.0
            )
            if ok and isinstance(body, dict):
                for n in body.get("nodes", []):
                    m = n.get("metrics") or {}
                    if m.get("cpu_pct") is not None:
                        actuals_by_node[n["name"]] = {
                            "cpu_pct": float(m["cpu_pct"]),
                            "memory_pct": (
                                float(m["memory_pct"]) if m.get("memory_pct") is not None else None
                            ),
                        }

        for item in self.pending_forecasts:
            if item["target_at"] > now:
                still_pending.append(item)
                continue
            actual = actuals_by_node.get(item["node_name"])
            if actual is None:
                # Retain briefly up to 10 minutes past target_at
                if (now - item["target_at"]).total_seconds() < 600:
                    still_pending.append(item)
                continue

            act_cpu = actual["cpu_pct"]
            if act_cpu is None:
                continue
            act_mem = actual.get("memory_pct")
            for model_name, pred_cpu, pred_mem in (
                (item["model_name"], item["predicted_cpu_pct"], item["predicted_memory_pct"]),
                ("baseline", item["baseline_cpu_pct"], item["baseline_memory_pct"]),
            ):
                post_internal(
                    "/internal/v1/forecast-evaluations",
                    {
                        "forecast_id": item.get("forecast_id"),
                        "node_name": item["node_name"],
                        "target_at": item["target_at"].isoformat(),
                        "evaluated_at": now.isoformat(),
                        "model_name": model_name,
                        "predicted_cpu_pct": round(pred_cpu, 2),
                        "actual_cpu_pct": round(act_cpu, 2),
                        "cpu_abs_error": round(abs(act_cpu - pred_cpu), 2),
                        "predicted_memory_pct": round(pred_mem, 2) if pred_mem is not None else None,
                        "actual_memory_pct": round(act_mem, 2) if act_mem is not None else None,
                        "memory_abs_error": (
                            round(abs(act_mem - pred_mem), 2)
                            if act_mem is not None and pred_mem is not None
                            else None
                        ),
                        "source": "real",
                    },
                )
            evaluated += 1

        self.pending_forecasts = still_pending
        return evaluated
