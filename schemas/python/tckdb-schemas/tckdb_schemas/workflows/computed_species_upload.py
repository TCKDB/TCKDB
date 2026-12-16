"""Bundle upload schemas for ``POST /api/v1/uploads/computed-species``.

The bundle is a single self-contained payload that carries identity +
conformers + per-conformer calculations + artifacts + optional thermo,
statmech and transport.
All cross-references inside the bundle are local string keys; **no
database FK ids are accepted anywhere**.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Self, TypeAlias

from pydantic import BaseModel, ConfigDict, Field, model_validator

from tckdb_schemas.bundle_source_rules import (
    dependency_cycle_message,
    find_dependency_cycle,
    find_scf_source_cycle,
    is_constrained_primary,
    scf_source_cycle_error,
    scf_source_geometry_error,
)
from tckdb_schemas.coded_error import CodedValidationError
from tckdb_schemas.common import SchemaBase
from tckdb_schemas.fragments.version import ParserStamp
from tckdb_schemas.energy_correction import AppliedEnergyCorrectionUploadPayload
from tckdb_schemas.enums import (
    CalculationDependencyRole,
    CalculationType,
    OutputLogAbsence,
    RigidRotorKind,
    ScientificOriginKind,
    StationaryPointKind,
    StatmechTreatmentKind,
    ThermoCalculationRole,
    TorsionTreatmentKind,
    TransportCalculationRole,
)
from tckdb_schemas.fragments.artifact import ArtifactCarryingRequest, ArtifactIn
from tckdb_schemas.fragments.execution_environment import ExecutionEnvironmentManifestPayload
from tckdb_schemas.fragments.calculation import (
    CalculationConstraintCreate,
    CalculationParameterObservation,
    CompositeResultPayload,
    FreqResultPayload,
    HessianPayload,
    IRCResultPayload,
    OptResultPayload,
    OutputGeometryEntry,
    PathSearchResultPayload,
    SCFStabilityContent,
    SpinDiagnosticPayload,
    SPEnergyComponentPayload,
    SPResultPayload,
    WavefunctionDiagnosticPayload,
    assert_assembled_not_primary,
    assert_composite_calculation_shape,
)
from tckdb_schemas.frequency_completeness import atom_count_of_xyz, evaluate_deposited_frequency_list
from tckdb_schemas.output_log_absence import OUTPUT_LOG_ABSENCE_DESCRIPTION, check_output_log_absence
from tckdb_schemas.sp_energy_components import SP_ENERGY_COMPONENTS_DESCRIPTION, check_sp_energy_components
from tckdb_schemas.fragments.geometry import GeometryPayload
from tckdb_schemas.fragments.identity import SpeciesEntryIdentityPayload
from tckdb_schemas.local_key_codes import (
    W_APPLIED_CORRECTION_SOURCE_KEY_UNDECLARED,
    W_CALCULATION_KEY_UNDECLARED,
    W_CONFORMER_KEY_UNDECLARED,
    undeclared_key_error,
)
from tckdb_schemas.fragments.refs import (
    FreqScaleFactorRef,
    LevelOfTheoryRef,
    SoftwareReleaseRef,
    WorkflowToolReleaseRef,
)
from tckdb_schemas.fragments.scan import CalculationScanResultCreate
from tckdb_schemas.literature import LiteratureUploadRequest
from tckdb_schemas.structure_declarations import ActualProtocolDeclaration
from tckdb_schemas.rights import DepositRights
from tckdb_schemas.statmech_declarations import StatmechModelDeclaration, assert_model_pin_keys_declared
from tckdb_schemas.statmech_bits import (
    StatmechSourceCalcIn,
    StatmechTorsionCoordinateIn,
)
from tckdb_schemas.stationary_point import (
    StationaryPointFinding,
    evaluate_species_entry_frequency,
    raise_for_blocking_findings,
    tau_provenance_findings,
)
from tckdb_schemas.hessian_method_assumption import (
    check_calculation_deck_agrees,
    resolve_tau_for_calculation,
)
from tckdb_schemas.structure_declarations import (
    StructureDeterminationDeclaration,
    assert_structure_pin_keys_declared,
)
from tckdb_schemas.thermo import ThermoNASACreate, ThermoPointCreate, ThermoStateFields
from tckdb_schemas.upload_warning import UploadWarning
from tckdb_schemas.workflows.conformer_upload import ElectronicLevelIn
from tckdb_schemas.workflows.transport_upload import TransportUploadPayload


# Field names that are forbidden anywhere in the bundle payload tree.
# The bundle is self-contained — every cross-
# reference is a local string key. A producer accidentally serializing a
# DB FK id (e.g. ``existing_calculation_id`` or ``source_calculation_id``)
# inside ``parameters_json`` would otherwise leak past Pydantic's
# ``extra="forbid"`` because ``parameters_json`` is typed ``dict``.
_FORBIDDEN_DB_ID_FIELDS: frozenset[str] = frozenset(
    {
        "existing_calculation_id",
        "existing_conformer_id",
        "existing_conformer_observation_id",
        "existing_species_entry_id",
        "source_calculation_id",
        "source_conformer_observation_id",
    }
)


def _walk_for_forbidden_fields(value: Any, path: str) -> None:
    """Recursively walk a JSON-like value, rejecting forbidden FK ids.

    Pydantic's ``extra="forbid"`` only catches unknown keys at the model
    boundary; ``parameters_json`` is opaque ``dict``, so a producer could
    embed ``existing_calculation_id`` inside it and bypass the structural
    rejection. This walk closes that gap.
    """
    if isinstance(value, dict):
        for k, v in value.items():
            if k in _FORBIDDEN_DB_ID_FIELDS:
                raise ValueError(
                    f"{path}.{k}: bundle payload must not include database "
                    f"identifier fields (use local string keys instead)."
                )
            _walk_for_forbidden_fields(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, item in enumerate(value):
            _walk_for_forbidden_fields(item, f"{path}[{i}]")


# ---------------------------------------------------------------------------
# Calculation block
# ---------------------------------------------------------------------------


class CalculationDependencyInBundle(SchemaBase):
    """A calculation_dependency edge declared by local keys.

    Auto-creation for additional_calculations → primary opt continues to
    fire (per the backend's calculation_resolution helper). This
    explicit list is for non-auto edges (e.g., an opt restart that
    optimized_from another opt in the same bundle).
    """

    parent_calculation_key: str = Field(min_length=1)
    role: CalculationDependencyRole

    @model_validator(mode="after")
    def refuse_derived_role(self) -> Self:
        """``composite_input`` edges are written from ``composite_result.inputs``, never declared."""
        if self.role == CalculationDependencyRole.composite_input:
            raise CodedValidationError(
                "composite_input_edge_is_derived",
                (
                    "depends_on cannot declare role 'composite_input'. The server writes that edge "
                    "from the assembled composite's composite_result.inputs, one per slot, so an "
                    "edge declared here would be evidence with no slot behind it. Name the "
                    "calculation in composite_result.inputs instead."
                ),
                context={"field": "depends_on", "role": self.role.value},
                message_prefix=False,
            )
        return self


class CalculationInBundle(SchemaBase):
    """One calculation within a conformer's calc list.

    Carries everything the primitive ``CalculationWithResultsPayload``
    carries plus a local ``key``, plus optional ``depends_on`` and
    ``artifacts``. Crucially does NOT carry ``existing_calculation_id``;
    the bundle is self-contained.
    """

    key: str = Field(min_length=1)
    type: CalculationType

    #: Required, except on an ``assembled`` composite (arithmetic over other
    #: calculations of this bundle, run by no program).
    software_release: SoftwareReleaseRef | None = None
    workflow_tool_release: WorkflowToolReleaseRef | None = None
    level_of_theory: LevelOfTheoryRef
    literature: LiteratureUploadRequest | None = None
    execution_environment: ExecutionEnvironmentManifestPayload | None = None
    #: The recipe this calculation actually ran, as the depositor declares it. Omitted: not stated.
    actual_protocol_declaration: ActualProtocolDeclaration | None = None
    #: Whether the program wrote no native output log. See :mod:`tckdb_schemas.output_log_absence`.
    output_log_absence: OutputLogAbsence | None = Field(default=None, description=OUTPUT_LOG_ABSENCE_DESCRIPTION)

    parameters_json: dict | None = None
    parameters: list[CalculationParameterObservation] | None = None
    parameters_parser: ParserStamp | None = None
    parameters_extracted_at: datetime | None = None

    opt_result: OptResultPayload | None = None
    freq_result: FreqResultPayload | None = None
    sp_result: SPResultPayload | None = None
    composite_result: CompositeResultPayload | None = None
    sp_energy_components: list[SPEnergyComponentPayload] = Field(
        default_factory=list, description=SP_ENERGY_COMPONENTS_DESCRIPTION
    )
    irc_result: IRCResultPayload | None = None
    path_search_result: PathSearchResultPayload | None = None
    scan_result: CalculationScanResultCreate | None = None

    wavefunction_diagnostic: WavefunctionDiagnosticPayload | None = None
    spin_diagnostic: SpinDiagnosticPayload | None = None
    scf_stability: SCFStabilityContent | None = None
    hessian: HessianPayload | None = None

    input_geometries: list[GeometryPayload] = Field(
        default_factory=list,
        description=(
            "Geometries this calculation was run on. When empty, the "
            "workflow falls back to the conformer's reference geometry "
            "for calculation types in {freq, sp}; opt skips. List "
            "order maps to input_order = 1, 2, 3, ... in the database."
        ),
    )

    output_geometries: list[OutputGeometryEntry] = Field(
        default_factory=list,
        description=(
            "Geometries this calculation produced or reported. When "
            "empty, the workflow falls back to the conformer's "
            "reference geometry as a single (role=final, output_order=1) "
            "row for calc types in the narrow set {opt}. Freq, sp, "
            "and all other types get zero rows when the producer "
            "leaves this empty. List order maps to output_order = "
            "1, 2, 3, ... in the database."
        ),
    )

    depends_on: list[CalculationDependencyInBundle] = Field(default_factory=list)

    artifacts: list[ArtifactIn] = Field(default_factory=list)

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
    def validate_output_log_absence_agrees_with_artifacts(self) -> Self:
        """A calculation that states no output log was produced does not carry one."""
        check_output_log_absence(self.output_log_absence, [a.kind for a in self.artifacts], location=self.key)
        return self

    @model_validator(mode="after")
    def validate_result_matches_type(self) -> Self:
        """One result block, matching ``type`` (mirrors
        ``CalculationWithResultsPayload.validate_result_matches_type``).

        ``scan_result`` is bundle-only — the primitive
        ``CalculationWithResultsPayload`` does not carry it; the bundle
        workflow persists it via ``persist_calculation_scan`` after the
        calculation row is created.
        """
        allowed = {
            CalculationType.opt: "opt_result",
            CalculationType.freq: "freq_result",
            CalculationType.sp: "sp_result",
            CalculationType.irc: "irc_result",
            CalculationType.path_search: "path_search_result",
            CalculationType.scan: "scan_result",
        }
        allowed_field = allowed.get(self.type)
        for field_name in (
            "opt_result",
            "freq_result",
            "sp_result",
            "irc_result",
            "path_search_result",
            "scan_result",
        ):
            value = getattr(self, field_name)
            if value is not None and field_name != allowed_field:
                raise ValueError(
                    f"Result block '{field_name}' is not allowed for "
                    f"calculation type '{self.type.value}'. "
                    f"Expected '{allowed_field}' or no result."
                )
        assert_composite_calculation_shape(
            self.type,
            self.composite_result,
            level_of_theory=self.level_of_theory,
            software_release=self.software_release,
            output_log_absence=self.output_log_absence,
        )
        return self

    @model_validator(mode="after")
    def validate_sp_energy_components(self) -> Self:
        """Components sit on a single point and agree with its energy."""
        check_sp_energy_components(
            [(c.component, c.value_hartree) for c in self.sp_energy_components],
            calculation_type=self.type,
            electronic_energy_hartree=(
                self.sp_result.electronic_energy_hartree if self.sp_result is not None else None
            ),
        )
        return self

    @model_validator(mode="after")
    def validate_constraints(self) -> Self:
        """Enforce constraint_index uniqueness across this calc.

        Top-level ``constraints`` and ``scan_result.constraints`` share the
        same ``calculation_constraint`` table at persistence time, so
        ``constraint_index`` must be unique across the union of both lists
        within one calculation.
        """
        seen: set[int] = set()
        for source, items in (
            ("constraints", self.constraints),
            (
                "scan_result.constraints",
                self.scan_result.constraints if self.scan_result else [],
            ),
        ):
            for c in items:
                if c.constraint_index in seen:
                    raise ValueError(
                        f"calculation '{self.key}': constraint_index "
                        f"{c.constraint_index} is declared more than once "
                        f"across constraints + scan_result.constraints."
                    )
                seen.add(c.constraint_index)
        return self

    def species_entry_frequency_findings(
        self, kind: StationaryPointKind, *, location: str
    ) -> list[StationaryPointFinding]:
        """Judge this calculation's frequency evidence against a declared species-entry kind.

        The bundle twin of
        :meth:`CalculationWithResultsPayload.species_entry_frequency_findings`:
        same owner, and tau resolved from this calculation's own recorded
        parameters, so a minimum is judged against the protocol that
        produced it.
        """
        if self.freq_result is None:
            return []
        return evaluate_species_entry_frequency(
            kind,
            self.freq_result.n_imag,
            self.freq_result.imag_freq_cm1,
            location=location,
            imaginary_modes=self.freq_result.imaginary_modes(),
            reaction_coordinate_mode_index=(
                self.freq_result.reaction_coordinate_mode_index
            ),
            tau=resolve_tau_for_calculation(self),
        )

    def frequency_completeness_findings(
        self, *, location: str, fallback_xyz_text: str | None = None
    ) -> list[StationaryPointFinding]:
        """Judge whether this calculation's frequency list is the spectrum.

        The bundle twin of
        :meth:`CalculationWithResultsPayload.frequency_completeness_findings`.
        This class re-declares the primitive payload's fields rather than
        inheriting them, so the adapter is re-declared too; the rule it
        adapts to lives once, in
        :mod:`tckdb_schemas.frequency_completeness`.
        """
        if self.freq_result is None or self.freq_result.modes is None:
            return []
        return evaluate_deposited_frequency_list(
            len(self.freq_result.modes),
            input_geometry_xyz_text=(
                self.input_geometries[0].xyz_text
                if self.input_geometries
                else None
            ),
            fallback_xyz_text=fallback_xyz_text,
            location=location,
        )

    @model_validator(mode="after")
    def validate_recorded_hessian_method_matches_input_deck(self) -> Self:
        """A recorded ``freq.hessian_method`` must not contradict the attached deck."""
        check_calculation_deck_agrees(self)
        return self

    @model_validator(mode="after")
    def reject_database_id_fields(self) -> Self:
        """The bundle must not carry DB FK ids.

        Walks ``parameters_json`` recursively to catch FK ids that would
        bypass the model's ``extra="forbid"`` (which only enforces
        structural keys, not opaque ``dict`` payloads).
        """
        if self.parameters_json is not None:
            _walk_for_forbidden_fields(
                self.parameters_json, f"calculation '{self.key}'.parameters_json"
            )
        return self


# ---------------------------------------------------------------------------
# Conformer block
# ---------------------------------------------------------------------------


def require_opt_primary_unless_monatomic(
    primary_type: CalculationType,
    xyz_text: str,
    *,
    subject: str,
    primary_composite_result: object | None = None,
) -> None:
    """Refuse a conformer primary that is not an ``opt``, unless the geometry is one atom.

    An atom has no geometry to optimise: its geometry is a point, and a
    program run on it is a single point. An ``sp`` primary is the honest
    shape, so it is accepted for a geometry of exactly one atom and for
    nothing else.

    The other exception is a ``composite`` primary. A named
    composite method (CBS-QB3, G4, ...) runs its own optimisation as the first
    step of the recipe, so the one program run that produced the conformer's
    geometry is the composite calculation, and calling it an ``opt`` would
    record a job that was not run. The type alone is accepted here; that its
    level of theory is a catalogued named method and that it is a
    ``program_run`` are the server's checks, because they need the catalogue.

    The count is taken from the XYZ the conformer itself carries, the one
    geometry every conformer must have. A geometry that cannot be counted is
    treated as not-an-atom here: the malformed XYZ is refused by the fragment
    that owns that contract, and an unproven atom must not get the exemption.

    Only ``sp`` (on one atom) and ``composite`` are exempt. A ``freq``,
    ``scan`` or any other type is not a conformer's defining calculation, so it is refused.

    :param primary_type: The declared type of the conformer's primary calculation.
    :param xyz_text: The conformer's own geometry.
    :param subject: The field, named as the refusal should read it (``... must be 'opt'``).
    :raises ValueError: for a non-``opt`` primary on anything but a single atom
        (or a ``composite``).
    """
    if primary_type is CalculationType.composite:
        # Only a program-run composite produced the geometry.
        assert_assembled_not_primary(primary_composite_result, subject=subject)  # type: ignore[arg-type]
        return
    if primary_type is CalculationType.opt:
        return
    # The counter reaches no coded refusal (it counts through
    # ``xyz_block_shape`` and returns None for a block it cannot count), so a
    # direct call does not make the producer-contract tracer list
    # ``atom_map_geometry_unparseable`` against this rule.
    n_atoms = atom_count_of_xyz(xyz_text)
    if primary_type is CalculationType.sp and n_atoms == 1:
        return
    if primary_type is CalculationType.sp and n_atoms is not None:
        detail = (
            f" A single-point primary is accepted only for a one-atom geometry; "
            f"this geometry has {n_atoms} atoms."
        )
    else:
        detail = (
            " A single-point primary is accepted only for a geometry of exactly one atom."
        )
    raise ValueError(
        f"{subject} must be 'opt', got '{primary_type.value}'." + detail
        + " A program-run named composite method (type 'composite') that produced the "
        "geometry is also accepted."
    )


class ConformerInBundle(SchemaBase):
    """One conformer with its primary calculation + additional calcs.

    The primary is an ``opt``, with one exception: a conformer whose geometry
    is a single atom may carry an ``sp`` primary instead. See
    :func:`require_opt_primary_unless_monatomic`.
    """

    key: str = Field(min_length=1)
    label: str | None = Field(default=None, max_length=64)
    geometry: GeometryPayload
    primary_calculation: CalculationInBundle
    additional_calculations: list[CalculationInBundle] = Field(default_factory=list)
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
    def validate_primary_is_opt(self) -> Self:
        """Send an ``opt`` as ``primary_calculation``; a single atom sends its ``sp``.

        A species of two or more atoms sends the optimisation that produced
        the conformer's geometry as ``primary_calculation`` with
        ``type: "opt"``. Any other type is refused. A monatomic species has
        no geometry to optimise (its geometry is a point), and the program
        run on it is a single point: send that single point, once, as
        ``primary_calculation`` with ``type: "sp"``, its ``sp_result``, and
        the atom's one-atom XYZ as the conformer ``geometry``. Do not
        relabel it as an ``opt``: no ``opt_result``, no ``converged``, and
        no second copy of the same log and energy under another level of
        theory or program. Link the atom's thermo and statmech source
        calculations to that ``sp`` with role ``sp``; an atom has no ``opt``
        or ``freq`` to link. A ``sp`` primary on a geometry of two or more
        atoms, a geometry that cannot be counted, or a primary of any type
        other than ``opt`` or ``sp`` is refused. A relabelled ``opt`` on an
        atom is still accepted.
        """
        require_opt_primary_unless_monatomic(
            self.primary_calculation.type,
            self.geometry.xyz_text,
            subject="ConformerInBundle.primary_calculation.type",
            primary_composite_result=self.primary_calculation.composite_result,
        )
        return self


# ---------------------------------------------------------------------------
# Thermo block
# ---------------------------------------------------------------------------


class ThermoSourceCalcInBundle(SchemaBase):
    """Thermo → calc link by local key.

    Only ``calculation_key`` is allowed inside a bundle.
    ``existing_calculation_id`` is the primitive-endpoint
    mechanism and is intentionally not present here.
    """

    calculation_key: str = Field(min_length=1)
    role: ThermoCalculationRole


class AppliedEnergyCorrectionInBundle(AppliedEnergyCorrectionUploadPayload):
    """Same shape as the primitive applied-correction payload but with
    bundle-level local-key references.

    The base class's ``source_calculation_key`` already points at a local
    string key; in the bundle context, that key resolves against the
    bundle's global calc-key namespace, not against an inline calcs list
    in the same upload.
    """


class ThermoInBundle(ThermoStateFields):
    """Thermo block within a bundle. Lives at bundle level (one thermo
    per species_entry); references calcs from any conformer via the
    bundle's global calc-key namespace.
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
    note: str | None = None

    nasa: ThermoNASACreate | None = None
    points: list[ThermoPointCreate] = Field(default_factory=list)

    source_calculations: list[ThermoSourceCalcInBundle] = Field(default_factory=list)
    applied_energy_corrections: list[AppliedEnergyCorrectionInBundle] = Field(
        default_factory=list
    )

    # Depositor-declared level of theory the record's energy is claimed
    # to stand at. See ``app.services.calculation_levels`` on the backend
    # for the exact rule. Stored as declared once it passes, and read back as
    # ``levels.declared_energy``.
    energy_level_of_theory: LevelOfTheoryRef | None = None

    @model_validator(mode="after")
    def validate_temperature_range(self) -> Self:
        if (
            self.tmin_k is not None
            and self.tmax_k is not None
            and self.tmin_k > self.tmax_k
        ):
            raise ValueError("tmin_k must be less than or equal to tmax_k.")
        return self

    @model_validator(mode="after")
    def validate_unique_points(self) -> Self:
        temps = [p.temperature_k for p in self.points]
        if len(set(temps)) != len(temps):
            raise ValueError("Thermo points must be unique by temperature_k.")
        return self

    @model_validator(mode="after")
    def validate_unique_source_calculation_pairs(self) -> Self:
        pairs = [(sc.calculation_key, sc.role) for sc in self.source_calculations]
        if len(set(pairs)) != len(pairs):
            raise ValueError(
                "thermo.source_calculations must be unique by "
                "(calculation_key, role)."
            )
        return self

    @model_validator(mode="after")
    def validate_has_scientific_content(self) -> Self:
        has_scalar = (self.h298_kj_mol is not None or self.s298_j_mol_k is not None
                      or self.enthalpy_formation_0k_kj_mol is not None)
        has_nasa = self.nasa is not None
        has_points = bool(self.points)
        if not (has_scalar or has_nasa or has_points):
            raise ValueError(
                "Thermo block must include at least one of: a scalar "
                "thermo value (h298_kj_mol, s298_j_mol_k or enthalpy_formation_0k_kj_mol), a NASA block, "
                "or one or more thermo points."
            )
        return self


