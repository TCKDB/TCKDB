"""The read-only tools over MCP streamable HTTP, driven in-process.

The API is faked with ``httpx.MockTransport``, which records every request the
service sends it, so each test can say exactly what reached the API and, for a
refusal, that nothing did.
"""

from __future__ import annotations

import contextlib
import json
import threading
from typing import Any, Iterator

import httpx
import pytest

from _sdk import require_module

require_module("mcp")
from starlette.testclient import TestClient  # noqa: E402

import tckdb_mcp  # noqa: E402
from tckdb_mcp.config import Config  # noqa: E402
from tckdb_mcp.http_server import HttpSettings, create_app  # noqa: E402
from tckdb_mcp.server import list_tools_payload  # noqa: E402

MCP_HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/event-stream",
}
BASE_URL = "http://tckdb-api.internal:8010/api/v1"
THERMO = "tckdb_select_species_entry_thermo"
REF = "spe_01HZ5K9X2A"


@contextlib.contextmanager
def serving(
    env: dict[str, str] | None = None,
    *,
    peer: tuple[str, int] = ("testclient", 50000),
    handler: Any = None,
) -> Iterator[tuple[TestClient, list[httpx.Request]]]:
    """Run the app with a fake API; yield the client and the requests the API saw."""
    seen: list[httpx.Request] = []

    def default_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/health":
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(200, json={"outcome": "sole_eligible_candidate"})

    inner = handler or default_handler

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return inner(request)

    config = Config.from_env(env={"TCKDB_BASE_URL": BASE_URL})
    settings = HttpSettings.from_env(env or {})
    app = create_app(config, settings, transport=httpx.MockTransport(record))
    with TestClient(app, client=peer) as client:
        yield client, seen


def rpc(method: str, params: dict[str, Any] | None = None, *, id_: int = 1) -> dict[str, Any]:
    body: dict[str, Any] = {"jsonrpc": "2.0", "id": id_, "method": method}
    if params is not None:
        body["params"] = params
    return body


def call_tool(client: TestClient, name: str, arguments: dict[str, Any] | None = None, **kw: Any):
    headers = {**MCP_HEADERS, **kw.pop("headers", {})}
    return client.post("/mcp", json=rpc("tools/call", {"name": name, "arguments": arguments or {}}),
                       headers=headers, **kw)


def tool_payload(response: httpx.Response) -> dict[str, Any]:
    result = response.json()["result"]
    assert result.get("isError") in (False, None), result
    return json.loads(result["content"][0]["text"])


def test_initialize_names_the_server() -> None:
    with serving() as (client, seen):
        response = client.post(
            "/mcp",
            json=rpc("initialize", {
                "protocolVersion": "2025-03-26", "capabilities": {},
                "clientInfo": {"name": "t", "version": "0"},
            }),
            headers=MCP_HEADERS,
        )
    assert response.status_code == 200
    result = response.json()["result"]
    assert result["serverInfo"]["name"] == "tckdb-mcp"
    assert result["serverInfo"]["version"] == tckdb_mcp.__version__
    assert "tools" in result["capabilities"]
    assert seen == []


def test_tools_list_matches_the_stdio_catalogue() -> None:
    with serving() as (client, seen):
        response = client.post("/mcp", json=rpc("tools/list"), headers=MCP_HEADERS)
    names = [tool["name"] for tool in response.json()["result"]["tools"]]
    assert names == [entry["name"] for entry in list_tools_payload()]
    assert seen == []


def test_tool_call_returns_the_same_json_stdio_renders() -> None:
    with serving() as (client, seen):
        response = call_tool(client, "tckdb_health")
    assert tool_payload(response) == {"status": "ok"}
    (request,) = seen
    assert str(request.url) == "http://tckdb-api.internal:8010/api/v1/health"


def test_tool_call_forwards_the_bearer_as_x_api_key() -> None:
    with serving() as (client, seen):
        response = call_tool(client, "tckdb_health", headers={"Authorization": "Bearer tck_abc"})
    assert tool_payload(response) == {"status": "ok"}
    (request,) = seen
    assert request.headers["x-api-key"] == "tck_abc"
    assert "authorization" not in request.headers


def test_tool_call_without_credential_is_anonymous() -> None:
    with serving() as (client, seen):
        call_tool(client, "tckdb_health")
    (request,) = seen
    assert "x-api-key" not in request.headers
    assert "authorization" not in request.headers


def test_x_api_key_from_the_client_is_accepted() -> None:
    with serving() as (client, seen):
        call_tool(client, "tckdb_health", headers={"X-API-Key": "tck_xyz"})
    (request,) = seen
    assert request.headers["x-api-key"] == "tck_xyz"


def test_the_same_key_in_both_headers_is_accepted() -> None:
    with serving() as (client, seen):
        response = call_tool(
            client, "tckdb_health", headers={"Authorization": "Bearer k", "X-API-Key": "k"}
        )
    assert response.status_code == 200
    assert seen[0].headers["x-api-key"] == "k"


