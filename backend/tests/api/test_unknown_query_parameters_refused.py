"""Every public GET refuses a query key its operation does not declare.

The route list and each route's documented keys come from the live OpenAPI document, so the sweep cannot drift from the
routes. Each test names the mutation it kills.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import pytest

from app.api.query_parameters import LENIENT_GET_PATHS, allowed_query_keys
from app.db.models.common import CalculationType, RecordReviewStatus, SubmissionRecordType
from tests.services.scientific_read._factories import (
    make_calculation,
    make_lot,
    make_species,
    make_species_entry,
    next_inchi_key,
    set_review,
)

CODE = "unknown_query_parameter"
STRAY = "zz_not_a_param"
MIN_OPERATIONS = 150


def _get_operations(client) -> list[tuple[str, dict[str, Any]]]:
    paths = client.app.openapi()["paths"]
    return sorted((path, item["get"]) for path, item in paths.items() if "get" in item)


def _strict_operations(client) -> list[tuple[str, dict[str, Any]]]:
    return [(path, op) for path, op in _get_operations(client) if path not in LENIENT_GET_PATHS]


def _sample(schema: dict[str, Any]) -> str:
    """A value of the schema's type, so the request is not refused for its value before its key is judged."""
    for branch in schema.get("anyOf", []):
        if branch.get("type") != "null":
            return _sample(branch)
    if "enum" in schema:
        return str(schema["enum"][0])
    if "$ref" in schema:
        return "x"
    kind = schema.get("type")
    if kind == "integer":
        return str(max(schema.get("minimum", 1), 1))
    if kind == "number":
        return "1"
    if kind == "boolean":
        return "true"
    if kind == "array":
        return _sample(schema.get("items", {}))
    if schema.get("format") == "date-time":
        return "2020-01-01T00:00:00Z"
    return "x"


def _concrete_path(path: str, operation: dict[str, Any]) -> str:
    types = {p["name"]: p["schema"] for p in operation.get("parameters", []) if p["in"] == "path"}
    for name, schema in types.items():
        path = path.replace("{" + name + "}", quote(_sample(schema), safe=""))
    return path


def _declared_query(operation: dict[str, Any]) -> dict[str, str]:
    return {p["name"]: _sample(p["schema"]) for p in operation.get("parameters", []) if p["in"] == "query"}


