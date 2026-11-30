"""KubeSpot RAG Policy Engine (:8002) FastAPI app."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, Field

from kubespot_common.config import settings
from kubespot_common.observability import configure_logging, install_service_basics
from services.rag.engine import RagPolicyEngine

LOG = configure_logging("rag", settings.log_level)
rag = RagPolicyEngine()


class RetrieveRequest(BaseModel):
    query: str = Field(min_length=1)
    top_k: int = Field(default=4, ge=1, le=20)


class AnswerRequest(BaseModel):
    question: str = Field(min_length=1)
    top_k: int = Field(default=4, ge=1, le=20)
    backend: str | None = None


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    try:
        res = rag.reindex()
        LOG.info("Initial policy reindex complete: %s", res)
    except Exception as exc:  # noqa: BLE001
        LOG.warning("Initial policy reindex deferred: %s", exc)
    yield


def create_app(*, auto_reindex: bool = True) -> FastAPI:
    app = FastAPI(
        title="KubeSpot RAG Policy Engine",
        version="2.0.0",
        lifespan=lifespan if auto_reindex else None,
    )
    install_service_basics(
        app,
        service_name="rag",
        version="2.0.0",
        readiness_check=lambda: (
            settings.policies_dir.exists(),
            {"policies_dir": str(settings.policies_dir), "vector_store": settings.vector_store},
        ),
    )

    @app.post("/retrieve")
    def retrieve(req: RetrieveRequest) -> dict[str, Any]:
        return rag.retrieve(req.query, top_k=req.top_k)

    @app.post("/answer")
    def answer(req: AnswerRequest) -> dict[str, Any]:
        return rag.answer(req.question, top_k=req.top_k, backend=req.backend)

    @app.post("/reindex")
    def reindex() -> dict[str, Any]:
        return rag.reindex()

    return app


app = create_app()
