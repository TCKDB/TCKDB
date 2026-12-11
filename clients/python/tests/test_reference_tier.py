"""The reference-tier switch on the client.

Which routes take ``include_reference`` is read from the OpenAPI golden, never from a list kept here: a route that
gains the switch without a client argument fails these tests.
"""

from __future__ import annotations

import inspect
import json
import re
from typing import Any, get_origin, get_type_hints
from urllib.parse import urlsplit

import httpx
import pytest
import tckdb_client
from conftest import make_client
from tckdb_client import TCKDBClient, scientific_types
from tckdb_client._parity import COVERAGE, find_openapi_golden, load_openapi
from tckdb_client.errors import TCKDBError, TCKDBHTTPError

SWITCH = "include_reference"
CODE = "record_is_reference_tier"

SPE, RXE, NET, TSE = "spe_abc123def456", "rxe_abc123def456", "net_abc123def456", "tse_abc123def456"
_REFS = {
    "species_entry_ref": SPE,
    "reaction_entry_ref": RXE,
    "network_ref": NET,
    "transition_state_entry_ref": TSE,
}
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
_SINGLE = {
    "reference_conformer_ref": "cg_ref",
    "energy_kind": "electronic_energy",
    "certificate": "local_minimum_any_surface",
}
_COMPARE = {
    **_SINGLE,
    "pairing": "same_geometry",
    "candidate": {"level": {"level_of_theory_ref": "lot_cand"}},
    "reference": {"level": {"composite_scheme_ref": "csch_ref"}},
}
_STATMECH = {
    "intent": "qualify",
    "task": "within_basin_thermal",
    "observable": "entropy",
    "target": {
        "kind": "species_entry",
        "species_entry_ref": SPE,
        "scope": {"kind": "basin", "conformer_group_ref": "cg_abc123def456"},
        "isotope_convention": "entry_documented_masses",
        "electronic_scope": "entry_state",
        "stereochemical_scope": "entry_identity",
    },
    "conditions": {"temperature_domain_k": {"min": 298.15, "max": 500.0}},
}
_EXPORT_CHOICE = {
    "manifest": {"format": {"name": "network_selection_manifest", "version": 1}, "digest": {"algorithm": "sha256", "value": "0" * 64}},
    "node_ref": "nkdet_x",
    "representation_refs": ["nkin_a"],
}
#: Arguments a method needs that a sampled value cannot satisfy: bodies and ref-shaped questions.
_REQUIRED = {
    "compare_relative_conformer_energies": {**_COMPARE, "species_entry_ref": SPE},
    "export_selected_network_kinetics": {"network_ref": NET, **_EXPORT_CHOICE},
    "get_network_kinetics_selection_manifest": {"network_ref": NET, **_NETWORK_QUESTION},
    "select_network_kinetics": {"network_ref": NET, **_NETWORK_QUESTION},
    "get_reaction_kinetics_selection_manifest": {"reaction_entry_ref": RXE, **_REACTION_QUESTION},
    "select_reaction_kinetics": {"reaction_entry_ref": RXE, **_REACTION_QUESTION},
    "get_relative_conformer_energy_comparison_manifest": {**_COMPARE, "species_entry_ref": SPE},
    "get_relative_conformer_energy_manifest": {**_SINGLE, "species_entry_ref": SPE, "level_of_theory_ref": "lot_x"},
    "relative_conformer_energies": {**_SINGLE, "species_entry_ref": SPE, "level_of_theory_ref": "lot_x"},
    "get_species_thermo_selection_manifest": {"species_entry_ref": SPE, "target": {"kind": "equilibrium_ensemble"}},
    "select_species_thermo": {"species_entry_ref": SPE, "target": {"kind": "equilibrium_ensemble"}},
    "get_statmech_selection_manifest": {"request": _STATMECH},
    "select_statmech_models": {"request": _STATMECH},
}
_OK_BODY = {
    "request": {},
    "review_summary": {"total": 0},
    "records": [],
    "pagination": {"offset": 0, "limit": 1, "returned": 0, "total": 0, "mode": "cursor"},
    "next_cursor": None,
}


