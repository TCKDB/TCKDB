"""Read schemas for the scientific transition-state read surface.

Covers the detail endpoints:

- ``GET /api/v1/scientific/transition-states/{transition_state_ref_or_id}``
- ``GET /api/v1/scientific/transition-state-entries/{transition_state_entry_ref_or_id}``

The TS concept (``transition_state``) groups one or more candidate
``transition_state_entry`` rows under a single reaction-channel
interpretation. Both detail surfaces share the same per-record
``ScientificTransitionStateEntryRecord`` shape so callers can reuse one
parser across detail, the parent-TS view, and the search surface.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.db.models.common import (
    CalculationType,
    TransitionStateEntryStatus,
)
from app.schemas.reads.depositor_supplied import ReactionEntryDepositorSupplied
from app.schemas.reads.scientific_calculation import (
    CalculationGeometryLinkSummary,
)
from app.schemas.reads.scientific_common import (
    LevelOfTheorySummary,
    ProfiledRequestEcho,
    RecordReviewBadge,
    ReviewStatusSummary,
    ScientificResponse,
    SoftwareReleaseSummary,
    WorkflowToolReleaseSummary,
)
from app.schemas.reads.scientific_deposit_warnings import RecordWarnings, SubmissionWarnings
from app.schemas.reads.scientific_reaction_family import FamilyMatch, ReactionFamilyDisplay
from app.schemas.reads.scientific_species_calculations import (
    CalculationEnergyBlock,
)
from app.services.trust.models import TransitionStateTrustFragment

# ---------------------------------------------------------------------------
# Request
# ---------------------------------------------------------------------------


class TransitionStateDetailRequest(BaseModel):
    """Service-layer request for the transition-state detail read."""

    include: list[str] = Field(default_factory=list)


class TransitionStateEntryDetailRequest(BaseModel):
    """Service-layer request for the transition-state-entry detail read."""

    include: list[str] = Field(default_factory=list)


class RequestEcho(ProfiledRequestEcho):
    """Echo of the parsed include list, post-validation and post-policy."""

    include: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Core blocks
# ---------------------------------------------------------------------------


class TransitionStateCoreBlock(BaseModel):
    """Direct transition-state-row metadata.

    ``transition_state_ref`` is the public stable handle; the integer id
    is stripped when the deployment forbids exposing internal ids.
    """

    transition_state_id: int
    transition_state_ref: str
    label: str | None = None
    note: str | None = None
    created_at: datetime
    review: RecordReviewBadge


class TransitionStateEntryCoreBlock(BaseModel):
    """Direct transition-state-entry-row metadata.

    The RDKit ``mol`` blob is deliberately NOT exposed — only the
    ``unmapped_smiles`` text representation (which is a public, human-
    readable string) is surfaced. Charge/multiplicity/status are the
    minimum scientific identifiers a caller needs to interpret the row.
    """

    transition_state_entry_id: int
    transition_state_entry_ref: str
    charge: int
    multiplicity: int
    status: TransitionStateEntryStatus
    unmapped_smiles: str | None = None
    created_at: datetime
    review: RecordReviewBadge


# ---------------------------------------------------------------------------
# Reaction context
# ---------------------------------------------------------------------------


class TransitionStateReactionContext(BaseModel):
    """Lightweight reaction-entry context for a TS / TS-entry record.

    Carries refs (always present when the underlying row exists) and a
    rendered ``equation`` string (``"A + B = C + D"``, the entry's two sides
    as it writes them; the arrow of a rate is on the kinetics record). ``family`` is the reaction-family name
    the reaction entry states, when it states one.
    """

    reaction_id: int | None = None
    reaction_ref: str | None = None
    reaction_entry_id: int | None = None
    reaction_entry_ref: str | None = None
    equation: str | None = None
    family: str | None = None
    #: The name TCKDB shows for ``family``; null when no family is declared.
    family_display_name: str | None = None
    #: A family name outside the seeded families, as the depositor typed it; ``family`` is null then.
    depositor_supplied: ReactionEntryDepositorSupplied | None = None
    #: The family to show: the declared one, or the families kept for the entry when none is declared. Read from the
    #: kept rows only; an entry whose rows are missing or stale reads ``not_derived_yet``.
    family_display: ReactionFamilyDisplay | None = None
    #: With a ``family`` filter: whether this entry matched through its declared family or through a derived one.
    family_match: FamilyMatch | None = None


# ---------------------------------------------------------------------------
# Calculation summary (compact)
# ---------------------------------------------------------------------------


class TransitionStateCalculationSummary(BaseModel):
    """Compact calculation projection embedded under a TS / TS-entry record.

    Carries enough provenance for a caller to decide whether to follow
    up with the full ``/scientific/calculations/{calculation_ref}``
    detail call. Heavy include sections (full results, dependencies,
    parameters, constraints, scan/IRC/path-search points) are NOT
    surfaced here — they remain available on the calculation detail
    endpoint. ``primary_role`` records the dependency role this calc
    plays under the TS entry when known (``opt`` / ``freq`` / ``sp`` /
    ``irc`` / ``path_search`` calcs map directly to their type for
    convenience).

    ``energy`` is the one exception to "heavy sections stay off this
    summary": it is the same compact block
    ``/scientific/species-calculations/search`` serves (real
    ``sp``/``opt`` energy, plus the read-time single-point-equivalent
    derivation on a converged ``opt`` with no same-level-of-theory
    ``sp`` on this TS entry — see :class:`CalculationEnergyBlock` and
    :class:`DerivedSinglePointEnergy`). It was omitted here only
    because nothing computed it yet, not by design; a single scalar
    convenience field is not the "heavy" result payload the rest of
    this docstring is about.
    """

    calculation_id: int
    calculation_ref: str
    type: CalculationType
    created_at: datetime
    review: RecordReviewBadge
    level_of_theory: LevelOfTheorySummary | None = None
    software_release: SoftwareReleaseSummary | None = None
    workflow_tool_release: WorkflowToolReleaseSummary | None = None
    energy: CalculationEnergyBlock | None = None


# ---------------------------------------------------------------------------
# Evidence summary
# ---------------------------------------------------------------------------


class TransitionStateEvidenceCoverage(BaseModel):
    """How many TS entries in scope carry each kind of evidence.

    Every value counts **entries**, never calculations. An entry with
    three ``freq`` calculations contributes ``1`` to ``freq``, not
    ``3``. The shared denominator is
    ``TransitionStateEvidenceSummary.entry_count``, so a caller reads
    each field as "*n* of *entry_count*"; a value can never exceed that
    denominator, and one that did would mean the query had started
    counting calculations again.

    What a full count does and does not say
    ---------------------------------------
    ``freq == entry_count`` says the coverage is **complete** — every
    candidate saddle point under this TS has at least one frequency
    calculation. It does **not** say those calculations are
    *comparable*: the entries may sit at different levels of theory,
    come from different codes, and describe different geometries. A
    count is honest about coverage, not about consistency, and no number
    in this block can stand in for that.

    Half of that gap is now answerable without a second request.
    ``TransitionStateEvidenceSummary.levels_of_theory``, beside this
    block, lists the levels used per calculation type — so
    ``freq == entry_count`` with two entries under ``freq`` is visibly a
    fully covered TS whose frequencies come from two levels. It still
    does not *assert* comparability; it just stops charging a round trip
    to find out. The software and geometry halves are still only under
    ``include=calculations``.

    ``0`` is exactly as strong as the old ``has_x is False`` was:
    nothing in scope carries that evidence.
    """

    opt: int
    freq: int
    sp: int
    irc: int
    path_search: int
    geometry_validation: int
    scf_stability: int


class TransitionStateEvidenceSummary(BaseModel):
    """Compact calculation-evidence projection for a TS **concept**.

    ``entry_count`` is the number of ``transition_state_entry`` rows
    under the TS — the same number as ``entries_summary.total``,
    repeated here so the coverage block is readable without
    cross-referencing another block. ``calculation_count`` is the number
    of calculations across all of those entries.
    ``evidence_coverage`` reports, per evidence kind, how many of the
    ``entry_count`` entries carry it.

    Primary calculation refs are deferred — the data model does not
    currently carry a unique notion of "primary" per type, so this block
    exposes counts only.

    Why counts here and booleans on the entry surface
    -------------------------------------------------
    This block deliberately has a **different shape** from
    :class:`TransitionStateEntryEvidenceSummary`. That asymmetry is the
    point, not an oversight, and it should not be smoothed over.

    A TS concept pools several candidate entries. A plain OR across them
    (``has_opt`` / ``has_freq`` / …) would be asymmetrically informative:
    ``false`` is strong (nothing under the TS has it) while ``true`` is
    nearly empty (one calculation under one entry makes it ``true``). A
    reader seeing ``has_sp: true`` on a three-entry TS could not tell
    whether three entries had single points or one did. Counts answer
    that question — ``sp: 1`` against ``entry_count: 3`` shows an
    unevenly covered TS at a glance — and ``count > 0`` gives the
    boolean.

    A TS entry is a single candidate saddle point, so on that surface
    the booleans are unambiguous.
    """

    entry_count: int
    calculation_count: int
    evidence_coverage: TransitionStateEvidenceCoverage
    #: Levels of theory used under this TS, per calculation type, pooled
    #: across every entry. See
    #: ``app/services/scientific_read/levels_of_theory.py`` for the shape's
    #: whole argument: lists because a TS entry can carry two
    #: levels, an absent key because that type has no calculation here, and
    #: an empty list because it has one that names no level. This is the
    #: block ``evidence_coverage``'s docstring says a count cannot stand in
    #: for — and it reports, it does not judge.
    levels_of_theory: dict[str, list[LevelOfTheorySummary]]


class TransitionStateEntryEvidenceSummary(BaseModel):
    """Compact calculation-evidence projection for one TS **entry**.

    Scope is this single entry: ``calculation_count`` and every ``has_*``
    boolean are restricted to the calculations whose
    ``transition_state_entry_id`` is this entry. A boolean is
    unambiguous here — it cannot pool a covered entry with an uncovered
    one, which is what made the same booleans misleading at TS-concept
    scope (see :class:`TransitionStateEvidenceSummary`).

    Counts and booleans are computed from cheap EXISTS-style queries
    against the calculation tables. Primary calculation refs are
    deferred for the same reason as on the concept block.

    As with the concept block's counts, ``has_freq: true`` says
    frequency evidence exists — not that it is comparable with the
    frequency evidence on any sibling entry.
    """

    calculation_count: int
    has_opt: bool
    has_freq: bool
    has_sp: bool
    has_irc: bool
    has_path_search: bool
    has_geometry_validation: bool
    has_scf_stability: bool
    #: Levels of theory used on this entry, per calculation type. The
    #: originating case for the whole block: an entry optimised at
    #: wb97xd/def2tzvp with its single point at MRCI+Davidson reports both,
    #: under the type each was run for, and no field anywhere claims the
    #: entry has *a* level. Keys mirror the ``has_*`` booleans above —
    #: ``has_sp`` false and an absent ``sp`` key are the same fact said
    #: twice. See ``app/services/scientific_read/levels_of_theory.py``.
    levels_of_theory: dict[str, list[LevelOfTheorySummary]]
    #: Software (release) actually attributed to this entry's calculations,
    #: per calculation type -- the ``levels_of_theory`` block's counterpart
    #: for the other half of "at what level, on what code". Same
    #: absence/emptiness contract: a type key is absent when no calculation
    #: of that type exists, present with an empty list when one exists but
    #: names no ``software_release`` (``calculation.software_release_id``
    #: is nullable), and present with entries otherwise. Two entries can
    #: report an identical level of theory (same method/basis) while
    #: differing only in software -- CCSD(T)-F12/cc-pVTZ-F12 run on
    #: Molpro is not the same evidence as the identical level run on
    #: ORCA -- so a caller reading only ``levels_of_theory`` cannot tell
    #: those rows apart on the search/browse surfaces, which is what this
    #: field exists to fix. Only populated on
    #: ``/scientific/transition-states/search`` and
    #: ``.../browse`` today (see ``transition_states_search.py``); other
    #: builders of this shared shape leave it at its default ``{}``.
    software: dict[str, list[SoftwareReleaseSummary]] = Field(
        default_factory=dict
    )


class TransitionStateComparedEnergySummary(BaseModel):
    """One energy an ``energy_ordering`` evidence record compared.

    ``participant`` is ``ts``, ``reactant:N`` or ``product:N``; ``energy_kind``
    is ``electronic`` or ``e0`` (electronic energy plus zero-point energy), and
    the two are never compared with each other. ``energy_hartree`` is the
    absolute energy as the producer reported it, and
    ``source_calculation_ref`` is the calculation it was taken from.

    ``stored_energy_comparison`` says what holding the stated energy against
    the energy TCKDB stores for that calculation concluded when the evidence
    was deposited: ``agrees`` (within the printed-precision tolerance), or
    ``not_compared`` with ``not_compared_reason`` saying why. Null means the
    energy was deposited before the comparison existed. It is never a pass:
    an energy that disagreed with the stored one was refused, not stored.
    ``zpe_scale_factor`` is the factor the producer stated for an ``e0``
    (``E0 = electronic + factor * zpe``); null means none was stated.
    """

    participant: str
    energy_kind: str
    energy_hartree: float
    source_calculation_ref: str | None = None
    stored_energy_comparison: str | None = None
    not_compared_reason: str | None = None
    zpe_scale_factor: float | None = None


class TransitionStateValidationEvidenceSummary(BaseModel):
    """Structured validation evidence with a replayable source link.

    ``kind`` is ``irc``, ``energy_ordering`` or ``imaginary_mode``, and a
    field is populated only on the kind it describes: the participant
    mappings on ``irc``, ``compared_energies`` on ``energy_ordering``, and the
    three imaginary-mode fields on ``imaginary_mode``. ``None`` on the
    imaginary-mode fields means the producer did not state it, which is not
    the same statement as zero or false. ``reconstruction_calculation_ref`` is
    the irc calculation for ``irc`` and the freq calculation for
    ``imaginary_mode``; it is ``None`` for ``energy_ordering``, whose
    energies each name their own.

    The two participant mappings say which saddle-point atoms become which
    declared participant, by index, and those indices count into
    ``transition_state_geometry_ref`` -- not into "the transition state",
    which has no atom order of its own. It is ``None`` exactly when both
    mappings are, since a record that partitions no atoms binds no indices.
    Named to match ``ReactionAtomMapDetail.transition_state_geometry_ref``,
    which is the same geometry playing the same role for the other surface
    that indexes the saddle point.
    """

    kind: str
    passed: bool
    rationale: str
    reconstruction_calculation_ref: str | None = None
    reactant_participant_mapping: dict[str, list[int]] | None = None
    product_participant_mapping: dict[str, list[int]] | None = None
    transition_state_geometry_ref: str | None = None
    imaginary_frequency_count: int | None = None
    imaginary_frequency_cm1: float | None = None
    mode_displacement_agrees: bool | None = None
    compared_energies: list[TransitionStateComparedEnergySummary] | None = None


class TransitionStateEntryValidationEvidence(BaseModel):
    """One entry's validation evidence, on a TS-*concept* response.

    Keyed by entry ref rather than unioned across the concept's entries.
    A concept is a collection of entries computed at different levels of
    theory; an OR across them would report "validated" for a concept whose
    entries disagree, and would not say which entry carried the evidence.
    The list is per entry and empty for an entry that deposited none.
    """

    transition_state_entry_ref: str
    validation_evidence: list[TransitionStateValidationEvidenceSummary]


class TransitionStateSaddlePointEvidence(BaseModel):
    """The imaginary-frequency verdict for a TS entry, always present.

    A one-statement browse projection, labelled by ``basis`` as ``latest_direct_frequency``: it reports what the
    latest directly attached frequency calculation says and nothing more. It is NOT validated saddle evidence: it
    checks no geometry, no connectivity and no reaction-coordinate coherence, and it is not the answer to
    ``POST /scientific/transition-state-entries/{ref}/evidence/select``, which judges determinations against a
    stated claim. Do not read ``n_imag == 1`` here as "validated".

    Taken from the entry's *representative* freq result: the calculation
    directly attached to this entry (``calculation.transition_state_entry_id
    == entry.id``) with ``type == freq`` and a ``calc_freq_result`` row,
    picking the latest by ``created_at`` with ``calculation.id`` as the
    tie-break — the same deterministic rule the trust rubric's
    ``_ts_representative_freq_result`` uses. That rule agrees
    with this block whenever the representative freq calc is directly
    attached to the entry, which is the common case — but the rubric's own
    source-calculation discovery additionally walks one dependency hop
    (e.g. a ``freq_on`` edge), so a freq calc the rubric reaches only that
    way is invisible to this block, and the two surfaces CAN disagree on
    which freq result is "representative" in that case. See
    ``app.services.scientific_read.transition_states._build_saddle_point_index``
    for the exact scope this block uses.

    ``basis`` says which result this is. ``latest_direct_frequency`` is the newest attached one. When one of the
    entry's own declarations pins a frequency result in role ``curvature``, the block describes that result instead and
    ``basis`` is ``declared_curvature_witness`` (the newest such result when several are pinned): the entry's declared
    saddle is then the subject, and a newer unrelated rerun does not replace it. The trust projection reads the same
    result, so the two agree.

    ``None`` on the parent record exactly when the entry carries no freq
    calculation with a result row — a real absence, not a zeroed-out
    struct. When present, every field below still reports its own
    ``None`` faithfully: a freq result can record ``n_imag`` without a
    designated ``reaction_coordinate_mode_index`` (single imaginary mode),
    and a record that was never judged may have neither the mode index
    nor the structural flag at all.
    """

    basis: Literal["latest_direct_frequency", "declared_curvature_witness"] = "latest_direct_frequency"
    n_imag: int | None = None
    imag_freq_cm1: float | None = None
    reaction_coordinate_mode_index: int | None = None
    imaginary_mode_structural_flag: bool | None = None
    calculation_ref: str
    level_of_theory: LevelOfTheorySummary | None = None


class TransitionStateValidationDescriptor(BaseModel):
    """One compact, machine-readable statement of validation status.

    Always present on a TS-entry record, independent of include tokens, so a
    consumer never has to infer "was this saddle point validated?" from the
    absence of an optional block. Values are machine tokens:

    - ``present``: a passed evidence record of that kind exists.
    - ``failed``: a record of that kind exists but did not pass.
    - ``absent``: none of that kind was deposited.

    One token per kind, and they are independent: a passing
    ``imaginary_mode`` is not IRC evidence, and ``irc`` does not become
    ``present`` because some other kind passed.
    """

    irc: Literal["present", "absent", "failed"]
    energy_ordering: Literal["present", "absent", "failed"] = "absent"
    imaginary_mode: Literal["present", "absent", "failed"] = "absent"


class TransitionStateStatmechSourceCalculation(BaseModel):
    """One calculation a transition state's statmech record was computed from."""

    role: str
    calculation_ref: str | None = None


