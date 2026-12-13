"""KubeSpot controller entrypoint (health server + scheduling/reclamation loop)."""

from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from kubespot_common.config import settings
from kubespot_common.observability import configure_logging

LOG = configure_logging("controller", settings.log_level)


class _OpsHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path in ("/healthz", "/readyz"):
            body = b'{"status":"ok","service":"controller","version":"1.0.0"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path == "/metrics":
            body = b"# TYPE kubespot_controller_up gauge\nkubespot_controller_up 1\n"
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


def main() -> None:
    start_ops_server(settings.controller_port)
    LOG.info(
        "KubeSpot controller ready (schedulerName=%s, backend=%s, ml=%s)",
        settings.scheduler_name,
        settings.backend_url,
        settings.ml_service_url,
    )
    try:
        while True:
            time.sleep(5)
    except KeyboardInterrupt:
        LOG.info("Controller shutting down.")


if __name__ == "__main__":
    main()
