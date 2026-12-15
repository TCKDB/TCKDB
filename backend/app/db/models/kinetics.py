from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    Double,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, CreatedByMixin, PublicRefMixin, TimestampMixin
from app.db.models.common import (
    ArrheniusAUnits,
    CaptureModel,
    EnergyCorrectionConvention,
    EnergyZeroConvention,
    KineticsArtifactKind,
    KineticsCalculationRole,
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
    ScientificOriginKind,
    TunnelingModel,
)

if TYPE_CHECKING:
    from app.db.models.calculation import Calculation, CalculationArtifact
    from app.db.models.level_of_theory import LevelOfTheory
    from app.db.models.literature import Literature
    from app.db.models.network_pdep import NetworkChannel, NetworkKinetics
    from app.db.models.reaction import ReactionEntry
    from app.db.models.software import SoftwareRelease
    from app.db.models.species import ConformerSelection, Species, SpeciesEntry
    from app.db.models.statmech import Statmech
    from app.db.models.transition_state import TransitionStateEntry
    from app.db.models.workflow import WorkflowToolRelease


class KineticsDetermination(Base, TimestampMixin, CreatedByMixin, PublicRefMixin):
    """One complete determination of a rate: what several kinetics records are fits of.

    A measurement set or one computed rate. Fitted representations of it (an Arrhenius
    fit and a Chebyshev fit of the same data) point here and share it, so they are not
    counted as independent support for one another; separate physical calculations or
    measurements are separate rows.

    **Identity, not provenance.** Its identity is content: the reaction entry, the direction,
    the declared target (the whole reaction, or one channel named by a transition-state entry
    or a network channel), the source attribution (literature, workflow-tool release) and a
    source-scoped ``determination_key``. ``identity_hash`` is the digest of that content,
    unique, so the same content resolves to one row and an upload that restates it joins it.

    **Immutable from creation**, including while shared by several records: a trigger refuses
    every UPDATE (``trg_kinetics_determination_immutable``). A record that needs a different
    determination joins another row; it does not change this one.

    The columns are deliberately the ones that *say what the rate is of*. Nothing here is
    inferred from a record's own columns: a determination exists only because a depositor
    stated one. Records deposited without one have no determination and read as unresolved.
    """

    __tablename__ = "kinetics_determination"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    reaction_entry_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("reaction_entry.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
        index=True,
    )
    direction: Mapped[KineticsDirection] = mapped_column(
        SAEnum(KineticsDirection, name="kinetics_direction", create_type=False),
        nullable=False,
    )
    target_kind: Mapped[KineticsDeterminationTargetKind] = mapped_column(
        SAEnum(KineticsDeterminationTargetKind, name="kinetics_determination_target_kind"),
        nullable=False,
    )
    target_transition_state_entry_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey(
            "transition_state_entry.id",
            name="fk_kinetics_determination_target_ts_entry",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        nullable=True,
        index=True,
    )
    target_network_channel_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey(
            "network_channel.id",
            name="fk_kinetics_determination_target_network_channel",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        nullable=True,
    )
    literature_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("literature.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
    )
    workflow_tool_release_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey(
            "workflow_tool_release.id",
            name="fk_kinetics_determination_workflow_tool_release",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        nullable=True,
    )
    determination_key: Mapped[str] = mapped_column(Text, nullable=False)
    identity_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)

    reaction_entry: Mapped["ReactionEntry"] = relationship()
    target_transition_state_entry: Mapped[Optional["TransitionStateEntry"]] = relationship()
    target_network_channel: Mapped[Optional["NetworkChannel"]] = relationship()
    literature: Mapped[Optional["Literature"]] = relationship()
    workflow_tool_release: Mapped[Optional["WorkflowToolRelease"]] = relationship()
    kinetics_records: Mapped[list["Kinetics"]] = relationship(back_populates="determination")

    __table_args__ = (
        CheckConstraint(
            "(target_kind = 'whole_reaction' "
            "AND target_transition_state_entry_id IS NULL "
            "AND target_network_channel_id IS NULL) "
            "OR (target_kind = 'resolved_channel' "
            "AND num_nonnulls(target_transition_state_entry_id, target_network_channel_id) = 1)",
            name="target_matches_kind",
        ),
        CheckConstraint(
            "literature_id IS NOT NULL OR workflow_tool_release_id IS NOT NULL",
            name="source_required",
        ),
        CheckConstraint(
            "length(btrim(determination_key)) > 0 AND length(determination_key) <= 128",
            name="key_bounded",
        ),
        CheckConstraint("identity_hash ~ '^[0-9a-f]{64}$'", name="identity_hash_sha256_hex"),
    )


