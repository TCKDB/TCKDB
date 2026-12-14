"""Workflow-facing upload schema for pressure-dependent reaction networks.

This is the unified "big payload" schema. A single request contains:
- Species with conformers, geometries, and calculations
- Transition states with geometries and calculations
- Micro reactions (elementary steps)
- Network states and channels (topology)
- Master-equation solve configuration with source calculation references

All nested objects use local string keys so the backend can wire FK
relationships without exposing database IDs in the user-facing API.

Key uniqueness rules:
- Calculation keys and geometry keys are globally unique across the entire request.
- Species, state, reaction, and TS keys are unique within their own collections
  but may overlap across collections (different namespaces).

This schema expects one connected network component — disconnected subnetworks
are rejected when channels are explicitly provided.
"""

import math
from typing import Literal, Self

from pydantic import ConfigDict, Field, StrictBool, field_validator, model_validator

from app.db.models.common import (
    ArrheniusAUnits,
    CalculationType,
    EnergyCorrectionConvention,
    EnergyZeroConvention,
    NetworkChannelKind,
    NetworkChannelMechanism,
    NetworkChannelRateTreatment,
    NetworkEnergyTransferScope,
    NetworkKineticsModelKind,
    NetworkSolveCalculationRole,
    NetworkSolveKind,
    NetworkSolveMethod,
    PressureUnit,
    ScientificOriginKind,
    TemperatureUnit,
)
from app.schemas.common import SchemaBase
from app.schemas.fragments.artifact import ArtifactCarryingRequest, ArtifactIn
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
from app.schemas.fragments.refs import (
    SoftwareReleaseRef,
    WorkflowToolReleaseRef,
)
from app.schemas.reaction_family import check_reaction_family_statement

# Re-exported for backwards compatibility — ArtifactIn now lives in
# app/schemas/fragments/artifact.py.
__all__ = ("ArtifactIn",)
from tckdb_schemas.bundle_source_rules import (
    assert_calculation_geometry_matches_conformer,
    assert_conformer_primaries_agree,
    assert_transition_state_calculations_unanchored,
    conformer_key_by_unique_geometry_key,
)
from tckdb_schemas.coded_error import CodedValidationError
from tckdb_schemas.enums import CalculationType as PayloadCalculationType
from tckdb_schemas.fragments.calculation import SCFStabilityBase
from tckdb_schemas.fragments.kinetics_arrhenius import (
    A_UNIT_FACTORS,
    ArrheniusSumGroup,
    ArrheniusTerm,
    judge_arrhenius_sums,
    summed_arrhenius_a_refusal,
)
from tckdb_schemas.fragments.kinetics_bath_gas import check_bath_gas_mole_fraction_sum
from tckdb_schemas.fragments.kinetics_evidence import (
    ENERGY_CORRECTION_CONVENTION_DESCRIPTION,
    ENERGY_ZERO_CONVENTION_DESCRIPTION,
)
from tckdb_schemas.fragments.ts_validation_evidence import (
    TransitionStateValidationEvidenceIn,
    validate_ts_evidence_set,
)
from tckdb_schemas.local_key_codes import (
    W_CALCULATION_KEY_UNDECLARED,
    W_CONFORMER_KEY_UNDECLARED,
    W_GEOMETRY_KEY_UNRESOLVED,
    W_MICRO_REACTION_KEY_UNDECLARED,
    W_NETWORK_CHANNEL_KEY_UNDECLARED,
    W_NETWORK_STATE_KEY_UNDECLARED,
    W_SPECIES_KEY_UNDECLARED,
    W_TRANSITION_STATE_KEY_UNDECLARED,
    undeclared_key_error,
)
from tckdb_schemas.network_channel_kind import W_NETWORK_CHANNEL_KIND_MISMATCH, derive_channel_kind
from tckdb_schemas.network_declarations import (
    W_NETWORK_DECLARATION_INVALID,
    NetworkBarrierBasis,
    NetworkDeterminationDeclaration,
    NetworkFitOrigin,
    NetworkProtocolDeclaration,
    NetworkReductionMethod,
    NetworkRepresentationDeclaration,
    NetworkTargetDeclaration,
    NetworkValidationDeclaration,
    network_declaration_error,
)
from tckdb_schemas.rights import DepositRights
from tckdb_schemas.shared.calculation_in import (
    CalculationIn,
    GeometryIn,
    calculation_in_to_with_results_payload,
    frequency_completeness_findings,
    species_entry_frequency_findings,
    transition_state_frequency_findings,
)
from tckdb_schemas.stationary_point import (
    StationaryPointFinding,
    raise_for_blocking_findings,
)
from tckdb_schemas.workflows.computed_species_upload import (
    StatmechInBundle,
    require_opt_primary_unless_monatomic,
)

from app.schemas.utils import normalize_optional_text, normalize_required_text
from app.schemas.workflows.literature_upload import LiteratureUploadRequest
from app.schemas.workflows.transport_upload import TransportUploadPayload

#: The order of a rate coefficient, from its units (molecularity of the source state).
_ORDER_BY_UNITS = {
    "per_s": 1,
    "cm3_mol_s": 2,
    "cm3_molecule_s": 2,
    "m3_mol_s": 2,
    "cm6_mol2_s": 3,
    "cm6_molecule2_s": 3,
    "m6_mol2_s": 3,
}
#: Correction conventions that already include the zero-point energy: a classical electronic barrier basis
#: contradicts them.
_ZPE_INCLUDING_CONVENTIONS = frozenset(
    {
        EnergyCorrectionConvention.electronic_plus_zpe,
        EnergyCorrectionConvention.atom_and_bond_corrected,
        EnergyCorrectionConvention.thermal_enthalpy_298k,
    }
)

#: ``solve.channel_treatments[]`` names a channel path the upload does not declare.
W_NETWORK_CHANNEL_TREATMENT_PATH_UNDECLARED = "network_channel_treatment_path_undeclared"
#: An ``inverse_laplace_transform`` treatment cites no ``high_pressure_kinetics_ref``.
W_NETWORK_CHANNEL_ILT_KINETICS_REQUIRED = "network_channel_ilt_kinetics_required"
#: A treatment other than ``inverse_laplace_transform`` cites a ``high_pressure_kinetics_ref``.
W_NETWORK_CHANNEL_HIGH_PRESSURE_KINETICS_WITHOUT_ILT = "network_channel_high_pressure_kinetics_without_ilt"
#: A tabulated point has a temperature, pressure or rate that is not finite and greater than zero.
W_NETWORK_TABLE_POINT_NOT_POSITIVE_FINITE = "network_table_point_not_positive_finite"
#: A point of a table lies outside the temperature or pressure range the table states for itself.
W_NETWORK_TABLE_POINT_OUTSIDE_STATED_RANGE = "network_table_point_outside_stated_range"
#: Two points of one table share a temperature and a pressure.
W_NETWORK_TABLE_POINT_DUPLICATE = "network_table_point_duplicate"
#: A table states no ``rate_units``.
W_NETWORK_TABLE_RATE_UNITS_MISSING = "network_table_rate_units_missing"
#: A table's ``rate_units`` are of another order than the channel's source state.
W_NETWORK_TABLE_RATE_UNITS_CONTRADICT_ORDER = "network_table_rate_units_contradict_order"
#: A table states a pressure or temperature unit other than bar and kelvin, the units its points are in.
W_NETWORK_TABLE_AXIS_UNITS_NOT_BAR_KELVIN = "network_table_axis_units_not_bar_kelvin"
#: A table declares ``fit_origin: refit``; a table is not fitted.
W_NETWORK_TABLE_ORIGIN_REFIT = "network_table_origin_refit"
#: A computed solve names no ``software_release``, or one with no ``version``.
W_NETWORK_SOLVE_SOFTWARE_MISSING = "network_solve_software_missing"
#: A computed solve states no ``me_method``.
W_NETWORK_SOLVE_METHOD_MISSING = "network_solve_method_missing"
#: A computed solve states no ``bath_gas``.
W_NETWORK_SOLVE_BATH_GAS_MISSING = "network_solve_bath_gas_missing"
#: ``me_method`` is ``other`` and the solve has no ``note`` saying which method.
W_NETWORK_SOLVE_METHOD_NOTE_MISSING = "network_solve_method_note_missing"

#: The ``me_method`` tokens each ``protocol.reduction_method`` agrees with. ``inverse_laplace`` is a channel's rate
#: treatment and names no master-equation method, so it is compared with nothing.
_METHODS_OF_REDUCTION: dict[NetworkReductionMethod, frozenset[NetworkSolveMethod]] = {
    NetworkReductionMethod.modified_strong_collision: frozenset({NetworkSolveMethod.modified_strong_collision}),
    NetworkReductionMethod.reservoir_state: frozenset({NetworkSolveMethod.reservoir_state}),
    NetworkReductionMethod.chemically_significant_eigenvalues: frozenset(
        {NetworkSolveMethod.chemically_significant_eigenvalues}
    ),
    NetworkReductionMethod.other: frozenset({NetworkSolveMethod.simulation_least_squares, NetworkSolveMethod.other}),
}

# ---------------------------------------------------------------------------
# Species
# ---------------------------------------------------------------------------


class NetworkCalculationIn(CalculationIn):
    """A calculation on the pressure-dependent network route.

    The shared calculation payload minus the one field this route cannot honour:
    ``scf_stability`` here is :class:`SCFStabilityBase`, with no
    ``source_calculation_key``. The route persists the block but has no pass that
    links the measuring job, so advertising the key (the contract is rendered from
    this model) would be a promise it breaks; a payload that sends it is refused
    as an unknown field.
    """

    scf_stability: SCFStabilityBase | None = None  # type: ignore[assignment]


class ConformerIn(SchemaBase):
    """A conformer for a species, with its geometry and optimization calculation.

    :param key: Local key for this conformer.
    :param geometry: Geometry payload with a reusable key.
    :param calculation: The optimization calculation that produced this conformer.
        Must have ``type == "opt"``, except for a one-atom geometry, whose
        primary may be its ``sp``.
    :param scientific_origin: Scientific origin for the conformer observation.
    :param label: Optional user hint carried with the upload; basin dedupe still
        happens at the conformer-group layer.
    :param note: Optional note on the conformer observation.

    Each payload item creates one new ``conformer_observation`` row. Matching an
    existing basin reuses the ``conformer_group`` only.

    A species of two or more atoms sends the optimisation that produced the
    geometry as ``calculation``, with ``type: "opt"``. A single atom has no
    geometry to optimise: send the single point that ran, once, as
    ``calculation`` with ``type: "sp"`` and ``sp_electronic_energy_hartree``,
    with the atom's one-atom XYZ as ``geometry``. Do not relabel it as an
    ``opt``, and do not send a second copy of the same log and energy. Link the
    atom's statmech source calculations to that ``sp`` with role ``sp``, and
    name it in the solve's ``source_calculations`` and ``state_energies``; an
    atom has no ``opt`` or ``freq`` to link. A ``sp`` primary on a geometry of
    two or more atoms, a geometry that cannot be counted, or a primary of any
    type other than ``opt`` or ``sp`` is refused. A relabelled ``opt`` on an
    atom is still accepted.
    """

    key: str = Field(min_length=1)
    geometry: GeometryIn
    calculation: NetworkCalculationIn
    scientific_origin: ScientificOriginKind = ScientificOriginKind.computed
    label: str | None = None
    note: str | None = None

    @model_validator(mode="after")
    def normalize_text(self) -> Self:
        self.label = normalize_optional_text(self.label)
        self.note = normalize_optional_text(self.note)
        return self

    @model_validator(mode="after")
    def validate_primary_calc_is_opt(self) -> Self:
        """Send an ``opt`` as a conformer's ``calculation``; a single atom sends its ``sp``.

        The same rule as the computed-species and computed-reaction bundles,
        taken from the one helper they share: an atom has no
        geometry to optimise, so its honest primary is the single point that
        ran, once, with the atom's one-atom XYZ as the conformer geometry. An
        ``sp`` on two or more atoms, an uncountable geometry, or any type other
        than ``opt``/``sp`` is refused. A relabelled ``opt`` on an atom is still
        accepted.
        """
        require_opt_primary_unless_monatomic(
            self.calculation.type,
            self.geometry.xyz_text,
            subject=f"Conformer '{self.key}' primary calculation type",
        )
        return self


