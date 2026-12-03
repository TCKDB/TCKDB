"""Reaction and reaction-entry read endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from app.api.deps import PaginationParams, get_db
from app.api.errors import NotFoundError
from app.api.routes._legacy_reads import (
    MERGED_FROM_HEADER,
    EntityListResponse,
    LegacyReadRoute,
    LegacyVisibility,
    disclose_in_header,
    entity_page,
    sub_response,
)
from app.db.models.common import SubmissionRecordType
from app.db.models.kinetics import Kinetics
from app.db.models.reaction import ChemReaction, ReactionEntry
from app.db.models.transition_state import TransitionState
from app.schemas.entities.kinetics import KineticsRead
from app.schemas.entities.reaction import ChemReactionRead, ReactionEntryRead
from app.schemas.entities.transition_state import TransitionStateRead
from app.services.reaction_orientation import kinetics_reads
from app.services.reaction_resolution import refuse_reversible_parameter

router = APIRouter(route_class=LegacyReadRoute)


# ---------------------------------------------------------------------------
# Reactions
# ---------------------------------------------------------------------------


@router.get("", response_model=EntityListResponse[ChemReactionRead])
def list_reactions(
    session: Session = Depends(get_db),
    pagination: PaginationParams = Depends(),
    reversible: bool | None = Query(None, deprecated=True, description="Removed: any value is refused (422)."),
    reaction_family_id: int | None = Query(None),
    reaction_family_raw: str | None = Query(None),
):
    refuse_reversible_parameter(reversible)
    base = select(ChemReaction.id).where(ChemReaction.merged_into_chem_reaction_id.is_(None))
    # A family is stated by a reaction entry: a reaction matches when one of its entries states it.
    if reaction_family_id is not None:
        base = base.where(
            exists().where(
                ReactionEntry.reaction_id == ChemReaction.id, ReactionEntry.reaction_family_id == reaction_family_id
            )
        )
    if reaction_family_raw is not None:
        base = base.where(
            exists().where(
                ReactionEntry.reaction_id == ChemReaction.id, ReactionEntry.reaction_family_raw == reaction_family_raw
            )
        )

    total = session.scalar(
        select(func.count()).select_from(base.subquery())
    ) or 0
    rows = session.scalars(
        select(ChemReaction)
        .where(ChemReaction.id.in_(base))
        .order_by(ChemReaction.id)
        .offset(pagination.skip)
        .limit(pagination.limit)
    ).all()
    return entity_page(
        [ChemReactionRead.model_validate(r) for r in rows],
        total=total,
        skip=pagination.skip,
        limit=pagination.limit,
    )


@router.get("/{reaction_id}", response_model=ChemReactionRead)
def get_reaction(reaction_id: int, session: Session = Depends(get_db), marker=Depends(sub_response)):
    reaction = session.get(ChemReaction, reaction_id)
    if reaction is None:
        raise NotFoundError("Reaction not found")
    # A reaction merged into another is kept for its ref and answers as the one it was merged into.
    if reaction.merged_into_chem_reaction_id is not None:
        marker.headers[MERGED_FROM_HEADER] = reaction.public_ref
        reaction = session.get(ChemReaction, reaction.merged_into_chem_reaction_id)
    return ChemReactionRead.model_validate(reaction)


# ---------------------------------------------------------------------------
# Reaction entries (mounted under /reaction-entries in router.py)
# ---------------------------------------------------------------------------

entries_router = APIRouter(route_class=LegacyReadRoute)


@entries_router.get("/{entry_id}", response_model=ReactionEntryRead)
def get_reaction_entry(entry_id: int, session: Session = Depends(get_db)):
    entry = session.get(ReactionEntry, entry_id)
    if entry is None:
        raise NotFoundError("ReactionEntry not found")
    # Entries are scoping parents: never gated here (nor on their sub-routes, filters or pointers).
    return ReactionEntryRead.model_validate(entry)


@entries_router.get(
    "/{entry_id}/kinetics",
    response_model=list[KineticsRead],
)
def list_kinetics_for_entry(
    entry_id: int,
    response: Response,
    session: Session = Depends(get_db),
    visibility: LegacyVisibility = Depends(),
):
    entry = session.get(ReactionEntry, entry_id)
    if entry is None:
        raise NotFoundError("ReactionEntry not found")
    disclose_in_header(
        response,
        visibility.hidden(
            session, SubmissionRecordType.kinetics, select(Kinetics.id).where(Kinetics.reaction_entry_id == entry_id)
        ),
    )
    rows = session.scalars(
        visibility.restrict(
            select(Kinetics).where(Kinetics.reaction_entry_id == entry_id),
            Kinetics.id,
            SubmissionRecordType.kinetics,
        ).order_by(Kinetics.id)
    ).all()
    return kinetics_reads(session, list(rows))


@entries_router.get(
    "/{entry_id}/transition-states",
    response_model=list[TransitionStateRead],
)
def list_transition_states_for_entry(
    entry_id: int,
    response: Response,
    session: Session = Depends(get_db),
    visibility: LegacyVisibility = Depends(),
):
    entry = session.get(ReactionEntry, entry_id)
    if entry is None:
        raise NotFoundError("ReactionEntry not found")
    disclose_in_header(
        response,
        visibility.hidden(
            session,
            SubmissionRecordType.transition_state,
            select(TransitionState.id).where(TransitionState.reaction_entry_id == entry_id),
        ),
    )
    rows = session.scalars(
        visibility.restrict(
            select(TransitionState).where(TransitionState.reaction_entry_id == entry_id),
            TransitionState.id,
            SubmissionRecordType.transition_state,
        ).order_by(TransitionState.id)
    ).all()
    return [TransitionStateRead.model_validate(r) for r in rows]