class Kinetics(Base, TimestampMixin, CreatedByMixin, PublicRefMixin):
    """Kinetics records attached to a reaction entry."""

    __tablename__ = "kinetics"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    reaction_entry_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("reaction_entry.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
        index=True,
    )
    scientific_origin: Mapped[ScientificOriginKind] = mapped_column(
        SAEnum(ScientificOriginKind, name="scientific_origin_kind"),
        nullable=False,
    )
    model_kind: Mapped[KineticsModelKind] = mapped_column(
        SAEnum(KineticsModelKind, name="kinetics_model_kind"),
        nullable=False,
        default=KineticsModelKind.modified_arrhenius,
        server_default=KineticsModelKind.modified_arrhenius.value,
    )
    # Which direction of the reaction this fit describes. NULL =
    # unspecified. Lets
    # a forward and a reverse Arrhenius fit for one ``reaction_entry`` coexist
    # distinctly (Chemkin/Cantera round-trip).
    direction: Mapped[Optional[KineticsDirection]] = mapped_column(
        SAEnum(KineticsDirection, name="kinetics_direction"),
        nullable=True,
    )
    # True: the reverse rate follows from equilibrium. False: the rate is one-way. NULL: not stated.
    reversible: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    # True for a *simple* third-body reaction (generic ``+M`` collider, no
    # falloff): the ``[M]`` term raises the effective concentration order of
    # the main-line Arrhenius rate by one (e.g. ``A + B + M`` is order-3).
    # Stays False for falloff reactions — their main-line Arrhenius is the
    # high-pressure limit k∞ (order = number of real reactants); the
    # low-pressure k0 (order + 1) lives on ``kinetics_falloff.low_a_units``.
    is_third_body: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=False,
        server_default="false",
    )

    # The determination this record is one representation of, and its role there
    # (kinetics selection). Attributed claims, never inferred: NULL on a record
    # deposited without them, and then the record's
    # scientific meaning is reported as unresolved rather than guessed. Set together
    # or not at all (``ck_kinetics_determination_iff_role``). That the determination
    # is of this record's reaction entry and direction is a cross-table fact no CHECK
    # can state; it is enforced where the row is written
    # (``app.services.kinetics_declaration_resolution``).
    determination_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("kinetics_determination.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
        index=True,
    )
    representation_role: Mapped[Optional[KineticsRepresentationRole]] = mapped_column(
        SAEnum(KineticsRepresentationRole, name="kinetics_representation_role"),
        nullable=True,
    )
    # Versioned declarations (``tckdb_schemas.kinetics_declarations``):
    # what the coefficient is a coefficient of, and how the rate was produced.
    # Stored in their public-ref form, never with a local key or a database id.
    # ``none_as_null``: Python ``None`` is SQL NULL ("not stated"), never the JSON
    # value ``null``, which would be a stored claim of nothing.
    applicability_declaration: Mapped[Optional[dict]] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    protocol_declaration: Mapped[Optional[dict]] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )

    # The level of theory the depositor declared for this record's energies
    # (``energy_level_of_theory`` on the upload). Stored as declared, after the
    # upload's consistency check: it is the depositor's claim, separate from
    # the level the read layer derives from the linked calculations. NULL means
    # nothing was declared (an upload that omitted it); it is never back-filled from the linked calculations.
    # Follows ``level_of_theory_merge`` at read time. Same shape as
    # ``thermo.energy_level_of_theory_id``.
    energy_level_of_theory_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("level_of_theory.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
        index=True,
    )

    literature_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("literature.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
        index=True,
    )
    workflow_tool_release_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("workflow_tool_release.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
    )
    software_release_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("software_release.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
    )
    # Bridge to the pressure-dependent network counterpart. When set,
    # this reaction-level HPL/apparent fit corresponds to the k(T,P) of a
    # specific ``network_kinetics`` channel-under-solve, so "give me k(T,P) for
    # reaction R" resolves in one join instead of a two-query split. Nullable /
    # additive: most kinetics rows have no network counterpart.
    network_kinetics_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("network_kinetics.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
        index=True,
    )

    a: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    a_units: Mapped[Optional[ArrheniusAUnits]] = mapped_column(
        SAEnum(ArrheniusAUnits, name="arrhenius_a_units"),
        nullable=True,
    )
    n: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    # Reference temperature of the Arrhenius expression, in K:
    # ``k = A * (T / T0)**n * exp(-Ea / (R * T))``. 1 K is the plain
    # ``A * T**n`` form. Applies to this row's own ``a``/``n``/``ea_kj_mol`` only
    # of a modified-Arrhenius rate; falloff, PLOG, sum-of-Arrhenius
    # and Chebyshev records are at 1 K (upload refuses another value).
    t0_k: Mapped[float] = mapped_column(
        Double,
        nullable=False,
        default=1.0,
        server_default="1",
    )
    ea_kj_mol: Mapped[Optional[float]] = mapped_column(Double, nullable=True)

    a_uncertainty: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    a_uncertainty_kind: Mapped[Optional[KineticsUncertaintyKind]] = mapped_column(
        SAEnum(KineticsUncertaintyKind, name="kinetics_uncertainty_kind"),
        nullable=True,
    )
    n_uncertainty: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    ea_uncertainty_kj_mol: Mapped[Optional[float]] = mapped_column(Double, nullable=True)

    tmin_k: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    tmax_k: Mapped[Optional[float]] = mapped_column(Double, nullable=True)

    degeneracy: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    degeneracy_convention: Mapped[KineticsDegeneracyConvention] = mapped_column(
        SAEnum(
            KineticsDegeneracyConvention,
            name="kinetics_degeneracy_convention",
        ),
        nullable=False,
        default=KineticsDegeneracyConvention.unknown,
        server_default=KineticsDegeneracyConvention.unknown.value,
    )
    tunneling_model: Mapped[Optional[TunnelingModel]] = mapped_column(
        SAEnum(TunnelingModel, name="tunneling_model"),
        nullable=True,
    )
    pressure_context: Mapped[Optional[PressureContext]] = mapped_column(
        SAEnum(PressureContext, name="pressure_context"),
        nullable=True,
    )
    pressure_bar: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    reaction_entry: Mapped["ReactionEntry"] = relationship(
        back_populates="kinetics_records"
    )
    determination: Mapped[Optional["KineticsDetermination"]] = relationship(
        back_populates="kinetics_records"
    )
    literature: Mapped[Optional["Literature"]] = relationship()
    workflow_tool_release: Mapped[Optional["WorkflowToolRelease"]] = relationship(
        back_populates="kinetics_records"
    )
    software_release: Mapped[Optional["SoftwareRelease"]] = relationship(
        back_populates="kinetics_records"
    )
    network_kinetics: Mapped[Optional["NetworkKinetics"]] = relationship(
        foreign_keys=[network_kinetics_id],
    )
    source_calculations: Mapped[list["KineticsSourceCalculation"]] = relationship(
        back_populates="kinetics",
        cascade="all, delete-orphan",
    )
    arrhenius_entries: Mapped[list["KineticsArrheniusEntry"]] = relationship(
        back_populates="kinetics",
        order_by="KineticsArrheniusEntry.entry_index",
        cascade="all, delete-orphan",
    )
    falloff: Mapped[Optional["KineticsFalloff"]] = relationship(
        back_populates="kinetics",
        uselist=False,
        cascade="all, delete-orphan",
    )
    third_body_efficiencies: Mapped[list["KineticsThirdBodyEfficiency"]] = relationship(
        back_populates="kinetics",
        cascade="all, delete-orphan",
    )
    plog_entries: Mapped[list["KineticsPlog"]] = relationship(
        back_populates="kinetics",
        order_by="KineticsPlog.term_index, KineticsPlog.entry_index",
        cascade="all, delete-orphan",
    )
    bath_gases: Mapped[list["KineticsBathGas"]] = relationship(
        back_populates="kinetics",
        order_by="KineticsBathGas.species_entry_id",
        cascade="all, delete-orphan",
    )
    chebyshev: Mapped[Optional["KineticsChebyshev"]] = relationship(
        back_populates="kinetics",
        uselist=False,
        cascade="all, delete-orphan",
    )
    interpretation_assignments: Mapped[list["KineticsInterpretationAssignment"]] = relationship(
        back_populates="kinetics", cascade="all, delete-orphan"
    )
    tunneling_applications: Mapped[list["KineticsTunnelingApplication"]] = relationship(
        back_populates="kinetics", cascade="all, delete-orphan"
    )
    barrierless_treatment: Mapped[Optional["KineticsBarrierlessTreatment"]] = relationship(
        back_populates="kinetics",
        foreign_keys="KineticsBarrierlessTreatment.kinetics_id",
        uselist=False,
        cascade="all, delete-orphan",
    )
    artifacts: Mapped[list["KineticsArtifact"]] = relationship(
        back_populates="kinetics", order_by="KineticsArtifact.id", cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint(
            "t0_k > 0 AND t0_k <= 10000",
            name="t0_k_finite_positive",
        ),
        CheckConstraint("tmin_k IS NULL OR tmin_k > 0", name="tmin_k_gt_0"),
        CheckConstraint("tmax_k IS NULL OR tmax_k > 0", name="tmax_k_gt_0"),
        CheckConstraint(
            "tmin_k IS NULL OR tmax_k IS NULL OR tmin_k <= tmax_k",
            name="tmin_le_tmax",
        ),
        CheckConstraint(
            "(a_uncertainty IS NULL) = (a_uncertainty_kind IS NULL)",
            name="a_uncertainty_kind_required_with_value",
        ),
        CheckConstraint(
            "a_uncertainty_kind <> 'multiplicative' OR a_uncertainty >= 1.0",
            name="a_uncertainty_multiplicative_ge_1",
        ),
        CheckConstraint(
            "degeneracy IS NULL OR "
            "(degeneracy > 0 AND degeneracy < 'Infinity'::double precision)",
            name="degeneracy_finite_positive",
        ),
        CheckConstraint("pressure_bar IS NULL OR pressure_bar > 0", name="pressure_bar_gt_0"),
        # An apparent-at-pressure rate must state the pressure it applies at.
        CheckConstraint(
            "pressure_context <> 'apparent_at_pressure' OR pressure_bar IS NOT NULL",
            name="apparent_pressure_requires_pressure_bar",
        ),
        # A record states its role exactly when it states a determination. ``IS NULL``
        # never yields NULL, so the equality of the two tests cannot pass on NULL.
        CheckConstraint(
            "(determination_id IS NULL) = (representation_role IS NULL)",
            name="determination_iff_role",
        ),
        # The ``coalesce`` matters: an object with no ``version`` key makes
        # ``jsonb_typeof(... -> 'version')`` NULL, the whole predicate NULL, and a CHECK
        # passes on NULL.
        CheckConstraint(
            "applicability_declaration IS NULL OR ("
            "jsonb_typeof(applicability_declaration) = 'object' "
            "AND coalesce(jsonb_typeof(applicability_declaration -> 'version'), '') = 'number')",
            name="applicability_declaration_versioned_object",
        ),
        CheckConstraint(
            "protocol_declaration IS NULL OR ("
            "jsonb_typeof(protocol_declaration) = 'object' "
            "AND coalesce(jsonb_typeof(protocol_declaration -> 'version'), '') = 'number')",
            name="protocol_declaration_versioned_object",
        ),
    )