class NetworkSpeciesIn(SchemaBase):
    """A species defined within this network upload.

    :param key: Local key used to reference this species elsewhere in the payload.
    :param species_entry: Species-entry identity payload to resolve or create.
    :param label: Optional human-readable display label.
    :param conformers: Optional conformer uploads (geometry + opt calculation).
    :param calculations: Additional calculations on this species (sp, freq, etc.).
        Their ``geometry_key``, when given, must point to one of this
        species's conformer geometries -- it names the geometry the
        calculation ran on.

        Anchoring is ``conformer_key``'s job. See
        ``app.services.conformer_anchoring``.

        When a calculation states both keys they must name the same conformer:
        a ``geometry_key`` that belongs to another conformer than the
        ``conformer_key`` is refused (``calculation_geometry_conformer_mismatch``),
        and neither key is trusted over the other.
    :param statmech: Optional statistical-mechanics interpretation for this
        species (external symmetry, optical isomers, hindered rotors, etc.).
        Reuses the bundle's statmech payload; ``source_calculations`` reference
        calculation keys defined anywhere in this request.
    """

    key: str = Field(min_length=1)
    species_entry: SpeciesEntryIdentityPayload
    label: str | None = None
    conformers: list[ConformerIn] = Field(default_factory=list)
    calculations: list[NetworkCalculationIn] = Field(default_factory=list)
    transport: TransportUploadPayload | None = None
    statmech: StatmechInBundle | None = None

    @model_validator(mode="after")
    def normalize_text(self) -> Self:
        self.label = normalize_optional_text(self.label)
        return self

    @model_validator(mode="after")
    def validate_species_calc_geometry_key(self) -> Self:
        """Species-level non-opt calculations must specify geometry_key."""
        for calc in self.calculations:
            if calc.type != CalculationType.opt and calc.geometry_key is None:
                raise ValueError(
                    f"Species '{self.key}' calculation '{calc.key}' "
                    f"(type={calc.type.value}) requires geometry_key."
                )
        return self

    @model_validator(mode="after")
    def validate_species_calc_conformer_keys(self) -> Self:
        """Require a calculation's ``conformer_key`` to name one of this species's conformers.

        The same refusal, code and context as the computed-reaction bundle's
        ``validate_calc_conformer_keys``. Both routes resolve the anchor
        through one seam now, so they must also refuse the same mistake the
        same way -- the two copies of the anchoring helper diverging is the
        failure this whole change exists to close.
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
    def validate_species_calc_geometry_belongs_to_conformer(self) -> Self:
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
    def validate_species_calc_geometry_agrees_with_conformer(self) -> Self:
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
        """Judge this well's declared kind against its own frequency evidence.

        A network well is a species entry like any other. Its transition
        states live in separate ``TransitionStateIn`` blocks and are
        judged there, which is why this sits on the species model rather
        than on the request: a request-level scan would count the TS's
        single imaginary mode against a well.
        """
        kind = self.species_entry.species_entry_kind
        xyz_by_geometry_key = {
            conformer.geometry.key: conformer.geometry.xyz_text
            for conformer in self.conformers
        }
        findings: list[StationaryPointFinding] = []
        for conformer in self.conformers:
            location = (
                f"species[{self.key!r}].conformers[{conformer.key!r}]"
                f".calculation[{conformer.calculation.key!r}]"
            )
            findings.extend(
                species_entry_frequency_findings(
                    conformer.calculation, kind, location=location
                )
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
            findings.extend(
                species_entry_frequency_findings(calc, kind, location=location)
            )
            findings.extend(
                frequency_completeness_findings(
                    calc,
                    location=f"{location}.freq_frequencies_cm1",
                    xyz_text=xyz_by_geometry_key.get(calc.geometry_key or ""),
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


# ---------------------------------------------------------------------------
# Transition states
# ---------------------------------------------------------------------------


class TransitionStateIn(SchemaBase):
    """A transition state for one micro reaction.

    :param key: Local key for this transition state.
    :param micro_reaction_key: Local key referencing a micro reaction.
    :param charge: Net charge of the TS structure.
    :param multiplicity: Spin multiplicity.
    :param geometry: Geometry of the saddle point (with a reusable key).
    :param calculation: The optimization calculation that produced this TS geometry.
    :param calculations: Additional calculations on this TS (freq, sp, irc).
    :param label: Optional human-readable label.
    :param note: Optional note.
    """

    key: str = Field(min_length=1)
    micro_reaction_key: str = Field(min_length=1)
    charge: int
    multiplicity: int = Field(ge=1)
    geometry: GeometryIn
    calculation: NetworkCalculationIn
    calculations: list[NetworkCalculationIn] = Field(default_factory=list)
    statmech: StatmechInBundle | None = None
    validation_evidence: list["TransitionStateValidationEvidenceIn"] = Field(
        default_factory=list,
        description=(
            "Structured validation evidence, at most one record per kind. "
            "kind='irc' is evidence the saddle point connects the declared "
            "endpoints: optional but strongly recommended, since a deposit "
            "without a passing one succeeds and returns a "
            "'transition_state_missing_irc_evidence' upload warning. "
            "source_calculation_key resolves within this transition state's "
            "calculation namespace and must name an irc-type calculation "
            "(a freq-type one for kind='imaginary_mode'). kind='energy_ordering' "
            "names a source calculation per compared energy: the saddle "
            "point's own, or the participant species' own."
        ),
    )
    label: str | None = None
    note: str | None = None

    @model_validator(mode="after")
    def normalize_text(self) -> Self:
        self.label = normalize_optional_text(self.label)
        self.note = normalize_optional_text(self.note)
        return self

    @model_validator(mode="after")
    def validate_primary_calc_is_opt(self) -> Self:
        if self.calculation.type != CalculationType.opt:
            raise ValueError(
                f"Transition state '{self.key}' primary calculation must be "
                f"type 'opt', got '{self.calculation.type.value}'."
            )
        return self

    def stationary_point_findings(self) -> list[StationaryPointFinding]:
        """Judge this saddle point against its own frequency evidence."""
        findings: list[StationaryPointFinding] = []
        for calc in (self.calculation, *self.calculations):
            location = (
                f"transition_states[{self.key!r}].calculations[{calc.key!r}]"
            )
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

        Definitional, therefore blocking (at least one imaginary mode, exactly one designated the
        reaction coordinate, and no undeclared mode stiff enough to make
        that designation meaningless).
        """
        raise_for_blocking_findings(self.stationary_point_findings())
        return self


# ---------------------------------------------------------------------------
# States
# ---------------------------------------------------------------------------


class NetworkStateParticipantIn(SchemaBase):
    """One species within a network state definition.

    :param species_key: Local key referencing a species in the ``species`` list.
    :param stoichiometry: Stoichiometric coefficient (defaults to 1).
    """

    species_key: str = Field(min_length=1)
    stoichiometry: int = Field(default=1, ge=1)


class NetworkStateIn(SchemaBase):
    """A macroscopic state in the network (well or bimolecular channel).

    :param key: Local key used to reference this state elsewhere in the payload.
    :param kind: State kind — ``well``, ``bimolecular``, or ``termolecular``.
    :param label: Optional human-readable display label.
    :param participants: Species composition of this state.
    """

    key: str = Field(min_length=1)
    kind: Literal["well", "bimolecular", "termolecular"]
    label: str | None = None
    participants: list[NetworkStateParticipantIn] = Field(min_length=1)

    @model_validator(mode="after")
    def normalize_text(self) -> Self:
        self.label = normalize_optional_text(self.label)
        return self

    @model_validator(mode="after")
    def validate_unique_participants(self) -> Self:
        keys = [p.species_key for p in self.participants]
        if len(set(keys)) != len(keys):
            raise ValueError(
                "State participants must reference distinct species_key values."
            )
        return self


# ---------------------------------------------------------------------------
# Micro reactions (elementary steps admitted into the ME model)
# ---------------------------------------------------------------------------


class MicroReactionParticipantUpload(SchemaBase):
    """An ordered participant in a micro reaction.

    :param species_key: Local key referencing a species in the ``species`` list.
    :param note: Optional note stored on the structured participant row.
    """

    species_key: str = Field(min_length=1)
    note: str | None = None

    @model_validator(mode="after")
    def normalize_text(self) -> Self:
        self.note = normalize_optional_text(self.note)
        return self


class NetworkMicroReactionIn(SchemaBase):
    """An elementary reaction step in the network (ME input).

    :param key: Local key for this micro reaction.
    :param reaction_family: Optional reaction-family label.
    :param reaction_family_source_note: Required when ``reaction_family`` is non-canonical.
    :param reactants: Ordered reactant participants.
    :param products: Ordered product participants.
    :param label: Optional human-readable label.
    """

    key: str = Field(min_length=1)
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
    reactants: list[MicroReactionParticipantUpload] = Field(min_length=1)
    products: list[MicroReactionParticipantUpload] = Field(min_length=1)
    label: str | None = None

    @field_validator("reaction_family", "reaction_family_source_note")
    @classmethod
    def normalize_family_text(cls, value: str | None) -> str | None:
        return normalize_optional_text(value)

    @model_validator(mode="after")
    def normalize_text(self) -> Self:
        self.label = normalize_optional_text(self.label)
        return self

    @model_validator(mode="after")
    def validate_reaction_family(self) -> Self:
        check_reaction_family_statement(
            self.reaction_family, self.reaction_family_source_note, self.reaction_family_not_listed
        )
        return self


# ---------------------------------------------------------------------------
# Channels (phenomenological pathways — optional in upload, can be inferred)
# ---------------------------------------------------------------------------


class NetworkChannelIn(SchemaBase):
    """A directed phenomenological channel between two network states.

    :param source_state_key: Local key of the source state.
    :param sink_state_key: Local key of the sink state.
    :param kind: Optional. The channel's macroscopic type, derived from its two states: well to well is
        ``isomerization``, bimolecular/termolecular to well ``association``, well to bimolecular/termolecular
        ``dissociation``, bimolecular/termolecular to bimolecular/termolecular ``exchange``. Omit it and the server
        fills it in; supply it and it must agree, or the deposit is refused as ``network_channel_kind_mismatch``.
    :param mechanism: Mechanistic attribution. Defaults to ``elementary``, so
        an existing payload that names its ``microreaction_paths`` is
        unaffected.
    :param microreaction_paths: The elementary step(s) this channel is
        attributed to.

    The two classification axes are orthogonal. ``kind`` says what the channel
    does macroscopically; ``mechanism`` says what evidence stands behind it:

    - ``elementary`` (the default) requires at least one ``microreaction_path``.
      Omitting the paths is an incomplete deposit, not a declaration, and is
      rejected.
    - ``well_skipping`` declares a chemically-activated channel whose flux
      passes *through* one or more energized wells before the products separate
      — ``NH2 + NH2 → H + N2H3`` proceeding via energized ``N2H4*`` is the
      canonical case. There is no single elementary step or saddle point to
      name, so ``microreaction_paths`` must be empty; the channel's backing is
      the network topology plus the master-equation solve. Declaring it is not
      taken on trust: ``NetworkPDepUploadRequest`` checks that the endpoints are
      *not* joined by a single elementary step and *are* joined by a chain of
      elementary steps whose intermediates are all wells.
    """

    key: str = Field(min_length=1)
    source_state_key: str = Field(min_length=1)
    sink_state_key: str = Field(min_length=1)
    kind: NetworkChannelKind | None = None
    mechanism: NetworkChannelMechanism = NetworkChannelMechanism.elementary
    microreaction_paths: list["NetworkChannelMicroReactionIn"] = Field(
        default_factory=list
    )

    @model_validator(mode="after")
    def validate_source_ne_sink(self) -> Self:
        if self.source_state_key == self.sink_state_key:
            raise ValueError("source_state_key and sink_state_key must differ.")
        return self

    @model_validator(mode="after")
    def validate_paths_match_mechanism(self) -> Self:
        """Path cardinality is fixed by the declared mechanism, never optional.

        This is what keeps the relaxation additive and non-silent: a channel
        that supplies no paths is only ever accepted when it has *said* it is
        well-skipping.
        """
        if self.mechanism == NetworkChannelMechanism.elementary:
            if not self.microreaction_paths:
                raise ValueError(
                    f"channel '{self.key}' supplies no microreaction_paths. An "
                    "elementary channel (the default) must name at least one "
                    "elementary step; a channel with no elementary step behind "
                    "it must declare mechanism='well_skipping' explicitly."
                )
        elif self.microreaction_paths:
            raise ValueError(
                f"channel '{self.key}' declares mechanism='well_skipping' but "
                "supplies microreaction_paths. A well-skipping channel has no "
                "single elementary step; if the endpoints are joined by one, "
                "declare mechanism='elementary' and name it."
            )
        return self


class NetworkChannelMicroReactionIn(SchemaBase):
    """One elementary reaction supporting a channel, and how it proceeds.

    :param micro_reaction_key: Local key of the elementary step.
    :param transition_state_key: Local key of the saddle point on this path.
        Omit it (or send ``null``) for a barrierless or variational path —
        radical-radical association and simple bond fission have no saddle
        point, and they are ubiquitous in multi-well PDep networks. A
        barrierless path carries no ``channel_barriers`` entry.
    """

    micro_reaction_key: str = Field(min_length=1)
    transition_state_key: str | None = Field(default=None, min_length=1)


# ---------------------------------------------------------------------------
# Solve block
# ---------------------------------------------------------------------------


class BathGasIn(SchemaBase):
    """Bath gas component for a network solve.

    :param species_key: Local key referencing a species in the ``species`` list.
    :param mole_fraction: Mole fraction of this bath gas component (0–1].
    """

    species_key: str = Field(min_length=1)
    mole_fraction: float = Field(gt=0, le=1)


class EnergyTransferIn(SchemaBase):
    """Energy transfer model parameters for a network solve.

    ``scope`` declares what the model was specified over. ⟨ΔE⟩down is a
    property of a (well, collider) pair, and ``per_well`` — the default —
    records it that way. But Arkane, RMG and MESS inputs routinely declare one
    single-exponential-down for the entire network, and demanding a per-pair
    entry for such a run would force the depositor to paste one number N
    times, fabricating specificity the calculation never had. ``network_wide``
    lets that be said honestly.

    :param scope: ``per_well`` (names a state and a collider) or
        ``network_wide`` (names neither, by declaration).
    :param state_key: Local key of the well this applies to. Required for
        ``per_well``, forbidden for ``network_wide``.
    :param collider_species_key: Local key of the collider species. Required
        for ``per_well``, forbidden for ``network_wide``.
    :param model: Energy transfer model name (e.g. ``single_exponential_down``).
    :param alpha0_cm_inv: Average downward energy transfer at reference temperature.
    :param t_exponent: Temperature exponent for the energy transfer model.
    :param t_ref_k: Reference temperature in K.
    :param note: Optional note.
    :param scientific_origin: Where the parameters come from (computed, experimental, estimated);
        omitted means not stated.
    :param literature: Optional literature the parameters are taken from.
    """

    scope: NetworkEnergyTransferScope = NetworkEnergyTransferScope.per_well
    state_key: str | None = None
    collider_species_key: str | None = None
    model: str = Field(min_length=1)
    alpha0_cm_inv: float = Field(gt=0)
    t_exponent: float | None = None
    t_ref_k: float | None = Field(default=None, gt=0)
    note: str | None = None
    scientific_origin: ScientificOriginKind | None = None
    literature: LiteratureUploadRequest | None = None

    @model_validator(mode="after")
    def normalize_text(self) -> Self:
        # `normalize_required_text`, not `normalize_optional_text`. `model`
        # is a required `str`, and the optional helper collapses a blank
        # string to None -- so a whitespace-only model name (which passes
        # `min_length=1`) left this field holding None on a non-optional
        # column-bound value. The required helper refuses the blank with a
        # 422 instead, which is what `min_length=1` was already promising.
        self.model = normalize_required_text(self.model)
        self.note = normalize_optional_text(self.note)
        return self

    @model_validator(mode="after")
    def validate_scope(self) -> Self:
        """The declared scope and the supplied keys must agree.

        This is a definitional check, not an expectation: a
        ``network_wide`` entry that also names a well contradicts itself, and a
        ``per_well`` entry with no well names nothing. Neither can be produced
        by a correct calculation, so both block.
        """
        if self.scope == NetworkEnergyTransferScope.per_well:
            if self.state_key is None or self.collider_species_key is None:
                raise ValueError(
                    "a per_well energy_transfer entry requires an explicit "
                    "state_key and collider_species_key; to declare one model "
                    "for the whole network set scope='network_wide'."
                )
        elif self.state_key is not None or self.collider_species_key is not None:
            raise ValueError(
                "a network_wide energy_transfer entry must not name a "
                "state_key or a collider_species_key; it applies to every "
                "well and to the bath gas as a whole."
            )
        return self


