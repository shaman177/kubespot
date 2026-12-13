"""Central configuration for KubeSopt.

Every runtime path and endpoint can be overridden with a KUBESOPT_* environment
variable. Relative paths are resolved against the repository root so the project
is portable and does not depend on a Windows drive letter.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:  # python-dotenv is optional at runtime; env vars still work without it.
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - exercised only in minimal installs
    load_dotenv = None  # type: ignore[assignment]

ROOT = Path(__file__).resolve().parents[2]
if load_dotenv is not None:
    load_dotenv(ROOT / ".env")


def _env(name: str, default: str) -> str:
    value = os.getenv(name)
    return value if value not in (None, "") else default


def _path(name: str, default: str) -> Path:
    raw = Path(_env(name, default))
    return raw if raw.is_absolute() else (ROOT / raw).resolve()


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    root: Path = field(default=ROOT)
    prometheus_url: str = field(
        default_factory=lambda: _env(
            "KUBESOPT_PROMETHEUS_URL", "http://localhost:9090/api/v1/query"
        )
    )
    ml_service_url: str = field(
        default_factory=lambda: _env(
            "KUBESOPT_ML_SERVICE_URL", "http://localhost:8000/predict"
        )
    )
    node_exporter_port: int = field(
        default_factory=lambda: int(_env("KUBESOPT_NODE_EXPORTER_PORT", "9100"))
    )
    scheduler_name: str = field(
        default_factory=lambda: _env("KUBESOPT_SCHEDULER_NAME", "kubesopt-scheduler")
    )
    log_file: Path = field(
        default_factory=lambda: _path("KUBESOPT_LOG_FILE", "scheduling_logs.jsonl")
    )
    model_path: Path = field(
        default_factory=lambda: _path("KUBESOPT_MODEL_PATH", "kubesopt_model.joblib")
    )
    model_meta_path: Path = field(
        default_factory=lambda: _path("KUBESOPT_MODEL_META_PATH", "model_meta.json")
    )
    chroma_dir: Path = field(
        default_factory=lambda: _path("KUBESOPT_CHROMA_DIR", "chroma_db")
    )
    rag_collection: str = field(
        default_factory=lambda: _env("KUBESOPT_RAG_COLLECTION", "kubesopt_knowledge")
    )
    rag_max_distance: float = field(
        default_factory=lambda: float(_env("KUBESOPT_RAG_MAX_DISTANCE", "0.72"))
    )
    knowledge_dir: Path = field(
        default_factory=lambda: _path("KUBESOPT_KNOWLEDGE_DIR", "docs/knowledge")
    )
    ollama_url: str = field(
        default_factory=lambda: _env("KUBESOPT_OLLAMA_URL", "http://localhost:11434")
    )
    ollama_model: str = field(
        default_factory=lambda: _env("KUBESOPT_OLLAMA_MODEL", "qwen3:8b")
    )
    gemini_model: str = field(
        default_factory=lambda: _env("KUBESOPT_GEMINI_MODEL", "gemini-2.5-flash")
    )
    http_timeout: float = field(
        default_factory=lambda: float(_env("KUBESOPT_HTTP_TIMEOUT", "10"))
    )
    lab_state_path: Path = field(
        default_factory=lambda: _path("KUBESOPT_LAB_STATE", "lab_state.json")
    )
    lab_url: str = field(
        default_factory=lambda: _env("KUBESOPT_LAB_URL", "http://localhost:8100")
    )
    lab_port: int = field(
        default_factory=lambda: int(_env("KUBESOPT_LAB_PORT", "8100"))
    )
    dry_run: bool = field(default_factory=lambda: _bool("KUBESOPT_DRY_RUN", False))

    @property
    def index_state_path(self) -> Path:
        return self.chroma_dir / "index_state.json"

    @property
    def prediction_checks_path(self) -> Path:
        return self.root / "prediction_checks.jsonl"


settings = Settings()
