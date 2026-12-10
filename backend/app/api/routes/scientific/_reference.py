"""The reference list's route-level surface: its paging parameters and the routes that only count."""

from __future__ import annotations

from collections.abc import Mapping

from fastapi import Query, Request

from app.api.error_contract import CodedValueError
from app.schemas.reads.scientific_common import MAX_CURSOR_LENGTH, MAX_LIMIT
from app.services.scientific_read import reference_tier
from app.services.scientific_read.profile import current_read_profile
from app.services.scientific_read.reference_list import ReferencePage

#: The query parameters that page the reference list, on every route that has one.
REFERENCE_PAGING_PARAMETERS: tuple[str, ...] = ("reference_offset", "reference_limit", "reference_cursor")

REFERENCE_PAGING_REQUIRES_SWITCH = "reference_paging_requires_include_reference"

#: The same names as a set, for the POST routes that refuse unknown query-string keys.
REFERENCE_PAGING_QUERY_KEYS: frozenset[str] = frozenset(REFERENCE_PAGING_PARAMETERS)

#: Scientific routes that accept the switch and count what they leave out, but return no reference list, each with why.
#: The reference list of what they compose is its own list route.
COUNT_ONLY_ROUTES: Mapping[tuple[str, str], str] = {
    ("GET", "/api/v1/scientific/reaction-entries/{reaction_entry_id}/full"): (
        "a composed document; its reference kinetics are the reaction entry's kinetics list"
    ),
    ("GET", "/api/v1/scientific/reaction-entries/{reaction_entry_ref}/energy-profile"): (
        "a composed profile of the scientific kinetics; its reference kinetics are the reaction entry's kinetics list"
    ),
    ("GET", "/api/v1/scientific/networks/{network_ref_or_id}"): (
        "a composed document; its reference solves and fits are the network-solves and network-kinetics lists"
    ),
    ("GET", "/api/v1/scientific/networks/search"): "counts solves per network; the solves are the network-solves list",
    ("POST", "/api/v1/scientific/networks/search"): "counts solves per network; the solves are the network-solves list",
    ("GET", "/api/v1/scientific/networks/browse"): "counts solves per network; the solves are the network-solves list",
    ("POST", "/api/v1/scientific/networks/{network_ref_or_id}/kinetics/evaluate"): "evaluates fits; lists no record",
    ("GET", "/api/v1/scientific/network-kinetics/{network_kinetics_ref_or_id}/evaluate"): "evaluates one fit; lists no record",
    ("GET", "/api/v1/scientific/transition-states/browse"): "names the statmech and kinetics a transition state has",
    ("GET", "/api/v1/scientific/transition-states/search"): "names the statmech and kinetics a transition state has",
    ("POST", "/api/v1/scientific/transition-states/search"): "names the statmech and kinetics a transition state has",
}


#: Scientific routes with a reference list that is not paged, each with why. They take no ``reference_*`` parameters.
UNPAGED_REFERENCE_ROUTES: Mapping[tuple[str, str], str] = {
    ("GET", "/api/v1/scientific/species/name-search"): (
        "the list is never paged: its reference list takes the same limit and reports reference_truncated"
    ),
}


def reference_paging(
    request: Request,
    reference_offset: int = Query(
        0, ge=0, description="Offset of the reference list; needs include_reference=true. Cannot be combined with reference_cursor."
    ),
    reference_limit: int = Query(
        50, ge=1, le=MAX_LIMIT, description="Page size of the reference list; needs include_reference=true."
    ),
    reference_cursor: str | None = Query(
        None,
        max_length=MAX_CURSOR_LENGTH,
        description="reference_pagination.next_cursor of the previous page; needs include_reference=true.",
    ),
) -> ReferencePage:
    """The reference list's paging parameters. Refused without the switch, so none is accepted and ignored."""
    given = sorted(set(REFERENCE_PAGING_PARAMETERS) & set(request.query_params))
    profile = getattr(request.state, "read_profile", None) or current_read_profile()
    if given and not profile.include_reference:
        raise CodedValueError(
            REFERENCE_PAGING_REQUIRES_SWITCH,
            f"{', '.join(given)} page the reference list, which is returned only with include_reference=true. "
            "Add include_reference=true, or drop them.",
            context={"parameters": given, "include_with": reference_tier.INCLUDE_WITH},
        )
    if reference_cursor is not None and reference_offset:
        raise CodedValueError(
            "cursor_offset_conflict",
            "reference_cursor= and a non-zero reference_offset= cannot be combined; a cursor already encodes the "
            "traversal position. Re-issue with the cursor alone, or drop the cursor to page by offset.",
            context={"offset": reference_offset},
        )
    return ReferencePage(offset=reference_offset, limit=reference_limit, token=reference_cursor)


__all__ = [
    "COUNT_ONLY_ROUTES",
    "REFERENCE_PAGING_PARAMETERS",
    "REFERENCE_PAGING_QUERY_KEYS",
    "UNPAGED_REFERENCE_ROUTES",
    "reference_paging",
]
