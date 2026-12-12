"""``review.rests_on`` on the product tools: passed through unchanged, and said in each description.

The fixtures are inline: a badge whose required source is withdrawn, naming the withdrawing roots.
"""

from __future__ import annotations

import copy
import json
from typing import Any

import httpx
import pytest
from tckdb_mcp.config import Config
from tckdb_mcp.http_client import TCKDBHttpClient
from tckdb_mcp.server import dispatch_tool, list_tools_payload

BASE = "http://127.0.0.1:8010/api/v1"

REST_SON = {
    "required": {"approved": 1, "under_review": 0, "not_reviewed": 0, "rejected": 1, "deprecated": 0, "withheld": 1},
    "identities": {"approved": 2, "under_review": 0, "not_reviewed": 0, "rejected": 0, "deprecated": 0, "withheld": 0},
    "not_approved_required": 1,
    "sources_withdrawn": True,
    "withdrawn_roots": [
        {"ref": "calc_01HZ5K9X2A", "kind": "calculation", "status": "rejected", "direct": False},
        {"ref": "spe_01HZ5K9X2A", "kind": "species_entry", "status": "deprecated", "direct": True},
    ],
}
#: What a curated read sends for a withdrawn record: the flag, and no roots.
CURATED_REST_SON = {**REST_SON, "withdrawn_roots": []}

#: tool -> (the product key a record carries its badge under, a minimal valid call).
PRODUCT_TOOLS: dict[str, tuple[str, dict[str, Any]]] = {
    "tckdb_get_species_entry_thermo": ("thermo", {"species_entry_ref": "spe_01HZ5K9X2A"}),
    "tckdb_search_thermo": ("thermo", {"species_entry_ref": "spe_01HZ5K9X2A"}),
    "tckdb_get_reaction_entry_kinetics": ("kinetics", {"reaction_entry_ref": "rxe_01HZ5K9X2A"}),
    "tckdb_search_kinetics": ("kinetics", {"reaction_entry_ref": "rxe_01HZ5K9X2A"}),
    "tckdb_statmech_search": ("statmech", {"species_entry_ref": "spe_01HZ5K9X2A"}),
    "tckdb_statmech_detail": ("statmech", {"statmech_ref": "sm_01HZ5K9X2A"}),
    "tckdb_transport_search": ("transport", {"species_entry_ref": "spe_01HZ5K9X2A"}),
    "tckdb_transport_detail": ("transport", {"transport_ref": "trn_01HZ5K9X2A"}),
    "tckdb_network_solve_search": ("network_solve", {"network_ref": "net_01HZ5K9X2A"}),
    "tckdb_network_solve_detail": ("network_solve", {"network_solve_ref": "nsolve_01HZ5K9X2A"}),
}
#: Tools over routes that carry no product badge.
OTHER_TOOLS = ["tckdb_search_species", "tckdb_calculation_search", "tckdb_health", "tckdb_literature_records"]


def _config() -> Config:
    return Config(base_url=BASE, api_key=None, default_limit=25, max_limit=200, timeout_seconds=5.0)


def _body(key: str, rests_on: dict[str, Any] = REST_SON) -> dict[str, Any]:
    badge = {"status": "approved", "reviewer_kind": "human", "evidence_gaps": [], "rests_on": copy.deepcopy(rests_on)}
    record = {key: {"review": badge}}
    return {
        "request": {},
        "review_summary": {"total": 1},
        "records": [record],
        "record": record,
        "pagination": {"offset": 0, "limit": 1, "returned": 1, "total": 1},
    }


def _found(value: Any) -> list[Any]:
    """Every ``rests_on`` in a result, wherever it sits."""
    if isinstance(value, dict):
        own = [value["rests_on"]] if "rests_on" in value else []
        return own + [hit for v in value.values() for hit in _found(v)]
    if isinstance(value, list):
        return [hit for v in value for hit in _found(v)]
    return []


def _description(name: str) -> str:
    (tool,) = [t for t in list_tools_payload() if t["name"] == name]
    return tool["description"]


def _call(name: str, body: dict[str, Any]) -> tuple[Any, list[httpx.Request]]:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json=body)

    client = TCKDBHttpClient(base_url=BASE, api_key=None, timeout_seconds=5.0, transport=httpx.MockTransport(handler))
    return dispatch_tool(name, dict(PRODUCT_TOOLS[name][1]), client, _config()), sent


@pytest.mark.parametrize("name", sorted(PRODUCT_TOOLS))
def test_a_product_tool_returns_rests_on_unchanged(name):
    """Kills: a tool that reshapes the review badge and drops or rewrites ``rests_on`` or ``withdrawn_roots``."""
    key = PRODUCT_TOOLS[name][0]
    body = _body(key)
    result, sent = _call(name, body)

    assert sent, f"{name} sent no request"
    found = _found(result)
    assert found, f"{name} returned no rests_on"
    assert all(hit == REST_SON for hit in found)
    assert [root["direct"] for root in found[0]["withdrawn_roots"]] == [False, True]
    assert json.dumps(found[0], sort_keys=True) == json.dumps(REST_SON, sort_keys=True)


@pytest.mark.parametrize("name", sorted(PRODUCT_TOOLS))
def test_a_curated_badge_keeps_the_flag_and_its_empty_roots(name):
    """Kills: a tool that fills the roots in, or drops the flag, when the server sent no roots."""
    result, _ = _call(name, _body(PRODUCT_TOOLS[name][0], CURATED_REST_SON))

    found = _found(result)
    assert found and all(hit == CURATED_REST_SON for hit in found)
    assert found[0]["sources_withdrawn"] is True and found[0]["withdrawn_roots"] == []


@pytest.mark.parametrize("name", sorted(PRODUCT_TOOLS))
def test_a_product_tool_description_says_what_rests_on_means(name):
    """Kills: a tool that returns ``rests_on`` and gives the agent no way to read it."""
    text = _description(name)
    assert "rests_on" in text and "sources_withdrawn" in text and "withdrawn_roots" in text
    assert "rejected" in text and "deprecated" in text and "direct" in text
    assert "stands" in text and "above" in text
    assert "curated" in text and "no roots" in text


@pytest.mark.parametrize("name", OTHER_TOOLS)
def test_a_tool_with_no_product_badge_does_not_carry_the_sentence(name):
    """Kills: the sentence added to every tool instead of the ten over a badge."""
    assert "sources_withdrawn" not in _description(name)


def test_the_catalogue_check_has_tools_on_both_sides():
    """Kills: a sweep that passes because a listed name no longer exists."""
    names = {t["name"] for t in list_tools_payload()}
    assert set(PRODUCT_TOOLS) <= names
    assert set(OTHER_TOOLS) <= names


def test_no_tool_targets_the_record_source_tasks():
    """Kills: a curator route reaching the read-only server."""
    for tool in list_tools_payload():
        text = json.dumps(tool)
        assert "record-source-task" not in text and "record_source_task" not in text, tool["name"]