@pytest.mark.parametrize(
    "headers",
    [
        {"Authorization": "Bearer one", "X-API-Key": "two"},
        {"Authorization": "Basic dXNlcjpwdw=="},
        {"Authorization": "Bearer "},
    ],
)
def test_conflicting_or_foreign_credentials_are_refused_400(headers: dict[str, str]) -> None:
    with serving() as (client, seen):
        response = call_tool(client, "tckdb_health", headers=headers)
    assert response.status_code == 400
    assert seen == []


def test_the_service_never_answers_401() -> None:
    """A 401 starts OAuth discovery in MCP clients; an unknown key is the API's to refuse."""
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"code": "invalid_api_key", "detail": "bad key"})

    with serving(handler=refuse) as (client, _seen):
        response = call_tool(client, "tckdb_health", headers={"Authorization": "Bearer nope"})
    assert response.status_code == 200
    result = response.json()["result"]
    assert result["isError"] is False
    assert json.loads(result["content"][0]["text"])["error"]["http_status"] == 401


def test_cookie_is_never_forwarded() -> None:
    with serving() as (client, seen):
        call_tool(client, "tckdb_health", headers={"Cookie": "tckdb_session=s"})
    (request,) = seen
    assert "cookie" not in request.headers
    assert "x-api-key" not in request.headers


