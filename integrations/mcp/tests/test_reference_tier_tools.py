"""The reference-tier switch on the MCP tools.

Which routes take ``include_reference`` is read from the OpenAPI golden. A tool over such a route offers the switch
(default off), forwards it on the query string only when set, says how many reference records the read left out, and
returns reference items under their own key, never inside the main list.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx
import pytest

from tckdb_mcp.config import Config
from tckdb_mcp.errors import MCPToolError
from tckdb_mcp.http_client import TCKDBHttpClient
from tckdb_mcp.server import _render_tool_result, dispatch_tool, list_tools_payload

SWITCH = "include_reference"
NOTE = "reference_tier_note"
BASE = "http://127.0.0.1:8010/api/v1"
#: The one tool with no scientific route.
NO_ROUTE = {"tckdb_health"}

SPE, RXE, NET, TSE = "spe_01HZ5K9X2A", "rxe_01HZ5K9X2A", "net_01HZ5K9X2A", "tse_01HZ5K9X2A"
_NETWORK_QUESTION = {
    "coefficient_basis": "kernel",
    "temperature_min_k": 500.0,
    "temperature_max_k": 1500.0,
    "pressure_min_bar": 0.5,
    "pressure_max_bar": 5.0,
    "bath": {"components": [{"species_ref": "spe_abc"}]},
    "partition": {"retained": ["a" * 64]},
}
_REACTION_QUESTION = {
    "reactant_side": ["spe_h", "spe_ch4"],
    "target": {"kind": "whole_reaction"},
    "coefficient_basis": "elementary_coefficient",
    "temperature_min_k": 500.0,
    "temperature_max_k": 1500.0,
    "pressure": {"kind": "independent"},
}
#: Tools whose arguments a sampled value cannot satisfy.
_EXPLICIT: dict[str, dict[str, Any]] = {
    "tckdb_select_reaction_entry_kinetics": {"reaction_entry_ref": RXE, **_REACTION_QUESTION},
    "tckdb_select_network_kinetics": {"network_ref": NET, **_NETWORK_QUESTION},
    "tckdb_export_selected_network_kinetics": {
        "network_ref": NET,
        "manifest": {"format": {"name": "network_selection_manifest", "version": 1}, "digest": {"algorithm": "sha256", "value": "0" * 64}},
        "node_ref": "nkdet_x",
        "representation_refs": ["nkin_a"],
    },
    "tckdb_select_species_entry_thermo": {"species_entry_ref": SPE, "target": {"kind": "equilibrium_ensemble"}},
    "tckdb_select_statmech_models": {
        "intent": "qualify",
        "task": "within_basin_thermal",
        "observable": "entropy",
        "target": {
            "kind": "species_entry",
            "species_entry_ref": SPE,
            "scope": {"kind": "basin", "conformer_group_ref": "cg_01HZ5K9X2A"},
            "isotope_convention": "entry_documented_masses",
            "electronic_scope": "entry_state",
            "stereochemical_scope": "entry_identity",
        },
    },
    "tckdb_species_entry_relative_conformer_energies": {
        "species_entry_ref": SPE,
        "reference_conformer_ref": "cg_ref01",
        "energy_kind": "electronic_energy",
        "certificate": "local_minimum_any_surface",
        "level": {"level_of_theory_ref": "lot_abc01"},
    },
    "tckdb_compare_relative_conformer_energies": {
        "species_entry_ref": SPE,
        "reference_conformer_ref": "cg_ref01",
        "energy_kind": "zero_kelvin_energy",
        "certificate": "local_minimum_on_energy_surface",
        "candidate": {"level": {"level_of_theory_ref": "lot_cand1"}},
        "reference": {"level": {"composite_scheme_ref": "csch_ref1"}},
        "pairing": "same_basin",
    },
}
_PREFIX_REFUSAL = re.compile(r"(?P<field>\w+) must (?:be a string )?start(?:ing)? with '(?P<prefix>\w+)'")
_EMPTY = {"request": {}, "review_summary": {"total": 0}, "records": [], "record": {}, "pagination": {}}


def _golden() -> dict[str, Any]:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "backend" / "tests" / "api" / "golden" / "openapi.json"
        if candidate.is_file():
            return json.loads(candidate.read_text(encoding="utf-8"))
    raise AssertionError("the OpenAPI golden was not found; this test must not pass vacuously")


def _config() -> Config:
    return Config(base_url=BASE, api_key=None, default_limit=25, max_limit=200, timeout_seconds=5.0)


def _client(handler) -> TCKDBHttpClient:
    return TCKDBHttpClient(base_url=BASE, api_key=None, timeout_seconds=5.0, transport=httpx.MockTransport(handler))


def _recorder(answer: Any = None, status: int = 200):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=_EMPTY if answer is None else answer)

    return seen, handler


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


def _argument_sets(tool: dict[str, Any]) -> list[dict[str, Any]]:
    if tool["name"] in _EXPLICIT:
        return [dict(_EXPLICIT[tool["name"]])]
    schema = tool["inputSchema"]
    properties = schema.get("properties", {})
    required = {name: _sample(properties.get(name, {})) for name in schema.get("required", [])}
    return [
        required,
        *({**required, name: _sample(prop)} for name, prop in properties.items() if name not in required and name != SWITCH),
    ]


def _drive(tool: dict[str, Any], **extra: Any) -> list[httpx.Request]:
    """Every request the tool sends over a few valid-looking calls, each carrying ``extra``."""
    sent: list[httpx.Request] = []
    for arguments in _argument_sets(tool):
        seen, handler = _recorder()
        arguments = {**arguments, **extra}
        for _ in range(4):
            try:
                dispatch_tool(tool["name"], arguments, _client(handler), _config())
                break
            except MCPToolError as error:
                wanted = _PREFIX_REFUSAL.search(str(error))
                if wanted is None or wanted["field"] not in arguments:
                    break
                arguments[wanted["field"]] = f"{wanted['prefix']}x"
            except (KeyError, TypeError, ValueError):
                break  # the stub body is not one the tool can shape; what it sent counts
        sent.extend(seen)
    return sent


def _declared(spec: dict[str, Any], method: str, path: str) -> set[str] | None:
    """The query keys of the golden operation a literal request path names (a template-free path wins)."""
    best: tuple[int, set[str]] | None = None
    for template, item in spec["paths"].items():
        if method.lower() not in item:
            continue
        pattern = "^" + re.sub(r"\\\{[^}]*\\\}", "[^/]+", re.escape(template)) + "$"
        if re.match(pattern, path):
            keys = {p["name"] for p in item[method.lower()].get("parameters", []) if p["in"] == "query"}
            if best is None or template.count("{") < best[0]:
                best = (template.count("{"), keys)
    return None if best is None else best[1]


_TOOLS = [t for t in list_tools_payload() if t["name"] not in NO_ROUTE]


def test_there_are_tools_to_check():
    """Kills: a sweep that passes because no tool was found."""
    assert len(_TOOLS) > 35


@pytest.mark.parametrize("tool", _TOOLS, ids=lambda t: t["name"])
def test_a_tool_over_a_switch_route_offers_the_switch_default_off(tool):
    """Kills: a tool whose route declares ``include_reference`` and that gives the agent no way to pass it."""
    spec = _golden()
    requests = _drive(tool)
    assert requests, f"{tool['name']} sent no request; the test arguments need fixing"
    for request in requests:
        keys = _declared(spec, request.method, unquote(request.url.path))
        assert keys is not None, f"{tool['name']} sent {request.method} {request.url.path}, which the golden lacks"
        assert SWITCH in keys, f"the golden route of {tool['name']} no longer declares {SWITCH}"
    schema = tool["inputSchema"]["properties"].get(SWITCH)
    assert schema is not None, f"{tool['name']} has no {SWITCH} property"
    assert schema["type"] == "boolean" and schema["default"] is False
    assert "reference" in schema["description"]
    assert tool["inputSchema"]["additionalProperties"] is False


@pytest.mark.parametrize("tool", _TOOLS, ids=lambda t: t["name"])
def test_the_switch_is_sent_only_when_the_agent_sets_it(tool):
    """Kills: always sending ``include_reference=true``, or sending it when the agent said nothing."""
    assert all(SWITCH not in r.url.params for r in _drive(tool))
    on = _drive(tool, include_reference=True)
    assert on and all(r.url.params.get(SWITCH) == "true" for r in on), tool["name"]
    for request in on:
        body = json.loads(request.content) if request.content else {}
        assert SWITCH not in body, f"{tool['name']} put the switch in the body"


@pytest.mark.parametrize("tool", _TOOLS, ids=lambda t: t["name"])
def test_a_non_boolean_switch_is_refused_before_any_request(tool):
    """Kills: forwarding whatever the agent typed (``"yes"``, ``1``) as the switch."""
    seen, handler = _recorder()
    arguments = {**_argument_sets(tool)[-1], SWITCH: "yes"}
    with pytest.raises(MCPToolError) as raised:
        dispatch_tool(tool["name"], arguments, _client(handler), _config())
    assert raised.value.code == "invalid_input" and SWITCH in raised.value.detail
    assert seen == []


def test_the_health_tool_is_not_given_a_switch():
    """Kills: a switch on a tool that reads no record."""
    (health,) = [t for t in list_tools_payload() if t["name"] in NO_ROUTE]
    assert SWITCH not in health["inputSchema"]["properties"]


def test_every_tool_description_says_what_the_switch_does():
    """Kills: a description that leaves the agent unaware of the wall."""
    for tool in _TOOLS:
        assert SWITCH in tool["description"], tool["name"]
    selecting = [t for t in _TOOLS if t["name"].startswith(("tckdb_select_", "tckdb_export_selected_"))]
    assert selecting
    for tool in selecting:
        assert "never considers" in tool["description"], tool["name"]


# ---------------------------------------------------------------------------
# What the agent is told
# ---------------------------------------------------------------------------

_THERMO = {"thermo_ref": "thm_a"}
_REFERENCE_THERMO = {"thermo_ref": "thm_ref"}


def _thermo_answer(*, not_shown: int | None = None, counted: str = "records", listed: bool = False) -> dict[str, Any]:
    request: dict[str, Any] = {"filter": {}}
    if not_shown is not None:
        request["reference_tier"] = {"not_shown": not_shown, "counted": counted, "include_with": "include_reference=true"}
    answer: dict[str, Any] = {
        **_EMPTY,
        "request": request,
        "records": [_THERMO],
        "pagination": {"offset": 0, "limit": 25, "returned": 1, "total": 1},
    }
    if listed:
        answer["reference_records"] = [_REFERENCE_THERMO]
        answer["reference_pagination"] = {"offset": 0, "limit": 25, "returned": 1, "total": 1, "next_cursor": None}
    return answer


def _search_thermo(answer: dict[str, Any], **extra: Any) -> tuple[dict[str, Any], list[httpx.Request]]:
    seen, handler = _recorder(answer)
    result = dispatch_tool("tckdb_search_thermo", {"species_entry_ref": SPE, **extra}, _client(handler), _config())
    return result, seen


def test_the_default_call_states_the_count_and_lists_no_reference_item():
    """Kills: a default read that is silent about what the wall left out, or that lists reference items."""
    result, seen = _search_thermo(_thermo_answer(not_shown=3))
    assert result[NOTE] == "3 reference records not shown; pass include_reference to list them"
    assert "reference_records" not in result and "reference_entries" not in result
    assert result["records"] == [_THERMO]
    assert SWITCH not in seen[0].url.params
    assert "3 reference records not shown" in _render_tool_result(result)


def test_one_record_is_singular_and_an_entry_count_says_entries():
    """Kills: a count sentence that ignores what ``counted`` says it counts."""
    one, _ = _search_thermo(_thermo_answer(not_shown=1))
    assert one[NOTE] == "1 reference record not shown; pass include_reference to list them"
    entries, _ = _search_thermo(_thermo_answer(not_shown=2, counted="entries"))
    assert entries[NOTE] == "2 reference entries not shown; pass include_reference to list them"


@pytest.mark.parametrize("answer", [_thermo_answer(), _thermo_answer(not_shown=0)], ids=["no block", "zero"])
def test_no_count_no_note(answer):
    """Kills: a note on a read that left nothing out."""
    result, _ = _search_thermo(answer)
    assert NOTE not in result
    assert result == answer


def test_with_the_switch_reference_items_come_under_their_own_key():
    """Kills: reference items merged into ``records``, or the separate list dropped."""
    answer = _thermo_answer(not_shown=1, listed=True)
    result, seen = _search_thermo(answer, include_reference=True)
    assert seen[0].url.params[SWITCH] == "true"
    assert result["records"] == [_THERMO]
    assert result["reference_records"] == [_REFERENCE_THERMO]
    assert _REFERENCE_THERMO not in result["records"]
    assert result["pagination"]["total"] == 1
    assert result[NOTE] == "1 reference record listed under reference_records, apart from records"


def test_reference_entries_of_a_species_search_keep_their_own_key():
    """Kills: the entry list being renamed or folded into ``records`` by the tool."""
    answer = {
        **_EMPTY,
        "request": {"reference_tier": {"not_shown": 1, "counted": "entries"}},
        "records": [{"species_ref": "spc_a"}],
        "reference_entries": [{"species_ref": "spc_ref"}],
        "reference_pagination": {"offset": 0, "limit": 25, "returned": 1, "total": 1},
    }
    seen, handler = _recorder(answer)
    result = dispatch_tool("tckdb_search_species", {"formula": "CH4", SWITCH: True}, _client(handler), _config())
    assert result["records"] == [{"species_ref": "spc_a"}]
    assert result["reference_entries"] == [{"species_ref": "spc_ref"}]
    assert result[NOTE] == "1 reference entry listed under reference_entries, apart from records"


def test_a_selection_says_it_never_considers_reference_records():
    """Kills: a selection note that tells the agent the switch would list what a selection never ranks."""
    answer = {"outcome": "no_eligible_candidate", "reference_tier": {"not_shown": 2, "counted": "records", "include_reference": "not_applicable"}}
    seen, handler = _recorder(answer)
    args = {"species_entry_ref": SPE, "target": {"kind": "equilibrium_ensemble"}}
    result = dispatch_tool("tckdb_select_species_entry_thermo", args, _client(handler), _config())
    assert result[NOTE].startswith("2 reference records not shown; a selection never considers them")
    assert "pass include_reference" not in result[NOTE]


def test_a_note_never_overwrites_a_server_field():
    """Kills: the added note replacing a field of the server's envelope."""
    answer = {**_thermo_answer(not_shown=3), NOTE: "server text"}
    result, _ = _search_thermo(answer)
    assert result[NOTE] == "server text"


