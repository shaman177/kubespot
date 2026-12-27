"""Background monitoring & 60s node forecasting loop embedded in Backend."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import desc, func, select

from backend.app import db as backend_db
from backend.app.models import MetricSample, Node, Workload
from backend.app.terminal import terminal_buffer
from kubespot_common.config import settings
from kubespot_common.http import request_json
from services.monitoring.collector import ClusterCollector

LOG = logging.getLogger("kubespot.backend.loops")


class MonitoringForecastJob:
    """Periodically collects cluster metrics and triggers per-node 5m forecasts every 60s."""

    def __init__(
        self,
        *,
        collector: ClusterCollector | None = None,
        clock: Callable[[], datetime] | None = None,
        http_request: Callable[..., tuple[bool, int, Any]] | None = None,
        session_factory: Callable[[], Any] | None = None,
        forecast_interval_seconds: float = 60.0,
    ) -> None:
        self.collector = collector or ClusterCollector()
        self.clock = clock or (lambda: datetime.now(UTC))
        self.http_request = http_request or request_json
        self.session_factory = session_factory or (lambda: backend_db.SessionLocal())
        self.forecast_interval_seconds = forecast_interval_seconds
        self._last_forecast_at: datetime | None = None
        self.last_collect_result: dict[str, Any] | None = None
        self.forecasts_triggered: int = 0

    def collect_once(self) -> dict[str, Any]:
        res = self.collector.collect_once(push_to_backend=True)
        self.last_collect_result = res
        return res

    def forecast_due(self, now: datetime) -> bool:
        if self._last_forecast_at is None:
            return True
        return (now - self._last_forecast_at).total_seconds() >= self.forecast_interval_seconds

    def forecast_nodes_once(self) -> int:
        now = self.clock()
        if not self.forecast_due(now):
            return 0

        ml_url = settings.ml_service_url.rstrip("/").removesuffix("/predict") + "/predict"
        sent = 0
        with self.session_factory() as db:
            nodes = db.scalars(select(Node).where(Node.ready.is_(True)).order_by(Node.name)).all()
            for node in nodes:
                samples = db.scalars(
                    select(MetricSample)
                    .where(MetricSample.node_name == node.name, MetricSample.cpu_pct.is_not(None))
                    .order_by(desc(MetricSample.ts), desc(MetricSample.id))
                    .limit(10)
                ).all()
                if not samples:
                    continue
                latest = samples[0]
                history_count = int(
                    db.scalar(
                        select(func.count(MetricSample.id)).where(
                            MetricSample.node_name == node.name,
                            MetricSample.cpu_pct.is_not(None),
                        )
                    )
                    or len(samples)
                )
                pod_count = int(
                    db.scalar(
                        select(func.count(Workload.id)).where(
                            Workload.node_name == node.name,
                            Workload.phase.notin_(["Succeeded", "Failed"]),
                        )
                    )
                    or 0
                )
                cpu_now = float(latest.cpu_pct)  # type: ignore[arg-type]
                cpu_1m = float(latest.cpu_1m_ago_pct if latest.cpu_1m_ago_pct is not None else cpu_now)
                cpu_5m = float(latest.cpu_5m_avg_pct if latest.cpu_5m_avg_pct is not None else cpu_now)
                ram_avail = float(
                    latest.ram_avail_mb
                    if latest.ram_avail_mb is not None
                    else max(512.0, node.memory_allocatable_mb * 0.5)
                )
                payload: dict[str, Any] = {
                    "node_name": node.name,
                    "cpu_now": cpu_now,
                    "cpu_1m_ago": cpu_1m,
                    "cpu_5m_avg": cpu_5m,
                    "ram_avail_mb": ram_avail,
                    "pod_count": latest.pod_count if latest.pod_count is not None else pod_count,
                    "memory_now_pct": latest.memory_pct,
                    "memory_5m_avg_pct": latest.memory_5m_avg_pct,
                    "allocatable_cpu_cores": node.cpu_allocatable_cores or None,
                    "allocatable_memory_mb": node.memory_allocatable_mb or None,
                    "history_count": history_count,
                    "record": True,
                }
                ok, code, body = self.http_request("POST", ml_url, json_body=payload, timeout=4.0, retries=0)
                if ok:
                    sent += 1
                    self.forecasts_triggered += 1
                    if isinstance(body, dict):
                        terminal_buffer.append(
                            {
                                "category": "FORECAST",
                                "source": "monitoring",
                                "workload": "-",
                                "node": node.name,
                                "operation": "POST /predict (record=true)",
                                "outcome": str(body.get("model", "ml")),
                                "correlation_id": "-",
                                "message": (
                                    f"5m forecast cpu={body.get('predicted_cpu_5m')}% "
                                    f"mem={body.get('predicted_memory_5m')}% "
                                    f"(actual cpu={cpu_now:.1f}%, model={body.get('model')}, src={body.get('source')})"
                                ),
                            }
                        )
                else:
                    LOG.debug("Forecast call for %s failed (%s)", node.name, code)

        self._last_forecast_at = now
        return sent

    def tick(self) -> dict[str, Any]:
        collect_res = self.collect_once()
        forecasts_sent = self.forecast_nodes_once()
        return {"collect": collect_res, "forecasts_sent": forecasts_sent}
