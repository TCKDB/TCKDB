"""GET + POST /api/v1/scientific/reactions/search."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.routes.scientific._common import OFFSET_DESCRIPTION, CursorQuery, parse_include
from app.api.routes.scientific._profile import PROFILE_QUERY_KEYS
from app.api.routes.scientific._reference import REFERENCE_PAGING_QUERY_KEYS, reference_paging
from app.api.routes.scientific._removed_parameters import removed_query_guard
from app.api.server_faults import ServerFaultRoute, caller_input
from app.db.models.common import ReactionOrientationQuery, RecordReviewStatus
from app.schemas.reads.removed_parameters import REACTIONS as _REMOVED_PARAMETERS
from app.schemas.reads.scientific_reactions import (
    ReactionMatchMode,
    ReactionSearchRequest,
    ScientificReactionSearchResponse,
)
from app.services.scientific_read.internal_ids import (
    apply_internal_ids_visibility,
)
from app.services.scientific_read.reactions import search_reactions
from app.services.scientific_read.reference_list import ReferencePage, attach_reference_list

router = APIRouter(route_class=ServerFaultRoute, prefix="/reactions")


@router.get(
    "/search",
    response_model=ScientificReactionSearchResponse,
    dependencies=[Depends(removed_query_guard(_REMOVED_PARAMETERS))],
)
def reaction_search_get(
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
    min_review_status: RecordReviewStatus | None = Query(None),
    include_rejected: bool = Query(False),
    include_deprecated: bool = Query(False),
    sort: str | None = Query(None),
    include: list[str] | None = Query(None),
    offset: int = Query(0, ge=0, description=OFFSET_DESCRIPTION),
    cursor: CursorQuery = None,
    limit: int = Query(50, ge=1, le=200),
) -> ScientificReactionSearchResponse:
    """Discover reaction entries by reactants/products with availability + trust.

    Repeated ``reactants=`` and ``products=`` are accepted and preserve list
    order. ``orientation`` (``as_queried``, ``opposite``, default ``any``) says how a returned entry may be
    written relative to the query; each record carries ``entry_orientation``. ``sort=`` is rejected (v0).

    ``reactant_entry_refs`` / ``product_entry_refs`` name species entries by public ref: only the entries that hold
    them are returned, ``orientation`` applies to those entries, and each reads ``as_queried`` or ``opposite`` by them.
    A ref whose species is not among the SMILES of its side, or that is on no side of ``reaction_ref`` /
    ``reaction_entry_ref``, is refused (422 ``species_entry_ref_contradicts_query``); a ref that names no entry returns
    nothing. Named by SMILES alone, an entry whose two sides are different entries of one species is
    ``same_species_different_entries``.

    ``match=contains`` (the default) means set containment per role, so
    ``?reactants=NN`` returns every reaction with NN among its reactants and
    leaves the product side unconstrained. ``match=exact`` asks for precisely
    one equation, both sides, counts included.
    """
    request = caller_input(
        ReactionSearchRequest,
        reactants=reactants or [],
        products=products or [],
        reactant_entry_refs=reactant_entry_refs or [],
        product_entry_refs=product_entry_refs or [],
        orientation=orientation,
        match=match,
        family=family,
        reaction_ref=reaction_ref,
        reaction_entry_ref=reaction_entry_ref,
        min_review_status=min_review_status,
        include_rejected=include_rejected,
        include_deprecated=include_deprecated,
        sort=sort,
        include=parse_include(include),
        offset=offset,
        cursor=cursor,
        limit=limit,
    )
    payload = search_reactions(session, request, entry_wall=True)
    payload = attach_reference_list(
        payload,
        session,
        reference_page,
        lambda page: search_reactions(session, request.model_copy(update=page.as_update()), entry_wall=True),
    )
    return apply_internal_ids_visibility(payload)


# Allowed query-string keys on the POST endpoint. Any other key produces
# 422 ``post_search_fields_must_be_in_body``.
# The router-level ``?profile=`` dependency puts these two keys on every
# scientific operation, POSTs included, so they must be allowed through the
# "search fields belong in the body" guard. Everything else is still
# rejected rather than silently ignored.
_POST_ALLOWED_QS_KEYS: set[str] = set(PROFILE_QUERY_KEYS) | REFERENCE_PAGING_QUERY_KEYS


@router.post("/search", response_model=ScientificReactionSearchResponse)
def reaction_search_post(
    request: Request,
    body: ReactionSearchRequest,
    session: Session = Depends(get_db),
    reference_page: ReferencePage = Depends(reference_paging),
) -> ScientificReactionSearchResponse:
    """JSON-body variant of reaction search for complex reactant/product lists.

    All search fields, filters, includes, offset, and limit live in
    the body. Query-string parameters are rejected,
    except for any infrastructure-level params that may be added later. Body
    field ``sort`` is rejected by the service layer (v0 sort policy).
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
    payload = search_reactions(session, body, entry_wall=True)
    payload = attach_reference_list(
        payload,
        session,
        reference_page,
        lambda page: search_reactions(session, body.model_copy(update=page.as_update()), entry_wall=True),
    )
    return apply_internal_ids_visibility(payload)
