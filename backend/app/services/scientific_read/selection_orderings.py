"""Read side of stored selection orderings: the cards the two read endpoints return."""

from __future__ import annotations

from sqlalchemy.orm import Session
from tckdb_schemas.fragments.version import VersionRef
from tckdb_schemas.selection_ordering import RULE_VOCABULARY_NAME

from app.db.models.selection_ordering import SelectionOrdering
from app.schemas.reads.scientific_common import ReviewStatusSummary
from app.schemas.reads.scientific_selection_ordering import (
    SelectionOrderingBrowseResponse,
    SelectionOrderingCard,
    SelectionOrderingDetailResponse,
    SelectionOrderingRequestEcho,
)
from app.services.selection_orderings import (
    explain_rules,
    instance_default_row,
    list_ordering_rows,
    ordering_row,
    spec_of,
)


def _card(row: SelectionOrdering, *, default_id: int) -> SelectionOrderingCard:
    spec = spec_of(row)
    return SelectionOrderingCard(
        ordering_ref=row.public_ref,
        name=row.name,
        version=row.version,
        author_kind=row.author_kind,
        rule_vocabulary=VersionRef(name=RULE_VOCABULARY_NAME, version=row.rule_vocabulary_version),
        rules=list(spec.rules.rules),
        rules_digest=row.rules_digest,
        is_instance_default=row.id == default_id,
        explanation=explain_rules(spec.rules),
        created_at=row.created_at,
    )


def browse_orderings(session: Session) -> SelectionOrderingBrowseResponse:
    default_id = instance_default_row(session).id
    return SelectionOrderingBrowseResponse(
        request=SelectionOrderingRequestEcho(),
        review_summary=ReviewStatusSummary(),
        records=[_card(row, default_id=default_id) for row in list_ordering_rows(session)],
    )


def get_ordering(session: Session, *, ref: str) -> SelectionOrderingDetailResponse:
    row = ordering_row(session, ref)
    return SelectionOrderingDetailResponse(
        request=SelectionOrderingRequestEcho(),
        review_summary=ReviewStatusSummary(),
        record=_card(row, default_id=instance_default_row(session).id),
    )
