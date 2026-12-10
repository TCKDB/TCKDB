"""The ``?profile=`` knob, resolved once for the whole scientific surface.

Registered as a router-level dependency on ``scientific_router`` so that:

* every ``/api/v1/scientific/*`` operation declares ``profile`` (and
  ``release``) in the published OpenAPI document — there is no endpoint that
  can quietly not support it; and
* the resolved profile is published exactly once per request, into the context
  variable that :mod:`app.services.scientific_read.profile` owns.

See that module's docstring for why this dependency must be ``async`` and why
the value travels via a context variable rather than 65 route signatures.
"""

from __future__ import annotations

import dataclasses
from collections.abc import AsyncIterator

from fastapi import Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.db.models.common import ReadProfile
from app.services.scientific_read.hidden_by_default import reset_holder, set_holder
from app.services.scientific_read.keyset import reset_paging_holder, set_paging_holder
from app.services.scientific_read.profile import (
    ResolvedReadProfile,
    UnknownReleaseError,
    reset_current_read_profile,
    resolve_read_profile,
    set_current_read_profile,
)
from app.services.scientific_read.ref_guard import (
    RefGuardContext,
    reset_ref_guard_context,
    set_ref_guard_context,
)
from app.services.scientific_read.reference_tier import reset_count_holder, set_count_holder, tier_exempt

_PROFILE_DESCRIPTION = (
    "Read contract. 'exploratory' (default) returns every visible candidate "
    "with its review state and carries no TCKDB recommendation. 'curated' "
    "applies the 'approved' review floor to the records a list, search, browse, "
    "select or export returns. A detail page serves any record that is not "
    "rejected or deprecated, and the linked evidence of a returned record is "
    "shown (with a badge where the response carries review_status_by_ref; a "
    "single-record read on the /api/v1 entity routes carries the record's own "
    "status in X-TCKDB-Review-Status); only rejected and deprecated records are "
    "withheld. It claims nothing further (profile_recommendation='approved_floor_only'); it does "
    "NOT mean a curator selected these records. For records an attributed "
    "release selection actually names, use /api/v1/scientific/releases/*."
)

_RELEASE_DESCRIPTION = (
    "Reserved. Scoping a general read to one dataset release is not "
    "implemented and supplying this parameter is rejected (422) rather than "
    "silently ignored. To read exactly what a release selected, use "
    "GET /api/v1/scientific/releases/{tag}/selections or its "
    "selected_records.ndjson artifact."
)


_INCLUDE_REFERENCE_DESCRIPTION = (
    "Reference-tier records: product records (thermo, kinetics, statmech, transport, network solve) whose stored "
    "evidence basis is not calculations with output files. Lists, searches and counts never include them; "
    "request.reference_tier says how many were left out. A detail read of one answers 404 "
    "record_is_reference_tier unless this is true, and then serves it under reference_record. A selection never "
    "considers a reference-tier record and this does not change it (reference_tier.include_reference is "
    "not_applicable). An export leaves reference-tier records out and counts them under reference_tier; a CHEMKIN "
    "or Cantera export includes one only when it is named in thermo_refs, transport_refs or kinetics_refs and this is "
    "true, and marks it (the NDJSON and ML exports have none to name). Releases are not affected."
)


async def resolve_profile_dependency(
    request: Request,
    profile: ReadProfile = Query(ReadProfile.exploratory, description=_PROFILE_DESCRIPTION),
    release: str | None = Query(None, description=_RELEASE_DESCRIPTION),
    include_reference: bool = Query(False, description=_INCLUDE_REFERENCE_DESCRIPTION),
    session: Session = Depends(get_db),
) -> AsyncIterator[ResolvedReadProfile]:
    """Resolve, publish, and afterwards unpublish the request's read profile.

    Also stashes the result on ``request.state`` so the response boundary can
    read it without depending on context-variable propagation surviving
    whatever Starlette does between the endpoint returning and the response
    being serialized.

    :raises HTTPException: 422 when ``release`` is supplied — release scoping
        is not implemented on the general read surface, and accepting the
        parameter while ignoring it would be worse than refusing it.
    """
    try:
        resolved = resolve_read_profile(
            session, profile=profile, release_ref=release
        )
    except UnknownReleaseError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    # ``scope["route"]`` is set by the router when it matches, before dependencies are solved.
    route = request.scope.get("route")
    route_path = getattr(route, "path", request.url.path)
    resolved = dataclasses.replace(
        resolved, include_reference=include_reference, reference_wall=not tier_exempt(route_path)
    )
    request.state.read_profile = resolved
    token = set_current_read_profile(resolved)
    holder_token = set_holder()
    count_token = set_count_holder()
    paging_token = set_paging_holder()
    # The ref guard needs the route's own session and the route template; both are known here.
    guard_token = set_ref_guard_context(RefGuardContext(session=session, route_path=route_path))
    try:
        yield resolved
    finally:
        reset_ref_guard_context(guard_token)
        reset_paging_holder(paging_token)
        reset_count_holder(count_token)
        reset_holder(holder_token)
        reset_current_read_profile(token)


#: Query-string keys this dependency owns. The POST search routes reject
#: unknown query-string keys so a typo can't be silently ignored; they must
#: allow these two through, since the router-level dependency puts them on
#: every operation including the POSTs.
PROFILE_QUERY_KEYS: frozenset[str] = frozenset({"profile", "release", "include_reference"})


__all__ = ["PROFILE_QUERY_KEYS", "resolve_profile_dependency"]