class KineticsBarrierlessTreatment(Base):
    """How a rate with no saddle point was obtained, and what that method states.

    One row per kinetics record at most; a record with no row is not a barrierless rate. ``method`` is one of the
    barrierless treatments of ``rate_treatment``. Each other column belongs to one method (or two, for the symmetry
    columns) and is NULL for the rest (``ck_kinetics_barrierless_treatment_*``). Nothing is inferred: a column is what
    the depositor stated.

    ``vrc_tst``: the sampling level of theory, the correction level (a level of theory, or ``correction_none`` when no
    correction potential was used), the dynamical correction factor ``0 < f <= 1`` and the Monte Carlo relative error.
    ``vrc_tst`` and ``phase_space_theory``: the parts of the symmetry factor given to the master-equation program (the
    fragments' symmetry numbers, whether they are identical, for VRC-TST the facet counts) and the factor itself.
    ``phase_space_theory``: the potential ``V(r) = -C / r**n`` as its prefactor ``C`` in atomic units and its
    exponent ``n``, the TST level and where the prefactor came from. ``variational_tst_scan``: the two atoms of the
    coordinate its per-point calculations are along. ``capture``: the model, the polarizability and the dipole
    moment. ``inverse_laplace_transform``: the high-pressure-limit rate it starts from.
    """

    __tablename__ = "kinetics_barrierless_treatment"

    kinetics_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("kinetics.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    method: Mapped[RateTreatment] = mapped_column(SAEnum(RateTreatment, name="rate_treatment", create_type=False), nullable=False)

    sampling_level_of_theory_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey(
            "level_of_theory.id",
            name="fk_kinetics_barrierless_treatment_sampling_lot",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        nullable=True,
    )
    correction_level_of_theory_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey(
            "level_of_theory.id",
            name="fk_kinetics_barrierless_treatment_correction_lot",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        nullable=True,
    )
    # True when the depositor states no correction potential was used; NULL otherwise.
    correction_none: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    dynamical_correction_factor: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    sampling_relative_error: Mapped[Optional[float]] = mapped_column(Double, nullable=True)

    fragment_symmetry_number_a: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)
    fragment_symmetry_number_b: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)
    identical_fragments: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    facets_sampled: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    facets_total: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    master_equation_symmetry_factor: Mapped[Optional[float]] = mapped_column(Double, nullable=True)

    pst_potential_prefactor_au: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    pst_potential_exponent: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)
    pst_tst_level: Mapped[Optional[PstTstLevel]] = mapped_column(
        SAEnum(PstTstLevel, name="pst_tst_level"), nullable=True
    )
    pst_prefactor_source: Mapped[Optional[PstPrefactorSource]] = mapped_column(
        SAEnum(PstPrefactorSource, name="pst_prefactor_source"), nullable=True
    )

    path_coordinate_atom_1: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)
    path_coordinate_atom_2: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)

    capture_model: Mapped[Optional[CaptureModel]] = mapped_column(
        SAEnum(CaptureModel, name="capture_model"), nullable=True
    )
    capture_polarizability_angstrom3: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    capture_dipole_debye: Mapped[Optional[float]] = mapped_column(Double, nullable=True)

    high_pressure_kinetics_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey(
            "kinetics.id",
            name="fk_kinetics_barrierless_treatment_high_pressure_kinetics",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        nullable=True,
        index=True,
    )

    kinetics: Mapped["Kinetics"] = relationship(back_populates="barrierless_treatment", foreign_keys=[kinetics_id])
    high_pressure_kinetics: Mapped[Optional["Kinetics"]] = relationship(foreign_keys=[high_pressure_kinetics_id])
    sampling_level_of_theory: Mapped[Optional["LevelOfTheory"]] = relationship(foreign_keys=[sampling_level_of_theory_id])
    correction_level_of_theory: Mapped[Optional["LevelOfTheory"]] = relationship(foreign_keys=[correction_level_of_theory_id])

    __table_args__ = (
        CheckConstraint(
            "method::text IN ('vrc_tst', 'variational_tst_scan', 'phase_space_theory', 'capture', "
            "'inverse_laplace_transform')",
            name="method_is_barrierless",
        ),
        CheckConstraint(
            "dynamical_correction_factor IS NULL OR (dynamical_correction_factor > 0 AND dynamical_correction_factor <= 1)",
            name="dynamical_correction_factor_in_unit_interval",
        ),
        CheckConstraint(
            "sampling_relative_error IS NULL OR sampling_relative_error > 0", name="sampling_relative_error_gt_0"
        ),
        CheckConstraint(
            "correction_none IS NULL OR (correction_none AND correction_level_of_theory_id IS NULL)",
            name="correction_none_excludes_a_level",
        ),
        CheckConstraint(
            "(fragment_symmetry_number_a IS NULL) = (fragment_symmetry_number_b IS NULL)",
            name="fragment_symmetry_numbers_together",
        ),
        CheckConstraint(
            "(fragment_symmetry_number_a IS NULL OR fragment_symmetry_number_a >= 1) "
            "AND (fragment_symmetry_number_b IS NULL OR fragment_symmetry_number_b >= 1)",
            name="fragment_symmetry_numbers_ge_1",
        ),
        CheckConstraint("(facets_sampled IS NULL) = (facets_total IS NULL)", name="facets_together"),
        CheckConstraint(
            "(facets_sampled IS NULL OR facets_sampled >= 1) AND (facets_total IS NULL OR facets_total >= 1)",
            name="facets_ge_1",
        ),
        CheckConstraint(
            "master_equation_symmetry_factor IS NULL OR master_equation_symmetry_factor > 0",
            name="master_equation_symmetry_factor_gt_0",
        ),
        CheckConstraint(
            "pst_potential_prefactor_au IS NULL OR pst_potential_prefactor_au > 0", name="pst_prefactor_gt_0"
        ),
        CheckConstraint("pst_potential_exponent IS NULL OR pst_potential_exponent > 2", name="pst_exponent_gt_2"),
        CheckConstraint(
            "(path_coordinate_atom_1 IS NULL) = (path_coordinate_atom_2 IS NULL)", name="path_coordinate_atoms_together"
        ),
        CheckConstraint(
            "path_coordinate_atom_1 IS NULL OR (path_coordinate_atom_1 >= 1 AND path_coordinate_atom_2 >= 1 "
            "AND path_coordinate_atom_1 <> path_coordinate_atom_2)",
            name="path_coordinate_atoms_are_two_atoms",
        ),
        CheckConstraint(
            "capture_polarizability_angstrom3 IS NULL OR capture_polarizability_angstrom3 > 0",
            name="capture_polarizability_gt_0",
        ),
        CheckConstraint("capture_dipole_debye IS NULL OR capture_dipole_debye >= 0", name="capture_dipole_ge_0"),
        CheckConstraint(
            "high_pressure_kinetics_id IS NULL OR high_pressure_kinetics_id <> kinetics_id",
            name="high_pressure_kinetics_is_another_record",
        ),
        CheckConstraint(
            "method::text = 'vrc_tst' OR num_nonnulls(sampling_level_of_theory_id, correction_level_of_theory_id, "
            "correction_none, dynamical_correction_factor, sampling_relative_error, facets_sampled, facets_total) = 0",
            name="vrc_fields_only_for_vrc_tst",
        ),
        CheckConstraint(
            "method::text IN ('vrc_tst', 'phase_space_theory') OR num_nonnulls(fragment_symmetry_number_a, "
            "fragment_symmetry_number_b, identical_fragments, master_equation_symmetry_factor) = 0",
            name="symmetry_fields_only_for_vrc_tst_and_phase_space_theory",
        ),
        CheckConstraint(
            "method::text = 'phase_space_theory' OR num_nonnulls(pst_potential_prefactor_au, "
            "pst_potential_exponent, pst_tst_level, pst_prefactor_source) = 0",
            name="pst_fields_only_for_phase_space_theory",
        ),
        CheckConstraint(
            "method::text = 'variational_tst_scan' OR num_nonnulls(path_coordinate_atom_1, path_coordinate_atom_2) = 0",
            name="path_coordinate_only_for_variational_tst_scan",
        ),
        CheckConstraint(
            "method::text = 'capture' OR num_nonnulls(capture_model, capture_polarizability_angstrom3, "
            "capture_dipole_debye) = 0",
            name="capture_fields_only_for_capture",
        ),
        CheckConstraint(
            "method::text = 'inverse_laplace_transform' OR high_pressure_kinetics_id IS NULL",
            name="high_pressure_kinetics_only_for_ilt",
        ),
    )