class TransitionStateStatmechSummary(BaseModel):
    """Compact projection of a statmech record owned by a transition state.

    What is needed to tell what partition-function inputs the saddle point
    carries. The full record, with torsions, electronic levels and the
    frequency scale factor, is ``/scientific/statmech/{statmech_ref}``.
    """

    statmech_ref: str
    scientific_origin: str
    statmech_treatment: str | None = None
    rigid_rotor_kind: str | None = None
    point_group: str | None = None
    external_symmetry: int | None = None
    optical_isomers: int | None = None
    is_linear: bool | None = None
    uses_projected_frequencies: bool | None = None
    rotational_constant_a_cm1: float | None = None
    rotational_constant_b_cm1: float | None = None
    rotational_constant_c_cm1: float | None = None
    source_calculations: list[TransitionStateStatmechSourceCalculation] = Field(
        default_factory=list
    )
    torsion_count: int = 0


class TransitionStateEntryStatmech(BaseModel):
    """One entry's statmech records, on a TS-*concept* response.

    Keyed by entry ref for the reason ``TransitionStateEntryValidationEvidence``
    is: a concept pools candidates computed at different levels of theory, and
    a union across them would not say which entry a record belongs to.
    """

    transition_state_entry_ref: str
    statmech: list[TransitionStateStatmechSummary]


