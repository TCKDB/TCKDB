"""Unified big-payload upload for elementary kinetics from one Arkane run.

A single request contains everything produced by one computational kinetics
workflow: species (with conformers, geometries, calculations, thermo),
a reaction, an optional transition state, and one or more kinetics fits.

All nested objects use local string keys so the backend can wire FK
relationships without exposing database IDs in the user-facing API.

Key uniqueness: calculation and geometry keys are globally unique.
Species and TS keys are unique within their own collections.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Self

from pydantic import ConfigDict, Field, StrictBool, field_validator, model_validator

from tckdb_schemas.bundle_source_rules import (
    W_SCF_STABILITY_SOURCE_CALCULATION_OWNER_MISMATCH,
    W_TRANSPORT_SOURCE_CALCULATION_OWNER_MISMATCH,
    assert_calculation_geometry_matches_conformer,
    assert_conformer_primaries_agree,
    assert_transition_state_calculations_unanchored,
    conformer_key_by_unique_geometry_key,
    dependency_cycle_message,
    find_dependency_cycle,
    find_scf_source_cycle,
    minimum_rule_exempt_calculation_keys,
    minimum_rule_exempt_conformer_keys,
    owner_mismatch_error,
    scf_source_cycle_error,
    scf_source_geometry_error,
    scf_source_unanchored_error,
)
from tckdb_schemas.coded_error import CodedValidationError
from tckdb_schemas.common import SchemaBase
from tckdb_schemas.fragments.artifact import ArtifactCarryingRequest
from tckdb_schemas.enums import (
    ActivationEnergyUnits,
    ArrheniusAUnits,
    CalculationType,
    KineticsCalculationRole,
    KineticsDegeneracyConvention,
    KineticsDirection,
    KineticsModelKind,
    KineticsUncertaintyKind,
    MoleculeKind,
    PressureContext,
    ReactionRole,
    TunnelingModel,
    RigidRotorKind,
    ScientificOriginKind,
    StatmechTreatmentKind,
    TorsionTreatmentKind,
)
from tckdb_schemas.fragments.calculation import (
    CalculationConstraintCreate,
    CalculationWithResultsPayload,
    IRCResultPayload,
    assert_assembled_not_primary,
    OutputGeometryEntry,
    PathSearchResultPayload,
)
from tckdb_schemas.fragments.geometry import GeometryPayload
from tckdb_schemas.fragments.kinetics_arrhenius import arrhenius_a_refusal
from tckdb_schemas.fragments.kinetics_barrierless import (
    BarrierlessTreatmentIn,
    check_bundle_has_no_barrierless_fit_beside_transition_state,
    check_fit_has_no_saddle_point,
    check_path_point_link,
)
from tckdb_schemas.fragments.kinetics_bath_gas import (
    BundleKineticsBathGasIn,
    check_kinetics_bath_gas,
)
from tckdb_schemas.fragments.kinetics_evidence import (
    T0_K_DESCRIPTION,
    T0_K_MAX,
    KineticsInterpretationAssignmentUpload,
    KineticsTunnelingApplicationUpload,
    check_interpretation_set,
    check_tunneling_declaration_agrees,
    default_tunneling_model_from_application,
)
from tckdb_schemas.kinetics_declarations import (
    W_KINETICS_DETERMINATION_INVALID,
    KineticsApplicabilityDeclaration,
    KineticsDeterminationDeclaration,
    KineticsProtocolDeclaration,
    kinetics_declaration_context,
    kinetics_declaration_error,
)
from tckdb_schemas.fragments.reaction_atom_map import (
    AtomMapParticipantGeometry,
    ReactionAtomMapIn,
    validate_reaction_atom_map,
)
from tckdb_schemas.fragments.identity import (
    SpeciesEntryIdentityPayload,
    raise_for_atomless_structure,
)
from tckdb_schemas.fragments.refs import (
    FreqScaleFactorRef,
    LevelOfTheoryRef,
    SoftwareReleaseRef,
    WorkflowToolReleaseRef,
)
from tckdb_schemas.fragments.scan import CalculationScanResultCreate
from tckdb_schemas.fragments.ts_validation_evidence import (
    TransitionStateValidationEvidenceIn,
    validate_ts_evidence_set,
)
from tckdb_schemas.literature import LiteratureUploadRequest
from tckdb_schemas.local_key_codes import (
    W_APPLIED_CORRECTION_SOURCE_KEY_UNDECLARED,
    W_CALCULATION_KEY_UNDECLARED,
    W_CONFORMER_KEY_UNDECLARED,
    W_GEOMETRY_KEY_UNRESOLVED,
    W_SPECIES_KEY_UNDECLARED,
    undeclared_key_error,
)
from tckdb_schemas.reaction_family import check_reaction_family_statement
from tckdb_schemas.rights import DepositRights
from tckdb_schemas.shared.calculation_in import (
    CalculationIn as _BaseCalculationIn,
    GeometryIn,
    calculation_in_to_with_results_payload as _base_calc_to_payload,
    species_entry_frequency_findings,
    frequency_completeness_findings,
    transition_state_frequency_findings,
)
from tckdb_schemas.stationary_point import (
    StationaryPointFinding,
    raise_for_blocking_findings,
    tau_provenance_findings,
)
from tckdb_schemas.statmech_declarations import (
    StatmechModelDeclaration,
    assert_model_determination_key_declared,
    assert_model_pin_keys_declared,
)
from tckdb_schemas.statmech_bits import StatmechTorsionCoordinateIn
from tckdb_schemas.structure_declarations import (
    StructureDeterminationDeclaration,
    assert_structure_pin_keys_declared,
)
from tckdb_schemas.thermo import ThermoNASACreate, ThermoPointCreate, ThermoStateFields
from tckdb_schemas.utils import normalize_optional_text, normalize_tunneling_model
from tckdb_schemas.workflows.conformer_upload import ElectronicLevelIn
from tckdb_schemas.workflows.computed_species_upload import (
    AppliedEnergyCorrectionInBundle,
    CalculationDependencyInBundle,
    StatmechInBundle,
    StatmechSourceCalcInBundle,
    ThermoSourceCalcInBundle,
    TransportInBundle,
    require_opt_primary_unless_monatomic,
)


# ---------------------------------------------------------------------------
# Calculation payload (computed-reaction-specific extension)
# ---------------------------------------------------------------------------


class ComputedReactionCalculationIn(_BaseCalculationIn):
    """Bundle-local calculation block for the computed-reaction endpoint.

    Extends the shared ``CalculationIn`` with three producer-controlled
    provenance fields:

    * ``input_geometries`` — geometries this calculation actually ran on.
    * ``output_geometries`` — geometries this calculation produced or
      reported, each tagged with its scientific role.
    * ``depends_on`` — explicit local-key dependency edges (in addition
      to the workflow's auto-edges from additional calcs to their primary
      opt).

    The fields are not part of the shared ``CalculationIn`` because the
    network-PDep workflow does not currently honor them; accepting them
    there would silently drop producer-declared data. Lift into the
    shared shape only after network-PDep persists them too.
    """

    input_geometries: list[GeometryPayload] = Field(default_factory=list)
    output_geometries: list[OutputGeometryEntry] = Field(default_factory=list)
    depends_on: list[CalculationDependencyInBundle] = Field(default_factory=list)

    irc_result: IRCResultPayload | None = None
    path_search_result: PathSearchResultPayload | None = None
    scan_result: CalculationScanResultCreate | None = None

    constraints: list[CalculationConstraintCreate] = Field(
        default_factory=list,
        description=(
            "Coordinate constraints held fixed during this calculation. "
            "Generic across opt, freq, sp, irc, path_search, scan — "
            "input/provenance metadata that does not require a result "
            "block. For scan calcs, frozen coordinates may be declared "
            "here while the stepped coordinate is declared on "
            "scan_result.coordinates. The two lists must not duplicate "
            "the same constraint_index."
        ),
    )

    @model_validator(mode="after")
    def validate_result_matches_type(self) -> Self:
        """Mirror ``CalculationWithResultsPayload.validate_result_matches_type``
        for the ``irc_result`` / ``path_search_result`` / ``scan_result``
        fields. The base ``CalculationIn`` has no result-block matrix to
        validate, and the adapter uses ``model_copy(update=...)`` which
        bypasses pydantic validators — so this is the only place where
        mismatched ``(type, irc_result|path_search_result|scan_result)``
        pairs reject as 422 before hitting the persistence seam.

        ``scan_result`` is bundle-only and persisted by the workflow via
        ``persist_calculation_scan`` after the calculation row is created;
        the primitive payload does not carry it.
        """
        if self.irc_result is not None and self.type != CalculationType.irc:
            raise ValueError(
                f"irc_result is only allowed for calculation type 'irc', "
                f"got '{self.type.value}'."
            )
        if (
            self.path_search_result is not None
            and self.type != CalculationType.path_search
        ):
            raise ValueError(
                f"path_search_result is only allowed for calculation type "
                f"'path_search', got '{self.type.value}'."
            )
        if self.scan_result is not None and self.type != CalculationType.scan:
            raise ValueError(
                f"scan_result is only allowed for calculation type 'scan', "
                f"got '{self.type.value}'."
            )
        if self.type == CalculationType.scan:
            for forbidden in (
                "sp_electronic_energy_hartree",
                "opt_converged",
                "opt_n_steps",
                "opt_final_energy_hartree",
                "freq_n_imag",
                "freq_imag_freq_cm1",
                "freq_zpe_hartree",
                "freq_frequencies_cm1",
            ):
                if getattr(self, forbidden) is not None:
                    raise ValueError(
                        f"Field '{forbidden}' is not allowed for "
                        f"calculation type 'scan'. Use 'scan_result' "
                        f"to carry scan data."
                    )
            if (
                self.irc_result is not None
                or self.path_search_result is not None
            ):
                raise ValueError(
                    "irc_result/path_search_result are not allowed for "
                    "calculation type 'scan'. Use 'scan_result' instead."
                )
        return self

    @model_validator(mode="after")
    def validate_constraint_indices_union_unique(self) -> Self:
        """Enforce constraint_index uniqueness across the union of
        top-level ``constraints`` and ``scan_result.constraints``.

        Both lists land in the same ``calculation_constraint`` table and
        share the ``(calculation_id, constraint_index)`` composite PK,
        so a duplicate would otherwise surface as an opaque DB error at
        flush time.
        """
        seen: set[int] = set()
        for items in (
            self.constraints,
            self.scan_result.constraints if self.scan_result else [],
        ):
            for c in items:
                if c.constraint_index in seen:
                    raise ValueError(
                        f"constraint_index {c.constraint_index} is "
                        f"declared more than once across constraints + "
                        f"scan_result.constraints."
                    )
                seen.add(c.constraint_index)
        return self


def calculation_in_to_with_results_payload(
    calc_in: ComputedReactionCalculationIn,
) -> CalculationWithResultsPayload:
    """Adapt a computed-reaction ``ComputedReactionCalculationIn`` to the
    shared upload shape.

    Forwards the three producer-declared provenance fields onto the
    shared ``CalculationWithResultsPayload`` so the existing calculation
    persistence seam writes the corresponding rows. The base converter
    handles type/result/parameter mapping unchanged — including the
    calculation's inline ``literature`` fragment, which is carried through
    unresolved and resolved once at the persistence seam.
    """
    base = _base_calc_to_payload(calc_in)
    return base.model_copy(
        update={
            "input_geometries": list(calc_in.input_geometries),
            "output_geometries": list(calc_in.output_geometries),
            "irc_result": calc_in.irc_result,
            "path_search_result": calc_in.path_search_result,
            "constraints": list(calc_in.constraints),
        }
    )


class ConformerIn(SchemaBase):
    """A conformer in a computed-reaction bundle.

    Mirrors the network_pdep ``ConformerIn`` but binds the primary
    calculation to ``ComputedReactionCalculationIn`` so the producer can
    declare ``input_geometries``, ``output_geometries``, and
    ``depends_on`` on the primary opt as well.
    """

    key: str = Field(min_length=1)
    geometry: GeometryIn
    calculation: ComputedReactionCalculationIn
    scientific_origin: ScientificOriginKind = ScientificOriginKind.computed
    label: str | None = None
    note: str | None = None
    structure_determinations: list[StructureDeterminationDeclaration] = Field(
        default_factory=list,
        max_length=16,
        description=(
            "Source-attributed claims about this conformer's geometry or basin, each pinning calculations of this bundle (by "
            "their 'key') to the roles they play. Optional; nothing is inferred from the calculations themselves."
        ),
    )

    @model_validator(mode="after")
    def normalize_text(self) -> Self:
        self.label = normalize_optional_text(self.label)
        self.note = normalize_optional_text(self.note)
        return self

    @model_validator(mode="after")
    def validate_primary_calc_is_opt(self) -> Self:
        """Send an ``opt`` as a conformer's ``calculation``; a single atom sends its ``sp``.

        A species of two or more atoms sends the optimisation that produced
        each conformer's geometry as that conformer's ``calculation`` with
        ``type: "opt"``. Any other type is refused. A monatomic species has
        no geometry to optimise (its geometry is a point), and the program
        run on it is a single point: send that single point, once, as the
        conformer's ``calculation`` with ``type: "sp"`` and
        ``sp_electronic_energy_hartree``, and the atom's one-atom XYZ as the
        conformer ``geometry``. Do not relabel it as an ``opt``: no
        ``opt_converged``, and no second copy of the same log and energy
        under another level of theory or program. Link the atom's statmech
        source calculations to that ``sp`` with role ``sp``, and point any
        applied energy correction's ``source_calculation_key`` at it; an
        atom has no ``opt`` or ``freq`` to link. A further ``sp`` at another
        level of theory goes in the species's ``calculations`` with a
        ``conformer_key``, as for any species. A ``sp`` primary on a
        geometry of two or more atoms, a geometry that cannot be counted, or
        a primary of any type other than ``opt`` or ``sp`` is refused. A
        relabelled ``opt`` on an atom is still accepted.
        """
        require_opt_primary_unless_monatomic(
            self.calculation.type,
            self.geometry.xyz_text,
            subject=f"Conformer '{self.key}' primary calculation type",
            primary_composite_result=self.calculation.composite_result,
        )
        return self


# ---------------------------------------------------------------------------
# Thermo (inline, per-species)
# ---------------------------------------------------------------------------


class BundleThermoIn(ThermoStateFields):
    """Thermo data attached to a species in this bundle.

    The reaction route's thermo carries the same provenance the species
    route's ``ThermoInBundle`` carries, because it is the same claim about
    the same kind of row.

    ``applied_energy_corrections`` is deliberately **not** here. The
    reaction bundle already declares applied corrections one level up, on
    :class:`BundleSpeciesIn`, against the same resolved species entry.
    Adding a second place to say it would let one deposit make the claim
    twice, and the answer to "which one counts" would have to be invented.

    :param scientific_origin: Scientific origin category.
    :param literature: Optional literature provenance for this thermo.
    :param software_release: Optional analysis-code provenance. Overrides
        the bundle-level ``analysis_software_release`` for this species.
    :param workflow_tool_release: Optional workflow-tool provenance.
        Overrides the bundle-level value for this species.
    :param h298_kj_mol: Enthalpy at 298 K in kJ/mol.
    :param s298_j_mol_k: Entropy at 298 K in J/(mol*K).
    :param h298_uncertainty_kj_mol: Optional uncertainty on ``h298_kj_mol``.
    :param s298_uncertainty_j_mol_k: Optional uncertainty on
        ``s298_j_mol_k``.
    :param tmin_k: Minimum temperature in K.
    :param tmax_k: Maximum temperature in K.
    :param nasa: Optional NASA polynomial coefficients.
    :param points: Optional tabulated thermo data points.
    :param source_calculations: Thermo → calc links by bundle-local
        calculation key. Each key must resolve in the bundle's global
        calc-key namespace and must name a calculation owned by this
        species entry; the workflow rejects both failures.
    :param energy_level_of_theory: Optional depositor-declared level of
        theory the record's energy is claimed to stand at. Checked
        against the resolved role links, then stored as declared and
        read back as ``levels.declared_energy``.
    :param note: Optional note.
    """

    scientific_origin: ScientificOriginKind = ScientificOriginKind.computed

    literature: LiteratureUploadRequest | None = None
    software_release: SoftwareReleaseRef | None = None
    workflow_tool_release: WorkflowToolReleaseRef | None = None

    h298_kj_mol: float | None = None
    s298_j_mol_k: float | None = None
    h298_uncertainty_kj_mol: float | None = Field(default=None, ge=0)
    s298_uncertainty_j_mol_k: float | None = Field(default=None, ge=0)
    tmin_k: float | None = Field(default=None, gt=0)
    tmax_k: float | None = Field(default=None, gt=0)
    nasa: ThermoNASACreate | None = None
    points: list[ThermoPointCreate] = Field(default_factory=list)
    source_calculations: list[ThermoSourceCalcInBundle] = Field(
        default_factory=list
    )
    # Depositor-declared level of theory the record's energy is claimed
    # to stand at. See ``app.services.calculation_levels`` on the backend
    # for the exact rule. Stored as declared once it passes, and read back as
    # ``levels.declared_energy``.
    energy_level_of_theory: LevelOfTheoryRef | None = None
    note: str | None = None

    @model_validator(mode="after")
    def validate_scientific_content(self) -> Self:
        if (self.h298_kj_mol is None and self.s298_j_mol_k is None
                and self.enthalpy_formation_0k_kj_mol is None
                and self.nasa is None and not self.points):
            raise ValueError("Thermo block must include a scalar thermo value, NASA block or thermo points.")
        temperatures = [point.temperature_k for point in self.points]
        if len(set(temperatures)) != len(temperatures):
            raise ValueError("Thermo points must be unique by temperature_k.")
        return self

    @model_validator(mode="after")
    def validate_unique_source_calculation_pairs(self) -> Self:
        """One (calculation, role) pair may be claimed once.

        Mirrors ``ThermoInBundle``: the same rule guards the same table
        constraint, and two upload routes disagreeing about it would mean
        one of them turns a nameable 422 into an ``IntegrityError``.
        """
        seen = {(sc.calculation_key, sc.role) for sc in self.source_calculations}
        if len(seen) != len(self.source_calculations):
            raise ValueError(
                "thermo.source_calculations must not repeat the same "
                "(calculation_key, role) pair."
            )
        return self

    @model_validator(mode="after")
    def normalize_text(self) -> Self:
        self.note = normalize_optional_text(self.note)
        return self

    @model_validator(mode="after")
    def validate_temperature_range(self) -> Self:
        if (
            self.tmin_k is not None
            and self.tmax_k is not None
            and self.tmin_k > self.tmax_k
        ):
            raise ValueError("tmin_k must be <= tmax_k.")
        return self


# ---------------------------------------------------------------------------
# Statmech (inline, per-species)
# ---------------------------------------------------------------------------


class BundleStatmechTorsionIn(SchemaBase):
    """One torsional mode in a statmech record.

    Carries the slim metadata (index, symmetry, treatment kind) plus
    optional structured coordinate definitions so producers can persist
    rotor atom quartets through the bundle endpoint without falling back
    to ``/uploads/statmech``. ``coordinates`` is optional: omit it to
    keep current behavior (no ``statmech_torsion_definition`` rows).

    :param torsion_index: One-based torsion index.
    :param symmetry_number: Optional torsional symmetry number.
    :param treatment_kind: Optional torsion treatment.
    :param dimension: Number of coupled torsional coordinates.
    :param top_description: Optional description of the rotating top.
    :param invalidated_reason: Optional reason the producer rejected this
        rotor, for example that the scan was not a smooth periodic
        potential. Same field, same meaning and same storage as
        ``StatmechTorsionIn.invalidated_reason`` on the conformer route.
        Absent means the rotor was not rejected; present records that it was.
    :param source_scan_calculation_key: Optional bundle-local calc key
        that produced the rotor scan. Must resolve to a calc of type
        ``scan`` declared elsewhere in the bundle.
    :param coordinates: Atom-quartet definitions for each coordinate.
        When non-empty, ``len(coordinates)`` must equal ``dimension``
        and ``coordinate_index`` values must run contiguously
        ``1..dimension``.
    """

    torsion_index: int = Field(ge=1)
    symmetry_number: int | None = Field(default=None, ge=1)
    treatment_kind: TorsionTreatmentKind | None = None

    dimension: int = Field(default=1, ge=1)
    top_description: str | None = None
    invalidated_reason: str | None = None
    source_scan_calculation_key: str | None = None

    coordinates: list[StatmechTorsionCoordinateIn] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_coordinates(self) -> Self:
        if not self.coordinates:
            return self
        if len(self.coordinates) != self.dimension:
            raise ValueError(
                "Number of torsion coordinates must equal dimension."
            )
        indices = [c.coordinate_index for c in self.coordinates]
        if len(set(indices)) != len(indices):
            raise ValueError("Torsion coordinate_index values must be unique.")
        if sorted(indices) != list(range(1, self.dimension + 1)):
            raise ValueError(
                "Torsion coordinate_index values must run contiguously "
                "from 1..dimension."
            )
        return self


class BundleStatmechIn(SchemaBase):
    """Statistical mechanics properties for a species in this bundle.

    The reaction route's statmech carries the same fields the species
    route's ``StatmechInBundle`` carries, for the reason
    :class:`BundleThermoIn` gives: it is the same claim about the same
    kind of row, written against the same table.

    ``tests/schemas/test_bundle_root_model_symmetry.py`` compares the two field
    sets; an intentional divergence is written down in its allowlist with a
    reason.

    Nothing is deliberately withheld here. ``applied_energy_corrections``
    -- the one field :class:`BundleThermoIn` refuses, because
    :class:`BundleSpeciesIn` already declares it against the same species
    entry -- is not on ``StatmechInBundle`` either, so it needs no exception.

    ``literature``, ``software_release`` and ``workflow_tool_release``
    are per-species overrides of the bundle-level
    ``analysis_software_release`` / ``workflow_tool_release`` /
    ``literature``, exactly as thermo's are. Before this, a reaction
    bundle's statmech took the bundle-level values with no way to say
    that one species' partition function came from a different analysis
    code -- which is the ordinary case when one participant is taken
    from a paper and the rest were computed here.

    :param scientific_origin: Scientific origin category.
    :param literature: Optional literature provenance for this statmech.
    :param software_release: Optional analysis-code provenance. Overrides
        the bundle-level ``analysis_software_release`` for this species.
    :param workflow_tool_release: Optional workflow-tool provenance.
        Overrides the bundle-level value for this species.
    :param is_linear: Whether the molecule is linear.
    :param rigid_rotor_kind: Rotational treatment classification.
    :param external_symmetry: External symmetry number.
    :param optical_isomers: Number of optical isomers (>= 1).
    :param point_group: Optional point-group label (e.g. ``"C2v"``).
    :param statmech_treatment: Overall statmech treatment classification.
    :param rotational_constant_a_cm1: First reported principal rotational
        constant (cm^-1), in source-provided order (conventionally
        descending A >= B >= C). Optional.
    :param rotational_constant_b_cm1: Second reported principal rotational
        constant (cm^-1). Optional.
    :param rotational_constant_c_cm1: Third reported principal rotational
        constant (cm^-1). Optional.
    :param freq_scale_factor: Frequency scale factor applied.
    :param uses_projected_frequencies: Whether projected frequencies were used.
    :param source_calculations: Statmech → calc links by bundle-local
        calculation key. Each referenced key must resolve into the
        bundle's global calc-key namespace and must be owned by this
        species entry (workflow-layer ownership check).
    :param electronic_levels: Ordered (energy, degeneracy) pairs for the
        electronic partition function, same shape and validation as
        ``/uploads/statmech`` (``ElectronicLevelIn``). Needed for atoms and
        radicals whose ground term is not S (O, Cl, ...).
    :param torsions: Torsional modes.
    :param energy_level_of_theory: Optional depositor-declared level of
        theory the record's energy is claimed to stand at. See
        ``app.services.calculation_levels`` on the backend for the exact
        rule, then stored as declared and read back as
        ``levels.declared_energy``.
    :param note: Optional note.
    """

    scientific_origin: ScientificOriginKind = ScientificOriginKind.computed

    literature: LiteratureUploadRequest | None = None
    software_release: SoftwareReleaseRef | None = None
    workflow_tool_release: WorkflowToolReleaseRef | None = None

    is_linear: bool | None = None
    rigid_rotor_kind: RigidRotorKind | None = None
    external_symmetry: int | None = Field(default=None, ge=1)
    optical_isomers: int | None = Field(default=None, ge=1)
    point_group: str | None = None
    statmech_treatment: StatmechTreatmentKind | None = None

    rotational_constant_a_cm1: float | None = Field(default=None, gt=0)
    rotational_constant_b_cm1: float | None = Field(default=None, gt=0)
    rotational_constant_c_cm1: float | None = Field(default=None, gt=0)

    freq_scale_factor: FreqScaleFactorRef | None = None
    uses_projected_frequencies: bool | None = None
    source_calculations: list[StatmechSourceCalcInBundle] = Field(default_factory=list)
    torsions: list[BundleStatmechTorsionIn] = Field(default_factory=list)
    electronic_levels: list[ElectronicLevelIn] = Field(default_factory=list)
    # Depositor-declared level of theory the record's energy is claimed
    # to stand at. See ``app.services.calculation_levels`` on the backend
    # for the exact rule. Stored as declared once it passes, and read back as
    # ``levels.declared_energy``.
    energy_level_of_theory: LevelOfTheoryRef | None = None
    model_declaration: StatmechModelDeclaration | None = Field(
        default=None,
        description=(
            "The statistical model this record supplies: scope, attribution, recipe, ensemble members and the "
            "sources each part rests on. Optional; a record deposited without one is read as it is, and nothing "
            "is inferred from the other fields."
        ),
    )
    note: str | None = None

    @model_validator(mode="after")
    def normalize_point_group(self) -> Self:
        self.point_group = normalize_optional_text(self.point_group)
        return self

    @model_validator(mode="after")
    def validate_unique_electronic_level_indices(self) -> Self:
        indices = [lvl.level_index for lvl in self.electronic_levels]
        if len(set(indices)) != len(indices):
            raise ValueError("electronic_levels level_index values must be unique.")
        return self

    @model_validator(mode="after")
    def validate_unique_source_calculation_pairs(self) -> Self:
        pairs = [(sc.calculation_key, sc.role) for sc in self.source_calculations]
        if len(set(pairs)) != len(pairs):
            raise ValueError(
                "statmech.source_calculations must be unique by "
                "(calculation_key, role)."
            )
        return self

    @model_validator(mode="after")
    def validate_unique_torsion_indices(self) -> Self:
        indices = [t.torsion_index for t in self.torsions]
        if len(set(indices)) != len(indices):
            raise ValueError(
                "Statmech torsion_index values must be unique within a species."
            )
        return self

    @model_validator(mode="after")
    def validate_scientific_interpretation(self) -> Self:
        """Scope each requirement to the claim this record actually makes.

        ``statmech_treatment`` is deliberately NOT required. Real producers
        (ARC among them) deposit symmetry, rotational constants and a
        frequency scale factor without naming a treatment; an absent field is
        honest where an invented one would not be.

        Source calculations are likewise not required here. A monatomic
        species has no vibrational modes to point at, and an experimental,
        literature or imported statmech has no calculation at all — forcing
        either to fabricate one buys nothing. Their absence on a *computed*
        record is reported as a structured upload warning at the workflow
        seam, and is enforced as an error only where a rate coefficient
        actually depends on it (the kinetics interpretation seam).

        What IS enforced is the one claim that is self-contradictory when
        unsupported: a rotor-aware treatment is *defined* by the internal
        rotors it treats, so it must list them. With no torsions the correct
        treatment is plain ``rrho``.
        """
        rotor_aware = {"rrho_1d", "rrho_nd", "rrho_1d_nd"}
        if (
            self.statmech_treatment is not None
            and self.statmech_treatment.value in rotor_aware
            and not self.torsions
        ):
            raise ValueError(
                f"statmech_treatment='{self.statmech_treatment.value}' claims a "
                "rotor-aware treatment and must list the torsions it treated; "
                "use 'rrho' when the species has none."
            )
        return self


# ---------------------------------------------------------------------------
# Species (with conformers, calculations, thermo)
# ---------------------------------------------------------------------------


class BundleSpeciesIn(SchemaBase):
    """A species defined within this kinetics bundle.

    :param key: Local key for referencing this species in the reaction.
    :param species_entry: Species identity (SMILES, charge, multiplicity).
    :param conformers: Conformer observations (geometry + opt calculation). Each
        list item creates a distinct observation row, even when multiple items
        land in the same conformer group.
    :param calculations: Additional calculations (freq, sp at higher LOT).
        Their ``geometry_key``, when given, must reference one of this
        species's conformer geometries -- it names the geometry the
        calculation ran on.

        Anchoring is ``conformer_key``'s job, not ``geometry_key``'s: a
        calculation's geometry need not be a declared conformer geometry. A
        coarse pre-optimisation is such a case, and
        ``validate_calc_geometry_keys`` below excuses ``opt`` from supplying
        ``geometry_key``.

        ``geometry_key`` is honoured as the anchor when ``conformer_key`` is
        absent. When both are stated they must name the same conformer: a
        ``geometry_key`` that belongs to another conformer than the
        ``conformer_key`` is refused
        (``calculation_geometry_conformer_mismatch``), and neither key is
        trusted over the other.
    :param thermo: Optional thermochemistry data.
    :param statmech: Optional statistical-mechanics data.
    :param transport: Optional transport properties (Lennard-Jones
        parameters, dipole, polarizability, rotational relaxation) for this
        species's entry: the standalone transport upload's content plus
        links to this bundle's calculations by local key. Provenance falls
        back to the bundle's ``analysis_software_release`` and
        ``workflow_tool_release`` exactly as thermo's does.
    """

    key: str = Field(min_length=1)
    species_entry: SpeciesEntryIdentityPayload
    conformers: list[ConformerIn] = Field(default_factory=list)
    calculations: list[ComputedReactionCalculationIn] = Field(default_factory=list)
    thermo: BundleThermoIn | None = None
    statmech: BundleStatmechIn | None = None
    transport: TransportInBundle | None = None
    applied_energy_corrections: list[AppliedEnergyCorrectionInBundle] = Field(
        default_factory=list,
        description=(
            "Applied energy corrections targeting this species's resolved "
            "species_entry. Use for scheme-backed corrections such as AEC "
            "totals (application_role=aec_total) and BAC totals "
            "(application_role=bac_total). ``source_calculation_key`` "
            "resolves against the bundle's global calculation namespace; "
            "the workflow rejects 422 when the referenced calc is not "
            "owned by this species. ``source_conformer_key`` resolves "
            "against this species's own ``conformers[*].key`` — a "
            "sibling species's conformer is not in scope and is refused."
        ),
    )

    def structure_locations(self) -> list[str]:
        """Field paths at which this species actually supplied coordinates.

        Every way a geometry can reach the database through this model, in one
        place, so the atomless check below judges what would really be stored
        rather than the one field that prompted it. A conformer always carries
        a geometry, so its mere presence is structure; a calculation carries
        structure when it names one, ran on one, or reported one.
        """

        locations: list[str] = []
        for conformer in self.conformers:
            locations.append(f"conformers[{conformer.key!r}].geometry")
        for conformer in self.conformers:
            locations.extend(
                self._calculation_structure_locations(
                    conformer.calculation,
                    path=f"conformers[{conformer.key!r}].calculation",
                )
            )
        for calc in self.calculations:
            locations.extend(
                self._calculation_structure_locations(
                    calc, path=f"calculations[{calc.key!r}]"
                )
            )
        return locations

    @staticmethod
    def _calculation_structure_locations(
        calc: ComputedReactionCalculationIn, *, path: str
    ) -> list[str]:
        locations: list[str] = []
        if calc.geometry_key is not None:
            locations.append(f"{path}.geometry_key")
        if calc.input_geometries:
            locations.append(f"{path}.input_geometries")
        if calc.output_geometries:
            locations.append(f"{path}.output_geometries")
        return locations

    @model_validator(mode="after")
    def validate_atomless_species_carries_no_structure(self) -> Self:
        """Refuse a geometry deposited against a participant with no atoms.

        Definitional, therefore blocking. This model is where a
        declared ``molecule_kind`` and the conformers deposited under it are
        both in hand for the first time, so it is the earliest place the
        contradiction can be named with the key that caused it.
        """

        raise_for_atomless_structure(
            self.species_entry.molecule_kind,
            subject=f"Species '{self.key}'",
            structure_locations=self.structure_locations(),
        )
        return self

    @model_validator(mode="after")
    def validate_calc_geometry_keys(self) -> Self:
        for calc in self.calculations:
            if calc.type != CalculationType.opt and calc.geometry_key is None:
                raise ValueError(
                    f"Species '{self.key}' calculation '{calc.key}' "
                    f"(type={calc.type.value}) requires geometry_key."
                )
        return self

    @model_validator(mode="after")
    def validate_calc_conformer_keys(self) -> Self:
        """Require a calculation's ``conformer_key`` to name one of this species's conformers.

        Refused here as well as at the workflow seam, and with the same code
        and the same ``context``, so a client cannot tell which
        layer caught it. This layer refuses earlier and refuses inside
        ``tckdb-client`` with no server in reach; the seam is the backstop
        for the reach this validator does not have.

        The namespace is this species's own ``conformers[*].key`` and
        nothing else. A sibling species's conformer is not in scope, which
        makes the anchor owner-correct by construction rather than by a
        separate ownership check -- the same property
        ``source_conformer_key`` already relies on.
        """
        conformer_keys = {conf.key for conf in self.conformers}
        for calc in self.calculations:
            if calc.conformer_key is None:
                continue
            if calc.conformer_key not in conformer_keys:
                raise undeclared_key_error(
                    W_CONFORMER_KEY_UNDECLARED,
                    f"Species '{self.key}' calculation '{calc.key}' "
                    f"conformer_key must reference one of that species's "
                    f"own conformers.",
                    field=f"calculations[{calc.key!r}].conformer_key",
                    key=calc.conformer_key,
                    declared=conformer_keys,
                )
        return self

    @model_validator(mode="after")
    def validate_calc_geometry_belongs_to_conformer(self) -> Self:
        """Require species-side calculations to reference one of this species's conformers."""
        conformer_geometry_keys = {conf.geometry.key for conf in self.conformers}
        for calc in self.calculations:
            if calc.geometry_key is None:
                continue
            if calc.geometry_key not in conformer_geometry_keys:
                raise undeclared_key_error(
                    W_GEOMETRY_KEY_UNRESOLVED,
                    f"Species '{self.key}' calculation '{calc.key}' geometry_key "
                    f"must reference one of that species's conformer geometries.",
                    field=f"calculations[{calc.key!r}].geometry_key",
                    key=calc.geometry_key,
                    declared=conformer_geometry_keys,
                )
        return self

    @model_validator(mode="after")
    def validate_calc_geometry_agrees_with_conformer(self) -> Self:
        """Refuse a calculation whose ``conformer_key`` and ``geometry_key`` name different conformers.

        Runs after the two undeclared-key validators above, so by here each key
        that is set names one of this species's own conformers. The mapping is
        known from the payload alone, so the request schema is the only layer
        that checks it; the workflow is never handed the contradiction.
        """
        assert_conformer_primaries_agree(self.conformers)
        assert_calculation_geometry_matches_conformer(
            self.calculations, conformer_key_by_unique_geometry_key(self.conformers)
        )
        return self

    def stationary_point_findings(self) -> list[StationaryPointFinding]:
        """Judge this species's declared kind against its own frequency evidence.

        This sits on the *species* model rather than on the request
        because the bundle also carries a transition state, whose single
        imaginary mode is correct science; a request-level scan that
        ignored which entity owns the frequency would wrongly reject it.
        """
        kind = self.species_entry.species_entry_kind
        xyz_by_geometry_key = {
            conformer.geometry.key: conformer.geometry.xyz_text
            for conformer in self.conformers
        }
        # A conformer whose primary optimisation states constraints sits at a constrained point, not at a
        # stationary point of the molecule, and the minimum rule does not judge its frequencies.
        exempt_conformers = minimum_rule_exempt_conformer_keys(
            self.conformers, self.calculations
        )
        exempt_calculations = minimum_rule_exempt_calculation_keys(
            self.conformers, self.calculations
        )
        findings: list[StationaryPointFinding] = []
        for conformer in self.conformers:
            location = (
                f"species[{self.key!r}].conformers[{conformer.key!r}]"
                f".calculation"
            )
            frequency_findings = species_entry_frequency_findings(
                conformer.calculation, kind, location=location
            )
            findings.extend(
                tau_provenance_findings(frequency_findings)
                if conformer.key in exempt_conformers
                else frequency_findings
            )
            findings.extend(
                frequency_completeness_findings(
                    conformer.calculation,
                    location=f"{location}.freq_frequencies_cm1",
                    xyz_text=conformer.geometry.xyz_text,
                )
            )
        for calc in self.calculations:
            location = f"species[{self.key!r}].calculations[{calc.key!r}]"
            frequency_findings = species_entry_frequency_findings(
                calc, kind, location=location
            )
            findings.extend(
                tau_provenance_findings(frequency_findings)
                if calc.key in exempt_calculations
                else frequency_findings
            )
            findings.extend(
                frequency_completeness_findings(
                    calc,
                    location=f"{location}.freq_frequencies_cm1",
                    # ``validate_calc_geometry_belongs_to_conformer`` has
                    # already refused a key that names anything else, so a
                    # miss here means the calculation named no geometry at
                    # all and the check declines to speak.
                    xyz_text=xyz_by_geometry_key.get(calc.geometry_key or ""),
                )
            )
        return findings

    @model_validator(mode="after")
    def validate_n_imag_matches_species_entry_kind(self) -> Self:
        """Refuse frequency evidence that contradicts the declared kind.

        Definitional, therefore blocking. This model is the
        earliest point at which one species entry's declared
        stationary-point kind and that same entry's own frequency
        evidence are both in hand.
        """
        raise_for_blocking_findings(self.stationary_point_findings())
        return self


