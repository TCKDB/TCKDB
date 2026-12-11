"""Scientific transport endpoints — detail surface + search.

Three public endpoints:

- ``GET  /scientific/transport/{transport_ref_or_id}``
- ``GET  /scientific/transport/search``
- ``POST /scientific/transport/search``

The router uses a single ``/transport`` prefix; ``/search`` is
registered before ``/{handle}`` so FastAPI doesn't route the search
path through the catch-all detail handler.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.routes.scientific._actor import publish_read_actor
from app.api.routes.scientific._common import OFFSET_DESCRIPTION, CursorQuery, parse_include
from app.api.routes.scientific._profile import PROFILE_QUERY_KEYS
from app.api.routes.scientific._reference import REFERENCE_PAGING_QUERY_KEYS, reference_paging
from app.api.routes.scientific._response import (
    DETAIL_SCOPE,
    SEARCH_SCOPE,
    TRANSPORT_RECORD_SECTIONS,
    omit_trust_unless_requested,
    omit_unrequested_sections,
    prepare_assessment_response,
    refuse_check_inputs,
)
from app.api.server_faults import ServerFaultRoute, caller_input
from app.db.models.common import (
    RecordReviewStatus,
    ScientificOriginKind,
)
from app.schemas.reads.scientific_transport import (
    ScientificTransportDetailResponse,
)
from app.schemas.reads.scientific_transport_search import (
    ScientificTransportSearchResponse,
    TransportSearchRequest,
)
from app.services.scientific_read.public_assessments import (
    attach_transport_assessments,
)
from app.services.scientific_read.reference_list import ReferencePage, attach_reference_list
from app.services.scientific_read.transport import get_transport
from app.services.scientific_read.transport_search import search_transport

router = APIRouter(route_class=ServerFaultRoute, prefix="/transport")


# The router-level ``?profile=`` dependency puts these two keys on every
# scientific operation, POSTs included, so they must be allowed through the
# "search fields belong in the body" guard. Everything else is still
# rejected rather than silently ignored.
_POST_ALLOWED_QS_KEYS: set[str] = set(PROFILE_QUERY_KEYS) | REFERENCE_PAGING_QUERY_KEYS


@router.get("/search", response_model=ScientificTransportSearchResponse, dependencies=[Depends(refuse_check_inputs)])
def scientific_transport_search_get(
    session: Session = Depends(get_db),
    reference_page: ReferencePage = Depends(reference_paging),
    species_ref: str | None = Query(None),
    species_entry_ref: str | None = Query(None),
    transport_ref: str | None = Query(None),
    model_kind: ScientificOriginKind | None = Query(None),
    has_source_calculations: bool | None = Query(None),
    has_lj_parameters: bool | None = Query(None),
    has_dipole_moment: bool | None = Query(None),
    has_polarizability: bool | None = Query(None),
    has_rotational_relaxation: bool | None = Query(None),
    method: str | None = Query(None),
    basis: str | None = Query(None),
    software: str | None = Query(None),
    software_version: str | None = Query(None),
    workflow_tool: str | None = Query(None),
    workflow_tool_version: str | None = Query(None),
    min_review_status: RecordReviewStatus | None = Query(None),
    include_rejected: bool = Query(False),
    include_deprecated: bool = Query(False),
    sort: str | None = Query(None),
    include: list[str] | None = Query(None),
    offset: int = Query(0, ge=0, description=OFFSET_DESCRIPTION),
    cursor: CursorQuery = None,
    limit: int = Query(50, ge=1, le=200),
):
    """MVP scientific transport search.

    AND-combines the supplied filters; at least one meaningful
    filter required. Explicit ``False`` bool filter values count as
    meaningful.
    """
    request_obj = caller_input(
        TransportSearchRequest,
        species_ref=species_ref,
        species_entry_ref=species_entry_ref,
        transport_ref=transport_ref,
        model_kind=model_kind,
        has_source_calculations=has_source_calculations,
        has_lj_parameters=has_lj_parameters,
        has_dipole_moment=has_dipole_moment,
        has_polarizability=has_polarizability,
        has_rotational_relaxation=has_rotational_relaxation,
        method=method,
        basis=basis,
        software=software,
        software_version=software_version,
        workflow_tool=workflow_tool,
        workflow_tool_version=workflow_tool_version,
        min_review_status=min_review_status,
        include_rejected=include_rejected,
        include_deprecated=include_deprecated,
        sort=sort,
        include=parse_include(include),
        offset=offset,
        cursor=cursor,
        limit=limit,
    )
    payload = search_transport(session, request_obj, with_sources=True)
    payload = attach_reference_list(
        payload,
        session,
        reference_page,
        lambda page: search_transport(session, request_obj.model_copy(update=page.as_update()), with_sources=True),
    )
    visibility = prepare_assessment_response(
        session, payload, attach_assessments=attach_transport_assessments
    )
    visibility = omit_trust_unless_requested(visibility, payload, scope=SEARCH_SCOPE)
    return omit_unrequested_sections(
        visibility,
        payload,
        table=TRANSPORT_RECORD_SECTIONS,
        scope=SEARCH_SCOPE,
    )


@router.post("/search", response_model=ScientificTransportSearchResponse, dependencies=[Depends(refuse_check_inputs)])
def scientific_transport_search_post(
    request: Request,
    body: TransportSearchRequest,
    session: Session = Depends(get_db),
    reference_page: ReferencePage = Depends(reference_paging),
):
    """JSON-body variant of /scientific/transport/search."""
    forbidden = set(request.query_params.keys()) - _POST_ALLOWED_QS_KEYS
    if forbidden:
        raise HTTPException(
            status_code=422,
            detail=(
                "post_search_fields_must_be_in_body: query-string keys "
                f"{sorted(forbidden)!r} are not accepted on POST; supply "
                "all search fields in the JSON body."
            ),
        )
    payload = search_transport(session, body, with_sources=True)
    payload = attach_reference_list(
        payload,
        session,
        reference_page,
        lambda page: search_transport(session, body.model_copy(update=page.as_update()), with_sources=True),
    )
    visibility = prepare_assessment_response(
        session, payload, attach_assessments=attach_transport_assessments
    )
    visibility = omit_trust_unless_requested(visibility, payload, scope=SEARCH_SCOPE)
    return omit_unrequested_sections(
        visibility,
        payload,
        table=TRANSPORT_RECORD_SECTIONS,
        scope=SEARCH_SCOPE,
    )


@router.get(
    "/{transport_ref_or_id}",
    response_model=ScientificTransportDetailResponse,
    dependencies=[Depends(refuse_check_inputs), Depends(publish_read_actor)],
)
def scientific_transport_detail(
    transport_ref_or_id: str = Path(..., min_length=1, max_length=64),
    session: Session = Depends(get_db),
    include: list[str] | None = Query(None),
):
    """Return one transport row as a scientific record.

    Path handle accepts an integer ``transport.id`` or a public ref
    of the form ``trn_…``. Wrong-prefix refs return 422
    ``handle_type_mismatch``; unknown refs / ids return 404.
    """
    payload = get_transport(
        session,
        transport_handle=transport_ref_or_id,
        include=parse_include(include),
        with_sources=True,
    )
    visibility = prepare_assessment_response(
        session, payload, attach_assessments=attach_transport_assessments, check_inputs=True
    )
    visibility = omit_trust_unless_requested(visibility, payload)
    return omit_unrequested_sections(
        visibility,
        payload,
        table=TRANSPORT_RECORD_SECTIONS,
        scope=DETAIL_SCOPE,
    )
