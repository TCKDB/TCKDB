"""Request count, duration and in-progress figures, and the bounds on their labels."""

from __future__ import annotations

import asyncio
import secrets

import pytest
from fastapi.responses import PlainTextResponse, StreamingResponse
from fastapi.testclient import TestClient
from starlette.background import BackgroundTask

from app.api.app import create_app
from app.api.config import settings
from app.api.rate_limit import reset_rate_limit_store
from tests.api._metrics_support import (
    in_progress,
    registry_samples,
    requests_total,
    switch_metrics_on,
)

CALCULATION_ROUTE = "/api/v1/scientific/calculations/{calculation_ref_or_id}"


@pytest.fixture
def app(monkeypatch):
    switch_metrics_on(monkeypatch)
    return create_app()


@pytest.fixture
def http(app):
    return TestClient(app, raise_server_exceptions=False)


def test_two_records_on_one_route_give_one_label_set(monkeypatch, request) -> None:
    switch_metrics_on(monkeypatch)
    client = request.getfixturevalue("client")
    for ref in ("calc_aaaaaaaaaaaaaaaaaaaaaaaaaa", "calc_bbbbbbbbbbbbbbbbbbbbbbbbbb"):
        assert client.get(f"/api/v1/scientific/calculations/{ref}").status_code == 404
    assert requests_total(client.app) == {("GET", CALCULATION_ROUTE, "404"): 2.0}
    counts = registry_samples(client.app, "http_request_duration_seconds_count")
    assert [(s.labels, s.value) for s in counts] == [({"method": "GET", "route": CALCULATION_ROUTE}, 2.0)]


def test_duration_buckets_cover_fast_reads_and_long_uploads(app, http) -> None:
    http.get("/nowhere")
    bounds = {s.labels["le"] for s in registry_samples(app, "http_request_duration_seconds_bucket")}
    assert {"0.005", "0.1", "1.0", "60.0", "300.0", "+Inf"} <= bounds


def test_unknown_paths_and_methods_add_one_series_each(app, http) -> None:
    for _ in range(200):
        http.get(f"/{secrets.token_hex(8)}/{secrets.token_hex(8)}")
    assert requests_total(app) == {("GET", "unmatched", "404"): 200.0}
    for _ in range(25):
        http.request(f"X{secrets.token_hex(4).upper()}", f"/api/v1/{secrets.token_hex(8)}")
        http.request(f"X{secrets.token_hex(4).upper()}", "/api/v1/health")
    series = set(requests_total(app))
    assert {method for method, _, _ in series} == {"GET", "OTHER"}
    assert {route for _, route, _ in series} == {"unmatched", "/api/v1/health"}
    assert len(series) == 3


def test_a_wrong_method_keeps_the_route_template(app, http) -> None:
    assert http.delete("/api/v1/health").status_code == 405
    assert requests_total(app) == {("DELETE", "/api/v1/health", "405"): 1.0}


def test_a_slash_redirect_is_unmatched(app, http) -> None:
    assert http.get("/api/v1/health/", follow_redirects=False).status_code == 307
    assert requests_total(app) == {("GET", "unmatched", "307"): 1.0}


def test_the_openapi_document_carries_its_own_path(app, http) -> None:
    assert http.get("/openapi.json").status_code == 200
    assert requests_total(app) == {("GET", "/openapi.json", "200"): 1.0}


def test_a_rate_limited_request_is_counted(monkeypatch, app, http) -> None:
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_anon_read_per_minute", 1)
    reset_rate_limit_store()
    http.get("/api/v1/scientific/reactions/search")  # spends the window's one request
    assert http.get("/api/v1/scientific/reactions/search").status_code == 429
    assert requests_total(app)[("GET", "not_routed", "429")] == 1.0


def test_an_oversized_body_is_counted(monkeypatch, app, http) -> None:
    monkeypatch.setattr(settings, "anonymous_max_body_bytes", 10)
    assert http.post("/api/v1/uploads/thermo", content=b"x" * 100).status_code == 413
    assert requests_total(app) == {("POST", "not_routed", "413"): 1.0}


def test_an_unhandled_error_is_counted_and_still_raised(app) -> None:
    def _explode() -> None:
        raise RuntimeError("unhandled")

    app.add_api_route("/api/v1/test-explode", _explode)
    with pytest.raises(RuntimeError, match="unhandled"):
        TestClient(app).get("/api/v1/test-explode")
    assert requests_total(app) == {("GET", "/api/v1/test-explode", "500"): 1.0}
    assert in_progress(app) == 0.0


def test_the_response_to_an_unhandled_error_is_unchanged(monkeypatch) -> None:
    def _explode() -> None:
        raise RuntimeError("unhandled")

    def _answer(built):
        built.add_api_route("/api/v1/test-explode", _explode)
        response = TestClient(built, raise_server_exceptions=False).get("/api/v1/test-explode")
        return response.status_code, response.content

    off = _answer(create_app())
    switch_metrics_on(monkeypatch)
    assert _answer(create_app()) == off


def test_no_label_carries_what_a_caller_sent(app, http) -> None:
    secret = "zz-private-value"
    http.get(f"/api/v1/scientific/species/search?smiles={secret}", headers={"X-API-Key": secret})
    http.get(f"/{secret}")
    values = {v for family in app.state.metrics.registry.collect() for s in family.samples for v in s.labels.values()}
    assert not [v for v in values if secret in v]
    names = {k for family in app.state.metrics.registry.collect() for s in family.samples for k in s.labels}
    assert names <= {
        "method", "route", "status", "le", "pool", "queue", "version",
        "generation", "implementation", "major", "minor", "patchlevel",
    }  # fmt: skip


