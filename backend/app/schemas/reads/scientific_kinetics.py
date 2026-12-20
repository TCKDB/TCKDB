"""Read schemas for /api/v1/scientific/reaction-entries/{id}/kinetics.

Provenance keys are always present. TS-chain fields are populated
for TS-backed computational kinetics and ``null`` for non-TS-backed records
(experimental, estimated, imported, fitted, network-derived, literature-derived).
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Literal, Self

from pydantic import BaseModel, Field, model_validator
from tckdb_schemas.kinetics_declarations import (
    StoredKineticsApplicabilityDeclaration,
    StoredKineticsProtocolDeclaration,
)

from app.db.models.common import (
    ArrheniusAUnits,
    CaptureModel,
    EnergyCorrectionConvention,
    EnergyZeroConvention,
    KineticsArtifactKind,
    KineticsDegeneracyConvention,
    KineticsDegeneracyInterpretation,
    KineticsDeterminationTargetKind,
    KineticsDirection,
    KineticsEnsemblePolicy,
    KineticsModelKind,
    KineticsRepresentationRole,
    KineticsStandardStateConvention,
    KineticsUncertaintyKind,
    PressureContext,
    PstPrefactorSource,
    PstTstLevel,
    RateTreatment,
    RecordReviewStatus,
    ScientificOriginKind,
)
from app.schemas.fragments.rate_orientation import RateOrientation
from app.schemas.reads._method_family import DftRungBound, MethodFamilyFilter
from app.schemas.reads.removed_parameters import KINETICS as _REMOVED_PARAMETERS
from app.schemas.reads.scientific_assessment import PublicAssessmentSummary
from app.schemas.reads.scientific_common import (
    REFERENCE_PAGINATION_DESCRIPTION,
    REFERENCE_RECORDS_DESCRIPTION,
    CursorToken,
    EvidenceCompletenessBreakdown,
    LevelOfTheorySummary,
    LiteratureSummary,
    OrderEcho,
    Pagination,
    PathSearchSummary,
    ProfiledRequestEcho,
    RecordLicenseBlock,
    RecordReviewBadge,
    ReferencePagination,
    ReviewStatusSummary,
    SCFStabilitySummary,
    ScientificLevelsSummary,
    ScientificResponse,
    SoftwareReleaseSummary,
    SupersessionNotice,
    TemperatureCoverage,
    ValidationSummary,
    WatermarkEcho,
    WorkflowToolReleaseSummary,
    is_unset,
    reference_item_model,
)
from app.schemas.reads.scientific_deposit_warnings import RecordWarnings, SubmissionWarnings
from app.services.trust.models import TrustFragment

# ---------------------------------------------------------------------------
# Request
# ---------------------------------------------------------------------------


class KineticsReadRequest(BaseModel):
    """Service-layer request model for reaction-entry kinetics read.

    The path-parameter reaction_entry_id is supplied separately to the
    service function (so this model stays useful for both GET and POST shapes).

    A kinetics read lists every matching record in display order; it never picks one (``collapse`` is refused, see
    :mod:`app.schemas.reads.removed_parameters`). ``pressure_bar`` is a real filter (a record that does not apply at
    that pressure is dropped); the coverage temperature window below is not, it only sets what each record's
    ``temperature_coverage`` is computed against.
    """

    @model_validator(mode="before")
    @classmethod
    def _refuse_removed_parameters(cls, data):
        return _REMOVED_PARAMETERS.guard_body(data)

    #: The window ``temperature_coverage`` is computed against. Not a filter: records outside it are still returned.
    coverage_temperature_min_k: float | None = None
    coverage_temperature_max_k: float | None = None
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
    # LoT may be supplied by ref instead of (or alongside) id.
    level_of_theory_ref: str | None = None
    software: str | None = None

    # Further provenance filters. ONE source calculation has to match every supplied provenance field at once
    # (``level_of_theory_*``, ``software``, and these). ``method_family`` and ``dft_rung_*`` are a classification of the
    # calculation's method, not a measure of accuracy (``app/schemas/reads/_method_family.py``).
    method: str | None = None
    basis: str | None = None
    software_version: str | None = None
    workflow_tool: str | None = None
    workflow_tool_version: str | None = None
    method_family: MethodFamilyFilter = None
    dft_rung_min: DftRungBound = None
    dft_rung_max: DftRungBound = None
    #: computed, experimental or estimated: the record's own ``scientific_origin``.
    scientific_origin: ScientificOriginKind | None = None

    min_review_status: RecordReviewStatus | None = None
    include_rejected: bool = False
    include_deprecated: bool = False

    sort: str | None = None  # rejected non-None per v0 sort policy.
    include: list[str] = Field(default_factory=list)
    offset: int = 0
    cursor: CursorToken = None
    limit: int = 50
    #: Whether ``include=assessments`` compares each stored assessment's inputs with today's (opt-in; at most 10 records).
    check_inputs: bool = False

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
# Per-record shapes
# ---------------------------------------------------------------------------


class ArrheniusParameters(BaseModel):
    """Arrhenius / modified-Arrhenius parameter block.

    Both ``arrhenius`` and ``modified_arrhenius`` use the same column shape
    in the underlying schema; ``n`` may be null for plain ``arrhenius`` records.
    """

    A: float | None = None
    A_units: ArrheniusAUnits | None = None
    n: float | None = None
    Ea_kj_mol: float | None = None
    # Reference temperature of this block: k = A (T/T0)^n exp(-Ea/RT). 1 K is
    # the plain A T^n form. A consumer that evaluates k(T) from A, n and Ea
    # MUST use it; ignoring it is wrong by a factor of T0^n. It applies to
    # this block only (for a falloff record, the high-pressure limit).
    T0_k: float = 1.0


class MultiArrheniusTerm(BaseModel):
    """One modified-Arrhenius term of a sum-of-Arrhenius (DUPLICATE) rate.

    For ``model_kind == 'multi_arrhenius'`` records, the rate
    coefficient is the sum over these terms; the top-level ``parameters``
    block is empty (scalar A/n/Ea are null on the parent).
    """

    entry_index: int
    A: float
    A_units: ArrheniusAUnits | None = None
    n: float | None = None
    Ea_kj_mol: float | None = None


class KineticsUncertainty(BaseModel):
    """Uncertainty block — always returned, may have all-null entries."""

    A_uncertainty: float | None = None
    A_uncertainty_kind: KineticsUncertaintyKind | None = None
    n_uncertainty: float | None = None
    Ea_uncertainty_kj_mol: float | None = None


class PlogEntryBlock(BaseModel):
    """One pressure entry of a standalone PLOG rate.

    k(T,P) is interpolated in log P between bracketing entries; each entry is
    a modified-Arrhenius set at a fixed pressure. Mirrors the ``kinetics_plog``
    ORM child. Entries are returned ordered by ``entry_index``.
    """

    entry_index: int
    pressure_bar: float
    A: float
    A_units: ArrheniusAUnits | None = None
    n: float | None = None
    Ea_kj_mol: float | None = None


class PlogTermBlock(BaseModel):
    """One term of a ``multi_plog`` rate: a complete PLOG table on its own pressure grid.

    The record's rate is the sum of its terms' PLOG values. ``term_index`` counts from 1; entries are ordered by
    ``entry_index``.
    """

    term_index: int
    entries: list[PlogEntryBlock]


class ChebyshevBlock(BaseModel):
    """Chebyshev-polynomial k(T,P) surface.

    Mirrors the ``kinetics_chebyshev`` ORM child: the T/P validity domain and
    the ``n_temperature`` x ``n_pressure`` coefficient matrix (list of rows).

    Log basis: the coefficients follow the CHEMKIN base-10 convention — the
    surface expands ``log10 k`` in the Chebyshev basis over reduced T/P. This
    matches how they are stored and how ``chemkin_serialize.py`` re-emits them
    into the ``CHEB`` card, so a consumer reconstructing k must exponentiate
    base-10 (``k = 10 ** value``).
    """

    n_temperature: int
    n_pressure: int
    tmin_k: float | None = None
    tmax_k: float | None = None
    pmin_bar: float | None = None
    pmax_bar: float | None = None
    coefficients: list[list[float]]


class FalloffBlock(BaseModel):
    """Pressure-dependent falloff parameters.

    The high-pressure-limit (k∞) Arrhenius lives in the parent record's
    ``parameters`` block; this block carries the low-pressure-limit (k0)
    Arrhenius and the broadening coefficients. ``kind`` echoes the parent
    ``model_kind`` (``lindemann`` / ``troe`` / ``sri``), which selects the
    meaningful broadening columns: Lindemann uses none, Troe uses ``troe_*``,
    SRI uses ``sri_*``.
    """

    kind: KineticsModelKind
    low_A: float
    low_A_units: ArrheniusAUnits | None = None
    low_n: float | None = None
    low_Ea_kj_mol: float | None = None

    troe_alpha: float | None = None
    troe_t3: float | None = None
    troe_t1: float | None = None
    troe_t2: float | None = None

    sri_a: float | None = None
    sri_b: float | None = None
    sri_c: float | None = None
    sri_d: float | None = None
    sri_e: float | None = None


class ThirdBodyEfficiencyBlock(BaseModel):
    """One per-collider third-body efficiency (falloff / third-body rate).

    The collider is exposed as its graph-level species public ref
    (``collider_ref``), never the raw ``collider_species_id`` PK.
    ``efficiency`` scales the effective bath-gas concentration [M].
    """

    collider_ref: str
    efficiency: float


class KineticsBathGasBlock(BaseModel):
    """One component of the bath gas a rate was obtained for.

    ``null`` on the record means the depositor stated none; it is never inferred, and is
    unrelated to a falloff's third-body efficiencies. The component is exposed as its species
    entry's public ref, never the raw row id.
    """

    species_entry_ref: str
    mole_fraction: float


class BarrierlessFileBlock(BaseModel):
    """A file stored with a rate that has no saddle point. The bytes are served by digest, to signed-in callers."""

    kind: KineticsArtifactKind
    filename: str
    sha256: str
    bytes: int
    mess_barrier_label: str | None = None


class BarrierlessPathPointBlock(BaseModel):
    """One point of the path of a variational rate: its place along the path, the value of the coordinate there and
    the calculation of that point (its public ref, readable on the calculations read)."""

    ordinal: int
    coordinate_angstrom: float
    calculation_ref: str


class BarrierlessTreatmentBlock(BaseModel):
    """How a rate with no saddle point was obtained, as stated, and the files stored with it.

    ``potential_basis`` is derived from ``method`` and states what the rate rests on: ``sampled_surface`` (VRC-TST),
    ``scanned_path`` (the per-point calculations along a bond), ``model_potential`` (phase space theory or capture) or
    ``inherited`` (an inverse Laplace transform, which takes it from the rate it starts from). Only the fields of the
    stated method are set. ``correction_none`` is ``true`` when the depositor states no correction potential was used.
    ``path_points`` lists the points of a variational rate that the read shows (a curated read leaves out a point whose
    calculation it withholds). ``high_pressure_kinetics_ref`` is ``null`` for a transform whose rate the read profile
    withholds.
    """

    method: RateTreatment
    potential_basis: Literal["sampled_surface", "scanned_path", "model_potential", "inherited"]
    sampling_level_of_theory: LevelOfTheorySummary | None = None
    correction_level_of_theory: LevelOfTheorySummary | None = None
    correction_none: bool | None = None
    dynamical_correction_factor: float | None = None
    sampling_relative_error: float | None = None
    fragment_symmetry_numbers: list[int] | None = None
    identical_fragments: bool | None = None
    facets_sampled: int | None = None
    facets_total: int | None = None
    master_equation_symmetry_factor: float | None = None
    potential_prefactor_au: float | None = None
    potential_exponent: int | None = None
    tst_level: PstTstLevel | None = None
    prefactor_source: PstPrefactorSource | None = None
    path_coordinate_atom_indices: list[int] | None = None
    path_points: list[BarrierlessPathPointBlock] = Field(default_factory=list)
    capture_model: CaptureModel | None = None
    polarizability_angstrom3: float | None = None
    dipole_debye: float | None = None
    high_pressure_kinetics_ref: str | None = None
    files: list[BarrierlessFileBlock] = Field(default_factory=list)


class PressureCoverage(BaseModel):
    """Why a returned rate is applicable at the requested pressure.

    Records with indeterminate or incompatible pressure semantics are filtered
    out, so ``applies_at_requested_pressure`` is always true when this block is
    present. ``basis`` distinguishes exact-pressure, bounded-surface,
    functional pressure-dependence, and pressure-independent records.
    """

    requested_pressure_bar: float
    applies_at_requested_pressure: Literal[True] = True
    basis: Literal[
        "pressure_independent",
        "exact_pressure",
        "bounded_pressure_surface",
        "pressure_dependent_model",
    ]
    record_pressure_bar: float | None = None
    record_pressure_min_bar: float | None = None
    record_pressure_max_bar: float | None = None


class ReactionPathDegeneracy(BaseModel):
    """Stored path degeneracy plus the rate-coefficient convention.

    TCKDB returns the reported/fitted rate coefficient unchanged. The explicit
    convention tells consumers whether they must apply the stored degeneracy;
    records that state no convention remain unknown rather than being inferred.
    """

    value: float
    convention: KineticsDegeneracyConvention
    reported_rate_coefficient_includes_degeneracy: bool | None = None
    apply_to_rate_coefficient: bool | None = None


class KineticsInterpretationAssignmentBlock(BaseModel):
    """Exact statmech/conformer/TS interpretation used for one rate role."""

    role: str
    subject_key: str
    statmech_ref: str
    conformer_group_ref: str | None = None
    conformer_selection_kind: str | None = None
    assignment_scheme_ref: str | None = None
    transition_state_entry_ref: str | None = None
    ensemble_policy: KineticsEnsemblePolicy
    standard_state_convention: KineticsStandardStateConvention
    degeneracy_interpretation: KineticsDegeneracyInterpretation
    convention_note: str | None = None


class KineticsTunnelingApplicationBlock(BaseModel):
    """Typed tunneling calculation inputs/results, never inferred from a note."""

    model: str
    #: Machine token naming the correction when ``model == "other"``.
    model_identifier: str | None = None
    transition_state_entry_ref: str
    #: Calculation the energies/barriers below were read from.
    source_calculation_ref: str | None = None
    imaginary_frequency_cm1: float | None = None
    frequency_sign_convention: str
    reactant_energy_kj_mol: float | None = None
    product_energy_kj_mol: float | None = None
    forward_barrier_kj_mol: float | None = None
    reverse_barrier_kj_mol: float | None = None
    energy_zero_convention: EnergyZeroConvention | None = None
    energy_correction_convention: EnergyCorrectionConvention | None = None
    convention_note: str | None = None
    result_artifact_calculation_ref: str | None = None
    result_artifact_sha256: str | None = None
    sct_path_integral_artifact_calculation_ref: str | None = None
    sct_path_integral_artifact_sha256: str | None = None


class KineticsProvenance(BaseModel):
    """Provenance block — every key always present, ``null`` if absent.

    TS-chain fields populated only for TS-backed computational kinetics. The
    service must never fabricate TS links for non-TS-backed records.

    **Every transition-state field names a calculation of the rate's own
    transition state, or is ``null``.** A reactant's, a product's, a path
    point's or another transition state's calculation is never reported
    in ``ts_opt_*``, ``ts_freq_*``, ``irc`` or ``path_search``. When
    several qualify, the one cited under the field's own role (``freq`` for
    ``ts_freq_*``, ``irc`` for ``irc``) comes first, then the other roles in
    declaration order, then the newest calculation.

    ``ts_opt_calculation_id``/``ts_opt_calculation_ref`` are ``null`` unless
    a loose role (``fit_source``, ``master_equation``) cites the rate's own
    optimisation: ``_KINETICS_ROLE_COMPATIBILITY``
    (``app/services/kinetics_resolution.py``) permits only an energy
    (``sp`` or composite) under the ``ts_energy`` role and only ``freq``
    under the ``freq`` role. The
    optimisation's level of theory is not lost: it is resolved one hop
    further -- via the cited ``freq``'s ``freq_on`` or the cited ``sp``'s
    ``single_point_on`` ``calculation_dependency`` parent edge -- into
    ``KineticsRecord.levels.geometry``; see that field and
    :func:`app.services.scientific_read.kinetics._build_kinetics_levels`
    for the mechanism.

    ``*_ref`` siblings carry the public stable handles for each
    integer ``*_id`` field. The nested summary objects (path_search,
    primary_level_of_theory, primary_software, etc.) carry their own
    ``*_ref`` fields per their schemas.
    """

    transition_state_entry_id: int | None = None
    transition_state_entry_ref: str | None = None
    #: The rate's own transition-state optimisation when a loose role cites one, else ``null`` -- see the class
    #: docstring. It answers "what did this record's own source links cite", and is never backfilled.
    ts_opt_calculation_id: int | None = None
    ts_opt_calculation_ref: str | None = None
    ts_freq_calculation_id: int | None = None
    ts_freq_calculation_ref: str | None = None
    ts_sp_calculation_id: int | None = None
    ts_sp_calculation_ref: str | None = None
    path_search: PathSearchSummary | None = None
    #: Under ``?profile=curated`` the whole block is ``null`` when the IRC calculation is below the review floor.
    irc: dict[str, object] | None = None
    primary_level_of_theory: LevelOfTheorySummary | None = None
    primary_software: SoftwareReleaseSummary | None = None
    geometry_validation: ValidationSummary | None = None
    scf_stability: SCFStabilitySummary | None = None
    literature: LiteratureSummary | None = None
    software_release: SoftwareReleaseSummary | None = None
    workflow_tool_release: WorkflowToolReleaseSummary | None = None
    # Bridge to the pressure-dependent network counterpart of this
    # reaction-level fit, if one has been linked. ``null`` otherwise.
    network_kinetics_id: int | None = None
    network_kinetics_ref: str | None = None


class KineticsDeterminationTargetBlock(BaseModel):
    """What a determination is the rate of.

    :param kind: ``whole_reaction`` or ``resolved_channel``.
    :param transition_state_entry_ref: Public ref of the saddle point a resolved channel names.
    :param network_ref: Public ref of the network a resolved channel names.
    :param channel_key: Key of that channel in the network.
    """

    kind: KineticsDeterminationTargetKind
    transition_state_entry_ref: str | None = None
    network_ref: str | None = None
    channel_key: str | None = None


class KineticsDeterminationBlock(BaseModel):
    """The determination a record is a representation of, and its role in it.

    Records that share ``determination_ref`` are alternate representations of one
    determination, not independent determinations. ``null`` on a record means none was
    declared, never "standalone".

    :param determination_ref: Public ref (``kdet_...``).
    :param key: The source-scoped determination key the depositor stated.
    :param direction: The direction the determination is of, relative to the reaction entry.
    :param target: What it is the rate of.
    :param representation_role: This record's role in it.
    """

    determination_ref: str
    key: str
    direction: KineticsDirection
    target: KineticsDeterminationTargetBlock
    representation_role: KineticsRepresentationRole


class KineticsRecord(BaseModel):
    """One kinetics record returned by the kinetics endpoint.

    ``kinetics_ref`` is the public stable handle alongside
    ``kinetics_id``.
    """

    kinetics_id: int
    kinetics_ref: str
    #: Deposition time: when this row was created in TCKDB. The second key of the display order,
    #: shown so a client can check the order it was served.
    created_at: datetime
    scientific_origin: ScientificOriginKind
    model_kind: KineticsModelKind
    direction: KineticsDirection | None = None
    #: What the rate consumes and produces, and what that rests on. Always present.
    rate_orientation: RateOrientation
    #: ``true``: the reverse rate follows from equilibrium; ``false``: one-way; ``null``: not stated.
    reversible: bool | None = None
    #: The determination this record was declared a representation of; ``null`` means no
    #: determination was declared (every record deposited before declarations existed).
    #: Never inferred from direction, model kind or source links.
    #:
    #: Under ``?profile=curated`` it is also ``null`` when the determination's target (a transition-state entry, or a
    #: network's channel) is below the review floor: a target-less ``resolved_channel`` would say a hidden record
    #: exists. Read ``null`` there as "not shown", not as "none was declared".
    determination: KineticsDeterminationBlock | None = None
    #: What the depositor declared the coefficient is a coefficient of (phase, observable,
    #: basis, pressure and collider meaning); ``null`` means none was declared. An attributed
    #: claim, not a verified fact.
    applicability: StoredKineticsApplicabilityDeclaration | None = None
    #: How the depositor declared the rate was produced; ``null`` means none was declared.
    #: An attributed claim, not a verified fact.
    protocol: StoredKineticsProtocolDeclaration | None = None
    #: ``true`` when a declaration is stored but no longer validates against its schema (a
    #: value written outside the upload path). The declaration is then ``null`` and the rest
    #: of the record is served; ``null`` alone still means "not stated".
    declaration_unreadable: bool = False
    review: RecordReviewBadge
    license: RecordLicenseBlock | None = None
    #: Correction notice, present only when this record has been replaced.
    #: ``null`` on a current record — and always computed, never behind an
    #: ``include=`` token. See :class:`SupersessionNotice`.
    supersession: SupersessionNotice | None = None
    parameters: ArrheniusParameters
    # Populated only for ``multi_arrhenius`` records — the summed
    # modified-Arrhenius terms. ``null`` for every other model kind.
    multi_arrhenius: list[MultiArrheniusTerm] | None = None
    tunneling_model: str | None = None
    # Pressure-dependent / third-body forms. All ``None`` for a
    # plain Arrhenius record; each block is populated only when its data is
    # present on the underlying ``kinetics`` row.
    is_third_body: bool = False
    pressure_context: PressureContext | None = None
    pressure_bar: float | None = None
    pressure_coverage: PressureCoverage | None = None
    reaction_path_degeneracy: ReactionPathDegeneracy | None = None
    interpretation_assignments: list[KineticsInterpretationAssignmentBlock] | None = None
    tunneling_application: KineticsTunnelingApplicationBlock | None = None
    plog_entries: list[PlogEntryBlock] | None = None
    #: The terms of a ``multi_plog`` record; ``null`` for every other model kind.
    plog_terms: list[PlogTermBlock] | None = None
    chebyshev: ChebyshevBlock | None = None
    falloff: FalloffBlock | None = None
    third_body_efficiencies: list[ThirdBodyEfficiencyBlock] | None = None
    #: The bath gas this rate was obtained for, where the depositor stated it; ``null`` otherwise.
    bath_gas: list[KineticsBathGasBlock] | None = None
    #: How a rate with no saddle point was obtained and what is stored with it; ``null`` for every other rate.
    barrierless: BarrierlessTreatmentBlock | None = None
    uncertainty: KineticsUncertainty
    temperature_coverage: TemperatureCoverage | None = None
    evidence_completeness: EvidenceCompletenessBreakdown
    #: Geometry / frequency / energy levels of theory, derived at read time
    #: from this record's resolved TS chain via
    #: ``app.services.calculation_levels.derive_levels``. Always present,
    #: never behind an ``include=`` token.
    #:
    #: ``KineticsCalculationRole`` (``reactant_energy`` / ``product_energy``
    #: / ``ts_energy`` / ``freq`` / ``irc`` / ``master_equation`` /
    #: ``fit_source``) has no ``opt``/``freq``/``sp`` members, so this is a
    #: mapping onto ``derive_levels``' role vocabulary, not a direct role
    #: pass-through. ``_KINETICS_ROLE_COMPATIBILITY``
    #: (``app/services/kinetics_resolution.py``) permits only an energy
    #: (``sp`` or composite) under ``ts_energy`` and only ``freq`` under
    #: ``freq``; an opt can be cited only under a loose role
    #: (``fit_source``/``master_equation``). ``geometry`` is that cited opt
    #: when it belongs to the rate's own transition state
    #: (``provenance.ts_opt_calculation_id``). Otherwise it walks one hop
    #: through ``calculation_dependency``: the parent opt of whichever of
    #: ``ts_freq_calculation_id`` (``freq_on`` edge) or
    #: ``ts_sp_calculation_id`` (``single_point_on`` edge) was actually
    #: cited, preferring the freq-derived opt when both resolve. ``null``
    #: only when the cited freq/sp has no recorded parent-opt edge at all
    #: (an incomplete deposit).
    #:
    #: ``frequency`` is the ``ts_freq_calculation_id`` calculation's own
    #: level (``null`` when none is cited -- the opt-carries-frequencies
    #: fallback ``derive_levels`` offers elsewhere is deliberately not used
    #: here). ``energy`` is derived from every ``ts_energy`` citation:
    #: their shared level with ``energy_source="sp"`` (or ``"composite"``),
    #: ``null`` with ``energy_source="ambiguous"`` when they stand at
    #: different levels, and with none cited the resolved geometry opt's
    #: own level with ``energy_source="opt"``. Only the energy is ever
    #: ambiguous.
    #: All four fields are ``null`` (``energy_source=None``) for a record
    #: with no TS chain at all (experimental, estimated, imported, fitted,
    #: network-derived, or literature-derived kinetics).
    #:
    #: ``declared_energy`` is the one stored member: the level the depositor declared for
    #: this record's energies, ``null`` when none was declared and never filled from a linked
    #: calculation or another record.
    #:
    #: See :func:`app.services.scientific_read.kinetics._build_kinetics_levels`
    #: and :func:`app.services.scientific_read.kinetics._resolve_ts_opt_via_dependency`
    #: for the full mechanism and the pinned tests.
    levels: ScientificLevelsSummary
    provenance: KineticsProvenance
    trust: TrustFragment | None = None
    assessments: PublicAssessmentSummary | None = None


class RequestEcho(ProfiledRequestEcho):
    """Echo of the parsed query."""

    filter: dict[str, object]
    sort: OrderEcho
    include: list[str]
    #: Whether this read compared each stored assessment's inputs with today's (``check_inputs=true``).
    check_inputs: bool = False


if TYPE_CHECKING:
    ReferenceKineticsRecord = KineticsRecord
else:
    ReferenceKineticsRecord = reference_item_model(KineticsRecord)


class ScientificReactionKineticsResponse(ScientificResponse):
    """Response envelope for /api/v1/scientific/reaction-entries/{id}/kinetics.

    ``reaction_entry_ref`` mirrors ``reaction_entry_id`` as the
    public stable handle for the response's path-parameter resource.
    """

    #: The deposit-time warnings of each record this response names, with its public ref (see
    #: ``scientific_deposit_warnings``). Present by default; list and search responses do not carry it.
    record_warnings: list[RecordWarnings] = Field(default_factory=list)
    #: Warnings about the deposit that no one record could take, once per submission a named record belongs to
    #: (see ``scientific_deposit_warnings``). Present by default; list and search responses do not carry it.
    deposit_warnings: list[SubmissionWarnings] = Field(default_factory=list)
    request: RequestEcho
    reaction_entry_id: int
    reaction_entry_ref: str
    review_summary: ReviewStatusSummary
    records: list[KineticsRecord]
    pagination: Pagination
    #: Where the next page starts: pass it back as ``cursor``. ``null`` on the last page. See ``Pagination``.
    next_cursor: str | None = None
    #: The snapshot a cursor traversal is pinned to (set on every page that can continue a traversal).
    watermark: WatermarkEcho | None = None

    #: With include_reference=true: the reference-tier records this read left out of ``records`` (see
    #: ``request.reference_tier``). Same item shape plus ``tier``, ``reported_as`` and ``evidence_basis``.
    reference_records: list[ReferenceKineticsRecord] | None = Field(
        default=None, exclude_if=is_unset, description=REFERENCE_RECORDS_DESCRIPTION
    )
    reference_pagination: ReferencePagination | None = Field(
        default=None, exclude_if=is_unset, description=REFERENCE_PAGINATION_DESCRIPTION
    )