# ---------------------------------------------------------------------------
# Reaction participants
# ---------------------------------------------------------------------------


class BundleReactionParticipant(SchemaBase):
    """A participant in the reaction, referenced by species key.

    :param species_key: Local key referencing a species in the bundle.
    :param note: Optional note.
    """

    species_key: str = Field(min_length=1)
    note: str | None = None

    @model_validator(mode="after")
    def normalize_text(self) -> Self:
        self.note = normalize_optional_text(self.note)
        return self


# ---------------------------------------------------------------------------
# Transition state
# ---------------------------------------------------------------------------


class BundleTransitionStateIn(SchemaBase):
    """Transition state for the reaction in this bundle.

    :param charge: Net charge of the TS structure.
    :param multiplicity: Spin multiplicity.
    :param unmapped_smiles: Optional SMILES for the TS.
    :param geometry: Saddle-point geometry.
    :param calculation: Primary opt calculation.
    :param calculations: Additional calculations (freq, sp, irc, scan).
    :param statmech: Optional statistical-mechanics interpretation of the
        saddle point: the partition-function inputs a rate constant is
        computed from. The same block a species carries on the computed-species
        route, written through the same persistence, so every rule that governs
        a species' statmech governs this one. ``source_calculations`` and
        ``torsions[*].source_scan_calculation_key`` name calculations this
        transition state owns. A saddle point is a polyatomic, so this block
        never describes a single atom.
    :param label: Optional label.
    :param note: Optional note.
    """

    charge: int
    multiplicity: int = Field(ge=1)
    unmapped_smiles: str | None = None
    geometry: GeometryIn
    calculation: ComputedReactionCalculationIn
    calculations: list[ComputedReactionCalculationIn] = Field(default_factory=list)
    statmech: StatmechInBundle | None = None

    @model_validator(mode="after")
    def validate_primary_is_not_an_assembled_composite(self) -> Self:
        """The saddle point's primary produced its geometry; an assembled composite produced nothing."""
        assert_assembled_not_primary(self.calculation.composite_result, subject="transition state calculation")
        return self

    applied_energy_corrections: list[AppliedEnergyCorrectionInBundle] = Field(
        default_factory=list,
        description=(
            "Applied energy corrections targeting the resolved "
            "transition_state_entry directly. TS-side corrections are "
            "never stored as reaction-entry corrections. "
            "``source_calculation_key`` resolves against the bundle's "
            "global calculation namespace; the workflow rejects 422 "
            "when the referenced calc is not owned by this transition "
            "state. ``source_conformer_key`` has nothing to resolve "
            "against here — a transition state in this bundle declares "
            "no conformers — so setting it is refused rather than "
            "ignored."
        ),
    )
    validation_evidence: list[TransitionStateValidationEvidenceIn] = Field(
        default_factory=list,
        description=(
            "Structured validation evidence for this saddle point, at most one "
            "record per kind. kind='irc': the path connects the bundle's "
            "declared reactants and products; ``source_calculation_key`` names "
            "an irc calculation owned by this transition state. "
            "kind='imaginary_mode': the frequency calculation found the "
            "expected imaginary mode; ``source_calculation_key`` names a freq "
            "calculation owned by this transition state. "
            "kind='energy_ordering': the saddle point lies above both wells; "
            "each compared energy names its own source calculation, owned by "
            "the saddle point or by that participant's species. Optional but "
            "strongly recommended: a deposit without a passing IRC record "
            "succeeds and returns a 'transition_state_missing_irc_evidence' "
            "upload warning; the other kinds do not silence it."
        ),
    )
    label: str | None = None
    note: str | None = None
    structure_determinations: list[StructureDeterminationDeclaration] = Field(
        default_factory=list,
        max_length=16,
        description=(
            "Source-attributed claims about this saddle point's geometry, each pinning calculations of this bundle (by "
            "their 'key') to the roles they play. Optional; nothing is inferred from the calculations themselves."
        ),
    )

    @model_validator(mode="after")
    def normalize_text(self) -> Self:
        self.label = normalize_optional_text(self.label)
        self.note = normalize_optional_text(self.note)
        self.unmapped_smiles = normalize_optional_text(self.unmapped_smiles)
        return self

    @model_validator(mode="after")
    def validate_primary_is_opt(self) -> Self:
        if self.calculation.type != CalculationType.opt:
            raise ValueError(
                f"TS primary calculation must be type 'opt', "
                f"got '{self.calculation.type.value}'."
            )
        return self

    def stationary_point_findings(self) -> list[StationaryPointFinding]:
        """Judge this transition state against its own frequency evidence."""
        findings: list[StationaryPointFinding] = []
        for calc in (self.calculation, *self.calculations):
            location = f"transition_state.calculations[{calc.key!r}]"
            findings.extend(
                transition_state_frequency_findings(calc, location=location)
            )
            findings.extend(
                frequency_completeness_findings(
                    calc,
                    location=f"{location}.freq_frequencies_cm1",
                    xyz_text=self.geometry.xyz_text,
                )
            )
        return findings

    @model_validator(mode="after")
    def validate_reaction_coordinate_contract(self) -> Self:
        """Refuse frequency evidence with no usable reaction coordinate.

        Definitional, therefore blocking. A transition state
        does not carry a ``stationary_point_kind`` — the entity is the
        claim — so this model is where the declaration and the evidence
        meet. What is definitional here is not the
        *count* of imaginary modes, but that there is at least one, that
        exactly one is designated the reaction coordinate, and that no
        undeclared mode is stiff enough to make that designation
        meaningless.
        """
        raise_for_blocking_findings(self.stationary_point_findings())
        return self

    @model_validator(mode="after")
    def validate_evidence_sources_are_this_ts_calculations(self) -> Self:
        """Evidence must name calculations of the right kind owned by this TS.

        ``irc`` needs an ``irc`` calculation and ``imaginary_mode`` a ``freq``
        one: the record is a claim about what that job found. An
        ``energy_ordering`` record names one calculation per energy, and the
        saddle point's own energy must come from this saddle point; the
        reactant and product energies come from the species, which this nested
        model cannot see, so the enclosing request checks those.
        Participant/atom completeness needs the bundle's reaction, which this
        nested model cannot see either; the enclosing request validates that.
        """
        if not self.validation_evidence:
            return self
        own_types = {
            self.calculation.key: self.calculation.type,
            **{calc.key: calc.type for calc in self.calculations},
        }
        needed_type = {
            "irc": CalculationType.irc,
            "imaginary_mode": CalculationType.freq,
        }
        for index, record in enumerate(self.validation_evidence):
            base_field = f"transition_state.validation_evidence[{index}]"
            if record.kind == "energy_ordering":
                for energy_index, energy in enumerate(record.energies or []):
                    if energy.participant != "ts":
                        continue
                    if energy.source_calculation_key not in own_types:
                        raise undeclared_key_error(
                            W_CALCULATION_KEY_UNDECLARED,
                            f"{base_field}.energies[{energy_index}] references "
                            f"calculation_key '{energy.source_calculation_key}', "
                            "which is not one of this transition state's own "
                            "calculations.",
                            field=(
                                f"{base_field}.energies[{energy_index}]."
                                "source_calculation_key"
                            ),
                            key=energy.source_calculation_key,
                            declared=own_types,
                        )
                continue

            # No key written at all: nothing to list alternatives against,
            # and a different repair. Keeps the generic code.
            if record.source_calculation_key is None:
                raise ValueError(
                    "transition_state.validation_evidence requires "
                    f"source_calculation_key naming its {needed_type[record.kind].value} "
                    "calculation."
                )
            calculation_type = own_types.get(record.source_calculation_key)
            if calculation_type is None:
                raise undeclared_key_error(
                    W_CALCULATION_KEY_UNDECLARED,
                    "transition_state.validation_evidence references "
                    f"calculation_key '{record.source_calculation_key}', which is "
                    "not one of this transition state's own calculations.",
                    field=f"{base_field}.source_calculation_key",
                    key=record.source_calculation_key,
                    declared=own_types,
                )
            if calculation_type != needed_type[record.kind]:
                raise ValueError(
                    "transition_state.validation_evidence requires "
                    f"{'an' if record.kind == 'irc' else 'a'} "
                    f"{needed_type[record.kind].value} calculation for "
                    f"kind='{record.kind}'; '{record.source_calculation_key}' is "
                    f"'{calculation_type.value}'."
                )
        return self

    @model_validator(mode="after")
    def validate_statmech_sources_are_this_ts_calculations(self) -> Self:
        """The statmech block may cite only calculations this saddle point owns.

        A saddle point's partition function is built from the saddle point's
        own frequencies and energy. Resolving against the whole bundle's
        namespace would let it cite a reactant's calculation, which the
        persistence seam refuses at write time with an ownership error; saying
        so here turns that into a refusal that lists the keys that would have
        worked.
        """
        if self.statmech is None:
            return self
        own_types = {
            self.calculation.key: self.calculation.type,
            **{calc.key: calc.type for calc in self.calculations},
        }
        for index, source in enumerate(self.statmech.source_calculations):
            if source.calculation_key not in own_types:
                raise undeclared_key_error(
                    W_CALCULATION_KEY_UNDECLARED,
                    "transition_state.statmech.source_calculations references "
                    f"calculation_key '{source.calculation_key}', which is not "
                    "one of this transition state's own calculations.",
                    field=(
                        f"transition_state.statmech.source_calculations[{index}]."
                        "calculation_key"
                    ),
                    key=source.calculation_key,
                    declared=own_types,
                )
        for index, torsion in enumerate(self.statmech.torsions):
            scan_key = torsion.source_scan_calculation_key
            if scan_key is None:
                continue
            if scan_key not in own_types:
                raise undeclared_key_error(
                    W_CALCULATION_KEY_UNDECLARED,
                    f"transition_state.statmech.torsions[{index}]."
                    f"source_scan_calculation_key '{scan_key}' is not one of "
                    "this transition state's own calculations.",
                    field=(
                        f"transition_state.statmech.torsions[{index}]."
                        "source_scan_calculation_key"
                    ),
                    key=scan_key,
                    declared=own_types,
                )
            if own_types[scan_key] != CalculationType.scan:
                raise ValueError(
                    f"transition_state.statmech.torsions[{index}]."
                    f"source_scan_calculation_key '{scan_key}' must reference "
                    "a scan-type calculation."
                )
        assert_model_pin_keys_declared(
            self.statmech.model_declaration, set(own_types), field="transition_state.statmech.model_declaration"
        )
        assert_model_determination_key_declared(
            self.statmech.model_declaration,
            {d.key for d in self.structure_determinations},
            field="transition_state.statmech.model_declaration",
        )
        return self