def test_work_after_the_response_is_not_part_of_its_duration(app, http) -> None:
    async def _answer_then_work() -> PlainTextResponse:
        return PlainTextResponse("ok", background=BackgroundTask(asyncio.sleep, 0.5))

    app.add_api_route("/api/v1/test-background", _answer_then_work)
    assert http.get("/api/v1/test-background").status_code == 200
    (sample,) = registry_samples(app, "http_request_duration_seconds_sum")
    assert sample.value < 0.4


# -- Streams, driven as raw ASGI so the client side can be controlled ----------

STREAM_ROUTE = "/api/v1/test-stream"


def _add_stream(app, body) -> None:
    async def _stream() -> StreamingResponse:
        return StreamingResponse(body(), media_type="text/plain")

    app.add_api_route(STREAM_ROUTE, _stream)


def _scope(spec_version: str) -> dict:
    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": spec_version},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": STREAM_ROUTE,
        "raw_path": STREAM_ROUTE.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(b"host", b"testserver")],
        "client": ("127.0.0.1", 50000),
        "server": ("testserver", 80),
    }


class _Client:
    """The server side of one connection; ``leave()`` is the client going away."""

    def __init__(self, on_chunk=None) -> None:
        self.messages: list[dict] = []
        self.first_chunk = asyncio.Event()
        self.gone = asyncio.Event()
        self.on_chunk = on_chunk
        self._asked = False

    def leave(self) -> None:
        self.gone.set()

    async def receive(self) -> dict:
        if not self._asked:
            self._asked = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await self.gone.wait()
        return {"type": "http.disconnect"}

    async def send(self, message: dict) -> None:
        if self.gone.is_set():
            raise OSError("client has gone")
        self.messages.append(message)
        if message["type"] == "http.response.body" and message.get("body"):
            if self.on_chunk:
                self.on_chunk()
            self.first_chunk.set()


def _duration_sum(app) -> float:
    (sample,) = registry_samples(app, "http_request_duration_seconds_sum")
    return sample.value


def test_a_stream_is_passed_through_and_timed_to_its_end(app) -> None:
    async def _run():
        release, finished = asyncio.Event(), []

        async def _body():
            yield b"first"
            await release.wait()
            await asyncio.sleep(0.3)
            yield b"last"
            finished.append(True)

        _add_stream(app, _body)
        client = _Client()
        task = asyncio.create_task(app(_scope("2.3"), client.receive, client.send))
        await asyncio.wait_for(client.first_chunk.wait(), 5)
        assert finished == [], "the first chunk must arrive before the stream ends"
        assert in_progress(app) == 1.0
        assert requests_total(app) == {}
        release.set()
        await asyncio.wait_for(task, 5)

    asyncio.run(_run())
    assert requests_total(app) == {("GET", STREAM_ROUTE, "200"): 1.0}
    assert _duration_sum(app) >= 0.3
    assert in_progress(app) == 0.0


@pytest.mark.parametrize("spec_version", ["2.3", "2.4"])
def test_a_client_leaving_mid_stream_lowers_the_gauge_again(app, spec_version) -> None:
    seen: list[float] = []

    async def _run():
        async def _body():
            while True:
                yield b"chunk"
                await asyncio.sleep(0.01)

        _add_stream(app, _body)
        client = _Client(on_chunk=lambda: seen.append(in_progress(app)))
        task = asyncio.create_task(app(_scope(spec_version), client.receive, client.send))
        await asyncio.wait_for(client.first_chunk.wait(), 5)
        client.leave()
        await asyncio.wait({task}, timeout=5)
        assert task.done()
        if not task.cancelled():
            task.exception()  # a disconnect may surface as an error; either way it is over

    before = in_progress(app)
    asyncio.run(_run())
    assert seen and seen[0] == before + 1
    assert in_progress(app) == before
    assert requests_total(app) == {("GET", STREAM_ROUTE, "200"): 1.0}


def test_a_cancelled_request_with_nothing_sent_has_status_none(app) -> None:
    async def _run():
        started = asyncio.Event()

        async def _wait() -> None:
            started.set()
            await asyncio.Event().wait()

        app.add_api_route(STREAM_ROUTE, _wait)
        client = _Client()
        task = asyncio.create_task(app(_scope("2.3"), client.receive, client.send))
        await asyncio.wait_for(started.wait(), 5)
        assert in_progress(app) == 1.0
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_run())
    assert requests_total(app) == {("GET", STREAM_ROUTE, "none"): 1.0}
    assert in_progress(app) == 0.0


def test_a_stream_that_breaks_after_it_started_is_a_500(app) -> None:
    async def _run():
        async def _body():
            yield b"first"
            raise RuntimeError("broke mid stream")

        _add_stream(app, _body)
        client = _Client()
        with pytest.raises(RuntimeError, match="broke mid stream"):
            await app(_scope("2.3"), client.receive, client.send)

    asyncio.run(_run())
    assert requests_total(app) == {("GET", STREAM_ROUTE, "500"): 1.0}
    assert in_progress(app) == 0.0
