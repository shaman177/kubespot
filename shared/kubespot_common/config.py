"""Single-source settings loaded from environment / .env for all KubeSpot Python services."""

from __future__ import annotations

import logging
import os
import warnings
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None  # type: ignore[assignment]

ROOT = Path(__file__).resolve().parents[2]
if load_dotenv is not None:
    load_dotenv(ROOT / ".env")

_LOG = logging.getLogger("kubespot.config")


def _env(name: str, default: str, legacy_name: str | None = None) -> str:
    val = os.getenv(name)
    if val is not None and val != "":
        return val
    if legacy_name:
        legacy_val = os.getenv(legacy_name)
        if legacy_val is not None and legacy_val != "":
            msg = f"Deprecated env var {legacy_name} used; switch to {name}."
            warnings.warn(msg, DeprecationWarning, stacklevel=2)
            _LOG.warning(msg)
            return legacy_val
    return default


def _path(name: str, default: str, legacy_name: str | None = None) -> Path:
    raw = Path(_env(name, default, legacy_name))
    return raw if raw.is_absolute() else (ROOT / raw).resolve()


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _port(name: str, default: int, legacy_name: str | None = None) -> int:
    raw = _env(name, str(default), legacy_name=legacy_name).strip()
    if raw.startswith(("tcp://", "udp://")):
        return default
    return int(raw)


