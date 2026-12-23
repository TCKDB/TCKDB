"""Prometheus metrics for the API process, served on their own port.

The figures are never a route of the public application: ``TCKDB_METRICS_PORT`` opens a second listener that
serves ``/metrics`` and nothing else. Each application has its own registry, so building many applications in one
process does not collide. The figures belong to one process: run one API process per container.
"""

from __future__ import annotations

from prometheus_client import CollectorRegistry

from app.api.metrics.collectors import register_process_collectors
from app.api.metrics.listener import MetricsListener
from app.api.metrics.requests import RequestMetrics, RequestMetricsMiddleware

__all__ = ["AppMetrics", "RequestMetricsMiddleware"]


class AppMetrics:
    """The registry of one application and the port that serves it."""

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self.registry = CollectorRegistry()
        self.requests = RequestMetrics(self.registry)
        register_process_collectors(self.registry)

    def start_listener(self) -> MetricsListener | None:
        """Open the port. ``None`` when it cannot be bound; the reason is logged."""
        listener = MetricsListener(self.host, self.port, self.registry)
        return listener if listener.start() else None
