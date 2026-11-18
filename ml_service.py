"""FastAPI inference service: predict 5-minute CPU load and score a node."""

from __future__ import annotations

import json

import joblib
import numpy as np
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from config import settings
from scoring import FEATURE_NAMES, build_features, clamp_cpu, suitability_score

app = FastAPI(title="KubeSopt ML Load Prediction Service", version="1.0.0")

_model = None


def get_model():
    global _model
    if _model is None:
        if not settings.model_path.exists():
            raise HTTPException(
                status_code=503,
                detail=f"Model not found at {settings.model_path}. Run train-model.py first.",
            )
        _model = joblib.load(settings.model_path)
    return _model


def get_model_meta() -> dict:
    if not settings.model_meta_path.exists():
        return {"model_version": "unknown", "features": FEATURE_NAMES}
    try:
        return json.loads(settings.model_meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"model_version": "unknown", "features": FEATURE_NAMES}


class NodeMetrics(BaseModel):
    node_name: str = Field(min_length=1)
    cpu_now: float = Field(ge=0.0, le=100.0)
    cpu_1m_ago: float = Field(ge=0.0, le=100.0)
    cpu_5m_avg: float = Field(ge=0.0, le=100.0)
    ram_avail_mb: float = Field(ge=0.0)
    pod_count: int = Field(ge=0)


@app.get("/health")
def health() -> dict:
    meta = get_model_meta()
    return {
        "status": "healthy" if settings.model_path.exists() else "degraded",
        "model": meta.get("model_version", "unknown"),
        "model_path": str(settings.model_path),
        "features": meta.get("features", FEATURE_NAMES),
        "dataset": meta.get("dataset", "unknown"),
        "r2": meta.get("r2"),
    }


@app.post("/predict")
def predict_node_score(metrics: NodeMetrics) -> dict:
    model = get_model()
    features = np.array(
        [
            build_features(
                cpu_now=metrics.cpu_now,
                cpu_1m_ago=metrics.cpu_1m_ago,
                cpu_5m_avg=metrics.cpu_5m_avg,
                ram_avail_mb=metrics.ram_avail_mb,
                pod_count=metrics.pod_count,
            )
        ]
    )

    predicted = clamp_cpu(float(model.predict(features)[0]))
    score = suitability_score(predicted, metrics.ram_avail_mb, metrics.pod_count)
    meta = get_model_meta()

    return {
        "node_name": metrics.node_name,
        "model_version": meta.get("model_version", "unknown"),
        "cpu_now": round(metrics.cpu_now, 2),
        "cpu_slope": round(metrics.cpu_now - metrics.cpu_1m_ago, 2),
        "predicted_cpu_5m": round(predicted, 2),
        "ram_avail_mb": round(metrics.ram_avail_mb, 1),
        "pod_count": metrics.pod_count,
        "suitability_score": round(score, 2),
    }
