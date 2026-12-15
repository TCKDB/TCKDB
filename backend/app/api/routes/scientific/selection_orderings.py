"""Stored selection orderings -- the published, versioned rule lists a selection can order its eligible candidates by.

- ``GET /scientific/selection-orderings``
- ``GET /scientific/selection-orderings/{ordering_ref}``

Public reads. An ordering is named by its ``ord_...`` ref; an integer id is never accepted. The list holds every
published version, newest version of each name first, and marks the one a selection applies when its request names none.
There is no write route: a published version never changes.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Path
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.server_faults import ServerFaultRoute
from app.schemas.reads.scientific_selection_ordering import (
    SelectionOrderingBrowseResponse,
    SelectionOrderingDetailResponse,
)
from app.services.scientific_read.internal_ids import apply_internal_ids_visibility
from app.services.scientific_read.selection_orderings import browse_orderings, get_ordering

router = APIRouter(route_class=ServerFaultRoute, prefix="/selection-orderings")


@router.get("", response_model=SelectionOrderingBrowseResponse)
def scientific_selection_orderings_browse(session: Session = Depends(get_db)):
    """List every published selection ordering, newest version of each name first, with its rules and which one is the
    instance default."""
    return apply_internal_ids_visibility(browse_orderings(session))


@router.get("/{ordering_ref}", response_model=SelectionOrderingDetailResponse)
def scientific_selection_ordering_detail(
    ordering_ref: str = Path(..., min_length=1, max_length=64),
    session: Session = Depends(get_db),
):
    """Return one published ordering by its ``ord_...`` ref."""
    return apply_internal_ids_visibility(get_ordering(session, ref=ordering_ref))
