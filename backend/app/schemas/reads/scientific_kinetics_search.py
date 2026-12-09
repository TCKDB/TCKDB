"""Read schemas for /api/v1/scientific/kinetics/search.

Chemistry-first kinetics lookup: callers supply reactants/products and get
back fully-shaped kinetics records with the resolved reaction/reaction_entry
identity attached. Reuses ``KineticsRecord`` from ``scientific_kinetics`` so
workflow tools see the same kinetics block as the entry-id detail endpoint.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self

from pydantic import BaseModel, Field, field_validator, model_validator
from tckdb_schemas.coded_error import CodedValidationError

from app.db.models.common import (
    EntryOrientation,
    KineticsModelKind,
    ReactionOrientationQuery,
    RecordReviewStatus,
    ScientificOriginKind,
)
from app.schemas.reads._field_bounds import (
    MAX_BASIS_LENGTH as _MAX_BASIS_LENGTH,
)
from app.schemas.reads._field_bounds import (
    MAX_FAMILY_LENGTH as _MAX_FAMILY_LENGTH,
)
from app.schemas.reads._field_bounds import (
    MAX_METHOD_LENGTH as _MAX_METHOD_LENGTH,
)
from app.schemas.reads._field_bounds import (
    MAX_PARTICIPANTS_PER_REACTION as _MAX_PARTICIPANTS_PER_REACTION,
)
from app.schemas.reads._field_bounds import (
    MAX_PUBLIC_REF_LENGTH as _MAX_PUBLIC_REF_LENGTH,
)
from app.schemas.reads._field_bounds import (
    MAX_SMILES_LENGTH as _MAX_SMILES_LENGTH,
)
from app.schemas.reads._field_bounds import (
    MAX_SOFTWARE_NAME_LENGTH as _MAX_SOFTWARE_NAME_LENGTH,
)
from app.schemas.reads._field_bounds import (
    MAX_WORKFLOW_TOOL_LENGTH as _MAX_WORKFLOW_TOOL_LENGTH,
)
from app.schemas.reads._method_family import DftRungBound, MethodFamilyFilter
from app.schemas.reads.depositor_supplied import ReactionEntryDepositorSupplied
from app.schemas.reads.removed_parameters import KINETICS_SEARCH as _REMOVED_PARAMETERS
from app.schemas.reads.scientific_assessment import refuse_check_inputs_in_body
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
from app.schemas.reads.scientific_kinetics import KineticsRecord
from app.schemas.reads.scientific_reactions import (
    PublicRef,
    ReactionMatchMode,
    ReactionParticipantSummary,
)

# ---------------------------------------------------------------------------
# Request
# ---------------------------------------------------------------------------


class KineticsSearchRequest(BaseModel):
    """Service-layer request for chemistry-first kinetics search.

    Reactants and/or products are required; reaction identity is resolved by
    delegating to ``search_reactions``, so ``direction`` and ``match`` mean
    exactly what they mean there — ``match`` defaults to ``contains`` (set
    containment per role), and ``match=exact`` asks for one whole equation.
    ``direction=exact`` is **not** supported in v0.

    Every matching record is returned in display order; ``collapse`` is refused (422).
    """

    @model_validator(mode="before")
    @classmethod
    def _refuse_check_inputs(cls, data):
        return refuse_check_inputs_in_body(data)


    @model_validator(mode="before")
    @classmethod
    def _refuse_removed_parameters(cls, data):
        return _REMOVED_PARAMETERS.guard_body(data)

    # Reaction identity filters
    reactants: list[str] = Field(
        default_factory=list, max_length=_MAX_PARTICIPANTS_PER_REACTION
    )
    products: list[str] = Field(
        default_factory=list, max_length=_MAX_PARTICIPANTS_PER_REACTION
    )
    #: Species entries (public refs) the reactants / products are; see ``ReactionSearchRequest``.
    reactant_entry_refs: list[PublicRef] = Field(default_factory=list, max_length=_MAX_PARTICIPANTS_PER_REACTION)
    product_entry_refs: list[PublicRef] = Field(default_factory=list, max_length=_MAX_PARTICIPANTS_PER_REACTION)
    orientation: ReactionOrientationQuery = ReactionOrientationQuery.any
    match: ReactionMatchMode = ReactionMatchMode.contains
    family: str | None = Field(default=None, max_length=_MAX_FAMILY_LENGTH)

    # Optional explicit reaction/reaction-entry handles.
    reaction_ref: str | None = Field(default=None, max_length=_MAX_PUBLIC_REF_LENGTH)
    reaction_entry_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )

    # The window ``temperature_coverage`` is computed against. Not a filter: records outside it are still returned.
    coverage_temperature_min_k: float | None = None
    coverage_temperature_max_k: float | None = None

    # Kinetics filters. ``pressure_bar`` drops records that do not apply at that pressure. ``level_of_theory_*`` and
    # ``software`` match when ANY linked source calculation matches.
    pressure_bar: float | None = Field(
        default=None,
        gt=0,
        allow_inf_nan=False,
        description="Requested pressure in bar.",
    )
    pressure: float | None = Field(
        default=None,
        gt=0,
        allow_inf_nan=False,
        deprecated=True,
        description="Deprecated alias for pressure_bar; retained for one release.",
    )
    model_kind: KineticsModelKind | None = None
    level_of_theory_id: int | None = None
    level_of_theory_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )
    software: str | None = Field(default=None, max_length=_MAX_SOFTWARE_NAME_LENGTH)

    # Further provenance filters. ONE source calculation has to match every supplied provenance field at once
    # (``level_of_theory_*``, ``software``, and these). ``method_family`` and ``dft_rung_*`` are a classification of the
    # calculation's method, not a measure of accuracy (``app/schemas/reads/_method_family.py``).
    method: str | None = Field(default=None, max_length=_MAX_METHOD_LENGTH)
    basis: str | None = Field(default=None, max_length=_MAX_BASIS_LENGTH)
    software_version: str | None = Field(default=None, max_length=128)
    workflow_tool: str | None = Field(default=None, max_length=_MAX_WORKFLOW_TOOL_LENGTH)
    workflow_tool_version: str | None = Field(default=None, max_length=128)
    method_family: MethodFamilyFilter = None
    dft_rung_min: DftRungBound = None
    dft_rung_max: DftRungBound = None
    #: computed, experimental or estimated: the record's own ``scientific_origin``.
    scientific_origin: ScientificOriginKind | None = None

    # Trust filters
    min_review_status: RecordReviewStatus | None = None
    include_rejected: bool = False
    include_deprecated: bool = False

    # v0 forbids client-supplied sort.
    sort: str | None = None

    include: list[str] = Field(default_factory=list)
    offset: int = 0
    cursor: CursorToken = None
    limit: int = 50

    @field_validator("reactants", "products")
    @classmethod
    def _bound_participant_lengths(cls, value: list[str]) -> list[str]:
        """The kinetics-search twin of the reaction-search bound.

        See ``app.schemas.reads.scientific_reactions`` for why this
        carries the cap and the supplied length and not the string.
        """
        for item in value:
            if len(item) > _MAX_SMILES_LENGTH:
                raise CodedValidationError(
                    "smiles_too_long",
                    "participant SMILES exceeds "
                    f"the maximum length of {_MAX_SMILES_LENGTH}.",
                    context={
                        "max_length": _MAX_SMILES_LENGTH,
                        "length": len(item),
                    },
                )
        return value

    @model_validator(mode="after")
    def _resolve_pressure_alias(self) -> Self:
        pressure_alias = self.__dict__.get("pressure")
        if self.pressure_bar is not None and pressure_alias is not None:
            if self.pressure_bar != pressure_alias:
                raise ValueError(
                    "pressure_alias_conflict: pressure_bar and deprecated "
                    "pressure must agree."
                )
        elif self.pressure_bar is None:
            self.pressure_bar = pressure_alias
        return self


# ---------------------------------------------------------------------------
# Per-record + envelope
# ---------------------------------------------------------------------------


class KineticsSearchReactionContext(BaseModel):
    """Resolved reaction/reaction-entry identity context for a kinetics record.

    ``reaction_ref`` and ``reaction_entry_ref`` are the public
    stable handles alongside the integer IDs.
    """

    reaction_id: int
    reaction_ref: str
    reaction_entry_id: int
    reaction_entry_ref: str
    #: 1-based deposit position of the entry among all entries of its reaction (filters, paging and review status
    #: do not enter).
    deposit_position: int
    equation: str = Field(
        description=(
            "The two sides of the reaction entry as it writes them, joined by `=`. It states no direction and no "
            "reversibility: the arrow of a rate is on the kinetics record (`direction`, `reversible`, `rate_orientation`)."
        )
    )
    family: str | None = None
    #: A family name outside the seeded families, as the depositor typed it; ``family`` is null then.
    depositor_supplied: ReactionEntryDepositorSupplied | None = None
    #: How the entry is written relative to the query's reactants and products; null when the query names
    #: neither side.
    entry_orientation: EntryOrientation | None = None
    reactants: list[ReactionParticipantSummary]
    products: list[ReactionParticipantSummary]
    reaction_entry_review: RecordReviewBadge


class KineticsSearchRecord(BaseModel):
    """One result row: resolved reaction context + the kinetics record itself."""

    reaction: KineticsSearchReactionContext
    kinetics: KineticsRecord


class RequestEcho(ProfiledRequestEcho):
    """Echo of the parsed query."""

    filter: dict[str, object]
    sort: OrderEcho
    include: list[str]


if TYPE_CHECKING:
    ReferenceKineticsSearchRecord = KineticsSearchRecord
else:
    ReferenceKineticsSearchRecord = reference_item_model(KineticsSearchRecord)


class ScientificKineticsSearchResponse(ScientificResponse):
    """Response envelope for /api/v1/scientific/kinetics/search."""

    request: RequestEcho
    review_summary: ReviewStatusSummary
    records: list[KineticsSearchRecord]
    pagination: Pagination
    #: Where the next page starts: pass it back as ``cursor``. ``null`` on the last page. See ``Pagination``.
    next_cursor: str | None = None
    #: The snapshot a cursor traversal is pinned to (set on every page that can continue a traversal).
    watermark: WatermarkEcho | None = None

    #: With include_reference=true: the reference-tier records this read left out of ``records`` (see
    #: ``request.reference_tier``). Same item shape plus ``tier``, ``reported_as`` and ``evidence_basis``.
    reference_records: list[ReferenceKineticsSearchRecord] | None = Field(
        default=None, exclude_if=is_unset, description=REFERENCE_RECORDS_DESCRIPTION
    )
    reference_pagination: ReferencePagination | None = Field(
        default=None, exclude_if=is_unset, description=REFERENCE_PAGINATION_DESCRIPTION
    )


