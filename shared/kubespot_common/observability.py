"""Structured JSON logging, correlation IDs, uniform errors, and Prometheus metrics."""

from __future__ import annotations

import contextvars
import json
import logging
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

if TYPE_CHECKING:
    from fastapi import FastAPI, Request, Response

correlation_id_ctx: contextvars.ContextVar[str] = contextvars.ContextVar(
    "correlation_id", default=""
)


class JsonLogFormatter(logging.Formatter):
    """Render log records as single-line JSON with correlation_id."""

    def __init__(self, service_name: str) -> None:
        super().__init__()
        self.service_name = service_name

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "service": self.service_name,
            "logger": record.name,
            "message": record.getMessage(),
        }
        cid = getattr(record, "correlation_id", "") or correlation_id_ctx.get("")
        if cid:
            payload["correlation_id"] = cid
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(service_name: str, level: str = "INFO") -> logging.Logger:
    root_logger = logging.getLogger()
    root_logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter(service_name))
    root_logger.handlers = [handler]
    return logging.getLogger(f"kubespot.{service_name}")


def error_payload(
    code: str, message: str, details: Any = None
) -> dict[str, dict[str, Any]]:
    return {
        "error": {
            "code": code,
            "message": message,
            "details": details if details is not None else {},
        }
    }


HTTP_REQUESTS = Counter(
    "kubespot_http_requests_total",
    "Total HTTP requests handled",
    ["service", "method", "path", "status"],
)
HTTP_LATENCY = Histogram(
    "kubespot_http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["service", "method", "path"],
)


def install_service_basics(
    app: FastAPI,
    service_name: str,
    version: str = "1.0.0",
    readiness_check: Callable[[], tuple[bool, dict[str, Any]]] | None = None,
) -> None:
    """Attach correlation middleware, uniform error handlers, /healthz, /readyz, /metrics."""
    from fastapi import HTTPException
    from fastapi.exceptions import RequestValidationError
    from fastapi.responses import JSONResponse, PlainTextResponse

    @app.middleware("http")
    async def correlation_and_metrics(request: Request, call_next: Any) -> Response:
        cid = request.headers.get("X-Correlation-ID") or str(uuid.uuid4())
        token = correlation_id_ctx.set(cid)
        start = time.perf_counter()
        status_code = 500
        try:
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Correlation-ID"] = cid
            return response
        finally:
            elapsed = time.perf_counter() - start
            path = request.url.path
            HTTP_REQUESTS.labels(
                service=service_name,
                method=request.method,
                path=path,
                status=str(status_code),
            ).inc()
            HTTP_LATENCY.labels(
                service=service_name, method=request.method, path=path
            ).observe(elapsed)
            correlation_id_ctx.reset(token)

    @app.exception_handler(HTTPException)
    async def http_exception_handler(_req: Request, exc: HTTPException) -> JSONResponse:
        if isinstance(exc.detail, dict) and "error" in exc.detail:
            body = exc.detail
        else:
            code = "unauthorized" if exc.status_code == 401 else (
                "not_found" if exc.status_code == 404 else (
                    "conflict" if exc.status_code == 409 else "http_error"
                )
            )
            body = error_payload(code, str(exc.detail))
        return JSONResponse(status_code=exc.status_code, content=body)

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _req: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content=error_payload(
                "validation_error",
                "Request validation failed",
                {"errors": exc.errors()},
            ),
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(
        _req: Request, exc: Exception
    ) -> JSONResponse:
        logging.getLogger(f"kubespot.{service_name}").exception(
            "Unhandled error: %s", exc
        )
        return JSONResponse(
            status_code=500,
            content=error_payload("internal_error", "Internal server error"),
        )

    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict[str, Any]:
        return {"status": "ok", "service": service_name, "version": version}

    @app.get("/readyz", tags=["ops"])
    def readyz() -> Response:
        if readiness_check is None:
            return JSONResponse(
                status_code=200,
                content={"status": "ready", "service": service_name},
            )
        ok, details = readiness_check()
        return JSONResponse(
            status_code=200 if ok else 503,
            content={
                "status": "ready" if ok else "not_ready",
                "service": service_name,
                "details": details,
            },
        )

    @app.get("/metrics", tags=["ops"])
    def metrics() -> Response:
        return PlainTextResponse(
            generate_latest().decode("utf-8"), media_type=CONTENT_TYPE_LATEST
        )