_ENERGY_SOURCE_DESCRIPTION = (
    "Local key of the calculation this energy came from. For "
    "correction_convention 'electronic_only' it is the calculation the "
    "electronic energy came from: an sp, an opt or a composite. For the "
    "composed conventions (electronic_plus_zpe, atom_and_bond_corrected, "
    "thermal_enthalpy_298k, other) it is the calculation of the energy's "
    "electronic part, or a composite that holds the whole E0; the frequency "
    "calculation goes in source_calculations with the well_freq or "
    "barrier_freq role. A calculation that reports no stationary-point "
    "energy (irc, scan, path_search, conf) is refused with "
    "network_energy_source_type_mismatch. The calculation must also belong "
    "to the subject the energy is stated for: a species of that state (any "
    "one of them for a bimolecular state) for a state energy, the "
    "transition state itself for a channel barrier; otherwise it is refused "
    "with network_energy_source_subject_mismatch."
)


_ENERGY_SOURCES_DESCRIPTION = (
    "One calculation per participant of the state, as {species_key, calculation_key}. A state "
    "energy of several species is the sum of theirs, weighted by each participant's "
    "stoichiometry. Each calculation passes the same type rule as source_calculation_key and "
    "must belong to exactly the species named beside it (network_energy_source_subject_mismatch "
    "otherwise). When the energy is on an absolute zero, or on a zero shared by several state "
    "energies of the solve (lowest_state, entrance_channel), and the sources cover every "
    "participant, TCKDB compares the stated energy with the sum of the stored energies: within "
    "printed precision it agrees; beyond that but within honest rounding of the stated kJ/mol "
    "(half of energy_precision_kj_mol, or of 1 kcal/mol when not stated) it is stored as not "
    "compared (stated_precision_unknown); only beyond that is it refused "
    "(network_state_energy_sum_mismatch). A comparison that cannot be made is stored as not "
    "compared with its reason and returns a network_state_energy_sum_not_compared warning. Send "
    "this or source_calculation_key, never both."
)


class ConventionBlock(SchemaBase):
    """Shared declaration of the energy zero and the corrections applied.

    Both axes are machine tokens: free text made an energy unverifiable and
    the repo's own producers had already drifted onto incompatible spellings.
    ``other`` is the single escape hatch and always requires ``convention_note``.
    """

    energy_zero_convention: EnergyZeroConvention = Field(
        description=ENERGY_ZERO_CONVENTION_DESCRIPTION
    )
    correction_convention: EnergyCorrectionConvention = Field(
        description=ENERGY_CORRECTION_CONVENTION_DESCRIPTION
    )
    convention_note: str | None = None

    @model_validator(mode="after")
    def validate_other_requires_note(self) -> Self:
        self.convention_note = normalize_optional_text(self.convention_note)
        if (
            self.energy_zero_convention == EnergyZeroConvention.other
            or self.correction_convention == EnergyCorrectionConvention.other
        ) and self.convention_note is None:
            raise ValueError(
                "convention_note is required when an energy convention is 'other'."
            )
        return self


_ENERGY_PRECISION_DESCRIPTION = (
    "The rounding unit of energy_kj_mol, in kJ/mol (0.1 for a value rounded to 0.1 kJ/mol, 4.184 "
    "for kcal/mol rounded to whole units). Used only when source calculations are cited: a stated "
    "energy that differs from the sum of their stored energies by more than hartree printed "
    "precision is compared with half this unit added, so a correctly rounded value is accepted "
    "and a wrong one is not. Without it TCKDB assumes 1 kcal/mol (2.09 kJ/mol of allowance) and "
    "stores a value beyond printed precision but within that allowance as not compared "
    "(stated_precision_unknown) with a network_state_energy_sum_not_compared warning. To be "
    "compared exactly, state unrounded kJ/mol derived from hartree with 2625.499639, or state "
    "this field. Never inferred from the digits of the number."
)


class StateEnergySourceIn(SchemaBase):
    """The calculation one participant of a state contributes to the state's energy.

    :param species_key: Local key of the participant species. It must be a participant of the
        state the energy is stated for.
    :param calculation_key: Local key of that species' own calculation (an sp, an opt or a
        composite for ``electronic_only``). It must belong to exactly that species; a calculation
        of another species is refused with ``network_energy_source_subject_mismatch``.
    :param zpe_calculation_key: ``electronic_plus_zpe`` only. Local key of the species' own
        ``freq`` calculation whose zero-point energy is added to the energy of ``calculation_key``
        (scaled by the state's ``zpe_scale_factor``). The freq must be at the same geometry as the
        sp or opt, or the pair is stored as not compared. Leave it out for an atom (its single
        point is its E0) and when ``calculation_key`` is a composite that stores its E0.
    """

    species_key: str = Field(min_length=1)
    calculation_key: str = Field(min_length=1)
    zpe_calculation_key: str | None = Field(default=None, min_length=1)


_ZPE_SCALE_FACTOR_DESCRIPTION = (
    "electronic_plus_zpe only. The factor s the producer scaled the harmonic zero-point energies "
    "with, stated to at least 4 decimals (or exactly as used). The energy compared is "
    "sum(stoichiometry * (E_sp + s * ZPE)) over the participants that cite a zpe_calculation_key. "
    "TCKDB stores the unscaled harmonic ZPE, so without this factor the sum is not compared "
    "(zpe_scaling_unstated): one is never assumed. Refused when no participant cites a "
    "zpe_calculation_key, since it would scale nothing."
)


class StateEnergyIn(ConventionBlock):
    """One solve-state energy on a declared, reproducible energy zero.

    Name where the energy came from with exactly one of ``source_calculation_keys`` (one
    calculation per participant) or ``source_calculation_key`` (a single calculation). A state
    with several species is a sum, so it should use the list; a single source on such a state is
    accepted and read back as partial (``network_state_energy_sources_partial`` warning).
    """

    state_key: str = Field(min_length=1)
    energy_kj_mol: float
    source_calculation_key: str | None = Field(
        default=None,
        description=_ENERGY_SOURCE_DESCRIPTION,
    )
    source_calculation_keys: list[StateEnergySourceIn] | None = Field(
        default=None,
        min_length=1,
        description=_ENERGY_SOURCES_DESCRIPTION,
    )
    energy_precision_kj_mol: float | None = Field(
        default=None,
        gt=0,
        allow_inf_nan=False,
        description=_ENERGY_PRECISION_DESCRIPTION,
    )
    zpe_scale_factor: float | None = Field(
        default=None,
        gt=0,
        allow_inf_nan=False,
        description=_ZPE_SCALE_FACTOR_DESCRIPTION,
    )

    @model_validator(mode="after")
    def validate_zpe_is_for_electronic_plus_zpe(self) -> Self:
        """A ZPE calculation and its scale factor only mean something on an ``electronic_plus_zpe`` energy."""
        if self.correction_convention == EnergyCorrectionConvention.electronic_plus_zpe:
            if self.zpe_scale_factor is not None and not any(
                source.zpe_calculation_key is not None for source in self.source_calculation_keys or []
            ):
                raise ValueError(
                    "zpe_scale_factor scales the zero-point energies cited as zpe_calculation_key, and "
                    "no participant of this energy cites one, so it would scale nothing. Cite the freq "
                    "calculations, or leave the factor out."
                )
            return self
        if self.zpe_scale_factor is not None:
            raise ValueError(
                "zpe_scale_factor scales the zero-point energy of an electronic_plus_zpe energy "
                f"and is not accepted with correction_convention '{self.correction_convention.value}'."
            )
        if any(source.zpe_calculation_key is not None for source in self.source_calculation_keys or []):
            raise ValueError(
                "zpe_calculation_key adds a zero-point energy to the sp or opt energy and is only "
                "accepted with correction_convention 'electronic_plus_zpe', not "
                f"'{self.correction_convention.value}'."
            )
        return self

    @model_validator(mode="after")
    def validate_energy_is_finite(self) -> Self:
        if not math.isfinite(self.energy_kj_mol):
            raise ValueError("energy_kj_mol must be finite.")
        return self

    @model_validator(mode="after")
    def validate_one_source_form(self) -> Self:
        if self.source_calculation_key is not None and self.source_calculation_keys is not None:
            raise ValueError(
                "state_energies[] takes either source_calculation_key (one calculation) or "
                "source_calculation_keys (one per participant), not both."
            )
        if self.source_calculation_keys is not None:
            species = [source.species_key for source in self.source_calculation_keys]
            if len(set(species)) != len(species):
                raise ValueError(
                    "source_calculation_keys must name each participant species at most once."
                )
        return self


class ChannelBarrierIn(ConventionBlock):
    """A solve barrier tied to one channel/reaction/TS path, never endpoints alone.

    ``forward``/``reverse`` are oriented by the *channel* (source → sink), not
    by the micro reaction's own written direction — the channel is the
    directed object this barrier is keyed on.

    Barriers are signed relative to ``energy_zero_convention``: a submerged
    entrance barrier sits *below* the entrance channel and is legitimately
    negative, so no positivity bound applies. Only non-finite values are
    rejected. A barrierless path has no barrier and must not appear here.
    """

    channel_key: str = Field(min_length=1)
    micro_reaction_key: str = Field(min_length=1)
    transition_state_key: str = Field(min_length=1)
    forward_barrier_kj_mol: float
    reverse_barrier_kj_mol: float
    source_calculation_key: str | None = Field(
        default=None,
        description=_ENERGY_SOURCE_DESCRIPTION,
    )

    @model_validator(mode="after")
    def validate_barriers_are_finite(self) -> Self:
        if not math.isfinite(self.forward_barrier_kj_mol) or not math.isfinite(
            self.reverse_barrier_kj_mol
        ):
            raise ValueError("forward and reverse barriers must be finite.")
        return self


class SolveTransportSourceIn(SchemaBase):
    """The transport record a solve took one species' Lennard-Jones parameters from.

    :param species_key: Local key of a species of the solve: a participant of a state, or a bath gas.
    :param transport_ref: Public ref of a stored transport record of that species entry. Omit it to cite the
        species' own ``transport`` block of this upload. Either way the record must hold a Lennard-Jones pair
        (``sigma_angstrom`` and ``epsilon_over_k_k``).
    """

    species_key: str = Field(min_length=1)
    transport_ref: str | None = Field(default=None, min_length=1)


class ChannelTreatmentIn(SchemaBase):
    """How the microcanonical rate of one channel path was obtained in this solve.

    The path is addressed as in ``channel_barriers``, except that ``transition_state_key`` is ``null`` for a
    barrierless path. Paths of two channels that are the same elementary reaction through the same transition
    state (a channel and its reverse) must state the same treatment.

    :param channel_key: Local key of the channel.
    :param micro_reaction_key: Local key of the elementary step of the path.
    :param transition_state_key: Local key of the path's saddle point, or ``null`` for a barrierless path.
    :param treatment: ``rrkm``, ``variational_tst``, ``phase_space_theory`` or ``inverse_laplace_transform``.
    :param high_pressure_kinetics_ref: Public ref of the stored kinetics record the inverse Laplace transform
        started from. Required for ``inverse_laplace_transform`` and refused with any other treatment. The record
        must be a rate of the path's own reaction with ``pressure_context`` ``high_p_limit``.
    """

    channel_key: str = Field(min_length=1)
    micro_reaction_key: str = Field(min_length=1)
    transition_state_key: str | None = Field(default=None, min_length=1)
    treatment: NetworkChannelRateTreatment
    high_pressure_kinetics_ref: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def validate_inverse_laplace_cites_kinetics(self) -> Self:
        inverse_laplace = self.treatment is NetworkChannelRateTreatment.inverse_laplace_transform
        if inverse_laplace and self.high_pressure_kinetics_ref is None:
            raise CodedValidationError(
                W_NETWORK_CHANNEL_ILT_KINETICS_REQUIRED,
                "an inverse_laplace_transform treatment must cite the high-pressure-limit kinetics record it was "
                "transformed from, as high_pressure_kinetics_ref. Deposit that rate first.",
                context={
                    "field": "high_pressure_kinetics_ref",
                    "channel_key": self.channel_key,
                    "micro_reaction_key": self.micro_reaction_key,
                    "treatment": self.treatment.value,
                },
                message_prefix=False,
            )
        if not inverse_laplace and self.high_pressure_kinetics_ref is not None:
            raise CodedValidationError(
                W_NETWORK_CHANNEL_HIGH_PRESSURE_KINETICS_WITHOUT_ILT,
                f"high_pressure_kinetics_ref is cited only by an inverse_laplace_transform treatment, not by "
                f"'{self.treatment.value}'. Remove the ref or correct the treatment.",
                context={
                    "field": "high_pressure_kinetics_ref",
                    "channel_key": self.channel_key,
                    "micro_reaction_key": self.micro_reaction_key,
                    "treatment": self.treatment.value,
                },
                message_prefix=False,
            )
        return self


class SolveSourceCalculationIn(SchemaBase):
    """Links a calculation (by local key) to the solve with a specific role.

    :param calculation_key: Local key of a calculation defined elsewhere in the payload.
    :param role: The scientific role of this calculation in the ME solve.
    """

    calculation_key: str = Field(min_length=1)
    role: NetworkSolveCalculationRole


class ChebyshevKineticsIn(SchemaBase):
    """Chebyshev-polynomial fit of a phenomenological k(T,P).

    :param n_temperature: Number of temperature basis polynomials (rows).
    :param n_pressure: Number of pressure basis polynomials (columns).
    :param coefficients: 2D coefficient grid, ``n_temperature`` rows each of
        length ``n_pressure``. Persisted as ``{"coeffs": [[...], ...]}`` JSONB
        to match the network-kinetics read path.
    """

    n_temperature: int = Field(ge=1)
    n_pressure: int = Field(ge=1)
    coefficients: list[list[float]] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_grid_dimensions(self) -> Self:
        if len(self.coefficients) != self.n_temperature:
            raise ValueError(
                f"Chebyshev coefficients must have n_temperature="
                f"{self.n_temperature} rows, got {len(self.coefficients)}."
            )
        for i, row in enumerate(self.coefficients):
            if len(row) != self.n_pressure:
                raise ValueError(
                    f"Chebyshev coefficients row {i} must have n_pressure="
                    f"{self.n_pressure} columns, got {len(row)}."
                )
            for j, value in enumerate(row):
                if not math.isfinite(value):
                    raise ValueError(
                        f"Chebyshev coefficient at ({i}, {j}) must be finite, "
                        f"got {value!r}."
                    )
        return self