# ---------------------------------------------------------------------------
# Available sections
# ---------------------------------------------------------------------------


class AvailableTransitionStateSections(BaseModel):
    """Boolean map describing which heavy include sections have data.

    Computed from cheap EXISTS queries so callers can avoid issuing
    follow-up requests for empty sections. All fields are always
    present; values reflect what an ``include=<token>`` would expand to.
    """

    has_entries: bool
    has_calculations: bool
    has_geometries: bool
    has_review: bool
    has_validation_evidence: bool


# ---------------------------------------------------------------------------
# TS-entry record (also reused by the search response)
# ---------------------------------------------------------------------------


class TransitionStateReviewEntry(BaseModel):
    """One ``record_review`` row projected for the ``include=review`` token.

    The associated record is implicit (transition_state_entry or
    transition_state, depending on which detail surface returned the
    block). Internal user ids surface only when the deployment permits
    them — they are stripped by the visibility helper.
    """

    status: str
    reviewed_at: datetime | None = None
    reviewed_by: int | None = None
    note: str | None = None


class ScientificTransitionStateEntryRecord(BaseModel):
    """One TS entry projected as a scientific record.

    Shared between the TS detail endpoint (one record per entry under
    the parent TS, populated when ``include=entries`` is supplied), the
    TS-entry detail endpoint (always one record), and the search
    surface (records list).

    ``transition_state`` is the entry's owner. It is always present under the
    default (exploratory) profile. Under ``?profile=curated`` it is ``null``
    when the owning transition state is below the review floor: the entry is
    still a visible record, only its owner is withheld, and a hidden owner
    never hides the entry. A client must read ``null`` as
    "an owner exists that this profile does not show", not as "the entry has no
    owner".
    """

    transition_state_entry: TransitionStateEntryCoreBlock
    transition_state: TransitionStateCoreBlock | None
    reaction: TransitionStateReactionContext
    evidence_summary: TransitionStateEntryEvidenceSummary
    validation: TransitionStateValidationDescriptor
    #: The saddle-point verdict (imaginary-mode count / frequency / mode
    #: designation), always computed — never gated behind an include
    #: token, since it is the single fact a reviewer needs first and
    #: costs one extra query already-scoped to this entry. ``None`` when
    #: the entry has no freq result to report; see
    #: :class:`TransitionStateSaddlePointEvidence`.
    saddle_point: TransitionStateSaddlePointEvidence | None = None
    available_sections: AvailableTransitionStateSections

    #: Every entry under this record's parent transition state, this one
    #: included — the same list the TS-concept surface returns under the
    #: same token. Populated under ``include=entries``, which is what an
    #: entry-grained record can answer only by looking up to its parent:
    #: *what else is under this transition state*. Never populated on a
    #: record that is itself nested inside another record's ``entries``.
    entries: list[ScientificTransitionStateEntryRecord] | None = None
    calculations: list[TransitionStateCalculationSummary] | None = None
    geometries: list[CalculationGeometryLinkSummary] | None = None
    review_history: list[TransitionStateReviewEntry] | None = None
    validation_evidence: list[TransitionStateValidationEvidenceSummary] | None = None
    #: Statmech records this saddle point owns, populated under
    #: ``include=statmech``. Empty for an entry that deposited none.
    statmech: list[TransitionStateStatmechSummary] | None = None

    # Deterministic trust / evidence fragment, populated under
    # ``include=trust`` on the standalone TS-entry detail surface and on
    # ``/transition-states/search``. ``include=all`` does not expand to the
    # token on either, and both routes strip the field when it was not
    # requested — so an absent ``trust`` means "you did not ask", never
    # "there is no verdict". A record nested inside another record's
    # ``entries`` block carries it on the same terms as its parent: the
    # token governs the whole response, not one depth of it.
    trust: TransitionStateTrustFragment | None = None


