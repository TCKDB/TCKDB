"""The curator methods over ``/record-source-tasks``: list, read and resolve a withdrawn-source task.

A rejected source withdraws the records that rest on it through the chain; a deprecated one withdraws only its direct
dependents. A curator answers each task with an outcome: ``stands`` or ``affected``.
"""

from __future__ import annotations

import inspect
import json
from typing import Any, get_type_hints
from urllib.parse import parse_qs, quote, urlsplit

import httpx
import pytest
import tckdb_client
from conftest import make_client
from tckdb_client import TCKDBClient, curation_types
from tckdb_client._parity import COVERAGE_BY_OPERATION, find_openapi_golden, load_openapi
from tckdb_client.errors import (
    TCKDBAuthenticationError,
    TCKDBForbiddenError,
    TCKDBHTTPError,
    TCKDBValidationError,
)

TASK = {
    "task_ref": "rstk_abc123def456",
    "record_type": "thermo",
    "record_ref": "thm_abc123def456",
    "source_type": "calculation",
    "source_ref": "calc_abc123def456",
    "source_status_at_open": "approved",
    "source_status_now": "rejected",
    "state": "open",
    "opened_at": "2026-01-01T00:00:00Z",
    "resolved_at": None,
    "resolution_note": None,
    "outcome": None,
}
PAGE = {"items": [TASK], "total": 1, "skip": 0, "limit": 50}
METHODS = {
    "list_record_source_tasks": ("GET", "/api/v1/record-source-tasks"),
    "get_record_source_task": ("GET", "/api/v1/record-source-tasks/{task_ref}"),
    "resolve_record_source_task": ("POST", "/api/v1/record-source-tasks/{task_ref}/resolve"),
}


def _path(request: Any) -> str:
    return urlsplit(request.url).path


def _query(request: Any) -> dict[str, list[str]]:
    return parse_qs(urlsplit(request.url).query)


def _ok(body: Any, status: int = 200):
    return lambda request: httpx.Response(status, json=body)


def test_list_without_arguments_sends_no_query():
    client, recorder = make_client(_ok(PAGE))

    assert client.list_record_source_tasks() == PAGE
    (sent,) = recorder.requests
    assert sent.method == "GET"
    assert _path(sent).endswith("/api/v1/record-source-tasks")
    assert urlsplit(sent.url).query == ""


def test_list_sends_only_the_arguments_that_are_set():
    client, recorder = make_client(_ok(PAGE))

    client.list_record_source_tasks(state="resolved", offset=0, limit=5)
    client.list_record_source_tasks(limit=7)

    first, second = recorder.requests
    assert _query(first) == {"state": ["resolved"], "offset": ["0"], "limit": ["5"]}
    assert _query(second) == {"limit": ["7"]}


def test_get_reads_one_task_by_its_quoted_ref():
    resolved = {**TASK, "state": "resolved", "outcome": "stands"}
    client, recorder = make_client(_ok(resolved))

    assert client.get_record_source_task("rstk_abc123def456") == resolved
    client.get_record_source_task("odd/ref?x")

    first, second = recorder.requests
    assert first.method == "GET"
    assert _path(first).endswith("/api/v1/record-source-tasks/rstk_abc123def456")
    assert _path(second).endswith(f"/api/v1/record-source-tasks/{quote('odd/ref?x', safe='')}")


def test_resolve_posts_exactly_the_outcome():
    answer = {**TASK, "state": "resolved", "outcome": "stands"}
    client, recorder = make_client(_ok(answer))

    assert client.resolve_record_source_task("rstk_abc123def456", "stands") == answer
    (sent,) = recorder.requests
    assert sent.method == "POST"
    assert _path(sent).endswith("/api/v1/record-source-tasks/rstk_abc123def456/resolve")
    assert json.loads(sent.content) == {"outcome": "stands"}


def test_resolve_sends_the_note_only_when_given():
    client, recorder = make_client(_ok(TASK))

    client.resolve_record_source_task("rstk_abc", "affected", note="checked the log")
    client.resolve_record_source_task("rstk_abc", "affected", note=None)

    first, second = recorder.requests
    assert json.loads(first.content) == {"outcome": "affected", "note": "checked the log"}
    assert json.loads(second.content) == {"outcome": "affected"}