def _golden() -> dict:
    path = find_openapi_golden()
    assert path is not None, "the OpenAPI golden was not found; this test must not pass vacuously"
    return dict(load_openapi(path))


def _switch_entries() -> list:
    """The typed ledger entries whose operation declares ``include_reference``, read from the golden."""
    spec = _golden()
    entries = []
    for entry in COVERAGE:
        if entry.status != "typed":
            continue
        operation = spec["paths"][entry.path][entry.method.lower()]
        if SWITCH in {p["name"] for p in operation.get("parameters", []) if p["in"] == "query"}:
            entries.append(entry)
    return entries


def _methods() -> list[str]:
    return sorted({e.client_method for e in _switch_entries() if e.client_method})


def _iterators() -> list[str]:
    return sorted({e.iterator for e in _switch_entries() if e.iterator})


def _sample(name: str, parameter: inspect.Parameter) -> Any:
    if name in _REFS:
        return _REFS[name]
    annotation = str(parameter.annotation)
    if "bool" in annotation:
        return True
    if re.search(r"\bint\b", annotation):
        return 3
    if re.search(r"\bfloat\b", annotation):
        return 1.5
    if re.search(r"Mapping|dict", annotation):
        return {}
    if re.search(r"Sequence|list", annotation):
        return ["x"]
    return "x"


def _required(client: TCKDBClient, name: str) -> dict[str, Any]:
    if name in _REQUIRED:
        return dict(_REQUIRED[name])
    signature = inspect.signature(getattr(client, name))
    return {
        key: _sample(key, p)
        for key, p in signature.parameters.items()
        if p.default is inspect.Parameter.empty and p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)
    }


def _drive(name: str, **extra: Any) -> list[httpx.Request]:
    """Call one client method against a mock server and return the requests it sent."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_OK_BODY)

    client, _ = make_client(handler)
    arguments = {**_required(client, name), **extra}
    error: Exception | None = None
    try:
        result = getattr(client, name)(**arguments)
        if inspect.isgenerator(result):
            list(result)
    except (TCKDBError, KeyError, TypeError, ValueError) as exc:  # the request is what matters; a stub body may not parse
        error = exc
    assert seen, f"{name} sent no request ({error!r}); the test arguments need fixing"
    return seen


def _query(request: httpx.Request) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for key, value in httpx.QueryParams(urlsplit(str(request.url)).query).multi_items():
        result.setdefault(key, []).append(value)
    return result


def _body(request: httpx.Request) -> Any:
    return json.loads(request.content) if request.content else None


def test_the_golden_declares_the_switch_on_many_typed_operations():
    """Kills: a sweep that passes because it found no operation to check."""
    assert len(_switch_entries()) > 80
    assert len(_methods()) > 60
    assert len(_iterators()) > 15


@pytest.mark.parametrize("name", _methods())
def test_every_method_over_a_switch_route_takes_the_argument(name):
    """Kills: a method whose route declares ``include_reference`` and that has no argument for it."""
    parameter = inspect.signature(getattr(TCKDBClient, name)).parameters.get(SWITCH)
    assert parameter is not None, f"{name} has no {SWITCH} argument"
    assert parameter.default is None
    assert "bool" in str(parameter.annotation)


@pytest.mark.parametrize("name", _methods())
def test_the_switch_is_sent_only_when_set(name):
    """Kills: always sending ``include_reference=true`` (or sending it as null) when the caller said nothing."""
    unset = _drive(name)
    assert all(SWITCH not in _query(r) for r in unset), name
    explicit_none = _drive(name, include_reference=None)
    assert all(SWITCH not in _query(r) for r in explicit_none), name


@pytest.mark.parametrize("name", _methods())
def test_the_switch_rides_the_query_string_with_its_value(name):
    """Kills: dropping the switch, sending it in a POST body, or turning an explicit false into silence."""
    on = _drive(name, include_reference=True)
    assert [_query(r).get(SWITCH) for r in on][-1] == ["true"], name
    assert all(not isinstance(_body(r), dict) or SWITCH not in _body(r) for r in on), f"{name} put it in the body"
    off = _drive(name, include_reference=False)
    assert [_query(r).get(SWITCH) for r in off][-1] == ["false"], name


def test_the_by_ref_download_forwards_the_switch_too():
    """Kills: the digest-returning download dropping the switch its sibling forwards."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"x")

    client, _ = make_client(handler)
    client.download_artifact_with_digests("a" * 64, include_reference=True)
    assert _query(seen[-1])[SWITCH] == ["true"]


