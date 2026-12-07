"""Every GET an MCP tool sends names only query keys its operation declares.

The backend refuses a query key an operation does not declare (422 ``unknown_query_parameter``). Each tool is driven
through ``httpx.MockTransport`` with one optional argument at a time, and every captured query key is checked against
the operation's parameters in the OpenAPI golden.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

import httpx

from tckdb_mcp.config import Config
from tckdb_mcp.errors import MCPToolError
from tckdb_mcp.http_client import TCKDBHttpClient
from tckdb_mcp.server import dispatch_tool, list_tools_payload

_BASE = "http://127.0.0.1:8010/api/v1"
_EMPTY = {"request": {}, "review_summary": {"total": 0}, "records": [], "record": {}, "pagination": {}}
_MIN_GETS = 20
_MAX_REPAIRS = 4
_PREFIX_REFUSAL = re.compile(r"(?P<field>\w+) must (?:be a string )?start(?:ing)? with '(?P<prefix>\w+)'")


def _golden() -> dict[str, Any]:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "backend" / "tests" / "api" / "golden" / "openapi.json"
        if candidate.is_file():
            return json.loads(candidate.read_text(encoding="utf-8"))
    raise AssertionError("the OpenAPI golden was not found; this test must not pass vacuously")


def _declared_gets(spec: dict[str, Any]) -> list[tuple[re.Pattern[str], int, set[str]]]:
    return [
        (
            re.compile("^" + re.sub(r"\\\{[^}]*\\\}", "[^/]+", re.escape(path)) + "$"),
            path.count("{"),
            {p["name"] for p in item["get"].get("parameters", []) if p["in"] == "query"},
        )
        for path, item in spec["paths"].items()
        if "get" in item
    ]


def _keys_for(declared: list[tuple[re.Pattern[str], int, set[str]]], path: str) -> set[str] | None:
    """The keys of the operation a literal path names: a template-free path wins over a ``{param}`` sibling."""
    matches = [(templates, keys) for pattern, templates, keys in declared if pattern.match(path)]
    if not matches:
        return None
    fewest = min(templates for templates, _ in matches)
    return set().union(*(keys for templates, keys in matches if templates == fewest))


def _sample(schema: dict[str, Any]) -> Any:
    if "enum" in schema:
        return schema["enum"][0]
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), None)
    if kind == "integer":
        return max(schema.get("minimum", 1), 1)
    if kind == "number":
        return 1.5
    if kind == "boolean":
        return True
    if kind == "array":
        return [_sample(schema.get("items", {}))]
    if kind == "object":
        return {}
    return "spc_x" if schema.get("pattern") else "x"


def _argument_sets(schema: dict[str, Any]) -> list[dict[str, Any]]:
    properties = schema.get("properties", {})
    required = {name: _sample(properties.get(name, {})) for name in schema.get("required", [])}
    return [required, *({**required, name: _sample(prop)} for name, prop in properties.items() if name not in required)]


def _tool_gets() -> list[tuple[str, str, set[str]]]:
    gets: list[tuple[str, str, set[str]]] = []
    config = Config(
        base_url=_BASE, api_key=None, default_limit=25, max_limit=200, timeout_seconds=5.0
    )
    for tool in list_tools_payload():
        for arguments in _argument_sets(tool["inputSchema"]):
            seen: list[httpx.Request] = []

            def handler(request: httpx.Request) -> httpx.Response:
                seen.append(request)
                return httpx.Response(200, json=_EMPTY)

            client = TCKDBHttpClient(
                base_url=_BASE, api_key=None, timeout_seconds=5.0, transport=httpx.MockTransport(handler)
            )
            arguments = dict(arguments)
            for _ in range(_MAX_REPAIRS):
                try:
                    dispatch_tool(tool["name"], arguments, client, config)
                    break
                except MCPToolError as error:
                    # A ref handle must carry its prefix; the tool names the field and the prefix it wants.
                    wanted = _PREFIX_REFUSAL.search(str(error))
                    if wanted is None or wanted["field"] not in arguments:
                        break
                    arguments[wanted["field"]] = f"{wanted['prefix']}x"
                except (KeyError, TypeError, ValueError):
                    break  # the empty body is not a response the tool can shape; what it sent counts
            for request in seen:
                path = unquote(urlsplit(str(request.url)).path)
                if request.method == "GET" and path.startswith("/api/v1/"):
                    gets.append((tool["name"], path, set(request.url.params.keys())))
    return gets


def test_the_sweep_reaches_get_tools():
    """Kills: a sweep that passes because no tool was driven into a GET."""
    assert len(_tool_gets()) >= _MIN_GETS


def test_mcp_get_tools_send_only_declared_query_keys():
    """Kills: a tool sending a key its operation does not declare (the backend now answers 422)."""
    declared = _declared_gets(_golden())
    stray: list[str] = []
    for name, path, keys in _tool_gets():
        allowed = _keys_for(declared, path)
        assert allowed is not None, f"{name} sent GET {path}, which the OpenAPI golden does not declare"
        extra = keys - allowed
        if extra:
            stray.append(f"{name}: GET {path} sent {sorted(extra)}")
    assert stray == []


_DECLARED_FIXTURE = [
    (re.compile("^/x/search$"), 0, {"a"}),
    (re.compile("^/x/[^/]+$"), 1, {"a", "only_sibling"}),
]


def test_a_literal_path_is_judged_by_its_own_operation_not_a_template_sibling():
    """Kills: a key declared only on the ``{param}`` sibling being accepted for the literal ``/x/search`` path."""
    declared = _DECLARED_FIXTURE
    assert _keys_for(declared, "/x/search") == {"a"}
    assert _keys_for(declared, "/x/other") == {"a", "only_sibling"}
    assert _keys_for(declared, "/y") is None