class KineticsArtifact(Base, TimestampMixin, CreatedByMixin):
    """A file stored on a barrierless kinetics record: a MESS input, a VRC-TST flux file or one of their companions.

    Append-only and content-addressed like ``calculation_artifact``: ``sha256``, ``bytes`` and ``uri`` describe the
    stored object, kept as uploaded (never masked, never compressed). The file is stored, not parsed.
    ``mess_barrier_label`` is the label of the master-equation barrier a ``vrc_flux`` file belongs to, and is set for
    that kind only.
    """

    __tablename__ = "kinetics_artifact"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kinetics_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("kinetics.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
        index=True,
    )
    kind: Mapped[KineticsArtifactKind] = mapped_column(
        SAEnum(KineticsArtifactKind, name="kinetics_artifact_kind"), nullable=False
    )
    uri: Mapped[str] = mapped_column(Text, nullable=False)
    sha256: Mapped[str] = mapped_column(CHAR(64), nullable=False, index=True)
    bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    mess_barrier_label: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    kinetics: Mapped["Kinetics"] = relationship(back_populates="artifacts")

    __table_args__ = (
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_lower_hex"),
        CheckConstraint("bytes > 0", name="bytes_gt_0"),
        CheckConstraint("(kind::text = 'vrc_flux') = (mess_barrier_label IS NOT NULL)", name="label_only_for_vrc_flux"),
    )