# ---------------------------------------------------------------------------
# Transport block
# ---------------------------------------------------------------------------


class TransportSourceCalcInBundle(SchemaBase):
    """Transport -> calc link by local key.

    Same shape and rule as :class:`ThermoSourceCalcInBundle`: only
    ``calculation_key`` is accepted inside a bundle, resolving against the
    bundle's global calculation-key namespace.
    """

    calculation_key: str = Field(min_length=1)
    role: TransportCalculationRole


class TransportInBundle(TransportUploadPayload):
    """Transport block within a bundle.

    One transport record for the bundle's species entry, carrying exactly
    the content of the standalone ``POST /api/v1/uploads/transport``
    payload (:class:`~tckdb_schemas.workflows.transport_upload.TransportUploadPayload`:
    Lennard-Jones ``sigma_angstrom`` / ``epsilon_over_k_k``, dipole,
    polarizability, rotational relaxation, provenance, and the same
    "at least one property, LJ as a pair" validation), plus links to the
    calculations that produced it by local key.

    It attaches to the same species entry as the bundle's thermo and
    statmech. Provenance follows the thermo rule: ``software_release`` and
    ``workflow_tool_release`` are this block's own, and where the block
    names no workflow tool the bundle's ``workflow_tool_release`` fills in.

    Transport is append-only, as on the standalone route: a bundle adds one
    new record each time it is deposited.

    :param source_calculations: Transport -> calculation links by
        bundle-local key and role. Each key must name a calculation this
        bundle declares for the same species entry.
    """

    source_calculations: list[TransportSourceCalcInBundle] = Field(
        default_factory=list
    )

    @model_validator(mode="after")
    def validate_unique_source_calculation_pairs(self) -> Self:
        pairs = [(sc.calculation_key, sc.role) for sc in self.source_calculations]
        if len(set(pairs)) != len(pairs):
            raise ValueError(
                "transport.source_calculations must be unique by "
                "(calculation_key, role)."
            )
        return self


