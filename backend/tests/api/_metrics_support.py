"""Shared helpers for the metrics tests."""

from __future__ import annotations

import http.client
import threading

from prometheus_client.parser import text_string_to_metric_families

from app.api.config import settings

#: Name of the thread that serves the metrics port.
LISTENER_THREAD_NAME = "tckdb-metrics"


def switch_metrics_on(monkeypatch, port: int = 0) -> None:
    """Turn the listener on for apps built afterwards. Port 0 takes a free port."""
    monkeypatch.setattr(settings, "tckdb_metrics_port", port)


def listener_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == LISTENER_THREAD_NAME]


def http_get(port: int, path: str = "/metrics", method: str = "GET") -> tuple[int, str]:
    """One request over a real socket to the loopback port."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request(method, path)
        response = conn.getresponse()
        return response.status, response.read().decode()
    finally:
        conn.close()


def parse(text: str) -> dict:
    return {family.name: family for family in text_string_to_metric_families(text)}


def registry_samples(app, name: str) -> list:
    """Every sample called *name* that the app's registry holds now."""
    return [s for family in app.state.metrics.registry.collect() for s in family.samples if s.name == name]


def requests_total(app) -> dict[tuple[str, str, str], float]:
    """``(method, route, status)`` to count."""
    return {
        (s.labels["method"], s.labels["route"], s.labels["status"]): s.value
        for s in registry_samples(app, "http_requests_total")
    }


def in_progress(app) -> float:
    (sample,) = registry_samples(app, "http_requests_in_progress")
    return sample.value
