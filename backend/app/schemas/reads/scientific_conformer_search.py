"""Read schemas for /api/v1/scientific/conformers/search.

Search returns records at the **conformer-group grain** — one record
per `conformer_group` row that matches the filter set. Per-record shape
is the same `ScientificConformerGroupRecord` used by the group detail
endpoint, so a generic client can parse search and detail responses
with one set of code.
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.db.models.common import (
    ConformerSelectionKind,
    RecordReviewStatus,
    ScientificOriginKind,
)
from app.schemas.reads._field_bounds import (
    MAX_BASIS_LENGTH as _MAX_BASIS_LENGTH,
)
from app.schemas.reads._field_bounds import (
    MAX_METHOD_LENGTH as _MAX_METHOD_LENGTH,
)
from app.schemas.reads._field_bounds import (
    MAX_PUBLIC_REF_LENGTH as _MAX_PUBLIC_REF_LENGTH,
)
from app.schemas.reads._field_bounds import (
    MAX_SOFTWARE_NAME_LENGTH as _MAX_SOFTWARE_NAME_LENGTH,
)
from app.schemas.reads._field_bounds import (
    MAX_WORKFLOW_TOOL_LENGTH as _MAX_WORKFLOW_TOOL_LENGTH,
)
from app.schemas.reads.scientific_common import (
    CursorToken,
    OrderEcho,
    Pagination,
    ProfiledRequestEcho,
    ReviewStatusSummary,
    ScientificResponse,
    WatermarkEcho,
)
from app.schemas.reads.scientific_conformer import (
    ScientificConformerGroupRecord,
)


class ConformerEvidenceMatch(str, Enum):
    """Quantifier applied to the ``has_*`` evidence filters.

    A conformer group holds several observations, so "does this group
    have frequency evidence?" has two honest readings. This parameter
    makes the caller pick one at the call site instead of hiding the
    choice inside a bare boolean.

    ``any_observation`` (default)
        The group matches ``has_freq=true`` when **at least one** of its
        observations has a ``freq`` calculation. ``has_freq=false`` is
        the negation: **no** observation has one.

    ``all_observations``
        The group matches ``has_freq=true`` when it has at least one
        observation and **every** observation has a ``freq``
        calculation — the complete-coverage question the old boolean
        could not express. ``has_freq=false`` is again the negation of
        that: the group has at least one observation and **at least one
        of them lacks** ``freq`` — i.e. coverage is *incomplete*, which
        includes zero coverage.

    A group with no observations at all matches neither direction under
    ``all_observations``. "Every observation has freq" must not be
    vacuously true of a basin with nothing in it.

    The quantifier applies to the whole evidence family
    (``has_calculations``, ``has_opt``, ``has_freq``, ``has_sp``,
    ``has_geometries``, ``has_geometry_validation``,
    ``has_scf_stability``). It is a modifier, not a filter: supplying it
    alone does not satisfy the at-least-one-filter rule.
    """

    any_observation = "any_observation"
    all_observations = "all_observations"


class ConformersSearchRequest(BaseModel):
    """Service-layer request for /scientific/conformers/search.

    Filters AND-combine. At least one meaningful filter is required —
    requests with only pagination / include / review knobs are rejected
    with 422 ``missing_filter`` to avoid accidental public table scans.

    A key the model does not declare is a 422 (``extra_forbidden``), never ignored: a misspelled filter would otherwise
    quietly widen the result.
    """

    model_config = ConfigDict(extra="forbid")

    # --- identity filters ------------------------------------------------
    species_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )
    species_entry_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )
    conformer_group_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )
    conformer_observation_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )

    # --- curation filters ------------------------------------------------
    selection_kind: ConformerSelectionKind | None = None
    has_selection: bool | None = None
    assignment_scheme_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )

    # --- basin-shape filters ---------------------------------------------
    #: ``true``: groups whose optimised members are linked end to end but are not all within tolerance of each other
    #: (a wide basin, ``basin_is_clique = false``). ``false``: groups whose optimised members all are. A group with no
    #: optimised member has no such fact and matches neither.
    wide_basin: bool | None = None
    #: Groups whose largest torsion difference between two optimised members is at least this many degrees.
    min_span_deg: float | None = Field(default=None, ge=0.0, le=360.0)

    # --- evidence filters ------------------------------------------------
    has_observations: bool | None = None
    has_calculations: bool | None = None
    has_geometries: bool | None = None
    has_opt: bool | None = None
    has_freq: bool | None = None
    has_sp: bool | None = None
    has_geometry_validation: bool | None = None
    has_scf_stability: bool | None = None
    evidence_match: ConformerEvidenceMatch = (
        ConformerEvidenceMatch.any_observation
    )
    #: A conformer group made only of constrained optimisations (the points along a reaction path, a frozen bond) is
    #: not a conformer of the molecule, so a search leaves it out and counts it in ``constrained_groups_omitted``.
    #: ``true`` lists such groups too. Naming a group or an observation by ref always finds it. It is a modifier, not a
    #: filter: supplying it alone does not satisfy the at-least-one-filter rule.
    include_constrained: bool = False

    # --- provenance filters ----------------------------------------------
    scientific_origin: ScientificOriginKind | None = None
    method: str | None = Field(default=None, max_length=_MAX_METHOD_LENGTH)
    basis: str | None = Field(default=None, max_length=_MAX_BASIS_LENGTH)
    software: str | None = Field(
        default=None, max_length=_MAX_SOFTWARE_NAME_LENGTH
    )
    software_version: str | None = Field(default=None, max_length=128)
    workflow_tool: str | None = Field(
        default=None, max_length=_MAX_WORKFLOW_TOOL_LENGTH
    )
    workflow_tool_version: str | None = Field(default=None, max_length=128)

    # --- review filters --------------------------------------------------
    min_review_status: RecordReviewStatus | None = None
    include_rejected: bool = False
    include_deprecated: bool = False

    # --- sort / include / pagination -------------------------------------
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


class ScientificConformersSearchResponse(ScientificResponse):
    """Response envelope for /api/v1/scientific/conformers/search.

    Records are at the conformer-group grain — one record per
    matching ``conformer_group`` row.
    """

    request: RequestEcho
    review_summary: ReviewStatusSummary
    records: list[ScientificConformerGroupRecord]
    pagination: Pagination
    #: Where the next page starts: pass it back as ``cursor``. ``null`` on the last page. See ``Pagination``.
    next_cursor: str | None = None
    #: The snapshot a cursor traversal is pinned to (set on every page that can continue a traversal).
    watermark: WatermarkEcho | None = None
    #: How many groups made only of constrained optimisations the search left out of ``records``, ``pagination`` and
    #: ``review_summary``: the groups it would otherwise have listed. ``0`` under ``include_constrained``.
    constrained_groups_omitted: int = 0


__all__ = [
    "ConformerEvidenceMatch",
    "ConformersSearchRequest",
    "RequestEcho",
    "ScientificConformersSearchResponse",
]