@dataclass(frozen=True)
class KubeSpotSettings:
    root: Path = field(default=ROOT)
    env: str = field(default_factory=lambda: _env("KUBESPOT_ENV", "development"))
    log_level: str = field(default_factory=lambda: _env("KUBESPOT_LOG_LEVEL", "INFO"))
    cluster_name: str = field(
        default_factory=lambda: _env("KUBESPOT_CLUSTER_NAME", "kubespot-cluster")
    )

    database_url: str = field(
        default_factory=lambda: _env(
            "KUBESPOT_DATABASE_URL",
            "postgresql+psycopg://kubespot:kubespot_dev_password@localhost:5432/kubespot",
        )
    )
    internal_token: str = field(
        default_factory=lambda: _env(
            "KUBESPOT_INTERNAL_TOKEN", "kubespot-internal-dev-token"
        )
    )

    backend_url: str = field(
        default_factory=lambda: _env("KUBESPOT_BACKEND_URL", "http://localhost:8080")
    )
    backend_port: int = field(
        default_factory=lambda: _port("KUBESPOT_BACKEND_PORT", 8080)
    )
    ml_service_url: str = field(
        default_factory=lambda: _env(
            "KUBESPOT_ML_SERVICE_URL",
            "http://localhost:8000",
            legacy_name="KUBESOPT_ML_SERVICE_URL",
        )
    )
    ml_port: int = field(default_factory=lambda: _port("KUBESPOT_ML_PORT", 8000))
    monitoring_url: str = field(
        default_factory=lambda: _env("KUBESPOT_MONITORING_URL", "http://localhost:8001")
    )
    monitoring_port: int = field(
        default_factory=lambda: _port("KUBESPOT_MONITORING_PORT", 8001)
    )
    rag_url: str = field(
        default_factory=lambda: _env("KUBESPOT_RAG_URL", "http://localhost:8002")
    )
    rag_port: int = field(default_factory=lambda: _port("KUBESPOT_RAG_PORT", 8002))
    safety_url: str = field(
        default_factory=lambda: _env("KUBESPOT_SAFETY_URL", "http://localhost:8003")
    )
    safety_port: int = field(
        default_factory=lambda: _port("KUBESPOT_SAFETY_PORT", 8003)
    )
    agent_url: str = field(
        default_factory=lambda: _env("KUBESPOT_AGENT_URL", "http://localhost:8004")
    )
    agent_port: int = field(
        default_factory=lambda: _port("KUBESPOT_AGENT_PORT", 8004)
    )
    lab_url: str = field(
        default_factory=lambda: _env(
            "KUBESPOT_LAB_URL",
            "http://localhost:8100",
            legacy_name="KUBESOPT_LAB_URL",
        )
    )
    lab_port: int = field(
        default_factory=lambda: _port(
            "KUBESPOT_LAB_PORT", 8100, legacy_name="KUBESOPT_LAB_PORT"
        )
    )

    prometheus_url: str = field(
        default_factory=lambda: _env(
            "KUBESPOT_PROMETHEUS_URL",
            "http://localhost:9090/api/v1/query",
            legacy_name="KUBESOPT_PROMETHEUS_URL",
        )
    )
    node_exporter_port: int = field(
        default_factory=lambda: _port(
            "KUBESPOT_NODE_EXPORTER_PORT",
            9100,
            legacy_name="KUBESOPT_NODE_EXPORTER_PORT",
        )
    )
    prometheus_instance_template: str = field(
        default_factory=lambda: _env(
            "KUBESPOT_PROMETHEUS_INSTANCE_TEMPLATE", "{ip}:{port}"
        )
    )
    monitoring_poll_seconds: float = field(
        default_factory=lambda: float(_env("KUBESPOT_MONITORING_POLL_SECONDS", "15"))
    )
    http_timeout: float = field(
        default_factory=lambda: float(
            _env("KUBESPOT_HTTP_TIMEOUT", "5.0", legacy_name="KUBESOPT_HTTP_TIMEOUT")
        )
    )
    http_retries: int = field(
        default_factory=lambda: int(_env("KUBESPOT_HTTP_RETRIES", "2"))
    )

    model_path: Path = field(
        default_factory=lambda: _path(
            "KUBESPOT_MODEL_PATH",
            "kubesopt_model.joblib",
            legacy_name="KUBESOPT_MODEL_PATH",
        )
    )
    model_meta_path: Path = field(
        default_factory=lambda: _path(
            "KUBESPOT_MODEL_META_PATH",
            "model_meta.json",
            legacy_name="KUBESOPT_MODEL_META_PATH",
        )
    )
    mem_model_path: Path = field(
        default_factory=lambda: _path("KUBESPOT_MEM_MODEL_PATH", "kubespot_mem_model.joblib")
    )
    forecast_horizon_seconds: int = field(
        default_factory=lambda: int(_env("KUBESPOT_FORECAST_HORIZON_SECONDS", "300"))
    )
    min_history_samples: int = field(
        default_factory=lambda: int(_env("KUBESPOT_MIN_HISTORY_SAMPLES", "6"))
    )
    min_retrain_samples: int = field(
        default_factory=lambda: int(_env("KUBESPOT_MIN_RETRAIN_SAMPLES", "40"))
    )
    model_select_min_pairs: int = field(
        default_factory=lambda: int(_env("KUBESPOT_MODEL_SELECT_MIN_PAIRS", "20"))
    )
    model_select_hysteresis: float = field(
        default_factory=lambda: float(_env("KUBESPOT_MODEL_SELECT_HYSTERESIS", "0.25"))
    )
    model_select_cooldown_seconds: float = field(
        default_factory=lambda: float(_env("KUBESPOT_MODEL_SELECT_COOLDOWN_SECONDS", "180.0"))
    )

    scheduler_name: str = field(
        default_factory=lambda: _env(
            "KUBESPOT_SCHEDULER_NAME",
            "kubespot-scheduler",
            legacy_name="KUBESOPT_SCHEDULER_NAME",
        )
    )
    controller_port: int = field(
        default_factory=lambda: _port("KUBESPOT_CONTROLLER_PORT", 8090)
    )
    controller_url: str = field(
        default_factory=lambda: _env("KUBESPOT_CONTROLLER_URL", "http://localhost:8090")
    )
    weight_priority: float = field(
        default_factory=lambda: float(_env("KUBESPOT_WEIGHT_PRIORITY", "0.30"))
    )
    weight_deadline: float = field(
        default_factory=lambda: float(_env("KUBESPOT_WEIGHT_DEADLINE", "0.20"))
    )
    weight_fairness: float = field(
        default_factory=lambda: float(_env("KUBESPOT_WEIGHT_FAIRNESS", "0.15"))
    )
    weight_efficiency: float = field(
        default_factory=lambda: float(_env("KUBESPOT_WEIGHT_EFFICIENCY", "0.25"))
    )
    weight_interruption: float = field(
        default_factory=lambda: float(_env("KUBESPOT_WEIGHT_INTERRUPTION", "0.10"))
    )
    reclaim_poll_seconds: float = field(
        default_factory=lambda: float(_env("KUBESPOT_RECLAIM_POLL_SECONDS", "5.0"))
    )
    reclaim_verify_timeout_seconds: float = field(
        default_factory=lambda: float(_env("KUBESPOT_RECLAIM_VERIFY_TIMEOUT_SECONDS", "45.0"))
    )
    cluster_context: str = field(
        default_factory=lambda: _env("KUBESPOT_CLUSTER_CONTEXT", "kind-kubespot-cluster")
    )
    safety_rules_path: Path = field(
        default_factory=lambda: _path("KUBESPOT_SAFETY_RULES_PATH", "safety/rules.yaml")
    )
    policies_dir: Path = field(
        default_factory=lambda: _path("KUBESPOT_POLICIES_DIR", "policies")
    )
    vector_store: str = field(
        default_factory=lambda: _env("KUBESPOT_VECTOR_STORE", "pgvector")
    )
    rag_max_distance: float = field(
        default_factory=lambda: float(
            _env(
                "KUBESPOT_RAG_MAX_DISTANCE",
                "0.835",
                legacy_name="KUBESOPT_RAG_MAX_DISTANCE",
            )
        )
    )
    ollama_url: str = field(
        default_factory=lambda: _env(
            "KUBESPOT_OLLAMA_URL",
            "http://localhost:11434",
            legacy_name="KUBESOPT_OLLAMA_URL",
        )
    )
    ollama_model: str = field(
        default_factory=lambda: _env(
            "KUBESPOT_OLLAMA_MODEL",
            "qwen3:8b",
            legacy_name="KUBESOPT_OLLAMA_MODEL",
        )
    )
    gemini_model: str = field(
        default_factory=lambda: _env(
            "KUBESPOT_GEMINI_MODEL",
            "gemini-2.5-flash",
            legacy_name="KUBESOPT_GEMINI_MODEL",
        )
    )
    dry_run: bool = field(default_factory=lambda: _bool("KUBESPOT_DRY_RUN", False))


settings = KubeSpotSettings()