# ---------------------------------------------------------------------------
# TS-concept record
# ---------------------------------------------------------------------------


class TransitionStateEntriesSummary(BaseModel):
    """Counts of TS-entry rows under one TS concept, by status."""

    total: int
    by_status: dict[str, int] = Field(default_factory=dict)


class ScientificTransitionStateRecord(BaseModel):
    """One TS concept projected as a scientific record.

    The ``entries`` list is populated only under ``include=entries``;
    the same shape as :class:`ScientificTransitionStateEntryRecord` is
    reused so callers can parse both surfaces with one set of code.
    """

    transition_state: TransitionStateCoreBlock
    reaction: TransitionStateReactionContext
    entries_summary: TransitionStateEntriesSummary
    evidence_summary: TransitionStateEvidenceSummary
    available_sections: AvailableTransitionStateSections
    entries: list[ScientificTransitionStateEntryRecord] | None = None
    calculations: list[TransitionStateCalculationSummary] | None = None
    geometries: list[CalculationGeometryLinkSummary] | None = None
    review_history: list[TransitionStateReviewEntry] | None = None

    #: IRC validation evidence for the concept's entries, one list per
    #: entry, populated under ``include=validation_evidence``.
    validation_evidence: (
        list[TransitionStateEntryValidationEvidence] | None
    ) = None

    #: Statmech records owned by the concept's entries, one list per entry,
    #: populated under ``include=statmech``.
    statmech: list[TransitionStateEntryStatmech] | None = None