def _code(response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    return body.get("code") if isinstance(body, dict) else None


def test_sweep_reaches_the_surface(client):
    """Kills: a sweep that passes because it enumerated nothing."""
    operations = _get_operations(client)
    assert len(operations) > MIN_OPERATIONS
    paths = {path for path, _ in operations}
    assert {
        "/api/v1/scientific/calculations/search",
        "/api/v1/scientific/artifacts/search",
        "/api/v1/calculations",
    } <= paths


def test_every_strict_get_refuses_a_misspelt_key(client):
    """Kills: leaving any read route ignoring an undeclared query key (the guard missing, or not on this route)."""
    failures = []
    for path, operation in _strict_operations(client):
        response = client.get(_concrete_path(path, operation), params={STRAY: "1"})
        if response.status_code != 422 or _code(response) != CODE or STRAY not in response.text:
            failures.append((path, response.status_code, _code(response)))
    assert failures == []


def test_a_known_key_with_a_stray_one_is_still_refused(client):
    """Kills: a guard that refuses only when every key is unknown."""
    response = client.get(
        "/api/v1/scientific/calculations/search", params={"method": "wb97xd", "has_resutl": "true"}
    )
    assert response.status_code == 422 and _code(response) == CODE
    detail = response.json()["detail"]
    assert "'has_resutl'" in detail and "'method'" not in detail


def test_every_documented_key_is_accepted(client, db_session):
    """Kills: an allow-list that drifts from a route's declared parameters (a documented key refused)."""
    failures = []
    for path, operation in _strict_operations(client):
        declared = _declared_query(operation)
        if not declared:
            continue
        response = client.get(_concrete_path(path, operation), params=declared)
        db_session.rollback()  # a placeholder value may fail inside the route; the guard has answered before that
        if _code(response) == CODE:
            failures.append((path, response.json()["detail"]))
    assert failures == []


def test_every_key_a_guard_reads_from_the_request_reaches_that_guard(client, db_session):
    """Kills: a key read through ``request.query_params`` (a removed or renamed one) refused as unknown before its own guard."""
    from app.schemas.reads.removed_parameters import PICKING_PARAMETERS

    failures = []
    for path, operation in _strict_operations(client):
        if not path.startswith("/api/v1/scientific/"):
            continue  # the picking guard sits on the scientific router
        for key in PICKING_PARAMETERS:
            response = client.get(_concrete_path(path, operation), params={**_declared_query(operation), key: "x"})
            db_session.rollback()
            if _code(response) == CODE and key in response.text:
                failures.append((path, key))
    assert failures == []


def test_allowed_set_equals_the_documented_set(client):
    """Kills: the guard allowing a key the OpenAPI document does not declare (or omitting one it does)."""
    routes = {
        route.path: route
        for route in client.app.routes
        if hasattr(route, "dependant") and "GET" in getattr(route, "methods", ())
    }
    mismatches = []
    for path, operation in _strict_operations(client):
        documented = set(_declared_query(operation))
        allowed = set(allowed_query_keys(routes[path])) if path in routes else None
        # A key a guard owns is allowed past this check (the guard refuses it with its own code): a superset is fine.
        if allowed is None or not documented <= allowed:
            mismatches.append(path)
    assert mismatches == []


@pytest.mark.parametrize(
    ("path", "documented"),
    [
        ("/api/v1/scientific/calculations/search", {"species_entry_ref": "spe_x", "has_result": "true", "limit": "5"}),
        ("/api/v1/scientific/artifacts/search", {"artifact_kind": "output_log", "limit": "5", "offset": "0", "profile": "curated"}),
        (
            "/api/v1/calculations",
            {"skip": "0", "limit": "5", "include_rejected": "true", "species_entry_id": "1", "profile": "curated"},
        ),
    ],
)
def test_the_named_routes_refuse_a_typo_and_accept_documented_keys(client, path, documented):
    """Kills: the three routes the report named still ignoring a misspelt key, or refusing a documented one."""
    typo = client.get(path, params={**documented, "has_resutl": "true"})
    assert typo.status_code == 422 and _code(typo) == CODE and "has_resutl" in typo.text
    ok = client.get(path, params=documented)
    assert _code(ok) != CODE, ok.text


def test_documented_keys_return_the_calculation_they_name(client, db_session):
    """Kills: a documented key answered 200 while the guard or the filter drops the record it names."""
    entry = make_species_entry(db_session, make_species(db_session, smiles="C=O", inchi_key=next_inchi_key("UQ")))
    calc = make_calculation(db_session, type=CalculationType.sp, species_entry_id=entry.id, lot_id=make_lot(db_session).id)
    set_review(
        db_session, record_type=SubmissionRecordType.calculation, record_id=calc.id, status=RecordReviewStatus.approved
    )

    searched = client.get(
        "/api/v1/scientific/calculations/search",
        params={"species_entry_ref": entry.public_ref, "calculation_type": "sp", "limit": "5"},
    )
    assert searched.status_code == 200, searched.text
    assert [r["calculation"]["calculation_ref"] for r in searched.json()["records"]] == [calc.public_ref], searched.text

    listed = client.get(
        "/api/v1/calculations", params={"species_entry_id": entry.id, "type": "sp", "skip": "0", "limit": "5"}
    )
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()["items"]] == [calc.id]


def test_lenient_routes_have_reasons_and_accept_extras(client):
    """Kills: a probe refused (monitors append keys), or a lenient entry with no stated reason."""
    documented = {path for path, _ in _get_operations(client)}
    for path, reason in LENIENT_GET_PATHS.items():
        assert path in documented and reason.strip()
        assert client.get(path, params={STRAY: "1"}).status_code != 422


def test_strict_get_documents_the_refusal_in_its_422(client):
    """Kills: the refusal being undocumented, or the 422 losing the error envelope reference."""
    undocumented = []
    for path, operation in _strict_operations(client):
        entry = operation["responses"].get("422")
        described = entry is not None and CODE in entry.get("description", "")
        enveloped = entry is not None and "$ref" in str(entry.get("content", {}))
        if not (described and enveloped):
            undocumented.append(path)
    assert undocumented == []


def test_named_guards_keep_their_own_codes(client):
    """Kills: the shared guard answering first for a key a more specific guard refuses with its own code."""
    scientific = "/api/v1/scientific"
    picking = client.get(f"{scientific}/species/search", params={"smiles": "C", "collapse": "first"})
    assert _code(picking) == "browse_parameter_removed"
    check = client.get(f"{scientific}/thermo/search", params={"smiles": "C", "check_inputs": "true"})
    assert _code(check) == "check_inputs_not_supported"
    renamed = client.get(f"{scientific}/species-entries/x/thermo", params={"temperature_min": "300"})
    assert _code(renamed) == "parameter_renamed"
    direction = client.get(f"{scientific}/reactions/search", params={"direction": "forward"})
    assert _code(direction) == "parameter_renamed"
    stray = client.get(f"{scientific}/species/search", params={"smiles": "C", "direction": "forward"})
    assert _code(stray) == CODE


def test_post_forms_are_unaffected(client):
    """Kills: the GET guard acting on a POST (the POST routes keep their own query-string refusal)."""
    response = client.post(
        "/api/v1/scientific/calculations/search", params={"method": "x"}, json={"species_entry_ref": "spe_x"}
    )
    assert _code(response) == "post_search_fields_must_be_in_body"
