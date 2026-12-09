"""``include_reference`` is declared wherever ``profile`` is, and the POST routes that allow-list query keys accept it."""

from __future__ import annotations

from app.api.routes.scientific._profile import PROFILE_QUERY_KEYS


def _query_names(operation: dict) -> set[str]:
    return {p["name"] for p in operation.get("parameters", []) if p["in"] == "query"}


def test_every_operation_that_declares_profile_declares_include_reference(client):
    """Kills: declaring the switch on some routes only, or dropping it from the router-level dependency."""
    document = client.app.openapi()
    with_profile = [
        (method.upper(), path)
        for path, operations in document["paths"].items()
        for method, operation in operations.items()
        if isinstance(operation, dict) and "profile" in _query_names(operation)
    ]
    assert len(with_profile) > 100, "the check would pass over nothing"
    missing = [
        (method, path)
        for method, path in with_profile
        if "include_reference" not in _query_names(document["paths"][path][method.lower()])
    ]
    assert not missing, missing


def test_the_switch_is_a_boolean_that_defaults_to_off(client):
    parameter = next(
        p
        for p in client.app.openapi()["paths"]["/api/v1/scientific/statmech/{statmech_ref_or_id}"]["get"]["parameters"]
        if p["name"] == "include_reference"
    )
    assert parameter["schema"]["type"] == "boolean"
    assert parameter["schema"]["default"] is False
    assert parameter["required"] is False


def test_the_switch_is_a_profile_query_key():
    assert "include_reference" in PROFILE_QUERY_KEYS


def test_a_post_search_accepts_the_switch_in_the_query(client, db_session):
    """Kills: leaving the switch out of the query keys a POST route allows."""
    for path in (
        "/api/v1/scientific/calculations/search",
        "/api/v1/scientific/level-of-theories/search",
        "/api/v1/scientific/statmech/search",
        "/api/v1/scientific/transport/search",
    ):
        response = client.post(f"{path}?include_reference=true", json={})
        assert "post_search_fields_must_be_in_body" not in response.text, (path, response.text)
