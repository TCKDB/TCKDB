"""Request count, duration and in-progress figures.

Every label value is bounded whatever a caller sends: the method is one of a fixed set, the route is a route
template or a fixed word, and the status is the code the application chose.
"""

from __future__ import annotations

import asyncio
import time

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram, disable_created_metrics
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Counters and histograms would otherwise each carry a second ``*_created`` series.
disable_created_metrics()

KNOWN_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
OTHER_METHOD = "OTHER"
#: The router ran and no route answered: an unknown path, or a slash redirect.
UNMATCHED_ROUTE = "unmatched"
#: A middleware answered before routing, as for a rate limit or a body cap.
NOT_ROUTED = "not_routed"
#: The request ended with no response sent: the client left or the request was cancelled.
NO_STATUS = "none"

#: Seconds. Fine steps for reads that take milliseconds, coarse ones up to uploads that take minutes.
DURATION_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120, 300)


class RequestMetrics:
    def __init__(self, registry: CollectorRegistry) -> None:
        self.total = Counter(
            "http_requests_total",
            "Requests answered, by method, route and status code.",
            ["method", "route", "status"],
            registry=registry,
        )
        self.duration = Histogram(
            "http_request_duration_seconds",
            "Seconds from receiving a request to sending the end of its response.",
            ["method", "route"],
            buckets=DURATION_BUCKETS,
            registry=registry,
        )
        self.in_progress = Gauge(
            "http_requests_in_progress",
            "Requests being handled right now.",
            registry=registry,
        )


def _route_label(scope: Scope) -> str:
    path = getattr(scope.get("route"), "path", None)
    if path:
        return path
    if "router" not in scope:
        return NOT_ROUTED
    # Plain Starlette routes (the OpenAPI document and the docs pages) name their endpoint but not their route.
    endpoint = scope.get("endpoint")
    if endpoint is not None:
        for route in scope["app"].routes:
            if getattr(route, "endpoint", None) is endpoint:
                return route.path
    return UNMATCHED_ROUTE


class RequestMetricsMiddleware:
    """Pure ASGI: messages pass straight through, so a stream is never buffered."""

    def __init__(self, app: ASGIApp, metrics: RequestMetrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        status = NO_STATUS
        ended: float | None = None
        client_gone = False

        def _observe(code: str) -> None:
            method = scope["method"] if scope["method"] in KNOWN_METHODS else OTHER_METHOD
            route = _route_label(scope)
            self.metrics.total.labels(method, route, code).inc()
            self.metrics.duration.labels(method, route).observe((ended or time.perf_counter()) - started)

        async def _send(message: Message) -> None:
            nonlocal status, ended, client_gone
            if message["type"] == "http.response.start":
                status = str(message["status"])
            elif message["type"] == "http.response.body" and not message.get("more_body", False):
                # The end of the response: work done after it is not part of the duration.
                ended = time.perf_counter()
            try:
                await send(message)
            except OSError:
                client_gone = True
                raise

        self.metrics.in_progress.inc()
        try:
            await self.app(scope, receive, _send)
        except (asyncio.CancelledError, ClientDisconnect):
            _observe(status)
            raise
        except Exception:
            # Unhandled errors are answered outside every added middleware, so count the 500 here and let it go on.
            # This includes one raised once the response has started: the inner middleware layers close the body
            # first and raise afterwards, so a broken stream is only seen here.
            _observe(status if client_gone else "500")
            raise
        else:
            _observe(status)
        finally:
            self.metrics.in_progress.dec()
