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


def _parse_ts(raw: Any) -> datetime | None:
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=UTC)
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None


def build_real_training_frame(
    actuals: list[dict[str, Any]],
    *,
    horizon_seconds: int = 300,
    tolerance_seconds: int = 90,
) -> pd.DataFrame:
    """Pair real chronological telemetry samples per node into leak-free horizon targets."""
    by_node: dict[str, list[tuple[datetime, dict[str, Any]]]] = {}
    for row in actuals:
        if row.get("cpu_pct") is None:
            continue
        node = str(row.get("node_name") or "").strip()
        ts = _parse_ts(row.get("ts"))
        if not node or ts is None:
            continue
        by_node.setdefault(node, []).append((ts, row))

    aligned_rows: list[dict[str, Any]] = []
    for _node, series in by_node.items():
        series.sort(key=lambda item: item[0])
        for i, (t_cur, cur) in enumerate(series):
            target_ts = t_cur + timedelta(seconds=horizon_seconds)
            best_future: dict[str, Any] | None = None
            best_diff = float(tolerance_seconds) + 1.0
            for j in range(i + 1, len(series)):
                t_fut, fut = series[j]
                delta = (t_fut - target_ts).total_seconds()
                if delta > tolerance_seconds:
                    break
                if abs(delta) <= tolerance_seconds and abs(delta) < best_diff:
                    best_diff = abs(delta)
                    best_future = fut
            if best_future is None:
                continue

            cpu_now = float(cur["cpu_pct"])
            # Look back ~60s on real series if cpu_1m_ago_pct missing
            cpu_1m = cur.get("cpu_1m_ago_pct")
            if cpu_1m is None:
                for k in range(i - 1, -1, -1):
                    dt_back = (t_cur - series[k][0]).total_seconds()
                    if 30.0 <= dt_back <= 120.0:
                        cpu_1m = series[k][1].get("cpu_pct")
                        break
            cpu_1m_val = float(cpu_1m if cpu_1m is not None else cpu_now)
            raw_5m = cur.get("cpu_5m_avg_pct")
            cpu_5m_val = float(raw_5m) if raw_5m is not None else cpu_now
            raw_ram = cur.get("ram_avail_mb")
            ram_avail = float(raw_ram) if raw_ram is not None else 4096.0
            raw_pods = cur.get("pod_count")
            pod_count = int(raw_pods) if raw_pods is not None else 1
            raw_mem = cur.get("memory_pct")
            mem_now = float(raw_mem) if raw_mem is not None else 30.0
            raw_mem_5m = cur.get("memory_5m_avg_pct")
            mem_5m = float(raw_mem_5m) if raw_mem_5m is not None else mem_now
            raw_fut_mem = best_future.get("memory_pct")
            fut_mem = float(raw_fut_mem) if raw_fut_mem is not None else mem_now

            feat = build_features(
                cpu_now=cpu_now,
                cpu_1m_ago=cpu_1m_val,
                cpu_5m_avg=cpu_5m_val,
                ram_avail_mb=ram_avail,
                pod_count=pod_count,
            )
            aligned_rows.append(
                {
                    "ts": t_cur.isoformat(),
                    "cpu_now": feat[0],
                    "cpu_1m_ago": feat[1],
                    "cpu_5m_avg": feat[2],
                    "cpu_slope": feat[3],
                    "ram_avail_mb": feat[4],
                    "pod_count": feat[5],
                    "memory_now_pct": mem_now,
                    "memory_5m_avg_pct": mem_5m,
                    "future_cpu_5m": float(best_future["cpu_pct"]),
                    "future_memory_5m": fut_mem,
                }
            )

    if not aligned_rows:
        return pd.DataFrame(
            columns=["ts", *FEATURE_NAMES, "memory_now_pct", "memory_5m_avg_pct", "future_cpu_5m", "future_memory_5m"]
        )
    frame = pd.DataFrame(aligned_rows)
    frame = frame.sort_values("ts").reset_index(drop=True)
    return frame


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
    chronological: bool | None = None,
) -> dict[str, Any]:
    """Train CPU and memory XGBoost models and compute baseline vs XGBoost metrics."""
    if frame is None:
        frame = generate_synthetic_multimetric()
        source = "synthetic"

    use_chrono = (source != "synthetic") if chronological is None else chronological
    if use_chrono and "ts" in frame.columns:
        frame = frame.sort_values("ts").reset_index(drop=True)

    x_cpu = frame[FEATURE_NAMES]
    y_cpu = frame["future_cpu_5m"]
    x_mem = frame[list(MEM_FEATURES)]
    y_mem = frame["future_memory_5m"]

    if use_chrono:
        n = len(frame)
        train_end = max(1, int(n * 0.70))
        val_end = max(train_end + 1, int(n * 0.85))
        if val_end >= n:
            train_end = max(1, int(n * 0.80))
            val_end = train_end
        xc_train, yc_train = x_cpu.iloc[:train_end], y_cpu.iloc[:train_end]
        xc_val, yc_val = x_cpu.iloc[train_end:val_end], y_cpu.iloc[train_end:val_end]
        xc_test, yc_test = x_cpu.iloc[val_end:], y_cpu.iloc[val_end:]
        xm_train, ym_train = x_mem.iloc[:train_end], y_mem.iloc[:train_end]
        xm_test, ym_test = x_mem.iloc[val_end:], y_mem.iloc[val_end:]
    else:
        xc_train, xc_test, yc_train, yc_test = train_test_split(
            x_cpu, y_cpu, test_size=0.2, random_state=42
        )
        xc_val, yc_val = xc_test, yc_test
        xm_train, xm_test, ym_train, ym_test = train_test_split(
            x_mem, y_mem, test_size=0.2, random_state=42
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
    val_metrics = _eval_metrics(yc_val.to_numpy(), cpu_model.predict(xc_val)) if len(xc_val) > 0 else cpu_xgb_metrics

    model_ver = f"xgboost-real-{datetime.now(UTC).strftime('%Y%m%d%H%M')}" if source == "real" else "xgboost-v2"
    meta = {
        "model_version": model_ver,
        "trained_at": datetime.now(UTC).isoformat(),
        "dataset": source,
        "source": source,
        "split_strategy": "chronological_70_15_15" if use_chrono else "random_80_20",
        "rows": int(len(frame)),
        "train_rows": int(len(xc_train)),
        "val_rows": int(len(xc_val)),
        "eval_sample_count": int(len(xc_test)),
        "features": list(FEATURE_NAMES),
        "memory_features": list(MEM_FEATURES),
        "target": "future_cpu_5m,future_memory_5m",
        "rmse_cpu_percent": cpu_xgb_metrics["rmse"],
        "r2": cpu_xgb_metrics["r2"],
        "validation_cpu": val_metrics,
        "held_out": {
            "cpu": {"xgboost": cpu_xgb_metrics, "baseline": cpu_base_metrics},
            "memory": {"xgboost": mem_xgb_metrics, "baseline": mem_base_metrics},
        },
    }
    mt_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


class ForecastEngine:
    """Manages loaded CPU/memory models, adaptive selection, fallback, and accuracy evaluation."""

    def __init__(self) -> None:
        self._cpu_model: Any = None
        self._mem_model: Any = None
        self._meta: dict[str, Any] = {}
        self.pending_forecasts: list[dict[str, Any]] = []
        self.active_model: str = "xgboost"
        self.selection_reason: str = "bootstrap default (insufficient comparable checks)"
        self.comparable_pairs: int = 0
        self.recent_xgb_cpu_mae: float | None = None
        self.recent_baseline_cpu_mae: float | None = None
        self._last_switch_at: datetime | None = None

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
        xgb_cpu = base_cpu
        xgb_mem = base_mem
        if not models_missing:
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
            xgb_cpu = clamp_cpu(float(self._cpu_model.predict(cpu_row)[0]))
            if self._mem_model is not None:
                mem_row = np.array([[mem_now_pct, mem_5m_avg_pct, cpu_now, float(pod_count)]])
                xgb_mem = clamp_cpu(float(self._mem_model.predict(mem_row)[0]))

        if insufficient_history or models_missing:
            pred_cpu = base_cpu
            pred_mem = base_mem
            model_used = "fallback"
            model_version = "fallback-insufficient-history" if insufficient_history else "fallback-no-model"
            source = "fallback"
        elif self.active_model == "baseline":
            pred_cpu = base_cpu
            pred_mem = base_mem
            model_used = "baseline"
            model_version = "baseline-damped-ma"
            source = "real"
        else:
            pred_cpu = xgb_cpu
            pred_mem = xgb_mem
            model_used = "xgboost"
            model_version = str(self._meta.get("model_version", "xgboost-v2"))
            source = str(self._meta.get("source") or self._meta.get("dataset") or "synthetic")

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
                    "xgb_available": not models_missing,
                    "xgb_cpu_pct": round(xgb_cpu, 2),
                    "xgb_memory_pct": round(xgb_mem, 2),
                    "predicted_cpu_pct": result["predicted_cpu_5m"],
                    "predicted_memory_pct": result["predicted_memory_5m"],
                    "baseline_cpu_pct": baseline_block["predicted_cpu_5m"],
                    "baseline_memory_pct": baseline_block["predicted_memory_5m"],
                    "source": source,
                }
            )
        return result

    def selection_status(self) -> dict[str, Any]:
        return {
            "active_model": self.active_model,
            "selection_reason": self.selection_reason,
            "comparable_pairs": self.comparable_pairs,
            "recent_xgb_cpu_mae": self.recent_xgb_cpu_mae,
            "recent_baseline_cpu_mae": self.recent_baseline_cpu_mae,
            "min_pairs": settings.model_select_min_pairs,
            "hysteresis_mae_pct": settings.model_select_hysteresis,
        }

    def update_model_selection(
        self,
        checks: list[dict[str, Any]],
        *,
        now: datetime | None = None,
        min_pairs: int | None = None,
        hysteresis: float | None = None,
        cooldown_seconds: float | None = None,
    ) -> dict[str, Any]:
        """Select between xgboost and baseline using paired recent checks with hysteresis + cooldown."""
        now_dt = now or datetime.now(UTC)
        req_pairs = min_pairs if min_pairs is not None else settings.model_select_min_pairs
        margin = hysteresis if hysteresis is not None else settings.model_select_hysteresis
        cooldown = (
            cooldown_seconds
            if cooldown_seconds is not None
            else settings.model_select_cooldown_seconds
        )

        # Pair checks by (node_name, target_at) so both models are judged on identical windows
        paired: dict[tuple[str, str], dict[str, float]] = {}
        for row in checks:
            if row.get("cpu_abs_error") is None:
                continue
            m = str(row.get("model_name") or "")
            if m not in ("xgboost", "baseline"):
                continue
            key = (str(row.get("node_name") or ""), str(row.get("target_at") or ""))
            paired.setdefault(key, {})[m] = float(row["cpu_abs_error"])

        xgb_errs: list[float] = []
        base_errs: list[float] = []
        for entry in paired.values():
            if "xgboost" in entry and "baseline" in entry:
                xgb_errs.append(entry["xgboost"])
                base_errs.append(entry["baseline"])

        self.comparable_pairs = len(xgb_errs)
        if self.comparable_pairs < req_pairs:
            self.recent_xgb_cpu_mae = (
                round(sum(xgb_errs) / len(xgb_errs), 3) if xgb_errs else None
            )
            self.recent_baseline_cpu_mae = (
                round(sum(base_errs) / len(base_errs), 3) if base_errs else None
            )
            self.selection_reason = (
                f"keeping {self.active_model}: {self.comparable_pairs}/{req_pairs} comparable pairs"
            )
            return self.selection_status()

        xgb_mae = round(sum(xgb_errs) / len(xgb_errs), 3)
        base_mae = round(sum(base_errs) / len(base_errs), 3)
        self.recent_xgb_cpu_mae = xgb_mae
        self.recent_baseline_cpu_mae = base_mae

        in_cooldown = (
            self._last_switch_at is not None
            and (now_dt - self._last_switch_at).total_seconds() < cooldown
        )
        if self.active_model == "xgboost" and (base_mae + margin) < xgb_mae:
            if in_cooldown:
                self.selection_reason = (
                    f"baseline ahead ({base_mae}% vs {xgb_mae}%) but cooldown active"
                )
            else:
                self.active_model = "baseline"
                self._last_switch_at = now_dt
                self.selection_reason = (
                    f"switched to baseline: MAE {base_mae}% beats xgboost {xgb_mae}% by > {margin}%"
                )
        elif self.active_model == "baseline" and (xgb_mae + margin) < base_mae:
            if in_cooldown:
                self.selection_reason = (
                    f"xgboost ahead ({xgb_mae}% vs {base_mae}%) but cooldown active"
                )
            else:
                self.active_model = "xgboost"
                self._last_switch_at = now_dt
                self.selection_reason = (
                    f"switched to xgboost: MAE {xgb_mae}% beats baseline {base_mae}% by > {margin}%"
                )
        else:
            self.selection_reason = (
                f"keeping {self.active_model}: xgboost MAE {xgb_mae}% vs baseline MAE {base_mae}% (margin {margin}%)"
            )
        return self.selection_status()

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
            pairs: list[tuple[str, float, float | None]] = []
            if item.get("xgb_available", True) and item["model_name"] != "fallback":
                pairs.append(
                    (
                        "xgboost",
                        float(item.get("xgb_cpu_pct", item["predicted_cpu_pct"])),
                        item.get("xgb_memory_pct", item["predicted_memory_pct"]),
                    )
                )
            elif item["model_name"] == "fallback":
                pairs.append(("fallback", item["predicted_cpu_pct"], item["predicted_memory_pct"]))
            pairs.append(("baseline", item["baseline_cpu_pct"], item["baseline_memory_pct"]))

            for model_name, pred_cpu, pred_mem in pairs:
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
