"""A GET refuses a query key its operation does not declare, instead of ignoring it.

FastAPI drops a query parameter a route has no parameter for, so a misspelt or removed filter would return the
unfiltered answer with a 200. :func:`refuse_unknown_query_parameters`, attached once to the API router, answers 422
``unknown_query_parameter`` naming the keys.

The allowed set is the matched route's own declared query parameters (path-level dependencies included, so ``profile``,
``release``, ``skip`` and ``limit`` are allowed wherever they are declared), read from the same structure the OpenAPI
document is generated from.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, TypeVar

from fastapi import HTTPException, Request
from fastapi.dependencies.models import Dependant
from fastapi.dependencies.utils import get_flat_dependant, get_flat_params
from fastapi.params import Query

#: GET paths that stay lenient, with the reason. Monitors probe these with arbitrary cache-busting keys.
LENIENT_GET_PATHS: dict[str, str] = {
    "/api/v1/health": "liveness probe with no parameters; outside monitors append cache-busting keys",
    "/api/v1/readyz": "readiness probe with no parameters; outside monitors append cache-busting keys",
    "/api/v1/status": "status probe with no parameters; outside monitors append cache-busting keys",
}

_OWNED_ATTRIBUTE = "owned_query_keys"
_METHODS_ATTRIBUTE = "applies_to_methods"

_F = TypeVar("_F", bound=Callable[..., Any])


def owns_query_keys(keys: Iterable[str]) -> Callable[[_F], _F]:
    """Mark a dependency as the one that refuses ``keys`` (with its own code), so this guard leaves them to it."""
    owned = frozenset(keys)

    def mark(call: _F) -> _F:
        setattr(call, _OWNED_ATTRIBUTE, owned)
        return call

    return mark


def applies_to_methods(*methods: str) -> Callable[[_F], _F]:
    """Mark a dependency as acting only on ``methods``, so a reader of the dependency tree can skip it elsewhere."""
    named = frozenset(methods)

    def mark(call: _F) -> _F:
        setattr(call, _METHODS_ATTRIBUTE, named)
        return call

    return mark


def dependency_applies_to(call: Callable[..., Any], methods: Iterable[str]) -> bool:
    """Whether ``call`` can act on a request using any of ``methods`` (a dependency that names none acts on all)."""
    named: frozenset[str] | None = getattr(call, _METHODS_ATTRIBUTE, None)
    return named is None or bool(named & set(methods))


def _owned_keys(dependant: Dependant) -> set[str]:
    owned: set[str] = set(getattr(dependant.call, _OWNED_ATTRIBUTE, ()))
    for sub in dependant.dependencies:
        owned |= _owned_keys(sub)
    return owned


def _declared_query_keys(dependant: Dependant) -> frozenset[str]:
    declared = {
        field.alias
        for field in get_flat_params(dependant)
        if isinstance(field.field_info, Query)
    }
    return frozenset(declared | _owned_keys(get_flat_dependant(dependant, skip_repeats=True)))


_CACHE_ATTRIBUTE = "_allowed_query_keys"


def allowed_query_keys(route: Any) -> frozenset[str]:
    """Every query key the route's operation accepts, cached on the route."""
    allowed: frozenset[str] | None = getattr(route, _CACHE_ATTRIBUTE, None)
    if allowed is None:
        allowed = _declared_query_keys(route.dependant)
        setattr(route, _CACHE_ATTRIBUTE, allowed)
    return allowed


@applies_to_methods("GET")
async def refuse_unknown_query_parameters(request: Request) -> None:
    """Raise 422 ``unknown_query_parameter`` when a GET names a query key its operation does not declare."""
    if request.method != "GET":
        return
    route = request.scope.get("route")
    if route is None or getattr(route, "dependant", None) is None:
        return
    if getattr(route, "path", None) in LENIENT_GET_PATHS:
        return
    unknown = set(request.query_params.keys()) - allowed_query_keys(route)
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=(
                "unknown_query_parameter: query-string keys "
                f"{sorted(unknown)!r} are not parameters of this operation; "
                "an unrecognised key is refused rather than ignored."
            ),
        )


__all__ = [
    "LENIENT_GET_PATHS",
    "allowed_query_keys",
    "applies_to_methods",
    "dependency_applies_to",
    "owns_query_keys",
    "refuse_unknown_query_parameters",
]
