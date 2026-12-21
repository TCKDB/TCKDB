"""Read schemas for /api/v1/scientific/reactions/search.
"""

from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING, Annotated, Self

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator
from tckdb_schemas.coded_error import CodedValidationError

from app.db.models.common import EntryOrientation, ReactionOrientationQuery, RecordReviewStatus
from app.schemas.reads._field_bounds import (
    MAX_FAMILY_LENGTH as _MAX_FAMILY_LENGTH,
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
from app.schemas.reads.depositor_supplied import ReactionEntryDepositorSupplied
from app.schemas.reads.removed_parameters import REACTIONS as _REMOVED_PARAMETERS
from app.schemas.reads.scientific_common import (
    REFERENCE_ENTRIES_DESCRIPTION,
    REFERENCE_PAGINATION_DESCRIPTION,
    CursorToken,
    LevelOfTheorySummary,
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
from app.schemas.reads.scientific_entry_facets import EntryFacetFields
from app.schemas.reads.scientific_reaction_family import (
    FamilyFilterReport,
    FamilyMatch,
    ReactionFamilyDerivation,
    ReactionFamilyDisplay,
)

PublicRef = Annotated[str, StringConstraints(max_length=_MAX_PUBLIC_REF_LENGTH)]


class ReactionMatchMode(str, Enum):
    """How a supplied participant list is compared against a stored side.

    ``contains`` (the default) — **set containment per role**: every queried
    species must appear in that role of the stored reaction. The empty side
    constrains nothing, so ``reactants=NN`` alone means "NN among the
    reactants, products unconstrained".

    ``exact`` — multiset equality on *both* roles: precisely this equation,
    both sides, counts included.

    The default is containment because "reactions involving hydrazine" is
    what a chemist means by ``reactants=NN``, and answering it with the
    empty set — which is what multiset equality against an unstated product
    side must do — is a confidently wrong scientific answer rather than a
    narrow one.

    Containment is deliberately **set**, not multiset. ``reactants=NN``
    matches a reaction consuming two NN, and ``reactants=NN&reactants=NN``
    matches a reaction consuming one. Stoichiometry is not a filter here:
    a caller who wants counts to line up is asking for a specific equation
    and should say ``match=exact``. The opposite reading — that a queried
    multiset must be covered with multiplicity — is defensible enough that
    it is stated here rather than left to fall out of the implementation.
    """

    contains = "contains"
    exact = "exact"


class ReactionSearchRequest(BaseModel):
    """Service-layer request model for reaction search.

    Every matching record is returned in display order; ``collapse`` and ``selection_policy`` are refused (422).
    """

    @model_validator(mode="before")
    @classmethod
    def _refuse_removed_parameters(cls, data):
        return _REMOVED_PARAMETERS.guard_body(data)

    reactants: list[str] = Field(
        default_factory=list,
        max_length=_MAX_PARTICIPANTS_PER_REACTION,
    )
    products: list[str] = Field(
        default_factory=list,
        max_length=_MAX_PARTICIPANTS_PER_REACTION,
    )
    #: Species entries (public refs) the reactants / products are, each beside the SMILES of the same side. Only the
    #: entries that hold them are returned; ``orientation`` applies to those entries, and each result is
    #: ``as_queried`` or ``opposite`` by them.
    reactant_entry_refs: list[PublicRef] = Field(default_factory=list, max_length=_MAX_PARTICIPANTS_PER_REACTION)
    product_entry_refs: list[PublicRef] = Field(default_factory=list, max_length=_MAX_PARTICIPANTS_PER_REACTION)
    orientation: ReactionOrientationQuery = ReactionOrientationQuery.any
    match: ReactionMatchMode = ReactionMatchMode.contains
    family: str | None = Field(default=None, max_length=_MAX_FAMILY_LENGTH)

    # Explicit handles (refs) — useful when a caller already has
    # a reaction/reaction_entry ref from a previous response.
    reaction_ref: str | None = Field(default=None, max_length=_MAX_PUBLIC_REF_LENGTH)
    reaction_entry_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )

    min_review_status: RecordReviewStatus | None = None
    include_rejected: bool = False
    include_deprecated: bool = False

    sort: str | None = None  # rejected non-None per v0 sort policy.

    include: list[str] = Field(default_factory=list)
    offset: int = 0
    cursor: CursorToken = None
    limit: int = 50

    @field_validator("reactants", "products")
    @classmethod
    def _bound_participant_lengths(cls, value: list[str]) -> list[str]:
        """Reject participant SMILES that exceed the public free-text cap.

        ``smiles_too_long`` is a relationship code: a
        supplied length against a configured maximum, neither named by
        the code. ``context`` carries both, and both are safe under the
        disclosure line in ``app.api.code_catalogue.Shape`` — the
        maximum is TCKDB's own constant, and the length is the caller's
        own string measured back to them. The string itself is *not*
        echoed: it adds nothing the length does not and would grow the
        body by up to the cap.

        ``CodedValidationError`` rather than the backend's
        ``CodedValueError`` because ``app.schemas.reads`` is on the wire
        side of the schema layer; both are caught by the same handler.
        """
        return _bound_smiles_list_lengths(value)


def _bound_smiles_list_lengths(value: list[str]) -> list[str]:
    """Shared per-item SMILES length bound for any list-of-SMILES field.

    Factored out of :meth:`ReactionSearchRequest._bound_participant_lengths`
    so :class:`ReactionsBrowseRequest`'s ``reactant_smiles`` /
    ``product_smiles`` reject an oversized item with the identical
    ``smiles_too_long`` coded error rather than a second, drifting copy of
    the same check.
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


class ReactionsBrowseRequest(BaseModel):
    """Service-layer request model for the identifier-free reaction browse.

    Sibling to :class:`ReactionSearchRequest`, not a relaxation of it: no
    field here is required, mirroring
    ``TransitionStatesBrowseRequest``'s relationship to
    ``TransitionStatesSearchRequest``. ``reactant_smiles`` / ``product_smiles``
    are lists of exact-match SMILES filters, one repeated query parameter per
    side (``?reactant_smiles=C&reactant_smiles=[OH]``) -- the browse
    analogue of search's ``reactants`` / ``products`` lists, bounded at
    :data:`_MAX_PARTICIPANTS_PER_REACTION` items per side. The route
    (``reactions_browse.py``) drops blank entries before constructing this
    model, so ``?reactant_smiles=`` means "not supplied".

    Every SMILES within one field is matched **together, as one group,
    against a single side of a stored entry**. ``orientation`` says which
    side(s) are tried and defaults to ``as_queried``: a ``reactant_smiles``
    group is tried only against the entry's reactants and a
    ``product_smiles`` group only against its products. ``opposite`` tries
    the swap, ``any`` tries both; every returned record carries
    ``entry_orientation`` saying how the entry is written relative to the
    query. A group mixing a reactant and a product of one entry matches
    neither way. An empty field is unconstrained (per
    :class:`ReactionMatchMode.contains`).

    If any supplied SMILES (on either side) fails to resolve to a species
    TCKDB has on file, the whole response is empty -- never a degraded
    match against only the SMILES that did resolve, because no stored
    reaction can contain a species the archive does not have.

    There is deliberately no ``reaction_ref`` / ``reaction_entry_ref``
    field: a caller who already has one of those wants
    ``/scientific/reactions/search``, an exact lookup.
    """

    family: str | None = Field(default=None, max_length=_MAX_FAMILY_LENGTH)
    reactant_smiles: list[str] = Field(
        default_factory=list,
        max_length=_MAX_PARTICIPANTS_PER_REACTION,
    )
    product_smiles: list[str] = Field(
        default_factory=list,
        max_length=_MAX_PARTICIPANTS_PER_REACTION,
    )
    orientation: ReactionOrientationQuery | None = None
    has_kinetics: bool | None = None
    has_transition_state: bool | None = None

    min_review_status: RecordReviewStatus | None = None
    include_rejected: bool = False
    include_deprecated: bool = False

    offset: int = 0
    cursor: CursorToken = None
    limit: int = 50

    @model_validator(mode="after")
    def _default_orientation_when_a_side_is_named(self) -> Self:
        """``as_queried`` is the default only where there is a side for it to be relative to."""
        if self.orientation is None and (self.reactant_smiles or self.product_smiles):
            self.orientation = ReactionOrientationQuery.as_queried
        return self

    @field_validator("reactant_smiles", "product_smiles")
    @classmethod
    def _bound_browse_smiles_lengths(cls, value: list[str]) -> list[str]:
        """Reject an over-length SMILES with the same coded 422 as search.

        See :func:`_bound_smiles_list_lengths`.
        """
        return _bound_smiles_list_lengths(value)


# ---------------------------------------------------------------------------
# Per-record shapes
# ---------------------------------------------------------------------------


class ReactionParticipantSummary(EntryFacetFields):
    """Reactant or product participant within a reaction-entry record.

    ``species_entry_ref`` is the public stable handle for the
    participant species entry.

    ``smiles`` is the *species'* graph identity, shared by every entry
    under it, so two participants that are different stereoisomers of
    one species render identically from it alone -- for example ``N=N``
    carries a ``Z`` entry and an ``E`` entry, and an
    isomerisation between them reads as running from a species to
    itself. ``species_entry_label`` is what tells them apart: ``"E"``,
    ``"Z"``, ``"excited T1"``, or ``None`` for the plain ground-state,
    stereo-unlabelled entry. Derived by
    :func:`app.services.scientific_read.species_identity.species_entry_label`.

    Note that the record's ``equation`` string is still rendered from
    ``smiles`` alone and therefore still collapses two such
    participants. Changing it would change a served value that
    consumers parse, so it is left alone here; render from
    ``species_entry_label`` if you need the equation to be unambiguous.

    ``formula`` and ``stoichiometry`` mirror ``ReactionFullSpeciesParticipant`` (``scientific_provenance.py``): each
    distinct species entry is served once per side, ``stoichiometry`` being how many times it occurs there
    (``H + H -> H2`` serves the one H entry once, with 2), so a search row and a ``/full`` row render identically.
    """

    species_entry_id: int
    species_entry_ref: str
    #: The species this entry belongs to: two entries of one species share it.
    species_ref: str | None = None
    species_entry_label: str | None = None
    smiles: str
    formula: str | None = None
    stoichiometry: int
    participant_index: int


class ReactionAvailability(BaseModel):
    """Boolean availability flags + counts per L1.

    ``has_atom_map`` says whether the record states which atom of the
    reactants and products is which atom of the transition state.
    ``false`` is the ordinary state for a record deposited without an atom
    map and for every barrierless channel; it means the record is
    incomplete, not wrong. It is here rather than only on the deep read so a
    consumer never has to fetch a reaction to find out that it cannot answer
    the question they came with.
    """

    has_kinetics: bool
    has_transition_state: bool
    has_path_search: bool
    has_atom_map: bool = False
    kinetics_count: int
    #: The distinct energy levels of theory of the entry's kinetics records (the ``levels.energy`` each record's own
    #: read serves), at most ``ENERGY_LEVELS_SHOWN``, in name order. The order says nothing about which level is
    #: better or more common. A record whose energy level cannot be derived adds none.
    energy_levels: list[LevelOfTheorySummary] = Field(default_factory=list)
    #: How many more distinct levels the entry holds than ``energy_levels`` lists.
    energy_levels_more: int = 0


class ReactionScientificRecord(BaseModel):
    """One reaction-entry row from /scientific/reactions/search.

    ``reaction_ref`` and ``reaction_entry_ref`` are the public
    stable handles for the chem-reaction-level identity and the
    reaction-entry event, respectively.
    """

    reaction_id: int
    reaction_ref: str
    reaction_entry_id: int
    reaction_entry_ref: str
    deposit_position: int
    equation: str = Field(
        description=(
            "The two sides of the reaction entry as it writes them, joined by `=`. It states no direction and no "
            "reversibility: the arrow of a rate is on the kinetics record (`direction`, `reversible`, `rate_orientation`)."
        )
    )
    #: How this entry is written relative to the query's reactants and products; null when the query names
    #: neither side.
    entry_orientation: EntryOrientation | None = None
    family: str | None = None
    #: The name TCKDB shows for ``family``; null when no family is declared.
    family_display_name: str | None = None
    #: A family name outside the seeded families, as the depositor typed it; ``family`` is null then.
    depositor_supplied: ReactionEntryDepositorSupplied | None = None
    #: The family to show for this row: the declared one, or the families the server derived when none is declared.
    family_display: ReactionFamilyDisplay | None = None
    #: With a ``family`` filter: whether the row matched through its declared family or through a derived one.
    family_match: FamilyMatch | None = None
    review: RecordReviewBadge
    reactants: list[ReactionParticipantSummary]
    products: list[ReactionParticipantSummary]
    availability: ReactionAvailability
    #: The families the server derives for this entry, beside the declared ``family``; without the evidence the
    #: entry read carries.
    family_derivation: ReactionFamilyDerivation | None = None


class RequestEcho(ProfiledRequestEcho):
    """Echo of the parsed query."""

    filter: dict[str, object]
    sort: OrderEcho
    include: list[str]


if TYPE_CHECKING:
    ReferenceReactionScientificRecord = ReactionScientificRecord
else:
    ReferenceReactionScientificRecord = reference_item_model(ReactionScientificRecord, entry=True)


class ScientificReactionSearchResponse(ScientificResponse):
    """Response envelope for /api/v1/scientific/reactions/search."""

    request: RequestEcho
    review_summary: ReviewStatusSummary
    records: list[ReactionScientificRecord]
    pagination: Pagination
    #: Where the next page starts: pass it back as ``cursor``. ``null`` on the last page. See ``Pagination``.
    next_cursor: str | None = None
    #: The snapshot a cursor traversal is pinned to (set on every page that can continue a traversal).
    watermark: WatermarkEcho | None = None
    #: With a ``family`` filter: what the filter matched and how many entries it could not consider.
    family_filter: FamilyFilterReport | None = None

    #: With include_reference=true: the entries that exist only for reference records (see ``request.reference_tier``),
    #: in the route's own order and never merged into ``records``. Each item is the route's own row, holding only those entries.
    reference_entries: list[ReferenceReactionScientificRecord] | None = Field(
        default=None, exclude_if=is_unset, description=REFERENCE_ENTRIES_DESCRIPTION
    )
    reference_pagination: ReferencePagination | None = Field(
        default=None, exclude_if=is_unset, description=REFERENCE_PAGINATION_DESCRIPTION
    )


