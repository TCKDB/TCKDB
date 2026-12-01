"""GET /api/v1/scientific/species/search."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.routes.scientific._common import OFFSET_DESCRIPTION, CursorQuery, parse_include
from app.api.routes.scientific._response import (
    ANYWHERE_SCOPE,
    SPECIES_SEARCH_SECTIONS,
    omit_unrequested_sections,
)
from app.api.server_faults import ServerFaultRoute, caller_input
from app.db.models.common import (
    RecordReviewStatus,
    SpeciesEntryStateKind,
    StationaryPointKind,
)
from app.schemas.reads.removed_parameters import SPECIES as _REMOVED_PARAMETERS
from app.schemas.reads.removed_parameters import reject_removed_query_params
from app.schemas.reads.scientific_species import (
    ScientificSpeciesSearchResponse,
    SpeciesSearchRequest,
)
from app.services.scientific_read.internal_ids import (
    apply_internal_ids_visibility,
)
from app.services.scientific_read.species import search_species

router = APIRouter(route_class=ServerFaultRoute, prefix="/species")


@router.get("/search", response_model=ScientificSpeciesSearchResponse)
def species_search(
    http_request: Request,
    session: Session = Depends(get_db),
    smiles: str | None = Query(None),
    inchi: str | None = Query(None),
    inchi_key: str | None = Query(None),
    formula: str | None = Query(None),
    charge: int | None = Query(None),
    multiplicity: int | None = Query(None),
    electronic_state_kind: SpeciesEntryStateKind | None = Query(None),
    species_entry_kind: StationaryPointKind | None = Query(None),
    species_ref: str | None = Query(None),
    species_entry_ref: str | None = Query(None),
    min_review_status: RecordReviewStatus | None = Query(None),
    include_rejected: bool = Query(False),
    include_deprecated: bool = Query(False),
    sort: str | None = Query(None),
    include: list[str] | None = Query(None),
    offset: int = Query(0, ge=0, description=OFFSET_DESCRIPTION),
    cursor: CursorQuery = None,
    limit: int = Query(50, ge=1, le=200),
) -> ScientificSpeciesSearchResponse:
    """Discover species by chemical identity with per-entry trust + availability.

    Multiple identifiers AND-combine; inconsistent identifiers return an
    empty result set rather than 422, but a ``charge`` that contradicts the
    one a ``smiles`` draws is refused (``species_smiles_charge_mismatch``).
    Client-supplied ``sort=`` is rejected
    with 422 (``client_sort_not_supported``).
    """
    reject_removed_query_params(http_request, _REMOVED_PARAMETERS)
    request = caller_input(
        SpeciesSearchRequest,
        smiles=smiles,
        inchi=inchi,
        inchi_key=inchi_key,
        formula=formula,
        charge=charge,
        multiplicity=multiplicity,
        electronic_state_kind=electronic_state_kind,
        species_entry_kind=species_entry_kind,
        species_ref=species_ref,
        species_entry_ref=species_entry_ref,
        min_review_status=min_review_status,
        include_rejected=include_rejected,
        include_deprecated=include_deprecated,
        sort=sort,
        include=parse_include(include),
        offset=offset,
        cursor=cursor,
        limit=limit,
    )
    payload = search_species(session, request)
    visibility = apply_internal_ids_visibility(payload)
    # The four summaries sit at ``records[*].entries[*]``, two levels below
    # the record root, so no record-shaped scope reaches them.
    return omit_unrequested_sections(
        visibility,
        payload,
        table=SPECIES_SEARCH_SECTIONS,
        scope=ANYWHERE_SCOPE,
    )
