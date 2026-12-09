"""Read schemas for the literature-centered inverse records endpoint.

Covers:

- ``GET /api/v1/scientific/literature/{literature_ref_or_id}/records``

The endpoint flattens every record type with a **direct**
``literature_id`` FK into one paginated list. Each item carries a
``record_type`` discriminator, the record's public ref, and a small
type-appropriate summary — clients follow the ``endpoint`` URL to
fetch the full record.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from app.db.models.common import NetworkSolveKind
from app.schemas.reads.scientific_common import (
    REFERENCE_PAGINATION_DESCRIPTION,
    REFERENCE_RECORDS_DESCRIPTION,
    CursorToken,
    OrderEcho,
    Pagination,
    ProfiledRequestEcho,
    RecordReviewBadge,
    ReferencePagination,
    ReviewStatusSummary,
    ScientificResponse,
    WatermarkEcho,
    is_unset,
    reference_item_model,
)

# ---------------------------------------------------------------------------
# Supported record types
# ---------------------------------------------------------------------------


# Only record types with a *direct* ``literature_id`` FK are listed
# here. Adding a type requires both schema linkage and a loader in
# ``app/services/scientific_read/literature_records.py``.
LiteratureLinkedRecordType = Literal[
    "calculation",
    "thermo",
    "kinetics",
    "statmech",
    "transport",
    "network",
    "network_solve",
]


SUPPORTED_RECORD_TYPES: tuple[str, ...] = (
    "calculation",
    "thermo",
    "kinetics",
    "statmech",
    "transport",
    "network",
    "network_solve",
)


# ---------------------------------------------------------------------------
# Request
# ---------------------------------------------------------------------------


class LiteratureRecordsRequest(BaseModel):
    """Service-layer request for /scientific/literature/{handle}/records."""

    record_type: str | None = None
    include_rejected: bool = False
    include_deprecated: bool = False
    sort: str | None = None  # rejected non-None per v0 sort policy
    include: list[str] = Field(default_factory=list)
    offset: int = 0
    cursor: CursorToken = None
    limit: int = 50


class RequestEcho(ProfiledRequestEcho):
    """Echo of the parsed request — surfaced in the response envelope."""

    filter: dict[str, Any]
    sort: OrderEcho
    include: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Linked record summary
# ---------------------------------------------------------------------------


class LiteratureLinkedRecordSummary(BaseModel):
    """One scientific record citing the literature.

    ``record_type`` discriminates which type of record this is. The
    type-specific summary fields (``species_ref``, ``reaction_ref``,
    ``calculation_ref``, etc.) populate only where applicable; the
    rest stay ``None``.

    ``endpoint`` is the **ref-based** detail URL for the target record
    — never an ID-based path — so a client can follow it without
    needing to know about integer keys.
    """

    record_type: LiteratureLinkedRecordType
    record_ref: str
    record_id: int | None = None

    # All current loaders use the direct ``literature_id`` FK, so the
    # relationship is always direct in v0; the field is kept so the
    # shape is forward-compatible with indirect linkage.
    relationship_kind: str = "direct"
    role: str | None = None

    # Generic small-text identification.
    title: str | None = None
    label: str | None = None

    # Type-specific context (only the ones relevant to the record_type populate).
    species_ref: str | None = None
    species_entry_ref: str | None = None
    reaction_ref: str | None = None
    reaction_entry_ref: str | None = None
    calculation_ref: str | None = None
    network_ref: str | None = None
    network_solve_ref: str | None = None
    # Whether a linked ``network_solve`` solved the master equation here or
    # transcribed the rates out of a publication. ``reported`` is
    # the *only* kind required to carry a literature link, so every reported
    # solve is listed on this surface and its ``me_method`` token — the sole
    # ``label`` for the type — is in practice NULL, though nothing
    # forbids one: a depositor transcribing rates may record the method the
    # paper states, and the upload schema accepts it, so two rows can be
    # identical apart from their refs. Without this field a
    # reported solve would appear here as an unlabelled ``network_solve``,
    # indistinguishable from a computed one that merely cites the same paper.
    #
    # Populated only for ``record_type == "network_solve"``; ``None`` on every
    # other record type means "not applicable", the same reading every other
    # type-specific slot on this schema carries.
    network_solve_kind: NetworkSolveKind | None = None

    review: RecordReviewBadge | None = None
    created_at: datetime | None = None
    endpoint: str


# ---------------------------------------------------------------------------
# Response envelope
# ---------------------------------------------------------------------------


if TYPE_CHECKING:
    ReferenceLiteratureLinkedRecordSummary = LiteratureLinkedRecordSummary
else:
    ReferenceLiteratureLinkedRecordSummary = reference_item_model(LiteratureLinkedRecordSummary)


class ScientificLiteratureRecordsResponse(ScientificResponse):
    """Response envelope for ``GET /scientific/literature/{handle}/records``.

    Records are flattened across types and paginated. ``total`` is
    the post-filter (review/visibility/record_type) count before
    pagination.
    """

    request: RequestEcho
    review_summary: ReviewStatusSummary
    records: list[LiteratureLinkedRecordSummary]
    pagination: Pagination
    #: Where the next page starts: pass it back as ``cursor``. ``null`` on the last page. See ``Pagination``.
    next_cursor: str | None = None
    #: The snapshot a cursor traversal is pinned to (set on every page that can continue a traversal).
    watermark: WatermarkEcho | None = None

    #: With include_reference=true: the reference-tier records this read left out of ``records`` (see
    #: ``request.reference_tier``). Same item shape plus ``tier``, ``reported_as`` and ``evidence_basis``.
    reference_records: list[ReferenceLiteratureLinkedRecordSummary] | None = Field(
        default=None, exclude_if=is_unset, description=REFERENCE_RECORDS_DESCRIPTION
    )
    reference_pagination: ReferencePagination | None = Field(
        default=None, exclude_if=is_unset, description=REFERENCE_PAGINATION_DESCRIPTION
    )


__all__ = [
    "SUPPORTED_RECORD_TYPES",
    "LiteratureLinkedRecordSummary",
    "LiteratureLinkedRecordType",
    "LiteratureRecordsRequest",
    "RequestEcho",
    "ScientificLiteratureRecordsResponse",
]
