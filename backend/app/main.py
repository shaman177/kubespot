"""KubeSpot FastAPI Backend entrypoint."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.db import SessionLocal, check_db_ready, init_db
from backend.app.loops import MonitoringForecastJob
from backend.app.routers import internal, public
from kubespot_common.config import settings
from kubespot_common.observability import configure_logging, install_service_basics

LOG = configure_logging("backend", settings.log_level)
monitoring_job: MonitoringForecastJob | None = None


async def _monitoring_forecast_loop(job: MonitoringForecastJob) -> None:
    await asyncio.sleep(2.0)
    interval = max(2.0, float(settings.monitoring_poll_seconds))
    while True:
        try:
            await asyncio.to_thread(job.tick)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("Background monitoring/forecast tick failed: %s", exc)
        await asyncio.sleep(interval)


def create_app(*, enable_loops: bool | None = None) -> FastAPI:
    if enable_loops is None:
        env_flag = os.getenv("KUBESPOT_ENABLE_BACKGROUND_LOOPS")
        if env_flag is not None:
            enable_loops = env_flag.strip().lower() in {"1", "true", "yes", "on"}
        else:
            enable_loops = os.getenv("PYTEST_CURRENT_TEST") is None

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        global monitoring_job
        try:
            init_db()
            with SessionLocal() as db:
                public.ensure_policies_indexed(db)
            LOG.info("Backend initialized database tables and policy index.")
        except Exception as exc:  # noqa: BLE001 - allow startup probe to report not_ready
            LOG.warning("Database initialization deferred: %s", exc)
        task: asyncio.Task[None] | None = None
        if enable_loops:
            monitoring_job = MonitoringForecastJob()
            task = asyncio.create_task(_monitoring_forecast_loop(monitoring_job))
            LOG.info("Started embedded monitoring (15s) and node forecasting (60s) loop.")
        try:
            yield
        finally:
            if task is not None:
                task.cancel()

    app = FastAPI(
        title="KubeSpot Backend API",
        version="1.0.0",
        description="Single system of record and streaming API for KubeSpot",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    install_service_basics(app, service_name="backend", readiness_check=check_db_ready)
    app.include_router(public.router)
    app.include_router(internal.router)
    return app


app = create_app()
