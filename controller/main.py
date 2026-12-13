"""KubeSpot controller entrypoint (health server + Python scheduling loop)."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from kubernetes import client, config

from controller.reclaimer import KubeSpotReclaimer
from controller.scheduler import ControllerStats, KubeSpotScheduler
from kubespot_common.config import settings
from kubespot_common.observability import configure_logging

LOG = configure_logging("controller", settings.log_level)
_STATS = ControllerStats()


class _OpsHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path in ("/healthz", "/readyz"):
            body = json.dumps(
                {
                    "status": "ok",
                    "service": "controller",
                    "version": "1.0.0",
                    "scheduler_name": settings.scheduler_name,
                    "decisions_total": _STATS.decisions_total,
                    "scheduled_total": _STATS.scheduled_total,
                    "last_sync_ts": _STATS.last_sync_ts,
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/metrics":
            lines = [
                "# TYPE kubespot_controller_up gauge",
                "kubespot_controller_up 1",
                "# TYPE kubespot_controller_decisions_total counter",
                f"kubespot_controller_decisions_total {_STATS.decisions_total}",
                "# TYPE kubespot_controller_scheduled_total counter",
                f"kubespot_controller_scheduled_total {_STATS.scheduled_total}",
                "# TYPE kubespot_controller_bind_retries_total counter",
                f"kubespot_controller_bind_retries_total {_STATS.bind_retries_total}",
                "# TYPE kubespot_controller_unschedulable_total counter",
                f"kubespot_controller_unschedulable_total {_STATS.unschedulable_total}",
                "# TYPE kubespot_controller_reclaims_total counter",
                f"kubespot_controller_reclaims_total {_STATS.reclaims_total}",
            ]
            body = ("\n".join(lines) + "\n").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return


def start_ops_server(port: int) -> HTTPServer:
    server = HTTPServer(("0.0.0.0", port), _OpsHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _load_kube_client() -> client.CoreV1Api:
    try:
        config.load_incluster_config()
    except config.ConfigException:
        config.load_kube_config()
    return client.CoreV1Api()


def main() -> None:
    start_ops_server(settings.controller_port)
    core_v1 = _load_kube_client()
    scheduler = KubeSpotScheduler(core_v1=core_v1, cfg=settings, stats=_STATS)
    reclaimer = KubeSpotReclaimer(core_v1=core_v1, cfg=settings, stats=_STATS)
    LOG.info(
        "KubeSpot controller ready (schedulerName=%s, backend=%s, ml=%s)",
        settings.scheduler_name,
        settings.backend_url,
        settings.ml_service_url,
    )
    poll_interval = 2.0
    try:
        while True:
            try:
                reclaimed = reclaimer.reconcile_once()
                if reclaimed:
                    LOG.info("Reclaimer completed %d cycle(s); running scheduler pass", len(reclaimed))
                scheduler.run_once()
            except Exception as exc:  # noqa: BLE001
                LOG.exception("Controller loop iteration error: %s", exc)
            time.sleep(poll_interval)
    except KeyboardInterrupt:
        LOG.info("Controller shutting down.")


if __name__ == "__main__":
    main()