class PlogEntryIn(SchemaBase):
    """One PLOG entry: modified-Arrhenius parameters at a discrete pressure.

    Mirrors one ``network_kinetics_plog`` row. Multiple entries at the same
    pressure are distinguished by ``entry_index`` (duplicate-Arrhenius PLOG,
    as emitted by Arkane/Cantera when a single pressure carries two Arrhenius
    terms whose rates sum).

    :param pressure_bar: Discrete pressure of this entry in bar (> 0).
    :param a: Arrhenius pre-exponential factor.
    :param a_units: Units of ``a`` (dimensionality varies with molecularity;
        e.g. ``per_s`` for unimolecular, ``cm3_mol_s`` for bimolecular).
    :param n: Temperature exponent.
    :param ea_kj_mol: Activation energy in kJ/mol.
    :param entry_index: Discriminator for multiple Arrhenius terms sharing one
        pressure (defaults to 1).
    """

    pressure_bar: float = Field(gt=0)
    a: float
    a_units: ArrheniusAUnits | None = None
    n: float
    ea_kj_mol: float
    entry_index: int = Field(default=1, ge=1)


class PlogKineticsIn(SchemaBase):
    """Pressure-log (PLOG) interpolation of a phenomenological k(T,P).

    A set of pressure-indexed modified-Arrhenius entries. Persisted as one
    ``network_kinetics_plog`` row per entry under a shared ``network_kinetics``
    parent.

    :param entries: PLOG entries (at least one). No two entries may share the
        same ``(pressure_bar, entry_index)`` pair — that maps to the child
        table's composite primary key.
    """

    entries: list[PlogEntryIn] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_unique_pressure_index(self) -> Self:
        pairs = [(e.pressure_bar, e.entry_index) for e in self.entries]
        if len(set(pairs)) != len(pairs):
            raise ValueError(
                "PLOG entries must be unique by (pressure_bar, entry_index); "
                "duplicate pairs would collide on the composite primary key."
            )
        return self

    @model_validator(mode="after")
    def validate_arrhenius_a(self) -> Self:
        """A pressure with one entry is one expression (``a`` > 0); entries sharing a pressure are a sum."""
        refusal = summed_arrhenius_a_refusal(
            (e.pressure_bar, f"entries[{i}].a", e.a) for i, e in enumerate(self.entries)
        )
        if refusal is not None:
            raise refusal
        return self


class TabulatedPointIn(SchemaBase):
    """One tabulated rate: the solver's k at one temperature and pressure.

    The values are checked by the request, which names the point in a refusal.

    :param temperature_k: Temperature in K.
    :param pressure_bar: Pressure in bar.
    :param rate_value: The rate coefficient, in the record's ``rate_units``.
    """

    temperature_k: float
    pressure_bar: float
    rate_value: float


class TabulatedKineticsIn(SchemaBase):
    """A table of k(T,P), the raw output a fit is made from.

    :param points: The table's points (at least one), unique by temperature and pressure.
    """

    points: list[TabulatedPointIn] = Field(min_length=1)


def _plog_sum_groups(plog: PlogKineticsIn, rate_units: ArrheniusAUnits | None) -> list[ArrheniusSumGroup]:
    """The entries of each PLOG pressure as one sum; an entry that states no ``a_units`` takes the fit's ``rate_units``."""
    by_pressure: dict[float, list[PlogEntryIn]] = {}
    for entry in plog.entries:
        by_pressure.setdefault(entry.pressure_bar, []).append(entry)
    groups = []
    for pressure, entries in by_pressure.items():
        units = [e.a_units or rate_units for e in entries]
        groups.append(
            ArrheniusSumGroup(
                "plog.entries",
                tuple(
                    ArrheniusTerm(e.a * (1.0 if u is None else A_UNIT_FACTORS[u.value][1]), e.n, e.ea_kj_mol)
                    for e, u in zip(entries, units, strict=True)
                ),
                tuple(u.value if u is not None else None for u in units),
                pressure,
            )
        )
    return groups


class NetworkKineticsIn(SchemaBase):
    """Fitted or tabulated phenomenological k(T,P) for one channel under this solve.

    Supports Chebyshev and PLOG fits and a table of points. The channel is referenced by its
    ``(source_state_key, sink_state_key)`` state-key pair (channels carry no
    local key of their own).

    :param source_state_key: Local key of the referenced channel's source state.
    :param sink_state_key: Local key of the referenced channel's sink state.
    :param model_kind: Parameterization kind (``chebyshev``, ``plog`` or ``tabulated``).
    :param chebyshev: Chebyshev coefficients (required when
        ``model_kind == chebyshev``).
    :param plog: PLOG entries (required when ``model_kind == plog``).
    :param tabulated: The table (required when ``model_kind == tabulated``), in K and bar, with ``rate_units``.
    :param tmin_k: Minimum temperature of validity in K.
    :param tmax_k: Maximum temperature of validity in K.
    :param pmin_bar: Minimum pressure of validity in bar.
    :param pmax_bar: Maximum pressure of validity in bar.
    :param rate_units: Units of the fitted rate coefficient.
    :param pressure_units: Units the fit's pressure axis is expressed in.
    :param temperature_units: Units the fit's temperature axis is expressed in.
    :param stores_log10_k: Whether the coefficients fit ``log10(k)`` (Chebyshev
        convention) rather than ``k`` directly.
    :param determination: Optional. The determination this fit is one representation of, and its role.
        Fits stating the same ``key`` share one determination; a fit that states none has none, and
        reads as unresolved. Send it with ``representation``.
    :param representation: Optional. This fit's own key within its determination, and where it came from.
    :param note: Optional free-text note.
    """

    channel_key: str | None = Field(default=None, min_length=1)
    # Deprecated compatibility selector. It is resolved only when endpoints
    # identify exactly one channel; parallel paths must use channel_key.
    source_state_key: str | None = Field(default=None, min_length=1)
    sink_state_key: str | None = Field(default=None, min_length=1)
    model_kind: NetworkKineticsModelKind

    chebyshev: ChebyshevKineticsIn | None = None
    plog: PlogKineticsIn | None = None
    tabulated: TabulatedKineticsIn | None = None

    tmin_k: float | None = Field(default=None, gt=0)
    tmax_k: float | None = Field(default=None, gt=0)
    pmin_bar: float | None = Field(default=None, gt=0)
    pmax_bar: float | None = Field(default=None, gt=0)
    rate_units: ArrheniusAUnits | None = None
    pressure_units: PressureUnit | None = None
    temperature_units: TemperatureUnit | None = None
    stores_log10_k: bool | None = None
    determination: NetworkDeterminationDeclaration | None = None
    representation: NetworkRepresentationDeclaration | None = None
    note: str | None = None

    @model_validator(mode="after")
    def normalize_text(self) -> Self:
        self.note = normalize_optional_text(self.note)
        return self

    @model_validator(mode="after")
    def validate_determination_with_representation(self) -> Self:
        """``determination`` and ``representation`` are stated together or not at all."""
        if (self.determination is None) != (self.representation is None):
            raise ValueError("determination and representation are stated together or not at all.")
        if self.determination is not None and self.channel_key is None:
            raise ValueError(
                "a fit that declares a determination is addressed by channel_key; a fit addressed only by "
                "source_state_key and sink_state_key cannot declare one."
            )
        return self

    @model_validator(mode="after")
    def validate_source_ne_sink(self) -> Self:
        if self.channel_key is None and (self.source_state_key is None or self.sink_state_key is None):
            raise ValueError("channel_key is required (or both source_state_key and sink_state_key).")
        if (self.source_state_key is None) != (self.sink_state_key is None):
            raise ValueError("source_state_key and sink_state_key must be supplied together.")
        if self.source_state_key == self.sink_state_key and self.source_state_key is not None:
            raise ValueError("source_state_key and sink_state_key must differ.")
        return self

    @model_validator(mode="after")
    def validate_model_payload(self) -> Self:
        """Exactly one model sub-block must be present, matching ``model_kind``."""
        if self.tabulated is not None and self.model_kind != NetworkKineticsModelKind.tabulated:
            raise ValueError("tabulated must be omitted unless model_kind == 'tabulated'.")
        if self.model_kind == NetworkKineticsModelKind.chebyshev:
            if self.chebyshev is None:
                raise ValueError(
                    "chebyshev coefficients are required when "
                    "model_kind == 'chebyshev'."
                )
            if self.plog is not None:
                raise ValueError(
                    "plog must be omitted when model_kind == 'chebyshev'."
                )
            # A Chebyshev surface is fit in REDUCED variables: the T and P
            # axes are mapped onto [-1, 1] using the fit's own bounds. Without
            # all four bounds the polynomial cannot be evaluated at any (T, P)
            # at all, so the coefficients are unusable. The standalone kinetics
            # path already enforces this in ``ChebyshevUpload.validate_grid``;
            # the network path accepted a surface that could never be read
            # back as a rate.
            missing_bounds = [
                name
                for name, value in (
                    ("tmin_k", self.tmin_k),
                    ("tmax_k", self.tmax_k),
                    ("pmin_bar", self.pmin_bar),
                    ("pmax_bar", self.pmax_bar),
                )
                if value is None
            ]
            if missing_bounds:
                raise ValueError(
                    "Chebyshev network kinetics requires finite T and P bounds "
                    "to map onto the fit's reduced variables; missing: "
                    f"{missing_bounds}."
                )
        elif self.model_kind == NetworkKineticsModelKind.plog:
            if self.plog is None:
                raise ValueError(
                    "plog entries are required when model_kind == 'plog'."
                )
            if self.chebyshev is not None:
                raise ValueError(
                    "chebyshev must be omitted when model_kind == 'plog'."
                )
            # stores_log10_k is a Chebyshev-only concept: PLOG stores a real
            # Arrhenius A, not a log10 fit. Reject it rather than persist a
            # semantically meaningless flag on the parent row.
            if self.stores_log10_k is not None:
                raise ValueError(
                    "stores_log10_k must be omitted when model_kind == 'plog' "
                    "(it is a Chebyshev-only concept)."
                )
        else:
            if self.tabulated is None:
                raise ValueError("tabulated points are required when model_kind == 'tabulated'.")
            if self.chebyshev is not None or self.plog is not None:
                raise ValueError("chebyshev and plog must be omitted when model_kind == 'tabulated'.")
            if self.stores_log10_k is not None:
                raise ValueError("stores_log10_k must be omitted when model_kind == 'tabulated'.")
        return self

    @model_validator(mode="after")
    def validate_ranges(self) -> Self:
        if (
            self.tmin_k is not None
            and self.tmax_k is not None
            and self.tmin_k > self.tmax_k
        ):
            raise ValueError("tmin_k must be less than or equal to tmax_k.")
        if (
            self.pmin_bar is not None
            and self.pmax_bar is not None
            and self.pmin_bar > self.pmax_bar
        ):
            raise ValueError("pmin_bar must be less than or equal to pmax_bar.")
        return self

    def _arrhenius_sum_groups(self) -> list[ArrheniusSumGroup]:
        return _plog_sum_groups(self.plog, self.rate_units) if self.plog is not None else []

    @model_validator(mode="after")
    def validate_arrhenius_sums(self) -> Self:
        """Every PLOG pressure's entries are in one unit and sum to a finite rate above zero over the fit's range."""
        refusal = judge_arrhenius_sums(self._arrhenius_sum_groups(), tmin_k=self.tmin_k, tmax_k=self.tmax_k).refusal
        if refusal is not None:
            raise refusal
        return self

    def arrhenius_sum_warnings(self) -> list[tuple[str, dict]]:
        """``(code, context)`` for each warning the fit's PLOG sums earn; empty when none."""
        return list(judge_arrhenius_sums(self._arrhenius_sum_groups(), tmin_k=self.tmin_k, tmax_k=self.tmax_k).warnings)