# ---------------------------------------------------------------------------
# The by-ref refusal
# ---------------------------------------------------------------------------

_REFUSAL = {
    "code": "record_is_reference_tier",
    "detail": "statmech sm_x is a reference-tier record",
    "context": {"record_type": "statmech", "include_with": "include_reference=true"},
}


def test_a_by_ref_refusal_gives_the_servers_message_and_the_hint():
    """Kills: a refusal that crashes the tool, or drops the server's message, or never says what to pass."""
    seen, handler = _recorder(_REFUSAL, status=404)
    with pytest.raises(MCPToolError) as raised:
        dispatch_tool("tckdb_statmech_detail", {"statmech_ref": "sm_x"}, _client(handler), _config())
    error = raised.value
    assert error.code == "record_is_reference_tier" and error.http_status == 404
    assert "statmech sm_x is a reference-tier record" in error.detail
    assert "include_reference=true" in error.detail
    text = _render_tool_result(error)
    payload = json.loads(text)["error"]
    assert "include_reference=true" in payload["detail"] and payload["context"]["record_type"] == "statmech"


def test_another_404_gets_no_hint():
    """Kills: the hint on every not-found."""
    body = {"code": "statmech_not_found", "detail": "no such record", "context": {}}
    seen, handler = _recorder(body, status=404)
    with pytest.raises(MCPToolError) as raised:
        dispatch_tool("tckdb_statmech_detail", {"statmech_ref": "sm_x"}, _client(handler), _config())
    assert SWITCH not in raised.value.detail


def test_the_switch_serves_the_record_under_reference_record():
    """Kills: the by-ref tool dropping the switch that lifts the refusal."""
    answer = {"request": {}, "review_summary": {}, "record": None, "reference_record": {"statmech_ref": "sm_x"}}
    seen, handler = _recorder(answer)
    result = dispatch_tool("tckdb_statmech_detail", {"statmech_ref": "sm_x", SWITCH: True}, _client(handler), _config())
    assert seen[0].url.params[SWITCH] == "true"
    assert result["record"] is None and result["reference_record"] == {"statmech_ref": "sm_x"}
    assert result[NOTE] == "this is a reference-tier record, listed under reference_record and not under record"


def test_a_partial_reference_list_says_how_many_exist():
    """Kills: a note that claims the whole reference list is shown when only a page is."""
    answer = _thermo_answer(not_shown=5, listed=True)
    answer["reference_pagination"]["total"] = 5
    result, _ = _search_thermo(answer, include_reference=True)
    assert result[NOTE] == "1 of 5 reference records listed under reference_records, apart from records"
