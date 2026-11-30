"""KubeSpot Policy and Safety Engine (:8003) FastAPI app."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel, Field

from kubespot_common.config import settings
from kubespot_common.http import post_internal
from kubespot_common.observability import configure_logging, install_service_basics
from services.safety.engine import SafetyEngine

LOG = configure_logging("safety", settings.log_level)
engine = SafetyEngine()


class ValidateRequest(BaseModel):
    action_id: str | None = None
    correlation_id: str | None = None
    action_type: str = Field(min_length=1)
    source: str = "unknown"
    workload: dict[str, Any] = Field(default_factory=dict)
    target_node: str | None = None
    requested_resources: dict[str, Any] = Field(default_factory=dict)
    victims: list[dict[str, Any]] = Field(default_factory=list)
    context: dict[str, Any] = Field(default_factory=dict)


def create_app() -> FastAPI:
    app = FastAPI(title="KubeSpot Policy & Safety Engine", version="1.0.0")
    install_service_basics(
        app,
        service_name="safety",
        readiness_check=lambda: (
            bool(engine.rules),
            {"rules_version": engine.rules.get("version"), "recent_evictions": engine.recent_evictions()},
        ),
    )

    @app.post("/validate")
    def validate_action(payload: ValidateRequest) -> dict[str, Any]:
        cid = payload.correlation_id or str(uuid.uuid4())
        action_id = payload.action_id or f"act-{uuid.uuid4().hex[:10]}"
        result = engine.validate(payload.model_dump())

        # Best-effort audit record to Backend (never blocks deterministic decision)
        try:
            post_internal(
                "/internal/v1/audit",
                {
                    "correlation_id": cid,
                    "actor": "safety-engine",
                    "event_type": f"safety.{payload.action_type}.{result['verdict']}",
                    "entity_type": "action",
                    "entity_id": action_id,
                    "severity": "ok" if result["verdict"] == "approved" else "warn",
                    "message": result["message"],
                    "details": {
                        "source": payload.source,
                        "target_node": payload.target_node,
                        "reason_code": result["reason_code"],
                    },
                },
                timeout=1.5,
            )
        except Exception as exc:  # noqa: BLE001
            LOG.debug("Audit forward skipped: %s", exc)

        return {"action_id": action_id, "correlation_id": cid, **result}

    @app.get("/rules")
    def get_rules() -> dict[str, Any]:
        return engine.rules

    return app


app = create_app()