# ---------------------------------------------------------------------------
# Response envelopes
# ---------------------------------------------------------------------------


class ScientificTransitionStateDetailResponse(ScientificResponse):
    """Response envelope for ``GET /scientific/transition-states/{handle}``."""

    #: The deposit-time warnings of each record this response names, with its public ref (see
    #: ``scientific_deposit_warnings``). Present by default; list and search responses do not carry it.
    record_warnings: list[RecordWarnings] = Field(default_factory=list)
    #: Warnings about the deposit that no one record could take, once per submission a named record belongs to
    #: (see ``scientific_deposit_warnings``). Present by default; list and search responses do not carry it.
    deposit_warnings: list[SubmissionWarnings] = Field(default_factory=list)
    request: RequestEcho
    review_summary: ReviewStatusSummary
    record: ScientificTransitionStateRecord


class ScientificTransitionStateEntryDetailResponse(ScientificResponse):
    """Response envelope for
    ``GET /scientific/transition-state-entries/{handle}``."""

    #: The deposit-time warnings of each record this response names, with its public ref (see
    #: ``scientific_deposit_warnings``). Present by default; list and search responses do not carry it.
    record_warnings: list[RecordWarnings] = Field(default_factory=list)
    #: Warnings about the deposit that no one record could take, once per submission a named record belongs to
    #: (see ``scientific_deposit_warnings``). Present by default; list and search responses do not carry it.
    deposit_warnings: list[SubmissionWarnings] = Field(default_factory=list)
    request: RequestEcho
    review_summary: ReviewStatusSummary
    record: ScientificTransitionStateEntryRecord


__all__ = [
    "AvailableTransitionStateSections",
    "RequestEcho",
    "ScientificTransitionStateDetailResponse",
    "ScientificTransitionStateEntryDetailResponse",
    "ScientificTransitionStateEntryRecord",
    "ScientificTransitionStateRecord",
    "TransitionStateCalculationSummary",
    "TransitionStateCoreBlock",
    "TransitionStateDetailRequest",
    "TransitionStateEntriesSummary",
    "TransitionStateEntryCoreBlock",
    "TransitionStateEntryDetailRequest",
    "TransitionStateEntryEvidenceSummary",
    "TransitionStateEntryValidationEvidence",
    "TransitionStateEvidenceCoverage",
    "TransitionStateEvidenceSummary",
    "TransitionStateReactionContext",
    "TransitionStateReviewEntry",
    "TransitionStateSaddlePointEvidence",
    "TransitionStateValidationEvidenceSummary",
]
