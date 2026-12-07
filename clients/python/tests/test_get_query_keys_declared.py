"""Every GET a typed client method sends names only query keys its operation declares.

The backend refuses a query key an operation does not declare (422 ``unknown_query_parameter``), so a typed method that
sends a stray key would break. Each method is driven through ``httpx.MockTransport`` with one optional argument at a
time, and every captured query key is checked against the operation's parameters in the OpenAPI golden.
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

import httpx
import pytest

from conftest import make_client
from tckdb_client._parity import COVERAGE, find_openapi_golden, load_openapi

_MIN_EXERCISED = 0.75
_EMPTY = {"request": {}, "review_summary": {"total": 0}, "records": [], "record": {}, "pagination": {}}
#: A passthrough for arbitrary filters: its keys are the caller's, and the backend names any misspelling.
_PASSTHROUGH = {"filters", "params", "kwargs"}


def _golden() -> dict:
    path = find_openapi_golden()
    assert path is not None, "the OpenAPI golden was not found; this test must not pass vacuously"
    return dict(load_openapi(path))


def _declared(spec: dict) -> dict[re.Pattern[str], set[str]]:
    declared: dict[re.Pattern[str], set[str]] = {}
    for path, item in spec["paths"].items():
        if "get" not in item:
            continue
        pattern = re.compile("^" + re.sub(r"\\\{[^}]*\\\}", "[^/]+", re.escape(path)) + "$")
        declared[pattern] = {p["name"] for p in item["get"].get("parameters", []) if p["in"] == "query"}
    return declared


def _sample(parameter: inspect.Parameter):
    annotation = str(parameter.annotation)
    default = parameter.default
    if isinstance(default, bool) or "bool" in annotation:
        return True
    if isinstance(default, int) or re.search(r"\bint\b", annotation):
        return 3
    if isinstance(default, float) or "float" in annotation:
        return 1.5
    if re.search(r"Sequence|list|tuple|Iterable", annotation):
        return ["x"]
    return "x"


def _required_args(signature: inspect.Signature) -> dict:
    return {
        name: _sample(p)
        for name, p in signature.parameters.items()
        if p.default is inspect.Parameter.empty and p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)
    }


def _drive(method_name: str) -> tuple[list[httpx.Request], int]:
    """Call the method once per optional argument; return the GET requests sent and how many calls sent any."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_EMPTY)

    client, _ = make_client(handler)
    method = getattr(client, method_name)
    signature = inspect.signature(method)
    required = _required_args(signature)
    optional = [
        name
        for name, p in signature.parameters.items()
        if name not in required
        and name not in _PASSTHROUGH
        and p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)
    ]
    sent = 0
    for extra in [None, *optional]:
        args = dict(required)
        if extra is not None:
            args[extra] = _sample(signature.parameters[extra])
        before = len(seen)
        try:
            method(**args)
        except Exception:  # noqa: BLE001 - a method may refuse a sample or fail to parse the empty body; what it sent counts
            pass
        sent += len(seen) > before
    return [r for r in seen if r.method == "GET"], sent


_TYPED_GETS = sorted(
    {e.client_method for e in COVERAGE if e.method == "GET" and e.status == "typed" and e.client_method}
)


def test_the_sweep_has_methods_to_drive():
    """Kills: a sweep that passes because the ledger lists no typed GET method."""
    assert len(_TYPED_GETS) > 30


def test_typed_get_methods_send_only_declared_query_keys():
    """Kills: a typed method sending a key its operation does not declare (the backend now answers 422)."""
    declared = _declared(_golden())
    stray: list[str] = []
    exercised = 0
    for name in _TYPED_GETS:
        requests, sent = _drive(name)
        exercised += bool(sent)
        for request in requests:
            url = urlsplit(str(request.url))
            path = unquote(url.path)
            keys = {k for k, _ in httpx.QueryParams(url.query).multi_items()}
            routes = [keys_ for pattern, keys_ in declared.items() if pattern.match(path)]
            assert routes, f"{name} sent GET {path}, which the OpenAPI golden does not declare"
            extra = keys - set().union(*routes)
            if extra:
                stray.append(f"{name}: GET {path} sent {sorted(extra)}")
    assert stray == []
    assert exercised / len(_TYPED_GETS) >= _MIN_EXERCISED, f"only {exercised} of {len(_TYPED_GETS)} methods were driven"
