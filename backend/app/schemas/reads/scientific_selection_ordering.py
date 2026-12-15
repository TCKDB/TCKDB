"""Read schemas for stored selection orderings.

Covers ``GET /api/v1/scientific/selection-orderings`` and ``GET /api/v1/scientific/selection-orderings/{ordering_ref}``.

An ordering is a published, versioned list of rules from a closed vocabulary (``tckdb_schemas.selection_ordering``). It
orders the candidates a selection already found eligible and never changes, averages, corrects or hides a value. The
explanation of each rule is rendered by the server from the rule's tokens.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field
from tckdb_schemas.fragments.version import VersionRef
from tckdb_schemas.selection_ordering import OrderingRule

from app.db.models.common import SelectionOrderingAuthorKind
from app.schemas.reads.scientific_common import ProfiledRequestEcho, ReviewStatusSummary, ScientificResponse


class SelectionOrderingRequestEcho(ProfiledRequestEcho):
    """Echo of the parsed request."""


class SelectionOrderingCard(BaseModel):
    """One published version of an ordering."""

    ordering_ref: str
    name: str
    version: int
    author_kind: SelectionOrderingAuthorKind
    rule_vocabulary: VersionRef = Field(description="The rule vocabulary the rules are written in, by name and version.")
    rules: list[OrderingRule] = Field(description="The rules in the order they apply: a later rule only separates "
                                      "candidates every earlier rule left equal.")
    rules_digest: str = Field(description="SHA-256 of the canonical JSON of the rules; identifies this version.")
    is_instance_default: bool = Field(description="True when a selection that names no ordering applies this one.")
    explanation: list[str] = Field(description="One sentence per rule, rendered from the rule's tokens.")
    created_at: datetime


class SelectionOrderingBrowseResponse(ScientificResponse):
    """Response envelope for ``GET /scientific/selection-orderings``: every published version, newest version of each
    name first, then by name."""

    request: SelectionOrderingRequestEcho
    review_summary: ReviewStatusSummary
    records: list[SelectionOrderingCard]


class SelectionOrderingDetailResponse(ScientificResponse):
    """Response envelope for ``GET /scientific/selection-orderings/{ordering_ref}``."""

    request: SelectionOrderingRequestEcho
    review_summary: ReviewStatusSummary
    record: SelectionOrderingCard