class KineticsSourceCalculation(Base):
    """Links kinetics records to supporting calculations by role."""

    __tablename__ = "kinetics_source_calculation"

    kinetics_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("kinetics.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )
    calculation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("calculation.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
        index=True,
    )
    role: Mapped[KineticsCalculationRole] = mapped_column(
        SAEnum(KineticsCalculationRole, name="kinetics_calc_role"),
        nullable=False,
    )
    # ``reaction_path_point`` only: the position of the point along the path of a variational rate with no saddle
    # point, from 1, and the value of the path coordinate there, in angstrom.
    path_ordinal: Mapped[Optional[int]] = mapped_column(SmallInteger, nullable=True)
    path_coordinate_angstrom: Mapped[Optional[float]] = mapped_column(Double, nullable=True)

    kinetics: Mapped["Kinetics"] = relationship(back_populates="source_calculations")
    calculation: Mapped["Calculation"] = relationship()

    __table_args__ = (
        PrimaryKeyConstraint("kinetics_id", "calculation_id", "role"),
        CheckConstraint(
            "(role::text = 'reaction_path_point' AND path_ordinal IS NOT NULL AND path_coordinate_angstrom IS NOT NULL) "
            "OR (role::text <> 'reaction_path_point' AND path_ordinal IS NULL AND path_coordinate_angstrom IS NULL)",
            name="path_point_fields_with_path_point_role",
        ),
        CheckConstraint(
            "(path_ordinal IS NULL OR path_ordinal >= 1) AND "
            "(path_coordinate_angstrom IS NULL OR path_coordinate_angstrom > 0)",
            name="path_point_values_positive",
        ),
        Index(
            "uq_kinetics_source_calculation_path_ordinal",
            "kinetics_id",
            "path_ordinal",
            unique=True,
            postgresql_where=text("path_ordinal IS NOT NULL"),
        ),
    )


class KineticsInterpretationAssignment(Base):
    """Exact statistical-mechanics/conformer interpretation used for a rate role."""

    __tablename__ = "kinetics_interpretation_assignment"
    kinetics_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("kinetics.id", deferrable=True, initially="IMMEDIATE"), primary_key=True)
    # ``subject_key`` is ``reactant:<1-based slot>``, ``product:<slot>``, or
    # ``transition_state``.  A role alone is not unique for bimolecular or
    # higher-molecularity reactions.
    subject_key: Mapped[str] = mapped_column(Text, primary_key=True)
    role: Mapped[str] = mapped_column(Text, nullable=False)  # reactant, product, transition_state
    statmech_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("statmech.id", deferrable=True, initially="IMMEDIATE"), nullable=False, index=True)
    conformer_selection_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("conformer_selection.id", name="fk_kinetics_interp_conformer_selection", deferrable=True, initially="IMMEDIATE"), nullable=True)
    transition_state_entry_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("transition_state_entry.id", name="fk_kinetics_interp_ts_entry", deferrable=True, initially="IMMEDIATE"), nullable=True, index=True)
    ensemble_policy: Mapped[KineticsEnsemblePolicy] = mapped_column(
        SAEnum(KineticsEnsemblePolicy, name="kinetics_ensemble_policy", create_type=False),
        nullable=False,
    )
    standard_state_convention: Mapped[KineticsStandardStateConvention] = mapped_column(
        SAEnum(
            KineticsStandardStateConvention,
            name="kinetics_standard_state_convention",
            create_type=False,
        ),
        nullable=False,
    )
    degeneracy_interpretation: Mapped[KineticsDegeneracyInterpretation] = mapped_column(
        SAEnum(
            KineticsDegeneracyInterpretation,
            name="kinetics_degeneracy_interpretation",
            create_type=False,
        ),
        nullable=False,
    )
    convention_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    kinetics: Mapped["Kinetics"] = relationship(back_populates="interpretation_assignments")
    statmech: Mapped["Statmech"] = relationship()
    conformer_selection: Mapped[Optional["ConformerSelection"]] = relationship()
    transition_state_entry: Mapped[Optional["TransitionStateEntry"]] = relationship()

    __table_args__ = (
        # ``substring(... from '[0-9]+$')`` returns NULL when the key has no
        # trailing digits, and PostgreSQL accepts a NULL CHECK, so the old form
        # let ``subject_key='reactantXYZ'`` through. Match the whole shape.
        CheckConstraint(
            "(role = 'transition_state' AND subject_key = 'transition_state' "
            "AND transition_state_entry_id IS NOT NULL AND conformer_selection_id IS NULL) "
            "OR (role IN ('reactant', 'product') "
            "AND subject_key ~ ('^' || role || ':[0-9]+$') "
            "AND transition_state_entry_id IS NULL)",
            name="subject_shape",
        ),
        CheckConstraint(
            "(ensemble_policy <> 'other' AND standard_state_convention <> 'other' "
            "AND degeneracy_interpretation <> 'other') OR convention_note IS NOT NULL",
            name="other_note",
        ),
    )