# ---------------------------------------------------------------------------
# Statmech block (inline, one per species_entry)
# ---------------------------------------------------------------------------


#: Statmech → calc link by local key. Mirrors ``ThermoSourceCalcInBundle``:
#: only ``calculation_key`` is accepted inside the bundle,
#: resolving against the bundle's global calc-key namespace. It is an alias
#: for the shared :class:`~tckdb_schemas.statmech_bits.StatmechSourceCalcIn`,
#: because the conformer and standalone-statmech paths express the same
#: link the same way. A bare
#: ``X = SomeClass`` assignment is a variable, not a type, to a type
#: checker -- hence the explicit ``TypeAlias``.
StatmechSourceCalcInBundle: TypeAlias = StatmechSourceCalcIn


class StatmechTorsionInBundle(SchemaBase):
    """One torsional mode in a bundle statmech record.

    Carries the slim metadata (index, symmetry, treatment kind) plus
    optional structured coordinate definitions so producers can persist
    rotor atom quartets through the bundle endpoint without falling back
    to ``/uploads/statmech``. ``coordinates`` is optional: omit it to
    keep current behavior (no ``statmech_torsion_definition`` rows).

    :param torsion_index: One-based torsion index within the record.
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


class StatmechInBundle(SchemaBase):
    """Statistical-mechanics interpretation for the bundle's species.

    One statmech row per ``ComputedSpeciesUploadRequest``. The block
    mirrors computed-reaction's ``BundleStatmechIn`` for shared
    metadata, exposes the unified ``FreqScaleFactorRef`` for frequency
    scale factor linkage, and adds ``source_calculations`` referencing
    bundle-local calc keys (the same pattern thermo uses inside this
    bundle).

    :param scientific_origin: Scientific origin category.
    :param literature: Optional literature provenance.
    :param software_release: Optional software (e.g. analysis code) used
        to compute statmech.
    :param workflow_tool_release: Optional workflow-tool provenance.
    :param external_symmetry: External symmetry number.
    :param optical_isomers: Number of optical isomers (>= 1).
    :param point_group: Optional point-group label.
    :param is_linear: Whether the molecule is linear.
    :param rigid_rotor_kind: Rotational treatment classification.
    :param statmech_treatment: Overall statmech treatment classification.
    :param rotational_constant_a_cm1: First reported principal rotational
        constant (cm^-1), in source-provided order (conventionally
        descending A >= B >= C). Optional.
    :param rotational_constant_b_cm1: Second reported principal rotational
        constant (cm^-1). Optional.
    :param rotational_constant_c_cm1: Third reported principal rotational
        constant (cm^-1). Optional.
    :param freq_scale_factor: Optional unified frequency scale factor
        ref. Resolved via the shared energy-correction-resolution
        service and linked through ``statmech.frequency_scale_factor_id``.
        Using a scale factor here does not produce an
        ``applied_energy_correction`` row.
    :param uses_projected_frequencies: Whether projected frequencies were used.
    :param source_calculations: Statmech → calc links by bundle-local
        calculation key.
    :param electronic_levels: Ordered (energy, degeneracy) pairs for the
        electronic partition function, same shape and validation as
        ``/uploads/statmech`` (``ElectronicLevelIn``). Needed for atoms and
        radicals whose ground term is not S (O, Cl, ...).
    :param torsions: Torsional mode metadata.
    :param energy_level_of_theory: Optional depositor-declared level of
        theory the record's energy is claimed to stand at. Checked
        against the resolved role links, then stored as declared and
        read back as ``levels.declared_energy``.
    :param note: Optional free-text note.
    """

    scientific_origin: ScientificOriginKind = ScientificOriginKind.computed

    literature: LiteratureUploadRequest | None = None
    software_release: SoftwareReleaseRef | None = None
    workflow_tool_release: WorkflowToolReleaseRef | None = None

    external_symmetry: int | None = Field(default=None, ge=1)
    optical_isomers: int | None = Field(default=None, ge=1)
    point_group: str | None = None

    is_linear: bool | None = None
    rigid_rotor_kind: RigidRotorKind | None = None
    statmech_treatment: StatmechTreatmentKind | None = None

    rotational_constant_a_cm1: float | None = Field(default=None, gt=0)
    rotational_constant_b_cm1: float | None = Field(default=None, gt=0)
    rotational_constant_c_cm1: float | None = Field(default=None, gt=0)

    freq_scale_factor: FreqScaleFactorRef | None = None
    uses_projected_frequencies: bool | None = None

    source_calculations: list[StatmechSourceCalcInBundle] = Field(default_factory=list)
    torsions: list[StatmechTorsionInBundle] = Field(default_factory=list)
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
    def validate_unique_torsion_indices(self) -> Self:
        indices = [t.torsion_index for t in self.torsions]
        if len(set(indices)) != len(indices):
            raise ValueError(
                "Statmech torsion_index values must be unique within the bundle."
            )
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
# Top-level request
# ---------------------------------------------------------------------------


class ComputedSpeciesUploadRequest(ArtifactCarryingRequest):
    """Bundle upload payload for one computed species result.

    ``workflow_tool_release`` is the bundle-level default: the thermo,
    statmech and transport blocks fall back to it when they name no
    workflow tool of their own, and a block that names one overrides it. That is the same
    precedence ``ComputedReactionUploadRequest`` has always applied to
    its ``literature`` / ``analysis_software_release`` /
    ``workflow_tool_release`` trio.

    ``note`` is **not** persisted by this route. It is recorded here so
    the omission is stated rather than discovered: the bundle has no row
    of its own to carry a bundle-level note.
    """

    # A minimal valid payload. Published as the JSON Schema's ``examples``, in
    # the OpenAPI document, and in the producer contract, which validates it
    # against this model on every generation (generate_producer_contract.py).
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "species_entry": {
                        "smiles": "O",
                        "charge": 0,
                        "multiplicity": 1
                    },
                    "conformers": [
                        {
                            "key": "conf0",
                            "geometry": {
                                "xyz_text": "3\nwater\nO 0.000000 0.000000 0.117300\nH 0.000000 0.757200 -0.469200\nH 0.000000 -0.757200 -0.469200"
                            },
                            "primary_calculation": {
                                "key": "opt0",
                                "type": "opt",
                                "software_release": {
                                    "name": "Gaussian",
                                    "version": "16"
                                },
                                "level_of_theory": {
                                    "method": "wb97xd",
                                    "basis": "def2-tzvp"
                                }
                            }
                        }
                    ]
                }
            ]
        },
    )

    species_entry: SpeciesEntryIdentityPayload

    conformers: list[ConformerInBundle] = Field(min_length=1)
    thermo: ThermoInBundle | None = None
    statmech: StatmechInBundle | None = None
    transport: TransportInBundle | None = None

    # Deposit-time license agreement; see ``tckdb_schemas.rights``. Optional
    # so existing clients keep working -- absence bites at release time.
    rights: DepositRights | None = None

    applied_energy_corrections: list[AppliedEnergyCorrectionInBundle] = Field(
        default_factory=list,
        description=(
            "Applied energy corrections targeting the bundle's species "
            "entry (one bundle = one species entry). Use this for "
            "scheme-backed corrections such as AEC totals "
            "(application_role=aec_total) and BAC totals "
            "(application_role=bac_total). Frequency-scale-factor "
            "corrections still belong on thermo/statmech blocks where "
            "their source calc lives. ``source_conformer_key`` resolves "
            "against this bundle's conformer keys."
        ),
    )

    workflow_tool_release: WorkflowToolReleaseRef | None = Field(
        default=None,
        description=(
            "Bundle-level workflow-tool provenance. Used as the default "
            "for the thermo, statmech and transport blocks; a value on "
            "any of those overrides it."
        ),
    )
    note: str | None = Field(
        default=None,
        description=(
            "Free-text note about the bundle. Accepted and validated but "
            "not persisted: there is no bundle-level row to carry it."
        ),
    )

    @model_validator(mode="after")
    def validate_unique_conformer_keys(self) -> Self:
        keys = [c.key for c in self.conformers]
        if len(set(keys)) != len(keys):
            raise ValueError("conformers must have unique keys.")
        return self

    @model_validator(mode="after")
    def validate_unique_calculation_keys_global(self) -> Self:
        """Calc keys are GLOBAL across the bundle.

        Thermo source links and applied-correction source links reference
        any calc from any conformer; per-conformer scoping would force
        every reference to be a (conformer_key, calculation_key) tuple.
        Producers that want disambiguation can prefix keys
        (``conf0_opt``, ``conf1_opt``).
        """
        all_keys = self._all_calc_keys_list()
        if len(set(all_keys)) != len(all_keys):
            raise ValueError("calculation keys must be unique across the bundle.")
        return self

    @model_validator(mode="after")
    def validate_structure_determination_keys_resolve(self) -> Self:
        """Every calculation a determination pins by key is declared in this bundle."""
        declared = set(self._all_calc_keys_list())
        for conformer in self.conformers:
            assert_structure_pin_keys_declared(conformer.structure_determinations, declared)
        return self

    @model_validator(mode="after")
    def validate_dependency_keys_resolve(self) -> Self:
        """Every ``depends_on`` edge must name a calculation this bundle declares.

        Answers with the same code and the same ``context`` keys as
        ``app.workflows.computed_species``'s seam does for the identical
        mistake, so a depositor cannot tell which layer caught them.
        """
        defined = self._all_calc_keys()
        for conf in self.conformers:
            for calc in (conf.primary_calculation, *conf.additional_calculations):
                for dep in calc.depends_on:
                    if dep.parent_calculation_key not in defined:
                        raise undeclared_key_error(
                            W_CALCULATION_KEY_UNDECLARED,
                            f"calculation '{calc.key}' depends_on undefined "
                            f"calculation_key '{dep.parent_calculation_key}'.",
                            field=(
                                f"calculations[{calc.key!r}].depends_on."
                                f"parent_calculation_key"
                            ),
                            key=dep.parent_calculation_key,
                            declared=defined,
                        )
        edges: dict[str, list[str]] = {}
        for conf in self.conformers:
            for calc in (conf.primary_calculation, *conf.additional_calculations):
                edges.setdefault(calc.key, []).extend(d.parent_calculation_key for d in calc.depends_on)
        cycle = find_dependency_cycle(edges)
        if cycle is not None:
            raise ValueError(dependency_cycle_message(cycle))
        return self

    def stationary_point_findings(self) -> list[StationaryPointFinding]:
        """Judge the bundle's declared kind against its own frequency evidence.

        One bundle is one species entry, and every calculation in it is
        scoped to that entry, so the request is the right owner here —
        unlike the computed-reaction bundle, which also carries a
        transition state and therefore judges per entity.
        """
        kind = self.species_entry.species_entry_kind
        findings: list[StationaryPointFinding] = []
        for conf in self.conformers:
            # A conformer whose primary optimisation states constraints sits at a constrained point, not at a
            # stationary point of the molecule: the minimum rule does not judge any of its frequencies.
            constrained = is_constrained_primary(conf.primary_calculation, conf.additional_calculations)
            for calc in (conf.primary_calculation, *conf.additional_calculations):
                if calc.freq_result is None:
                    continue
                location = (
                    f"conformers[{conf.key!r}].calculations"
                    f"[{calc.key!r}].freq_result"
                )
                frequency_findings = calc.species_entry_frequency_findings(
                    kind, location=location
                )
                findings.extend(
                    tau_provenance_findings(frequency_findings)
                    if constrained
                    else frequency_findings
                )
                findings.extend(
                    calc.frequency_completeness_findings(
                        location=f"{location}.modes",
                        fallback_xyz_text=conf.geometry.xyz_text,
                    )
                )
        return findings

    @model_validator(mode="after")
    def validate_n_imag_matches_species_entry_kind(self) -> Self:
        """Refuse frequency evidence that contradicts the declared kind.

        Definitional, therefore blocking.
        """
        raise_for_blocking_findings(self.stationary_point_findings())
        return self

    @model_validator(mode="after")
    def validate_thermo_source_keys_resolve(self) -> Self:
        if self.thermo is None:
            return self
        defined = self._all_calc_keys()
        for index, sc in enumerate(self.thermo.source_calculations):
            if sc.calculation_key not in defined:
                raise undeclared_key_error(
                    W_CALCULATION_KEY_UNDECLARED,
                    f"thermo.source_calculations references undefined "
                    f"calculation_key '{sc.calculation_key}'.",
                    field=f"thermo.source_calculations[{index}].calculation_key",
                    key=sc.calculation_key,
                    declared=defined,
                )
        for i, ac in enumerate(self.thermo.applied_energy_corrections):
            if (
                ac.source_calculation_key is not None
                and ac.source_calculation_key not in defined
            ):
                # An applied correction's source keeps its own older code:
                # the same field also accepts a conformer key, and one
                # repair should not become two because of which kind of
                # name the depositor reached for.
                raise undeclared_key_error(
                    W_APPLIED_CORRECTION_SOURCE_KEY_UNDECLARED,
                    f"thermo.applied_energy_corrections[{i}].source_calculation_key "
                    f"references undefined calculation_key "
                    f"'{ac.source_calculation_key}'.",
                    field=(
                        f"thermo.applied_energy_corrections[{i}]."
                        f"source_calculation_key"
                    ),
                    key=ac.source_calculation_key,
                    declared=defined,
                )
        return self

    @model_validator(mode="after")
    def validate_thermo_declaration_keys_resolve(self) -> Self:
        """The thermo target's conformer and the protocol's calculations must be declared in this bundle."""
        if self.thermo is None:
            return self
        target = self.thermo.thermodynamic_target
        if target is not None and target.conformer_key is not None:
            conformer_keys = {conf.key for conf in self.conformers}
            if target.conformer_key not in conformer_keys:
                raise undeclared_key_error(
                    W_CONFORMER_KEY_UNDECLARED,
                    f"thermo.thermodynamic_target.conformer_key "
                    f"'{target.conformer_key}' does not reference a conformer "
                    f"declared in this bundle.",
                    field="thermo.thermodynamic_target.conformer_key",
                    key=target.conformer_key,
                    declared=conformer_keys,
                )
        if self.thermo.protocol is not None:
            defined = self._all_calc_keys()
            for index, ref in enumerate(self.thermo.protocol.supporting_calculations):
                if ref.calculation_key is not None and ref.calculation_key not in defined:
                    raise undeclared_key_error(
                        W_CALCULATION_KEY_UNDECLARED,
                        f"thermo.protocol.supporting_calculations references undefined "
                        f"calculation_key '{ref.calculation_key}'.",
                        field=(
                            f"thermo.protocol.supporting_calculations[{index}]"
                            f".calculation_key"
                        ),
                        key=ref.calculation_key,
                        declared=defined,
                    )
        return self

    @model_validator(mode="after")
    def validate_statmech_source_keys_resolve(self) -> Self:
        if self.statmech is None:
            return self
        defined = self._all_calc_keys()
        for index, sc in enumerate(self.statmech.source_calculations):
            if sc.calculation_key not in defined:
                raise undeclared_key_error(
                    W_CALCULATION_KEY_UNDECLARED,
                    f"statmech.source_calculations references undefined "
                    f"calculation_key '{sc.calculation_key}'.",
                    field=f"statmech.source_calculations[{index}].calculation_key",
                    key=sc.calculation_key,
                    declared=defined,
                )
        assert_model_pin_keys_declared(self.statmech.model_declaration, set(defined))
        return self

    @model_validator(mode="after")
    def validate_transport_source_keys_resolve(self) -> Self:
        if self.transport is None:
            return self
        defined = self._all_calc_keys()
        for index, sc in enumerate(self.transport.source_calculations):
            if sc.calculation_key not in defined:
                raise undeclared_key_error(
                    W_CALCULATION_KEY_UNDECLARED,
                    f"transport.source_calculations references undefined "
                    f"calculation_key '{sc.calculation_key}'.",
                    field=f"transport.source_calculations[{index}].calculation_key",
                    key=sc.calculation_key,
                    declared=defined,
                )
        return self

    @model_validator(mode="after")
    def validate_scf_stability_source_keys_resolve(self) -> Self:
        """``scf_stability.source_calculation_key`` must name a usable job.

        Every calculation in this bundle belongs to the one species entry, so
        the ownership rule is vacuous here. What is checked: the key is declared,
        it is not the carrier itself, the job is on the same conformer as the
        carrier, and no chain of keys closes into a cycle.
        """
        defined = self._all_calc_keys()
        conformer_of: dict[str, str] = {}
        for conf in self.conformers:
            for calc in (conf.primary_calculation, *conf.additional_calculations):
                conformer_of[calc.key] = conf.key
        links: dict[str, str] = {}
        for conf in self.conformers:
            for calc in (conf.primary_calculation, *conf.additional_calculations):
                stability = calc.scf_stability
                if stability is None or stability.source_calculation_key is None:
                    continue
                key = stability.source_calculation_key
                field = (
                    f"calculations[{calc.key!r}].scf_stability."
                    f"source_calculation_key"
                )
                if key == calc.key:
                    raise ValueError(
                        f"calculation '{calc.key}' scf_stability."
                        f"source_calculation_key names the calculation "
                        f"itself; omit it when this calculation measured "
                        f"the stability."
                    )
                if key not in defined:
                    raise undeclared_key_error(
                        W_CALCULATION_KEY_UNDECLARED,
                        f"calculation '{calc.key}' scf_stability."
                        f"source_calculation_key references undefined "
                        f"calculation_key '{key}'.",
                        field=field,
                        key=key,
                        declared=defined,
                    )
                if conformer_of[key] != conf.key:
                    raise scf_source_geometry_error(
                        field=field, key=key, carrier_key=calc.key
                    )
                links[calc.key] = key
        cycle = find_scf_source_cycle(links)
        if cycle is not None:
            raise scf_source_cycle_error(cycle)
        return self

    @model_validator(mode="after")
    def validate_statmech_torsion_scan_keys_resolve(self) -> Self:
        if self.statmech is None:
            return self
        keys_to_types = self._all_calc_keys_to_types()
        for i, t in enumerate(self.statmech.torsions):
            key = t.source_scan_calculation_key
            if key is None:
                continue
            if key not in keys_to_types:
                raise undeclared_key_error(
                    W_CALCULATION_KEY_UNDECLARED,
                    f"statmech.torsions[{i}].source_scan_calculation_key "
                    f"'{key}' references undefined calculation_key.",
                    field=(
                        f"statmech.torsions[{i}].source_scan_calculation_key"
                    ),
                    key=key,
                    declared=keys_to_types,
                )
            # Deliberately *not* an undeclared-key refusal: the key names a
            # calculation this bundle really declares, and the repair is to
            # point at a different one (or to change that job's type). A
            # different mistake gets a different code -- here, none, because
            # no seam offers a better answer for it.
            if keys_to_types[key] != CalculationType.scan:
                raise ValueError(
                    f"statmech.torsions[{i}].source_scan_calculation_key "
                    f"'{key}' must reference a scan-type calculation."
                )
        return self

    @model_validator(mode="after")
    def validate_top_level_applied_correction_source_keys_resolve(self) -> Self:
        """Top-level applied corrections may reference any calc in the
        bundle's global calc-key namespace (mirrors the thermo path)."""
        if not self.applied_energy_corrections:
            return self
        defined = self._all_calc_keys()
        for i, ac in enumerate(self.applied_energy_corrections):
            if (
                ac.source_calculation_key is not None
                and ac.source_calculation_key not in defined
            ):
                raise undeclared_key_error(
                    W_APPLIED_CORRECTION_SOURCE_KEY_UNDECLARED,
                    f"applied_energy_corrections[{i}].source_calculation_key "
                    f"references undefined calculation_key "
                    f"'{ac.source_calculation_key}'.",
                    field=(
                        f"applied_energy_corrections[{i}]."
                        f"source_calculation_key"
                    ),
                    key=ac.source_calculation_key,
                    declared=defined,
                )
        return self

    def _all_calc_keys_list(self) -> list[str]:
        keys: list[str] = []
        for conf in self.conformers:
            keys.append(conf.primary_calculation.key)
            keys.extend(c.key for c in conf.additional_calculations)
        return keys

    def _all_calc_keys(self) -> set[str]:
        return set(self._all_calc_keys_list())

    def _all_calc_keys_to_types(self) -> dict[str, CalculationType]:
        out: dict[str, CalculationType] = {}
        for conf in self.conformers:
            out[conf.primary_calculation.key] = conf.primary_calculation.type
            for c in conf.additional_calculations:
                out[c.key] = c.type
        return out


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------


