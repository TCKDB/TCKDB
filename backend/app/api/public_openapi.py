"""Hosted/public OpenAPI projection for machine consumers.

Internal Pydantic models retain integer primary keys because local/debug
deployments may opt into them.  Hosted JSON removes those keys at the response
seam.  This module projects the generated schema through the same policy
without duplicating every response model.

Two runtime policies narrow what a real hosted payload contains without
narrowing what the generated schema declares, and both are stamped here so
the document says so rather than merely failing to contradict it:

- ``x-tckdb-policy-hidden: true`` — an internal integer id, removed from
  ``required`` and absent unless the deployment opts in.
- ``x-tckdb-include-gated: "<token>"`` — an include-gated section, absent
  unless the caller supplies that ``include=`` token. Its declared type is
  unchanged and it is returned whenever it is requested, so this is a
  narrowing of the payload, not a removal of the field.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from typing import Any

from fastapi import FastAPI
from fastapi.routing import APIRoute

from app.api.query_parameters import LENIENT_GET_PATHS
from app.api.routes.scientific._response import INCLUDE_GATED_COMPONENTS
from app.services.scientific_read.internal_ids import is_internal_id_key

_SCIENTIFIC_PATH_PREFIX = "/api/v1/scientific/"
_SUCCESS_PREFIXES = ("2",)


def _component_refs(node: object) -> Iterator[str]:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
            yield ref.rsplit("/", 1)[-1]
        for value in node.values():
            yield from _component_refs(value)
    elif isinstance(node, list):
        for value in node:
            yield from _component_refs(value)


def _scientific_response_components(schema: dict[str, Any]) -> set[str]:
    components = schema.get("components", {}).get("schemas", {})
    pending: list[str] = []
    for path, path_item in schema.get("paths", {}).items():
        if not path.startswith(_SCIENTIFIC_PATH_PREFIX):
            continue
        for operation in path_item.values():
            if not isinstance(operation, dict):
                continue
            for status, response in operation.get("responses", {}).items():
                if str(status).startswith(_SUCCESS_PREFIXES):
                    pending.extend(_component_refs(response))

    discovered: set[str] = set()
    while pending:
        name = pending.pop()
        if name in discovered:
            continue
        discovered.add(name)
        component = components.get(name)
        if component is not None:
            pending.extend(_component_refs(component))
    return discovered


def _make_internal_ids_optional(node: object) -> None:
    """Project policy-hidden IDs through nested and inline schemas."""

    if not isinstance(node, dict):
        return

    required = node.get("required")
    if isinstance(required, list):
        node["required"] = [name for name in required if not is_internal_id_key(name)]
        if not node["required"]:
            node.pop("required")

    properties = node.get("properties")
    if isinstance(properties, dict):
        for name, property_schema in properties.items():
            if is_internal_id_key(name) and isinstance(property_schema, dict):
                property_schema["x-tckdb-policy-hidden"] = True

    for value in node.values():
        if isinstance(value, dict):
            _make_internal_ids_optional(value)
        elif isinstance(value, list):
            for item in value:
                _make_internal_ids_optional(item)


def _mark_include_gated(
    component: dict[str, Any], gating: Mapping[str, str]
) -> None:
    """Stamp ``x-tckdb-include-gated`` on the properties *gating* names.

    Names come from the declared token -> section tables in
    ``app.api.routes.scientific._response``, never from a scan of the
    document, so the marker cannot drift onto a same-named field that is
    nullable for an unrelated reason. An include-gated property is
    already declared ``... | None = None`` and so is already absent from
    ``required``; nothing needs removing, only saying.
    """

    properties = component.get("properties")
    if not isinstance(properties, dict):
        return
    for name, token in gating.items():
        property_schema = properties.get(name)
        if isinstance(property_schema, dict):
            property_schema["x-tckdb-include-gated"] = token


def project_hosted_openapi(schema: dict[str, Any]) -> dict[str, Any]:
    """Mutate and return generated OpenAPI as the hosted public contract."""

    component_schemas = schema.setdefault("components", {}).setdefault("schemas", {})
    for name in _scientific_response_components(schema):
        component = component_schemas.get(name)
        if isinstance(component, dict):
            _make_internal_ids_optional(component)

    for name, gating in INCLUDE_GATED_COMPONENTS.items():
        component = component_schemas.get(name)
        if isinstance(component, dict):
            _mark_include_gated(component, gating)

    validation_error = component_schemas.get("HTTPValidationError")
    if isinstance(validation_error, dict):
        validation_error.clear()
        validation_error.update(
            {
                "title": "MachineErrorEnvelope",
                "type": "object",
                "required": ["code", "detail", "context"],
                "properties": {
                    "code": {"type": "string"},
                    "detail": {
                        "anyOf": [
                            {"type": "string"},
                            {"type": "array", "items": {}},
                            {"type": "object", "additionalProperties": True},
                        ]
                    },
                    "context": {
                        "type": "object",
                        "additionalProperties": True,
                    },
                },
            }
        )
    return schema


_UNKNOWN_QUERY_PARAMETER_422 = (
    "Validation Error. A query key that is not one of this operation's parameters is refused with code "
    "`unknown_query_parameter`."
)


def document_unknown_query_parameter(app: FastAPI, schema: dict[str, Any]) -> dict[str, Any]:
    """Say on every GET that refuses an undeclared query key, in its 422 response, that it does."""
    paths = schema.get("paths", {})
    for route in app.routes:
        if not isinstance(route, APIRoute) or "GET" not in route.methods or not route.include_in_schema:
            continue
        if route.path in LENIENT_GET_PATHS:
            continue
        operation = paths.get(route.path_format, {}).get("get")
        if not isinstance(operation, dict):
            continue
        responses = operation.setdefault("responses", {})
        response = responses.setdefault(
            "422",
            {
                "description": "",
                "content": {
                    "application/json": {"schema": {"$ref": "#/components/schemas/HTTPValidationError"}}
                },
            },
        )
        response["description"] = _UNKNOWN_QUERY_PARAMETER_422
    return schema


def install_hosted_openapi(app: FastAPI) -> None:
    """Install one cached public-schema adapter on *app*."""

    generated_openapi: Callable[[], dict[str, Any]] = app.openapi

    def hosted_openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            app.openapi_schema = document_unknown_query_parameter(app, project_hosted_openapi(generated_openapi()))
        return app.openapi_schema

    app.openapi = hosted_openapi


__all__ = ["install_hosted_openapi", "project_hosted_openapi"]
