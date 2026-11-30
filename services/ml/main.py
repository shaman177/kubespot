"""KubeSpot ML Forecasting Service (:8000) FastAPI app."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pandas as pd
from fastapi import FastAPI
from pydantic import BaseModel, Field

from kubespot_common.config import settings
from kubespot_common.http import request_json
from kubespot_common.observability import configure_logging, install_service_basics
from services.ml.forecaster import ForecastEngine, train_models

LOG = configure_logging("ml", settings.log_level)
engine = ForecastEngine()


class PredictRequest(BaseModel):
    node_name: str = Field(min_length=1)
    cpu_now: float = Field(ge=0.0, le=100.0)
    cpu_1m_ago: float = Field(ge=0.0, le=100.0)
    cpu_5m_avg: float = Field(ge=0.0, le=100.0)
    ram_avail_mb: float = Field(ge=0.0)
    pod_count: int = Field(ge=0)
    memory_now_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    memory_5m_avg_pct: float | None = Field(default=None, ge=0.0, le=100.0)
    allocatable_cpu_cores: float | None = Field(default=None, gt=0.0)
    allocatable_memory_mb: float | None = Field(default=None, gt=0.0)
    history_count: int | None = Field(default=None, ge=0)
    correlation_id: str | None = None
    record: bool = False


class TrainRequest(BaseModel):
    use_synthetic_bootstrap: bool = True


async def _evaluation_loop() -> None:
    while True:
        try:
            await asyncio.to_thread(engine.evaluate_due)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("Forecast evaluation loop failed: %s", exc)
        await asyncio.sleep(15.0)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    if not settings.model_path.exists() or not settings.mem_model_path.exists():
        LOG.info("Bootstrapping CPU+Memory forecasting models with synthetic dataset.")
        train_models()
    engine.ensure_loaded()
    task = asyncio.create_task(_evaluation_loop())
    try:
        yield
    finally:
        task.cancel()


def create_app(*, enable_loop: bool = True) -> FastAPI:
    app = FastAPI(
        title="KubeSpot ML Forecasting Service",
        version="2.0.0",
        lifespan=lifespan if enable_loop else None,
    )
    install_service_basics(
        app,
        service_name="ml",
        version="2.0.0",
        readiness_check=lambda: (
            settings.model_path.exists(),
            {"model_path": str(settings.model_path), "mem_model_exists": settings.mem_model_path.exists()},
        ),
    )

    @app.post("/predict")
    def predict(payload: PredictRequest) -> dict[str, Any]:
        return engine.predict(payload.model_dump(), record=payload.record)

    @app.get("/models")
    def models() -> dict[str, Any]:
        meta = engine.meta()
        return {
            "active_models": ["xgboost", "baseline"],
            "horizon_seconds": settings.forecast_horizon_seconds,
            "min_history_samples": settings.min_history_samples,
            **meta,
        }

    @app.post("/train")
    def train(req: TrainRequest) -> dict[str, Any]:
        frame = None
        source = "synthetic"
        if not req.use_synthetic_bootstrap:
            ok, _, body = request_json(
                "GET",
                settings.backend_url.rstrip("/") + "/api/v1/forecasts?limit=1000",
                timeout=5.0,
            )
            actuals = body.get("actuals", []) if ok and isinstance(body, dict) else []
            rows = []
            for idx in range(len(actuals) - 1):
                cur = actuals[idx]
                nxt = actuals[idx + 1]
                if cur.get("cpu_pct") is None or nxt.get("cpu_pct") is None:
                    continue
                cpu_now = float(cur["cpu_pct"])
                cpu_1m = float(cur.get("cpu_1m_ago_pct") or cpu_now)
                cpu_5m = float(cur.get("cpu_5m_avg_pct") or cpu_now)
                mem_now = float(cur.get("memory_pct") or 30.0)
                rows.append(
                    {
                        "cpu_now": cpu_now,
                        "cpu_1m_ago": cpu_1m,
                        "cpu_5m_avg": cpu_5m,
                        "cpu_slope": cpu_now - cpu_1m,
                        "ram_avail_mb": float(cur.get("ram_avail_mb") or 4096.0),
                        "pod_count": float(cur.get("pod_count") or 1),
                        "memory_now_pct": mem_now,
                        "memory_5m_avg_pct": mem_now,
                        "future_cpu_5m": float(nxt["cpu_pct"]),
                        "future_memory_5m": float(nxt.get("memory_pct") or mem_now),
                    }
                )
            if len(rows) >= 30:
                frame = pd.DataFrame(rows)
                source = "real"
        meta = train_models(frame, source=source)
        engine.reload()
        return {"status": "trained", "meta": meta}

    @app.get("/evaluation")
    def evaluation() -> dict[str, Any]:
        meta = engine.meta()
        ok, _, body = request_json(
            "GET", settings.backend_url.rstrip("/") + "/api/v1/evaluation", timeout=3.0
        )
        live = body if ok and isinstance(body, dict) else {"summary": {}, "models": {}, "checks": []}
        return {
            "held_out": meta.get("held_out", {}),
            "dataset": meta.get("dataset", "synthetic"),
            "live": live,
        }

    @app.post("/evaluate")
    def evaluate_now() -> dict[str, Any]:
        count = engine.evaluate_due()
        return {"evaluated": count, "pending": len(engine.pending_forecasts)}

    return app


app = create_app()