def test_resolve_requires_an_outcome_with_no_default():
    parameter = inspect.signature(TCKDBClient.resolve_record_source_task).parameters["outcome"]
    assert parameter.default is inspect.Parameter.empty
    with pytest.raises(TypeError):
        TCKDBClient.resolve_record_source_task(object(), "rstk_abc")  # type: ignore[call-arg]


@pytest.mark.parametrize("outcome", ["maybe", "", "STANDS", None, 1])
def test_resolve_refuses_an_unknown_outcome_before_any_request(outcome):
    client, recorder = make_client(_ok(TASK))

    with pytest.raises(ValueError):
        client.resolve_record_source_task("rstk_abc", outcome)  # type: ignore[arg-type]
    assert recorder.requests == []


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (422, {"code": "handle_type_mismatch", "detail": "handle_type_mismatch"}, TCKDBValidationError),
        (422, {"detail": [{"loc": ["body", "outcome"], "msg": "Field required", "type": "missing"}]}, TCKDBValidationError),
        (403, {"detail": "curator role required"}, TCKDBForbiddenError),
        (404, {"code": "handle_not_found", "detail": "handle_not_found"}, TCKDBHTTPError),
    ],
)
def test_the_servers_refusals_of_resolve_are_raised(status, body, error):
    client, _ = make_client(lambda request: httpx.Response(status, json=body))

    with pytest.raises(error) as raised:
        client.resolve_record_source_task("rstk_abc", "stands")
    assert raised.value.status_code == status
    if "code" in body:
        assert raised.value.code == body["code"]


@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.list_record_source_tasks(),
        lambda c: c.get_record_source_task("rstk_abc"),
        lambda c: c.resolve_record_source_task("rstk_abc", "stands"),
    ],
    ids=sorted(METHODS),
)
def test_every_method_needs_an_api_key(call):
    client, recorder = make_client(_ok(PAGE), api_key=None)

    with pytest.raises(TCKDBAuthenticationError):
        call(client)
    assert recorder.requests == []


def test_the_results_are_annotated_with_the_curation_types():
    hints = {name: get_type_hints(getattr(TCKDBClient, name))["return"] for name in METHODS}
    assert hints["list_record_source_tasks"] is curation_types.RecordSourceTaskPage
    assert hints["get_record_source_task"] is curation_types.RecordSourceTask
    assert hints["resolve_record_source_task"] is curation_types.RecordSourceTask


def test_the_routes_are_typed_in_the_parity_ledger():
    for name, (method, path) in METHODS.items():
        entry = COVERAGE_BY_OPERATION[(method, path)]
        assert entry.status == "typed", name
        assert entry.client_method == name
        assert entry.iterator is None


# ---------------------------------------------------------------------------
# Typed shapes, read from the OpenAPI golden
# ---------------------------------------------------------------------------

#: Keys the client types that the golden of an older server does not declare yet.
_PINNED_EXTRAS = {"RecordSourceTask": {"outcome"}}
_TODAY = {
    "RecordSourceTask": {
        "task_ref", "record_type", "record_ref", "source_type", "source_ref", "source_status_at_open",
        "source_status_now", "state", "opened_at", "resolved_at", "resolution_note",
    },
}


def _schema(name: str) -> set[str]:
    path = find_openapi_golden()
    assert path is not None, "the OpenAPI golden was not found; this test must not pass vacuously"
    return set(load_openapi(path)["components"]["schemas"][name]["properties"])


def test_the_task_type_holds_every_key_the_golden_task_has_and_the_pinned_outcome():
    hints = set(get_type_hints(curation_types.RecordSourceTask))
    golden = _schema("RecordSourceTaskRead")
    assert _TODAY["RecordSourceTask"] <= golden
    assert _TODAY["RecordSourceTask"] <= hints
    assert hints - golden <= _PINNED_EXTRAS["RecordSourceTask"] | (golden - hints)
    assert "outcome" in hints


def test_the_page_type_holds_the_envelope_the_golden_declares():
    golden = _schema("PaginatedResponse_RecordSourceTaskRead_")
    assert set(get_type_hints(curation_types.RecordSourceTaskPage)) == golden


def test_the_types_are_exported_from_the_package():
    for name in ("RecordSourceTask", "RecordSourceTaskPage"):
        assert name in tckdb_client.__all__
        assert getattr(tckdb_client, name) is getattr(curation_types, name)
