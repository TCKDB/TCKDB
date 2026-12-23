"""The metrics port: ``GET /metrics`` on a socket of its own, on a thread of its own."""

from __future__ import annotations

import logging
import socket
import threading
from collections.abc import Callable, Iterable
from typing import Any
from wsgiref.simple_server import WSGIRequestHandler, make_server

from prometheus_client import CollectorRegistry, make_wsgi_app
from prometheus_client.exposition import ThreadingWSGIServer

logger = logging.getLogger(__name__)

THREAD_NAME = "tckdb-metrics"
METRICS_PATH = "/metrics"
#: Seconds a client may take to send its request or receive the answer.
CLIENT_TIMEOUT_SECONDS = 10


class _Server(ThreadingWSGIServer):
    # A second process must fail to bind, not share the port and answer with half the figures.
    allow_reuse_port = False

    def handle_error(self, request: Any, client_address: Any) -> None:
        logger.debug("metrics: connection ended early", exc_info=True)


class _Handler(WSGIRequestHandler):
    timeout = CLIENT_TIMEOUT_SECONDS

    def log_message(self, format: str, *args: Any) -> None:
        """Write no line per scrape."""


def _only_metrics(registry: CollectorRegistry) -> Callable[..., Iterable[bytes]]:
    # The library's application answers every path with the metrics.
    serve = make_wsgi_app(registry)

    def app(environ: dict[str, Any], start_response: Callable[..., Any]) -> Iterable[bytes]:
        if environ.get("PATH_INFO") != METRICS_PATH:
            start_response("404 Not Found", [("Content-Type", "text/plain")])
            return [b"Not Found\n"]
        return serve(environ, start_response)

    return app


class MetricsListener:
    def __init__(self, host: str, port: int, registry: CollectorRegistry) -> None:
        self.host = host
        self.port = port
        self.registry = registry
        self._server: _Server | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        """Bind and serve. ``False``, with the reason logged, when the port cannot be opened."""
        try:
            family = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)[0][0]
            server_class = type("_BoundServer", (_Server,), {"address_family": family})
            server = make_server(
                self.host, self.port, _only_metrics(self.registry), server_class, handler_class=_Handler
            )
        except OSError as exc:
            logger.error(
                "metrics: cannot listen on host=%s port=%s (%s); the API runs without metrics. The metrics port"
                " can be bound once: run one API process per container, and keep it apart from the API's own port.",
                self.host,
                self.port,
                exc,
            )
            return False
        self._server = server
        self.port = server.server_port
        self._thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.1}, name=THREAD_NAME, daemon=True
        )
        self._thread.start()
        logger.info("metrics: serving %s on host=%s port=%s", METRICS_PATH, self.host, self.port)
        return True

    def stop(self) -> None:
        if self._server is None or self._thread is None:
            return
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)
        self._server = self._thread = None