# ---------------------------------------------------------------------------
# Typed results
# ---------------------------------------------------------------------------

#: client alias -> the golden schema it describes.
_LIST_RESPONSES = {
    "ThermoSearchResponse": "ScientificThermoSearchResponse",
    "KineticsSearchResponse": "ScientificKineticsSearchResponse",
    "StatmechSearchResponse": "ScientificStatmechSearchResponse",
    "TransportSearchResponse": "ScientificTransportSearchResponse",
    "NetworkSolveSearchResponse": "ScientificNetworkSolveSearchResponse",
    "NetworkKineticsSearchResponse": "ScientificNetworkKineticsSearchResponse",
    "SpeciesThermoResponse": "ScientificSpeciesThermoResponse",
    "ReactionKineticsResponse": "ScientificReactionKineticsResponse",
    "SpeciesSearchResponse": "ScientificSpeciesSearchResponse",
    "SpeciesBrowseResponse": "ScientificSpeciesBrowseResponse",
    "SpeciesStructureSearchResponse": "ScientificSpeciesStructureSearchResponse",
    "ReactionSearchResponse": "ScientificReactionSearchResponse",
    "LiteratureRecordsResponse": "ScientificLiteratureRecordsResponse",
    "KineticsAnalyticsResponse": "KineticsAnalyticsResponse",
    "ThermoAnalyticsResponse": "ThermoAnalyticsResponse",
    "StatmechAnalyticsResponse": "StatmechAnalyticsResponse",
}
_DETAIL_RESPONSES = {"NetworkSolveDetailResponse": "ScientificNetworkSolveDetailResponse"}
#: Envelopes the server sends with no reference key at all: their routes accept the switch and count, but list nothing.
_PLAIN_RESPONSES = {
    "SpeciesObservationsResponse": "ScientificSpeciesObservationsResponse",
    "SpeciesCalculationsSearchResponse": "ScientificSpeciesCalculationsSearchResponse",
    "CalculationSearchResponse": "ScientificCalculationsSearchResponse",
    "NetworkSearchResponse": "ScientificNetworkSearchResponse",
    "ArtifactSearchResponse": "ScientificArtifactSearchResponse",
    "ConformerSearchResponse": "ScientificConformersSearchResponse",
    "TransitionStateSearchResponse": "ScientificTransitionStatesSearchResponse",
    "EnergyCorrectionSchemeSearchResponse": "ScientificEnergyCorrectionSchemeSearchResponse",
    "FrequencyScaleFactorSearchResponse": "ScientificFrequencyScaleFactorSearchResponse",
    "LevelOfTheorySearchResponse": "ScientificLevelOfTheorySearchResponse",
    "CalculationAnalyticsResponse": "CalculationAnalyticsResponse",
}
_REFERENCE_KEYS = {"reference_records", "reference_entries", "reference_record", "reference_pagination"}


def _hints(name: str) -> dict[str, Any]:
    typed = getattr(scientific_types, name)
    return get_type_hints(get_origin(typed) or typed, include_extras=True)


