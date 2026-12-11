"""GET /api/v1/scientific/reaction-entries/{reaction_entry_id}/kinetics.

The path parameter accepts either the integer
``reaction_entry.id`` or a public ref of the form ``rxe_...``. The URL
template keeps the ``{reaction_entry_id}`` name for backwards
compatibility with OpenAPI consumers.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.routes.scientific._actor import publish_read_actor
from app.api.routes.scientific._common import OFFSET_DESCRIPTION, CursorQuery, parse_include
from app.api.routes.scientific._reference import reference_paging
from app.api.routes.scientific._removed_parameters import removed_query_guard
from app.api.routes.scientific._response import (
    KINETICS_RECORD_SECTIONS,
    SEARCH_SCOPE,
    omit_trust_unless_requested,
    omit_unrequested_sections,
    prepare_assessment_response,
    require_bounded_input_check,
)
from app.api.server_faults import ServerFaultRoute, caller_input
from app.chemistry.method_families import MethodFamily
from app.db.models.common import KineticsModelKind, RecordReviewStatus, ScientificOriginKind
from app.schemas.reads.removed_parameters import KINETICS as _REMOVED_PARAMETERS
from app.schemas.reads.scientific_kinetics import (
    KineticsReadRequest,
    ScientificReactionKineticsResponse,
)
from app.services.scientific_read.handles import resolve_reaction_entry_handle
from app.services.scientific_read.kinetics import get_reaction_kinetics
from app.services.scientific_read.public_assessments import (
    attach_kinetics_assessments,
)
from app.services.scientific_read.reference_list import ReferencePage, attach_reference_list

router = APIRouter(route_class=ServerFaultRoute, prefix="/reaction-entries")


@router.get(
    "/{reaction_entry_id}/kinetics",
    response_model=ScientificReactionKineticsResponse,
    dependencies=[Depends(removed_query_guard(_REMOVED_PARAMETERS)), Depends(publish_read_actor)],
)
def reaction_kinetics(
    reaction_entry_id: str = Path(..., min_length=1, max_length=64),
    session: Session = Depends(get_db),
    reference_page: ReferencePage = Depends(reference_paging),
    coverage_temperature_min_k: float | None = Query(None),
    coverage_temperature_max_k: float | None = Query(None),
    pressure_bar: float | None = Query(
        None,
        gt=0,
        allow_inf_nan=False,
        description="Requested pressure in bar.",
    ),
    pressure: float | None = Query(
        None,
        gt=0,
        allow_inf_nan=False,
        deprecated=True,
        description="Deprecated alias for pressure_bar; retained for one release.",
    ),
    model_kind: KineticsModelKind | None = Query(None),
    level_of_theory_id: int | None = Query(None),
    level_of_theory_ref: str | None = Query(None),
    software: str | None = Query(None),
    method: str | None = Query(None),
    basis: str | None = Query(None),
    software_version: str | None = Query(None),
    workflow_tool: str | None = Query(None),
    workflow_tool_version: str | None = Query(None),
    method_family: list[MethodFamily] | None = Query(None),
    dft_rung_min: int | None = Query(None, ge=1, le=5),
    dft_rung_max: int | None = Query(None, ge=1, le=5),
    scientific_origin: ScientificOriginKind | None = Query(None),
    min_review_status: RecordReviewStatus | None = Query(None),
    include_rejected: bool = Query(False),
    include_deprecated: bool = Query(False),
    sort: str | None = Query(None),
    include: list[str] | None = Query(None),
    offset: int = Query(0, ge=0, description=OFFSET_DESCRIPTION),
    cursor: CursorQuery = None,
    limit: int = Query(50, ge=1, le=200),
    check_inputs: bool = Query(
        False,
        description="With include=assessments: compare each stored assessment's inputs with today's. Opt-in, at most 10 records.",
    ),
) -> ScientificReactionKineticsResponse:
    """Return kinetics records for a reaction entry, sorted by review status, then newest.

    Path handle is strictly the reaction-entry resource: an integer
    ``reaction_entry.id`` or a public ref starting with ``rxe_``. A
    ``chem_reaction.id`` (or any other prefix) returns 422 / 404.
    Provenance keys are always present; TS-chain fields are populated
    only for TS-backed records. Default sort is review
    status, then newest, then id (temperature coverage and evidence are
    reported per record, not ranked). ``sort=`` is rejected (v0).
    """
    # Validate the request (pressure alias conflict, etc.) before resolving
    # the resource handle, so a malformed request is rejected with 422
    # regardless of whether the reaction entry exists (request validation
    # precedes resource lookup).
    request = caller_input(
        KineticsReadRequest,
        coverage_temperature_min_k=coverage_temperature_min_k,
        coverage_temperature_max_k=coverage_temperature_max_k,
        pressure_bar=pressure_bar,
        pressure=pressure,
        model_kind=model_kind,
        level_of_theory_id=level_of_theory_id,
        level_of_theory_ref=level_of_theory_ref,
        software=software,
        method=method,
        basis=basis,
        software_version=software_version,
        workflow_tool=workflow_tool,
        workflow_tool_version=workflow_tool_version,
        method_family=method_family,
        dft_rung_min=dft_rung_min,
        dft_rung_max=dft_rung_max,
        scientific_origin=scientific_origin,
        min_review_status=min_review_status,
        include_rejected=include_rejected,
        include_deprecated=include_deprecated,
        sort=sort,
        include=parse_include(include),
        offset=offset,
        cursor=cursor,
        limit=limit,
        check_inputs=check_inputs,
    )
    resolved_reaction_entry_id = resolve_reaction_entry_handle(session, reaction_entry_id)
    require_bounded_input_check(request_include=request.include, check_inputs=check_inputs, limit=limit)
    payload = get_reaction_kinetics(
        session,
        reaction_entry_id=resolved_reaction_entry_id,
        request=request,
        with_sources=True,
    )
    payload = attach_reference_list(
        payload,
        session,
        reference_page,
        lambda page: get_reaction_kinetics(
            session,
            reaction_entry_id=resolved_reaction_entry_id,
            request=request.model_copy(update=page.as_update()),
            with_sources=True,
        ),
    )
    visibility = prepare_assessment_response(
        session,
        payload,
        attach_assessments=attach_kinetics_assessments,
        check_inputs=check_inputs,
    )
    visibility = omit_trust_unless_requested(visibility, payload, scope=SEARCH_SCOPE)
    return omit_unrequested_sections(
        visibility,
        payload,
        table=KINETICS_RECORD_SECTIONS,
        scope=SEARCH_SCOPE,
    )