class NetworkSolveIn(SchemaBase):
    """Master-equation solve configuration and provenance.

    :param me_method: Master-equation method, one of the ``NetworkSolveMethod`` tokens. Required of a computed
        solve (``network_solve_method_missing``). ``other`` needs ``note`` to say which method
        (``network_solve_method_note_missing``).
    :param interpolation_model: Interpolation model for the ME solution.
    :param tmin_k: Minimum temperature in K for the ME solve.
    :param tmax_k: Maximum temperature in K for the ME solve.
    :param pmin_bar: Minimum pressure in bar for the ME solve.
    :param pmax_bar: Maximum pressure in bar for the ME solve.
    :param grain_size_cm_inv: Energy grain size in cm⁻¹.
    :param grain_count: Number of energy grains.
    :param emax_kj_mol: Maximum energy in kJ/mol for the ME solve.
    :param kind: Whether the master equation was solved here (``computed``,
        the default and preferred form) or the k(T,P) were transcribed from a
        publication (``reported``). A ``reported`` solve is not held to the
        state-energy, channel-barrier or energy-transfer coverage rules — it
        holds none of those inputs — and must supply ``literature`` instead.
    :param literature: Optional literature submission payload. Required when
        ``kind='reported'``.
    :param software_release: The program that solved the master equation. A computed solve must name it with its
        ``version`` (``network_solve_software_missing``); a workflow tool release does not stand in for it.
    :param workflow_tool_release: Optional workflow-tool provenance reference.
    :param bath_gas: Bath gas composition. Required of a computed solve (``network_solve_bath_gas_missing``).
    :param energy_transfer: Energy transfer model parameters — either one
        ``per_well`` entry per (well, bath collider) pair, or a single
        ``network_wide`` entry.
    :param source_calculations: Calculations used in this solve, by local key and role.
    :param transport_sources: Optional. Per species of the solve, the transport record its Lennard-Jones
        parameters came from. A computed solve that leaves out a well or a bath gas is accepted with a
        ``network_solve_lennard_jones_not_linked`` warning.
    :param channel_treatments: Optional. Per channel path, how its microcanonical rate was obtained. A computed
        solve that leaves out a barrierless path is accepted with a
        ``network_channel_barrierless_treatment_not_stated`` warning.
    :param channel_kinetics: Fitted phenomenological k(T,P) for channels, each
        referencing its channel by ``(source_state_key, sink_state_key)``.
    :param target: Optional. What the solve's outputs are outputs of (partition, boundaries, regime,
        validity, bath scope, output catalog, product sets).
    :param protocol: Optional. The coupled recipe the solve used.
    :param validation: Optional. Evidence the solve cites, stored as declared.
    :param note: Optional free-text note.
    """

    kind: NetworkSolveKind = NetworkSolveKind.computed

    me_method: NetworkSolveMethod | None = None
    interpolation_model: str | None = None

    tmin_k: float = Field(gt=0)
    tmax_k: float = Field(gt=0)
    pmin_bar: float = Field(gt=0)
    pmax_bar: float = Field(gt=0)

    grain_size_cm_inv: float | None = None
    grain_count: int | None = Field(default=None, ge=1)
    emax_kj_mol: float | None = None

    literature: LiteratureUploadRequest | None = None
    software_release: SoftwareReleaseRef | None = None
    workflow_tool_release: WorkflowToolReleaseRef | None = None

    bath_gas: list[BathGasIn] = Field(default_factory=list)
    # Coverage of these two is enforced exactly by
    # ``validate_mechanistic_channel_evidence`` against the wells and the
    # saddle-point paths actually declared. A blanket ``min_length=1`` would
    # instead forbid the legitimate all-barrierless network.
    energy_transfer: list[EnergyTransferIn] = Field(default_factory=list)
    # ``state_energies`` and ``source_calculations`` are master-equation inputs
    # and stay mandatory for a computed solve — enforced in
    # ``validate_kind_requirements`` below rather than by ``min_length``, which
    # cannot see ``kind``. A reported solve holds neither, by construction.
    state_energies: list[StateEnergyIn] = Field(default_factory=list)
    channel_barriers: list[ChannelBarrierIn] = Field(default_factory=list)
    source_calculations: list[SolveSourceCalculationIn] = Field(default_factory=list)
    transport_sources: list[SolveTransportSourceIn] = Field(default_factory=list)
    channel_treatments: list[ChannelTreatmentIn] = Field(default_factory=list)
    channel_kinetics: list[NetworkKineticsIn] = Field(default_factory=list)
    target: NetworkTargetDeclaration | None = None
    protocol: NetworkProtocolDeclaration | None = None
    validation: NetworkValidationDeclaration | None = None
    note: str | None = None

    @model_validator(mode="after")
    def normalize_text(self) -> Self:
        self.interpolation_model = normalize_optional_text(self.interpolation_model)
        self.note = normalize_optional_text(self.note)
        return self

    @model_validator(mode="after")
    def validate_ranges(self) -> Self:
        if self.tmin_k > self.tmax_k:
            raise ValueError("tmin_k must be less than or equal to tmax_k.")
        if self.pmin_bar > self.pmax_bar:
            raise ValueError("pmin_bar must be less than or equal to pmax_bar.")
        return self

    @model_validator(mode="after")
    def validate_unique_bath_gas(self) -> Self:
        keys = [bg.species_key for bg in self.bath_gas]
        if len(set(keys)) != len(keys):
            raise ValueError("Bath gas entries must reference distinct species_key values.")
        return self

    @model_validator(mode="after")
    def validate_unique_links(self) -> Self:
        species = [source.species_key for source in self.transport_sources]
        if len(set(species)) != len(species):
            raise ValueError("transport_sources must name each species_key at most once.")
        paths = [
            (item.channel_key, item.micro_reaction_key, item.transition_state_key) for item in self.channel_treatments
        ]
        if len(set(paths)) != len(paths):
            raise ValueError(
                "channel_treatments must be unique by (channel_key, micro_reaction_key, transition_state_key)."
            )
        return self

    @model_validator(mode="after")
    def validate_kind_requirements(self) -> Self:
        """Hold a computed solve to the master-equation inputs it must have.

        These requirements apply to one member of ``kind`` and not the
        other: a computed solve is a claim that the master equation was solved in this
        database, and a solve with no state energies and no source
        calculations does not support it. A reported solve makes no such
        claim, so the same absence is the expected shape rather than a defect.

        What a reported solve *must* have is the mirror image: the publication
        it was transcribed from, and at least one k(T,P) — a record that
        reports nothing contradicts its own kind. Both are definitional, so
        both block. The completeness limitation that *is* an
        expectation rather than a definition — that nobody can re-derive these
        rates — warns instead, in
        ``collect_network_solve_kind_warnings``.
        """
        if self.kind is NetworkSolveKind.computed:
            if not self.state_energies:
                raise ValueError(
                    "a computed solve must supply state_energies: solving the "
                    "master equation requires an energy for every network "
                    "state. If these rates were transcribed from a "
                    "publication rather than solved here, declare "
                    "kind='reported'."
                )
            if not self.source_calculations:
                raise ValueError(
                    "a computed solve must supply source_calculations naming "
                    "the calculations it was built from. If these rates were "
                    "transcribed from a publication rather than solved here, "
                    "declare kind='reported'."
                )
            self._require_computed_settings()
            return self

        if self.literature is None:
            raise ValueError(
                "a reported solve must supply literature: it is credited to a "
                "publication, and without one it would assert rates carrying "
                "neither a derivation nor a source."
            )
        if not self.channel_kinetics:
            raise ValueError(
                "a reported solve must supply channel_kinetics. Reporting "
                "k(T,P) transcribed from a publication is the only thing it "
                "is for; with none, nothing has been reported."
            )
        return self

    def _require_computed_settings(self) -> None:
        """Refuse a computed solve that does not say what solved it, by which method and in which bath gas."""

        def missing(code: str, field: str, what: str) -> CodedValidationError:
            return CodedValidationError(
                code,
                f"a computed solve must state {what} ({field}). If these rates were transcribed from a "
                "publication rather than solved here, declare kind='reported'.",
                context={"field": field},
                message_prefix=False,
            )

        software = "the program that solved the master equation and its version"
        if self.software_release is None:
            raise missing(W_NETWORK_SOLVE_SOFTWARE_MISSING, "solve.software_release", software)
        if self.software_release.version is None:
            raise missing(W_NETWORK_SOLVE_SOFTWARE_MISSING, "solve.software_release.version", software)
        if self.me_method is None:
            raise missing(W_NETWORK_SOLVE_METHOD_MISSING, "solve.me_method", "its master-equation method")
        if not self.bath_gas:
            raise missing(W_NETWORK_SOLVE_BATH_GAS_MISSING, "solve.bath_gas", "its bath gas")

    @model_validator(mode="after")
    def validate_method_statements(self) -> Self:
        """Hold the method to its note and to the protocol's reduction method, whatever the solve's kind."""
        if self.me_method is NetworkSolveMethod.other and self.note is None:
            raise CodedValidationError(
                W_NETWORK_SOLVE_METHOD_NOTE_MISSING,
                "me_method 'other' needs solve.note to say which method was used.",
                context={"field": "solve.note"},
                message_prefix=False,
            )
        reduction = self.protocol.reduction_method if self.protocol is not None else None
        if self.me_method is None or reduction is None:
            return self
        agrees = _METHODS_OF_REDUCTION.get(reduction)
        if agrees is not None and self.me_method not in agrees:
            raise CodedValidationError(
                W_NETWORK_DECLARATION_INVALID,
                f"protocol.reduction_method '{reduction.value}' names a different method from me_method "
                f"'{self.me_method.value}'.",
                context={"field": "solve.protocol.reduction_method"},
                message_prefix=False,
            )
        return self

    @model_validator(mode="after")
    def validate_bath_composition_and_state_energies(self) -> Self:
        # A reported solve need not name a bath gas — a paper often gives
        # k(T,P) without stating the collider composition it was fitted in.
        # If it does name one, the composition still has to be a composition.
        if self.bath_gas or self.kind is NetworkSolveKind.computed:
            # One rule, one code, one tolerance with a kinetics rate's bath gas.
            check_bath_gas_mole_fraction_sum([bg.mole_fraction for bg in self.bath_gas], field="solve.bath_gas")
        keys = [item.state_key for item in self.state_energies]
        if len(keys) != len(set(keys)):
            raise ValueError("state_energies must be unique by state_key.")
        declared_scopes = {item.scope for item in self.energy_transfer}
        if len(declared_scopes) > 1:
            # Half a network described per-well and half described globally is
            # genuinely ambiguous: nothing says which wells the global entry
            # was meant to cover, or whether it overrides the specific ones.
            raise ValueError(
                "energy_transfer entries must all share one scope: either "
                "every entry is per_well, or there is a single network_wide "
                "entry. Mixing the two leaves it undefined which wells the "
                "network-wide model applies to."
            )
        # Checked ahead of the tuple-uniqueness rule below, which would
        # otherwise catch two network-wide entries with a message about keys
        # that a network-wide entry does not have.
        if NetworkEnergyTransferScope.network_wide in declared_scopes and len(self.energy_transfer) > 1:
            raise ValueError(
                "a network_wide energy_transfer declaration is a single "
                "entry; supplying more than one says nothing about which "
                "applies where."
            )
        scopes = [(item.scope, item.state_key, item.collider_species_key) for item in self.energy_transfer]
        if len(scopes) != len(set(scopes)):
            raise ValueError("energy_transfer entries must be unique by (scope, state_key, collider_species_key).")
        return self


# ---------------------------------------------------------------------------
# Top-level upload schema
# ---------------------------------------------------------------------------


def _collect_all_calculation_keys(request: "NetworkPDepUploadRequest") -> list[str]:
    """Gather every calculation key from across the payload."""
    keys: list[str] = []
    for sp in request.species:
        for conf in sp.conformers:
            keys.append(conf.calculation.key)
        for calc in sp.calculations:
            keys.append(calc.key)
    for ts in request.transition_states:
        keys.append(ts.calculation.key)
        for calc in ts.calculations:
            keys.append(calc.key)
    return keys


def _collect_all_geometry_keys(request: "NetworkPDepUploadRequest") -> list[str]:
    """Gather every geometry key from across the payload."""
    keys: list[str] = []
    for sp in request.species:
        for conf in sp.conformers:
            keys.append(conf.geometry.key)
    for ts in request.transition_states:
        keys.append(ts.geometry.key)
    return keys