@pytest.mark.parametrize(
    ("typed", "schema"), sorted({**_LIST_RESPONSES, **_DETAIL_RESPONSES, **_PLAIN_RESPONSES}.items())
)
def test_a_typed_response_has_exactly_the_reference_keys_its_schema_has(typed, schema):
    """Kills: a typed result that cannot hold a reference key the server sends, or that declares one it never sends."""
    declared = _REFERENCE_KEYS & set(_golden()["components"]["schemas"][schema]["properties"])
    held = _REFERENCE_KEYS & set(_hints(typed))
    assert held == declared, f"{typed}: holds {sorted(held)}, the golden {schema} has {sorted(declared)}"


def test_the_reference_shape_check_has_both_kinds_of_envelope_to_compare():
    """Kills: an equality check that passes because every alias in it is plain, or none is."""
    schemas = _golden()["components"]["schemas"]
    assert all(_REFERENCE_KEYS & set(schemas[s]["properties"]) for s in _LIST_RESPONSES.values())
    assert not any(_REFERENCE_KEYS & set(schemas[s]["properties"]) for s in _PLAIN_RESPONSES.values())
    assert len(_PLAIN_RESPONSES) >= 10


def test_a_record_search_holds_reference_records_and_an_entry_search_holds_reference_entries():
    """Kills: the two keys being swapped, or one shape carrying both."""
    assert "reference_records" in _hints("ThermoSearchResponse")
    assert "reference_entries" not in _hints("ThermoSearchResponse")
    assert "reference_entries" in _hints("SpeciesSearchResponse")
    assert "reference_records" not in _hints("SpeciesSearchResponse")


def test_the_request_echo_carries_the_reference_tier_count():
    """Kills: dropping ``request.reference_tier`` from the typed echoes the golden gives it."""
    schemas = _golden()["components"]["schemas"]
    echo = schemas["app__schemas__reads__scientific_thermo_search__RequestEcho"]["properties"]
    assert "reference_tier" in echo and SWITCH in echo
    for name in ("ScientificRequestEcho", "AnalyticsRequestEcho"):
        hints = _hints(name)
        assert "reference_tier" in hints and SWITCH in hints, name
    tier = _hints("ReferenceTierEcho")
    assert set(tier) == set(schemas["ReferenceTierEcho"]["properties"])


def test_the_selection_and_export_results_hold_their_reference_tier_block():
    """Kills: a selection or export result that cannot hold the count the server returns."""
    block = set(_golden()["components"]["schemas"]["SelectionReferenceTier"]["properties"])
    assert set(_hints("SelectionReferenceTier")) == block
    for name in ("ThermoSelectionResponse", "KineticsSelectionResponse", "NetworkSelectionResponse",
                 "StatmechSelectionResponse", "NetworkSelectedKineticsExport"):
        assert "reference_tier" in _hints(name), name


def test_a_response_with_reference_keys_comes_back_whole():
    """Kills: the client dropping or merging the separate reference list."""
    body = {
        **_OK_BODY,
        "records": [{"thermo_ref": "thm_a"}],
        "reference_records": [{"thermo_ref": "thm_ref"}],
        "reference_pagination": {"offset": 0, "limit": 25, "returned": 1, "total": 1, "next_cursor": None},
        "request": {"reference_tier": {"not_shown": 1, "counted": "records", "include_with": "include_reference=true"}},
    }
    client, _ = make_client(lambda request: httpx.Response(200, json=body))
    result = client.search_thermo(species_entry_ref=SPE, include_reference=True)
    assert result["records"] == [{"thermo_ref": "thm_a"}]
    assert result["reference_records"] == [{"thermo_ref": "thm_ref"}]
    assert result["request"]["reference_tier"]["not_shown"] == 1


# ---------------------------------------------------------------------------
# The by-ref refusal
# ---------------------------------------------------------------------------