# ---------------------------------------------------------------------------
# Kinetics fit
# ---------------------------------------------------------------------------


class KineticsSourceCalculationIn(SchemaBase):
    """A producer-declared link from a kinetics fit to a supporting calc.

    The calculation is identified by its bundle-local key. ``role`` ties
    the calculation to the scientific role it plays in supporting the
    fit (reactant_energy, ts_energy, freq, irc, master_equation,
    fit_source, ...). Role/type/owner compatibility is enforced at the
    workflow layer.

    :param path_ordinal: ``reaction_path_point`` only: the position of the point along the path, from 1.
    :param path_coordinate_angstrom: ``reaction_path_point`` only: the value of the path coordinate at the point, in
        angstrom (the distance between the two atoms of ``barrierless.path_coordinate``).
    """

    calculation_key: str = Field(min_length=1)
    role: KineticsCalculationRole
    path_ordinal: int | None = Field(default=None, ge=1, le=32767)
    path_coordinate_angstrom: float | None = Field(default=None, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_path_point_fields(self) -> Self:
        """A ``reaction_path_point`` link states its ordinal and coordinate value; no other link does."""
        check_path_point_link(self.role, self.path_ordinal, self.path_coordinate_angstrom)
        return self


class BundleKineticsIn(SchemaBase):
    """One kinetics fit (Arrhenius parameters) within the bundle.

    The reaction direction is determined by ``reactant_keys`` / ``product_keys``
    which reference species keys. For the forward direction, these match the
    bundle's reaction; for the reverse, they are swapped.

    :param reactant_keys: Species keys on the reactant side of this fit.
    :param product_keys: Species keys on the product side of this fit.
    :param scientific_origin: Scientific origin category.
    :param model_kind: Kinetics functional form.
    :param is_third_body: True for a simple ``+M`` third-body reaction (no falloff).
    :param a: Arrhenius pre-exponential factor.
    :param a_units: Units for A.
    :param n: Temperature exponent.
    :param reported_ea: Activation energy in reported units.
    :param reported_ea_units: Units for Ea.
    :param tmin_k: Minimum valid temperature.
    :param tmax_k: Maximum valid temperature.
    :param tunneling_model: Optional tunneling model label.
    :param degeneracy: Optional finite, strictly positive multiplicative
        reaction-path degeneracy associated with the reported kinetics
        expression. ``None`` means no claim is made; do not interpret it as
        ``1.0``.
    :param degeneracy_convention: Whether degeneracy is already included in
        the reported rate. Defaults to ``unknown``.
    :param bath_gas: Optional bath gas the rate was obtained for (species keys with mole
        fractions summing to 1; not valid at ``pressure_context='high_p_limit'``).
    :param note: Optional note.

    :param t0_k: Reference temperature T0 in K, so that
        ``k = A (T/T0)^n exp(-Ea/RT)``. Defaults to 1 K.
    :param interpretation_assignments: Which statmech records the rate's
        partition functions came from. The same model, validation and
        persistence as ``KineticsUploadRequest``; every reference is a public
        ref of a record already deposited (see
        :mod:`tckdb_schemas.fragments.kinetics_evidence`).
    :param tunneling_application: The typed, replayable tunneling evidence,
        cross-checked against ``tunneling_model`` exactly as the standalone
        route does.
    :param network_kinetics_ref: Public ref of the master-equation solve a
        fitted rate delegates its pressure dependence to.
    :param direction: ``forward`` or ``net`` only (a reverse fit swaps the keys).
    :param determination: Needs ``direction`` and the bundle's literature or workflow tool.
    :param applicability: Optional declaration of what the coefficient is.
    :param protocol: Optional declaration of how the rate was produced.
    :param barrierless: Marks the rate as one with no saddle point, and states how it was obtained and what backs it
        (see :class:`~tckdb_schemas.fragments.kinetics_barrierless.BarrierlessTreatmentIn`). The fragments and the
        adduct are linked as ``reactant_energy`` and ``product_energy``; a ``variational_tst_scan`` links the
        calculations of its points in the ``reaction_path_point`` role (each with ``path_ordinal`` and
        ``path_coordinate_angstrom``), and may link its relaxed scan in the ``reaction_path_scan`` role. Refused beside
        a transition state, a tunneling model, a transition-state energy, frequency or IRC link, or a rate that is not
        computed. An item the method needs and the record leaves out is accepted with a warning, and the record is not
        backed by calculations until it is complete.
    :param energy_level_of_theory: Optional level of theory the fit's energies came from,
        stored as declared. A level the linked calculations contradict is refused. The kinetics energy level names method, basis and qualifiers. Spin treatment is per participant. When at least one participant is open-shell, closed-shell participants (singlets computed restricted, restricted-open, or unrestricted collapsing to restricted) do not constrain it; the open-shell participants must share one reference (unrestricted or restricted-open), and a stated spin treatment names that reference. When every participant is closed-shell, a stated spin treatment must match their spin treatment.

    This model and ``KineticsUploadRequest`` share their kinetics-evidence
    models and their cross-field checks (``kinetics_evidence``), so the two
    routes refuse the same interpretation and tunneling mistakes. The
    pressure-dependent child-row forms (PLOG, Chebyshev, falloff,
    sum-of-Arrhenius) stay standalone-only.
    """

    reactant_keys: list[str] = Field(min_length=1)
    product_keys: list[str] = Field(min_length=1)

    scientific_origin: ScientificOriginKind = ScientificOriginKind.computed
    model_kind: KineticsModelKind = KineticsModelKind.modified_arrhenius
    direction: KineticsDirection | None = None
    reversible: bool | None = Field(
        default=None,
        description="Whether the reverse rate follows from equilibrium (true) or the rate is one-way (false). "
        "Omitted: not stated.",
    )
    is_third_body: bool = False

    determination: KineticsDeterminationDeclaration | None = None
    applicability: KineticsApplicabilityDeclaration | None = None
    protocol: KineticsProtocolDeclaration | None = None
    barrierless: BarrierlessTreatmentIn | None = None
    energy_level_of_theory: LevelOfTheoryRef | None = None

    a: float | None = None
    a_units: ArrheniusAUnits | None = None
    n: float | None = None
    t0_k: float = Field(
        default=1.0, gt=0, le=T0_K_MAX, allow_inf_nan=False, description=T0_K_DESCRIPTION
    )
    reported_ea: float | None = None
    reported_ea_units: ActivationEnergyUnits | None = None

    a_uncertainty: float | None = None
    a_uncertainty_kind: KineticsUncertaintyKind | None = None
    n_uncertainty: float | None = None
    d_reported_ea: float | None = None

    tmin_k: float | None = Field(default=None, gt=0)
    tmax_k: float | None = Field(default=None, gt=0)

    degeneracy: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    degeneracy_convention: KineticsDegeneracyConvention = (
        KineticsDegeneracyConvention.unknown
    )
    tunneling_model: TunnelingModel | None = None
    interpretation_assignments: list[KineticsInterpretationAssignmentUpload] = Field(
        default_factory=list
    )
    tunneling_application: KineticsTunnelingApplicationUpload | None = None
    # Public, opaque handle for a pressure-dependent network counterpart;
    # the workflow resolves it to its internal FK.
    network_kinetics_ref: str | None = Field(default=None, min_length=1)
    pressure_context: PressureContext | None = None
    pressure_bar: float | None = Field(default=None, gt=0)
    bath_gas: list[BundleKineticsBathGasIn] = Field(
        default_factory=list,
        description=(
            "The bath gas this rate was obtained for, where the depositor states it: each "
            "component names a species of the bundle by key, with its mole fraction. The "
            "fractions sum to 1 and the same species is named once. Meaningless for a "
            "high-pressure-limit rate (refused). Empty means not stated; it is never inferred."
        ),
    )
    note: str | None = None

    source_calculations: list[KineticsSourceCalculationIn] = Field(
        default_factory=list,
        description=(
            "Producer-declared kinetics provenance: each entry references "
            "a calculation by bundle-local key with a scientific role. "
            "When non-empty, the workflow writes exactly these "
            "kinetics_source_calculation rows and skips the "
            "auto-link fallback. When empty, the workflow falls back to "
            "auto-linking species-owned SP calculations as "
            "reactant_energy / product_energy."
        ),
    )

    @field_validator("tunneling_model", mode="before")
    @classmethod
    def _normalize_tunneling(cls, v):
        return normalize_tunneling_model(v)

    @model_validator(mode="before")
    @classmethod
    def default_tunneling_model_from_application(cls, data):
        return default_tunneling_model_from_application(data)

    @model_validator(mode="after")
    def validate_tunneling_declaration_agrees(self) -> Self:
        check_tunneling_declaration_agrees(
            self.tunneling_model, self.tunneling_application
        )
        return self

    @model_validator(mode="after")
    def validate_interpretation_content(self) -> Self:
        check_interpretation_set(
            self.interpretation_assignments,
            n_reactants=len(self.reactant_keys),
            n_products=len(self.product_keys),
            has_tunneling_application=self.tunneling_application is not None,
        )
        return self

    @model_validator(mode="after")
    def normalize_text(self) -> Self:
        self.note = normalize_optional_text(self.note)
        return self

    @model_validator(mode="after")
    def validate_pressure_context(self) -> Self:
        if (
            self.pressure_context == PressureContext.apparent_at_pressure
            and self.pressure_bar is None
        ):
            raise ValueError(
                "pressure_context='apparent_at_pressure' requires pressure_bar."
            )
        return self

    @model_validator(mode="after")
    def validate_bath_gas(self) -> Self:
        """A stated bath gas is a composition the rate could have been obtained for.

        Not at the ``high_p_limit`` pressure context (the limit has no collider), each species at most
        once, and the mole fractions sum to 1.0 within 1e-9, as for a network solve's bath gas. An
        empty list is "not stated" and is never refused or inferred.
        """
        check_kinetics_bath_gas(
            pressure_context=self.pressure_context,
            mole_fractions=[bg.mole_fraction for bg in self.bath_gas],
            identities=[bg.species_key for bg in self.bath_gas],
        )
        return self

    @model_validator(mode="after")
    def validate_unique_source_calculation_pairs(self) -> Self:
        seen: set[tuple[str, KineticsCalculationRole]] = set()
        for entry in self.source_calculations:
            pair = (entry.calculation_key, entry.role)
            if pair in seen:
                raise ValueError(
                    f"Duplicate kinetics source_calculations entry "
                    f"(calculation_key='{entry.calculation_key}', "
                    f"role='{entry.role.value}'). Each "
                    f"(calculation_key, role) pair must be declared at "
                    f"most once per kinetics fit."
                )
            seen.add(pair)
        return self

    @model_validator(mode="after")
    def validate_ea_pair(self) -> Self:
        if (self.reported_ea is None) != (self.reported_ea_units is None):
            raise ValueError(
                "reported_ea and reported_ea_units must both be provided or both omitted."
            )
        return self

    @model_validator(mode="after")
    def validate_a_uncertainty_kind(self) -> Self:
        has_value = self.a_uncertainty is not None
        has_kind = self.a_uncertainty_kind is not None
        if has_value != has_kind:
            raise ValueError(
                "a_uncertainty and a_uncertainty_kind must both be provided "
                "or both omitted."
            )
        if (
            self.a_uncertainty_kind == KineticsUncertaintyKind.multiplicative
            and self.a_uncertainty is not None
            and self.a_uncertainty < 1.0
        ):
            raise ValueError(
                "Multiplicative a_uncertainty must be >= 1.0 (factor f, "
                "with the true value within [A/f, A*f])."
            )
        return self

    @model_validator(mode="after")
    def validate_temperature_range(self) -> Self:
        if (
            self.tmin_k is not None
            and self.tmax_k is not None
            and self.tmin_k > self.tmax_k
        ):
            raise ValueError("tmin_k must be <= tmax_k.")
        return self

    @model_validator(mode="after")
    def validate_direction_is_relative_to_own_entry(self) -> Self:
        """``reverse`` cannot be stated: a reverse fit swaps ``reactant_keys`` and ``product_keys``."""
        if self.direction is KineticsDirection.reverse:
            raise ValueError(
                "direction 'reverse' cannot be stated on a bundle kinetics fit: it is stored "
                "under a reaction entry oriented as its own reactant_keys/product_keys. "
                "Swap reactant_keys and product_keys to deposit the reverse-direction fit."
            )
        return self

    @model_validator(mode="after")
    def validate_declarations(self) -> Self:
        """The declarations are coherent (``kinetics_declaration_error``); a fit states no ``group`` handle."""
        error = kinetics_declaration_error(self)
        if error is None and self.determination is not None and self.determination.group is not None:
            error = (
                W_KINETICS_DETERMINATION_INVALID,
                "determination.group is for a contribution bundle's kinetics uploads; the fits of one "
                "reaction upload already share a determination by key.",
            )
        if error is not None:
            code, message = error
            raise CodedValidationError(
                code, message, context=kinetics_declaration_context(code, message), message_prefix=False
            )
        return self

    @model_validator(mode="after")
    def validate_barrierless_has_no_saddle_point(self) -> Self:
        """A rate with no saddle point states nothing of one, and a scan role goes with a barrierless block."""
        check_fit_has_no_saddle_point(self)
        return self

    @model_validator(mode="after")
    def validate_arrhenius_a(self) -> Self:
        """A fit's ``a`` is one expression: finite and greater than zero (``kinetics_arrhenius_a_not_positive``)."""
        refusal = arrhenius_a_refusal(self.a, field="a", alone=True)
        if refusal is not None:
            raise refusal
        return self

    @model_validator(mode="after")
    def validate_model_kind_is_representable(self) -> Self:
        """Reject functional forms the bundle payload cannot carry.

        ``BundleKineticsIn`` only holds the *scalar* Arrhenius fields
        (``a``/``n``/``reported_ea``). The pressure-dependent and
        multi-term forms (``multi_arrhenius``, ``plog``, ``troe``,
        ``sri``, ``lindemann``, ``chebyshev``) each require child data
        (sum-of-Arrhenius terms, PLOG entries, falloff broadening,
        Chebyshev coefficients) for which this schema has no fields.
        Accepting them here would persist a self-contradictory
        ``kinetics`` row — tagged e.g. ``plog`` but carrying zero PLOG
        entries. Direct those uploads to the dedicated single-reaction
        kinetics endpoint, whose schema carries the child rows.
        """
        representable = {
            KineticsModelKind.arrhenius,
            KineticsModelKind.modified_arrhenius,
        }
        if self.model_kind not in representable:
            unsupported = ", ".join(
                k.value for k in KineticsModelKind if k not in representable
            )
            raise ValueError(
                f"model_kind='{self.model_kind.value}' is not supported on the "
                f"bundle kinetics payload, which carries only scalar Arrhenius "
                f"parameters. Pressure-dependent and multi-term forms "
                f"({unsupported}) require child data; upload them via the "
                f"single-reaction kinetics endpoint instead."
            )
        return self


# ---------------------------------------------------------------------------
# Top-level bundle request
# ---------------------------------------------------------------------------


class ComputedReactionUploadRequest(ArtifactCarryingRequest):
    """Unified upload for elementary kinetics from one computational workflow.

    One payload = one Arkane run:
    - Species with conformers, calculations, and thermo
    - The reaction (reactants + products by species key)
    - Optional transition state with geometry and calculations
    - One or more kinetics fits (forward/reverse, with/without tunneling)
    - Provenance (literature, software, workflow tool)
    """

    # A minimal valid payload. Published as the JSON Schema's ``examples``, in
    # the OpenAPI document, and in the producer contract, which validates it
    # against this model on every generation (generate_producer_contract.py).
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "species": [
                        {
                            "key": "h",
                            "species_entry": {
                                "smiles": "[H]",
                                "charge": 0,
                                "multiplicity": 2
                            }
                        },
                        {
                            "key": "h2",
                            "species_entry": {
                                "smiles": "[H][H]",
                                "charge": 0,
                                "multiplicity": 1
                            }
                        }
                    ],
                    "reactant_keys": [
                        "h",
                        "h"
                    ],
                    "product_keys": [
                        "h2"
                    ]
                }
            ]
        },
    )

    # Provenance (shared across the bundle)
    literature: LiteratureUploadRequest | None = None
    software_release: SoftwareReleaseRef | None = None  # ESS software (e.g. Gaussian)
    analysis_software_release: SoftwareReleaseRef | None = None  # kinetics/thermo analysis code (e.g. Arkane, MESS)
    workflow_tool_release: WorkflowToolReleaseRef | None = None

    # Deposit-time license agreement; see ``tckdb_schemas.rights``. Optional
    # so existing clients keep working -- absence bites at release time.
    rights: DepositRights | None = None

    # Species definitions
    species: list[BundleSpeciesIn] = Field(min_length=1)

    # Reaction
    reaction_family: str | None = None
    reaction_family_source_note: str | None = None
    reaction_family_not_listed: StrictBool = Field(
        default=False,
        description=(
            "True when reaction_family is deliberately not a listed family although it is close to one; "
            "without it, a name close to a listed family is refused with the listed name(s). "
            "Requires reaction_family and, as for any unlisted name, reaction_family_source_note."
        ),
    )
    reactant_keys: list[str] = Field(min_length=1)
    product_keys: list[str] = Field(min_length=1)

    # Transition state
    transition_state: BundleTransitionStateIn | None = None

    # Kinetics fits (empty when Arkane fitting didn't complete)
    kinetics: list[BundleKineticsIn] = Field(default_factory=list)

    # Atom correspondence across the reaction
    atom_map: ReactionAtomMapIn | None = Field(
        default=None,
        description=(
            "Which atom of each reactant and product is which atom of the "
            "transition state. Supplied by the depositor and never derived "
            "here: TCKDB does not run a mapping algorithm, because several "
            "chemically distinct maps are usually consistent with the same "
            "reactants and products and choosing one by algorithm would "
            "manufacture provenance. Optional — a reaction "
            "deposited without one succeeds and returns a "
            "'reaction_atom_map_absent' upload warning, because an unmapped "
            "reaction is incomplete rather than false. Requires a transition "
            "state: both legs of the map run toward the saddle point."
        ),
    )

    def atom_map_participants(self) -> list[AtomMapParticipantGeometry]:
        """Describe every declared participant and the geometries it may use.

        Assembled here because the atom map is the one part of the bundle that
        needs the reaction's participant slots *and* each species's geometries
        at the same time; neither nested model can see both.
        """

        species_by_key = {species.key: species for species in self.species}
        participants: list[AtomMapParticipantGeometry] = []
        for side, keys in (
            (ReactionRole.reactant, self.reactant_keys),
            (ReactionRole.product, self.product_keys),
        ):
            for position, species_key in enumerate(keys, start=1):
                species = species_by_key.get(species_key)
                if species is None:
                    # An undefined species key is ``validate_species_key_refs``'s
                    # to report; do not pre-empt it with a KeyError.
                    continue
                xyz_by_key = {
                    conformer.geometry.key: conformer.geometry.xyz_text
                    for conformer in species.conformers
                }
                participants.append(
                    AtomMapParticipantGeometry(
                        side=side,
                        species_key=species_key,
                        participant_index=position,
                        geometry_keys=frozenset(xyz_by_key),
                        xyz_by_geometry_key=xyz_by_key,
                        molecule_kind=species.species_entry.molecule_kind,
                    )
                )
        return participants

    @model_validator(mode="after")
    def validate_atom_map(self) -> Self:
        """Refuse a self-contradictory atom map; accept an incomplete one.

        Runs here rather than on a nested model because the map spans the
        reaction's participant slots, every participant's geometry, and the
        transition state's geometry — the same reason
        ``validate_ts_validation_evidence`` sits at this level.
        """
        if self.atom_map is None:
            return self
        validate_reaction_atom_map(
            self.atom_map,
            participants=self.atom_map_participants(),
            ts_geometry_key=(
                None
                if self.transition_state is None
                else self.transition_state.geometry.key
            ),
            ts_xyz_text=(
                None
                if self.transition_state is None
                else self.transition_state.geometry.xyz_text
            ),
        )
        return self

    def stationary_point_findings(self) -> list[StationaryPointFinding]:
        """Collect every entity's stationary-point findings in this bundle.

        Each species judges its own frequency evidence against its own
        declared kind, and the transition state judges its own — so the
        transition state's single imaginary mode never counts against a
        species and vice versa. The blocking half already fired from the
        nested models' validators by the time this is callable; the route
        layer calls it to harvest the warning half.
        """
        findings: list[StationaryPointFinding] = []
        for species in self.species:
            findings.extend(species.stationary_point_findings())
        if self.transition_state is not None:
            findings.extend(self.transition_state.stationary_point_findings())
        return findings

    def participant_molecule_kinds(
        self, species_keys: Sequence[str]
    ) -> list[MoleculeKind]:
        """The declared ``molecule_kind`` of each named participant, in order.

        Assembled here for the same reason ``atom_map_participants`` is: the
        reaction's participant slots live on this model and the kinds live on
        the nested species, and the evidence check needs them side by side to
        tell a participant that legitimately has no atoms (a free electron)
        from one whose atoms were simply left out.

        A key naming no declared species is reported by
        ``validate_species_key_refs``; it is treated as an ordinary molecule
        here so that this validator does not pre-empt that message with a
        harder-to-read one.
        """

        species_by_key = {species.key: species for species in self.species}
        return [
            species_by_key[key].species_entry.molecule_kind
            if key in species_by_key
            else MoleculeKind.molecule
            for key in species_keys
        ]

    @model_validator(mode="after")
    def validate_barrierless_fits_have_no_transition_state(self) -> Self:
        """A bundle with a transition state holds no barrierless fit."""
        check_bundle_has_no_barrierless_fit_beside_transition_state(self)
        return self

    @model_validator(mode="after")
    def validate_ts_validation_evidence(self) -> Self:
        """Check TS evidence against the bundle's reaction and TS geometry.

        Participant/atom completeness needs the reaction's participants, their
        declared kinds and the TS atom count, none of which the nested TS model
        can see.
        """
        if self.transition_state is None or not self.transition_state.validation_evidence:
            return self
        validate_ts_evidence_set(
            self.transition_state.validation_evidence,
            subject_label=self.transition_state.label or "transition state",
            xyz_text=self.transition_state.geometry.xyz_text,
            reactant_kinds=self.participant_molecule_kinds(self.reactant_keys),
            product_kinds=self.participant_molecule_kinds(self.product_keys),
        )
        return self

    @model_validator(mode="after")
    def validate_energy_ordering_sources_belong_to_their_participant(self) -> Self:
        """A participant's compared energy must come from that participant.

        ``reactant:2`` is the second entry of ``reactant_keys``; the energy
        attributed to it has to be taken from that species' own calculations,
        or the ordering compares the saddle point with some other molecule.
        The persistence seam checks ownership against the stored rows as well;
        this is the refusal that can name the keys that would have worked.
        """
        if self.transition_state is None:
            return self
        species_by_key = {species.key: species for species in self.species}
        for index, record in enumerate(self.transition_state.validation_evidence):
            for energy_index, energy in enumerate(record.energies or []):
                if energy.participant == "ts":
                    continue
                side, _, position = energy.participant.partition(":")
                keys = self.reactant_keys if side == "reactant" else self.product_keys
                if not 1 <= int(position) <= len(keys):
                    # An undeclared participant is validate_ts_evidence_set's to
                    # report; do not pre-empt it with an IndexError.
                    continue
                species = species_by_key.get(keys[int(position) - 1])
                if species is None:
                    continue
                own_keys = {
                    **{conf.calculation.key: conf.calculation.type for conf in species.conformers},
                    **{calc.key: calc.type for calc in species.calculations},
                }
                if energy.source_calculation_key not in own_keys:
                    raise undeclared_key_error(
                        W_CALCULATION_KEY_UNDECLARED,
                        "transition_state.validation_evidence"
                        f"[{index}].energies[{energy_index}] takes the energy of "
                        f"'{energy.participant}' from calculation_key "
                        f"'{energy.source_calculation_key}', which is not one of "
                        f"species '{species.key}' own calculations.",
                        field=(
                            f"transition_state.validation_evidence[{index}]"
                            f".energies[{energy_index}].source_calculation_key"
                        ),
                        key=energy.source_calculation_key,
                        declared=own_keys,
                    )
        return self

    @field_validator("reaction_family", "reaction_family_source_note")
    @classmethod
    def normalize_family(cls, value: str | None) -> str | None:
        return normalize_optional_text(value)

    @model_validator(mode="after")
    def validate_reaction_family(self) -> Self:
        check_reaction_family_statement(
            self.reaction_family, self.reaction_family_source_note, self.reaction_family_not_listed
        )
        return self

    @model_validator(mode="after")
    def validate_transition_state_calculations_unanchored(self) -> Self:
        """A transition state's jobs state no conformer and ran on no species minimum.

        A ``conformer_key`` there anchored nothing and was silently dropped; a
        ``geometry_key`` naming a species conformer's geometry puts a saddle-point
        job on a minimum. Both are refused.
        """
        if self.transition_state is None:
            return self
        assert_transition_state_calculations_unanchored(
            [self.transition_state.calculation, *self.transition_state.calculations],
            {conf.geometry.key for sp in self.species for conf in sp.conformers},
        )
        return self

    @model_validator(mode="after")
    def validate_unique_keys(self) -> Self:
        species_keys = [s.key for s in self.species]
        if len(set(species_keys)) != len(species_keys):
            raise ValueError("Species keys must be unique.")

        # Calc + geometry keys are globally unique
        all_calc_keys: list[str] = []
        all_geom_keys: list[str] = []
        for sp in self.species:
            for conf in sp.conformers:
                all_calc_keys.append(conf.calculation.key)
                all_geom_keys.append(conf.geometry.key)
            for calc in sp.calculations:
                all_calc_keys.append(calc.key)
        if self.transition_state:
            all_calc_keys.append(self.transition_state.calculation.key)
            all_geom_keys.append(self.transition_state.geometry.key)
            for calc in self.transition_state.calculations:
                all_calc_keys.append(calc.key)

        if len(set(all_calc_keys)) != len(all_calc_keys):
            raise ValueError("Calculation keys must be globally unique.")
        if len(set(all_geom_keys)) != len(all_geom_keys):
            raise ValueError("Geometry keys must be globally unique.")

        # Conformer keys are unique *within* a species, not globally.
        # They are the namespace ``applied_energy_corrections[*].
        # source_conformer_key`` resolves against, and that namespace is
        # scoped to one species precisely so a correction cannot borrow a
        # sibling species's conformer. Per-species is therefore the whole
        # scope in which a duplicate could make a reference ambiguous —
        # and an ambiguous reference is the defect these keys exist to
        # remove, so it is refused rather than resolved to whichever
        # conformer happened to be written last.
        for sp in self.species:
            conformer_keys = [conf.key for conf in sp.conformers]
            if len(set(conformer_keys)) != len(conformer_keys):
                raise ValueError(
                    f"Conformer keys must be unique within species "
                    f"'{sp.key}'."
                )

        return self

    @model_validator(mode="after")
    def validate_species_key_refs(self) -> Self:
        species_keys = {s.key for s in self.species}
        for role in ("reactant", "product"):
            for index, key in enumerate(getattr(self, f"{role}_keys")):
                if key not in species_keys:
                    raise undeclared_key_error(
                        W_SPECIES_KEY_UNDECLARED,
                        f"Reaction references species key '{key}' which is not "
                        f"defined in the species list.",
                        field=f"{role}_keys[{index}]",
                        key=key,
                        declared=species_keys,
                    )
        for kin_index, kin in enumerate(self.kinetics):
            for role in ("reactant", "product"):
                for index, key in enumerate(getattr(kin, f"{role}_keys")):
                    if key not in species_keys:
                        raise undeclared_key_error(
                            W_SPECIES_KEY_UNDECLARED,
                            f"Kinetics fit references species key '{key}' which "
                            f"is not defined in the species list.",
                            field=f"kinetics[{kin_index}].{role}_keys[{index}]",
                            key=key,
                            declared=species_keys,
                        )
            for index, bath in enumerate(kin.bath_gas):
                if bath.species_key not in species_keys:
                    raise undeclared_key_error(
                        W_SPECIES_KEY_UNDECLARED,
                        f"Kinetics bath gas references species key '{bath.species_key}' "
                        f"which is not defined in the species list.",
                        field=f"kinetics[{kin_index}].bath_gas[{index}].species_key",
                        key=bath.species_key,
                        declared=species_keys,
                    )
        return self

    @model_validator(mode="after")
    def validate_determination_source(self) -> Self:
        """A fit that joins a determination needs the bundle's literature or workflow tool."""
        if self.literature is not None or self.workflow_tool_release is not None:
            return self
        for index, kin in enumerate(self.kinetics):
            if kin.determination is not None:
                raise CodedValidationError(
                    W_KINETICS_DETERMINATION_INVALID,
                    f"kinetics[{index}] joins a determination but the bundle names no "
                    "literature or workflow_tool_release; a determination key is scoped to "
                    "a source.",
                    context={"field": f"kinetics[{index}].determination", "missing": "source"},
                    message_prefix=False,
                )
        return self

    @model_validator(mode="after")
    def validate_calculation_key_refs(self) -> Self:
        """Validate every local-key reference to a calculation resolves.

        Covers the three cross-reference surfaces introduced for the
        producer-controlled provenance work:

        * ``CalculationIn.depends_on[].parent_calculation_key`` — must
          name a calculation defined elsewhere in the bundle, and must
          not equal the calculation it sits on (no self-edges).
        * ``BundleKineticsIn.source_calculations[].calculation_key`` —
          must name a calculation defined in the bundle.

        Per-key uniqueness is enforced separately by
        ``validate_unique_keys``; this validator only checks that every
        reference resolves into the bundle's calc namespace.
        """
        all_calc_keys: set[str] = set()
        for sp in self.species:
            for conf in sp.conformers:
                all_calc_keys.add(conf.calculation.key)
            for calc in sp.calculations:
                all_calc_keys.add(calc.key)
        if self.transition_state:
            all_calc_keys.add(self.transition_state.calculation.key)
            for calc in self.transition_state.calculations:
                all_calc_keys.add(calc.key)

        for sp in self.species:
            for conf in sp.conformers:
                assert_structure_pin_keys_declared(conf.structure_determinations, all_calc_keys)
        if self.transition_state:
            assert_structure_pin_keys_declared(self.transition_state.structure_determinations, all_calc_keys)

        # depends_on edges: parent must exist; child cannot equal parent.
        def _check_depends_on(calc: ComputedReactionCalculationIn) -> None:
            for dep in calc.depends_on:
                if dep.parent_calculation_key not in all_calc_keys:
                    raise undeclared_key_error(
                        W_CALCULATION_KEY_UNDECLARED,
                        f"Calculation '{calc.key}' depends_on references "
                        f"unknown parent_calculation_key="
                        f"'{dep.parent_calculation_key}'.",
                        field=(
                            f"calculations[{calc.key!r}].depends_on."
                            f"parent_calculation_key"
                        ),
                        key=dep.parent_calculation_key,
                        declared=all_calc_keys,
                    )
                # A self-edge names a key the bundle really declares, so it
                # is a different mistake with a different repair and keeps
                # the generic code.
                if dep.parent_calculation_key == calc.key:
                    raise ValueError(
                        f"Calculation '{calc.key}' depends_on cannot "
                        f"reference itself."
                    )

        for sp in self.species:
            for conf in sp.conformers:
                _check_depends_on(conf.calculation)
            for calc in sp.calculations:
                _check_depends_on(calc)
        if self.transition_state:
            _check_depends_on(self.transition_state.calculation)
            for calc in self.transition_state.calculations:
                _check_depends_on(calc)

        dependency_edges: dict[str, list[str]] = {}

        def _collect_depends_on(calc: ComputedReactionCalculationIn) -> None:
            dependency_edges.setdefault(calc.key, []).extend(d.parent_calculation_key for d in calc.depends_on)

        for sp in self.species:
            for conf in sp.conformers:
                _collect_depends_on(conf.calculation)
            for calc in sp.calculations:
                _collect_depends_on(calc)
        if self.transition_state:
            _collect_depends_on(self.transition_state.calculation)
            for calc in self.transition_state.calculations:
                _collect_depends_on(calc)
        dependency_cycle = find_dependency_cycle(dependency_edges)
        if dependency_cycle is not None:
            raise ValueError(dependency_cycle_message(dependency_cycle))

        for kin in self.kinetics:
            for entry_index, entry in enumerate(kin.source_calculations):
                if entry.calculation_key not in all_calc_keys:
                    raise undeclared_key_error(
                        W_CALCULATION_KEY_UNDECLARED,
                        f"Kinetics source_calculations references "
                        f"unknown calculation_key="
                        f"'{entry.calculation_key}'.",
                        field=(
                            f"kinetics.source_calculations[{entry_index}]."
                            f"calculation_key"
                        ),
                        key=entry.calculation_key,
                        declared=all_calc_keys,
                    )

        # A kinetics protocol's supporting calculations name bundle calculations by
        # key (or by ref, which resolves in the database), same contract as above.
        for kin_index, kin in enumerate(self.kinetics):
            if kin.protocol is None:
                continue
            for entry_index, supporting in enumerate(kin.protocol.supporting_calculations):
                if supporting.calculation_key is not None and supporting.calculation_key not in all_calc_keys:
                    raise undeclared_key_error(
                        W_CALCULATION_KEY_UNDECLARED,
                        f"kinetics[{kin_index}].protocol.supporting_calculations references "
                        f"unknown calculation_key='{supporting.calculation_key}'.",
                        field=(
                            f"kinetics[{kin_index}].protocol.supporting_calculations"
                            f"[{entry_index}].calculation_key"
                        ),
                        key=supporting.calculation_key,
                        declared=all_calc_keys,
                    )

        # Per-species statmech source_calculation keys must resolve into
        # the bundle's calc namespace. Owner-consistency (same species
        # entry) is enforced at the workflow layer where calc → species
        # entry mapping is known; here we only catch typos / undefined
        # keys so producers get a clean schema-level 422.
        all_calc_keys_to_types: dict[str, CalculationType] = {}
        for sp in self.species:
            for conf in sp.conformers:
                all_calc_keys_to_types[conf.calculation.key] = conf.calculation.type
            for calc in sp.calculations:
                all_calc_keys_to_types[calc.key] = calc.type
        if self.transition_state:
            all_calc_keys_to_types[self.transition_state.calculation.key] = (
                self.transition_state.calculation.type
            )
            for calc in self.transition_state.calculations:
                all_calc_keys_to_types[calc.key] = calc.type

        # Per-species thermo source_calculation keys, same contract as
        # statmech's above: typos caught here as a 422 that can name the
        # key, owner-consistency left to the workflow, which is the layer
        # that knows which species entry each calculation resolved to.
        for sp in self.species:
            if sp.thermo is None:
                continue
            for i, sc in enumerate(sp.thermo.source_calculations):
                if sc.calculation_key not in all_calc_keys:
                    raise undeclared_key_error(
                        W_CALCULATION_KEY_UNDECLARED,
                        f"species[{sp.key!r}].thermo.source_calculations[{i}]."
                        f"calculation_key references undefined "
                        f"calculation_key '{sc.calculation_key}'.",
                        field=(
                            f"species[{sp.key!r}].thermo.source_calculations"
                            f"[{i}].calculation_key"
                        ),
                        key=sc.calculation_key,
                        declared=all_calc_keys,
                    )

        # Per-species thermo declarations: the target's conformer must be one of
        # that species's own conformers (a sibling's is not in scope, so the
        # target is owner-correct by construction), and the protocol's
        # supporting calculations must be declared in the bundle. Same codes
        # as the workflow seam; ownership stays the workflow's check.
        for sp in self.species:
            if sp.thermo is None:
                continue
            target = sp.thermo.thermodynamic_target
            if target is not None and target.conformer_key is not None:
                own_conformer_keys = {conf.key for conf in sp.conformers}
                if target.conformer_key not in own_conformer_keys:
                    raise undeclared_key_error(
                        W_CONFORMER_KEY_UNDECLARED,
                        f"species[{sp.key!r}].thermo.thermodynamic_target.conformer_key "
                        f"'{target.conformer_key}' does not reference one of that "
                        f"species's own conformers.",
                        field=(
                            f"species[{sp.key!r}].thermo.thermodynamic_target"
                            f".conformer_key"
                        ),
                        key=target.conformer_key,
                        declared=own_conformer_keys,
                    )
            if sp.thermo.protocol is not None:
                for i, ref in enumerate(sp.thermo.protocol.supporting_calculations):
                    if ref.calculation_key is not None and ref.calculation_key not in all_calc_keys:
                        raise undeclared_key_error(
                            W_CALCULATION_KEY_UNDECLARED,
                            f"species[{sp.key!r}].thermo.protocol.supporting_calculations"
                            f"[{i}].calculation_key references undefined "
                            f"calculation_key '{ref.calculation_key}'.",
                            field=(
                                f"species[{sp.key!r}].thermo.protocol."
                                f"supporting_calculations[{i}].calculation_key"
                            ),
                            key=ref.calculation_key,
                            declared=all_calc_keys,
                        )

        for sp in self.species:
            if sp.statmech is None:
                continue
            # Named `msc`, not `sc`: the thermo loop above binds `sc` to a
            # `ThermoSourceCalcInBundle` in this same function scope, and
            # reusing the name here made the statmech entry's static type
            # the thermo one. Nothing broke, because both happen to carry
            # `calculation_key` -- which is exactly why it would keep not
            # breaking until the two shapes diverged.
            for i, msc in enumerate(sp.statmech.source_calculations):
                if msc.calculation_key not in all_calc_keys:
                    raise undeclared_key_error(
                        W_CALCULATION_KEY_UNDECLARED,
                        f"species[{sp.key!r}].statmech.source_calculations[{i}]."
                        f"calculation_key references undefined "
                        f"calculation_key '{msc.calculation_key}'.",
                        field=(
                            f"species[{sp.key!r}].statmech.source_calculations"
                            f"[{i}].calculation_key"
                        ),
                        key=msc.calculation_key,
                        declared=all_calc_keys,
                    )
            assert_model_pin_keys_declared(sp.statmech.model_declaration, set(all_calc_keys))
            for i, t in enumerate(sp.statmech.torsions):
                key = t.source_scan_calculation_key
                if key is None:
                    continue
                if key not in all_calc_keys_to_types:
                    raise undeclared_key_error(
                        W_CALCULATION_KEY_UNDECLARED,
                        f"species[{sp.key!r}].statmech.torsions[{i}]."
                        f"source_scan_calculation_key '{key}' references "
                        f"undefined calculation_key.",
                        field=(
                            f"species[{sp.key!r}].statmech.torsions[{i}]."
                            f"source_scan_calculation_key"
                        ),
                        key=key,
                        declared=all_calc_keys_to_types,
                    )
                # Declared, but the wrong kind of job: a different repair,
                # and no seam answers it, so it keeps the generic code.
                if all_calc_keys_to_types[key] != CalculationType.scan:
                    raise ValueError(
                        f"species[{sp.key!r}].statmech.torsions[{i}]."
                        f"source_scan_calculation_key '{key}' must reference "
                        f"a scan-type calculation."
                    )

        # Per-species transport source_calculation keys. Same contract as
        # thermo's above, plus the ownership rule the workflow also enforces:
        # this bundle carries many species, so a key that exists is not
        # yet a key that belongs to *this* species. The refusal is the
        # coded one the workflow raises.
        owner_of_calc: dict[str, str] = {}
        anchor_of_calc: dict[str, str | None] = {}
        for sp in self.species:
            geometry_to_conformer = {c.geometry.key: c.key for c in sp.conformers}
            for conf in sp.conformers:
                owner_of_calc[conf.calculation.key] = f"species[{sp.key!r}]"
                anchor_of_calc[conf.calculation.key] = conf.key
            for calc in sp.calculations:
                owner_of_calc[calc.key] = f"species[{sp.key!r}]"
                # ``validate_calc_geometry_agrees_with_conformer`` has refused a
                # calculation whose two keys disagree, so when both are stated
                # either gives the same anchor; ``conformer_key`` is read first.
                anchor_of_calc[calc.key] = calc.conformer_key or (
                    geometry_to_conformer.get(calc.geometry_key)
                    if calc.geometry_key is not None
                    else None
                )
        if self.transition_state is not None:
            owner_of_calc[self.transition_state.calculation.key] = (
                "transition_state"
            )
            for calc in self.transition_state.calculations:
                owner_of_calc[calc.key] = "transition_state"

        for sp in self.species:
            if sp.transport is None:
                continue
            for i, tsc in enumerate(sp.transport.source_calculations):
                field_path = (
                    f"species[{sp.key!r}].transport.source_calculations"
                    f"[{i}].calculation_key"
                )
                if tsc.calculation_key not in all_calc_keys:
                    raise undeclared_key_error(
                        W_CALCULATION_KEY_UNDECLARED,
                        f"species[{sp.key!r}].transport.source_calculations[{i}]."
                        f"calculation_key references undefined "
                        f"calculation_key '{tsc.calculation_key}'.",
                        field=field_path,
                        key=tsc.calculation_key,
                        declared=all_calc_keys,
                    )
                if owner_of_calc[tsc.calculation_key] != f"species[{sp.key!r}]":
                    raise owner_mismatch_error(
                        W_TRANSPORT_SOURCE_CALCULATION_OWNER_MISMATCH,
                        context=f"{field_path}='{tsc.calculation_key}'",
                        field=field_path,
                        target="transport",
                    )

        # scf_stability.source_calculation_key: the job that measured a
        # stability verdict must exist, belong to the same subject as the
        # calculation carrying the verdict, sit on the same conformer, and
        # not close a cycle with another block's key.
        stability_carriers: list[tuple[str, ComputedReactionCalculationIn]] = []
        for sp in self.species:
            for conf in sp.conformers:
                stability_carriers.append((f"species[{sp.key!r}]", conf.calculation))
            for calc in sp.calculations:
                stability_carriers.append((f"species[{sp.key!r}]", calc))
        if self.transition_state is not None:
            stability_carriers.append(
                ("transition_state", self.transition_state.calculation)
            )
            for calc in self.transition_state.calculations:
                stability_carriers.append(("transition_state", calc))
        scf_links: dict[str, str] = {}
        for owner, calc in stability_carriers:
            stability = calc.scf_stability
            if stability is None or stability.source_calculation_key is None:
                continue
            src_key = stability.source_calculation_key
            field_path = (
                f"calculations[{calc.key!r}].scf_stability.source_calculation_key"
            )
            if src_key == calc.key:
                raise ValueError(
                    f"{field_path} names the calculation itself; omit it "
                    f"when this calculation measured the stability."
                )
            if src_key not in all_calc_keys:
                raise undeclared_key_error(
                    W_CALCULATION_KEY_UNDECLARED,
                    f"calculation '{calc.key}' scf_stability."
                    f"source_calculation_key references undefined "
                    f"calculation_key '{src_key}'.",
                    field=field_path,
                    key=src_key,
                    declared=all_calc_keys,
                )
            if owner_of_calc[src_key] != owner:
                raise owner_mismatch_error(
                    W_SCF_STABILITY_SOURCE_CALCULATION_OWNER_MISMATCH,
                    context=f"{field_path}='{src_key}'",
                    field=field_path,
                    target="scf stability",
                    owner_noun=(
                        "transition state entry"
                        if owner == "transition_state"
                        else "species entry"
                    ),
                )
            carrier_anchor = anchor_of_calc.get(calc.key)
            source_anchor = anchor_of_calc.get(src_key)
            # A species calculation tied to no conformer cannot be placed on the carrier's
            # conformer. Exactly one side unanchored is refused (the workflow already refused it,
            # late and under the wrong name). Both unanchored is an absence, not a contradiction:
            # the rule cannot be checked, which is a warning, and the workflow
            # (``link_scf_stability_sources``) says so. A transition state has no conformers, so
            # it is exempt from both.
            unanchored = [
                key
                for key, anchor in ((calc.key, carrier_anchor), (src_key, source_anchor))
                if anchor is None
            ]
            if owner != "transition_state" and len(unanchored) == 1:
                raise scf_source_unanchored_error(
                    field=field_path,
                    key=src_key,
                    carrier_key=calc.key,
                    unanchored_key=unanchored[0],
                )
            if (
                carrier_anchor is not None
                and source_anchor is not None
                and carrier_anchor != source_anchor
            ):
                raise scf_source_geometry_error(
                    field=field_path, key=src_key, carrier_key=calc.key
                )
            scf_links[calc.key] = src_key
        scf_cycle = find_scf_source_cycle(scf_links)
        if scf_cycle is not None:
            raise scf_source_cycle_error(scf_cycle)

        # Applied-correction source_calculation_key references must
        # resolve into the bundle's calc namespace. The workflow layer
        # also enforces owner-consistency (species correction → species-
        # owned calc; TS correction → TS-owned calc); here we only check
        # the key exists at all so producers get a clean schema-level
        # 422 for typos before the workflow runs.
        for sp in self.species:
            for i, ac in enumerate(sp.applied_energy_corrections):
                if (
                    ac.source_calculation_key is not None
                    and ac.source_calculation_key not in all_calc_keys
                ):
                    raise undeclared_key_error(
                        W_APPLIED_CORRECTION_SOURCE_KEY_UNDECLARED,
                        f"species[{sp.key!r}].applied_energy_corrections[{i}]."
                        f"source_calculation_key references undefined "
                        f"calculation_key '{ac.source_calculation_key}'.",
                        field=(
                            f"species[{sp.key!r}].applied_energy_corrections"
                            f"[{i}].source_calculation_key"
                        ),
                        key=ac.source_calculation_key,
                        declared=all_calc_keys,
                    )
        if self.transition_state is not None:
            for i, ac in enumerate(
                self.transition_state.applied_energy_corrections
            ):
                if (
                    ac.source_calculation_key is not None
                    and ac.source_calculation_key not in all_calc_keys
                ):
                    raise undeclared_key_error(
                        W_APPLIED_CORRECTION_SOURCE_KEY_UNDECLARED,
                        f"transition_state.applied_energy_corrections[{i}]."
                        f"source_calculation_key references undefined "
                        f"calculation_key '{ac.source_calculation_key}'.",
                        field=(
                            f"transition_state.applied_energy_corrections[{i}]."
                            f"source_calculation_key"
                        ),
                        key=ac.source_calculation_key,
                        declared=all_calc_keys,
                    )
        return self
