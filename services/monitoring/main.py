"""KubeSpot Monitoring Service (:8001) FastAPI app."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI

from kubespot_common.config import settings
from kubespot_common.observability import configure_logging, install_service_basics
from services.monitoring.collector import ClusterCollector

LOG = configure_logging("monitoring", settings.log_level)
collector = ClusterCollector()


async def _poll_loop() -> None:
    while True:
        try:
            await asyncio.to_thread(collector.collect_once, push_to_backend=True)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("Monitoring poll failed: %s", exc)
        await asyncio.sleep(max(2.0, settings.monitoring_poll_seconds))


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    task = asyncio.create_task(_poll_loop())
    try:
        yield
    finally:
        task.cancel()


def create_app(*, enable_loop: bool = True) -> FastAPI:
    app = FastAPI(
        title="KubeSpot Monitoring Service",
        version="1.0.0",
        lifespan=lifespan if enable_loop else None,
    )
    install_service_basics(
        app,
        service_name="monitoring",
        readiness_check=lambda: (
            True,
            {"k8s_available": collector.k8s_available, "last_error": collector.last_error},
        ),
    )

    @app.get("/metrics/nodes")
    def get_node_metrics() -> dict[str, Any]:
        return {"nodes": collector.last_metrics, "error": collector.last_error}

    @app.get("/metrics/pods")
    def get_pod_metrics() -> dict[str, Any]:
        return {"pods": collector.last_pods, "error": collector.last_error}

    @app.get("/events")
    def get_events() -> dict[str, Any]:
        return {"events": collector.last_events, "error": collector.last_error}

    @app.post("/poll")
    def trigger_poll() -> dict[str, Any]:
        return collector.collect_once(push_to_backend=True)

    return app


app = create_app()