class KineticsTunnelingApplication(Base):
    """Typed reproducibility evidence for a tunneling correction applied to a rate."""

    __tablename__ = "kinetics_tunneling_application"
    kinetics_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("kinetics.id", deferrable=True, initially="IMMEDIATE"), primary_key=True)
    # The parent ``kinetics.tunneling_model`` owns the PostgreSQL enum type;
    # this column stays textual with the same value set (guarded by CHECK)
    # rather than re-declaring the type.
    model: Mapped[TunnelingModel] = mapped_column(Text, nullable=False)
    # Machine token naming the actual correction when ``model = 'other'``
    # (e.g. ``zero_curvature_tunneling``). Required for ``other`` so an
    # unrecognised correction is still identifiable and replayable.
    model_identifier: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    transition_state_entry_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("transition_state_entry.id", name="fk_kinetics_tunneling_ts_entry", deferrable=True, initially="IMMEDIATE"), nullable=False, index=True)
    # The calculation the barriers/energies below were read from. Without it
    # the Eckart barriers this table returns are untraceable.
    source_calculation_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("calculation.id", name="fk_kinetics_tunneling_source_calculation", deferrable=True, initially="IMMEDIATE"), nullable=True)
    imaginary_frequency_cm1: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    frequency_sign_convention: Mapped[str] = mapped_column(Text, nullable=False, server_default="negative_imaginary_cm1")
    reactant_energy_kj_mol: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    product_energy_kj_mol: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    forward_barrier_kj_mol: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    reverse_barrier_kj_mol: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    energy_zero_convention: Mapped[Optional[EnergyZeroConvention]] = mapped_column(
        SAEnum(EnergyZeroConvention, name="energy_zero_convention", create_type=False),
        nullable=True,
    )
    energy_correction_convention: Mapped[Optional[EnergyCorrectionConvention]] = mapped_column(
        SAEnum(EnergyCorrectionConvention, name="energy_correction_convention", create_type=False),
        nullable=True,
    )
    convention_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    result_artifact_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("calculation_artifact.id", name="fk_kinetics_tunneling_result_artifact", deferrable=True, initially="IMMEDIATE"), nullable=True)
    sct_path_integral_artifact_id: Mapped[Optional[int]] = mapped_column(BigInteger, ForeignKey("calculation_artifact.id", name="fk_kinetics_tunneling_sct_artifact", deferrable=True, initially="IMMEDIATE"), nullable=True)

    kinetics: Mapped["Kinetics"] = relationship(back_populates="tunneling_applications")
    transition_state_entry: Mapped["TransitionStateEntry"] = relationship()
    source_calculation: Mapped[Optional["Calculation"]] = relationship()
    result_artifact: Mapped[Optional["CalculationArtifact"]] = relationship(foreign_keys=[result_artifact_id])
    sct_path_integral_artifact: Mapped[Optional["CalculationArtifact"]] = relationship(foreign_keys=[sct_path_integral_artifact_id])

    __table_args__ = (
        CheckConstraint(
            "model IN ('none', 'wigner', 'eckart', 'sct', 'other')",
            name="model_enum",
        ),
        CheckConstraint(
            "imaginary_frequency_cm1 IS NULL OR imaginary_frequency_cm1 < 0",
            name="imaginary_negative",
        ),
        CheckConstraint(
            "model <> 'other' OR (model_identifier IS NOT NULL AND result_artifact_id IS NOT NULL)",
            name="other_replayable",
        ),
        CheckConstraint(
            "(energy_zero_convention IS DISTINCT FROM 'other' "
            "AND energy_correction_convention IS DISTINCT FROM 'other') "
            "OR convention_note IS NOT NULL",
            name="other_note",
        ),
    )


