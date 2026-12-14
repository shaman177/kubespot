"""Resilient HTTP client helpers with short timeouts, retries, and correlation headers."""

from __future__ import annotations

import time
from typing import Any

import requests

from kubespot_common.config import settings
from kubespot_common.observability import correlation_id_ctx


def request_json(
    method: str,
    url: str,
    *,
    json_body: Any = None,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float | None = None,
    retries: int | None = None,
    bearer_token: str | None = None,
) -> tuple[bool, int, Any]:
    """Perform an HTTP request with exponential backoff. Never raises on transport errors."""
    req_headers = dict(headers or {})
    cid = correlation_id_ctx.get("")
    if cid and "X-Correlation-ID" not in req_headers:
        req_headers["X-Correlation-ID"] = cid
    if bearer_token:
        req_headers["Authorization"] = f"Bearer {bearer_token}"

    max_attempts = 1 + max(0, settings.http_retries if retries is None else retries)
    req_timeout = settings.http_timeout if timeout is None else timeout
    target_url = (
        url.replace("http://localhost:", "http://127.0.0.1:", 1)
        if url.startswith("http://localhost:")
        else url
    )

    last_error: str = ""
    for attempt in range(max_attempts):
        try:
            resp = requests.request(
                method=method.upper(),
                url=target_url,
                json=json_body,
                params=params,
                headers=req_headers,
                timeout=req_timeout,
            )
            try:
                payload = resp.json()
            except ValueError:
                payload = {"raw": resp.text}
            if resp.status_code < 500:
                return resp.status_code < 400, resp.status_code, payload
            last_error = f"HTTP {resp.status_code}"
        except requests.RequestException as exc:
            last_error = str(exc)

        if attempt + 1 < max_attempts:
            time.sleep(0.25 * (2**attempt))

    return False, 0, {"error": {"code": "upstream_unavailable", "message": last_error}}


def post_internal(
    path: str, payload: Any, *, timeout: float | None = None
) -> tuple[bool, int, Any]:
    """Call a backend /internal/v1/* endpoint with bearer authentication."""
    url = settings.backend_url.rstrip("/") + path
    return request_json(
        "POST",
        url,
        json_body=payload,
        timeout=timeout,
        bearer_token=settings.internal_token,
    )
