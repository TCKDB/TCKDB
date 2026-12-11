"""Species-entry-scoped scientific subresource reads.

Three thin list endpoints that mirror
``GET /scientific/species-entries/{id}/thermo``:

- ``GET /scientific/species-entries/{species_entry_id}/statmech``
- ``GET /scientific/species-entries/{species_entry_id}/transport``
- ``GET /scientific/species-entries/{species_entry_id}/observations``

The first two close the species-centered read asymmetry: thermo already
had a per-entry read while statmech / transport only had record-grain
detail + broad search. Each returns the existing statmech / transport
search response envelope with records pinned to the species entry. Both
expose opt-in compact ``include=assessments`` summaries; their existing
``include=trust`` policy remains unchanged (trust is opt-in only and
``include=all`` does not surface either token).

``observations`` is the public read of
``molecular_property_observation``. Unlike its two siblings above, it is not a candidate
*product* with review-rank-selection semantics — it is a raw external
observation — so it carries no ``include=trust`` / ``include=assessments``
and no pick-one knob. It still shares the same
review-badge, pagination and disclosure-envelope machinery (see
``app/services/scientific_read/observations.py``).

The path parameter accepts either the integer ``species_entry.id`` or
a public ref of the form ``spe_…`` (the template name stays
``{species_entry_id}``).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.routes.scientific._common import OFFSET_DESCRIPTION, CursorQuery, parse_include
from app.api.routes.scientific._reference import reference_paging
from app.api.routes.scientific._removed_parameters import removed_query_guard
from app.api.routes.scientific._response import (
    SEARCH_SCOPE,
    STATMECH_RECORD_SECTIONS,
    TRANSPORT_RECORD_SECTIONS,
    omit_trust_unless_requested,
    omit_unrequested_sections,
    prepare_assessment_response,
    refuse_check_inputs,
)
from app.api.server_faults import ServerFaultRoute
from app.db.models.common import RecordReviewStatus
from app.schemas.reads.removed_parameters import STATMECH as _STATMECH_REMOVED
from app.schemas.reads.removed_parameters import TRANSPORT as _TRANSPORT_REMOVED
from app.schemas.reads.scientific_observation import (
    ScientificSpeciesObservationsResponse,
)
from app.schemas.reads.scientific_statmech_search import (
    ScientificStatmechSearchResponse,
)
from app.schemas.reads.scientific_transport_search import (
    ScientificTransportSearchResponse,
)
from app.services.scientific_read.handles import resolve_species_entry_handle
from app.services.scientific_read.internal_ids import (
    apply_internal_ids_visibility,
)
from app.services.scientific_read.observations import get_species_observations
from app.services.scientific_read.public_assessments import (
    attach_statmech_assessments,
    attach_transport_assessments,
)
from app.services.scientific_read.reference_list import ReferencePage, attach_reference_list
from app.services.scientific_read.species_statmech import get_species_statmech
from app.services.scientific_read.species_transport import (
    get_species_transport,
)

router = APIRouter(route_class=ServerFaultRoute, prefix="/species-entries")


@router.get(
    "/{species_entry_id}/statmech",
    response_model=ScientificStatmechSearchResponse,
    dependencies=[Depends(removed_query_guard(_STATMECH_REMOVED)), Depends(refuse_check_inputs)],
)
def species_statmech(
    species_entry_id: str = Path(..., min_length=1, max_length=64),
    session: Session = Depends(get_db),
    reference_page: ReferencePage = Depends(reference_paging),
    min_review_status: RecordReviewStatus | None = Query(None),
    include_rejected: bool = Query(False),
    include_deprecated: bool = Query(False),
    sort: str | None = Query(None),
    include: list[str] | None = Query(None),
    offset: int = Query(0, ge=0, description=OFFSET_DESCRIPTION),
    cursor: CursorQuery = None,
    limit: int = Query(50, ge=1, le=200),
):
    """Return statmech records for a species entry.

    Path handle is the species-entry resource: an integer
    ``species_entry.id`` or a public ref starting with ``spe_``. A
    wrong-prefix ref returns 422; an unknown entry returns 404.
    ``sort=`` is rejected (v0). ``include=assessments`` adds compact
    deterministic-trust and reproducibility freshness summaries, while
    ``include=trust`` adds the
    record's computed statmech rubric fragment per record; ``include=all`` does
    not include trust.

    Every statmech record for the entry is returned in display order (review
    status, then newest deposition, then id). The read never picks one:
    ``collapse`` and ``selection_policy`` are refused (422), and
    ``POST /statmech/select`` answers "give me one".
    """
    resolved_species_entry_id = resolve_species_entry_handle(
        session, species_entry_id
    )
    def run(page: ReferencePage | None = None):
        return get_species_statmech(
            session,
            species_entry_id=resolved_species_entry_id,
            include=parse_include(include),
            min_review_status=min_review_status,
            include_rejected=include_rejected,
            include_deprecated=include_deprecated,
            sort=sort,
            offset=page.offset if page else offset,
            cursor=page.token if page else cursor,
            limit=page.limit if page else limit,
            with_sources=True,
        )

    payload = attach_reference_list(run(), session, reference_page, run)
    visibility = prepare_assessment_response(
        session, payload, attach_assessments=attach_statmech_assessments
    )
    visibility = omit_trust_unless_requested(visibility, payload, scope=SEARCH_SCOPE)
    return omit_unrequested_sections(
        visibility,
        payload,
        table=STATMECH_RECORD_SECTIONS,
        scope=SEARCH_SCOPE,
    )


@router.get(
    "/{species_entry_id}/transport",
    response_model=ScientificTransportSearchResponse,
    dependencies=[Depends(removed_query_guard(_TRANSPORT_REMOVED)), Depends(refuse_check_inputs)],
)
def species_transport(
    species_entry_id: str = Path(..., min_length=1, max_length=64),
    session: Session = Depends(get_db),
    reference_page: ReferencePage = Depends(reference_paging),
    min_review_status: RecordReviewStatus | None = Query(None),
    include_rejected: bool = Query(False),
    include_deprecated: bool = Query(False),
    sort: str | None = Query(None),
    include: list[str] | None = Query(None),
    offset: int = Query(0, ge=0, description=OFFSET_DESCRIPTION),
    cursor: CursorQuery = None,
    limit: int = Query(50, ge=1, le=200),
):
    """Return transport records for a species entry.

    Path handle is the species-entry resource: an integer
    ``species_entry.id`` or a public ref starting with ``spe_``. A
    wrong-prefix ref returns 422; an unknown entry returns 404.
    ``sort=`` is rejected (v0). ``include=assessments`` adds compact
    deterministic-trust and reproducibility freshness summaries, while
    ``include=trust`` adds the
    ``computed_transport`` fragment per record; ``include=all`` does
    not include trust.

    Every transport record for the entry is returned in display order (review
    status, then newest deposition, then id). The read never picks one:
    ``collapse`` and ``selection_policy`` are refused (422). There is no
    transport select endpoint yet.
    """
    resolved_species_entry_id = resolve_species_entry_handle(
        session, species_entry_id
    )
    def run(page: ReferencePage | None = None):
        return get_species_transport(
            session,
            species_entry_id=resolved_species_entry_id,
            include=parse_include(include),
            min_review_status=min_review_status,
            include_rejected=include_rejected,
            include_deprecated=include_deprecated,
            sort=sort,
            offset=page.offset if page else offset,
            cursor=page.token if page else cursor,
            limit=page.limit if page else limit,
            with_sources=True,
        )

    payload = attach_reference_list(run(), session, reference_page, run)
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
    "/{species_entry_id}/observations",
    response_model=ScientificSpeciesObservationsResponse,
)
def species_observations(
    species_entry_id: str = Path(..., min_length=1, max_length=64),
    session: Session = Depends(get_db),
    property_kind: str | None = Query(None),
    min_review_status: RecordReviewStatus | None = Query(None),
    include_rejected: bool = Query(False),
    include_deprecated: bool = Query(False),
    sort: str | None = Query(None),
    include: list[str] | None = Query(None),
    offset: int = Query(0, ge=0, description=OFFSET_DESCRIPTION),
    cursor: CursorQuery = None,
    limit: int = Query(50, ge=1, le=200),
):
    """Return molecular-property observations for a species entry.

    Path handle is the species-entry resource: an integer
    ``species_entry.id`` or a public ref starting with ``spe_``. A
    wrong-prefix ref returns 422; an unknown entry returns 404.
    ``sort=`` is rejected (v0). ``property_kind=`` filters to one
    ``MolecularPropertyKind`` token (422 ``invalid_property_kind`` for an
    unknown one).

    Unlike its ``statmech`` / ``transport`` siblings on this router, an
    observation is not a candidate product with review-rank selection
    semantics — it is a raw external observation, so there is no
    ``collapse`` / ``selection_policy`` and no ``include=trust`` /
    ``include=assessments``. Identity is resolved by construction: every
    record returned here was found by its ``species_entry_id``, so an
    identity-unresolved observation (nullable ``species_entry_id``) is
    structurally unreachable through this route. See
    ``app/services/scientific_read/observations.py``.
    """
    resolved_species_entry_id = resolve_species_entry_handle(
        session, species_entry_id
    )
    payload = get_species_observations(
        session,
        species_entry_id=resolved_species_entry_id,
        property_kind=property_kind,
        include=parse_include(include),
        min_review_status=min_review_status,
        include_rejected=include_rejected,
        include_deprecated=include_deprecated,
        sort=sort,
        offset=offset,
        cursor=cursor,
        limit=limit,
    )
    return apply_internal_ids_visibility(payload)
