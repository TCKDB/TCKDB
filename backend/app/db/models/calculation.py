from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    PrimaryKeyConstraint,
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, foreign, mapped_column, relationship

from app.db.base import Base, CreatedByMixin, PublicRefMixin, TimestampMixin
from app.db.models.common import (
    IMAGINARY_MODE_TAU_BASIS_VALUES,
    ArtifactIntegrityDetectionContext,
    ArtifactIntegrityFinding,
    ArtifactKind,
    ArtifactMaskingRule,
    ArtifactStorageEncoding,
    CalculationDependencyRole,
    CalculationGeometryRole,
    CalculationInputGeometrySource,
    CalculationType,
    CompositeAssembly,
    CompositeInputSlot,
    CompositeLogOutcome,
    ConstraintKind,
    CoordinateUnit,
    EnergyComponentKind,
    HessianSource,
    ImaginaryModeDisposition,
    IRCDirection,
    OutputLogAbsence,
    ParameterSource,
    ParameterStatementKind,
    PathCoordinateUnit,
    PathSearchMethod,
    ScanCoordinateKind,
    SCFStabilityStatus,
    SoftwareReconciliationStatus,
    ValidationStatus,
)

if TYPE_CHECKING:
    from app.db.models.execution_environment import ExecutionEnvironmentManifest
    from app.db.models.geometry import Geometry
    from app.db.models.level_of_theory import LevelOfTheory
    from app.db.models.literature import Literature
    from app.db.models.software import SoftwareRelease
    from app.db.models.species import ConformerObservation, SpeciesEntry
    from app.db.models.transition_state import TransitionStateEntry
    from app.db.models.workflow import WorkflowToolRelease