_REFUSAL = {
    "code": CODE,
    "detail": "network_solve nsolve_x is a reference-tier record",
    "context": {"record_type": "network_solve", "include_with": "include_reference=true"},
}


def test_a_reference_record_404_raises_the_typed_error():
    """Kills: the refusal surfacing as an untyped 404 the caller has to string-match."""
    client, _ = make_client(lambda request: httpx.Response(404, json=_REFUSAL))
    with pytest.raises(tckdb_client.TCKDBReferenceTierError) as raised:
        client.get_network_solve("nsolve_x")
    error = raised.value
    assert isinstance(error, TCKDBHTTPError) and error.status_code == 404
    assert error.code == CODE
    assert error.record_type == "network_solve"
    assert error.include_with == "include_reference=true"
    assert "include_reference=True" in str(error)


def test_another_404_stays_a_plain_http_error():
    """Kills: every 404 becoming the reference-tier error."""
    body = {"code": "network_solve_not_found", "detail": "no such solve", "context": {}}
    client, _ = make_client(lambda request: httpx.Response(404, json=body))
    with pytest.raises(TCKDBHTTPError) as raised:
        client.get_network_solve("nsolve_x")
    assert not isinstance(raised.value, tckdb_client.TCKDBReferenceTierError)
    assert raised.value.code == "network_solve_not_found"


def test_a_refusal_without_context_still_maps():
    """Kills: the typed error depending on a context the server may omit."""
    client, _ = make_client(lambda request: httpx.Response(404, json={"code": CODE, "detail": "x"}))
    with pytest.raises(tckdb_client.TCKDBReferenceTierError) as raised:
        client.get_network_solve("nsolve_x")
    assert raised.value.record_type is None
    assert raised.value.include_with == "include_reference=true"