def test_concurrent_calls_keep_their_own_keys() -> None:
    """Both API calls are in flight at once (the barrier fails if they are serialised)."""
    barrier = threading.Barrier(2, timeout=10)
    answers: dict[str, httpx.Response] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        barrier.wait()
        return httpx.Response(200, json={"status": "ok", "key": request.headers.get("x-api-key")})

    with serving(handler=handler) as (client, seen):
        def run(key: str) -> None:
            answers[key] = call_tool(client, "tckdb_health", headers={"Authorization": f"Bearer {key}"})

        threads = [threading.Thread(target=run, args=(key,)) for key in ("A", "B")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
    assert sorted(request.headers["x-api-key"] for request in seen) == ["A", "B"]
    for key, response in answers.items():
        assert tool_payload(response)["key"] == key


def test_bad_origin_is_refused_403_before_the_api() -> None:
    with serving() as (client, seen):
        refused = call_tool(client, "tckdb_health", headers={"Origin": "https://evil.example"})
        assert refused.status_code == 403
        assert seen == []
        allowed = call_tool(client, "tckdb_health", headers={"Origin": "http://localhost:3000"})
        assert allowed.status_code == 200
        assert len(seen) == 1


def test_configured_origins_and_the_public_base_url_are_allowed() -> None:
    env = {
        "TCKDB_MCP_ALLOWED_ORIGINS": "https://app.example.org, https://other.example.org",
        "TCKDB_PUBLIC_BASE_URL": "https://tckdb.example.net/",
    }
    with serving(env) as (client, seen):
        for origin in ("https://app.example.org", "https://tckdb.example.net"):
            assert call_tool(client, "tckdb_health", headers={"Origin": origin}).status_code == 200
        assert call_tool(client, "tckdb_health", headers={"Origin": "https://evil.example"}).status_code == 403
        assert call_tool(client, "tckdb_health", headers={"Origin": "null"}).status_code == 403
    assert len(seen) == 2


def test_request_without_an_origin_succeeds() -> None:
    with serving() as (client, seen):
        assert call_tool(client, "tckdb_health").status_code == 200
    assert len(seen) == 1


def test_body_over_the_cap_is_refused_413_by_content_length() -> None:
    with serving({"TCKDB_MCP_MAX_BODY_BYTES": "2048"}) as (client, seen):
        response = client.post("/mcp", content=b"x" * 4096, headers=MCP_HEADERS)
        assert response.status_code == 413
        assert seen == []
        assert call_tool(client, "tckdb_health").status_code == 200
        assert len(seen) == 1


def test_body_over_the_cap_is_refused_413_when_chunked() -> None:
    def chunks() -> Iterator[bytes]:
        for _ in range(8):
            yield b"x" * 512

    with serving({"TCKDB_MCP_MAX_BODY_BYTES": "2048"}) as (client, seen):
        response = client.post("/mcp", content=chunks(), headers=MCP_HEADERS)
    assert response.status_code == 413
    assert seen == []


def test_client_address_from_a_trusted_peer_is_forwarded_as_sent() -> None:
    env = {"TRUSTED_PROXY_HEADER": "X-Real-IP", "TCKDB_MCP_TRUSTED_PROXIES": "10.0.0.0/8"}
    with serving(env, peer=("10.1.2.3", 4000)) as (client, seen):
        call_tool(client, "tckdb_health", headers={"X-Real-IP": "203.0.113.9"})
    assert seen[0].headers["x-real-ip"] == "203.0.113.9"


def test_client_address_from_an_untrusted_peer_is_the_peer_itself() -> None:
    env = {"TRUSTED_PROXY_HEADER": "X-Real-IP", "TCKDB_MCP_TRUSTED_PROXIES": "10.0.0.0/8"}
    with serving(env, peer=("198.51.100.7", 4000)) as (client, seen):
        call_tool(client, "tckdb_health", headers={"X-Real-IP": "203.0.113.9"})
    assert seen[0].headers["x-real-ip"] == "198.51.100.7"


def test_a_trusted_proxy_that_sent_no_address_falls_back_to_the_peer() -> None:
    env = {"TRUSTED_PROXY_HEADER": "X-Real-IP", "TCKDB_MCP_TRUSTED_PROXIES": "*"}
    with serving(env, peer=("10.1.2.3", 4000)) as (client, seen):
        call_tool(client, "tckdb_health")
    assert seen[0].headers["x-real-ip"] == "10.1.2.3"


def test_no_client_address_header_is_sent_when_the_api_trusts_none() -> None:
    with serving({"TCKDB_MCP_TRUSTED_PROXIES": "*"}) as (client, seen):
        call_tool(client, "tckdb_health", headers={"X-Real-IP": "203.0.113.9", "X-Forwarded-For": "1.2.3.4"})
    assert "x-real-ip" not in seen[0].headers
    assert "x-forwarded-for" not in seen[0].headers


def test_ordering_reaches_the_thermo_selection_body() -> None:
    arguments = {"species_entry_ref": REF, "target": {"kind": "equilibrium_ensemble"}}
    with serving() as (client, seen):
        call_tool(client, THERMO, {**arguments, "ordering": "ord_abc"})
        call_tool(client, THERMO, arguments)
    with_ordering, without = (json.loads(request.content) for request in seen)
    assert with_ordering["ordering"] == "ord_abc"
    assert "ordering" not in without
    assert seen[0].url.path == f"/api/v1/scientific/species-entries/{REF}/thermo/select"


def test_healthz_does_not_call_the_api() -> None:
    with serving() as (client, seen):
        response = client.get("/healthz")
    assert response.status_code == 200
    assert seen == []


def test_other_paths_and_methods_are_not_served() -> None:
    with serving() as (client, seen):
        assert client.get("/elsewhere").status_code == 404
        assert client.post("/mcp/", json=rpc("tools/list"), headers=MCP_HEADERS).status_code == 404
        assert client.get("/mcp", headers={"Accept": "text/event-stream"}).status_code == 405
    assert seen == []


def test_http_mode_refuses_a_held_api_key() -> None:
    config = Config.from_env(env={"TCKDB_BASE_URL": BASE_URL, "TCKDB_API_KEY": "tck_held"})
    with pytest.raises(ValueError, match="holds none"):
        create_app(config, HttpSettings.from_env({}))


def test_a_malformed_setting_is_refused_at_startup() -> None:
    with pytest.raises(ValueError, match="TCKDB_MCP_MAX_BODY_BYTES"):
        HttpSettings.from_env({"TCKDB_MCP_MAX_BODY_BYTES": "0"})
    with pytest.raises(ValueError, match="TCKDB_MCP_TRUSTED_PROXIES"):
        HttpSettings.from_env({"TCKDB_MCP_TRUSTED_PROXIES": "not-a-network"})


def test_the_cli_exits_with_the_message_when_a_key_is_held(monkeypatch: pytest.MonkeyPatch) -> None:
    from tckdb_mcp.server import main

    monkeypatch.setenv("TCKDB_API_KEY", "tck_held")
    with pytest.raises(SystemExit) as exit_info:
        main(["--http"])
    assert "holds none" in str(exit_info.value)


def test_the_shared_server_builder_registers_both_handlers_on_the_installed_sdk() -> None:
    """Fails under an SDK without ``Server.list_tools`` / ``call_tool`` (mcp 2.x)."""
    import mcp.types as types
    from tckdb_mcp.server import build_server

    server = build_server(lambda: (_ for _ in ()).throw(AssertionError("not called")))
    assert server.name == "tckdb-mcp"
    assert types.ListToolsRequest in server.request_handlers
    assert types.CallToolRequest in server.request_handlers


def test_a_declared_oversize_body_is_refused_without_reading_it() -> None:
    import asyncio

    config = Config.from_env(env={"TCKDB_BASE_URL": BASE_URL})
    app = create_app(config, HttpSettings.from_env({"TCKDB_MCP_MAX_BODY_BYTES": "2048"}))
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        raise AssertionError("the body must not be read once its declared length is over the cap")

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {
        "type": "http", "method": "POST", "path": "/mcp", "client": ("198.51.100.7", 1),
        "headers": [(b"content-length", b"999999"), (b"content-type", b"application/json")],
    }
    asyncio.run(app(scope, receive, send))
    assert sent[0]["status"] == 413
