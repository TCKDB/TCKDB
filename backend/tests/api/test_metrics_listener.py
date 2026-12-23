"""The metrics port: off unless asked for, its own socket, started and stopped with the app."""

from __future__ import annotations

import logging
import socket

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.app import create_app
from app.api.config import Settings
from tests.api._metrics_support import (
    http_get,
    listener_threads,
    parse,
    switch_metrics_on,
)


def _settings(monkeypatch, **env: str) -> Settings:
    for name in ("TCKDB_METRICS_PORT", "TCKDB_METRICS_HOST"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return Settings(_env_file=None)


def _middleware_names(app) -> list[str]:
    return [m.cls.__name__ for m in app.user_middleware]


def test_unset_port_means_off_and_loopback(monkeypatch) -> None:
    built = _settings(monkeypatch)
    assert built.tckdb_metrics_port is None
    assert built.tckdb_metrics_host == "127.0.0.1"


def test_empty_values_are_the_defaults(monkeypatch) -> None:
    built = _settings(monkeypatch, TCKDB_METRICS_PORT="", TCKDB_METRICS_HOST="")
    assert built.tckdb_metrics_port is None
    assert built.tckdb_metrics_host == "127.0.0.1"


def test_a_port_number_is_read(monkeypatch) -> None:
    assert _settings(monkeypatch, TCKDB_METRICS_PORT="9100").tckdb_metrics_port == 9100


@pytest.mark.parametrize("raw", ["0", "70000", "abc", "-1"])
def test_an_invalid_port_is_refused_by_name(monkeypatch, raw) -> None:
    with pytest.raises(ValidationError, match="tckdb_metrics_port"):
        _settings(monkeypatch, TCKDB_METRICS_PORT=raw)


def test_disabled_by_default_starts_nothing() -> None:
    app = create_app()
    with TestClient(app):
        assert listener_threads() == []
        assert getattr(app.state, "metrics", None) is None
    assert "RequestMetricsMiddleware" not in _middleware_names(app)


def test_enabled_adds_only_the_outermost_middleware(monkeypatch) -> None:
    before = _middleware_names(create_app())
    switch_metrics_on(monkeypatch)
    after = _middleware_names(create_app())
    assert after == ["RequestMetricsMiddleware", *before]


def test_building_the_app_opens_no_port(monkeypatch) -> None:
    switch_metrics_on(monkeypatch)
    create_app()
    assert listener_threads() == []


def test_a_scrape_over_a_real_socket_is_valid_exposition(monkeypatch, db_engine) -> None:
    switch_metrics_on(monkeypatch)
    app = create_app()
    with TestClient(app) as client:
        assert client.get("/api/v1/health").status_code == 200
        status, body = http_get(app.state.metrics_listener.port)
    assert status == 200
    families = parse(body)
    expected = {
        "http_requests",
        "http_request_duration_seconds",
        "http_requests_in_progress",
        "tckdb_db_pool_size",
        "tckdb_db_pool_checked_out",
        "tckdb_db_pool_overflow",
        "tckdb_job_queue_jobs",
        "tckdb_job_queue_oldest_age_seconds",
        "tckdb_job_queue_read_success",
        "tckdb_build_info",
        "process_resident_memory_bytes",
        "python_info",
        "python_gc_objects_collected",
    }
    assert expected <= set(families)
    assert [name for name, family in families.items() if not family.documentation.strip()] == []
    assert not [name for name in families if name.endswith("_created")]


@pytest.mark.parametrize("path", ["/", "/anything", "/metrics/extra", "/api/v1/metrics", "/favicon.ico"])
def test_the_port_serves_only_the_metrics_path(monkeypatch, path) -> None:
    switch_metrics_on(monkeypatch)
    app = create_app()
    with TestClient(app):
        status, body = http_get(app.state.metrics_listener.port, path)
    assert status == 404
    assert "http_requests" not in body


@pytest.mark.parametrize("path", ["/metrics", "/api/v1/metrics"])
def test_the_public_app_has_no_metrics_route(monkeypatch, path) -> None:
    switch_metrics_on(monkeypatch)
    app = create_app()
    with TestClient(app) as client:
        assert http_get(app.state.metrics_listener.port)[0] == 200
        assert client.get(path).status_code == 404


def test_a_taken_port_is_logged_and_the_api_still_serves(monkeypatch, caplog, db_engine) -> None:
    holder = socket.socket()
    holder.bind(("127.0.0.1", 0))
    holder.listen()
    port = holder.getsockname()[1]
    try:
        switch_metrics_on(monkeypatch, port)
        app = create_app()
        with caplog.at_level(logging.ERROR), TestClient(app) as client:
            assert client.get("/api/v1/health").status_code == 200
            assert listener_threads() == []
    finally:
        holder.close()
    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    (message,) = [m for m in errors if "metrics" in m]
    assert "127.0.0.1" in message
    assert str(port) in message
    assert "one API process per container" in message


def test_a_second_app_on_the_same_port_fails_visibly(monkeypatch, caplog) -> None:
    switch_metrics_on(monkeypatch)
    first = create_app()
    with TestClient(first):
        switch_metrics_on(monkeypatch, first.state.metrics_listener.port)
        second = create_app()
        with caplog.at_level(logging.ERROR), TestClient(second):
            assert len(listener_threads()) == 1
    assert any("one API process per container" in r.getMessage() for r in caplog.records)


def test_stopping_frees_the_port_and_the_thread_every_time(monkeypatch) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    switch_metrics_on(monkeypatch, port)
    for _ in range(5):
        app = create_app()
        with TestClient(app):
            assert http_get(port)[0] == 200
        assert listener_threads() == []
        with pytest.raises(ConnectionRefusedError):
            http_get(port)


def test_many_apps_in_one_process_do_not_collide(monkeypatch) -> None:
    switch_metrics_on(monkeypatch)
    apps = [create_app() for _ in range(10)]
    assert len({id(a.state.metrics.registry) for a in apps}) == 10
    for app in apps[:3]:
        with TestClient(app):
            assert http_get(app.state.metrics_listener.port)[0] == 200
    assert listener_threads() == []


def test_the_port_is_released_when_startup_fails(monkeypatch) -> None:
    from app.api import app as app_module

    switch_metrics_on(monkeypatch)
    monkeypatch.setenv("TCKDB_STARTUP_PROBES", "true")

    def _boom() -> None:
        raise RuntimeError("probe blew up")

    monkeypatch.setattr(app_module, "report_artifact_storage_at_startup", _boom)
    with pytest.raises(RuntimeError, match="probe blew up"), TestClient(create_app()):
        pass
    assert listener_threads() == []