def test_the_switch_serves_the_record_under_reference_record():
    """Kills: the by-ref getter dropping the switch that lifts the refusal."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"request": {}, "review_summary": {}, "record": None, "reference_record": {"ref": "nsolve_x"}})

    client, _ = make_client(handler)
    result = client.get_network_solve("nsolve_x", include_reference=True)
    assert _query(seen[0])[SWITCH] == ["true"]
    assert result["record"] is None and result["reference_record"] == {"ref": "nsolve_x"}


@pytest.mark.parametrize("name", ["get_network_solve", "evaluate_network_kinetics"])
def test_a_by_ref_getter_says_how_to_read_a_reference_record(name):
    """Kills: a getter whose docstring never says the 404 or the switch."""
    doc = inspect.getdoc(getattr(TCKDBClient, name)) or ""
    assert CODE in doc and "include_reference=True" in doc


def test_the_error_is_exported_and_documented():
    """Kills: a typed error a caller cannot import."""
    assert "TCKDBReferenceTierError" in tckdb_client.__all__
    assert issubclass(tckdb_client.TCKDBReferenceTierError, TCKDBHTTPError)


# ---------------------------------------------------------------------------
# include_reported is gone
# ---------------------------------------------------------------------------


def test_include_reported_is_removed_from_the_network_export():
    """Kills: the client still offering a field the server refuses as unknown."""
    assert "include_reported" not in inspect.signature(TCKDBClient.export_selected_network_kinetics).parameters
    assert "include_reported" not in _hints("NetworkSelectedKineticsExportRequest")
    body = _golden()["components"]["schemas"]["NetworkSelectedKineticsExportRequest"]["properties"]
    assert "include_reported" not in body
    assert "include_reported" not in inspect.getdoc(TCKDBClient.export_selected_network_kinetics)


# ---------------------------------------------------------------------------
# No method takes a switch its route lacks
# ---------------------------------------------------------------------------

#: Public helpers that reach the operation of the method they wrap.
_SIBLINGS = {"download_artifact_with_digests": "download_artifact"}


def test_no_client_method_takes_the_switch_on_a_route_that_does_not_declare_it():
    """Kills: ``include_reference`` on a method whose golden route has no such parameter (``me()`` is the example)."""
    spec = _golden()
    wearing = []
    offenders = []
    for name, function in inspect.getmembers(TCKDBClient, inspect.isfunction):
        if name.startswith("_") or SWITCH not in inspect.signature(function).parameters:
            continue
        wearing.append(name)
        entries = [e for e in COVERAGE if e.status == "typed" and e.client_method == _SIBLINGS.get(name, name)]
        if not entries:
            offenders.append(f"{name}: no typed route")
        for entry in entries:
            declared = {p["name"] for p in spec["paths"][entry.path][entry.method.lower()].get("parameters", []) if p["in"] == "query"}
            if SWITCH not in declared:
                offenders.append(f"{name}: {entry.method} {entry.path}")
    assert len(wearing) > 60, "the sweep found too few methods with the switch; it must not pass vacuously"
    assert not offenders, offenders


# ---------------------------------------------------------------------------
# The hint depends on the kind of route
# ---------------------------------------------------------------------------

_HEADER = "X-TCKDB-Record-Tier"


def test_the_hint_on_an_envelope_route_names_reference_record():
    """Kills: a hint that says where the record comes when the route puts it somewhere else."""
    client, _ = make_client(lambda request: httpx.Response(404, json=_REFUSAL))
    with pytest.raises(tckdb_client.TCKDBReferenceTierError) as raised:
        client.get_network_solve("nsolve_x")
    assert "reference_record" in str(raised.value) and _HEADER not in str(raised.value)


def test_the_hint_on_a_route_with_no_envelope_names_the_header_not_reference_record():
    """Kills: telling a caller of a route that answers in the normal body to look under ``reference_record``."""
    client, _ = make_client(lambda request: httpx.Response(404, json=_REFUSAL))
    with pytest.raises(tckdb_client.TCKDBReferenceTierError) as evaluated:
        client.evaluate_network_kinetics("nkin_x", temperature_k=300.0, pressure_bar=1.0)
    with pytest.raises(tckdb_client.TCKDBReferenceTierError) as legacy:
        client.get_json("/thermo/12")
    for error in (evaluated.value, legacy.value):
        assert _HEADER in str(error) and "reference_record" not in str(error)
        assert "include_reference=True" in str(error)


def _concrete(template: str) -> str:
    return re.sub(r"\{[^}]*\}", "x", template)


def _success(operation: dict) -> dict:
    return operation.get("responses", {}).get("200", {})


def test_the_hint_matches_what_the_golden_says_each_route_serves():
    """Kills: a hint that names the header on a route that serves ``reference_record``, or the reverse.

    A route declaring ``X-TCKDB-Record-Tier`` on its 200 serves the record in its normal body; one whose 200 schema
    has ``reference_record`` serves it there.
    """
    from tckdb_client.client import _reference_tier_hint

    spec = _golden()
    schemas = spec["components"]["schemas"]
    header_routes, body_routes = [], []
    for template, item in spec["paths"].items():
        operation = item.get("get")
        if operation is None:
            continue
        success = _success(operation)
        schema = success.get("content", {}).get("application/json", {}).get("schema", {}).get("$ref", "").split("/")[-1]
        if any(h.lower() == "x-tckdb-record-tier" for h in success.get("headers", {})):
            header_routes.append(template)
        if "reference_record" in schemas.get(schema, {}).get("properties", {}):
            body_routes.append(template)
    assert len(header_routes) >= 10 and len(body_routes) >= 4, "the sweep found too few routes; it must not pass vacuously"
    assert any(template.endswith("/evaluate") for template in header_routes)
    for template in header_routes:
        hint = _reference_tier_hint(_concrete(template))
        assert _HEADER in hint and "reference_record" not in hint, template
    for template in body_routes:
        hint = _reference_tier_hint(_concrete(template))
        assert "reference_record" in hint and _HEADER not in hint, template
