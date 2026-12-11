"""GET + POST /api/v1/scientific/kinetics/search."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.routes.scientific._common import OFFSET_DESCRIPTION, CursorQuery, parse_include
from app.api.routes.scientific._profile import PROFILE_QUERY_KEYS
from app.api.routes.scientific._reference import REFERENCE_PAGING_QUERY_KEYS, reference_paging
from app.api.routes.scientific._removed_parameters import removed_query_guard
from app.api.routes.scientific._response import (
    ANYWHERE_SCOPE,
    omit_trust_unless_requested,
    prepare_assessment_response,
    refuse_check_inputs,
)
from app.api.server_faults import ServerFaultRoute, caller_input
from app.chemistry.method_families import MethodFamily
from app.db.models.common import (
    KineticsModelKind,
    ReactionOrientationQuery,
    RecordReviewStatus,
    ScientificOriginKind,
)
from app.schemas.reads.removed_parameters import KINETICS_SEARCH as _REMOVED_PARAMETERS
from app.schemas.reads.scientific_kinetics_search import (
    KineticsSearchRequest,
    ScientificKineticsSearchResponse,
)
from app.schemas.reads.scientific_reactions import (
    ReactionMatchMode,
)
from app.services.scientific_read.kinetics_search import search_kinetics
from app.services.scientific_read.public_assessments import (
    attach_kinetics_assessments,
)
from app.services.scientific_read.reference_list import ReferencePage, attach_reference_list

router = APIRouter(route_class=ServerFaultRoute, prefix="/kinetics")

# The router-level ``?profile=`` dependency puts these two keys on every
# scientific operation, POSTs included, so they must be allowed through the
# "search fields belong in the body" guard. Everything else is still
# rejected rather than silently ignored.
_POST_ALLOWED_QS_KEYS: set[str] = set(PROFILE_QUERY_KEYS) | REFERENCE_PAGING_QUERY_KEYS


@router.get(
    "/search",
    response_model=ScientificKineticsSearchResponse,
    dependencies=[
        Depends(removed_query_guard(_REMOVED_PARAMETERS)),
        Depends(refuse_check_inputs),
    ],
)
def kinetics_search_get(
    session: Session = Depends(get_db),
    reference_page: ReferencePage = Depends(reference_paging),
    reactants: list[str] | None = Query(None),
    products: list[str] | None = Query(None),
    reactant_entry_refs: list[str] | None = Query(None),
    product_entry_refs: list[str] | None = Query(None),
    orientation: ReactionOrientationQuery = Query(ReactionOrientationQuery.any),
    match: ReactionMatchMode = Query(ReactionMatchMode.contains),
    family: str | None = Query(None),
    reaction_ref: str | None = Query(None),
    reaction_entry_ref: str | None = Query(None),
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
) -> ScientificKineticsSearchResponse:
    """Chemistry-first kinetics search by reactants/products.

    Repeated ``reactants=`` and ``products=`` are accepted on the GET form.
    ``match=contains`` (the default) means every queried species must appear
    in that role and an omitted side constrains nothing; ``match=exact``
    demands the whole equation. For complex reactant/product lists
    (especially with bracket-heavy SMILES), prefer the POST form. Returns
    kinetics records with the resolved reaction/reaction_entry identity
    attached. Every matching record is returned, ordered by the record's own
    review status, then newest deposition, then id. ``collapse`` is refused
    (422); ``POST /reaction-entries/{ref}/kinetics/select`` answers
    "give me one".
    """
    request = caller_input(
        KineticsSearchRequest,
        reactants=reactants or [],
        products=products or [],
        reactant_entry_refs=reactant_entry_refs or [],
        product_entry_refs=product_entry_refs or [],
        orientation=orientation,
        match=match,
        family=family,
        reaction_ref=reaction_ref,
        reaction_entry_ref=reaction_entry_ref,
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
    )
    payload = search_kinetics(session, request, with_sources=True)
    payload = attach_reference_list(
        payload,
        session,
        reference_page,
        lambda page: search_kinetics(session, request.model_copy(update=page.as_update()), with_sources=True),
    )
    visibility = prepare_assessment_response(
        session,
        payload,
        attach_assessments=attach_kinetics_assessments,
    )
    # ``ANYWHERE_SCOPE``, not ``SEARCH_SCOPE``: a record's top level here is
    # exactly ``['kinetics', 'reaction']`` and ``trust`` sits inside the
    # ``kinetics`` wrapper. See the longer note on the thermo twin.
    return omit_trust_unless_requested(visibility, payload, scope=ANYWHERE_SCOPE)


@router.post("/search", response_model=ScientificKineticsSearchResponse, dependencies=[Depends(refuse_check_inputs)])
def kinetics_search_post(
    request: Request,
    body: KineticsSearchRequest,
    session: Session = Depends(get_db),
    reference_page: ReferencePage = Depends(reference_paging),
) -> ScientificKineticsSearchResponse:
    """JSON-body variant for structured reactant/product queries.

    All search fields, filters, includes, offset, and limit live
    in the body. Query-string parameters are rejected. Body field ``sort``
    is rejected by the service layer (v0 sort policy).
    """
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
    payload = search_kinetics(session, body, with_sources=True)
    payload = attach_reference_list(
        payload,
        session,
        reference_page,
        lambda page: search_kinetics(session, body.model_copy(update=page.as_update()), with_sources=True),
    )
    visibility = prepare_assessment_response(
        session,
        payload,
        attach_assessments=attach_kinetics_assessments,
    )
    return omit_trust_unless_requested(visibility, payload, scope=ANYWHERE_SCOPE)
