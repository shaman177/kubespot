"""KubeSpot Google ADK Agent Service (:8004) FastAPI app."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, Field

from kubespot_common.config import settings
from kubespot_common.observability import configure_logging, install_service_basics
from services.agent.adk_runner import answer_question, build_adk_agent
from services.agent.tools import ALLOWED_TOOLS

LOG = configure_logging("agent", settings.log_level)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    decision_id: str | None = None
    backend: str | None = None


def create_app() -> FastAPI:
    app = FastAPI(title="KubeSpot Google ADK Policy Assistant", version="1.0.0")
    install_service_basics(
        app,
        service_name="agent",
        readiness_check=lambda: (
            len(ALLOWED_TOOLS) == 4,
            {"tools": [t.__name__ for t in ALLOWED_TOOLS]},
        ),
    )

    @app.get("/tools")
    def list_tools() -> dict[str, Any]:
        agent = build_adk_agent()
        return {
            "agent_name": agent.name,
            "model": settings.gemini_model,
            "tools": [t.__name__ for t in ALLOWED_TOOLS],
        }

    @app.post("/ask")
    async def ask(req: AskRequest) -> dict[str, Any]:
        return await answer_question(req.question, decision_id=req.decision_id, backend=req.backend)

    return app


app = create_app()