class KineticsFalloff(Base):
    """Pressure-dependent falloff parameters for a kinetics record.

    Falloff reactions transition between a low-pressure limit (k0,
    effectively third-order) and a high-pressure limit (k∞, second-order).
    The k∞ Arrhenius parameters live on the parent ``kinetics`` row; this
    side table holds the **low-pressure** Arrhenius (k0) and the broadening
    parameters. The parent ``kinetics.model_kind`` (``lindemann`` /
    ``troe`` / ``sri``) selects which broadening columns are meaningful:
    Lindemann uses none, Troe uses ``troe_*``, SRI uses ``sri_*``.
    """

    __tablename__ = "kinetics_falloff"

    kinetics_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("kinetics.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )

    # Low-pressure-limit Arrhenius (k0).
    low_a: Mapped[float] = mapped_column(Double, nullable=False)
    low_a_units: Mapped[Optional[ArrheniusAUnits]] = mapped_column(
        SAEnum(ArrheniusAUnits, name="arrhenius_a_units"),
        nullable=True,
    )
    low_n: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    low_ea_kj_mol: Mapped[Optional[float]] = mapped_column(Double, nullable=True)

    # Troe broadening coefficients (T2 is optional in the Troe form).
    troe_alpha: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    troe_t3: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    troe_t1: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    troe_t2: Mapped[Optional[float]] = mapped_column(Double, nullable=True)

    # SRI broadening coefficients (d, e optional).
    sri_a: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    sri_b: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    sri_c: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    sri_d: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    sri_e: Mapped[Optional[float]] = mapped_column(Double, nullable=True)

    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    kinetics: Mapped["Kinetics"] = relationship(back_populates="falloff")


class KineticsThirdBodyEfficiency(Base):
    """Per-collider third-body efficiency for a falloff/third-body reaction.

    Scales the effective bath-gas concentration [M] contributed by a
    specific collider species (e.g. H2O ~ 6, CO2 ~ 2, Ar ~ 0.7). The
    collider is a graph-level ``species`` (identity), resolved from the
    uploaded collider SMILES in the workflow.
    """

    __tablename__ = "kinetics_third_body_efficiency"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kinetics_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("kinetics.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )
    collider_species_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("species.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )
    efficiency: Mapped[float] = mapped_column(Double, nullable=False)

    kinetics: Mapped["Kinetics"] = relationship(
        back_populates="third_body_efficiencies"
    )
    collider_species: Mapped["Species"] = relationship()

    __table_args__ = (
        UniqueConstraint(
            "kinetics_id", "collider_species_id", name="uq_kinetics_collider"
        ),
        CheckConstraint("efficiency >= 0", name="efficiency_ge_0"),
    )


class KineticsBathGas(Base):
    """One component of the bath gas a pressure-dependent rate was obtained for.

    A PLOG or Chebyshev fit, or an apparent rate at a stated pressure, is a
    statement about a collider: a table fitted for Ar is not one for N2.
    Same shape as ``network_solve_bath_gas`` (a species entry and a mole
    fraction), and recorded only where the depositor states it: no row is ever
    written for a record that did not, and none is inferred from a falloff's
    third-body efficiencies. Meaningless at the high-pressure limit, which the
    upload refuses (``kinetics_bath_gas_at_high_pressure_limit``).
    """

    __tablename__ = "kinetics_bath_gas"

    kinetics_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("kinetics.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )
    species_entry_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("species_entry.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )
    mole_fraction: Mapped[float] = mapped_column(Double, nullable=False)

    kinetics: Mapped["Kinetics"] = relationship(back_populates="bath_gases")
    species_entry: Mapped["SpeciesEntry"] = relationship()

    __table_args__ = (
        PrimaryKeyConstraint("kinetics_id", "species_entry_id"),
        CheckConstraint(
            "mole_fraction > 0 AND mole_fraction <= 1",
            name="mole_fraction_range",
        ),
    )


class KineticsPlog(Base):
    """A single pressure entry of a PLOG (logarithmic-interpolation) rate.

    A PLOG rate coefficient is given as modified-Arrhenius parameters at a
    set of pressures; k(T,P) is interpolated in log P between the bracketing
    entries. Stored reaction-level so a literature PLOG fit
    can be deposited without a master-equation network/solve. The parent
    ``kinetics.model_kind`` is ``plog`` (every entry in term 0) or ``multi_plog``
    (terms numbered from 1, each a complete PLOG table; the rate is the sum of the terms).
    """

    __tablename__ = "kinetics_plog"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kinetics_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("kinetics.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )
    term_index: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    entry_index: Mapped[int] = mapped_column(Integer, nullable=False)
    pressure_bar: Mapped[float] = mapped_column(Double, nullable=False)
    a: Mapped[float] = mapped_column(Double, nullable=False)
    a_units: Mapped[Optional[ArrheniusAUnits]] = mapped_column(
        SAEnum(ArrheniusAUnits, name="arrhenius_a_units"),
        nullable=True,
    )
    n: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    ea_kj_mol: Mapped[Optional[float]] = mapped_column(Double, nullable=True)

    kinetics: Mapped["Kinetics"] = relationship(back_populates="plog_entries")

    __table_args__ = (
        UniqueConstraint(
            "kinetics_id", "term_index", "entry_index", name="uq_kinetics_plog_entry"
        ),
        CheckConstraint("term_index >= 0", name="plog_term_index_ge_0"),
        CheckConstraint("entry_index >= 1", name="plog_entry_index_ge_1"),
        CheckConstraint("pressure_bar > 0", name="plog_pressure_bar_gt_0"),
    )


class KineticsArrheniusEntry(Base):
    """One modified-Arrhenius term of a sum-of-Arrhenius rate.

    Represents a single term of a Chemkin ``DUPLICATE`` channel: the rate
    coefficient is the *sum* over these entries,
    ``k(T) = Σ_i A_i · T^{n_i} · exp(−Ea_i / RT)``. Stored reaction-level and
    modelled exactly like ``kinetics_plog`` (a per-index Arrhenius child row)
    but indexed by term rather than by pressure — a duplicate group is a sum,
    not a pressure interpolation. The parent ``kinetics.model_kind`` must be
    ``multi_arrhenius`` and its scalar ``a``/``n``/``ea_kj_mol`` stay null.
    """

    __tablename__ = "kinetics_arrhenius_entry"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kinetics_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("kinetics.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )
    entry_index: Mapped[int] = mapped_column(Integer, nullable=False)
    a: Mapped[float] = mapped_column(Double, nullable=False)
    a_units: Mapped[Optional[ArrheniusAUnits]] = mapped_column(
        SAEnum(ArrheniusAUnits, name="arrhenius_a_units"),
        nullable=True,
    )
    n: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    ea_kj_mol: Mapped[Optional[float]] = mapped_column(Double, nullable=True)

    kinetics: Mapped["Kinetics"] = relationship(back_populates="arrhenius_entries")

    __table_args__ = (
        UniqueConstraint(
            "kinetics_id", "entry_index", name="uq_kinetics_arrhenius_entry"
        ),
        CheckConstraint("entry_index >= 1", name="arrhenius_entry_index_ge_1"),
    )


class KineticsChebyshev(Base):
    """Chebyshev-polynomial k(T,P) surface for a kinetics record.

    Stores the n_T × n_P coefficient matrix and the T/P domain over which
    it is valid. Reaction-level so a literature Chebyshev
    fit can be deposited without a master-equation solve. The parent
    ``kinetics.model_kind`` must be ``chebyshev``.
    """

    __tablename__ = "kinetics_chebyshev"

    kinetics_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("kinetics.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    n_temperature: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    n_pressure: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    tmin_k: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    tmax_k: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    pmin_bar: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    pmax_bar: Mapped[Optional[float]] = mapped_column(Double, nullable=True)
    coefficients: Mapped[list] = mapped_column(JSONB, nullable=False)

    kinetics: Mapped["Kinetics"] = relationship(back_populates="chebyshev")

    __table_args__ = (
        CheckConstraint("n_temperature >= 1", name="cheb_n_temperature_ge_1"),
        CheckConstraint("n_pressure >= 1", name="cheb_n_pressure_ge_1"),
    )
