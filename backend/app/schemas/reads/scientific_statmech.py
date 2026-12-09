"""Read schemas for the scientific statmech read surface.

Covers:

- ``GET /api/v1/scientific/statmech/{statmech_ref_or_id}``
- ``GET/POST /api/v1/scientific/statmech/search``

Statmech is attached at the **species_entry** level (direct FK), not
at the conformer level — so the read surface exposes a species
context block and surfaces conformer groups belonging to the same
species_entry under ``include=conformers`` as a lightweight context
hint, not a hard-coded link.

Frequencies are not stored on ``statmech`` rows — they live on
``calc_freq_result`` of the source freq calculation. The
``include=frequencies`` token therefore surfaces the source freq
calculation summary; full mode arrays remain available behind the
calculation detail endpoint.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, PrivateAttr

from app.db.models.common import (
    CalculationType,
    RigidRotorKind,
    ScientificOriginKind,
    StatmechCalculationRole,
    StatmechTreatmentKind,
    TorsionTreatmentKind,
)
from app.schemas.reads.scientific_assessment import PublicAssessmentSummary
from app.schemas.reads.scientific_calculation import RoleCalculationSettings
from app.schemas.reads.scientific_common import (
    LevelOfTheorySummary,
    LiteratureSummary,
    ProfiledRequestEcho,
    RecordLicenseBlock,
    RecordReviewBadge,
    ReviewStatusSummary,
    ScientificLevelsSummary,
    ScientificResponse,
    SoftwareReleaseSummary,
    SupersessionNotice,
    WorkflowToolReleaseSummary,
)
from app.schemas.reads.scientific_deposit_warnings import RecordWarnings, SubmissionWarnings
from app.schemas.reads.scientific_entry_facets import EntryFacetFields
from app.services.trust.models import TrustFragment

# ---------------------------------------------------------------------------
# Request
# ---------------------------------------------------------------------------


class StatmechDetailRequest(BaseModel):
    """Service-layer request for the statmech detail read."""

    include: list[str] = Field(default_factory=list)


class RequestEcho(ProfiledRequestEcho):
    """Echo of the parsed include list, post-validation and post-policy."""

    include: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Core block
# ---------------------------------------------------------------------------


class StatmechCoreBlock(BaseModel):
    """Direct statmech-row metadata.

    ``frequency_scale_factor_value`` is the resolved numeric scaling
    factor pulled from the linked ``frequency_scale_factor`` row (or
    ``None`` when the statmech row carries no scale factor). The
    full FSF row is surfaced separately via
    :class:`StatmechFrequencyScaleFactorSummary` so callers can see
    the LoT + software + literature provenance behind the scalar.

    ``scientific_origin`` is the producer (computed / experimental /
    estimated). ``statmech_treatment`` / ``rigid_rotor_kind`` /
    ``point_group`` / ``external_symmetry`` / ``is_linear`` /
    ``uses_projected_frequencies`` / ``optical_isomers`` are the
    statmech inputs the row actually carries. ``optical_isomers`` is
    the count of optical (mirror-image) isomers used to scale the
    partition function; a chiral species contributes ``2``.
    """

    statmech_id: int | None = None
    statmech_ref: str
    scientific_origin: ScientificOriginKind
    statmech_treatment: StatmechTreatmentKind | None = None
    rigid_rotor_kind: RigidRotorKind | None = None
    point_group: str | None = None
    external_symmetry: int | None = None
    is_linear: bool | None = None
    uses_projected_frequencies: bool | None = None
    optical_isomers: int | None = None
    rotational_constant_a_cm1: float | None = None
    rotational_constant_b_cm1: float | None = None
    rotational_constant_c_cm1: float | None = None
    frequency_scale_factor_value: float | None = None
    note: str | None = None
    created_at: datetime
    review: RecordReviewBadge
    license: RecordLicenseBlock | None = None


# ---------------------------------------------------------------------------
# Species context
# ---------------------------------------------------------------------------


class StatmechSpeciesContext(EntryFacetFields):
    """Lightweight species/species-entry pointer for a statmech record.

    Mirrors the species context shape used by the conformer and
    transition-state surfaces. Integer ids are policy-gated.

    ``species_entry_label`` is the short discriminator that says *which*
    entry of that species this is -- ``"E"``, ``"Z"``, ``"excited T1"``.
    ``canonical_smiles`` is the species' graph identity and is shared by
    every entry under it, so without the label a search that returns
    records for two entries of one species labels them identically. That
    is not hypothetical: a statmech search for the deployed ``N=N``
    species returns eight records across cis- and trans-diazene,
    molecules with different thermochemistry, and every one of them
    reads ``N=N``. ``None`` for the plain ground-state, all-standard,
    stereo-unlabelled entry -- never ``""``. Derived by
    :func:`app.services.scientific_read.species_identity.species_entry_label`,
    the one definition every surface shares.
    """

    species_id: int | None = None
    species_ref: str
    species_entry_id: int | None = None
    species_entry_ref: str
    species_entry_label: str | None = None
    canonical_smiles: str | None = None
    inchi_key: str | None = None
    charge: int | None = None
    multiplicity: int | None = None


class StatmechTransitionStateContext(BaseModel):
    """Lightweight TS/TS-entry pointer for a TS-owned statmech record.

    A statmech row describes exactly one subject: a species entry OR a
    transition-state entry. For a TS-owned record ``species`` is ``None`` and
    this block carries the attribution instead — the record is never dressed
    up with an empty species stand-in.

    Under ``profile=curated``, when the transition-state entry this record
    describes is hidden, the whole block is withheld: the record is returned
    with ``species`` and ``transition_state`` both ``null``. The default
    profile always carries exactly one.
    """

    transition_state_id: int | None = None
    transition_state_ref: str
    transition_state_entry_id: int | None = None
    transition_state_entry_ref: str
    charge: int | None = None
    multiplicity: int | None = None
    unmapped_smiles: str | None = None
    reaction_entry_id: int | None = None
    reaction_entry_ref: str | None = None


# ---------------------------------------------------------------------------
# Frequency scale factor + source-calc + torsion + conformer-context summaries
# ---------------------------------------------------------------------------


class StatmechFrequencyScaleFactorSummary(BaseModel):
    """Compact projection of a ``frequency_scale_factor`` row.

    The numeric ``value`` lives on the core block as
    ``frequency_scale_factor_value``; this summary surfaces the LoT /
    software / literature provenance behind the scalar.
    """

    frequency_scale_factor_id: int | None = None
    frequency_scale_factor_ref: str
    value: float
    scale_kind: str
    level_of_theory: LevelOfTheorySummary | None = None
    software: SoftwareReleaseSummary | None = None
    source_literature: LiteratureSummary | None = None


class StatmechSourceCalculationSummary(BaseModel):
    """Compact source-calculation projection for ``include=source_calculations``.

    Surfaces enough provenance for a caller to follow up with
    ``/scientific/calculations/{ref}`` for full detail. The ``role``
    column on ``statmech_source_calculation`` distinguishes
    opt / freq / sp / scan / composite / imported source calcs.
    """

    role: StatmechCalculationRole
    calculation_id: int | None = None
    calculation_ref: str
    calculation_type: CalculationType
    created_at: datetime
    review: RecordReviewBadge
    level_of_theory: LevelOfTheorySummary | None = None
    software_release: SoftwareReleaseSummary | None = None
    workflow_tool_release: WorkflowToolReleaseSummary | None = None


class StatmechTorsionCoordinateSummary(BaseModel):
    """One torsion-coordinate definition row (atom indices)."""

    coordinate_index: int
    atom1_index: int
    atom2_index: int
    atom3_index: int
    atom4_index: int


class StatmechTorsionSummary(BaseModel):
    """One ``statmech_torsion`` row projected for ``include=torsions``.

    Carries the treatment + dimension + symmetry-number scalars, the
    optional source-scan calculation ref, and the inline atom-index
    coordinate list. Per-row rotor-scan barrier scans / energies live
    only behind the source-scan calculation's detail endpoint.
    """

    torsion_index: int
    treatment_kind: TorsionTreatmentKind | None = None
    symmetry_number: int | None = None
    dimension: int
    top_description: str | None = None
    invalidated_reason: str | None = None
    note: str | None = None
    source_scan_calculation_ref: str | None = None
    source_scan_calculation_id: int | None = None
    coordinates: list[StatmechTorsionCoordinateSummary] = Field(
        default_factory=list
    )


class StatmechElectronicLevelSummary(BaseModel):
    """One ``statmech_electronic_level`` row for ``include=electronic_levels``.

    Low-lying electronic states drive the electronic partition function
    ``q_elec = Σ gᵢ·exp(−εᵢ/kT)``. Each row is an ordered
    ``(energy, degeneracy)`` pair: the ground state is ``level_index=1`` at
    ``energy_cm1=0`` with its degeneracy; excited states follow. Needed for
    open-shell atoms/radicals with low-lying states (OH ²Π spin-orbit
    splitting, O(³P), halogen atoms) where a bare term symbol is
    insufficient. Rows arrive ordered by ``level_index``.
    """

    level_index: int
    energy_cm1: float
    degeneracy: int


class StatmechConformerContextItem(BaseModel):
    """One conformer group reachable via the statmech's species_entry.

    The conformer surface treats basins as
    ``conformer_group ↔ species_entry`` — statmech does not have a
    direct FK to a single basin, so this item is a *context hint*,
    not a hard membership pointer. Callers who need to identify which
    basin a statmech represents should consult curator notes or the
    source-calc graph.
    """

    conformer_group_id: int | None = None
    conformer_group_ref: str
    label: str | None = None


# ---------------------------------------------------------------------------
# Evidence + available sections + review history
# ---------------------------------------------------------------------------


class StatmechEvidenceSummary(BaseModel):
    """Compact statmech-evidence projection.

    Counts come from cheap aggregates over
    ``statmech_source_calculation`` and ``statmech_torsion``.
    ``has_rotor_scans`` is true iff at least one torsion row carries
    a ``source_scan_calculation_id``.

    ``sp_from_optimization`` disambiguates ``has_sp_calculation``. The
    upload layer accepts an ``opt`` calculation under the ``sp`` role —
    an optimisation's final energy is the single-point value at the
    optimisation's own level of theory — so ``has_sp_calculation`` alone
    does not say whether a dedicated single point was ever run. That is
    a genuine provenance difference between two records, and the four-role
    model says a difference like that belongs in the data rather than in
    an inference a reader has to draw from
    ``include=source_calculations``.
    """

    source_calculation_count: int
    has_opt_calculation: bool
    has_freq_calculation: bool
    has_sp_calculation: bool
    #: At least one ``sp``-role source link points at an ``opt`` job.
    sp_from_optimization: bool = False
    has_rotor_scans: bool
    torsion_count: int
    has_frequency_scale_factor: bool
    has_conformer_context: bool


class AvailableStatmechSections(BaseModel):
    """Boolean map describing which heavy include sections have data."""

    has_source_calculations: bool
    has_torsions: bool
    has_electronic_levels: bool
    has_frequencies: bool
    has_conformers: bool
    has_review: bool


class StatmechReviewEntry(BaseModel):
    """One ``record_review`` row projected for ``include=review``."""

    status: str
    reviewed_at: datetime | None = None
    reviewed_by: int | None = None
    note: str | None = None


# ---------------------------------------------------------------------------
# Frequency summary (include=frequencies)
# ---------------------------------------------------------------------------
#
# Frequencies don't live on ``statmech`` — they live on
# ``calc_freq_result`` of the source freq calculation(s). The
# ``include=frequencies`` token surfaces a pointer to those source
# freq calculations + the resolved scale factor that scales them.
# Full per-mode arrays remain available only behind
# ``GET /scientific/calculations/{ref}`` (the ``include=results``
# heavy include exposes a freq-result summary).


class StatmechCurvatureWitness(BaseModel):
    """One linked calculation that stores a frequency result or a Hessian.

    A stored-result presence fact about a calculation this record links under
    ``role``. It does not claim the curvature is at the pinned geometry, is
    usable, or is eligible for any task; ``POST /scientific/statmech/select``
    is where that is qualified. Nothing here ranks or picks a witness.
    """

    calculation_ref: str
    role: StatmechCalculationRole
    calculation_type: CalculationType
    has_frequency_result: bool
    has_hessian: bool


class StatmechFrequenciesSummary(BaseModel):
    """Where to fetch the underlying frequency data for this statmech.

    ``source_freq_calculation_refs`` lists the public refs of every
    freq calculation linked through ``statmech_source_calculation``.
    ``curvature_witnesses`` additionally lists every (link role, calculation)
    pair whose calculation stores a frequency result or a Hessian, whatever
    the role or job type (opt and composite jobs included). It is separate
    from ``source_freq_calculation_refs``, which keeps its link-role meaning.
    ``frequency_scale_factor_value`` is the scalar applied on top of
    those raw frequencies (mirrors the core block's field for
    callers consuming only this section). Per-mode arrays remain
    available behind
    ``GET /scientific/calculations/{calculation_ref}?include=freq_modes``.
    """

    source_freq_calculation_refs: list[str] = Field(default_factory=list)
    source_freq_calculation_ids: list[int] | None = None
    curvature_witnesses: list[StatmechCurvatureWitness] = Field(default_factory=list)
    frequency_scale_factor_value: float | None = None
    note: str | None = None


# ---------------------------------------------------------------------------
# Record + response envelope
# ---------------------------------------------------------------------------


class ScientificStatmechRecord(BaseModel):
    """One statmech projected as a scientific record.

    Default response carries:

    - ``statmech`` — direct-row metadata + review badge.
    - ``species`` — parent species_entry context.
    - ``frequency_scale_factor`` — provenance behind the scalar
      (always present when the row has a scale factor; ``None``
      otherwise — symmetric with how other surfaces expose
      pointer-style summary blocks).
    - ``evidence_summary`` — bounded counts/booleans.
    - ``available_sections`` — boolean map of heavy include presence.
    - ``provenance`` block (LoT not directly on statmech today; the
      summary points at the FSF's LoT instead — documented in the
      spec).

    Optional heavy include blocks populate only when the caller opts
    in.
    """

    statmech: StatmechCoreBlock
    #: Correction notice, present only when this record has been replaced.
    #: ``null`` on a current record — and always computed, never behind an
    #: ``include=`` token. It sits at the record root rather than inside
    #: ``statmech`` (where ``review`` lives) so the notice has the same
    #: address on every scientific product read.
    supersession: SupersessionNotice | None = None
    # Exactly one of these is populated — the DB enforces the same XOR via
    # ``statmech_exactly_one_subject`` — EXCEPT under ``profile=curated`` when the record's subject is a hidden
    # transition-state entry: the guard withholds the whole ``transition_state`` block, so both are ``null`` (the
    # subject is not shown, which is not the same as having none).
    species: StatmechSpeciesContext | None = None
    transition_state: StatmechTransitionStateContext | None = None
    frequency_scale_factor: StatmechFrequencyScaleFactorSummary | None = None
    software_release: SoftwareReleaseSummary | None = None
    workflow_tool_release: WorkflowToolReleaseSummary | None = None
    literature: LiteratureSummary | None = None
    evidence_summary: StatmechEvidenceSummary
    available_sections: AvailableStatmechSections
    #: Geometry / frequency / energy levels of theory, derived from
    #: ``source_calculations`` at read time. Always computed, never
    #: behind an ``include=`` token — see :class:`ScientificLevelsSummary`.
    levels: ScientificLevelsSummary = Field(default_factory=ScientificLevelsSummary)

    # Optional include blocks
    source_calculations: list[StatmechSourceCalculationSummary] | None = None
    torsions: list[StatmechTorsionSummary] | None = None
    electronic_levels: list[StatmechElectronicLevelSummary] | None = None
    frequencies: StatmechFrequenciesSummary | None = None
    conformers: list[StatmechConformerContextItem] | None = None
    review_history: list[StatmechReviewEntry] | None = None
    #: ``include=calculation_settings``. For each of geometry / frequency / energy, the source calculation this record
    #: links for that level and the grid and SCF convergence it used, each with its evidence. A level with no linked
    #: calculation is listed as absent.
    calculation_settings: list[RoleCalculationSettings] | None = None
    #: Filled by the record builder, read by ``attach_calculation_settings``; never on the wire.
    _level_plan: Any = PrivateAttr(default=None)
    trust: TrustFragment | None = None
    assessments: PublicAssessmentSummary | None = None


class ScientificStatmechDetailResponse(ScientificResponse):
    """Response envelope for ``GET /scientific/statmech/{handle}``."""

    #: The deposit-time warnings of each record this response names, with its public ref (see
    #: ``scientific_deposit_warnings``). Present by default; list and search responses do not carry it.
    record_warnings: list[RecordWarnings] = Field(default_factory=list)
    #: Warnings about the deposit that no one record could take, once per submission a named record belongs to
    #: (see ``scientific_deposit_warnings``). Present by default; list and search responses do not carry it.
    deposit_warnings: list[SubmissionWarnings] = Field(default_factory=list)
    request: RequestEcho
    review_summary: ReviewStatusSummary
    #: The record, unless it is reference tier: a reference-tier record is served only with
    #: ``include_reference=true`` and then under ``reference_record``, never here.
    record: ScientificStatmechRecord | None = None
    reference_record: ScientificStatmechRecord | None = None


__all__ = [
    "AvailableStatmechSections",
    "RequestEcho",
    "ScientificStatmechDetailResponse",
    "ScientificStatmechRecord",
    "StatmechConformerContextItem",
    "StatmechCoreBlock",
    "StatmechCurvatureWitness",
    "StatmechDetailRequest",
    "StatmechElectronicLevelSummary",
    "StatmechEvidenceSummary",
    "StatmechFrequenciesSummary",
    "StatmechFrequencyScaleFactorSummary",
    "StatmechReviewEntry",
    "StatmechSourceCalculationSummary",
    "StatmechSpeciesContext",
    "StatmechTorsionCoordinateSummary",
    "StatmechTorsionSummary",
]
