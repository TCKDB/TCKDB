"""Scientific Network / PDep endpoints — detail surface + search."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.routes._legacy_reads import RECORD_TIER_HEADER, RECORD_TIER_HEADER_SPEC
from app.api.routes.scientific._actor import publish_read_actor
from app.api.routes.scientific._common import OFFSET_DESCRIPTION, CursorQuery, parse_include
from app.api.routes.scientific._profile import PROFILE_QUERY_KEYS
from app.api.routes.scientific._reference import REFERENCE_PAGING_QUERY_KEYS, reference_paging
from app.api.routes.scientific._response import (
    DETAIL_SCOPE,
    NETWORK_KINETICS_RECORD_SECTIONS,
    NETWORK_RECORD_SECTIONS,
    NETWORK_SOLVE_RECORD_SECTIONS,
    SEARCH_SCOPE,
    omit_unrequested_sections,
)
from app.api.server_faults import ServerFaultRoute, caller_input
from app.db.models.common import (
    NetworkKineticsModelKind,
    NetworkSolveKind,
    NetworkSolveMethod,
    RecordReviewStatus,
)
from app.schemas.reads.scientific_network import (
    ScientificNetworkDetailResponse,
    ScientificNetworkSolveDetailResponse,
)
from app.schemas.reads.scientific_network_kinetics import (
    ScientificNetworkKineticsDetailResponse,
)
from app.schemas.reads.scientific_network_kinetics_batch_evaluate import (
    NetworkKineticsBatchEvaluateRequest,
    NetworkKineticsBatchEvaluateResponse,
)
from app.schemas.reads.scientific_network_kinetics_evaluate import (
    NetworkKineticsEvaluateResponse,
)
from app.schemas.reads.scientific_network_kinetics_search import (
    NetworkKineticsSearchRequest,
    ScientificNetworkKineticsSearchResponse,
)
from app.schemas.reads.scientific_network_search import (
    NetworkSearchRequest,
    ScientificNetworkSearchResponse,
)
from app.schemas.reads.scientific_network_solve_search import (
    NetworkSolveSearchRequest,
    ScientificNetworkSolveSearchResponse,
)
from app.services.scientific_read import internal_ids
from app.services.scientific_read.internal_ids import (
    apply_internal_ids_visibility,
)
from app.services.scientific_read.network_kinetics import (
    evaluate_network_kinetics,
    get_network_kinetics,
)
from app.services.scientific_read.network_kinetics_batch_evaluate import (
    evaluate_network_kinetics_batch,
)
from app.services.scientific_read.network_kinetics_search import (
    search_network_kinetics,
)
from app.services.scientific_read.network_solves_search import (
    search_network_solves,
)
from app.services.scientific_read.networks import get_network, get_network_solve
from app.services.scientific_read.networks_search import search_networks
from app.services.scientific_read.ref_guard import current_ref_guard_context
from app.services.scientific_read.reference_list import ReferencePage, attach_reference_list

router = APIRouter(route_class=ServerFaultRoute, prefix="/networks")
solve_router = APIRouter(route_class=ServerFaultRoute, prefix="/network-solves")
kinetics_router = APIRouter(route_class=ServerFaultRoute, prefix="/network-kinetics")


# The router-level ``?profile=`` dependency puts these two keys on every
# scientific operation, POSTs included, so they must be allowed through the
# "search fields belong in the body" guard. Everything else is still
# rejected rather than silently ignored.
_POST_ALLOWED_QS_KEYS: set[str] = set(PROFILE_QUERY_KEYS) | REFERENCE_PAGING_QUERY_KEYS


@router.get(
    "/search", response_model=ScientificNetworkSearchResponse
)
def scientific_networks_search_get(
    session: Session = Depends(get_db),
    network_ref: str | None = Query(None),
    species_ref: str | None = Query(None),
    species_entry_ref: str | None = Query(None),
    reaction_ref: str | None = Query(None),
    reaction_entry_ref: str | None = Query(None),
    surface_key: str | None = Query(None, description="Surface key of the network, e.g. H4N2.q0; matched exactly once its elements are in Hill order."),
    well_species_entry_ref: str | None = Query(
        None, description="The species entry of a well of the network (a well is one species; not a fragment, not a bath gas)."
    ),
    has_species: bool | None = Query(None),
    has_reactions: bool | None = Query(None),
    has_states: bool | None = Query(None),
    has_channels: bool | None = Query(None),
    has_solves: bool | None = Query(None),
    has_kinetics: bool | None = Query(None),
    has_chebyshev: bool | None = Query(None),
    has_plog: bool | None = Query(None),
    has_point_kinetics: bool | None = Query(None),
    method: str | None = Query(None),
    basis: str | None = Query(None),
    software: str | None = Query(None),
    software_version: str | None = Query(None),
    workflow_tool: str | None = Query(None),
    workflow_tool_version: str | None = Query(None),
    temperature_min: float | None = Query(None),
    temperature_max: float | None = Query(None),
    pressure_min: float | None = Query(None),
    pressure_max: float | None = Query(None),
    min_review_status: RecordReviewStatus | None = Query(None),
    include_rejected: bool = Query(False),
    include_deprecated: bool = Query(False),
    sort: str | None = Query(None),
    include: list[str] | None = Query(None),
    offset: int = Query(0, ge=0, description=OFFSET_DESCRIPTION),
    cursor: CursorQuery = None,
    limit: int = Query(50, ge=1, le=200),
):
    """MVP scientific network search.

    AND-combines the supplied filters; at least one meaningful filter
    required. Explicit ``False`` bool filter values count as
    meaningful.
    """
    request_obj = caller_input(
        NetworkSearchRequest,
        network_ref=network_ref,
        species_ref=species_ref,
        species_entry_ref=species_entry_ref,
        reaction_ref=reaction_ref,
        reaction_entry_ref=reaction_entry_ref,
        surface_key=surface_key,
        well_species_entry_ref=well_species_entry_ref,
        has_species=has_species,
        has_reactions=has_reactions,
        has_states=has_states,
        has_channels=has_channels,
        has_solves=has_solves,
        has_kinetics=has_kinetics,
        has_chebyshev=has_chebyshev,
        has_plog=has_plog,
        has_point_kinetics=has_point_kinetics,
        method=method,
        basis=basis,
        software=software,
        software_version=software_version,
        workflow_tool=workflow_tool,
        workflow_tool_version=workflow_tool_version,
        temperature_min=temperature_min,
        temperature_max=temperature_max,
        pressure_min=pressure_min,
        pressure_max=pressure_max,
        min_review_status=min_review_status,
        include_rejected=include_rejected,
        include_deprecated=include_deprecated,
        sort=sort,
        include=parse_include(include),
        offset=offset,
        cursor=cursor,
        limit=limit,
    )
    payload = search_networks(session, request_obj)
    visibility = apply_internal_ids_visibility(payload)
    return omit_unrequested_sections(
        visibility,
        payload,
        table=NETWORK_RECORD_SECTIONS,
        scope=SEARCH_SCOPE,
    )


@router.post(
    "/search", response_model=ScientificNetworkSearchResponse
)
def scientific_networks_search_post(
    request: Request,
    body: NetworkSearchRequest,
    session: Session = Depends(get_db),
):
    """JSON-body variant of /scientific/networks/search."""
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
    payload = search_networks(session, body)
    visibility = apply_internal_ids_visibility(payload)
    return omit_unrequested_sections(
        visibility,
        payload,
        table=NETWORK_RECORD_SECTIONS,
        scope=SEARCH_SCOPE,
    )


@router.get(
    "/{network_ref_or_id}",
    response_model=ScientificNetworkDetailResponse,
    dependencies=[Depends(publish_read_actor)],
)
def scientific_network_detail(
    network_ref_or_id: str = Path(..., min_length=1, max_length=64),
    session: Session = Depends(get_db),
    include: list[str] | None = Query(None),
):
    """Return one network as a scientific record.

    Path handle accepts an integer ``network.id`` or a public ref of
    the form ``net_…``. Wrong-prefix refs return 422
    ``handle_type_mismatch``; unknown refs / ids return 404.
    """
    payload = get_network(
        session,
        network_handle=network_ref_or_id,
        include=parse_include(include),
    )
    visibility = apply_internal_ids_visibility(payload)
    return omit_unrequested_sections(
        visibility,
        payload,
        table=NETWORK_RECORD_SECTIONS,
        scope=DETAIL_SCOPE,
    )


@router.post(
    "/{network_ref_or_id}/kinetics/evaluate",
    response_model=NetworkKineticsBatchEvaluateResponse,
)
def scientific_network_kinetics_batch_evaluate(
    request: Request,
    body: NetworkKineticsBatchEvaluateRequest,
    network_ref_or_id: str = Path(..., min_length=1, max_length=64),
    session: Session = Depends(get_db),
):
    """Evaluate every stored k(T,P) fit belonging to one network, in one call.

    The network-scoped batch companion to
    ``GET /scientific/network-kinetics/{ref}/evaluate``: that endpoint
    evaluates one stored fit, so a chart covering a whole network would
    need one request per fit (42 on the live hydrazine network — 21
    channels, each carrying both a Chebyshev and a PLOG fit). This
    endpoint evaluates all of them at one caller-supplied
    ``(temperature_k, pressure_bar)`` grid, in one request.

    Body carries the grid (JSON, not query params, since a chart-quality
    grid times a real network's fit count is larger than this repo's
    other POST-search-form bodies) — ``temperature_k`` and
    ``pressure_bar``, each a non-empty list of values, both required.
    Query-string keys other than ``profile``/``release`` (the router-level
    read-profile dependency) are rejected the same way the POST search
    endpoints on this surface reject them, so a caller cannot silently
    have a query-string field ignored.

    Response is keyed by ``network_kinetics_ref``, **not** by channel: a
    channel routinely carries more than one fit (Chebyshev + PLOG on the
    same channel is the norm here, not an edge case), and the two are
    never picked, preferred, averaged, or otherwise collapsed into one
    value — they can disagree materially. Every stored fit's evaluated
    points are served, each entry also carrying its ``channel_key`` +
    composition-hash pair and its ``network_solve_ref`` so a client can
    group and label the results honestly.

    Path handle accepts an integer ``network.id`` or a public ref of the
    form ``net_…``, matching every other detail surface here. A network
    that exists but has no stored kinetics yet returns ``fits: []``, not
    a 404.

    Two bounded-size 422s, checked in that order: a per-fit grid larger
    than ``settings.public_max_limit`` points
    (``network_kinetics_evaluate_grid_too_large`` — the exact cap and
    code the per-record endpoint enforces for one fit's own grid), and an
    aggregate ``fit_count * grid_size`` larger than that cap squared
    (``network_kinetics_batch_evaluate_grid_too_large``). Refused, never
    truncated — a chart silently missing channels would misrepresent the
    network's evaluated coverage as complete. See
    ``app/services/scientific_read/network_kinetics_batch_evaluate.py``
    for the exact arithmetic.

    A requested point outside a fit's own stated validity range is still
    evaluated but flagged ``in_range=False``, identically to the
    per-record endpoint (including PLOG's pressure axis being judged
    against its own fitted-pressure table rather than the envelope's
    ``pmin_bar``/``pmax_bar``) — never silently presented as interpolated.
    """
    forbidden = set(request.query_params.keys()) - _POST_ALLOWED_QS_KEYS
    if forbidden:
        raise HTTPException(
            status_code=422,
            detail=(
                "post_search_fields_must_be_in_body: query-string keys "
                f"{sorted(forbidden)!r} are not accepted on POST; supply "
                "temperature_k / pressure_bar in the JSON body."
            ),
        )
    payload = evaluate_network_kinetics_batch(
        session,
        network_handle=network_ref_or_id,
        temperatures_k=body.temperature_k,
        pressures_bar=body.pressure_bar,
    )
    # The response has no envelope, so it does not pass ``apply_internal_ids_visibility``; the guard is called here.
    internal_ids.withhold_for_current_request(payload)
    return payload


@solve_router.get(
    "/search", response_model=ScientificNetworkSolveSearchResponse
)
def scientific_network_solves_search_get(
    session: Session = Depends(get_db),
    reference_page: ReferencePage = Depends(reference_paging),
    network_solve_ref: str | None = Query(None),
    network_ref: str | None = Query(None),
    kind: NetworkSolveKind | None = Query(None),
    solve_method: NetworkSolveMethod | None = Query(None),
    temperature_min: float | None = Query(None),
    temperature_max: float | None = Query(None),
    pressure_min: float | None = Query(None),
    pressure_max: float | None = Query(None),
    has_bath_gas: bool | None = Query(None),
    has_energy_transfer: bool | None = Query(None),
    has_source_calculations: bool | None = Query(None),
    has_kinetics: bool | None = Query(None),
    has_chebyshev: bool | None = Query(None),
    has_plog: bool | None = Query(None),
    has_point_kinetics: bool | None = Query(None),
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
    """MVP scientific network-solve search.

    AND-combines the supplied filters; at least one meaningful
    filter required. Explicit ``False`` bool filter values count as
    meaningful. ``kind`` selects by origin — ``computed`` for rates this
    database can re-derive, ``reported`` for rates transcribed from a
    publication. ``solve_method`` filters
    ``NetworkSolve.me_method`` (the master-equation method, one of the ``NetworkSolveMethod`` tokens);
    ``method`` / ``basis`` filter through the source-calculation
    level-of-theory join.
    """
    request_obj = caller_input(
        NetworkSolveSearchRequest,
        network_solve_ref=network_solve_ref,
        network_ref=network_ref,
        kind=kind,
        solve_method=solve_method,
        temperature_min=temperature_min,
        temperature_max=temperature_max,
        pressure_min=pressure_min,
        pressure_max=pressure_max,
        has_bath_gas=has_bath_gas,
        has_energy_transfer=has_energy_transfer,
        has_source_calculations=has_source_calculations,
        has_kinetics=has_kinetics,
        has_chebyshev=has_chebyshev,
        has_plog=has_plog,
        has_point_kinetics=has_point_kinetics,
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
    payload = search_network_solves(session, request_obj, with_sources=True)
    payload = attach_reference_list(
        payload,
        session,
        reference_page,
        lambda page: search_network_solves(session, request_obj.model_copy(update=page.as_update()), with_sources=True),
    )
    visibility = apply_internal_ids_visibility(payload)
    return omit_unrequested_sections(
        visibility,
        payload,
        table=NETWORK_SOLVE_RECORD_SECTIONS,
        scope=SEARCH_SCOPE,
    )


@solve_router.post(
    "/search", response_model=ScientificNetworkSolveSearchResponse
)
def scientific_network_solves_search_post(
    request: Request,
    body: NetworkSolveSearchRequest,
    session: Session = Depends(get_db),
    reference_page: ReferencePage = Depends(reference_paging),
):
    """JSON-body variant of /scientific/network-solves/search."""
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
    payload = search_network_solves(session, body, with_sources=True)
    payload = attach_reference_list(
        payload,
        session,
        reference_page,
        lambda page: search_network_solves(session, body.model_copy(update=page.as_update()), with_sources=True),
    )
    visibility = apply_internal_ids_visibility(payload)
    return omit_unrequested_sections(
        visibility,
        payload,
        table=NETWORK_SOLVE_RECORD_SECTIONS,
        scope=SEARCH_SCOPE,
    )


@solve_router.get(
    "/{network_solve_ref_or_id}",
    response_model=ScientificNetworkSolveDetailResponse,
    dependencies=[Depends(publish_read_actor)],
)
def scientific_network_solve_detail(
    network_solve_ref_or_id: str = Path(..., min_length=1, max_length=64),
    session: Session = Depends(get_db),
    include: list[str] | None = Query(None),
):
    """Return one network-solve as a scientific record.

    Path handle accepts an integer ``network_solve.id`` or a public
    ref of the form ``nsolve_…``. Wrong-prefix refs return 422
    ``handle_type_mismatch``; unknown refs / ids return 404.
    """
    payload = get_network_solve(
        session,
        network_solve_handle=network_solve_ref_or_id,
        include=parse_include(include),
        with_sources=True,
    )
    visibility = apply_internal_ids_visibility(payload)
    return omit_unrequested_sections(
        visibility,
        payload,
        table=NETWORK_SOLVE_RECORD_SECTIONS,
        scope=DETAIL_SCOPE,
    )


@kinetics_router.get(
    "/search", response_model=ScientificNetworkKineticsSearchResponse
)
def scientific_network_kinetics_search_get(
    session: Session = Depends(get_db),
    reference_page: ReferencePage = Depends(reference_paging),
    network_kinetics_ref: str | None = Query(None),
    network_ref: str | None = Query(None),
    network_solve_ref: str | None = Query(None),
    source_species_entry_refs: list[str] | None = Query(None),
    sink_species_entry_refs: list[str] | None = Query(None),
    source_smiles: list[str] | None = Query(None),
    sink_smiles: list[str] | None = Query(None),
    model_kind: NetworkKineticsModelKind | None = Query(None),
    temperature_min: float | None = Query(None),
    temperature_max: float | None = Query(None),
    pressure_min: float | None = Query(None),
    pressure_max: float | None = Query(None),
    has_chebyshev: bool | None = Query(None),
    has_plog: bool | None = Query(None),
    has_points: bool | None = Query(None),
    has_source_calculations: bool | None = Query(None),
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
    """MVP scientific network-kinetics search.

    AND-combines the supplied filters; at least one meaningful filter
    required. Explicit ``False`` bool filter values count as
    meaningful. ``model_kind`` narrows on
    ``NetworkKinetics.model_kind`` (Chebyshev / PLOG / tabulated);
    ``method`` / ``basis`` / ``software`` / ``workflow_tool`` filters
    route through the parent solve's source-calc graph. Review state
    is inherited from the parent solve.
    """
    request_obj = caller_input(
        NetworkKineticsSearchRequest,
        network_kinetics_ref=network_kinetics_ref,
        network_ref=network_ref,
        network_solve_ref=network_solve_ref,
        source_species_entry_refs=source_species_entry_refs or [],
        sink_species_entry_refs=sink_species_entry_refs or [],
        source_smiles=source_smiles or [],
        sink_smiles=sink_smiles or [],
        model_kind=model_kind,
        temperature_min=temperature_min,
        temperature_max=temperature_max,
        pressure_min=pressure_min,
        pressure_max=pressure_max,
        has_chebyshev=has_chebyshev,
        has_plog=has_plog,
        has_points=has_points,
        has_source_calculations=has_source_calculations,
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
    payload = search_network_kinetics(session, request_obj)
    payload = attach_reference_list(
        payload,
        session,
        reference_page,
        lambda page: search_network_kinetics(session, request_obj.model_copy(update=page.as_update())),
    )
    visibility = apply_internal_ids_visibility(payload)
    return omit_unrequested_sections(
        visibility,
        payload,
        table=NETWORK_KINETICS_RECORD_SECTIONS,
        scope=SEARCH_SCOPE,
    )


@kinetics_router.post(
    "/search", response_model=ScientificNetworkKineticsSearchResponse
)
def scientific_network_kinetics_search_post(
    request: Request,
    body: NetworkKineticsSearchRequest,
    session: Session = Depends(get_db),
    reference_page: ReferencePage = Depends(reference_paging),
):
    """JSON-body variant of /scientific/network-kinetics/search."""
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
    payload = search_network_kinetics(session, body)
    payload = attach_reference_list(
        payload,
        session,
        reference_page,
        lambda page: search_network_kinetics(session, body.model_copy(update=page.as_update())),
    )
    visibility = apply_internal_ids_visibility(payload)
    return omit_unrequested_sections(
        visibility,
        payload,
        table=NETWORK_KINETICS_RECORD_SECTIONS,
        scope=SEARCH_SCOPE,
    )


@kinetics_router.get(
    "/{network_kinetics_ref_or_id}",
    response_model=ScientificNetworkKineticsDetailResponse,
)
def scientific_network_kinetics_detail(
    network_kinetics_ref_or_id: str = Path(..., min_length=1, max_length=64),
    session: Session = Depends(get_db),
    include: list[str] | None = Query(None),
):
    """Return one network-kinetics record as a scientific projection.

    Path handle accepts an integer ``network_kinetics.id`` or a public
    ref of the form ``nkin_…``. Wrong-prefix refs return 422
    ``handle_type_mismatch``; unknown refs / ids return 404.

    Default response carries the kinetics core block + parent network,
    solve, and channel context + bounded evidence and
    available_sections summaries. The model-specific payloads
    (Chebyshev coefficient matrix, PLOG rows, point-tabulated triples)
    are deferred behind explicit include tokens. ``include=points`` is
    capped at ``settings.public_max_limit`` rows; the response carries
    ``points_truncated`` + ``point_count_total`` so callers can detect
    the cap and refine their request.
    """
    payload = get_network_kinetics(
        session,
        network_kinetics_handle=network_kinetics_ref_or_id,
        include=parse_include(include),
    )
    visibility = apply_internal_ids_visibility(payload)
    return omit_unrequested_sections(
        visibility,
        payload,
        table=NETWORK_KINETICS_RECORD_SECTIONS,
        scope=DETAIL_SCOPE,
    )


@kinetics_router.get(
    "/{network_kinetics_ref_or_id}/evaluate",
    response_model=NetworkKineticsEvaluateResponse,
    responses={200: {"description": "Successful Response", "headers": {RECORD_TIER_HEADER: RECORD_TIER_HEADER_SPEC}}},
)
def scientific_network_kinetics_evaluate(
    response: Response,
    network_kinetics_ref_or_id: str = Path(..., min_length=1, max_length=64),
    session: Session = Depends(get_db),
    temperature_k: list[float] = Query(
        ..., description="One or more temperatures, K. Repeatable."
    ),
    pressure_bar: list[float] = Query(
        ..., description="One or more pressures, bar. Repeatable."
    ),
):
    """Evaluate one stored k(T,P) fit at a grid of (T, P) points.

    Server-side evaluation only — see
    ``app/chemistry/network_kinetics_eval.py`` for the Chebyshev and PLOG
    formulas. The archive does not publish client-side Chebyshev/PLOG
    math, since a wrong evaluation produces a rate coefficient that
    looks entirely plausible.

    Path handle accepts an integer ``network_kinetics.id`` or a public
    ref of the form ``nkin_…``, matching every other detail surface
    here. ``temperature_k`` / ``pressure_bar`` are each repeatable query
    parameters (``?temperature_k=300&temperature_k=500&pressure_bar=1``);
    the response's ``points`` is their Cartesian product, so one request
    covers a full chart grid. The product is capped
    (``settings.public_max_limit``) and refused with 422
    ``network_kinetics_evaluate_grid_too_large`` above the cap, rather
    than silently truncated.

    A requested point outside the fit's own stated validity range on
    either axis is still evaluated — extrapolation is mathematically
    well-defined for both supported forms — but its ``in_range`` flag
    is ``False``. Never silently presented as interpolated. For
    Chebyshev that range is exactly ``[tmin_k, tmax_k]`` x
    ``[pmin_bar, pmax_bar]`` as echoed on the response; for PLOG the
    pressure axis is judged against the fit's own table of fitted
    pressures instead (see
    ``NetworkKineticsEvaluatedPoint`` for why), with temperature judged
    against the same ``tmin_k``/``tmax_k``.
    """
    payload = evaluate_network_kinetics(
        session,
        network_kinetics_handle=network_kinetics_ref_or_id,
        temperatures_k=temperature_k,
        pressures_bar=pressure_bar,
    )
    # The response has no envelope, so it does not pass ``apply_internal_ids_visibility``; the guard is called here.
    internal_ids.withhold_for_current_request(payload)
    # The body has no place for a tier marker: a reference-tier fit served on request says so in a header.
    context = current_ref_guard_context()
    if context is not None and context.reference_subject_refs:
        response.headers[RECORD_TIER_HEADER] = "reference"
    return payload