class NetworkPDepUploadRequest(ArtifactCarryingRequest):
    """Unified upload payload for a pressure-dependent reaction network.

    A single request contains species (with conformers and calculations),
    transition states (with geometries and calculations), micro reactions,
    network topology (states and channels), and an optional master-equation
    solve configuration.

    Key uniqueness: calculation and geometry keys are globally unique across
    the entire request. Species, state, reaction, and TS keys are unique
    within their own collections (different namespaces).

    This schema expects one connected network — disconnected subnetworks
    are rejected when channels are explicitly provided.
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
                            "key": "c2h5",
                            "species_entry": {
                                "smiles": "C[CH2]",
                                "charge": 0,
                                "multiplicity": 2
                            }
                        }
                    ],
                    "states": [
                        {
                            "key": "w1",
                            "kind": "well",
                            "participants": [
                                {
                                    "species_key": "c2h5"
                                }
                            ]
                        }
                    ]
                }
            ]
        },
    )

    name: str | None = None
    description: str | None = None

    literature: LiteratureUploadRequest | None = None
    software_release: SoftwareReleaseRef | None = None
    workflow_tool_release: WorkflowToolReleaseRef | None = None

    # Deposit-time license agreement; see ``tckdb_schemas.rights``. Optional
    # so existing clients keep working -- absence bites at release time.
    rights: DepositRights | None = None

    species: list[NetworkSpeciesIn] = Field(min_length=1)
    transition_states: list[TransitionStateIn] = Field(default_factory=list)
    micro_reactions: list[NetworkMicroReactionIn] = Field(default_factory=list)
    states: list[NetworkStateIn] = Field(min_length=1)
    channels: list[NetworkChannelIn] = Field(default_factory=list)
    solve: NetworkSolveIn | None = None

    def stationary_point_findings(self) -> list[StationaryPointFinding]:
        """Collect every entity's stationary-point findings in this network.

        Each well judges its own frequency evidence against its own
        declared kind, and each transition state judges its own, so a
        saddle point's single imaginary mode is never counted against a
        well. The blocking half already fired from the nested models'
        validators; the route layer calls this to harvest the warnings.
        """
        findings: list[StationaryPointFinding] = []
        for species in self.species:
            findings.extend(species.stationary_point_findings())
        for ts in self.transition_states:
            findings.extend(ts.stationary_point_findings())
        return findings

    @model_validator(mode="after")
    def normalize_text(self) -> Self:
        self.name = normalize_optional_text(self.name)
        self.description = normalize_optional_text(self.description)
        return self

    @model_validator(mode="after")
    def validate_unique_keys(self) -> Self:
        """Ensure all local keys are unique within their respective lists,
        and that calculation/geometry keys are globally unique."""
        species_keys = [s.key for s in self.species]
        if len(set(species_keys)) != len(species_keys):
            raise ValueError("Species keys must be unique.")

        state_keys = [s.key for s in self.states]
        if len(set(state_keys)) != len(state_keys):
            raise ValueError("State keys must be unique.")

        reaction_keys = [r.key for r in self.micro_reactions]
        if len(set(reaction_keys)) != len(reaction_keys):
            raise ValueError("Micro reaction keys must be unique.")

        ts_keys = [t.key for t in self.transition_states]
        if len(set(ts_keys)) != len(ts_keys):
            raise ValueError("Transition state keys must be unique.")

        # Calculation keys must be globally unique
        calc_keys = _collect_all_calculation_keys(self)
        if len(set(calc_keys)) != len(calc_keys):
            dupes = [k for k in calc_keys if calc_keys.count(k) > 1]
            raise ValueError(
                f"Calculation keys must be globally unique. "
                f"Duplicates: {sorted(set(dupes))}."
            )

        # Geometry keys must be globally unique
        geom_keys = _collect_all_geometry_keys(self)
        if len(set(geom_keys)) != len(geom_keys):
            dupes = [k for k in geom_keys if geom_keys.count(k) > 1]
            raise ValueError(
                f"Geometry keys must be globally unique. "
                f"Duplicates: {sorted(set(dupes))}."
            )

        return self

    @model_validator(mode="after")
    def validate_key_references(self) -> Self:
        """Ensure all cross-references point to defined keys."""
        species_keys = {s.key for s in self.species}
        state_keys = {s.key for s in self.states}
        reaction_keys = {r.key for r in self.micro_reactions}
        geometry_keys = set(_collect_all_geometry_keys(self))
        calculation_keys = set(_collect_all_calculation_keys(self))

        # State participants must reference defined species
        for state_index, state in enumerate(self.states):
            for p_index, p in enumerate(state.participants):
                if p.species_key not in species_keys:
                    raise undeclared_key_error(
                        W_SPECIES_KEY_UNDECLARED,
                        f"State '{state.key}' references undefined species_key "
                        f"'{p.species_key}'.",
                        field=(
                            f"states[{state_index}].participants[{p_index}]."
                            f"species_key"
                        ),
                        key=p.species_key,
                        declared=species_keys,
                    )

        # Channels must reference defined states
        for ch_index, ch in enumerate(self.channels):
            if ch.source_state_key not in state_keys:
                raise undeclared_key_error(
                    W_NETWORK_STATE_KEY_UNDECLARED,
                    f"Channel references undefined source_state_key "
                    f"'{ch.source_state_key}'.",
                    field=f"channels[{ch_index}].source_state_key",
                    key=ch.source_state_key,
                    declared=state_keys,
                )
            if ch.sink_state_key not in state_keys:
                raise undeclared_key_error(
                    W_NETWORK_STATE_KEY_UNDECLARED,
                    f"Channel references undefined sink_state_key "
                    f"'{ch.sink_state_key}'.",
                    field=f"channels[{ch_index}].sink_state_key",
                    key=ch.sink_state_key,
                    declared=state_keys,
                )

        # Micro reaction participants must reference defined species.
        # ``reactants`` and ``products`` are walked separately rather than
        # concatenated, so ``context['field']`` names a location that
        # exists in the depositor's file -- and the same one the workflow
        # seam would have named.
        for rxn_index, rxn in enumerate(self.micro_reactions):
            for side in ("reactants", "products"):
                for rp_index, rp in enumerate(getattr(rxn, side)):
                    if rp.species_key not in species_keys:
                        raise undeclared_key_error(
                            W_SPECIES_KEY_UNDECLARED,
                            f"Micro reaction '{rxn.key}' references undefined "
                            f"species_key '{rp.species_key}'.",
                            field=(
                                f"micro_reactions[{rxn_index}].{side}"
                                f"[{rp_index}].species_key"
                            ),
                            key=rp.species_key,
                            declared=species_keys,
                        )

        # TS must reference defined micro reactions
        for ts_index, ts in enumerate(self.transition_states):
            if ts.micro_reaction_key not in reaction_keys:
                raise undeclared_key_error(
                    W_MICRO_REACTION_KEY_UNDECLARED,
                    f"Transition state '{ts.key}' references undefined "
                    f"micro_reaction_key '{ts.micro_reaction_key}'.",
                    field=f"transition_states[{ts_index}].micro_reaction_key",
                    key=ts.micro_reaction_key,
                    declared=reaction_keys,
                )
            # IRC evidence is optional but recommended; a TS deposited without
            # it succeeds and the workflow emits an upload warning. What is
            # never accepted is *incomplete* evidence dressed up as passing.
            ts_calculation_types = {
                ts.calculation.key: ts.calculation.type,
                **{calculation.key: calculation.type for calculation in ts.calculations},
            }
            micro_reaction = next(item for item in self.micro_reactions if item.key == ts.micro_reaction_key)
            species_by_key = {species.key: species for species in self.species}
            needed_type = {
                "irc": CalculationType.irc,
                "imaginary_mode": CalculationType.freq,
            }
            for ev_index, evidence in enumerate(ts.validation_evidence):
                base_field = f"transition_states[{ts.key!r}].validation_evidence[{ev_index}]"
                if evidence.kind == "energy_ordering":
                    # Each energy names its own source, and it must be a
                    # calculation of the thing the energy is of: the saddle
                    # point's own for ``ts``, the named participant species'
                    # own otherwise.
                    for energy_index, energy in enumerate(evidence.energies or []):
                        if energy.participant == "ts":
                            owner_label = f"transition state '{ts.key}'"
                            owned_keys: dict[str, PayloadCalculationType] = dict(ts_calculation_types)
                        else:
                            side, _, position = energy.participant.partition(":")
                            members = micro_reaction.reactants if side == "reactant" else micro_reaction.products
                            if not 1 <= int(position) <= len(members):
                                # An undeclared participant is validate_ts_evidence_set's to report.
                                continue
                            species = species_by_key.get(members[int(position) - 1].species_key)
                            if species is None:
                                continue
                            owner_label = f"species '{species.key}'"
                            owned_keys = {
                                **{conf.calculation.key: conf.calculation.type for conf in species.conformers},
                                **{calc.key: calc.type for calc in species.calculations},
                            }
                        if energy.source_calculation_key not in owned_keys:
                            raise undeclared_key_error(
                                W_CALCULATION_KEY_UNDECLARED,
                                f"Transition state '{ts.key}' energy_ordering takes the "
                                f"energy of '{energy.participant}' from calculation_key "
                                f"'{energy.source_calculation_key}', which is not one of "
                                f"{owner_label} own calculations.",
                                field=f"{base_field}.energies[{energy_index}].source_calculation_key",
                                key=energy.source_calculation_key,
                                declared=owned_keys,
                            )
                    continue
                # This payload HAS a calculation-key namespace, so evidence
                # must name the calculation it came from. A *missing*
                # key is a different refusal from a *wrong* one -- there is
                # nothing to list alternatives against -- so it keeps the
                # generic code.
                if evidence.source_calculation_key is None:
                    raise ValueError(
                        f"Transition state '{ts.key}' validation evidence requires "
                        f"source_calculation_key naming its {needed_type[evidence.kind].value} calculation."
                    )
                calculation_type = ts_calculation_types.get(evidence.source_calculation_key)
                if calculation_type is None:
                    raise undeclared_key_error(
                        W_CALCULATION_KEY_UNDECLARED,
                        f"Transition state '{ts.key}' validation evidence references "
                        f"undefined calculation_key '{evidence.source_calculation_key}'.",
                        field=f"{base_field}.source_calculation_key",
                        key=evidence.source_calculation_key,
                        declared=ts_calculation_types,
                    )
                if calculation_type != needed_type[evidence.kind]:
                    raise ValueError(
                        f"Transition state '{ts.key}' {evidence.kind} validation evidence "
                        f"requires {'an' if evidence.kind == 'irc' else 'a'} "
                        f"{needed_type[evidence.kind].value} calculation."
                    )
            # Kinds rather than counts: a participant that legitimately has no
            # atoms maps to an empty list, and only the declared kind says
            # which participant that is. Here the participants are species
            # keys, so the kind is read off the species they name; an undefined
            # key was already reported above.
            validate_ts_evidence_set(
                ts.validation_evidence,
                subject_label=ts.key,
                xyz_text=ts.geometry.xyz_text,
                reactant_kinds=[
                    species_by_key[rp.species_key].species_entry.molecule_kind
                    for rp in micro_reaction.reactants
                ],
                product_kinds=[
                    species_by_key[rp.species_key].species_entry.molecule_kind
                    for rp in micro_reaction.products
                ],
            )

        # Calculation geometry_key references must point to defined geometries
        all_calcs: list[tuple[str, NetworkCalculationIn]] = []
        for sp in self.species:
            for calc in sp.calculations:
                all_calcs.append((f"species '{sp.key}'", calc))
            for conf in sp.conformers:
                all_calcs.append((f"conformer '{conf.key}'", conf.calculation))
        for ts in self.transition_states:
            all_calcs.append((f"TS '{ts.key}'", ts.calculation))
            for calc in ts.calculations:
                all_calcs.append((f"TS '{ts.key}'", calc))

        for context, calc in all_calcs:
            if calc.geometry_key is not None and calc.geometry_key not in geometry_keys:
                raise undeclared_key_error(
                    W_GEOMETRY_KEY_UNRESOLVED,
                    f"Calculation '{calc.key}' in {context} references "
                    f"undefined geometry_key '{calc.geometry_key}'.",
                    field=f"calculations[{calc.key!r}].geometry_key",
                    key=calc.geometry_key,
                    declared=geometry_keys,
                )

        # A transition state has no conformers and its jobs ran on the saddle
        # point: refuse a conformer_key there (it anchored nothing and was
        # dropped) and a geometry_key naming a species conformer's geometry.
        species_geometry_keys = {
            conf.geometry.key for sp in self.species for conf in sp.conformers
        }
        for ts in self.transition_states:
            assert_transition_state_calculations_unanchored(
                [ts.calculation, *ts.calculations], species_geometry_keys
            )

        # ``scf_stability.source_calculation_key`` is a bundle feature of the
        # computed-species and computed-reaction routes. This route has no pass
        # that links the measuring job, so :class:`NetworkCalculationIn` does not
        # declare the field at all: it is neither advertised in the contract nor
        # accepted (``extra_forbidden``), instead of being accepted and dropped.

        # Species statmech references must resolve against that species's OWN
        # calculations only. A species statmech can only be sourced from that
        # species's calculations (the persistence seam enforces species-entry
        # ownership at runtime); scoping here turns what would otherwise be a
        # persist-time KeyError/ownership error into a clean 422.
        for sp in self.species:
            if sp.statmech is None:
                continue
            # Annotated with the *payload* enum, not the ORM one. `calc.type`
            # comes off a wire-package `CalculationIn`, so it is a
            # `tckdb_schemas.enums.CalculationType`; this module's bare
            # `CalculationType` is `app.db.models.common.CalculationType`.
            # The two are distinct classes with identical members, and every
            # comparison between them happens to work only because both are
            # `str` subclasses -- so the mismatch was invisible until mypy
            # could see the wire package's types at all.
            own_calc_types: dict[str, PayloadCalculationType] = {}
            for conf in sp.conformers:
                own_calc_types[conf.calculation.key] = conf.calculation.type
            for calc in sp.calculations:
                own_calc_types[calc.key] = calc.type

            for sc_index, sc in enumerate(sp.statmech.source_calculations):
                if sc.calculation_key not in own_calc_types:
                    # The namespace here is deliberately *narrower* than the
                    # seam's (this species's own calculations, not the whole
                    # network), which is why ``declared_keys`` differs
                    # between the layers even though the code does not. The
                    # narrower list is the more useful one: it is what would
                    # actually have worked.
                    raise undeclared_key_error(
                        W_CALCULATION_KEY_UNDECLARED,
                        f"Species '{sp.key}' statmech.source_calculations "
                        f"references calculation_key '{sc.calculation_key}', "
                        f"which is not one of that species's own calculations.",
                        field=(
                            f"statmech.source_calculations[{sc_index}]."
                            f"calculation_key"
                        ),
                        key=sc.calculation_key,
                        declared=own_calc_types,
                    )

            for i, t in enumerate(sp.statmech.torsions):
                scan_key = t.source_scan_calculation_key
                if scan_key is None:
                    continue
                if scan_key not in own_calc_types:
                    raise undeclared_key_error(
                        W_CALCULATION_KEY_UNDECLARED,
                        f"Species '{sp.key}' statmech.torsions[{i}]."
                        f"source_scan_calculation_key '{scan_key}' is not one "
                        f"of that species's own calculations.",
                        field=(
                            f"statmech.torsions[{i}]."
                            f"source_scan_calculation_key"
                        ),
                        key=scan_key,
                        declared=own_calc_types,
                    )
                if own_calc_types[scan_key] != CalculationType.scan:
                    raise ValueError(
                        f"Species '{sp.key}' statmech.torsions[{i}]."
                        f"source_scan_calculation_key '{scan_key}' must "
                        f"reference a scan-type calculation."
                    )

        # Bath gas species must reference defined species
        if self.solve:
            for bg_index, bg in enumerate(self.solve.bath_gas):
                if bg.species_key not in species_keys:
                    raise undeclared_key_error(
                        W_SPECIES_KEY_UNDECLARED,
                        f"Bath gas references undefined species_key "
                        f"'{bg.species_key}'.",
                        field=f"solve.bath_gas[{bg_index}].species_key",
                        key=bg.species_key,
                        declared=species_keys,
                    )

            # Solve source calculations must reference defined calculation keys.
            # Named `solve_sc`, not `sc`: the statmech loop earlier in this
            # same function binds `sc` to a `StatmechSourceCalcIn`, so reusing
            # the name would give the solve entry the statmech entry's static type.
            for sc_index, solve_sc in enumerate(self.solve.source_calculations):
                if solve_sc.calculation_key not in calculation_keys:
                    raise undeclared_key_error(
                        W_CALCULATION_KEY_UNDECLARED,
                        f"Solve source_calculations references undefined "
                        f"calculation_key '{solve_sc.calculation_key}'.",
                        field=(
                            f"solve.source_calculations[{sc_index}]."
                            f"calculation_key"
                        ),
                        key=solve_sc.calculation_key,
                        declared=calculation_keys,
                    )

            # Channel kinetics must reference defined states and a defined
            # channel (source, sink) pair.
            channel_keys = {ch.key for ch in self.channels}
            for nk_index, nk in enumerate(self.solve.channel_kinetics):
                if nk.channel_key is None:
                    matches = [ch.key for ch in self.channels if ch.source_state_key == nk.source_state_key and ch.sink_state_key == nk.sink_state_key]
                    # No key was written at all, so there is nothing to
                    # report as the offending name; the source/sink endpoint pair
                    # either matched nothing or matched ambiguously. A
                    # different refusal, and it keeps the generic code.
                    if len(matches) != 1:
                        raise ValueError("channel_kinetics references undefined channel or ambiguous source/sink endpoints; provide channel_key.")
                    nk.channel_key = matches[0]
                if nk.channel_key not in channel_keys:
                    raise undeclared_key_error(
                        W_NETWORK_CHANNEL_KEY_UNDECLARED,
                        f"channel_kinetics references undefined channel_key "
                        f"'{nk.channel_key}'.",
                        field=f"solve.channel_kinetics[{nk_index}].channel_key",
                        key=nk.channel_key,
                        declared=channel_keys,
                    )

        return self

    @model_validator(mode="after")
    def validate_unique_channels(self) -> Self:
        """Ensure channel identities are stable while allowing parallel paths."""
        keys = [ch.key for ch in self.channels]
        if len(set(keys)) != len(keys):
            raise ValueError("Channels must be unique by key.")
        return self

    @model_validator(mode="after")
    def validate_unique_channel_kinetics(self) -> Self:
        """Ensure no duplicate channel_kinetics within one payload.

        Uniqueness is keyed by ``(source_state_key, sink_state_key,
        model_kind)``: one channel may legitimately carry *both* a Chebyshev
        and a PLOG parameterization of the same k(T,P) (multiple
        parameterizations of one network coexisting on the same channel — the
        model imposes no ``(channel, solve)`` uniqueness). What remains user
        error, and is rejected here, is two entries of the *same* model_kind on
        one channel (two Chebyshevs or two PLOGs), which would silently write
        two redundant ``NetworkKinetics`` rows for one (channel, solve, kind).
        Multiple rows per (channel, solve) across separate uploads remain
        legitimate under append-only semantics.
        """
        if self.solve is None:
            return self
        # Where a (channel, model kind) pair occurs more than once, EVERY fit of the group must declare both its
        # determination and its representation key: alternates are told apart by declared keys, never by one fit
        # saying nothing. Otherwise the legacy refusal stands.
        groups: dict[tuple[str | None, str], list[NetworkKineticsIn]] = {}
        for nk in self.solve.channel_kinetics:
            groups.setdefault((nk.channel_key, nk.model_kind), []).append(nk)
        for fits in groups.values():
            if len(fits) > 1 and any(nk.determination is None or nk.representation is None for nk in fits):
                raise ValueError(
                    "channel_kinetics entries must be unique by "
                    "(channel_key, model_kind) within one "
                    "payload; a channel may carry at most one entry per model_kind "
                    "(one chebyshev and/or one plog), unless every entry of the group declares its own determination "
                    "and representation key."
                )
        triples = [
            (nk.channel_key, nk.model_kind, nk.determination.key, nk.representation.key)
            for nk in self.solve.channel_kinetics
            if nk.determination is not None and nk.representation is not None
        ]
        if len(set(triples)) != len(triples):
            raise ValueError(
                "channel_kinetics entries must be unique by (channel_key, model_kind, determination key, "
                "representation key) within one payload."
            )
        return self

    @model_validator(mode="after")
    def validate_tabulated_kinetics(self) -> Self:
        """A table's points are positive, finite, unique and in its stated range, in bar and kelvin, with rate
        units of its channel's order; a table is not a refit."""
        solve = self.solve
        if solve is None:
            return self

        def refuse(code: str, field: str, message: str) -> CodedValidationError:
            return CodedValidationError(code, message, context={"field": field}, message_prefix=False)

        channel_by_key = {channel.key: channel for channel in self.channels}
        order_of_state = {state.key: sum(p.stoichiometry for p in state.participants) for state in self.states}
        for index, fit in enumerate(solve.channel_kinetics):
            if fit.tabulated is None:
                continue
            where = f"solve.channel_kinetics[{index}]"
            seen: set[tuple[float, float]] = set()
            for point_index, point in enumerate(fit.tabulated.points):
                point_field = f"{where}.tabulated.points[{point_index}]"
                for name, value in (
                    ("temperature_k", point.temperature_k),
                    ("pressure_bar", point.pressure_bar),
                    ("rate_value", point.rate_value),
                ):
                    if not (math.isfinite(value) and value > 0):
                        raise refuse(
                            W_NETWORK_TABLE_POINT_NOT_POSITIVE_FINITE,
                            point_field,
                            f"{name} of a tabulated point must be finite and greater than zero.",
                        )
                for value, low, high in (
                    (point.temperature_k, fit.tmin_k, fit.tmax_k),
                    (point.pressure_bar, fit.pmin_bar, fit.pmax_bar),
                ):
                    if (low is not None and value < low and not math.isclose(value, low, rel_tol=1e-9)) or (
                        high is not None and value > high and not math.isclose(value, high, rel_tol=1e-9)
                    ):
                        raise refuse(
                            W_NETWORK_TABLE_POINT_OUTSIDE_STATED_RANGE,
                            point_field,
                            "a point of a table lies outside the temperature and pressure range the table states.",
                        )
                if (point.temperature_k, point.pressure_bar) in seen:
                    raise refuse(
                        W_NETWORK_TABLE_POINT_DUPLICATE,
                        point_field,
                        "a table has one point for each temperature and pressure.",
                    )
                seen.add((point.temperature_k, point.pressure_bar))
            if fit.rate_units is None:
                raise refuse(
                    W_NETWORK_TABLE_RATE_UNITS_MISSING,
                    f"{where}.rate_units",
                    "a table states the units of its rate values in rate_units.",
                )
            source = fit.source_state_key
            if source is None and fit.channel_key is not None and fit.channel_key in channel_by_key:
                source = channel_by_key[fit.channel_key].source_state_key
            expected = order_of_state.get(source) if source is not None else None
            if expected is not None and _ORDER_BY_UNITS[fit.rate_units.value] != expected:
                raise refuse(
                    W_NETWORK_TABLE_RATE_UNITS_CONTRADICT_ORDER,
                    f"{where}.rate_units",
                    f"rate_units {fit.rate_units.value} are of order {_ORDER_BY_UNITS[fit.rate_units.value]}; "
                    f"the channel's source state has order {expected}.",
                )
            for name, unit, allowed in (
                ("pressure_units", fit.pressure_units, PressureUnit.bar),
                ("temperature_units", fit.temperature_units, TemperatureUnit.kelvin),
            ):
                if unit is not None and unit != allowed:
                    raise refuse(
                        W_NETWORK_TABLE_AXIS_UNITS_NOT_BAR_KELVIN,
                        f"{where}.{name}",
                        f"the points of a table are in bar and kelvin; {name} may be {allowed.value} or omitted.",
                    )
            if fit.representation is not None and fit.representation.fit_origin is NetworkFitOrigin.refit:
                raise refuse(
                    W_NETWORK_TABLE_ORIGIN_REFIT,
                    f"{where}.representation",
                    "a table is solver output or transcribed; it is not a refit.",
                )
        return self

    @model_validator(mode="after")
    def validate_network_declarations(self) -> Self:
        """The solve's declarations agree with the network, with the solve's own columns and with each other.

        States and channels a declaration names exist; a partition places every state exactly once; a bath scope
        agrees with the bath gas; a declared validity lies inside the solve's own temperature and pressure range;
        a protocol's barrier basis does not contradict the correction convention the stored state energies and
        channel barriers state; an output the catalog calls ``supplied`` has a declared determination, and one it
        calls ``unavailable`` or ``declared_zero`` has none; a fit's determination states one channel and one
        observable however many fits join it, and the observable's order agrees with the channel's source state and
        with the fit's own units; a product set names declared determinations and representations; validation
        evidence names channels the network has. The existing columns stay authoritative: a contradiction is
        refused, never reconciled.
        """
        solve = self.solve
        if solve is None:
            return self
        state_keys = {state.key for state in self.states}
        channel_keys = {channel.key for channel in self.channels}
        error = network_declaration_error(
            solve.target,
            state_keys=state_keys,
            channel_keys=channel_keys,
            bath_species=len(solve.bath_gas) or None,
        )
        if error is not None:
            code, message = error
            raise CodedValidationError(code, message, context={"field": "solve.target"}, message_prefix=False)

        def refuse(field: str, message: str) -> CodedValidationError:
            return CodedValidationError(
                W_NETWORK_DECLARATION_INVALID, message, context={"field": field}, message_prefix=False
            )

        channel_by_key = {channel.key: channel for channel in self.channels}
        order_of_state = {
            state.key: sum(p.stoichiometry for p in state.participants) for state in self.states
        }
        determinations: dict[str, tuple[str, str]] = {}
        representations: dict[str, set[str]] = {}
        for index, fit in enumerate(solve.channel_kinetics):
            if fit.determination is None or fit.representation is None:
                continue
            field = f"solve.channel_kinetics[{index}].determination"
            key = fit.determination.key
            observable = fit.determination.observable.model_dump_json()
            seen = determinations.setdefault(key, (fit.channel_key or "", observable))
            if seen != (fit.channel_key or "", observable):
                raise refuse(
                    field,
                    f"determination '{key}' is stated with a different channel or observable by another "
                    "fit; fits that share a determination state the same channel and observable.",
                )
            if fit.representation.key in representations.setdefault(key, set()):
                raise refuse(
                    f"solve.channel_kinetics[{index}].representation",
                    f"determination '{key}' has two fits with representation key '{fit.representation.key}'.",
                )
            representations[key].add(fit.representation.key)
            declared_order = fit.determination.observable.reaction_order
            channel = channel_by_key.get(fit.channel_key or "")
            if channel is not None:
                expected = order_of_state.get(channel.source_state_key)
                if expected is not None and declared_order != expected:
                    raise refuse(
                        field,
                        f"observable.reaction_order {declared_order} contradicts "
                        f"the channel's source state, which has order {expected}.",
                    )
            units = [fit.rate_units, *(e.a_units for e in (fit.plog.entries if fit.plog else ()))]
            orders = {_ORDER_BY_UNITS[u.value] for u in units if u is not None}
            if orders and orders != {declared_order}:
                raise refuse(
                    field,
                    f"observable.reaction_order {declared_order} contradicts the fit's own rate units "
                    f"({', '.join(sorted({u.value for u in units if u is not None}))}).",
                )
        target = solve.target
        if target is not None:
            by_channel = {fit_channel for fit_channel, _ in determinations.values()}
            for index, output in enumerate(target.outputs):
                declared = output.channel_key in by_channel
                if output.availability.value == "supplied" and not declared:
                    raise refuse(
                        f"solve.target.outputs[{index}]",
                        f"output '{output.channel_key}' is declared supplied but no fit declares a "
                        "determination of that channel.",
                    )
                if output.availability.value != "supplied" and declared:
                    raise refuse(
                        f"solve.target.outputs[{index}]",
                        f"output '{output.channel_key}' is declared {output.availability.value} but a fit of this "
                        "solve declares a determination of that channel.",
                    )
            if target.validity is not None:
                outside = [
                    name
                    for name, low, high, want_low, want_high in (
                        ("temperature", solve.tmin_k, solve.tmax_k, target.validity.temperature_min_k, target.validity.temperature_max_k),
                        ("pressure", solve.pmin_bar, solve.pmax_bar, target.validity.pressure_min_bar, target.validity.pressure_max_bar),
                    )
                    if want_low < low or want_high > high
                ]
                if outside:
                    raise refuse(
                        "solve.target.validity",
                        f"the declared physical validity extends beyond the solve's own {' and '.join(outside)} "
                        "range; a validity cannot exceed what the solve covers.",
                    )
            for set_index, product_set in enumerate(target.product_sets):
                listed = [m.determination_key for m in product_set.members]
                if len(set(listed)) != len(listed):
                    raise refuse(
                        f"solve.target.product_sets[{set_index}]",
                        f"product set '{product_set.product_set_key}' lists a determination more than once.",
                    )
                for member in product_set.members:
                    if member.determination_key is None:
                        raise refuse(
                            f"solve.target.product_sets[{set_index}]",
                            "an upload names a product-set member by determination_key; "
                            "determination_ref is the stored form.",
                        )
                    if member.determination_key not in determinations:
                        raise refuse(
                            f"solve.target.product_sets[{set_index}]",
                            f"product set '{product_set.product_set_key}' names determination "
                            f"'{member.determination_key}', which no fit of this solve declares.",
                        )
                    missing = sorted(set(member.representation_keys) - representations[member.determination_key])
                    if missing:
                        raise refuse(
                            f"solve.target.product_sets[{set_index}]",
                            f"product set '{product_set.product_set_key}' names representation(s) {missing} "
                            f"that determination '{member.determination_key}' does not have.",
                        )
        if solve.protocol is not None and solve.protocol.barrier_basis is not None:
            conventions = {e.correction_convention for e in solve.state_energies} | {
                b.correction_convention for b in solve.channel_barriers
            }
            if solve.protocol.barrier_basis is NetworkBarrierBasis.classical_electronic:
                contradicted = conventions & _ZPE_INCLUDING_CONVENTIONS
            else:
                contradicted = conventions & {EnergyCorrectionConvention.electronic_only}
            if contradicted:
                raise refuse(
                    "solve.protocol",
                    f"protocol.barrier_basis {solve.protocol.barrier_basis.value} contradicts the stored "
                    f"correction convention ({', '.join(sorted(c.value for c in contradicted))}) of this solve's "
                    "state energies or channel barriers.",
                )
        if solve.validation is not None:
            for index, evidence in enumerate(solve.validation.entries):
                unknown = sorted(set(evidence.channel_keys) - channel_keys)
                if unknown:
                    raise refuse(
                        f"solve.validation.entries[{index}]",
                        f"validation evidence names channel(s) the network does not have: {unknown}.",
                    )
        return self

    @model_validator(mode="after")
    def validate_mechanistic_channel_evidence(self) -> Self:
        reaction_keys = {item.key for item in self.micro_reactions}
        ts_by_key = {item.key: item.micro_reaction_key for item in self.transition_states}
        for ch_index, channel in enumerate(self.channels):
            path_keys = [(path.micro_reaction_key, path.transition_state_key) for path in channel.microreaction_paths]
            if len(path_keys) != len(set(path_keys)):
                raise ValueError(f"channel '{channel.key}' microreaction_paths must be unique by reaction and TS.")
            for path_index, (reaction_key, ts_key) in enumerate(path_keys):
                if reaction_key not in reaction_keys:
                    raise undeclared_key_error(
                        W_MICRO_REACTION_KEY_UNDECLARED,
                        f"channel '{channel.key}' references undefined micro_reaction_key '{reaction_key}'.",
                        field=(
                            f"channels[{ch_index}].microreaction_paths"
                            f"[{path_index}].micro_reaction_key"
                        ),
                        key=reaction_key,
                        declared=reaction_keys,
                    )
                if ts_key is None:
                    # Barrierless / variational path: no saddle point to check.
                    continue
                if ts_key not in ts_by_key:
                    raise undeclared_key_error(
                        W_TRANSITION_STATE_KEY_UNDECLARED,
                        f"channel '{channel.key}' references undefined transition_state_key '{ts_key}'.",
                        field=(
                            f"channels[{ch_index}].microreaction_paths"
                            f"[{path_index}].transition_state_key"
                        ),
                        key=ts_key,
                        declared=ts_by_key,
                    )
                # Both keys are declared; they just do not belong together.
                # A different repair, so the generic code stays.
                if ts_by_key[ts_key] != reaction_key:
                    raise ValueError(f"channel '{channel.key}' TS '{ts_key}' does not belong to micro reaction '{reaction_key}'.")
        state_keys = {state.key for state in self.states}
        calc_keys = set(_collect_all_calculation_keys(self))
        species_keys = {sp.key for sp in self.species}

        if self.solve is not None:
            # Referential integrity of whatever the payload *did* supply. This
            # applies to both kinds: relaxed means not required, never
            # unvalidated. A reported solve that volunteers a barrier still
            # has to point it at a real path.
            for energy_index, energy in enumerate(self.solve.state_energies):
                for source_index, source in enumerate(energy.source_calculation_keys or []):
                    if source.calculation_key not in calc_keys:
                        raise undeclared_key_error(
                            W_CALCULATION_KEY_UNDECLARED,
                            "state_energies references undefined source_calculation_keys.",
                            field=(
                                f"solve.state_energies[{energy_index}]."
                                f"source_calculation_keys[{source_index}].calculation_key"
                            ),
                            key=source.calculation_key,
                            declared=calc_keys,
                        )
                    if source.zpe_calculation_key is not None and source.zpe_calculation_key not in calc_keys:
                        raise undeclared_key_error(
                            W_CALCULATION_KEY_UNDECLARED,
                            "state_energies references undefined zpe_calculation_key.",
                            field=(
                                f"solve.state_energies[{energy_index}]."
                                f"source_calculation_keys[{source_index}].zpe_calculation_key"
                            ),
                            key=source.zpe_calculation_key,
                            declared=calc_keys,
                        )
                if energy.source_calculation_key is not None and energy.source_calculation_key not in calc_keys:
                    raise undeclared_key_error(
                        W_CALCULATION_KEY_UNDECLARED,
                        "state_energies references undefined source_calculation_key.",
                        field=(
                            f"solve.state_energies[{energy_index}]."
                            f"source_calculation_key"
                        ),
                        key=energy.source_calculation_key,
                        declared=calc_keys,
                    )
            for et_index, et in enumerate(self.solve.energy_transfer):
                if et.scope != NetworkEnergyTransferScope.per_well:
                    continue
                # ``NetworkEnergyTransferIn`` already refuses a per-well
                # entry missing either key, and a nested model's validators
                # run before this one, so both are set by the time the keys
                # are read as names.
                assert et.state_key is not None
                assert et.collider_species_key is not None
                if et.state_key not in state_keys:
                    raise undeclared_key_error(
                        W_NETWORK_STATE_KEY_UNDECLARED,
                        "energy_transfer references undefined state_key.",
                        field=f"solve.energy_transfer[{et_index}].state_key",
                        key=et.state_key,
                        declared=state_keys,
                    )
                if et.collider_species_key not in species_keys:
                    raise undeclared_key_error(
                        W_SPECIES_KEY_UNDECLARED,
                        "energy_transfer references undefined collider_species_key.",
                        field=(
                            f"solve.energy_transfer[{et_index}]."
                            f"collider_species_key"
                        ),
                        key=et.collider_species_key,
                        declared=species_keys,
                    )
            for barrier_index, barrier in enumerate(self.solve.channel_barriers):
                if barrier.source_calculation_key is not None and barrier.source_calculation_key not in calc_keys:
                    raise undeclared_key_error(
                        W_CALCULATION_KEY_UNDECLARED,
                        "channel_barriers references undefined source_calculation_key.",
                        field=(
                            f"solve.channel_barriers[{barrier_index}]."
                            f"source_calculation_key"
                        ),
                        key=barrier.source_calculation_key,
                        declared=calc_keys,
                    )

            for source_index, transport_source in enumerate(self.solve.transport_sources):
                if transport_source.species_key not in species_keys:
                    raise undeclared_key_error(
                        W_SPECIES_KEY_UNDECLARED,
                        "transport_sources references undefined species_key.",
                        field=f"solve.transport_sources[{source_index}].species_key",
                        key=transport_source.species_key,
                        declared=species_keys,
                    )
            declared_paths = {
                (channel.key, path.micro_reaction_key, path.transition_state_key)
                for channel in self.channels
                for path in channel.microreaction_paths
            }
            for treatment_index, treatment in enumerate(self.solve.channel_treatments):
                path_key = (treatment.channel_key, treatment.micro_reaction_key, treatment.transition_state_key)
                if path_key not in declared_paths:
                    raise CodedValidationError(
                        W_NETWORK_CHANNEL_TREATMENT_PATH_UNDECLARED,
                        f"channel_treatments[{treatment_index}] names a path that channel "
                        f"'{treatment.channel_key}' does not declare in microreaction_paths: micro reaction "
                        f"'{treatment.micro_reaction_key}', transition state "
                        f"{treatment.transition_state_key!r}. A barrierless path has transition_state_key null.",
                        context={
                            "field": f"solve.channel_treatments[{treatment_index}]",
                            "channel_key": treatment.channel_key,
                            "micro_reaction_key": treatment.micro_reaction_key,
                            "transition_state_key": treatment.transition_state_key,
                        },
                        message_prefix=False,
                    )

        # The three coverage rules below check master-equation *inputs*
        # against the network topology: an energy for every state, a ⟨ΔE⟩down
        # for every well, a barrier for every saddle-point path. Nothing about
        # them is relaxed for a solve run in this database. They are simply
        # not applicable to one whose k(T,P) were transcribed from a
        # publication: the depositor holds none of those inputs and the paper
        # usually never published them, so demanding them refused the deposit
        # outright instead of recording a weaker but honest record.
        #
        # These rules are the *full* contract and this is the only place that
        # holds it. A deferred constraint
        # trigger that refuses a computed solve carrying *zero* rows of an
        # applicable evidence class, which is belt and braces for write paths
        # that never reach this validator — not a replacement for it. The
        # trigger guarantees existence; the coverage below is guaranteed
        # nowhere else, so do not thin it out on the strength of it.
        if self.solve is not None and self.solve.kind is NetworkSolveKind.computed:
            if {item.state_key for item in self.solve.state_energies} != state_keys:
                raise ValueError("state_energies must provide exactly one energy for every network state.")
            # Collisional energy transfer is a property of a (well, collider)
            # pair, so a per-well declaration is held to that: a five-well
            # network with an argon bath needs five ⟨ΔE⟩down entries, not one.
            # Bimolecular/termolecular states are reservoirs in the master
            # equation and carry no collisional stabilisation term, so only
            # wells are required.
            #
            # A ``network_wide`` declaration is exempt by construction: it says
            # the producer determined one model for the entire network, which
            # is what an Arkane or MESS input usually contains. Demanding the
            # cross product there would only get one number pasted N times.
            # The completeness limitation is reported as an UploadWarning
            # instead, never refused.
            network_wide = any(
                item.scope == NetworkEnergyTransferScope.network_wide
                for item in self.solve.energy_transfer
            )
            if not network_wide:
                expected_transfer_scopes = {
                    (state.key, bath.species_key)
                    for state in self.states
                    if state.kind == "well"
                    for bath in self.solve.bath_gas
                }
                supplied_transfer_scopes = {
                    (item.state_key, item.collider_species_key)
                    for item in self.solve.energy_transfer
                }
                if supplied_transfer_scopes != expected_transfer_scopes:
                    missing = sorted(expected_transfer_scopes - supplied_transfer_scopes)
                    extra = sorted(supplied_transfer_scopes - expected_transfer_scopes)
                    raise ValueError(
                        "energy_transfer must cover exactly one entry per (well state, "
                        "bath-gas collider) pair, or declare a single "
                        "scope='network_wide' entry if the run specified one "
                        "model for the whole network. "
                        f"Missing: {missing}. Unexpected: {extra}."
                    )
            # Every saddle-point path needs a barrier; a barrierless path has
            # none, and offering one would be a fabricated number.
            expected_paths = {
                (channel.key, path.micro_reaction_key, path.transition_state_key)
                for channel in self.channels for path in channel.microreaction_paths
                if path.transition_state_key is not None
            }
            supplied_paths = {(barrier.channel_key, barrier.micro_reaction_key, barrier.transition_state_key) for barrier in self.solve.channel_barriers}
            if supplied_paths != expected_paths:
                raise ValueError(
                    "channel_barriers must provide exactly one barrier for every "
                    "saddle-point channel path, and none for a barrierless path."
                )
        return self

    @model_validator(mode="after")
    def validate_well_skipping_channels(self) -> Self:
        """A well-skipping declaration must be supported by the topology.

        The scientific content of ``mechanism='well_skipping'`` is a claim
        about the network: the endpoints are *not* directly connected by an
        elementary step, and the flux reaches the sink by traversing one or
        more energized wells. Both halves are checkable against the
        ``micro_reactions`` and ``states`` already in this payload, so the
        declaration is verified rather than trusted — the backend still
        manufactures no evidence, it only reads the evidence the producer
        supplied.

        Bimolecular and termolecular configurations are reservoirs in the
        master equation: flux that reaches one has separated into products.
        Only a *well* can be an energized intermediate, so intermediates on the
        path are required to be wells.
        """
        well_skipping = [
            channel
            for channel in self.channels
            if channel.mechanism == NetworkChannelMechanism.well_skipping
        ]
        if not well_skipping:
            return self

        state_kind = {state.key: state.kind for state in self.states}
        composition_to_state: dict[frozenset[tuple[str, int]], str] = {
            frozenset(
                (p.species_key, p.stoichiometry) for p in state.participants
            ): state.key
            for state in self.states
        }

        def _state_for(participants: list[MicroReactionParticipantUpload]) -> str | None:
            counts: dict[str, int] = {}
            for participant in participants:
                counts[participant.species_key] = (
                    counts.get(participant.species_key, 0) + 1
                )
            return composition_to_state.get(frozenset(counts.items()))

        # Undirected adjacency of the *elementary* step graph over states. A
        # micro reaction whose sides do not both name a declared state is not
        # an edge of the macroscopic network.
        elementary_edges: set[frozenset[str]] = set()
        for reaction in self.micro_reactions:
            reactant_state = _state_for(reaction.reactants)
            product_state = _state_for(reaction.products)
            if (
                reactant_state is None
                or product_state is None
                or reactant_state == product_state
            ):
                continue
            elementary_edges.add(frozenset((reactant_state, product_state)))

        neighbours: dict[str, set[str]] = {state.key: set() for state in self.states}
        for edge in elementary_edges:
            left, right = tuple(edge)
            neighbours[left].add(right)
            neighbours[right].add(left)

        for channel in well_skipping:
            source = channel.source_state_key
            sink = channel.sink_state_key
            if source not in state_kind or sink not in state_kind:
                # Undefined endpoints are reported by validate_key_references;
                # do not mask that with a topology error.
                continue
            if frozenset((source, sink)) in elementary_edges:
                raise ValueError(
                    f"channel '{channel.key}' declares mechanism='well_skipping' "
                    f"but '{source}' and '{sink}' are directly connected by an "
                    "elementary micro reaction. Declare mechanism='elementary' "
                    "and name that step."
                )
            # Breadth-first search that may only pass *through* wells; the
            # source and the sink themselves may be of any kind.
            seen = {source}
            frontier = [source]
            reached = False
            while frontier and not reached:
                nxt: list[str] = []
                for node in frontier:
                    for neighbour in neighbours[node]:
                        if neighbour == sink:
                            reached = True
                            break
                        if neighbour in seen or state_kind[neighbour] != "well":
                            continue
                        seen.add(neighbour)
                        nxt.append(neighbour)
                    if reached:
                        break
                frontier = nxt
            if not reached:
                raise ValueError(
                    f"channel '{channel.key}' declares mechanism='well_skipping' "
                    f"but no chain of elementary micro reactions runs from "
                    f"'{source}' to '{sink}' through well states. A "
                    "chemically-activated channel is backed by the network "
                    "topology; without it there is no evidence for this "
                    "channel at all."
                )
        return self

    @model_validator(mode="after")
    def validate_channel_kind_from_states(self) -> Self:
        """Fill each channel's ``kind`` from its states, and refuse one that disagrees.

        The kind is a function of the source and sink state kinds (``derive_channel_kind``), so an
        omitted kind is filled in and a supplied one is only ever a claim to check. Runs after
        ``validate_key_references`` (both endpoints name declared states) and after
        ``validate_well_skipping_channels``, so a topology refusal is reported before a kind one.
        """
        state_kind = {state.key: state.kind for state in self.states}
        for index, channel in enumerate(self.channels):
            derived = NetworkChannelKind(
                derive_channel_kind(state_kind[channel.source_state_key], state_kind[channel.sink_state_key]).value
            )
            if channel.kind is not None and channel.kind != derived:
                raise CodedValidationError(
                    W_NETWORK_CHANNEL_KIND_MISMATCH,
                    f"channel '{channel.key}' declares kind='{channel.kind.value}' but joins a "
                    f"{state_kind[channel.source_state_key]} state to a {state_kind[channel.sink_state_key]} "
                    f"state, which is kind='{derived.value}'. Omit kind to have it derived, or send "
                    f"'{derived.value}'.",
                    context={
                        "field": f"channels[{index}].kind",
                        "channel_key": channel.key,
                        "supplied_kind": channel.kind.value,
                        "derived_kind": derived.value,
                    },
                    message_prefix=False,
                )
            channel.kind = derived
        return self

    @model_validator(mode="after")
    def validate_no_unused_species(self) -> Self:
        """Reject if a species is defined but never referenced anywhere."""
        species_keys = {s.key for s in self.species}
        used: set[str] = set()

        for state in self.states:
            for p in state.participants:
                used.add(p.species_key)
        for rxn in self.micro_reactions:
            for rp in rxn.reactants + rxn.products:
                used.add(rp.species_key)
        if self.solve:
            for bg in self.solve.bath_gas:
                used.add(bg.species_key)

        unused = species_keys - used
        if unused:
            raise ValueError(
                f"Species defined but never referenced: {sorted(unused)}. "
                "Remove them or reference them in states, micro_reactions, "
                "or bath_gas."
            )
        return self

    @model_validator(mode="after")
    def validate_states_connected(self) -> Self:
        """Ensure all states form one connected component via channels.

        A PDep network must be a single connected component — disconnected
        subnetworks are not supported. If channels are provided, checks
        that every state is reachable from every other state through the
        channel graph. If no channels exist, skips this check (channels
        may be inferred later by the backend).
        """
        if len(self.states) <= 1 or not self.channels:
            return self

        state_keys = {s.key for s in self.states}
        adjacency: dict[str, set[str]] = {k: set() for k in state_keys}
        for ch in self.channels:
            adjacency[ch.source_state_key].add(ch.sink_state_key)
            adjacency[ch.sink_state_key].add(ch.source_state_key)

        visited: set[str] = set()
        queue = [next(iter(state_keys))]
        while queue:
            current = queue.pop()
            if current in visited:
                continue
            visited.add(current)
            queue.extend(adjacency[current] - visited)

        disconnected = state_keys - visited
        if disconnected:
            raise ValueError(
                f"States not connected to the rest of the network via "
                f"channels: {sorted(disconnected)}. All states must be "
                f"reachable through the channel graph."
            )
        return self

    # NOTE: there is deliberately NO "one TS per micro reaction" rule.
    # ``network_channel_microreaction``'s identity is
    # ``(channel, reaction_entry, transition_state_entry)`` precisely so that
    # one elementary step may proceed through several distinct saddle points
    # (e.g. syn/anti conformers of one elimination TS). Forbidding that here
    # pushed producers into declaring duplicate micro reactions with identical
    # stoichiometry, which manufactures duplicate rows in an identity table.