class CalculationUploadRefInBundle(SchemaBase):
    """Bundle-flavored CalculationUploadRef carrying the local key plus
    the assigned id."""

    key: str
    calculation_id: int
    #: The ``calc_`` ref of the same calculation; name it in later requests.
    calculation_ref: str | None = None
    type: CalculationType
    role: Literal["primary", "additional"]


class ConformerUploadRefInBundle(SchemaBase):
    """Per-conformer ref in the bundle response."""

    key: str
    conformer_group_id: int
    conformer_observation_id: int
    primary_calculation: CalculationUploadRefInBundle
    additional_calculations: list[CalculationUploadRefInBundle] = Field(
        default_factory=list
    )


class ThermoUploadRefInBundle(SchemaBase):
    thermo_id: int


class StatmechUploadRefInBundle(SchemaBase):
    statmech_id: int


class TransportUploadRefInBundle(SchemaBase):
    transport_id: int
    #: The ``trn_`` ref of the same record; name it in later requests.
    transport_ref: str | None = None


class ComputedSpeciesUploadResult(BaseModel):
    species_entry_id: int
    type: str = "computed_species"
    submission_id: int | None = None
    #: The ``sub_`` ref of the same submission; name it in later requests.
    submission_ref: str | None = None
    conformers: list[ConformerUploadRefInBundle]
    thermo: ThermoUploadRefInBundle | None = None
    statmech: StatmechUploadRefInBundle | None = None
    transport: TransportUploadRefInBundle | None = None
    warnings: list[UploadWarning] = []