class Calculation(Base, TimestampMixin, CreatedByMixin, PublicRefMixin):
    """Computational record with one scientific owner and an optional observation anchor."""

    __tablename__ = "calculation"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    type: Mapped[CalculationType] = mapped_column(
        SAEnum(CalculationType, name="calc_type"),
        nullable=False,
    )

    species_entry_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("species_entry.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
        index=True,
    )
    transition_state_entry_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("transition_state_entry.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
        index=True,
    )

    software_release_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("software_release.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
        index=True,
    )
    workflow_tool_release_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("workflow_tool_release.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
        index=True,
    )
    lot_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("level_of_theory.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
        index=True,
    )

    literature_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("literature.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
        index=True,
    )
    execution_environment_manifest_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey(
            "execution_environment_manifest.id",
            name="fk_calculation_execution_environment_manifest",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        nullable=True,
        index=True,
    )

    conformer_observation_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey(
            "conformer_observation.id", deferrable=True, initially="IMMEDIATE"
        ),
        nullable=True,
        index=True,
        doc="Optional anchor to the specific conformer observation this calculation belongs to.",
    )

    parameters_json: Mapped[Optional[dict]] = mapped_column(
        JSONB, nullable=True, doc="Parsed parameter snapshot from ESS input/output"
    )
    parameters_parser_name: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, doc="Name of the parser that extracted parameters"
    )
    parameters_parser_version: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        doc="Version of that parser, as text: a TCKDB parser writes its integer version, a producer's is its own.",
    )
    parameters_extracted_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=False), nullable=True, doc="When parameters were extracted"
    )

    # --- Software provenance reconciliation -----------------------------------
    # Records how the user-declared software_release related to the version
    # banner observed by the ESS output parser. Provenance, not a trust gate:
    # a mismatch is recorded here (declared value still wins on
    # ``software_release_id``), never used to reject the upload. NULL means
    # reconciliation was never run for this row.
    software_reconciliation_status: Mapped[
        Optional[SoftwareReconciliationStatus]
    ] = mapped_column(
        SAEnum(SoftwareReconciliationStatus, name="software_reconciliation_status"),
        nullable=True,
        index=True,
        doc="Outcome of declared-vs-observed software provenance reconciliation.",
    )
    observed_software_banner: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        doc="Raw software version banner observed by the ESS output parser, when available.",
    )
    declared_software_banner: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        doc=(
            "Compact rendering of the originally-declared software_release "
            "(name/version/revision/build), preserved here only when "
            "software_reconciliation_status='mismatch' identified a "
            "different program and software_release_id was repointed at "
            "the parser-observed release. NULL otherwise -- the declared "
            "release is still reachable via software_release_id whenever "
            "nothing overrode it."
        ),
    )

    # The recipe that was actually run, as the depositor declared it
    # (``tckdb_schemas.structure_declarations.ActualProtocolDeclaration``): facts the level-of-theory label
    # cannot carry (electronic state and root, reference spin treatment, relativistic treatment, effective core
    # potential, core correlation, material numerical approximations, included corrections). An attributed
    # claim, never inferred and never backfilled: NULL means "not stated", not "standard" and not "gas phase".
    # ``none_as_null``: Python ``None`` is SQL NULL, never the JSON value ``null``, which would be a stored
    # claim of nothing. Frozen with the rest of the row when the calculation is accepted.
    actual_protocol_declaration: Mapped[Optional[dict]] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )

    # The depositor's statement that the program wrote no native output log. An attributed claim, never inferred
    # and never backfilled: NULL means "not stated" (a log may or may not exist), which is not the same as a log
    # that was not attached. Provenance only: no trust, review or selection reads it. Frozen with the rest of
    # the row when the calculation is accepted.
    output_log_absence: Mapped[Optional[OutputLogAbsence]] = mapped_column(
        SAEnum(OutputLogAbsence, name="output_log_absence"),
        nullable=True,
    )

    species_entry: Mapped[Optional["SpeciesEntry"]] = relationship(
        back_populates="calculations",
        foreign_keys=[species_entry_id],
    )
    transition_state_entry: Mapped[Optional["TransitionStateEntry"]] = relationship(
        back_populates="calculations",
        foreign_keys=[transition_state_entry_id],
    )
    software_release: Mapped[Optional["SoftwareRelease"]] = relationship(
        back_populates="calculations"
    )
    workflow_tool_release: Mapped[Optional["WorkflowToolRelease"]] = relationship(
        back_populates="calculations"
    )
    lot: Mapped[Optional["LevelOfTheory"]] = relationship(back_populates="calculations")
    literature: Mapped[Optional["Literature"]] = relationship()
    execution_environment_manifest: Mapped[Optional["ExecutionEnvironmentManifest"]] = relationship(
        back_populates="calculations"
    )
    conformer_observation: Mapped[Optional["ConformerObservation"]] = relationship(
        back_populates="calculations",
        foreign_keys=[conformer_observation_id],
    )

    input_geometries: Mapped[list["CalculationInputGeometry"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
        order_by="CalculationInputGeometry.input_order",
    )
    output_geometries: Mapped[list["CalculationOutputGeometry"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
    )
    parent_dependencies: Mapped[list["CalculationDependency"]] = relationship(
        back_populates="parent_calculation",
        foreign_keys="CalculationDependency.parent_calculation_id",
        cascade="all, delete-orphan",
    )
    child_dependencies: Mapped[list["CalculationDependency"]] = relationship(
        back_populates="child_calculation",
        foreign_keys="CalculationDependency.child_calculation_id",
        cascade="all, delete-orphan",
    )

    sp_result: Mapped[Optional["CalculationSPResult"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
        uselist=False,
    )
    sp_energy_components: Mapped[list["CalculationSPEnergyComponent"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
        order_by="CalculationSPEnergyComponent.component",
    )
    composite_result: Mapped[Optional["CalculationCompositeResult"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
        uselist=False,
    )
    composite_terms: Mapped[list["CalculationCompositeTerm"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
        order_by="CalculationCompositeTerm.term_position",
    )
    composite_inputs: Mapped[list["CalculationCompositeInput"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
        foreign_keys="CalculationCompositeInput.calculation_id",
        order_by=(
            "CalculationCompositeInput.term_position, "
            "CalculationCompositeInput.slot, CalculationCompositeInput.cardinal_number"
        ),
    )
    opt_result: Mapped[Optional["CalculationOptResult"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
        uselist=False,
    )
    freq_result: Mapped[Optional["CalculationFreqResult"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
        uselist=False,
    )
    scan_result: Mapped[Optional["CalculationScanResult"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
        uselist=False,
    )
    scan_coordinates: Mapped[list["CalculationScanCoordinate"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
        order_by="CalculationScanCoordinate.coordinate_index",
    )
    constraints: Mapped[list["CalculationConstraint"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
        order_by="CalculationConstraint.constraint_index",
    )
    scan_points: Mapped[list["CalculationScanPoint"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
        order_by="CalculationScanPoint.point_index",
    )
    irc_result: Mapped[Optional["CalculationIRCResult"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
        uselist=False,
    )
    irc_points: Mapped[list["CalculationIRCPoint"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
        order_by="CalculationIRCPoint.point_index",
    )
    path_search_result: Mapped[Optional["CalculationPathSearchResult"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
        uselist=False,
    )
    path_search_points: Mapped[list["CalculationPathSearchPoint"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
        order_by="CalculationPathSearchPoint.point_index",
    )
    artifacts: Mapped[list["CalculationArtifact"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
    )
    parameters: Mapped[list["CalculationParameter"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
    )
    scf_stability: Mapped[Optional["CalculationSCFStability"]] = relationship(
        back_populates="calculation",
        foreign_keys="CalculationSCFStability.calculation_id",
        uselist=False,
        cascade="all, delete-orphan",
    )
    hessian: Mapped[Optional["CalculationHessian"]] = relationship(
        back_populates="calculation",
        foreign_keys="CalculationHessian.calculation_id",
        uselist=False,
        cascade="all, delete-orphan",
    )
    wavefunction_diagnostic: Mapped[
        Optional["CalculationWavefunctionDiagnostic"]
    ] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
        uselist=False,
    )
    spin_diagnostic: Mapped[Optional["CalculationSpinDiagnostic"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
        uselist=False,
    )
    geometry_validation: Mapped[Optional["CalculationGeometryValidation"]] = relationship(
        back_populates="calculation",
        cascade="all, delete-orphan",
        uselist=False,
    )

    __table_args__ = (
        CheckConstraint(
            """
                (
                    transition_state_entry_id IS NOT NULL
                    AND species_entry_id IS NULL
                )
                OR
                (
                    transition_state_entry_id IS NULL
                    AND species_entry_id IS NOT NULL
                )
                """,
            name="one_owner",
        ),
        # The analytics filter pass selects only ``id`` for a given
        # ``type``, always bounded by ``id <= watermark``. Both columns in
        # the index make that scan index-only.
        Index("ix_calculation_type_id", "type", "id"),
        # The targets of ``structure_determination_source``'s composite foreign keys: a source can only name a
        # calculation of the determination's own owner. ``id`` is already unique; these exist so the pair can
        # be a foreign-key target.
        UniqueConstraint("id", "species_entry_id", name="uq_calculation_scope_species"),
        UniqueConstraint("id", "transition_state_entry_id", name="uq_calculation_scope_ts"),
        UniqueConstraint("id", "conformer_observation_id", name="uq_calculation_scope_observation"),
        CheckConstraint(
            "actual_protocol_declaration IS NULL OR (jsonb_typeof(actual_protocol_declaration) = 'object' "
            "AND coalesce(jsonb_typeof(actual_protocol_declaration -> 'version'), '') = 'number')",
            name="actual_protocol_declaration_versioned_object",
        ),
    )


class CalculationInputGeometry(Base):
    """Ordered input-geometry link table for a calculation."""

    __tablename__ = "calculation_input_geometry"

    calculation_id: Mapped[int] = mapped_column(
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )
    geometry_id: Mapped[int] = mapped_column(
        ForeignKey("geometry.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )
    input_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    #: How this row's geometry was obtained. Defaults to ``deposited`` at
    #: the ORM and DB level so every existing write path (producer-explicit
    #: or the freq/sp fallback) needs no code change; only
    #: :mod:`app.services.input_geometry_extraction` sets
    #: ``extracted_from_artifact`` explicitly. See
    #: :class:`~app.db.models.common.CalculationInputGeometrySource`.
    source: Mapped[CalculationInputGeometrySource] = mapped_column(
        SAEnum(CalculationInputGeometrySource, name="calculation_input_geometry_source"),
        nullable=False,
        default=CalculationInputGeometrySource.deposited,
        server_default=CalculationInputGeometrySource.deposited.value,
    )

    calculation: Mapped["Calculation"] = relationship(back_populates="input_geometries")
    geometry: Mapped["Geometry"] = relationship(back_populates="calculation_inputs")

    __table_args__ = (
        PrimaryKeyConstraint("calculation_id", "input_order"),
        UniqueConstraint(
            "calculation_id",
            "geometry_id",
            name="uq_calculation_input_geometry_calculation_id",
        ),
        CheckConstraint("input_order >= 1", name="input_order_ge_1"),
    )


class CalculationOutputGeometry(Base):
    __tablename__ = "calculation_output_geometry"

    calculation_id: Mapped[int] = mapped_column(
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    geometry_id: Mapped[int] = mapped_column(
        ForeignKey("geometry.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )
    output_order: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    role: Mapped[Optional[CalculationGeometryRole]] = mapped_column(
        SAEnum(CalculationGeometryRole, name="calculation_geometry_role"),
        nullable=True,
    )

    calculation: Mapped["Calculation"] = relationship(
        back_populates="output_geometries"
    )
    geometry: Mapped["Geometry"] = relationship(back_populates="calculation_outputs")

    __table_args__ = (
        UniqueConstraint(
            "calculation_id",
            "geometry_id",
            name="uq_calculation_output_geometry_calculation_id",
        ),
        CheckConstraint("output_order >= 1", name="output_order_ge_1"),
    )


class CalculationDependency(Base):
    """Directed dependency edge between two calculations.

    Self-edges are forbidden by the ``not_self`` CHECK, and the graph as a whole
    is acyclic: the ``trg_calculation_dependency_acyclic`` trigger refuses any INSERT, or UPDATE of either endpoint, whose
    parent is already reachable from its child. It takes the transaction-scoped
    advisory lock ``hashtextextended('calculation_dependency:acyclic', 0)`` so
    two concurrent transactions cannot each add half of a cycle. The refusal is
    SQLSTATE 23514 with constraint name ``calculation_dependency_acyclic``,
    surfaced by the API as the 409 ``calculation_dependency_cycle``. Diamonds
    are legal. Readers rely on that guarantee and keep only a visited set. Stronger role-specific
    parent-count rules belong in application logic unless the policy is
    narrowed enough for partial unique indexes. Selected roles currently
    enforce at most one parent per child: `optimized_from`, `freq_on`,
    `single_point_on`, and `scan_parent`.
    """

    __tablename__ = "calculation_dependency"

    parent_calculation_id: Mapped[int] = mapped_column(
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    child_calculation_id: Mapped[int] = mapped_column(
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    dependency_role: Mapped[CalculationDependencyRole] = mapped_column(
        SAEnum(CalculationDependencyRole, name="calculation_dependency_role"),
        nullable=False,
    )

    parent_calculation: Mapped["Calculation"] = relationship(
        back_populates="parent_dependencies",
        foreign_keys=[parent_calculation_id],
    )
    child_calculation: Mapped["Calculation"] = relationship(
        back_populates="child_dependencies",
        foreign_keys=[child_calculation_id],
    )

    __table_args__ = (
        CheckConstraint(
            "parent_calculation_id <> child_calculation_id",
            name="not_self",
        ),
        Index(
            "uq_calculation_dependency_child_calculation_id_optimized_from",
            "child_calculation_id",
            unique=True,
            postgresql_where=text("dependency_role = 'optimized_from'"),
        ),
        Index(
            "uq_calculation_dependency_child_calculation_id_freq_on",
            "child_calculation_id",
            unique=True,
            postgresql_where=text("dependency_role = 'freq_on'"),
        ),
        Index(
            "uq_calculation_dependency_child_calculation_id_single_point_on",
            "child_calculation_id",
            unique=True,
            postgresql_where=text("dependency_role = 'single_point_on'"),
        ),
        Index(
            "uq_calculation_dependency_child_calculation_id_scan_parent",
            "child_calculation_id",
            unique=True,
            postgresql_where=text("dependency_role = 'scan_parent'"),
        ),
    )


class CalculationSPResult(Base):
    __tablename__ = "calc_sp_result"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    electronic_energy_hartree: Mapped[Optional[float]] = mapped_column(nullable=True)
    electronic_energy_uncertainty_hartree: Mapped[Optional[float]] = mapped_column(
        nullable=True
    )

    calculation: Mapped["Calculation"] = relationship(back_populates="sp_result")


class CalculationSPEnergyComponent(Base):
    """One deposited part of a single point's electronic energy.

    A child of a single-point calculation: the reference (SCF) energy, the
    correlation energy, a triples part, or a correction, as the program
    printed it. These are the inputs a composite scheme's terms consume (a
    CCSD(T)/CBS extrapolation extrapolates the correlation part and takes the
    reference part from the larger basis).

    Append-only and never computed by TCKDB: the value is what the depositor
    sent. The write path checks that ``reference + correlation`` agrees with
    the single point's ``electronic_energy_hartree`` (and that a ``total``
    equals it) but never stores a sum it formed itself. One row per
    ``(calculation, component)``.
    """

    __tablename__ = "calc_sp_energy_component"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )
    component: Mapped[EnergyComponentKind] = mapped_column(
        SAEnum(EnergyComponentKind, name="energy_component_kind"), nullable=False
    )
    value_hartree: Mapped[float] = mapped_column(nullable=False)

    calculation: Mapped["Calculation"] = relationship(back_populates="sp_energy_components")

    __table_args__ = (
        PrimaryKeyConstraint("calculation_id", "component"),
        CheckConstraint(
            "value_hartree > '-Infinity'::float8 AND value_hartree < 'Infinity'::float8",
            name="value_hartree_finite",
        ),
        # ``correlation_excluding_triples`` is derived from ``correlation`` and ``triples`` and is never
        # stored. Compared as text so the constraint can be created in the transaction that
        # adds the enum value.
        CheckConstraint(
            "component::text <> 'correlation_excluding_triples'",
            name="component_not_derived",
        ),
    )


class CalculationCompositeResult(Base):
    """The energy of a ``composite`` calculation, 1:1 with ``calculation``.

    All three energies are nullable and ``NULL`` means *not stated*, never
    zero. TCKDB never stores a total it computed itself: a value here is one
    the producer (or the program's own output) reported, and the checks in
    :mod:`app.services.composite_result_resolution` only test it.

    * ``electronic_energy_hartree`` -- ZPE-free, with every term of the
      recipe included (the empirical terms of a named method among them). It
      is the number a correction layer (AEC, BAC) is applied to.
    * ``e0_hartree`` -- the 0 K energy *including* the recipe's own scaled
      zero-point energy (Gaussian's ``CBS-QB3 (0 K)``).
    * ``recipe_zpe_hartree`` -- the zero-point energy the recipe added, after
      its own scale factor.
    """

    __tablename__ = "calc_composite_result"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    assembly: Mapped[CompositeAssembly] = mapped_column(
        SAEnum(CompositeAssembly, name="composite_assembly"), nullable=False
    )
    electronic_energy_hartree: Mapped[Optional[float]] = mapped_column(nullable=True)
    e0_hartree: Mapped[Optional[float]] = mapped_column(nullable=True)
    recipe_zpe_hartree: Mapped[Optional[float]] = mapped_column(nullable=True)

    calculation: Mapped["Calculation"] = relationship(back_populates="composite_result")

    __table_args__ = (
        CheckConstraint(
            "electronic_energy_hartree IS NULL OR "
            "(electronic_energy_hartree > '-Infinity'::float8 AND electronic_energy_hartree < 'Infinity'::float8)",
            name="electronic_energy_finite",
        ),
        CheckConstraint(
            "e0_hartree IS NULL OR (e0_hartree > '-Infinity'::float8 AND e0_hartree < 'Infinity'::float8)",
            name="e0_finite",
        ),
        CheckConstraint(
            "recipe_zpe_hartree IS NULL OR "
            "(recipe_zpe_hartree >= 0 AND recipe_zpe_hartree < 'Infinity'::float8)",
            name="recipe_zpe_non_negative_finite",
        ),
    )


class CalculationCompositeTerm(Base):
    """One term of a composite energy's breakdown (optional).

    ``term_position`` is the position of a ``composite_scheme_term`` of the
    calculation's scheme where the scheme has terms; a named-method scheme
    has none today, so the position is then the producer's own ordering. The
    values are reported, not derived: the check that they sum to the stated
    total lives in the service, not here.
    """

    __tablename__ = "calc_composite_term"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    term_position: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    value_hartree: Mapped[float] = mapped_column(nullable=False)

    calculation: Mapped["Calculation"] = relationship(back_populates="composite_terms")

    __table_args__ = (
        CheckConstraint("term_position >= 0", name="term_position_non_negative"),
        CheckConstraint(
            "value_hartree > '-Infinity'::float8 AND value_hartree < 'Infinity'::float8",
            name="value_finite",
        ),
    )


class CalculationCompositeInput(Base):
    """One input of an assembled composite: the calculation that fills a scheme slot.

    Evidence, not arithmetic: the row says *which* deposited calculation was
    the ``slot`` of term ``term_position`` of the composite's scheme, so a reader
    can follow the recipe to the energies it used. The energies themselves stay
    on the input calculation; nothing here, and nothing derived from it, is a
    stored total (TCKDB recomputes only to check).

    Every row is mirrored by a ``calculation_dependency`` edge with role
    ``composite_input`` (parent = ``input_calculation_id``, child =
    ``calculation_id``). The edge is what the graph, the review queue and the
    accepted-science guard already walk; the row is what carries the slot. The
    service that writes one writes the other
    (:func:`app.services.composite_input_resolution.finalize_composite_inputs`).

    ``term_position`` is the term's place in the scheme's ``terms`` (the
    depositor's ``term_key`` is not stored: it is not part of the scheme's
    identity). ``cardinal_number`` is the slot's declared cardinal and is set
    only on a ``cardinal`` slot. An input calculation may fill more than one
    slot (a base and a difference can read one single point), so the primary key
    carries the slot; one calculation per ``(term, slot, cardinal)`` is the
    unique index.
    """

    __tablename__ = "calc_composite_input"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    term_position: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    slot: Mapped[CompositeInputSlot] = mapped_column(
        SAEnum(CompositeInputSlot, name="composite_input_slot"), primary_key=True
    )
    input_calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    cardinal_number: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    calculation: Mapped["Calculation"] = relationship(
        back_populates="composite_inputs", foreign_keys=[calculation_id]
    )
    input_calculation: Mapped["Calculation"] = relationship(foreign_keys=[input_calculation_id])

    __table_args__ = (
        CheckConstraint("term_position >= 0", name="term_position_non_negative"),
        CheckConstraint("cardinal_number IS NULL OR cardinal_number >= 1", name="cardinal_number_positive"),
        CheckConstraint("slot <> 'cardinal' OR cardinal_number IS NOT NULL", name="cardinal_slot_needs_number"),
        CheckConstraint("slot = 'cardinal' OR cardinal_number IS NULL", name="cardinal_only_on_cardinal_slot"),
        CheckConstraint("input_calculation_id <> calculation_id", name="not_its_own_input"),
        Index(
            "uq_calc_composite_input_slot",
            "calculation_id",
            "term_position",
            "slot",
            "cardinal_number",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_calc_composite_input_input_calculation_id", "input_calculation_id"),
    )


class CalculationCompositeLogCheck(Base, TimestampMixin):
    """What comparing a composite calculation with one attached output log concluded.

    An observation, appended when the log is uploaded: the upload hook
    (:func:`app.services.composite_energy_extraction.try_reconcile_composite_energy_from_output_log`)
    parses the log's composite summary block once and records the outcome here,
    so a read can report ``composite_energy_verification`` without opening a log.
    It records a *conclusion*, never a number: nothing the log stated is stored,
    and the deposited energies are left exactly as sent.

    Keyed by ``(calculation_id, artifact_sha256, parser_version)``: the outcome is a function of
    the calculation's (immutable) result, the log's bytes and the parser, so the same bytes
    uploaded twice under one parser conclude the same thing and the second observation is dropped,
    while an upload after a parser fix records a fresh conclusion.
    ``artifact_sha256`` is the digest of the log as uploaded: the artifact row's ``original_sha256``
    when masking changed the file, else its ``sha256``. It is not a foreign key because the
    content-addressed object may be shared by other calculations.
    """

    __tablename__ = "calc_composite_log_check"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    artifact_sha256: Mapped[str] = mapped_column(CHAR(64), primary_key=True)
    #: The composite-log parser version that drew the conclusion; a re-upload after a parser fix
    #: records a new row, and a read prefers the newest version per log.
    parser_version: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    outcome: Mapped[CompositeLogOutcome] = mapped_column(
        SAEnum(CompositeLogOutcome, name="composite_log_outcome"), nullable=False
    )

    __table_args__ = (
        CheckConstraint("artifact_sha256 ~ '^[0-9a-f]{64}$'", name="artifact_sha256_hex"),
        CheckConstraint("parser_version >= 1", name="parser_version_positive"),
    )


class CalculationOptResult(Base):
    __tablename__ = "calc_opt_result"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    converged: Mapped[Optional[bool]] = mapped_column(nullable=True)
    n_steps: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    final_energy_hartree: Mapped[Optional[float]] = mapped_column(nullable=True)

    calculation: Mapped["Calculation"] = relationship(back_populates="opt_result")

    __table_args__ = (
        CheckConstraint("n_steps IS NULL OR n_steps >= 0", name="n_steps_ge_0"),
    )


class CalculationFreqResult(Base):
    __tablename__ = "calc_freq_result"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    n_imag: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    imag_freq_cm1: Mapped[Optional[float]] = mapped_column(nullable=True)
    #: Unscaled harmonic zero-point energy (hartree), as the program printed it; a scale factor is
    #: stated where the energy is used and is never applied to the stored value.
    zpe_hartree: Mapped[Optional[float]] = mapped_column(nullable=True)
    zpe_uncertainty_hartree: Mapped[Optional[float]] = mapped_column(nullable=True)

    #: ``mode_index`` of the mode the depositor designated the reaction
    #: coordinate. Persisting it is what lets the read-time
    #: trust rubric *cite* the upload-time judgement instead of
    #: re-deriving it from ``n_imag`` and disagreeing with it. NULL on
    #: every minimum and on any transition state with a single imaginary
    #: mode, where there is nothing to disambiguate.
    reaction_coordinate_mode_index: Mapped[Optional[int]] = mapped_column(
        Integer, nullable=True
    )

    #: The tolerance actually applied to this record's extra
    #: imaginary modes (cm⁻¹), and which row of the protocol table chose
    #: it. Stored rather than recomputed because τ is read from execution
    #: provenance: a later parser improvement would silently re-decide
    #: every historical record; storing it lets a reader see what was decided
    #: and on what basis.
    imaginary_mode_tau_cm1: Mapped[Optional[float]] = mapped_column(nullable=True)
    #: Typed ``str`` rather than the ``TauBasis`` enum **on purpose**, and
    #: only on the wire: a reader must be shown a basis this build does
    #: not recognise rather than have the whole record refused for it.
    #: That argument does not extend to the write side, where an
    #: unrecognised value is a typo rather than a newer writer, so the
    #: vocabulary is constrained in the database by
    #: ``imaginary_mode_tau_basis_known`` below. A CHECK rather than a
    #: native enum because the column stays ``TEXT`` in the ORM — and
    #: because a CHECK, unlike a foreign key, still holds under
    #: ``session_replication_role = replica``, which is what bulk loaders
    #: and restore paths run under (see
    #: ``tests/db/test_element_symbol_canonicality.py``).
    imaginary_mode_tau_basis: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True
    )

    #: The structural flag: this record carries an imaginary mode
    #: at or above τ beyond its reaction coordinate, so it is a genuine
    #: higher-order saddle. Accepted, because that can be correct
    #: chemistry, but excluded from default transition-state consumption
    #: unless explicitly opted into.
    imaginary_mode_structural_flag: Mapped[Optional[bool]] = mapped_column(
        Boolean, nullable=True
    )

    calculation: Mapped["Calculation"] = relationship(back_populates="freq_result")
    modes: Mapped[list["CalculationFreqMode"]] = relationship(
        primaryjoin=(
            "CalculationFreqResult.calculation_id == "
            "foreign(CalculationFreqMode.calculation_id)"
        ),
        order_by="CalculationFreqMode.mode_index",
        viewonly=True,
    )

    __table_args__ = (
        CheckConstraint(
            "imaginary_mode_tau_basis IS NULL OR imaginary_mode_tau_basis IN ("
            + ", ".join(f"'{value}'" for value in IMAGINARY_MODE_TAU_BASIS_VALUES)
            + ")",
            name="imaginary_mode_tau_basis_known",
        ),
    )


class CalculationFreqMode(Base):
    """One vibrational mode parsed from a frequency calculation.

    Imaginary modes are stored as negative ``frequency_cm1`` together
    with ``is_imaginary = true``. The flag is redundant with the sign
    but keeps query intent explicit (``WHERE is_imaginary``) and makes
    ingestion bugs that drop the sign survivable.
    """

    __tablename__ = "calc_freq_mode"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )
    mode_index: Mapped[int] = mapped_column(Integer, nullable=False)
    frequency_cm1: Mapped[float] = mapped_column(nullable=False)
    is_imaginary: Mapped[bool] = mapped_column(Boolean, nullable=False)
    reduced_mass_amu: Mapped[Optional[float]] = mapped_column(nullable=True)
    force_constant_mdyne_angstrom: Mapped[Optional[float]] = mapped_column(
        nullable=True
    )
    ir_intensity_km_mol: Mapped[Optional[float]] = mapped_column(nullable=True)
    raman_activity: Mapped[Optional[float]] = mapped_column(nullable=True)
    symmetry_label: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    #: What this imaginary mode is, when it is not the reaction
    #: coordinate — declared by the depositor, never inferred. Extra
    #: imaginary modes on a transition state are accepted only because
    #: the record says what they are.
    #:
    #: Declared, and *checkable*: ``calc_hessian`` stores the matrix whose
    #: eigenvectors the modes are, and the imaginary-mode projections run
    #: at read time from that matrix
    #: (``include=imaginary_mode_projections``) and report a determination
    #: *beside* this column, never in place of it. A conflict between the
    #: two is surfaced and left for a curator: this column keeps saying
    #: exactly what the depositor deposited.
    #:
    #: The determination is available only where a Hessian is. Elsewhere
    #: it reads "not determinable", which is a different answer from
    #: "the declaration checks out".
    imaginary_disposition: Mapped[Optional[ImaginaryModeDisposition]] = mapped_column(
        SAEnum(ImaginaryModeDisposition, name="imaginary_mode_disposition"),
        nullable=True,
    )

    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("calculation_id", "mode_index"),
        CheckConstraint(
            "imaginary_disposition IS NULL OR is_imaginary",
            name="imaginary_disposition_requires_imaginary_mode",
        ),
        CheckConstraint("mode_index >= 1", name="mode_index_ge_1"),
        CheckConstraint(
            "reduced_mass_amu IS NULL OR reduced_mass_amu > 0",
            name="reduced_mass_amu_gt_0",
        ),
        CheckConstraint(
            "ir_intensity_km_mol IS NULL OR ir_intensity_km_mol >= 0",
            name="ir_intensity_km_mol_ge_0",
        ),
        CheckConstraint(
            "(is_imaginary AND frequency_cm1 < 0) "
            "OR (NOT is_imaginary AND frequency_cm1 >= 0)",
            name="frequency_sign_matches_is_imaginary",
        ),
    )


class CalculationScanResult(Base):
    """Scan-level metadata for a scan calculation."""

    __tablename__ = "calc_scan_result"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    dimension: Mapped[int] = mapped_column(Integer, nullable=False)
    is_relaxed: Mapped[Optional[bool]] = mapped_column(nullable=True)
    zero_energy_reference_hartree: Mapped[Optional[float]] = mapped_column(
        nullable=True
    )
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    calculation: Mapped["Calculation"] = relationship(back_populates="scan_result")
    coordinates: Mapped[list["CalculationScanCoordinate"]] = relationship(
        primaryjoin=(
            "CalculationScanResult.calculation_id == "
            "foreign(CalculationScanCoordinate.calculation_id)"
        ),
        viewonly=True,
        order_by="CalculationScanCoordinate.coordinate_index",
    )
    constraints: Mapped[list["CalculationConstraint"]] = relationship(
        primaryjoin=(
            "CalculationScanResult.calculation_id == "
            "foreign(CalculationConstraint.calculation_id)"
        ),
        viewonly=True,
        order_by="CalculationConstraint.constraint_index",
    )
    points: Mapped[list["CalculationScanPoint"]] = relationship(
        primaryjoin=(
            "CalculationScanResult.calculation_id == "
            "foreign(CalculationScanPoint.calculation_id)"
        ),
        viewonly=True,
        order_by="CalculationScanPoint.point_index",
    )

    __table_args__ = (CheckConstraint("dimension >= 1", name="dimension_ge_1"),)


class CalculationScanCoordinate(Base):
    """Definition of one scanned internal coordinate.

    Supports variable-arity coordinates: bond (2 atoms), angle (3),
    dihedral/improper (4).  ``atom3_index`` and ``atom4_index`` are
    nullable; check constraints enforce correct arity per
    ``coordinate_kind``.
    """

    __tablename__ = "calc_scan_coordinate"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    coordinate_index: Mapped[int] = mapped_column(Integer, primary_key=True)

    coordinate_kind: Mapped[ScanCoordinateKind] = mapped_column(
        SAEnum(ScanCoordinateKind, name="scan_coordinate_kind"),
        nullable=False,
    )
    atom1_index: Mapped[int] = mapped_column(Integer, nullable=False)
    atom2_index: Mapped[int] = mapped_column(Integer, nullable=False)
    atom3_index: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    atom4_index: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    step_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    step_size: Mapped[Optional[float]] = mapped_column(nullable=True)
    start_value: Mapped[Optional[float]] = mapped_column(nullable=True)
    end_value: Mapped[Optional[float]] = mapped_column(nullable=True)
    value_unit: Mapped[Optional[CoordinateUnit]] = mapped_column(
        SAEnum(CoordinateUnit, name="coordinate_unit"),
        nullable=True,
    )
    resolution_degrees: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    symmetry_number: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)

    calculation: Mapped["Calculation"] = relationship(back_populates="scan_coordinates")
    point_coordinate_values: Mapped[list["CalculationScanPointCoordinateValue"]] = (
        relationship(
            back_populates="coordinate",
            cascade="all, delete-orphan",
            overlaps="coordinate_values,scan_point",
        )
    )

    __table_args__ = (
        CheckConstraint("coordinate_index >= 1", name="coordinate_index_ge_1"),
        CheckConstraint("atom1_index >= 1", name="atom1_index_ge_1"),
        CheckConstraint("atom2_index >= 1", name="atom2_index_ge_1"),
        CheckConstraint(
            "atom3_index IS NULL OR atom3_index >= 1",
            name="atom3_index_ge_1",
        ),
        CheckConstraint(
            "atom4_index IS NULL OR atom4_index >= 1",
            name="atom4_index_ge_1",
        ),
        # Arity enforcement: bond=2, angle=3, dihedral/improper=4
        CheckConstraint(
            """
            CASE coordinate_kind
                WHEN 'bond' THEN atom3_index IS NULL AND atom4_index IS NULL
                WHEN 'angle' THEN atom3_index IS NOT NULL AND atom4_index IS NULL
                ELSE atom3_index IS NOT NULL AND atom4_index IS NOT NULL
            END
            """,
            name="coordinate_arity_matches_kind",
        ),
        CheckConstraint(
            "step_count IS NULL OR step_count >= 1",
            name="step_count_ge_1",
        ),
        CheckConstraint(
            "resolution_degrees IS NULL OR resolution_degrees >= 1",
            name="resolution_degrees_ge_1",
        ),
        CheckConstraint(
            "symmetry_number IS NULL OR symmetry_number >= 1",
            name="symmetry_number_ge_1",
        ),
    )


class CalculationConstraint(Base):
    """Geometric constraint applied to a calculation.

    Generalizes beyond scan-only constraints: supports constrained
    optimizations, TS searches, scans, and IRC setups.  Constraint
    kinds include internal coordinates (bond, angle, dihedral, improper)
    and Cartesian freezes (cartesian_atom).

    Arity by kind:
    - ``cartesian_atom``: 1 atom (atom2/3/4 = NULL)
    - ``bond``: 2 atoms
    - ``angle``: 3 atoms
    - ``dihedral``/``improper``: 4 atoms
    """

    __tablename__ = "calculation_constraint"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    constraint_index: Mapped[int] = mapped_column(Integer, primary_key=True)

    constraint_kind: Mapped[ConstraintKind] = mapped_column(
        SAEnum(ConstraintKind, name="constraint_kind"),
        nullable=False,
    )
    atom1_index: Mapped[int] = mapped_column(Integer, nullable=False)
    atom2_index: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    atom3_index: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    atom4_index: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    target_value: Mapped[Optional[float]] = mapped_column(nullable=True)

    calculation: Mapped["Calculation"] = relationship(back_populates="constraints")

    __table_args__ = (
        CheckConstraint(
            "constraint_index >= 1",
            name="constraint_index_ge_1",
        ),
        CheckConstraint("atom1_index >= 1", name="atom1_index_ge_1"),
        CheckConstraint(
            "atom2_index IS NULL OR atom2_index >= 1",
            name="atom2_index_ge_1",
        ),
        CheckConstraint(
            "atom3_index IS NULL OR atom3_index >= 1",
            name="atom3_index_ge_1",
        ),
        CheckConstraint(
            "atom4_index IS NULL OR atom4_index >= 1",
            name="atom4_index_ge_1",
        ),
        # Arity enforcement by constraint kind
        CheckConstraint(
            """
            CASE constraint_kind
                WHEN 'cartesian_atom' THEN atom2_index IS NULL AND atom3_index IS NULL AND atom4_index IS NULL
                WHEN 'bond' THEN atom2_index IS NOT NULL AND atom3_index IS NULL AND atom4_index IS NULL
                WHEN 'angle' THEN atom2_index IS NOT NULL AND atom3_index IS NOT NULL AND atom4_index IS NULL
                ELSE atom2_index IS NOT NULL AND atom3_index IS NOT NULL AND atom4_index IS NOT NULL
            END
            """,
            name="constraint_arity_matches_kind",
        ),
    )


class CalculationScanPoint(Base):
    """One sampled point on a scan surface."""

    __tablename__ = "calc_scan_point"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    point_index: Mapped[int] = mapped_column(Integer, primary_key=True)

    electronic_energy_hartree: Mapped[Optional[float]] = mapped_column(nullable=True)
    relative_energy_kj_mol: Mapped[Optional[float]] = mapped_column(nullable=True)
    geometry_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("geometry.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
    )
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    calculation: Mapped["Calculation"] = relationship(back_populates="scan_points")
    geometry: Mapped[Optional["Geometry"]] = relationship()
    coordinate_values: Mapped[list["CalculationScanPointCoordinateValue"]] = (
        relationship(
            back_populates="scan_point",
            cascade="all, delete-orphan",
            overlaps="point_coordinate_values,coordinate",
        )
    )

    __table_args__ = (CheckConstraint("point_index >= 1", name="point_index_ge_1"),)


class CalculationScanPointCoordinateValue(Base):
    """Coordinate values for one sampled scan point.

    ``coordinate_value`` is the coordinate itself, not a displacement. See the
    column comment below for the contract; ``app.services.scan_coordinate_conformance``
    is the read-time check that finds deposits that do not conform to it.
    """

    __tablename__ = "calc_scan_point_coordinate_value"

    calculation_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    point_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    coordinate_index: Mapped[int] = mapped_column(Integer, primary_key=True)

    #: The value of the internal coordinate *itself* at this sampled point,
    #: in that coordinate's own unit -- degrees for ``angle``/``dihedral``/
    #: ``improper``, Angstrom for ``bond``. Not a displacement
    #: and not relative to anything: ``calc_scan_coordinate.start_value``/
    #: ``end_value`` are the requested grid's extent (metadata, alongside
    #: ``step_count``/``step_size``), never an anchor added onto this
    #: column to recover the "real" value.
    #:
    #: A periodic coordinate may continue past 360 degrees where doing so
    #: keeps a relaxed, path-dependent sweep monotone (419.867 and 59.867
    #: are the same physical angle; readers take ``mod 360``). Producers
    #: convert before depositing -- a program that prints a relative sweep
    #: necessarily holds the anchor it computed that sweep from, and
    #: applies it before upload. TCKDB does not accept the transformation
    #: and carry it forever, and does not adopt one producer's internal
    #: representation as the database's contract.
    #:
    #: A deposit that stores a sweep relative to the first point does not
    #: conform. ``app.services.scan_coordinate_conformance`` is the
    #: read-time, warn-tier check that finds non-conforming
    #: deposits by recomputing this column from the point's own stored
    #: geometry, without reading ``start_value``/``end_value`` as an
    #: anchor.
    coordinate_value: Mapped[float] = mapped_column(nullable=False)
    value_unit: Mapped[Optional[CoordinateUnit]] = mapped_column(
        SAEnum(CoordinateUnit, name="coordinate_unit", create_type=False),
        nullable=True,
    )

    scan_point: Mapped["CalculationScanPoint"] = relationship(
        back_populates="coordinate_values",
        overlaps="point_coordinate_values,coordinate",
    )
    coordinate: Mapped["CalculationScanCoordinate"] = relationship(
        back_populates="point_coordinate_values",
        overlaps="coordinate_values,scan_point",
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["calculation_id", "point_index"],
            ["calc_scan_point.calculation_id", "calc_scan_point.point_index"],
            deferrable=True,
            initially="IMMEDIATE",
            name="fk_cspcv_calc_id_point_index",
        ),
        ForeignKeyConstraint(
            ["calculation_id", "coordinate_index"],
            [
                "calc_scan_coordinate.calculation_id",
                "calc_scan_coordinate.coordinate_index",
            ],
            deferrable=True,
            initially="IMMEDIATE",
            name="fk_cspcv_calc_id_coordinate_index",
        ),
        CheckConstraint(
            "point_index >= 1",
            name="point_index_ge_1",
        ),
        CheckConstraint(
            "coordinate_index >= 1",
            name="coordinate_index_ge_1",
        ),
    )


class CalculationIRCResult(Base):
    """IRC-level metadata for an IRC calculation.

    Supports both single-direction (Gaussian: one log = one direction)
    and both-directions (ORCA: one log = forward + reverse) IRC runs.

    ``direction`` indicates the overall run mode:
    - ``forward`` / ``reverse`` for single-direction jobs
    - ``both`` for ORCA-style bidirectional IRC

    ``direction``, ``has_forward`` and ``has_reverse`` are nullable, and NULL
    means "the producer did not state it". ``has_forward = false`` is a claim
    that no forward-branch point exists; NULL is not that claim. The columns
    carry no default for the same reason: a default of false would turn every
    unstated flag into that claim.

    Per-point direction is on ``CalculationIRCPoint.direction``.

    ``reaction_coordinate_unit`` is the unit of every point's
    ``reaction_coordinate``; NULL means the unit was not recorded.
    """

    __tablename__ = "calc_irc_result"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    direction: Mapped[Optional[IRCDirection]] = mapped_column(
        SAEnum(IRCDirection, name="irc_direction"),
        nullable=True,
    )
    has_forward: Mapped[Optional[bool]] = mapped_column(nullable=True)
    has_reverse: Mapped[Optional[bool]] = mapped_column(nullable=True)
    ts_point_index: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    point_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    zero_energy_reference_hartree: Mapped[Optional[float]] = mapped_column(
        nullable=True
    )
    reaction_coordinate_unit: Mapped[Optional[PathCoordinateUnit]] = mapped_column(
        SAEnum(PathCoordinateUnit, name="path_coordinate_unit"),
        nullable=True,
    )
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    calculation: Mapped["Calculation"] = relationship(back_populates="irc_result")
    points: Mapped[list["CalculationIRCPoint"]] = relationship(
        primaryjoin=(
            "CalculationIRCResult.calculation_id == "
            "foreign(CalculationIRCPoint.calculation_id)"
        ),
        viewonly=True,
        order_by="CalculationIRCPoint.point_index",
    )

    __table_args__ = (
        CheckConstraint(
            "point_count IS NULL OR point_count >= 0", name="point_count_ge_0"
        ),
    )


class CalculationIRCPoint(Base):
    """One sampled point on an IRC path.

    PK is ``(calculation_id, point_index)``.  ``point_index`` preserves
    the source step number from the log file.

    ``direction`` is set per-point to support both:
    - Gaussian (all points in one direction per log)
    - ORCA (both directions in one log, TS point has direction NULL)

    ``is_ts`` marks the transition-state point (ORCA ``<= TS`` marker,
    or Gaussian point 0).
    """

    __tablename__ = "calc_irc_point"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    point_index: Mapped[int] = mapped_column(Integer, primary_key=True)

    direction: Mapped[Optional[IRCDirection]] = mapped_column(
        SAEnum(IRCDirection, name="irc_direction", create_type=False),
        nullable=True,
    )
    is_ts: Mapped[bool] = mapped_column(default=False)
    reaction_coordinate: Mapped[Optional[float]] = mapped_column(nullable=True)
    electronic_energy_hartree: Mapped[Optional[float]] = mapped_column(nullable=True)
    relative_energy_kj_mol: Mapped[Optional[float]] = mapped_column(nullable=True)
    max_gradient: Mapped[Optional[float]] = mapped_column(nullable=True)
    rms_gradient: Mapped[Optional[float]] = mapped_column(nullable=True)
    geometry_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("geometry.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
    )
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    calculation: Mapped["Calculation"] = relationship(back_populates="irc_points")
    geometry: Mapped[Optional["Geometry"]] = relationship()

    __table_args__ = (CheckConstraint("point_index >= 0", name="point_index_ge_0"),)


class CalculationPathSearchResult(Base):
    """Path-search-level metadata for a calculation that explored a
    reaction path between or from molecular endpoints.

    Generalizes path-based TS-search algorithms (NEB, GSM, growing/
    freezing string, ...). The specific algorithm is data on
    ``method`` rather than a separate ``CalculationType``. The path
    sample (images, nodes, ...) lives in ``calc_path_search_point``.

    ``path_coordinate_unit`` is the unit of every point's
    ``path_coordinate``; NULL means the unit was not recorded.
    """

    __tablename__ = "calc_path_search_result"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    method: Mapped[PathSearchMethod] = mapped_column(
        SAEnum(PathSearchMethod, name="path_search_method"),
        nullable=False,
    )
    is_double_ended: Mapped[Optional[bool]] = mapped_column(nullable=True)
    converged: Mapped[Optional[bool]] = mapped_column(nullable=True)
    n_points: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    selected_ts_point_index: Mapped[Optional[int]] = mapped_column(
        Integer, nullable=True
    )
    climbing_image_index: Mapped[Optional[int]] = mapped_column(
        Integer, nullable=True
    )
    source_endpoint_count: Mapped[Optional[int]] = mapped_column(
        Integer, nullable=True
    )
    zero_energy_reference_hartree: Mapped[Optional[float]] = mapped_column(
        nullable=True
    )
    path_coordinate_unit: Mapped[Optional[PathCoordinateUnit]] = mapped_column(
        SAEnum(PathCoordinateUnit, name="path_coordinate_unit", create_type=False),
        nullable=True,
    )
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    calculation: Mapped["Calculation"] = relationship(
        back_populates="path_search_result"
    )
    points: Mapped[list["CalculationPathSearchPoint"]] = relationship(
        primaryjoin=(
            "CalculationPathSearchResult.calculation_id == "
            "foreign(CalculationPathSearchPoint.calculation_id)"
        ),
        viewonly=True,
        order_by="CalculationPathSearchPoint.point_index",
    )

    __table_args__ = (
        CheckConstraint(
            "n_points IS NULL OR n_points >= 1", name="n_points_ge_1"
        ),
        CheckConstraint(
            "selected_ts_point_index IS NULL OR selected_ts_point_index >= 0",
            name="selected_ts_point_index_ge_0",
        ),
        CheckConstraint(
            "climbing_image_index IS NULL OR climbing_image_index >= 0",
            name="climbing_image_index_ge_0",
        ),
        CheckConstraint(
            "source_endpoint_count IS NULL OR source_endpoint_count >= 1",
            name="source_endpoint_count_ge_1",
        ),
    )


class CalculationPathSearchPoint(Base):
    """One sampled point on a path-search calculation's reaction path.

    Generalizes NEB images, GSM nodes, and string-method path points.
    PK is ``(calculation_id, point_index)``. ``point_index`` preserves
    the source ordering from the algorithm (0 = reactant endpoint for
    double-ended methods).
    """

    __tablename__ = "calc_path_search_point"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    point_index: Mapped[int] = mapped_column(Integer, primary_key=True)

    electronic_energy_hartree: Mapped[Optional[float]] = mapped_column(nullable=True)
    relative_energy_kj_mol: Mapped[Optional[float]] = mapped_column(nullable=True)
    path_coordinate: Mapped[Optional[float]] = mapped_column(nullable=True)
    max_force: Mapped[Optional[float]] = mapped_column(nullable=True)
    rms_force: Mapped[Optional[float]] = mapped_column(nullable=True)
    max_gradient: Mapped[Optional[float]] = mapped_column(nullable=True)
    rms_gradient: Mapped[Optional[float]] = mapped_column(nullable=True)
    is_ts_guess: Mapped[bool] = mapped_column(default=False)
    is_climbing_image: Mapped[bool] = mapped_column(default=False)
    geometry_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("geometry.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
    )
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    calculation: Mapped["Calculation"] = relationship(
        back_populates="path_search_points"
    )
    geometry: Mapped[Optional["Geometry"]] = relationship()

    __table_args__ = (
        CheckConstraint("point_index >= 0", name="point_index_ge_0"),
    )


class CalculationArtifact(Base, TimestampMixin, CreatedByMixin, PublicRefMixin):
    """Append-only artifact metadata: bytes-on-S3 plus minimal upload context.

    Each row records ONE upload event for ONE file attached to ONE
    calculation. Rows are intentionally append-only — duplicate uploads
    of the same content (same sha256) produce two rows pointing at the
    same content-addressed object. The row carries the original
    ``filename`` and uploading ``created_by`` so the audit trail is
    meaningful even when the bytes alone are opaque (e.g. binary
    checkpoints).

    ``sha256``, ``bytes`` and ``uri`` describe the stored object. A Gaussian
    output log is masked at upload (:mod:`app.services.artifact_masking`), so
    they describe the masked file, and ``original_sha256`` with
    ``masking_rule`` and ``masking_rule_version`` record what was uploaded and
    how it was changed. They are all NULL for a file that was stored as it came.

    Note: ``checkpoint`` and ``formatted_checkpoint`` are supported
    artifact kinds, but they are opt-in and expensive. Producers should default to ``output_log`` only. Checkpoint-class
    artifacts are mainly useful for curated reanalysis, restart/debug
    scenarios, or exact binary audit trails — not routine bulk upload.

    ``public_ref`` (``art_`` prefix, via :class:`PublicRefMixin`) is
    opaque, not content-derived: this table is an append-only upload
    log, and two rows with identical bytes (same ``sha256``) are two
    distinct upload events that must stay separately citable — the same
    reasoning as ``ArtifactIntegrityEvent``. See ``backend/docs/deployment/migrations.md``
    ("Public-ref backfill") for the checklist this column follows.
    """

    __tablename__ = "calculation_artifact"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    calculation_id: Mapped[int] = mapped_column(
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
        index=True,
    )
    kind: Mapped[ArtifactKind] = mapped_column(
        SAEnum(ArtifactKind, name="artifact_kind"),
        nullable=False,
        index=True,
    )
    uri: Mapped[str] = mapped_column(Text, nullable=False)
    sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False, index=True)
    bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # created_by from CreatedByMixin (nullable FK to app_user.id)
    # created_at from TimestampMixin

    #: What the object at this row's ``(sha256, encoding)`` key holds. ``sha256``, ``bytes`` and ``uri`` always
    #: describe the raw content, whatever the encoding.
    storage_encoding: Mapped[ArtifactStorageEncoding] = mapped_column(
        SAEnum(ArtifactStorageEncoding, name="artifact_storage_encoding"),
        nullable=False,
        server_default=ArtifactStorageEncoding.identity.value,
    )
    #: Size of the stored object; NULL while it is held uncompressed.
    stored_bytes: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)

    #: SHA-256 of the file as uploaded, when masking changed it: ``sha256`` is then the digest of the masked bytes
    #: actually stored. NULL when nothing was masked. Two uploads that differ only in masked values share ``sha256``
    #: and record different originals.
    original_sha256: Mapped[Optional[str]] = mapped_column(CHAR(64), nullable=True)
    #: The rule that masked the upload and its version; NULL exactly when ``original_sha256`` is.
    masking_rule: Mapped[Optional[ArtifactMaskingRule]] = mapped_column(
        SAEnum(ArtifactMaskingRule, name="artifact_masking_rule"), nullable=True
    )
    masking_rule_version: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)

    calculation: Mapped["Calculation"] = relationship(back_populates="artifacts")

    #: Recorded custody breaks for the *object* this row points at.
    #:
    #: Joined on ``sha256``, not on a foreign key, and that is the whole
    #: point. The store is content-addressed: N artifact rows across N
    #: calculations may share one object, and if that object's bytes stop
    #: matching their digest then every one of those rows is affected —
    #: not just the row whose download happened to discover it. A
    #: per-row FK would let a corrupt object condemn one record and leave
    #: its N-1 twins reading as sound.
    #:
    #: ``lazy="selectin"`` rather than a loader option at each call site.
    #: Many read paths ``selectinload(Calculation.artifacts)`` on
    #: the way to a trust evaluation, and a custody break that is only
    #: visible to the paths someone remembered to annotate would be a
    #: silent gap. The price is one extra
    #: indexed ``sha256 IN (...)`` per artifact-loading statement, which
    #: returns nothing in the normal case; verifying custody is not free
    #: and this is the bounded, constant version of the bill.
    #:
    #: ``order_by`` is ``id`` because the trust evaluator reads the last
    #: element as *the latest observation*, and that definition is owned
    #: by
    #: :func:`app.services.artifact_integrity.latest_integrity_observations`.
    #: This relationship exists rather than a call to the owner because
    #: the evaluator has no session -- it grades already-loaded rows, and
    #: making a hard-fail decision depend on a query would put custody
    #: back behind a loader option someone has to remember. The two are
    #: held equal by an equivalence test over a generated population
    #: (``tests/services/test_artifact_integrity.py``), not by this note.
    integrity_events: Mapped[list["ArtifactIntegrityEvent"]] = relationship(
        primaryjoin=lambda: foreign(ArtifactIntegrityEvent.sha256)
        == CalculationArtifact.sha256,
        viewonly=True,
        lazy="selectin",
        order_by="ArtifactIntegrityEvent.id",
    )

    __table_args__ = (
        CheckConstraint(
            "sha256 ~ '^[0-9a-f]{64}$'",
            name="sha256_lower_hex",
        ),
        CheckConstraint("bytes > 0", name="bytes_gt_0"),
        CheckConstraint(
            "(storage_encoding = 'identity' AND stored_bytes IS NULL) "
            "OR (storage_encoding = 'zstd' AND stored_bytes IS NOT NULL AND stored_bytes > 0)",
            name="storage_encoding_shape",
        ),
        CheckConstraint("original_sha256 ~ '^[0-9a-f]{64}$'", name="original_sha256_lower_hex"),
        CheckConstraint(
            "(original_sha256 IS NULL AND masking_rule IS NULL AND masking_rule_version IS NULL) "
            "OR (original_sha256 IS NOT NULL AND masking_rule IS NOT NULL "
            "AND masking_rule_version IS NOT NULL AND masking_rule_version >= 1 "
            "AND original_sha256 <> sha256)",
            name="artifact_masking_shape",
        ),
        Index(
            "ix_calculation_artifact_original_sha256",
            "original_sha256",
            postgresql_where=text("original_sha256 IS NOT NULL"),
        ),
    )


class ArtifactIntegrityEvent(Base, TimestampMixin, CreatedByMixin, PublicRefMixin):
    """One observation about TCKDB's custody of a stored artifact.

    Append-only. A row here says: *at this moment, the bytes behind this
    content-addressed digest were / were not the bytes TCKDB claims to
    hold.* A break is not an HTTP incident and not a transient error — it
    is corruption of stored evidence, or a swapped object, and TCKDB
    refuses payloads for less. A log line is not a record; this table is.

    Nothing here is ever updated or deleted, including on repair. An
    object restored to its correct bytes is a **new** observation
    (``finding='verified'``) that supersedes the older break, and a check
    constraint requires it to carry a digest matching the key — so a hard
    fail can be cleared by evidence and never by assertion. The trust
    evaluator reads the *latest* observation per digest, which is what
    keeps the label a judgement rather than a trap.

    Keyed by digest, not by row
    ---------------------------
    ``sha256`` is NOT NULL and is the primary handle; ``artifact_id`` is
    nullable and merely names the row that led us to look. In a
    content-addressed store the unit of corruption is the *object*, and
    an object may be shared by many ``calculation_artifact`` rows or —
    on the ``store_artifact`` dedup path — by none yet, because the row
    that would have referenced it is being refused. Both cases have to be
    recordable.

    Telling the three causes apart
    ------------------------------
    A digest mismatch has three distinct causes with three different
    remedies, and the row captures enough to separate them without a
    second investigation:

    ==================================================  ==========================================
    Evidence in the row                                  Reading
    ==================================================  ==========================================
    ``object_last_modified_at`` materially later than    The object was **modified after write**.
    ``artifact_recorded_at``                             Look for a writer with bucket
                                                         credentials; the ingest was sound.
    ``object_last_modified_at`` at or before             We **never stored what we said we did**.
    ``artifact_recorded_at``, and ``object_etag``        The digest was computed over different
    consistent with the bytes read                       bytes than were PUT. Look at the ingest
                                                         path, not the store.
    ``object_etag`` inconsistent with the bytes read,    The **store returned wrong bytes** on this
    or ``object_content_length`` disagreeing with        read. The object may still be sound;
    ``observed_bytes``                                   re-read before condemning it.
    ==================================================  ==========================================

    ``artifact_recorded_at`` is a *copy* of the artifact row's
    ``created_at`` taken at detection rather than a join, so the
    comparison above survives the artifact row being removed and does not
    depend on a correspondence this table exists to doubt.

    Consequence
    -----------
    The existence of a row here is what
    :class:`~app.services.trust.models.HardFailReason.artifact_integrity_failed`
    reads. Detection therefore has a read-time consequence for *every*
    reader of the owning calculation, not only for whoever requested the
    download.

    Citable
    -------
    ``public_ref`` (``aie_``) exists because the consequence is cited.
    The reproducibility rubric copies this record's verdict for artifacts
    it does not read itself and names the observation it copied, so a
    curator holding that citation has to be able to resolve it -- a row id
    would not do, because the read surface strips row ids by policy. Opaque rather than content-derived: an
    observation is an event, and two identical-looking observations of
    the same object months apart are the whole point of an append-only
    log.
    """

    __tablename__ = "artifact_integrity_event"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    #: The content-addressed object whose custody broke. The handle.
    sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False, index=True)

    #: The row that led us to read the object, when there was one.
    #: NULL on the ``store_dedup_verification`` path, where the upload
    #: whose row would have referenced it is being refused.
    artifact_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("calculation_artifact.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
        index=True,
    )

    finding: Mapped[ArtifactIntegrityFinding] = mapped_column(
        SAEnum(ArtifactIntegrityFinding, name="artifact_integrity_finding"),
        nullable=False,
    )
    detected_during: Mapped[ArtifactIntegrityDetectionContext] = mapped_column(
        SAEnum(
            ArtifactIntegrityDetectionContext,
            name="artifact_integrity_detection_context",
        ),
        nullable=False,
    )

    #: What the database said the object should be, copied at detection.
    expected_bytes: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    #: What was actually read back. NULL when the object was absent.
    observed_sha256: Mapped[Optional[str]] = mapped_column(CHAR(64), nullable=True)
    observed_bytes: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)

    #: Object metadata as the store reported it at detection (HEAD), best
    #: effort. These three columns are the cause discriminators above; a
    #: store that cannot be reached for metadata leaves them NULL and the
    #: row still records that the failure happened.
    object_last_modified_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=False), nullable=True
    )
    object_etag: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    object_content_length: Mapped[Optional[int]] = mapped_column(
        BigInteger, nullable=True
    )

    #: Copy of ``calculation_artifact.created_at`` — when TCKDB says it
    #: took custody. Compared against ``object_last_modified_at``.
    artifact_recorded_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=False), nullable=True
    )

    #: The verifier's own message. Prose, for the operator; every
    #: machine-readable fact is in a column above.
    detail: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # created_by from CreatedByMixin — the reader who hit it, when a
    # request actor is in scope. NULL for the sweep.
    # created_at from TimestampMixin — when it was detected.

    artifact: Mapped[Optional["CalculationArtifact"]] = relationship(
        foreign_keys=[artifact_id],
    )

    __table_args__ = (
        CheckConstraint(
            "sha256 ~ '^[0-9a-f]{64}$'",
            name="sha256_lower_hex",
        ),
        CheckConstraint(
            "observed_sha256 IS NULL OR observed_sha256 ~ '^[0-9a-f]{64}$'",
            name="observed_sha256_lower_hex",
        ),
        # An object that is missing cannot have been read, and an object
        # whose digest mismatched must say what it read instead —
        # otherwise the row records an alarm without its evidence.
        CheckConstraint(
            "(finding = 'object_missing' AND observed_sha256 IS NULL) "
            "OR (finding <> 'object_missing' AND observed_sha256 IS NOT NULL)",
            name="observed_digest_present_iff_read",
        ),
        # A clearing observation has to carry its own proof. Recording
        # ``verified`` without the matching digest would let an operator
        # clear a hard fail by assertion, which is precisely the move
        # this table exists to make impossible.
        CheckConstraint(
            "finding <> 'verified' OR observed_sha256 = sha256",
            name="verified_requires_matching_digest",
        ),
        Index(
            "ix_artifact_integrity_event_sha256_created_at",
            "sha256",
            "created_at",
        ),
    )


class CalculationParameterVocab(Base, TimestampMixin):
    """Ontology seed for canonical parameter keys.

    Keyed by canonical_key (not a surrogate ID) — the key itself is the
    stable semantic handle.  Classification flags enable filtering: e.g.
    ``affects_scientific_result = true`` selects only parameters that matter
    for "same setup" comparisons.
    """

    __tablename__ = "calculation_parameter_vocab"

    canonical_key: Mapped[str] = mapped_column(Text, primary_key=True)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    expected_value_type: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, doc="Expected type: bool, int, float, string, enum"
    )
    affects_scientific_result: Mapped[Optional[bool]] = mapped_column(
        nullable=True,
        doc="Can materially affect the scientific result or comparability",
    )
    affects_numerics: Mapped[Optional[bool]] = mapped_column(
        nullable=True,
        doc="Affects numerical precision / convergence behaviour",
    )
    affects_resources: Mapped[Optional[bool]] = mapped_column(
        nullable=True,
        doc="Operational / resource / bookkeeping only",
    )
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    parameters: Mapped[list["CalculationParameter"]] = relationship(
        back_populates="vocab",
    )


class CalculationParameter(Base, TimestampMixin):
    """EAV-style parsed parameter from an ESS calculation.

    Stores both raw (software-specific) and canonical (normalized) key/value
    pairs.  Software identity is derived via calculation → software_release → software,
    not duplicated here.
    """

    __tablename__ = "calculation_parameter"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    calculation_id: Mapped[int] = mapped_column(
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )

    raw_key: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_key: Mapped[Optional[str]] = mapped_column(
        ForeignKey(
            "calculation_parameter_vocab.canonical_key",
            deferrable=True,
            initially="IMMEDIATE",
            name="fk_calculation_parameter_canonical_key",
        ),
        nullable=True,
    )
    raw_value: Mapped[str] = mapped_column(Text, nullable=False)
    canonical_value: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    section: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, doc="Route-line section: opt, scf, integral, grid, resource"
    )
    value_type: Mapped[Optional[str]] = mapped_column(
        Text, nullable=True, doc="Hint for consumers: bool, int, float, string, enum"
    )
    unit: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    parameter_index: Mapped[Optional[int]] = mapped_column(
        Integer, nullable=True, doc="Ordering for repeated/positional options"
    )
    source: Mapped[ParameterSource] = mapped_column(
        SAEnum(ParameterSource, name="calculation_parameter_source"),
        nullable=False,
        default=ParameterSource.upload,
        server_default=ParameterSource.upload.value,
        doc="Row provenance: parser-extracted, upload-supplied, or curated.",
    )
    parser_name: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        doc="Name of the parser that produced this row, when source='parser'.",
    )
    parser_version: Mapped[Optional[str]] = mapped_column(
        Text,
        nullable=True,
        doc="Version of that parser, as text, when source='parser'.",
    )
    artifact_kind: Mapped[Optional[ArtifactKind]] = mapped_column(
        SAEnum(ArtifactKind, name="artifact_kind", create_type=False),
        nullable=True,
        doc=(
            "Which uploaded artifact a parser row was read from: 'input' (the deck) or 'output_log' (the "
            "input echoed in a log). NULL for upload and curated rows. A re-parse replaces only the rows of "
            "its own kind; where both kinds state the same setting the deck's row is the one kept."
        ),
    )

    statement_kind: Mapped[Optional[ParameterStatementKind]] = mapped_column(
        SAEnum(ParameterStatementKind, name="parameter_statement_kind"),
        nullable=True,
        doc=(
            "What a parser row says: 'requested' (the deck, or the input a log echoes, asked for it) or "
            "'reported' (the output log prints it as the value the program used). NULL for upload and curated rows. "
            "A reported row exists only for an output log."
        ),
    )

    calculation: Mapped["Calculation"] = relationship(back_populates="parameters")
    vocab: Mapped[Optional["CalculationParameterVocab"]] = relationship(
        back_populates="parameters",
    )

    __table_args__ = (
        Index("ix_calculation_parameter_calculation_id", "calculation_id"),
        Index("ix_calculation_parameter_canonical_key", "canonical_key"),
        Index(
            "ix_calculation_parameter_raw_key_section",
            "raw_key",
            "section",
        ),
        Index(
            "ix_calculation_parameter_canonical_key_value",
            "canonical_key",
            "canonical_value",
        ),
        Index(
            "ix_calculation_parameter_source",
            "calculation_id",
            "source",
        ),
        CheckConstraint(
            "parameter_index IS NULL OR parameter_index >= 0",
            name="parameter_index_ge_0",
        ),
        CheckConstraint(
            "artifact_kind IS NULL OR (source = 'parser' AND artifact_kind IN ('input', 'output_log'))",
            name="artifact_kind_parser_input_or_log",
        ),
        CheckConstraint(
            "statement_kind IS NULL OR (source = 'parser' AND "
            "(statement_kind = 'requested' OR artifact_kind = 'output_log'))",
            name="statement_kind_reported_from_log",
        ),
    )


class CalculationGeometryValidation(Base, TimestampMixin):
    """Evidence that a calculation's output geometry preserves the intended molecular identity.

    This is a *structure-consistency* check: it compares the calculation's
    output geometry (and optionally its input geometry) against the declared
    species identity, using graph isomorphism as the identity criterion and
    Kabsch-aligned RMSD as a suspicion signal. It is intended to catch cases
    where an optimization rearranged the molecule, broke or formed bonds,
    dissociated the species, transferred a proton, or otherwise produced a
    different chemical identity than the one being claimed.

    What this is NOT:

    * **Not SCF / wavefunction stability.** Whether the electronic
      wavefunction is stable with respect to orbital rotations
      (Gaussian ``Stable`` / ``Stable=Opt``, ORCA stability analysis) lives
      in :class:`CalculationSCFStability` (``calc_scf_stability``). That is
      an electronic-structure check, not a geometry/identity check.
    * **Not frequency / stationary-point validation.** Whether the geometry
      is a minimum vs. a saddle (number of imaginary frequencies, Hessian
      character) lives on the frequency result tables, not here.

    One row per calculation (PK = ``calculation_id``). Absence of a row means
    geometry validation was not performed; it does not mean the geometry is
    invalid. The record-producing service is
    :func:`app.services.geometry_validation.validate_calculation_geometry`,
    wired into the computed-species and computed-reaction bundle workflows
    for species-side opt calcs (TS opt is intentionally deferred to a
    future reaction-aware validator).

    **Interpreting a ``fail`` row.** A ``validation_status=fail`` row means
    "the automated identity validator found a mismatch," **not** "the
    calculation is scientifically invalid." Connectivity perception from
    XYZ is imperfect for weak complexes, stretched or partially broken
    bonds, radicals, charged species, loose conformers, and
    proton-transfer-like geometries — all of which can legitimately
    produce false-positive ``fail`` rows even when the underlying
    calculation is fine. These rows are intended as *curator attention*
    signals, not as inputs to automatic rejection or quality gating.
    """

    __tablename__ = "calc_geometry_validation"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    input_geometry_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("geometry.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
    )
    output_geometry_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("geometry.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
    )
    species_smiles: Mapped[str] = mapped_column(Text, nullable=False)
    is_isomorphic: Mapped[bool] = mapped_column(nullable=False)
    rmsd: Mapped[Optional[float]] = mapped_column(nullable=True)
    atom_mapping: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    n_mappings: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    validation_status: Mapped[ValidationStatus] = mapped_column(
        SAEnum(ValidationStatus, name="validation_status"),
        nullable=False,
    )
    validation_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    rmsd_warning_threshold: Mapped[Optional[float]] = mapped_column(nullable=True)

    calculation: Mapped["Calculation"] = relationship(
        back_populates="geometry_validation"
    )
    input_geometry: Mapped[Optional["Geometry"]] = relationship(
        foreign_keys=[input_geometry_id],
    )
    output_geometry: Mapped[Optional["Geometry"]] = relationship(
        foreign_keys=[output_geometry_id],
    )


class CalculationSCFStability(Base, TimestampMixin, CreatedByMixin):
    """SCF wavefunction stability evidence for a calculation.

    A row exists only when a stability analysis was actually attempted
    by the producer. Absence of a row means "not checked" — read APIs
    project this as :attr:`SCFStabilityStatus` with no stored value;
    no row is inserted to represent ``not_checked``.

    Producer contract (not enforced by DB constraint, deliberately):

    * Emit ``status = stable`` only when an SCF/wavefunction stability
      analysis was observed. Ordinary SCF convergence is NOT enough.
    * If unsure whether a stability analysis was performed, omit the
      block entirely so the read API projects ``not_checked``.
    * Use ``status = inconclusive`` only when a stability analysis was
      clearly attempted but its result could not be parsed.
    """

    __tablename__ = "calc_scf_stability"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    status: Mapped[SCFStabilityStatus] = mapped_column(
        SAEnum(SCFStabilityStatus, name="scf_stability_status"),
        nullable=False,
    )
    lowest_eigenvalue: Mapped[Optional[float]] = mapped_column(nullable=True)
    instability_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    instability_type: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reoptimized_wavefunction: Mapped[Optional[bool]] = mapped_column(nullable=True)
    source_calculation_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
    )
    source_artifact_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey(
            "calculation_artifact.id", deferrable=True, initially="IMMEDIATE"
        ),
        nullable=True,
    )
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    calculation: Mapped["Calculation"] = relationship(
        back_populates="scf_stability",
        foreign_keys=[calculation_id],
    )
    source_calculation: Mapped[Optional["Calculation"]] = relationship(
        foreign_keys=[source_calculation_id],
    )
    source_artifact: Mapped[Optional["CalculationArtifact"]] = relationship(
        foreign_keys=[source_artifact_id],
    )

    __table_args__ = (
        CheckConstraint(
            "instability_count IS NULL OR instability_count >= 0",
            name="instability_count_ge_0",
        ),
        CheckConstraint(
            "NOT (status = 'stable' AND reoptimized_wavefunction IS TRUE)",
            name="stable_no_reopt",
        ),
        CheckConstraint(
            "NOT (status = 'stabilized' AND instability_count = 0)",
            name="stabilized_has_instability",
        ),
    )


class CalculationHessian(Base, TimestampMixin, CreatedByMixin):
    """Cartesian second-derivative (Hessian) matrix for a calculation.

    A one-row-per-calculation side table (absent by default, like
    :class:`CalculationSCFStability`). Stores the packed lower triangle
    (including the diagonal) of the symmetric 3N×3N Cartesian
    force-constant matrix, row-major, in fixed units of hartree/bohr².
    The matrix is meaningless without its atomic configuration, ordering,
    and orientation, so ``geometry_id`` is mandatory: it binds the Hessian
    to the exact :class:`~app.db.models.geometry.Geometry` it was computed
    at (deduped through the content-addressed geometry seam, so it usually
    coincides with the calculation's input geometry with no duplication).
    """

    __tablename__ = "calc_hessian"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    geometry_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("geometry.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )
    natoms: Mapped[int] = mapped_column(Integer, nullable=False)
    lower_triangle_hartree_bohr2: Mapped[list[float]] = mapped_column(
        ARRAY(Float), nullable=False
    )
    source: Mapped[HessianSource] = mapped_column(
        SAEnum(HessianSource, name="hessian_source"),
        nullable=False,
    )
    parser_name: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    parser_version: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    calculation: Mapped["Calculation"] = relationship(
        back_populates="hessian",
        foreign_keys=[calculation_id],
    )
    geometry: Mapped["Geometry"] = relationship(foreign_keys=[geometry_id])

    __table_args__ = (
        CheckConstraint("natoms >= 1", name="hessian_natoms_ge_1"),
        # Packed lower triangle (with diagonal) of a symmetric 3N×3N matrix
        # has exactly 3N(3N+1)/2 entries.
        CheckConstraint(
            "cardinality(lower_triangle_hartree_bohr2) "
            "= (3 * natoms) * (3 * natoms + 1) / 2",
            name="hessian_lower_triangle_cardinality",
        ),
    )


class CalculationWavefunctionDiagnostic(Base, TimestampMixin, CreatedByMixin):
    """Parsed coupled-cluster / multireference diagnostics for a calculation.

    Carries scalar diagnostics emitted by the ESS at parse time — T1
    (Lee–Taylor), D1 (Janssen and Nielsen, 1998), the norm of the T1 amplitude vector,
    and the largest T2 amplitude. The row is producer-supplied evidence
    about the reliability of the electronic-structure result; the table
    itself carries no thresholds and no "good/bad" labels.

    One advisory reads it (``app.services.wavefunction_reliability_warnings``):
    a closed-shell, restricted-reference coupled-cluster calculation (entry
    multiplicity 1; unrestricted (U) and RO methods are out of scope) whose
    ``t1_diagnostic`` is strictly above 0.02 (Lee and Taylor, 1989) earns the
    deposit warning ``t1_diagnostic_above_closed_shell_threshold``. The reasons
    are closed shell only (the one regime where every program computes the
    same quantity), a primary source for the number, and wording that does not
    judge (the sentence says "above the rule of thumb" and that T1 does not by
    itself establish multireference character). Open-shell and unrestricted
    T1, and D1, are stored and shown, never thresholded.

    Producer contract (not enforced by DB):

    * Emit a row only when at least one diagnostic was actually parsed
      from the calculation output. Absence of a row reads as "not parsed
      / not applicable / not reported" — there is no ``not_checked``
      enum.
    * Spin-contamination signals (``<S^2>``) are NOT carried here; they
      live in ``calc_spin_diagnostic``.
    """

    __tablename__ = "calc_wavefunction_diagnostic"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    t1_diagnostic: Mapped[Optional[float]] = mapped_column(nullable=True)
    d1_diagnostic: Mapped[Optional[float]] = mapped_column(nullable=True)
    t1_norm: Mapped[Optional[float]] = mapped_column(nullable=True)
    largest_t2_amplitude: Mapped[Optional[float]] = mapped_column(nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    calculation: Mapped["Calculation"] = relationship(
        back_populates="wavefunction_diagnostic",
    )

    __table_args__ = (
        CheckConstraint(
            "t1_diagnostic IS NULL OR t1_diagnostic >= 0",
            name="t1_diagnostic_ge_0",
        ),
        CheckConstraint(
            "d1_diagnostic IS NULL OR d1_diagnostic >= 0",
            name="d1_diagnostic_ge_0",
        ),
        CheckConstraint(
            "t1_norm IS NULL OR t1_norm >= 0",
            name="t1_norm_ge_0",
        ),
        CheckConstraint(
            "largest_t2_amplitude IS NULL OR largest_t2_amplitude >= 0",
            name="largest_t2_amplitude_ge_0",
        ),
    )


class CalculationSpinDiagnostic(Base, TimestampMixin, CreatedByMixin):
    """Parsed spin-contamination ``<S^2>`` evidence for a calculation.

    The companion to :class:`CalculationWavefunctionDiagnostic`: where that
    table carries coupled-cluster / multireference scalars, this one carries
    the spin-contamination signals an ESS reports for an *unrestricted*
    calculation — the observed ``<S^2>``, the ideal ``S(S+1)`` for the target
    spin state, and (when the software prints it) the ``<S^2>`` after
    annihilation of the first spin contaminant. The row is producer-supplied
    evidence about the quality of the electronic-structure result; the table
    itself carries no thresholds and no "clean / contaminated" labels.

    Two advisories read it (``app.services.wavefunction_reliability_warnings``). Both are
    deposit warnings on the calculation only; the row is stored as deposited.
    ``spin_contamination_above_conventional_threshold`` fires when ``s_squared``
    is strictly more than 0.1 from ``S(S+1)`` with ``S`` taken from the
    declared multiplicity of the entry (never from a printed value);
    0.1 is a convention of the field, not a finding and not any paper's
    recommendation, and the sentence says so. ``spin_expected_contradicts_multiplicity``
    fires when ``s_squared_expected`` differs from the entry's ``S(S+1)`` by
    more than 0.001.

    ``<S^2>`` values are held here; T1/D1 are in ``calc_wavefunction_diagnostic``.

    Producer contract (not enforced by DB):

    * Emit a row only when ``<S^2>`` was actually parsed from the calculation
      output. Absence of a row reads as "not parsed / not applicable / not
      reported" — there is no ``not_checked`` sentinel.
    * Applies to any UNRESTRICTED calculation (not just coupled cluster);
      restricted (closed-shell / RO) runs have no ``<S^2>`` contamination to
      report and should omit the block.
    """

    __tablename__ = "calc_spin_diagnostic"

    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    s_squared: Mapped[float] = mapped_column(nullable=False)
    s_squared_expected: Mapped[Optional[float]] = mapped_column(nullable=True)
    s_squared_annihilated: Mapped[Optional[float]] = mapped_column(nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    calculation: Mapped["Calculation"] = relationship(
        back_populates="spin_diagnostic",
    )

    __table_args__ = (
        CheckConstraint(
            "s_squared >= 0",
            name="s_squared_ge_0",
        ),
        CheckConstraint(
            "s_squared_expected IS NULL OR s_squared_expected >= 0",
            name="s_squared_expected_ge_0",
        ),
        CheckConstraint(
            "s_squared_annihilated IS NULL OR s_squared_annihilated >= 0",
            name="s_squared_annihilated_ge_0",
        ),
    )
