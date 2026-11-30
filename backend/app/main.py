"""KubeSpot FastAPI Backend entrypoint."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.app.db import check_db_ready, init_db
from backend.app.routers import internal, public
from kubespot_common.config import settings
from kubespot_common.observability import configure_logging, install_service_basics

LOG = configure_logging("backend", settings.log_level)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    try:
        init_db()
        LOG.info("Backend initialized database tables.")
    except Exception as exc:  # noqa: BLE001 - allow startup probe to report not_ready
        LOG.warning("Database initialization deferred: %s", exc)
    yield


def create_app() -> FastAPI:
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
