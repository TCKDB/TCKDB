"""Every walled route that lists product records has a reference list, or is on a named count-only list."""

from __future__ import annotations

import typing

from pydantic import BaseModel

from app.api.routes.scientific._reference import (
    COUNT_ONLY_ROUTES,
    REFERENCE_PAGING_PARAMETERS,
    UNPAGED_REFERENCE_ROUTES,
)
from app.services.scientific_read import ref_guard
from app.services.scientific_read.reference_tier import tier_exempt

PRODUCT_PREFIXES = ("thermo_ref", "kinetics_ref", "statmech_ref", "transport_ref", "network_solve_ref", "network_kinetics_ref")


def _models(annotation):
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        yield annotation
    for arg in typing.get_args(annotation):
        yield from _models(arg)


def _routes(app):
    for route in app.routes:
        path = getattr(route, "path", "")
        model = getattr(route, "response_model", None)
        if path.startswith("/api/v1/scientific") and isinstance(model, type) and issubclass(model, BaseModel):
            for method in sorted(route.methods or ()):
                if method in ("GET", "POST"):
                    yield method, path, route


def _record_items(envelope: type[BaseModel]) -> list[type[BaseModel]]:
    field = envelope.model_fields.get("records")
    return list(_models(field.annotation)) if field is not None else []


def _is_product_subject(model: type[BaseModel]) -> bool:
    identity = next((ref_guard.SUBJECT_IDENTITY[c.__name__] for c in model.__mro__ if c.__name__ in ref_guard.SUBJECT_IDENTITY), None)
    return identity is not None and identity[-1] in PRODUCT_PREFIXES


def test_every_walled_route_listing_product_records_has_a_reference_list_or_is_count_only(client):
    """Kills: a list route that serves product records and was never given the reference list."""
    missing = []
    routes = {(method, path): route for method, path, route in _routes(client.app)}
    for (method, path), route in routes.items():
        if tier_exempt(path) or (method, path) in COUNT_ONLY_ROUTES:
            continue
        envelope = route.response_model
        if not any(_is_product_subject(m) for m in _record_items(envelope)):
            continue
        if not ("reference_records" in envelope.model_fields and "reference_pagination" in envelope.model_fields):
            missing.append(f"{method} {path}")
    assert not missing, missing


def test_the_count_only_routes_exist_and_have_no_reference_list(client):
    """Kills: a stale count-only entry, or one that gained a list and is still pinned as count-only."""
    routes = {(method, path): route for method, path, route in _routes(client.app)}
    assert set(COUNT_ONLY_ROUTES) <= set(routes), sorted(set(COUNT_ONLY_ROUTES) - set(routes))
    for key, reason in COUNT_ONLY_ROUTES.items():
        fields = routes[key].response_model.model_fields
        assert reason
        assert not {"reference_records", "reference_entries", "reference_pagination"} & set(fields), key


def test_every_reference_item_model_inherits_a_registered_identity(client):
    """Kills: a reference item model the boundary guard cannot identify (its subject would go unjudged)."""
    models: set[type[BaseModel]] = set()
    for _method, _path, route in _routes(client.app):
        for key in ("reference_records",):
            field = route.response_model.model_fields.get(key)
            if field is not None:
                models |= set(_models(field.annotation))
    assert models
    for model in models:
        assert model.model_fields["tier"].annotation == typing.Literal["reference"], model.__name__
        assert any(c.__name__ in ref_guard.SUBJECT_IDENTITY for c in model.__mro__), model.__name__


def test_reference_paging_parameters_are_declared_exactly_where_a_reference_list_is(client):
    """Kills: a reference list with no paging parameters, or paging parameters on a route with no list."""
    spec = client.app.openapi()
    wrong = []
    for path, item in spec["paths"].items():
        if not path.startswith("/api/v1/scientific"):
            continue
        for method, operation in item.items():
            if method not in ("get", "post"):
                continue
            declared = {p["name"] for p in operation.get("parameters", []) if p["name"] in REFERENCE_PAGING_PARAMETERS}
            ok = operation["responses"].get("200", {}).get("content", {}).get("application/json", {}).get("schema", {})
            name = ok.get("$ref", "").rsplit("/", 1)[-1]
            schema = spec["components"]["schemas"].get(name, {})
            has_list = bool({"reference_records", "reference_entries"} & set(schema.get("properties", {})))
            expected = set() if (method.upper(), path) in UNPAGED_REFERENCE_ROUTES else set(REFERENCE_PAGING_PARAMETERS)
            if declared != (expected if has_list else set()):
                wrong.append(f"{method.upper()} {path}: list={has_list} params={sorted(declared)}")
    assert not wrong, wrong


def test_unpaged_reference_routes_exist_and_have_a_reference_list(client):
    """Kills: a stale unpaged entry, or one whose route lost its reference list."""
    routes = {(method, path): route for method, path, route in _routes(client.app)}
    assert set(UNPAGED_REFERENCE_ROUTES) <= set(routes), sorted(set(UNPAGED_REFERENCE_ROUTES) - set(routes))
    for key, reason in UNPAGED_REFERENCE_ROUTES.items():
        assert reason
        assert {"reference_records", "reference_entries"} & set(routes[key].response_model.model_fields), key
