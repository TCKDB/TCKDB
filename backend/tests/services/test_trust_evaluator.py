"""Tests for the deterministic trust / evidence evaluator (computed_calculation_v1).

These tests pin the contract of
:mod:`app.services.trust` for the first MVP rubric. They use the
per-test rollback transaction in ``conftest.py`` and direct ORM
inserts; no upload pipeline is exercised.

Each test focuses on one promise of the trust layer:

* deterministic label-threshold mapping,
* hard-fail behaviour for the three structural signals,
* result-block detection per :class:`CalculationType`,
* "more provenance scores higher",
* the evaluator is a pure read (no record mutation, no LLM, no network).
"""

from __future__ import annotations

import hashlib
import json

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models.calculation import (
    ArtifactIntegrityEvent,
    Calculation,
    CalculationArtifact,
    CalculationDependency,
    CalculationFreqResult,
    CalculationGeometryValidation,
    CalculationInputGeometry,
    CalculationOptResult,
    CalculationOutputGeometry,
    CalculationParameter,
    CalculationSPResult,
)
from app.db.models.common import (
    ArrheniusAUnits,
    ArtifactIntegrityDetectionContext,
    ArtifactIntegrityFinding,
    ArtifactKind,
    CalculationDependencyRole,
    CalculationGeometryRole,
    CalculationType,
    EnergyCorrectionApplicationRole,
    EnergyCorrectionSchemeKind,
    EnergyUnit,
    FrequencyScaleKind,
    KineticsCalculationRole,
    KineticsModelKind,
    KineticsUncertaintyKind,
    LiteratureKind,
    MoleculeKind,
    ParameterSource,
    ReactionRole,
    RecordReviewStatus,
    RigidRotorKind,
    ScientificOriginKind,
    StatmechCalculationRole,
    StatmechTreatmentKind,
    StereoKind,
    ThermoCalculationRole,
    TorsionTreatmentKind,
    TransportCalculationRole,
    ValidationStatus,
)
from app.db.models.energy_correction import (
    AppliedEnergyCorrection,
    EnergyCorrectionScheme,
    FrequencyScaleFactor,
)
from app.db.models.geometry import Geometry
from app.db.models.kinetics import Kinetics, KineticsSourceCalculation
from app.db.models.level_of_theory import LevelOfTheory
from app.db.models.literature import Literature
from app.db.models.reaction import (
    ChemReaction,
    ReactionEntry,
    ReactionEntryStructureParticipant,
)
from app.db.models.software import Software, SoftwareRelease
from app.db.models.species import Species, SpeciesEntry
from app.db.models.statmech import (
    Statmech,
    StatmechSourceCalculation,
    StatmechTorsion,
    StatmechTorsionDefinition,
)
from app.db.models.thermo import (
    Thermo,
    ThermoNASA,
    ThermoNASA9Interval,
    ThermoPoint,
    ThermoSourceCalculation,
    ThermoWilhoit,
)
from app.db.models.transport import Transport, TransportSourceCalculation
from app.db.models.workflow import WorkflowTool, WorkflowToolRelease
from app.services.trust import (
    COMPUTED_CALCULATION,
    COMPUTED_KINETICS,
    COMPUTED_STATMECH,
    COMPUTED_THERMO,
    COMPUTED_TRANSPORT,
    COMPUTED_TS_STATMECH,
    EvidenceBadge,
    EvidenceEvaluation,
    EvidenceOutcome,
    HardFailReason,
    build_trust_fragment,
    evaluate_computed_calculation,
    evaluate_computed_kinetics,
    evaluate_computed_statmech,
    evaluate_computed_thermo,
    evaluate_computed_transport,
    evaluate_loaded_calculation,
    evaluate_loaded_kinetics,
    evaluate_loaded_statmech,
    evaluate_loaded_thermo,
    evaluate_loaded_transport,
    label_from_completeness,
    select_rubric,
)
from app.services.trust.evaluator import (
    fitting_interval_is_definitionally_invalid,
    validity_range_is_definitionally_invalid,
)
from tests.services.scientific_read._factories import (
    break_custody,
    make_transition_state,
    make_transition_state_entry,
)

# ---------------------------------------------------------------------------
# Local ORM helpers — direct inserts; rolled back at end of test
# ---------------------------------------------------------------------------


_INCHI_COUNTER = iter(range(10_000))
_GEOM_COUNTER = iter(range(10_000))
_SMILES_COUNTER = iter(range(10_000))


def _next_inchi_key() -> str:
    """Return a synthetic 27-char InChI key unique within the test session."""
    return f"TRUST-EVAL-INCHI-KEY-{next(_INCHI_COUNTER):03d}A"[:27].ljust(27, "X")


def _next_geom_hash() -> str:
    """Return a synthetic 64-char geometry hash unique within the test session."""
    return hashlib.sha256(f"trust-eval-geom-{next(_GEOM_COUNTER)}".encode()).hexdigest()


def _make_species(db_session: Session, smiles: str | None = None) -> Species:
    # Species identity is (smiles, charge, multiplicity), so each
    # fixture species needs a distinct smiles or it collides with sibling /
    # cross-test species on the shared DB. Trust evaluation never parses
    # smiles, so a unique placeholder is sufficient here.
    sp = Species(
        kind=MoleculeKind.molecule,
        smiles=smiles if smiles is not None else f"trust-eval-species-{next(_SMILES_COUNTER)}",
        inchi_key=_next_inchi_key(),
        charge=0,
        multiplicity=1,
        stereo_kind=StereoKind.achiral,
    )
    db_session.add(sp)
    db_session.flush()
    return sp


def _make_species_entry(db_session: Session, species: Species) -> SpeciesEntry:
    entry = SpeciesEntry(species_id=species.id, unmapped_smiles=species.smiles)
    db_session.add(entry)
    db_session.flush()
    return entry


def _make_lot(db_session: Session) -> LevelOfTheory:
    raw = f"trust-eval-lot-{next(_INCHI_COUNTER)}"
    lot = LevelOfTheory(
        method="wb97xd",
        basis="def2tzvp",
        lot_hash=hashlib.sha256(raw.encode()).hexdigest(),
    )
    db_session.add(lot)
    db_session.flush()
    return lot


def _make_software_release(db_session: Session) -> SoftwareRelease:
    sw = Software(name=f"trust-eval-sw-{next(_INCHI_COUNTER)}")
    db_session.add(sw)
    db_session.flush()
    release = SoftwareRelease(software_id=sw.id, version="1.0")
    db_session.add(release)
    db_session.flush()
    return release


def _make_geometry(db_session: Session) -> Geometry:
    g = Geometry(natoms=3, geom_hash=_next_geom_hash(), xyz_text="dummy")
    db_session.add(g)
    db_session.flush()
    return g


def _make_minimal_opt_calc(
    db_session: Session,
    *,
    custody_broken: bool = False,
    lot: bool = True,
    software_release: bool = True,
    input_geom: bool = True,
    output_geom: bool = True,
    opt_result: bool = True,
    artifact: bool = True,
    parameters: bool = True,
    geom_validation: ValidationStatus | None = ValidationStatus.passed,
) -> Calculation:
    """Build an opt calc with a configurable subset of provenance attached."""
    species = _make_species(db_session)
    entry = _make_species_entry(db_session, species)

    lot_row = _make_lot(db_session) if lot else None
    release = _make_software_release(db_session) if software_release else None

    calc = Calculation(
        type=CalculationType.opt,
        species_entry_id=entry.id,
        lot_id=lot_row.id if lot_row is not None else None,
        software_release_id=release.id if release is not None else None,
    )
    db_session.add(calc)
    db_session.flush()

    if input_geom:
        in_g = _make_geometry(db_session)
        db_session.add(
            CalculationInputGeometry(
                calculation_id=calc.id, geometry_id=in_g.id, input_order=1
            )
        )
    if output_geom:
        out_g = _make_geometry(db_session)
        db_session.add(
            CalculationOutputGeometry(
                calculation_id=calc.id,
                geometry_id=out_g.id,
                output_order=1,
                role=CalculationGeometryRole.final,
            )
        )
    if opt_result:
        db_session.add(
            CalculationOptResult(
                calculation_id=calc.id,
                final_energy_hartree=-100.0,
                converged=True,
            )
        )
    if artifact:
        db_session.add(
            CalculationArtifact(
                calculation_id=calc.id,
                kind=ArtifactKind.output_log,
                uri="s3://test/log",
                sha256="1" * 64,
                bytes=1,
                filename="log.out",
            )
        )
    if parameters:
        db_session.add(
            CalculationParameter(
                calculation_id=calc.id,
                raw_key="opt",
                raw_value="tight",
                source=ParameterSource.parser,
            )
        )
    if geom_validation is not None:
        db_session.add(
            CalculationGeometryValidation(
                calculation_id=calc.id,
                validation_status=geom_validation,
                species_smiles="CCO",
                is_isomorphic=True,
            )
        )

    db_session.flush()
    db_session.refresh(calc)
    if custody_broken:
        break_custody(db_session, calc)
    return calc


def _make_minimal_freq_calc(db_session: Session) -> Calculation:
    """Build a frequency calc with the provenance statmech checks need."""
    species = _make_species(db_session)
    entry = _make_species_entry(db_session, species)
    lot = _make_lot(db_session)
    release = _make_software_release(db_session)
    calc = Calculation(
        type=CalculationType.freq,
        species_entry_id=entry.id,
        lot_id=lot.id,
        software_release_id=release.id,
    )
    db_session.add(calc)
    db_session.flush()
    db_session.add(
        CalculationInputGeometry(
            calculation_id=calc.id,
            geometry_id=_make_geometry(db_session).id,
            input_order=1,
        )
    )
    db_session.add(
        CalculationFreqResult(
            calculation_id=calc.id,
            n_imag=0,
            zpe_hartree=0.05,
        )
    )
    db_session.add(
        CalculationArtifact(
            calculation_id=calc.id,
            kind=ArtifactKind.output_log,
            uri="s3://test/freq-log",
            sha256="2" * 64,
            bytes=1,
            filename="freq.log",
        )
    )
    db_session.flush()
    db_session.refresh(calc)
    return calc


def _make_reaction_entry(db_session: Session) -> ReactionEntry:
    """Build a minimal reaction_entry with one reactant and one product."""
    reactant_species = _make_species(db_session)
    product_species = _make_species(db_session)
    reactant_entry = _make_species_entry(db_session, reactant_species)
    product_entry = _make_species_entry(db_session, product_species)
    reaction = ChemReaction()
    db_session.add(reaction)
    db_session.flush()
    entry = ReactionEntry(reaction_id=reaction.id)
    db_session.add(entry)
    db_session.flush()
    db_session.add_all(
        [
            ReactionEntryStructureParticipant(
                reaction_entry_id=entry.id,
                species_entry_id=reactant_entry.id,
                role=ReactionRole.reactant,
                participant_index=1,
            ),
            ReactionEntryStructureParticipant(
                reaction_entry_id=entry.id,
                species_entry_id=product_entry.id,
                role=ReactionRole.product,
                participant_index=1,
            ),
        ]
    )
    db_session.flush()
    db_session.refresh(entry)
    return entry


def _make_kinetics(
    db_session: Session,
    *,
    reaction_entry: ReactionEntry | None = None,
    arrhenius: bool = True,
    temperature_range: bool = True,
    uncertainty: bool = False,
    tmin_k: float | None = 300.0,
    tmax_k: float | None = 2000.0,
) -> Kinetics:
    """Build a kinetics row with configurable scalar evidence."""
    entry = reaction_entry or _make_reaction_entry(db_session)
    kinetics = Kinetics(
        reaction_entry_id=entry.id,
        scientific_origin=ScientificOriginKind.computed,
        model_kind=KineticsModelKind.modified_arrhenius,
        a=1.0e12 if arrhenius else None,
        a_units=ArrheniusAUnits.per_s if arrhenius else None,
        n=0.5 if arrhenius else None,
        ea_kj_mol=42.0 if arrhenius else None,
        tmin_k=tmin_k if temperature_range else None,
        tmax_k=tmax_k if temperature_range else None,
        a_uncertainty=1.5 if uncertainty else None,
        a_uncertainty_kind=(
            KineticsUncertaintyKind.multiplicative if uncertainty else None
        ),
    )
    db_session.add(kinetics)
    db_session.flush()
    db_session.refresh(kinetics)
    return kinetics


def _link_kinetics_source(
    db_session: Session,
    *,
    kinetics: Kinetics,
    calculation: Calculation,
    role: KineticsCalculationRole,
) -> None:
    db_session.add(
        KineticsSourceCalculation(
            kinetics_id=kinetics.id,
            calculation_id=calculation.id,
            role=role,
        )
    )
    db_session.flush()
    db_session.refresh(kinetics)


def _make_thermo(
    db_session: Session,
    *,
    species_entry: SpeciesEntry | None = None,
    scalar: bool = True,
    nasa: bool = False,
    nasa9: bool = False,
    nasa9_high_t_max_k: float = 6000.0,
    wilhoit: bool = False,
    points: bool = False,
    temperature_range: bool = True,
    uncertainty: bool = False,
    tmin_k: float | None = 300.0,
    tmax_k: float | None = 2000.0,
) -> Thermo:
    """Build a thermo row with configurable representation evidence."""
    entry = species_entry or _make_species_entry(db_session, _make_species(db_session))
    thermo = Thermo(
        enthalpy_reference_kind="formation_298k", species_entry_id=entry.id,
        scientific_origin=ScientificOriginKind.computed,
        h298_kj_mol=-50.0 if scalar else None,
        s298_j_mol_k=220.0 if scalar else None,
        h298_uncertainty_kj_mol=1.2 if uncertainty else None,
        tmin_k=tmin_k if temperature_range else None,
        tmax_k=tmax_k if temperature_range else None,
    )
    db_session.add(thermo)
    db_session.flush()

    if nasa:
        db_session.add(
            ThermoNASA(
                thermo_id=thermo.id,
                t_low=300.0,
                t_mid=1000.0,
                t_high=3000.0,
                a1=1.0,
                a2=2.0,
                a3=3.0,
                a4=4.0,
                a5=5.0,
                a6=6.0,
                a7=7.0,
                b1=1.5,
                b2=2.5,
                b3=3.5,
                b4=4.5,
                b5=5.5,
                b6=6.5,
                b7=7.5,
            )
        )
    if nasa9:
        db_session.add_all(
            [
                ThermoNASA9Interval(
                    thermo_id=thermo.id,
                    interval_index=1,
                    t_min_k=200.0,
                    t_max_k=1000.0,
                    a1=1.0,
                    a2=2.0,
                    a3=3.0,
                    a4=4.0,
                    a5=5.0,
                    a6=6.0,
                    a7=7.0,
                    a8=8.0,
                    a9=9.0,
                ),
                ThermoNASA9Interval(
                    thermo_id=thermo.id,
                    interval_index=2,
                    t_min_k=1000.0,
                    t_max_k=nasa9_high_t_max_k,
                    a1=1.1,
                    a2=2.1,
                    a3=3.1,
                    a4=4.1,
                    a5=5.1,
                    a6=6.1,
                    a7=7.1,
                    a8=8.1,
                    a9=9.1,
                ),
            ]
        )
    if wilhoit:
        db_session.add(
            ThermoWilhoit(
                thermo_id=thermo.id,
                cp0_j_mol_k=33.0,
                cp_inf_j_mol_k=120.0,
                b_k=500.0,
                a0=1.0,
                a1=0.5,
                a2=0.25,
                a3=0.125,
                h0_kj_mol=-45.0,
                s0_j_mol_k=210.0,
            )
        )
    if points:
        db_session.add_all(
            [
                ThermoPoint(
                    thermo_id=thermo.id,
                    temperature_k=300.0,
                    cp_j_mol_k=35.0,
                ),
                ThermoPoint(
                    thermo_id=thermo.id,
                    temperature_k=500.0,
                    h_kj_mol=-47.5,
                ),
            ]
        )

    db_session.flush()
    db_session.refresh(thermo)
    return thermo


def _link_thermo_source(
    db_session: Session,
    *,
    thermo: Thermo,
    calculation: Calculation,
    role: ThermoCalculationRole,
) -> None:
    db_session.add(
        ThermoSourceCalculation(
            thermo_id=thermo.id,
            calculation_id=calculation.id,
            role=role,
        )
    )
    db_session.flush()
    db_session.refresh(thermo)


def _make_transport(
    db_session: Session,
    *,
    species_entry: SpeciesEntry | None = None,
    lj: bool = True,
    dipole: bool = False,
    polarizability: bool = False,
    rotational_relaxation: bool = False,
    software_release: bool = False,
) -> Transport:
    """Build a transport row with configurable structured evidence."""
    entry = species_entry or _make_species_entry(db_session, _make_species(db_session))
    release = _make_software_release(db_session) if software_release else None
    transport = Transport(
        species_entry_id=entry.id,
        scientific_origin=ScientificOriginKind.computed,
        software_release_id=release.id if release is not None else None,
        sigma_angstrom=3.8 if lj else None,
        epsilon_over_k_k=120.0 if lj else None,
        dipole_debye=1.1 if dipole else None,
        polarizability_angstrom3=2.3 if polarizability else None,
        rotational_relaxation=4.0 if rotational_relaxation else None,
    )
    db_session.add(transport)
    db_session.flush()
    db_session.refresh(transport)
    return transport


def _link_transport_source(
    db_session: Session,
    *,
    transport: Transport,
    calculation: Calculation,
    role: TransportCalculationRole,
) -> None:
    db_session.add(
        TransportSourceCalculation(
            transport_id=transport.id,
            calculation_id=calculation.id,
            role=role,
        )
    )
    db_session.flush()
    db_session.refresh(transport)


def _make_frequency_scale_factor(db_session: Session) -> FrequencyScaleFactor:
    fsf = FrequencyScaleFactor(
        level_of_theory_id=_make_lot(db_session).id,
        scale_kind=FrequencyScaleKind.fundamental,
        value=0.99,
    )
    db_session.add(fsf)
    db_session.flush()
    return fsf


def _make_energy_correction_scheme(
    db_session: Session,
    *,
    kind: EnergyCorrectionSchemeKind = EnergyCorrectionSchemeKind.bac_petersson,
    software_release: SoftwareRelease | None = None,
    source_literature_id: int | None = None,
) -> EnergyCorrectionScheme:
    scheme = EnergyCorrectionScheme(
        kind=kind,
        name=f"trust-eval-ecs-{next(_INCHI_COUNTER)}",
        software_release_id=(
            software_release.id if software_release is not None else None
        ),
        source_literature_id=source_literature_id,
        units=EnergyUnit.hartree,
    )
    db_session.add(scheme)
    db_session.flush()
    return scheme


def _make_applied_energy_correction_for_species_entry(
    db_session: Session,
    *,
    species_entry: SpeciesEntry,
    scheme: EnergyCorrectionScheme,
    application_role: EnergyCorrectionApplicationRole = (
        EnergyCorrectionApplicationRole.aec_total
    ),
) -> AppliedEnergyCorrection:
    """Attach ``scheme`` to ``species_entry`` via an applied-correction row.

    ``applied_energy_correction`` targets a species entry, not a specific
    thermo row (correction-scheme-provenance plan v2 §7): any thermo record
    for that species entry is considered to "cite" the scheme.
    """
    aec = AppliedEnergyCorrection(
        target_species_entry_id=species_entry.id,
        scheme_id=scheme.id,
        application_role=application_role,
        value=0.001,
        value_unit=EnergyUnit.hartree,
    )
    db_session.add(aec)
    db_session.flush()
    return aec


def _make_statmech(
    db_session: Session,
    *,
    species_entry: SpeciesEntry | None = None,
    metadata: bool = True,
    frequency_scale_factor: bool = False,
    treatment: StatmechTreatmentKind = StatmechTreatmentKind.rrho,
) -> Statmech:
    """Build a statmech row with configurable structured evidence."""
    entry = species_entry or _make_species_entry(db_session, _make_species(db_session))
    fsf = _make_frequency_scale_factor(db_session) if frequency_scale_factor else None
    statmech = Statmech(
        species_entry_id=entry.id,
        scientific_origin=ScientificOriginKind.computed,
        external_symmetry=1 if metadata else None,
        point_group="C1" if metadata else None,
        is_linear=False if metadata else None,
        rigid_rotor_kind=RigidRotorKind.asymmetric_top if metadata else None,
        statmech_treatment=treatment if metadata else None,
        frequency_scale_factor_id=fsf.id if fsf is not None else None,
        uses_projected_frequencies=False if metadata else None,
    )
    db_session.add(statmech)
    db_session.flush()
    db_session.refresh(statmech)
    return statmech


def _link_statmech_source(
    db_session: Session,
    *,
    statmech: Statmech,
    calculation: Calculation,
    role: StatmechCalculationRole,
) -> None:
    db_session.add(
        StatmechSourceCalculation(
            statmech_id=statmech.id,
            calculation_id=calculation.id,
            role=role,
        )
    )
    db_session.flush()
    db_session.refresh(statmech)


def _add_statmech_torsion(
    db_session: Session,
    *,
    statmech: Statmech,
    source_scan: Calculation | None = None,
    torsion_index: int = 1,
    symmetry_number: int | None = 3,
    invalidated_reason: str | None = None,
) -> StatmechTorsion:
    torsion = StatmechTorsion(
        statmech_id=statmech.id,
        torsion_index=torsion_index,
        symmetry_number=symmetry_number,
        invalidated_reason=invalidated_reason,
        treatment_kind=TorsionTreatmentKind.hindered_rotor,
        dimension=1,
        source_scan_calculation_id=source_scan.id if source_scan is not None else None,
    )
    db_session.add(torsion)
    db_session.flush()
    db_session.add(
        StatmechTorsionDefinition(
            torsion_id=torsion.id,
            coordinate_index=1,
            atom1_index=1,
            atom2_index=2,
            atom3_index=3,
            atom4_index=4,
        )
    )
    db_session.flush()
    db_session.refresh(statmech)
    db_session.refresh(torsion)
    return torsion


# ---------------------------------------------------------------------------
# 1. Pure-unit: deterministic label-threshold mapping
# ---------------------------------------------------------------------------


class TestLabelThresholdMapping:
    """Pin the deterministic label-threshold mapping."""

    @pytest.mark.parametrize(
        "ratio,all_required_passed,expected",
        [
            (1.00, True, EvidenceBadge.well_supported),
            (0.91, True, EvidenceBadge.well_supported),
            (0.91, False, EvidenceBadge.mostly_supported),
            (0.90, True, EvidenceBadge.well_supported),
            (0.89, True, EvidenceBadge.mostly_supported),
            (0.75, True, EvidenceBadge.mostly_supported),
            (0.74, True, EvidenceBadge.partial),
            (0.50, True, EvidenceBadge.partial),
            (0.49, True, EvidenceBadge.sparse),
            (0.25, True, EvidenceBadge.sparse),
            (0.24, True, EvidenceBadge.unsupported),
            (0.00, True, EvidenceBadge.unsupported),
        ],
    )
    def test_mapping(self, ratio, all_required_passed, expected):
        assert (
            label_from_completeness(ratio, all_required_passed=all_required_passed)
            is expected
        )

    def test_well_supported_requires_all_required_passed(self):
        """A high ratio with a failing required check cannot reach well_supported."""
        assert (
            label_from_completeness(0.95, all_required_passed=False)
            is EvidenceBadge.mostly_supported
        )

    def test_mapping_is_deterministic(self):
        """Two evaluations with the same inputs return the same label."""
        a = label_from_completeness(0.73, all_required_passed=True)
        b = label_from_completeness(0.73, all_required_passed=True)
        assert a is b


# ---------------------------------------------------------------------------
# 2. Rubric registry shape
# ---------------------------------------------------------------------------


class TestRubricRegistry:
    """Sanity-check the rubric registry surface."""

    def test_calculation_rubric_registered(self):
        rubric = select_rubric("calculation")
        assert rubric is not None
        assert rubric.name == "computed_calculation"
        assert rubric.version == 2
        assert rubric is COMPUTED_CALCULATION

    def test_unknown_record_type_returns_none(self):
        assert select_rubric("not_a_real_record_type") is None

    def test_rubric_contains_expected_checks(self):
        names = {c.name for c in COMPUTED_CALCULATION.checks}
        # Spot-check a representative subset of names.
        expected_subset = {
            "calculation_has_owner",
            "calculation_type_present",
            "level_of_theory_present",
            "software_release_present",
            "input_geometry_present",
            "result_block_present",
            "geometry_validation_present",
            "geometry_validation_passed_or_warning",
            "artifacts_present",
            "parameters_parsed",
        }
        assert expected_subset.issubset(names)


# ---------------------------------------------------------------------------
# 3. Missing-record path
# ---------------------------------------------------------------------------


class TestMissingCalculation:
    """A non-existent calculation_id returns a structured hard-fail."""

    def test_missing_loaded_calculation_returns_hard_failed(self):
        result = evaluate_loaded_calculation(None)
        assert result.label is EvidenceBadge.hard_failed
        assert result.hard_fail_reason is HardFailReason.calculation_missing
        assert result.record_type == "calculation"
        assert result.record_id is None
        assert result.rubric == "computed_calculation"

    def test_missing_calculation_id_returns_hard_failed(self, db_session):
        result = evaluate_computed_calculation(db_session, calculation_id=999_999_999)
        assert result.label is EvidenceBadge.hard_failed
        assert result.hard_fail_reason is HardFailReason.calculation_missing
        assert result.passed_count == 0
        assert result.evidence_completeness == 0.0
        # Should still name the rubric, not bail with an exception.
        assert result.rubric == "computed_calculation"
        assert result.rubric_version == 2
        assert result.record_id == 999_999_999

    def test_missing_calculation_does_not_raise(self, db_session):
        evaluate_computed_calculation(db_session, calculation_id=999_999_999)


def test_trust_fragment_normalizes_public_shape():
    evaluation = EvidenceEvaluation(
        record_type="calculation",
        record_id=123,
        rubric="computed_calculation",
        rubric_version=1,
        label=EvidenceBadge.hard_failed,
        checks={
            "owner_present": EvidenceOutcome.passed,
            "result_block_present": EvidenceOutcome.missing,
            "geometry_validation_passed_or_warning": EvidenceOutcome.warning,
            "output_geometry_present": EvidenceOutcome.not_applicable,
        },
        passed_count=1,
        possible_count=2,
        evidence_completeness=0.5,
        hard_fail_reason=HardFailReason.geometry_validation_failed,
    )

    fragment = build_trust_fragment(
        evaluation,
        review_status=RecordReviewStatus.approved,
    ).model_dump(mode="json")

    assert fragment["review_status"] == "approved"
    assert fragment["trust_status"] == "hard_failed"
    assert fragment["llm_precheck"] == {
        "enabled": False,
        "label": "not_run",
        "summary": None,
    }
    assert fragment["is_certified"] is False
    assert fragment["evidence"] == {
        "record_type": "calculation",
        "record_id": 123,
        "rubric": "computed_calculation",
        "rubric_version": 1,
        "label": "hard_failed",
        "checks": {
            "owner_present": "passed",
            "result_block_present": "missing",
            "geometry_validation_passed_or_warning": "warning",
            "output_geometry_present": "not_applicable",
        },
        "passed_count": 1,
        "possible_count": 2,
        "evidence_completeness": 0.5,
        "is_certified": False,
        "hard_fail_reason": "geometry_validation_failed",
    }


# ---------------------------------------------------------------------------
# 4. Provenance richness raises completeness
# ---------------------------------------------------------------------------


class TestEvidenceCompletenessOrdering:
    """Adding provenance to a calculation should not lower the badge."""

    def test_loaded_calculation_matches_id_entrypoint(self, db_session):
        calc = _make_minimal_opt_calc(
            db_session,
        )

        loaded = evaluate_loaded_calculation(calc)
        by_id = evaluate_computed_calculation(db_session, calc.id)

        assert loaded == by_id

    def test_full_provenance_beats_sparse(self, db_session):
        rich_calc = _make_minimal_opt_calc(
            db_session,
        )
        sparse_calc = _make_minimal_opt_calc(
            db_session,
            software_release=False,
            output_geom=False,
            artifact=False,
            parameters=False,
            geom_validation=None,
        )

        rich = evaluate_computed_calculation(db_session, rich_calc.id)
        sparse = evaluate_computed_calculation(db_session, sparse_calc.id)

        assert rich.evidence_completeness >= sparse.evidence_completeness
        assert rich.passed_count >= sparse.passed_count
        # The rich calc should not be 'sparse' or worse.
        assert rich.label not in {EvidenceBadge.sparse, EvidenceBadge.unsupported}

    def test_calculation_with_no_artifact_reports_missing(self, db_session):
        calc = _make_minimal_opt_calc(db_session, artifact=False)
        result = evaluate_computed_calculation(db_session, calc.id)
        assert result.checks["artifacts_present"] is EvidenceOutcome.missing
        assert result.checks.get("artifacts_present") is not EvidenceOutcome.passed


# ---------------------------------------------------------------------------
# 5. Geometry validation
# ---------------------------------------------------------------------------


class TestGeometryValidation:
    """Geometry-validation status drives passed / warning / hard-fail behaviour."""

    def test_passed_status_records_passed_evidence(self, db_session):
        calc = _make_minimal_opt_calc(
            db_session, geom_validation=ValidationStatus.passed
        )
        result = evaluate_computed_calculation(db_session, calc.id)
        assert result.checks["geometry_validation_present"] is EvidenceOutcome.passed
        assert result.checks.get("geometry_validation_passed_or_warning") is not EvidenceOutcome.warning
        assert result.hard_fail_reason is None

    def test_warning_status_is_advisory_not_hard_fail(self, db_session):
        calc = _make_minimal_opt_calc(
            db_session, geom_validation=ValidationStatus.warning
        )
        result = evaluate_computed_calculation(db_session, calc.id)
        assert result.checks["geometry_validation_passed_or_warning"] is EvidenceOutcome.warning
        assert result.label is not EvidenceBadge.hard_failed

    def test_fail_status_is_a_warning_not_a_hard_fail(self, db_session):
        calc = _make_minimal_opt_calc(db_session, geom_validation=ValidationStatus.fail)
        result = evaluate_computed_calculation(db_session, calc.id)
        assert result.label is not EvidenceBadge.hard_failed
        assert result.hard_fail_reason is None
        # Demoted, not erased: the automated mismatch stays visible as a warning outcome.
        assert result.checks["geometry_validation_passed_or_warning"] is EvidenceOutcome.warning

    def test_a_custody_broken_calculation_with_a_geometry_fail_is_still_hard_failed_for_the_custody_break(self, db_session):
        calc = _make_minimal_opt_calc(db_session, geom_validation=ValidationStatus.fail, custody_broken=True)
        result = evaluate_computed_calculation(db_session, calc.id)
        assert result.label is EvidenceBadge.hard_failed
        assert result.hard_fail_reason is HardFailReason.artifact_integrity_failed


class TestArtifactIntegrityIsACustodyJudgement:
    """A recorded custody break is visible at read time, to everyone.

    Before this the corruption was visible only to whoever happened to
    request the download and got a 502; the record itself went on grading
    normally, evidence-completeness and all.
    """

    def _break(self, db_session, artifact) -> None:
        db_session.add(
            ArtifactIntegrityEvent(
                sha256=artifact.sha256,
                artifact_id=artifact.id,
                finding=ArtifactIntegrityFinding.digest_mismatch,
                detected_during=ArtifactIntegrityDetectionContext.download,
                observed_sha256="b" * 64,
                expected_bytes=artifact.bytes,
                observed_bytes=7,
            )
        )
        db_session.flush()
        db_session.expire_all()

    def test_intact_artifact_is_not_a_hard_fail(self, db_session):
        """Guard the guard: without this the assertion below is vacuous."""
        calc = _make_minimal_opt_calc(db_session)
        result = evaluate_computed_calculation(db_session, calc.id)
        assert result.hard_fail_reason is None
        assert result.checks["artifacts_present"] is EvidenceOutcome.passed

    def test_recorded_break_hard_fails_the_owning_calculation(self, db_session):
        calc = _make_minimal_opt_calc(db_session)
        artifact = calc.artifacts[0]
        artifact.sha256 = "c1" + "0" * 62
        db_session.flush()
        self._break(db_session, artifact)

        result = evaluate_computed_calculation(db_session, calc.id)
        assert result.label is EvidenceBadge.hard_failed
        assert result.hard_fail_reason is HardFailReason.artifact_integrity_failed

    def test_artifacts_present_still_passes_and_still_means_a_row_exists(
        self, db_session
    ):
        """The rubric check keeps its meaning; it never learned to verify bytes.

        ``artifacts_present`` is a claim about the depositor — this
        calculation retained its evidence — and it is still true. Fusing
        it with byte integrity would make a storage outage
        indistinguishable from a contributor who never uploaded a log.
        """
        calc = _make_minimal_opt_calc(db_session)
        artifact = calc.artifacts[0]
        artifact.sha256 = "c2" + "0" * 62
        db_session.flush()
        self._break(db_session, artifact)

        result = evaluate_computed_calculation(db_session, calc.id)
        assert result.checks["artifacts_present"] is EvidenceOutcome.passed
        assert result.checks.get("artifacts_present") is not EvidenceOutcome.missing

    def test_break_on_a_shared_object_reaches_a_calculation_that_never_saw_it(
        self, db_session
    ):
        """Content-addressed corruption is per-object, not per-row.

        Two unrelated calculations that deduplicated onto the same log
        both rest on the same bytes. Recording the break against one row
        must condemn both, or the twin goes on being served as sound.
        """
        shared = "c3" + "0" * 62
        calc_a = _make_minimal_opt_calc(db_session)
        calc_b = _make_minimal_opt_calc(db_session)
        calc_a.artifacts[0].sha256 = shared
        calc_b.artifacts[0].sha256 = shared
        db_session.flush()
        self._break(db_session, calc_a.artifacts[0])

        for calc in (calc_a, calc_b):
            result = evaluate_computed_calculation(db_session, calc.id)
            assert result.hard_fail_reason is HardFailReason.artifact_integrity_failed

    def test_a_restored_object_clears_the_label_without_erasing_the_break(
        self, db_session
    ):
        """A label that could never be cleared would be a trap, not a judgement.

        The break stays in the log as the account of what happened; a
        later ``verified`` observation supersedes it. Nothing is updated
        or deleted, which is what keeps the record append-only.
        """
        calc = _make_minimal_opt_calc(db_session)
        artifact = calc.artifacts[0]
        artifact.sha256 = "c5" + "0" * 62
        db_session.flush()
        self._break(db_session, artifact)
        assert (
            evaluate_computed_calculation(db_session, calc.id).hard_fail_reason
            is HardFailReason.artifact_integrity_failed
        )

        db_session.add(
            ArtifactIntegrityEvent(
                sha256=artifact.sha256,
                artifact_id=artifact.id,
                finding=ArtifactIntegrityFinding.verified,
                detected_during=(
                    ArtifactIntegrityDetectionContext.verification_sweep
                ),
                observed_sha256=artifact.sha256,
                observed_bytes=artifact.bytes,
            )
        )
        db_session.flush()
        db_session.expire_all()

        result = evaluate_computed_calculation(db_session, calc.id)
        assert result.hard_fail_reason is None
        # The break is still on the record — cleared, not erased.
        assert len(db_session.get(CalculationArtifact, artifact.id).integrity_events) == 2

    def test_a_verified_row_must_carry_the_matching_digest(self, db_session):
        """A hard fail is cleared by evidence, never by assertion.

        Without this constraint an operator could clear a custody break
        by writing a row that claims a repair that never happened.
        """
        calc = _make_minimal_opt_calc(db_session)
        artifact = calc.artifacts[0]
        artifact.sha256 = "c6" + "0" * 62
        db_session.flush()

        # Savepoint so the constraint violation does not tear down the
        # per-test transaction the fixture owns.
        with pytest.raises(IntegrityError), db_session.begin_nested():
            db_session.add(
                ArtifactIntegrityEvent(
                    sha256=artifact.sha256,
                    artifact_id=artifact.id,
                    finding=ArtifactIntegrityFinding.verified,
                    # Not the key it is stored under: an unevidenced claim.
                    observed_sha256="d" * 64,
                    detected_during=ArtifactIntegrityDetectionContext.download,
                )
            )
            db_session.flush()

    def test_custody_is_reported_ahead_of_the_geometry_verdict(self, db_session):
        """When both apply, the reason names the one the operator can act on.

        A geometry-validation verdict derived from a log whose stored
        copy is corrupt is the more misleading of the two answers.
        """
        calc = _make_minimal_opt_calc(
            db_session, geom_validation=ValidationStatus.fail
        )
        calc.artifacts[0].sha256 = "c4" + "0" * 62
        db_session.flush()
        self._break(db_session, calc.artifacts[0])

        result = evaluate_computed_calculation(db_session, calc.id)
        assert result.hard_fail_reason is HardFailReason.artifact_integrity_failed


# ---------------------------------------------------------------------------
# 7. Result-block detection per calculation type
# ---------------------------------------------------------------------------


class TestResultBlockDetection:
    """``result_block_present`` resolves to the correct calc_*_result table."""

    def test_sp_with_result_passes(self, db_session):
        species = _make_species(db_session)
        entry = _make_species_entry(db_session, species)
        lot = _make_lot(db_session)
        in_g = _make_geometry(db_session)
        calc = Calculation(
            type=CalculationType.sp,
            species_entry_id=entry.id,
            lot_id=lot.id,
        )
        db_session.add(calc)
        db_session.flush()
        db_session.add(
            CalculationInputGeometry(
                calculation_id=calc.id, geometry_id=in_g.id, input_order=1
            )
        )
        db_session.add(
            CalculationSPResult(
                calculation_id=calc.id, electronic_energy_hartree=-100.0
            )
        )
        db_session.flush()
        db_session.refresh(calc)

        result = evaluate_computed_calculation(db_session, calc.id)
        assert result.checks["result_block_present"] is EvidenceOutcome.passed
        # SP should not require an output geometry.
        assert result.checks["output_geometry_present"] is EvidenceOutcome.not_applicable

    def test_opt_with_result_passes(self, db_session):
        calc = _make_minimal_opt_calc(db_session)
        result = evaluate_computed_calculation(db_session, calc.id)
        assert result.checks["result_block_present"] is EvidenceOutcome.passed
        assert result.checks["output_geometry_present"] is EvidenceOutcome.passed

    def test_freq_with_result_passes(self, db_session):
        species = _make_species(db_session)
        entry = _make_species_entry(db_session, species)
        lot = _make_lot(db_session)
        in_g = _make_geometry(db_session)
        calc = Calculation(
            type=CalculationType.freq,
            species_entry_id=entry.id,
            lot_id=lot.id,
        )
        db_session.add(calc)
        db_session.flush()
        db_session.add(
            CalculationInputGeometry(
                calculation_id=calc.id, geometry_id=in_g.id, input_order=1
            )
        )
        db_session.add(
            CalculationFreqResult(
                calculation_id=calc.id,
                n_imag=0,
                zpe_hartree=0.05,
            )
        )
        db_session.flush()
        db_session.refresh(calc)

        result = evaluate_computed_calculation(db_session, calc.id)
        assert result.checks["result_block_present"] is EvidenceOutcome.passed
        # Freq does not produce a separate output geometry; check is N/A.
        assert result.checks["output_geometry_present"] is EvidenceOutcome.not_applicable

    def test_opt_without_result_block_is_missing(self, db_session):
        calc = _make_minimal_opt_calc(db_session, opt_result=False)
        result = evaluate_computed_calculation(db_session, calc.id)
        assert result.checks["result_block_present"] is EvidenceOutcome.missing


# ---------------------------------------------------------------------------
# 8. Evaluator side-effect freedom
# ---------------------------------------------------------------------------


class TestEvaluatorPurity:
    """The evaluator must not mutate scientific records and must not need an LLM."""

    def test_evaluator_does_not_mutate(self, db_session):
        calc = _make_minimal_opt_calc(db_session)
        before_lot_id = calc.lot_id
        before_n_artifacts = len(calc.artifacts)

        evaluate_computed_calculation(db_session, calc.id)
        db_session.refresh(calc)

        assert calc.lot_id == before_lot_id
        assert len(calc.artifacts) == before_n_artifacts

    def test_evaluator_does_not_require_llm_config(self, db_session, monkeypatch):
        """Stripping LLM-shaped env vars must not affect the evaluation.

        The deterministic evaluator never reads any LLM provider config.
        We assert this by removing every env var that *looks* like an
        LLM key and confirming the evaluator still returns a complete
        evaluation.
        """
        for var in (
            "ANTHROPIC_API_KEY",
            "OPENAI_API_KEY",
            "GOOGLE_API_KEY",
            "GEMINI_API_KEY",
            "AZURE_OPENAI_API_KEY",
        ):
            monkeypatch.delenv(var, raising=False)

        calc = _make_minimal_opt_calc(db_session)
        result = evaluate_computed_calculation(db_session, calc.id)
        assert result.rubric == "computed_calculation"
        assert result.evidence_completeness >= 0.0
        assert result.is_certified is False


# ---------------------------------------------------------------------------
# 9. Aggregation invariants
# ---------------------------------------------------------------------------


class TestAggregationInvariants:
    """Numerator/denominator counts and the check map must stay consistent."""

    def test_passed_plus_missing_equals_possible_count(self, db_session):
        calc = _make_minimal_opt_calc(db_session, artifact=False, parameters=False)
        result = evaluate_computed_calculation(db_session, calc.id)
        outcomes = list(result.checks.values())
        assert (
            outcomes.count(EvidenceOutcome.passed)
            + outcomes.count(EvidenceOutcome.missing)
            == result.possible_count
        )

    def test_passed_count_matches_passed_entries_in_the_map(self, db_session):
        calc = _make_minimal_opt_calc(db_session)
        result = evaluate_computed_calculation(db_session, calc.id)
        assert result.passed_count == list(result.checks.values()).count(
            EvidenceOutcome.passed
        )

    def test_completeness_in_unit_interval(self, db_session):
        calc = _make_minimal_opt_calc(db_session)
        result = evaluate_computed_calculation(db_session, calc.id)
        assert 0.0 <= result.evidence_completeness <= 1.0

    def test_is_certified_always_false_from_evaluator(self, db_session):
        calc = _make_minimal_opt_calc(db_session)
        result = evaluate_computed_calculation(db_session, calc.id)
        assert result.is_certified is False


# ---------------------------------------------------------------------------
# 10. Computed kinetics rubric
# ---------------------------------------------------------------------------


class TestComputedKineticsEvaluator:
    """Focused tests for computed_kinetics_v1 evidence completeness."""

    def test_kinetics_rubric_registered(self):
        rubric = select_rubric("kinetics")
        assert rubric is COMPUTED_KINETICS
        assert rubric.name == "computed_kinetics"
        assert rubric.version == 2

    def test_missing_loaded_kinetics_returns_hard_failed(self):
        result = evaluate_loaded_kinetics(None)
        assert result.label is EvidenceBadge.hard_failed
        assert result.record_type == "kinetics"
        assert result.record_id is None
        assert result.rubric == "computed_kinetics"
        assert result.hard_fail_reason is HardFailReason.kinetics_missing

    def test_sparse_computed_kinetics_has_low_evidence(self, db_session):
        kinetics = _make_kinetics(db_session, arrhenius=False, temperature_range=False)
        result = evaluate_computed_kinetics(db_session, kinetics.id)
        assert result.label in {EvidenceBadge.sparse, EvidenceBadge.unsupported}
        assert result.checks["source_calculations_present"] is EvidenceOutcome.missing
        assert result.checks["arrhenius_parameters_complete"] is EvidenceOutcome.missing

    def test_core_arrhenius_and_temperature_checks_pass(self, db_session):
        kinetics = _make_kinetics(db_session)
        result = evaluate_computed_kinetics(db_session, kinetics.id)
        assert result.checks["reaction_entry_present"] is EvidenceOutcome.passed
        assert result.checks["kinetics_model_present"] is EvidenceOutcome.passed
        assert result.checks["arrhenius_parameters_complete"] is EvidenceOutcome.passed
        assert result.checks["arrhenius_units_present"] is EvidenceOutcome.passed
        assert result.checks["temperature_range_present"] is EvidenceOutcome.passed
        assert result.checks["temperature_range_valid"] is EvidenceOutcome.passed

    def test_missing_temperature_range_reports_missing(self, db_session):
        kinetics = _make_kinetics(db_session, temperature_range=False)
        result = evaluate_computed_kinetics(db_session, kinetics.id)
        assert result.checks["temperature_range_present"] is EvidenceOutcome.missing
        assert result.checks["temperature_range_valid"] is EvidenceOutcome.not_applicable
        assert result.hard_fail_reason is None

    def test_single_temperature_range_is_not_hard_failed(self, db_session):
        """A one-point validity range is a datum reported at a single temperature.

        ``tmin == tmax`` looks like the only
        definitionally-invalid range reachable end-to-end -- ``ck_*_tmin_le_tmax``
        and ``ck_*_tmin_k_gt_0`` refuse inverted and non-positive ranges at the
        database -- but is not invalid at all: a rate constant
        measured at 298 K has a one-point range, and both the upload schema and
        the database already permit it. The definitional rule itself stays pinned
        by ``TestTemperatureRangeDefinitionalPredicate``, which needs no database.
        """
        kinetics = _make_kinetics(db_session, tmin_k=500.0, tmax_k=500.0)
        result = evaluate_computed_kinetics(db_session, kinetics.id)
        assert result.label is not EvidenceBadge.hard_failed
        assert result.hard_fail_reason is not HardFailReason.invalid_temperature_range

    def test_hot_but_ordered_temperature_range_is_not_hard_failed(self, db_session):
        """Shock-tube / detonation / plasma ranges are correct science.

        Per the blocking-tier rule the upper bound is an expectation, not a definition: it is
        demoted to the graded ``temperature_range_valid`` check, which lowers
        completeness without labelling the record ``hard_failed``.
        """
        kinetics = _make_kinetics(db_session, tmin_k=300.0, tmax_k=15_000.0)
        result = evaluate_computed_kinetics(db_session, kinetics.id)
        assert result.hard_fail_reason is None
        assert result.label is not EvidenceBadge.hard_failed
        # The expectation still fires, at the graded tier only.
        assert result.checks["temperature_range_valid"] is EvidenceOutcome.missing

    def test_source_calculations_raise_evidence_completeness(self, db_session):
        sparse = _make_kinetics(db_session)
        rich = _make_kinetics(db_session)
        calc = _make_minimal_opt_calc(
            db_session,
        )
        _link_kinetics_source(
            db_session,
            kinetics=rich,
            calculation=calc,
            role=KineticsCalculationRole.ts_energy,
        )

        sparse_result = evaluate_computed_kinetics(db_session, sparse.id)
        rich_result = evaluate_computed_kinetics(db_session, rich.id)

        assert rich_result.evidence_completeness > sparse_result.evidence_completeness
        assert rich_result.checks["source_calculations_present"] is EvidenceOutcome.passed
        assert rich_result.checks["source_calculation_lot_present"] is EvidenceOutcome.passed

    def test_ts_and_frequency_roles_pass_corresponding_checks(self, db_session):
        kinetics = _make_kinetics(db_session)
        ts_calc = _make_minimal_opt_calc(db_session)
        freq_calc = _make_minimal_opt_calc(db_session)
        _link_kinetics_source(
            db_session,
            kinetics=kinetics,
            calculation=ts_calc,
            role=KineticsCalculationRole.ts_energy,
        )
        _link_kinetics_source(
            db_session,
            kinetics=kinetics,
            calculation=freq_calc,
            role=KineticsCalculationRole.freq,
        )

        result = evaluate_computed_kinetics(db_session, kinetics.id)
        assert result.checks["ts_energy_source_present"] is EvidenceOutcome.passed
        assert result.checks["frequency_source_present"] is EvidenceOutcome.passed

    def test_missing_uncertainty_is_not_hard_fail(self, db_session):
        kinetics = _make_kinetics(db_session, uncertainty=False)
        result = evaluate_computed_kinetics(db_session, kinetics.id)
        assert result.checks["uncertainty_present"] is EvidenceOutcome.missing
        assert result.label is not EvidenceBadge.hard_failed
        assert result.hard_fail_reason is None

    def test_source_geometry_failure_is_advisory_not_a_hard_fail(self, db_session):
        # Rubric v2: an automated geometry-validation fail is curator attention, never a hard fail. It stays
        # visible as a warning on the geometry check and does not touch the non-hard-failed evidence check.
        kinetics = _make_kinetics(db_session)
        calc = _make_minimal_opt_calc(
            db_session,
            geom_validation=ValidationStatus.fail,
        )
        _link_kinetics_source(
            db_session,
            kinetics=kinetics,
            calculation=calc,
            role=KineticsCalculationRole.ts_energy,
        )

        result = evaluate_computed_kinetics(db_session, kinetics.id)
        assert result.label is not EvidenceBadge.hard_failed
        assert result.hard_fail_reason is None
        assert (
            result.checks["geometry_validation_not_failed_for_source_calculations"]
            is EvidenceOutcome.warning
        )

    def test_source_geometry_warning_is_advisory(self, db_session):
        kinetics = _make_kinetics(db_session)
        calc = _make_minimal_opt_calc(
            db_session,
            geom_validation=ValidationStatus.warning,
        )
        _link_kinetics_source(
            db_session,
            kinetics=kinetics,
            calculation=calc,
            role=KineticsCalculationRole.ts_energy,
        )

        result = evaluate_computed_kinetics(db_session, kinetics.id)
        assert (
            result.checks["geometry_validation_not_failed_for_source_calculations"]
            is EvidenceOutcome.warning
        )
        assert result.label is not EvidenceBadge.hard_failed

    def test_loaded_kinetics_matches_id_entrypoint(self, db_session):
        kinetics = _make_kinetics(db_session, uncertainty=True)
        calc = _make_minimal_opt_calc(db_session)
        _link_kinetics_source(
            db_session,
            kinetics=kinetics,
            calculation=calc,
            role=KineticsCalculationRole.ts_energy,
        )
        db_session.refresh(kinetics)

        loaded = evaluate_loaded_kinetics(kinetics)
        by_id = evaluate_computed_kinetics(db_session, kinetics.id)
        assert loaded == by_id

    def test_evaluator_does_not_mutate_kinetics(self, db_session):
        kinetics = _make_kinetics(db_session, uncertainty=True)
        before_a = kinetics.a
        before_tmin = kinetics.tmin_k
        before_sources = len(kinetics.source_calculations)

        evaluate_computed_kinetics(db_session, kinetics.id)
        db_session.refresh(kinetics)

        assert kinetics.a == before_a
        assert kinetics.tmin_k == before_tmin
        assert len(kinetics.source_calculations) == before_sources

    def test_kinetics_evaluator_does_not_require_llm_config(
        self, db_session, monkeypatch
    ):
        for var in (
            "ANTHROPIC_API_KEY",
            "OPENAI_API_KEY",
            "GOOGLE_API_KEY",
            "GEMINI_API_KEY",
            "AZURE_OPENAI_API_KEY",
        ):
            monkeypatch.delenv(var, raising=False)

        kinetics = _make_kinetics(db_session)
        result = evaluate_computed_kinetics(db_session, kinetics.id)
        assert result.rubric == "computed_kinetics"
        assert result.evidence_completeness >= 0.0
        assert result.is_certified is False


_PRESENT = "geometry_validation_present_for_source_calculations"
_NOT_FAILED = "geometry_validation_not_failed_for_source_calculations"


def _make_dependent_calc(
    db_session: Session,
    *,
    calc_type: CalculationType,
    parent: Calculation | None = None,
    role: CalculationDependencyRole | None = None,
    species_entry_id: int | None = None,
    natoms: int | None = None,
) -> Calculation:
    """A species-owned calculation, optionally depending on ``parent`` through ``role``."""
    if species_entry_id is None:
        species_entry_id = (
            parent.species_entry_id
            if parent is not None
            else _make_species_entry(db_session, _make_species(db_session)).id
        )
    calc = Calculation(type=calc_type, species_entry_id=species_entry_id)
    db_session.add(calc)
    db_session.flush()
    if natoms is not None:
        geom = Geometry(natoms=natoms, geom_hash=_next_geom_hash(), xyz_text="dummy")
        db_session.add(geom)
        db_session.flush()
        db_session.add(
            CalculationInputGeometry(calculation_id=calc.id, geometry_id=geom.id, input_order=1)
        )
    if parent is not None:
        db_session.add(
            CalculationDependency(
                parent_calculation_id=parent.id,
                child_calculation_id=calc.id,
                dependency_role=role,
            )
        )
    db_session.flush()
    db_session.refresh(calc)
    return calc


def _make_ts_owned_calc(db_session: Session, calc_type: CalculationType) -> Calculation:
    ts = make_transition_state(db_session, reaction_entry=_make_reaction_entry(db_session))
    tse = make_transition_state_entry(db_session, transition_state=ts)
    calc = Calculation(type=calc_type, transition_state_entry_id=tse.id)
    db_session.add(calc)
    db_session.flush()
    db_session.refresh(calc)
    return calc


def _source_geometry_checks(
    db_session: Session, kinetics: Kinetics
) -> dict[str, EvidenceOutcome]:
    """The two source-geometry checks, asserted equal through both evaluator entrypoints."""
    db_session.refresh(kinetics)
    by_id = evaluate_computed_kinetics(db_session, kinetics.id)
    loaded = evaluate_loaded_kinetics(kinetics)
    assert by_id.checks[_PRESENT] is loaded.checks[_PRESENT]
    assert by_id.checks.get(_NOT_FAILED) is loaded.checks.get(_NOT_FAILED)
    # A warning-kind check is recorded only when it fires or is not applicable.
    return {_PRESENT: by_id.checks[_PRESENT], _NOT_FAILED: by_id.checks.get(_NOT_FAILED)}


def _link(db_session, kinetics, calc, role):
    _link_kinetics_source(db_session, kinetics=kinetics, calculation=calc, role=role)


class TestKineticsSourceGeometryResolution:
    """Strong kinetics sources are judged on the opt they ran on, not on themselves."""

    def test_species_sources_resolve_to_validated_parent_opts(self, db_session):
        kinetics = _make_kinetics(db_session)
        r_opt = _make_minimal_opt_calc(db_session)
        p_opt = _make_minimal_opt_calc(db_session)
        f_opt = _make_minimal_opt_calc(db_session)
        r_sp = _make_dependent_calc(
            db_session,
            calc_type=CalculationType.sp,
            parent=r_opt,
            role=CalculationDependencyRole.single_point_on,
        )
        p_sp = _make_dependent_calc(
            db_session,
            calc_type=CalculationType.sp,
            parent=p_opt,
            role=CalculationDependencyRole.single_point_on,
        )
        r_freq = _make_dependent_calc(
            db_session,
            calc_type=CalculationType.freq,
            parent=f_opt,
            role=CalculationDependencyRole.freq_on,
        )
        _link(db_session, kinetics, r_sp, KineticsCalculationRole.reactant_energy)
        _link(db_session, kinetics, p_sp, KineticsCalculationRole.product_energy)
        _link(db_session, kinetics, r_freq, KineticsCalculationRole.freq)

        checks = _source_geometry_checks(db_session, kinetics)
        assert checks[_PRESENT] is EvidenceOutcome.passed
        assert checks[_NOT_FAILED] is None

    def test_parent_opt_without_validation_row_is_missing(self, db_session):
        kinetics = _make_kinetics(db_session)
        opt = _make_minimal_opt_calc(db_session, geom_validation=None)
        sp = _make_dependent_calc(
            db_session,
            calc_type=CalculationType.sp,
            parent=opt,
            role=CalculationDependencyRole.single_point_on,
        )
        _link(db_session, kinetics, sp, KineticsCalculationRole.reactant_energy)

        checks = _source_geometry_checks(db_session, kinetics)
        assert checks[_PRESENT] is EvidenceOutcome.missing
        assert checks[_NOT_FAILED] is EvidenceOutcome.not_applicable

    def test_only_ts_owned_sources_are_not_applicable(self, db_session):
        kinetics = _make_kinetics(db_session)
        _link(
            db_session,
            kinetics,
            _make_ts_owned_calc(db_session, CalculationType.sp),
            KineticsCalculationRole.ts_energy,
        )
        _link(
            db_session,
            kinetics,
            _make_ts_owned_calc(db_session, CalculationType.freq),
            KineticsCalculationRole.freq,
        )

        checks = _source_geometry_checks(db_session, kinetics)
        assert checks[_PRESENT] is EvidenceOutcome.not_applicable
        assert checks[_NOT_FAILED] is EvidenceOutcome.not_applicable

    def test_single_atom_and_ts_sources_are_not_applicable(self, db_session):
        kinetics = _make_kinetics(db_session)
        atom_sp = _make_dependent_calc(db_session, calc_type=CalculationType.sp, natoms=1)
        _link(db_session, kinetics, atom_sp, KineticsCalculationRole.reactant_energy)
        _link(
            db_session,
            kinetics,
            _make_ts_owned_calc(db_session, CalculationType.sp),
            KineticsCalculationRole.ts_energy,
        )

        assert _source_geometry_checks(db_session, kinetics)[_PRESENT] is (
            EvidenceOutcome.not_applicable
        )

    def test_source_with_no_edge_to_an_opt_is_missing_when_alone(self, db_session):
        kinetics = _make_kinetics(db_session)
        sp = _make_dependent_calc(db_session, calc_type=CalculationType.sp, natoms=3)
        _link(db_session, kinetics, sp, KineticsCalculationRole.reactant_energy)

        assert _source_geometry_checks(db_session, kinetics)[_PRESENT] is (
            EvidenceOutcome.missing
        )

    def test_unresolved_source_beside_a_resolved_one_is_missing(self, db_session):
        kinetics = _make_kinetics(db_session)
        opt = _make_minimal_opt_calc(db_session)
        resolved = _make_dependent_calc(
            db_session,
            calc_type=CalculationType.sp,
            parent=opt,
            role=CalculationDependencyRole.single_point_on,
        )
        unresolved = _make_dependent_calc(db_session, calc_type=CalculationType.sp, natoms=3)
        _link(db_session, kinetics, resolved, KineticsCalculationRole.reactant_energy)
        _link(db_session, kinetics, unresolved, KineticsCalculationRole.product_energy)

        assert _source_geometry_checks(db_session, kinetics)[_PRESENT] is EvidenceOutcome.missing

    @pytest.mark.parametrize("status", [ValidationStatus.fail, ValidationStatus.warning])
    def test_parent_validation_that_did_not_pass_is_a_warning(self, db_session, status):
        kinetics = _make_kinetics(db_session)
        opt = _make_minimal_opt_calc(db_session, geom_validation=status)
        sp = _make_dependent_calc(
            db_session,
            calc_type=CalculationType.sp,
            parent=opt,
            role=CalculationDependencyRole.single_point_on,
        )
        _link(db_session, kinetics, sp, KineticsCalculationRole.reactant_energy)

        checks = _source_geometry_checks(db_session, kinetics)
        assert checks[_PRESENT] is EvidenceOutcome.passed
        assert checks[_NOT_FAILED] is EvidenceOutcome.warning

    def test_composite_source_is_left_out(self, db_session):
        kinetics = _make_kinetics(db_session)
        composite = _make_dependent_calc(db_session, calc_type=CalculationType.composite)
        _link(db_session, kinetics, composite, KineticsCalculationRole.reactant_energy)

        assert _source_geometry_checks(db_session, kinetics)[_PRESENT] is (
            EvidenceOutcome.not_applicable
        )

    def test_source_on_a_composite_parent_is_left_out(self, db_session):
        kinetics = _make_kinetics(db_session)
        composite = _make_dependent_calc(db_session, calc_type=CalculationType.composite)
        sp = _make_dependent_calc(
            db_session,
            calc_type=CalculationType.freq,
            parent=composite,
            role=CalculationDependencyRole.freq_on,
        )
        _link(db_session, kinetics, sp, KineticsCalculationRole.freq)

        assert _source_geometry_checks(db_session, kinetics)[_PRESENT] is (
            EvidenceOutcome.not_applicable
        )

    def test_parent_owned_by_another_species_entry_does_not_count(self, db_session):
        kinetics = _make_kinetics(db_session)
        good_opt = _make_minimal_opt_calc(db_session)
        good = _make_dependent_calc(
            db_session,
            calc_type=CalculationType.sp,
            parent=good_opt,
            role=CalculationDependencyRole.single_point_on,
        )
        foreign_opt = _make_minimal_opt_calc(db_session)
        stray = _make_dependent_calc(
            db_session,
            calc_type=CalculationType.sp,
            parent=foreign_opt,
            role=CalculationDependencyRole.single_point_on,
            species_entry_id=_make_species_entry(db_session, _make_species(db_session)).id,
        )
        _link(db_session, kinetics, good, KineticsCalculationRole.reactant_energy)
        _link(db_session, kinetics, stray, KineticsCalculationRole.product_energy)

        assert _source_geometry_checks(db_session, kinetics)[_PRESENT] is EvidenceOutcome.missing

    def test_edge_that_is_not_a_geometry_edge_is_not_followed(self, db_session):
        kinetics = _make_kinetics(db_session)
        opt = _make_minimal_opt_calc(db_session)
        sp = _make_dependent_calc(
            db_session,
            calc_type=CalculationType.sp,
            parent=opt,
            role=CalculationDependencyRole.arkane_source,
            natoms=3,
        )
        _link(db_session, kinetics, sp, KineticsCalculationRole.reactant_energy)

        assert _source_geometry_checks(db_session, kinetics)[_PRESENT] is (
            EvidenceOutcome.missing
        )

    def test_opt_source_is_judged_on_itself(self, db_session):
        kinetics = _make_kinetics(db_session)
        opt = _make_minimal_opt_calc(db_session, geom_validation=None)
        _link(db_session, kinetics, opt, KineticsCalculationRole.ts_energy)

        assert _source_geometry_checks(db_session, kinetics)[_PRESENT] is EvidenceOutcome.missing


class _SpeciesRecordGeometryKit:
    """Make, link and evaluate one species-owned record type for the source-geometry checks."""

    def __init__(self, make, link, source_role, opt_role, by_id, loaded):
        self.make, self.link = make, link
        self.source_role, self.opt_role = source_role, opt_role
        self.by_id, self.loaded = by_id, loaded


_SPECIES_RECORD_KITS = {
    "thermo": _SpeciesRecordGeometryKit(
        make=lambda db: _make_thermo(db),
        link=lambda db, rec, calc, role: _link_thermo_source(db, thermo=rec, calculation=calc, role=role),
        source_role=ThermoCalculationRole.freq,
        opt_role=ThermoCalculationRole.opt,
        by_id=evaluate_computed_thermo,
        loaded=evaluate_loaded_thermo,
    ),
    "statmech": _SpeciesRecordGeometryKit(
        make=lambda db: _make_statmech(db),
        link=lambda db, rec, calc, role: _link_statmech_source(db, statmech=rec, calculation=calc, role=role),
        source_role=StatmechCalculationRole.freq,
        opt_role=StatmechCalculationRole.opt,
        by_id=evaluate_computed_statmech,
        loaded=evaluate_loaded_statmech,
    ),
    "transport": _SpeciesRecordGeometryKit(
        make=lambda db: _make_transport(db),
        link=lambda db, rec, calc, role: _link_transport_source(db, transport=rec, calculation=calc, role=role),
        source_role=TransportCalculationRole.full_transport,
        opt_role=TransportCalculationRole.full_transport,
        by_id=evaluate_computed_transport,
        loaded=evaluate_loaded_transport,
    ),
}


@pytest.fixture(params=sorted(_SPECIES_RECORD_KITS))
def geometry_kit(request) -> _SpeciesRecordGeometryKit:
    return _SPECIES_RECORD_KITS[request.param]


def _freq_on(db_session, parent):
    return _make_dependent_calc(
        db_session,
        calc_type=CalculationType.freq,
        parent=parent,
        role=CalculationDependencyRole.freq_on,
    )


def _record_geometry_checks(db_session, kit, record) -> dict[str, EvidenceOutcome]:
    """The two source-geometry checks, asserted equal through both evaluator entrypoints."""
    db_session.refresh(record)
    by_id = kit.by_id(db_session, record.id)
    loaded = kit.loaded(record)
    assert by_id.checks[_PRESENT] is loaded.checks[_PRESENT]
    assert by_id.checks.get(_NOT_FAILED) is loaded.checks.get(_NOT_FAILED)
    return {_PRESENT: by_id.checks[_PRESENT], _NOT_FAILED: by_id.checks.get(_NOT_FAILED)}


class TestSpeciesRecordSourceGeometryResolution:
    """Thermo, statmech and transport judge a strong source on the opt it ran on, as kinetics does."""

    def test_freq_source_resolves_to_its_validated_parent_opt(self, db_session, geometry_kit):
        record = geometry_kit.make(db_session)
        freq = _freq_on(db_session, _make_minimal_opt_calc(db_session))
        geometry_kit.link(db_session, record, freq, geometry_kit.source_role)

        checks = _record_geometry_checks(db_session, geometry_kit, record)
        assert checks[_PRESENT] is EvidenceOutcome.passed
        assert checks[_NOT_FAILED] is None

    def test_sp_source_resolves_to_its_validated_parent_opt(self, db_session, geometry_kit):
        record = geometry_kit.make(db_session)
        sp = _make_dependent_calc(
            db_session,
            calc_type=CalculationType.sp,
            parent=_make_minimal_opt_calc(db_session),
            role=CalculationDependencyRole.single_point_on,
        )
        geometry_kit.link(db_session, record, sp, geometry_kit.source_role)

        assert _record_geometry_checks(db_session, geometry_kit, record)[_PRESENT] is EvidenceOutcome.passed

    def test_freq_source_with_no_parent_opt_is_missing(self, db_session, geometry_kit):
        record = geometry_kit.make(db_session)
        freq = _make_dependent_calc(db_session, calc_type=CalculationType.freq, natoms=3)
        geometry_kit.link(db_session, record, freq, geometry_kit.source_role)

        checks = _record_geometry_checks(db_session, geometry_kit, record)
        assert checks[_PRESENT] is EvidenceOutcome.missing
        assert checks[_NOT_FAILED] is EvidenceOutcome.not_applicable

    def test_parent_opt_without_validation_row_is_missing(self, db_session, geometry_kit):
        record = geometry_kit.make(db_session)
        freq = _freq_on(db_session, _make_minimal_opt_calc(db_session, geom_validation=None))
        geometry_kit.link(db_session, record, freq, geometry_kit.source_role)

        checks = _record_geometry_checks(db_session, geometry_kit, record)
        assert checks[_PRESENT] is EvidenceOutcome.missing
        assert checks[_NOT_FAILED] is EvidenceOutcome.not_applicable

    def test_unresolved_source_beside_a_resolved_one_is_missing(self, db_session, geometry_kit):
        record = geometry_kit.make(db_session)
        resolved = _freq_on(db_session, _make_minimal_opt_calc(db_session))
        unresolved = _make_dependent_calc(db_session, calc_type=CalculationType.sp, natoms=3)
        geometry_kit.link(db_session, record, resolved, geometry_kit.source_role)
        geometry_kit.link(db_session, record, unresolved, geometry_kit.source_role)

        assert _record_geometry_checks(db_session, geometry_kit, record)[_PRESENT] is EvidenceOutcome.missing

    def test_withholding_the_unvalidated_parent_does_not_raise_the_score(self, db_session, geometry_kit):
        from app.services.selection_kernel.evidence_view import evidence_subject

        record = geometry_kit.make(db_session)
        opt = _make_minimal_opt_calc(db_session, geom_validation=None)
        geometry_kit.link(db_session, record, _freq_on(db_session, opt), geometry_kit.source_role)
        db_session.refresh(record)

        shown = geometry_kit.loaded(record)
        withheld = geometry_kit.loaded(evidence_subject(record, {opt.public_ref}))
        assert shown.checks[_PRESENT] is EvidenceOutcome.missing
        assert withheld.checks[_PRESENT] is EvidenceOutcome.missing
        assert withheld.evidence_completeness <= shown.evidence_completeness

    @pytest.mark.parametrize("status", [ValidationStatus.fail, ValidationStatus.warning])
    def test_parent_validation_that_did_not_pass_is_a_warning(self, db_session, geometry_kit, status):
        record = geometry_kit.make(db_session)
        freq = _freq_on(db_session, _make_minimal_opt_calc(db_session, geom_validation=status))
        geometry_kit.link(db_session, record, freq, geometry_kit.source_role)

        checks = _record_geometry_checks(db_session, geometry_kit, record)
        assert checks[_PRESENT] is EvidenceOutcome.passed
        assert checks[_NOT_FAILED] is EvidenceOutcome.warning

    def test_only_ts_owned_sources_are_not_applicable(self, db_session, geometry_kit):
        record = geometry_kit.make(db_session)
        geometry_kit.link(
            db_session, record, _make_ts_owned_calc(db_session, CalculationType.freq), geometry_kit.source_role
        )

        checks = _record_geometry_checks(db_session, geometry_kit, record)
        assert checks[_PRESENT] is EvidenceOutcome.not_applicable
        assert checks[_NOT_FAILED] is EvidenceOutcome.not_applicable

    def test_single_atom_source_is_not_applicable(self, db_session, geometry_kit):
        record = geometry_kit.make(db_session)
        atom = _make_dependent_calc(db_session, calc_type=CalculationType.sp, natoms=1)
        geometry_kit.link(db_session, record, atom, geometry_kit.source_role)

        assert _record_geometry_checks(db_session, geometry_kit, record)[_PRESENT] is (
            EvidenceOutcome.not_applicable
        )

    def test_composite_source_is_left_out(self, db_session, geometry_kit):
        record = geometry_kit.make(db_session)
        composite = _make_dependent_calc(db_session, calc_type=CalculationType.composite)
        geometry_kit.link(db_session, record, composite, geometry_kit.source_role)

        assert _record_geometry_checks(db_session, geometry_kit, record)[_PRESENT] is (
            EvidenceOutcome.not_applicable
        )

    def test_source_on_a_composite_parent_is_left_out(self, db_session, geometry_kit):
        record = geometry_kit.make(db_session)
        composite = _make_dependent_calc(db_session, calc_type=CalculationType.composite)
        geometry_kit.link(db_session, record, _freq_on(db_session, composite), geometry_kit.source_role)

        assert _record_geometry_checks(db_session, geometry_kit, record)[_PRESENT] is (
            EvidenceOutcome.not_applicable
        )

    def test_parent_owned_by_another_species_entry_does_not_count(self, db_session, geometry_kit):
        record = geometry_kit.make(db_session)
        stray = _make_dependent_calc(
            db_session,
            calc_type=CalculationType.freq,
            parent=_make_minimal_opt_calc(db_session),
            role=CalculationDependencyRole.freq_on,
            species_entry_id=_make_species_entry(db_session, _make_species(db_session)).id,
        )
        geometry_kit.link(db_session, record, stray, geometry_kit.source_role)

        assert _record_geometry_checks(db_session, geometry_kit, record)[_PRESENT] is EvidenceOutcome.missing

    def test_edge_that_is_not_a_geometry_edge_is_not_followed(self, db_session, geometry_kit):
        record = geometry_kit.make(db_session)
        freq = _make_dependent_calc(
            db_session,
            calc_type=CalculationType.freq,
            parent=_make_minimal_opt_calc(db_session),
            role=CalculationDependencyRole.arkane_source,
            natoms=3,
        )
        geometry_kit.link(db_session, record, freq, geometry_kit.source_role)

        assert _record_geometry_checks(db_session, geometry_kit, record)[_PRESENT] is EvidenceOutcome.missing

    def test_opt_source_is_judged_on_itself(self, db_session, geometry_kit):
        record = geometry_kit.make(db_session)
        geometry_kit.link(db_session, record, _make_minimal_opt_calc(db_session), geometry_kit.opt_role)
        assert _record_geometry_checks(db_session, geometry_kit, record)[_PRESENT] is EvidenceOutcome.passed

    def test_opt_source_without_validation_is_missing(self, db_session, geometry_kit):
        record = geometry_kit.make(db_session)
        opt = _make_minimal_opt_calc(db_session, geom_validation=None)
        geometry_kit.link(db_session, record, opt, geometry_kit.opt_role)
        assert _record_geometry_checks(db_session, geometry_kit, record)[_PRESENT] is EvidenceOutcome.missing


_STATMECH_KIT = _SPECIES_RECORD_KITS["statmech"]


def _scan_on(db_session, parent, **kwargs):
    return _make_dependent_calc(
        db_session,
        calc_type=CalculationType.scan,
        parent=parent,
        role=CalculationDependencyRole.scan_parent,
        **kwargs,
    )


def _statmech_with_sources(db_session, *sources):
    """A statmech record linking each ``(calc, role)`` in ``sources``."""
    record = _STATMECH_KIT.make(db_session)
    for calc, role in sources:
        _STATMECH_KIT.link(db_session, record, calc, role)
    return record


class TestStatmechScanSourceGeometry:
    """A scan source of a species-owned statmech record is judged on its scan_parent optimization."""

    def test_scan_on_a_validated_parent_rests_on_that_parent(self, db_session):
        parent = _make_minimal_opt_calc(db_session)
        record = _statmech_with_sources(
            db_session,
            (parent, StatmechCalculationRole.opt),
            (_scan_on(db_session, parent), StatmechCalculationRole.scan),
        )

        checks = _record_geometry_checks(db_session, _STATMECH_KIT, record)
        assert checks[_PRESENT] is EvidenceOutcome.passed
        assert checks[_NOT_FAILED] is None

    def test_scan_on_a_parent_that_is_not_a_source_reads_that_parent(self, db_session):
        parent = _make_minimal_opt_calc(db_session)
        record = _statmech_with_sources(
            db_session, (_scan_on(db_session, parent), StatmechCalculationRole.scan)
        )

        assert _record_geometry_checks(db_session, _STATMECH_KIT, record)[_PRESENT] is EvidenceOutcome.passed

    @pytest.mark.parametrize(
        "validation",
        [None, ValidationStatus.passed, ValidationStatus.warning, ValidationStatus.fail],
    )
    def test_scan_outcome_matches_its_parent_alone(self, db_session, validation):
        parent = _make_minimal_opt_calc(db_session, geom_validation=validation)
        via_scan = _statmech_with_sources(
            db_session, (_scan_on(db_session, parent), StatmechCalculationRole.scan)
        )
        alone = _statmech_with_sources(
            db_session, (_make_minimal_opt_calc(db_session, geom_validation=validation), StatmechCalculationRole.opt)
        )

        assert _record_geometry_checks(db_session, _STATMECH_KIT, via_scan) == _record_geometry_checks(
            db_session, _STATMECH_KIT, alone
        )

    def test_scan_does_not_borrow_a_sibling_opt(self, db_session):
        sibling = _make_minimal_opt_calc(db_session)
        unvalidated = _make_minimal_opt_calc(db_session, geom_validation=None)
        record = _statmech_with_sources(
            db_session,
            (sibling, StatmechCalculationRole.opt),
            (_scan_on(db_session, unvalidated), StatmechCalculationRole.scan),
        )

        assert _record_geometry_checks(db_session, _STATMECH_KIT, record)[_PRESENT] is EvidenceOutcome.missing

    def test_scan_without_scan_parent_is_missing(self, db_session):
        scan = _make_dependent_calc(db_session, calc_type=CalculationType.scan, natoms=3)
        alone = _statmech_with_sources(db_session, (scan, StatmechCalculationRole.scan))
        assert _record_geometry_checks(db_session, _STATMECH_KIT, alone)[_PRESENT] is EvidenceOutcome.missing

        beside = _statmech_with_sources(
            db_session,
            (_make_minimal_opt_calc(db_session), StatmechCalculationRole.opt),
            (scan, StatmechCalculationRole.scan),
        )
        assert _record_geometry_checks(db_session, _STATMECH_KIT, beside)[_PRESENT] is EvidenceOutcome.missing

    def test_scan_on_another_entrys_opt_is_missing(self, db_session):
        stray = _scan_on(
            db_session,
            _make_minimal_opt_calc(db_session),
            species_entry_id=_make_species_entry(db_session, _make_species(db_session)).id,
        )
        record = _statmech_with_sources(db_session, (stray, StatmechCalculationRole.scan))

        assert _record_geometry_checks(db_session, _STATMECH_KIT, record)[_PRESENT] is EvidenceOutcome.missing

    def test_scan_on_a_ts_owned_opt_is_missing(self, db_session):
        ts_opt = _make_ts_owned_calc(db_session, CalculationType.opt)
        db_session.add(
            CalculationGeometryValidation(
                calculation_id=ts_opt.id,
                validation_status=ValidationStatus.passed,
                species_smiles="CCO",
                is_isomorphic=True,
            )
        )
        db_session.flush()
        scan = _scan_on(
            db_session,
            ts_opt,
            species_entry_id=_make_species_entry(db_session, _make_species(db_session)).id,
        )
        record = _statmech_with_sources(db_session, (scan, StatmechCalculationRole.scan))

        assert _record_geometry_checks(db_session, _STATMECH_KIT, record)[_PRESENT] is EvidenceOutcome.missing

    def test_scan_on_a_composite_parent_is_left_out(self, db_session):
        composite = _make_dependent_calc(db_session, calc_type=CalculationType.composite)
        record = _statmech_with_sources(
            db_session, (_scan_on(db_session, composite), StatmechCalculationRole.scan)
        )

        assert _record_geometry_checks(db_session, _STATMECH_KIT, record)[_PRESENT] is (
            EvidenceOutcome.not_applicable
        )

    def test_withholding_the_scan_parent_does_not_raise_the_score(self, db_session):
        from app.services.selection_kernel.evidence_view import evidence_subject

        parent = _make_minimal_opt_calc(db_session)
        record = _statmech_with_sources(
            db_session, (_scan_on(db_session, parent), StatmechCalculationRole.scan)
        )
        db_session.refresh(record)

        shown = _STATMECH_KIT.loaded(record)
        withheld = _STATMECH_KIT.loaded(evidence_subject(record, {parent.public_ref}))
        assert shown.checks[_PRESENT] is EvidenceOutcome.passed
        assert withheld.checks[_PRESENT] is EvidenceOutcome.missing
        assert withheld.evidence_completeness <= shown.evidence_completeness

    def test_statmech_without_scans_is_unchanged(self, db_session):
        opt = _make_minimal_opt_calc(db_session)
        record = _statmech_with_sources(
            db_session,
            (opt, StatmechCalculationRole.opt),
            (_freq_on(db_session, opt), StatmechCalculationRole.freq),
        )

        assert _record_geometry_checks(db_session, _STATMECH_KIT, record)[_PRESENT] is EvidenceOutcome.passed

    def test_kinetics_scan_source_is_not_followed(self, db_session):
        kinetics = _make_kinetics(db_session)
        scan = _scan_on(db_session, _make_minimal_opt_calc(db_session), natoms=3)
        _link(db_session, kinetics, scan, KineticsCalculationRole.reactant_energy)

        assert _source_geometry_checks(db_session, kinetics)[_PRESENT] is EvidenceOutcome.missing

    def test_statmech_explain_names_the_scan_parent(self):
        for rubric in (COMPUTED_STATMECH, COMPUTED_TS_STATMECH):
            explain = {
                check.name: check.explain for check in rubric.checks
            }[_PRESENT]
            assert "scan_parent" in explain
            assert "A scan source reaches no opt" not in explain


# ---------------------------------------------------------------------------
# 11. Computed thermo rubric
# ---------------------------------------------------------------------------


class TestComputedThermoEvaluator:
    """Focused tests for computed_thermo_v1 evidence completeness."""

    def test_thermo_rubric_registered(self):
        rubric = select_rubric("thermo")
        assert rubric is COMPUTED_THERMO
        assert rubric.name == "computed_thermo"
        assert rubric.version == 2

    def test_missing_loaded_thermo_returns_hard_failed(self):
        result = evaluate_loaded_thermo(None)
        assert result.label is EvidenceBadge.hard_failed
        assert result.record_type == "thermo"
        assert result.record_id is None
        assert result.rubric == "computed_thermo"
        assert result.hard_fail_reason is HardFailReason.thermo_missing

    def test_sparse_computed_thermo_has_low_evidence(self, db_session):
        thermo = _make_thermo(db_session, scalar=True, temperature_range=False)
        result = evaluate_computed_thermo(db_session, thermo.id)
        assert result.label in {EvidenceBadge.sparse, EvidenceBadge.unsupported}
        assert result.checks["source_calculations_present"] is EvidenceOutcome.missing
        assert result.checks["source_calculation_lot_present"] is EvidenceOutcome.missing

    def test_species_and_scalar_representation_checks_pass(self, db_session):
        thermo = _make_thermo(db_session, scalar=True, temperature_range=False)
        result = evaluate_computed_thermo(db_session, thermo.id)
        assert result.checks["species_entry_present"] is EvidenceOutcome.passed
        assert result.checks["thermo_origin_is_computed"] is EvidenceOutcome.passed
        assert result.checks["thermo_model_present"] is EvidenceOutcome.passed
        assert result.checks["scalar_thermo_present"] is EvidenceOutcome.passed
        assert result.checks["at_least_one_thermo_representation_present"] is EvidenceOutcome.passed
        assert result.checks["nasa_coefficients_present"] is EvidenceOutcome.not_applicable
        assert result.checks["thermo_points_present"] is EvidenceOutcome.not_applicable

    def test_nasa_representation_checks_pass(self, db_session):
        thermo = _make_thermo(db_session, scalar=False, nasa=True)
        result = evaluate_computed_thermo(db_session, thermo.id)
        assert result.checks["nasa_coefficients_present"] is EvidenceOutcome.passed
        assert result.checks["at_least_one_thermo_representation_present"] is EvidenceOutcome.passed
        assert result.checks["temperature_range_present_if_applicable"] is EvidenceOutcome.passed
        assert result.checks["temperature_range_valid"] is EvidenceOutcome.passed

    def test_points_representation_checks_pass(self, db_session):
        thermo = _make_thermo(
            db_session,
            scalar=False,
            points=True,
            temperature_range=False,
        )
        result = evaluate_computed_thermo(db_session, thermo.id)
        assert result.checks["thermo_points_present"] is EvidenceOutcome.passed
        assert result.checks["at_least_one_thermo_representation_present"] is EvidenceOutcome.passed
        assert result.checks["scalar_thermo_present"] is EvidenceOutcome.not_applicable

    def test_nasa9_only_representation_checks_pass(self, db_session):
        thermo = _make_thermo(
            db_session,
            scalar=False,
            nasa=False,
            nasa9=True,
            points=False,
            temperature_range=False,
        )
        result = evaluate_computed_thermo(db_session, thermo.id)
        # A NASA-9-only record has a valid model and representation.
        assert result.checks["thermo_model_present"] is EvidenceOutcome.passed
        assert result.checks["at_least_one_thermo_representation_present"] is EvidenceOutcome.passed
        # Its intrinsic interval bounds count as a present, valid range.
        assert result.checks["temperature_range_present_if_applicable"] is EvidenceOutcome.passed
        assert result.checks["temperature_range_valid"] is EvidenceOutcome.passed
        # The other representation forms are legitimately absent -> N/A, not missing.
        assert result.checks["scalar_thermo_present"] is EvidenceOutcome.not_applicable
        assert result.checks["nasa_coefficients_present"] is EvidenceOutcome.not_applicable
        assert result.checks["thermo_points_present"] is EvidenceOutcome.not_applicable
        assert result.hard_fail_reason is None

    def test_nasa9_glenn_high_temperature_interval_not_hard_failed(self, db_session):
        # Canonical NASA-9 (Gordon & McBride / NASA Glenn) fits extend to
        # 20,000 K via the standard 6,000-20,000 K high-temperature interval.
        # Such a valid record must NOT hard-fail the temperature-range check
        # (regression guard for the too-tight 10,000 K envelope).
        thermo = _make_thermo(
            db_session,
            scalar=False,
            nasa9=True,
            nasa9_high_t_max_k=20_000.0,
            points=False,
            temperature_range=False,
        )
        result = evaluate_computed_thermo(db_session, thermo.id)
        assert result.hard_fail_reason is None
        assert result.checks["temperature_range_valid"] is EvidenceOutcome.passed

    def test_wilhoit_only_representation_checks_pass(self, db_session):
        # Wilhoit has no intrinsic piecewise range; drive range via top-level bounds.
        thermo = _make_thermo(
            db_session,
            scalar=False,
            nasa=False,
            wilhoit=True,
            points=False,
            temperature_range=True,
        )
        result = evaluate_computed_thermo(db_session, thermo.id)
        assert result.checks["thermo_model_present"] is EvidenceOutcome.passed
        assert result.checks["at_least_one_thermo_representation_present"] is EvidenceOutcome.passed
        # Range comes from the top-level tmin_k/tmax_k, not from wilhoit itself.
        assert result.checks["temperature_range_present_if_applicable"] is EvidenceOutcome.passed
        assert result.checks["temperature_range_valid"] is EvidenceOutcome.passed
        assert result.checks["scalar_thermo_present"] is EvidenceOutcome.not_applicable
        assert result.checks["nasa_coefficients_present"] is EvidenceOutcome.not_applicable
        assert result.checks["thermo_points_present"] is EvidenceOutcome.not_applicable
        assert result.hard_fail_reason is None

    def test_wilhoit_only_without_top_level_range_is_not_applicable(self, db_session):
        # No intrinsic range for wilhoit and no top-level bounds -> range check N/A.
        thermo = _make_thermo(
            db_session,
            scalar=False,
            nasa=False,
            wilhoit=True,
            points=False,
            temperature_range=False,
        )
        result = evaluate_computed_thermo(db_session, thermo.id)
        assert result.checks["at_least_one_thermo_representation_present"] is EvidenceOutcome.passed
        assert (
            result.checks["temperature_range_present_if_applicable"]
            is EvidenceOutcome.not_applicable
        )
        assert result.checks["temperature_range_valid"] is EvidenceOutcome.not_applicable
        assert result.hard_fail_reason is None

    def test_missing_all_representations_hard_fails(self, db_session):
        thermo = _make_thermo(
            db_session,
            scalar=False,
            nasa=False,
            points=False,
            temperature_range=False,
        )
        result = evaluate_computed_thermo(db_session, thermo.id)
        assert result.label is EvidenceBadge.hard_failed
        assert (
            result.hard_fail_reason is HardFailReason.no_thermo_representation_present
        )
        assert result.checks["at_least_one_thermo_representation_present"] is EvidenceOutcome.missing

    def test_missing_temperature_range_reports_not_applicable_for_scalar(
        self, db_session
    ):
        thermo = _make_thermo(db_session, scalar=True, temperature_range=False)
        result = evaluate_computed_thermo(db_session, thermo.id)
        assert result.checks["temperature_range_present_if_applicable"] is EvidenceOutcome.not_applicable
        assert result.checks["temperature_range_valid"] is EvidenceOutcome.not_applicable
        assert result.hard_fail_reason is None

    def test_single_temperature_range_is_not_hard_failed(self, db_session):
        """A one-point validity range is a datum reported at a single temperature.

        ``tmin == tmax`` looks like the only
        definitionally-invalid range reachable end-to-end -- ``ck_*_tmin_le_tmax``
        and ``ck_*_tmin_k_gt_0`` refuse inverted and non-positive ranges at the
        database -- but is not invalid at all: a rate constant
        measured at 298 K has a one-point range, and both the upload schema and
        the database already permit it. The definitional rule itself stays pinned
        by ``TestTemperatureRangeDefinitionalPredicate``, which needs no database.
        """
        thermo = _make_thermo(db_session, scalar=True, tmin_k=500.0, tmax_k=500.0)
        result = evaluate_computed_thermo(db_session, thermo.id)
        assert result.label is not EvidenceBadge.hard_failed
        assert result.hard_fail_reason is not HardFailReason.invalid_temperature_range

    def test_hot_but_ordered_temperature_range_is_not_hard_failed(self, db_session):
        """A range above the graded NASA-Glenn cap is hot, not wrong.

        Per the blocking-tier rule the upper bound is an expectation, not a definition; it is
        demoted to the graded ``temperature_range_valid`` check.
        """
        thermo = _make_thermo(db_session, scalar=True, tmin_k=300.0, tmax_k=25_000.0)
        result = evaluate_computed_thermo(db_session, thermo.id)
        assert result.hard_fail_reason is None
        assert result.label is not EvidenceBadge.hard_failed
        # The expectation still fires, at the graded tier only.
        assert result.checks["temperature_range_valid"] is EvidenceOutcome.missing

    def test_source_calculations_raise_evidence_completeness(self, db_session):
        sparse = _make_thermo(db_session, scalar=True)
        rich = _make_thermo(db_session, scalar=True)
        calc = _make_minimal_opt_calc(
            db_session,
        )
        _link_thermo_source(
            db_session,
            thermo=rich,
            calculation=calc,
            role=ThermoCalculationRole.opt,
        )

        sparse_result = evaluate_computed_thermo(db_session, sparse.id)
        rich_result = evaluate_computed_thermo(db_session, rich.id)

        assert rich_result.evidence_completeness > sparse_result.evidence_completeness
        assert rich_result.checks["source_calculations_present"] is EvidenceOutcome.passed
        assert rich_result.checks["source_calculation_lot_present"] is EvidenceOutcome.passed

    def test_opt_freq_and_sp_roles_pass_corresponding_checks(self, db_session):
        thermo = _make_thermo(db_session, scalar=True)
        opt_calc = _make_minimal_opt_calc(db_session)
        freq_calc = _make_minimal_opt_calc(db_session)
        sp_calc = _make_minimal_opt_calc(db_session)
        _link_thermo_source(
            db_session,
            thermo=thermo,
            calculation=opt_calc,
            role=ThermoCalculationRole.opt,
        )
        _link_thermo_source(
            db_session,
            thermo=thermo,
            calculation=freq_calc,
            role=ThermoCalculationRole.freq,
        )
        _link_thermo_source(
            db_session,
            thermo=thermo,
            calculation=sp_calc,
            role=ThermoCalculationRole.sp,
        )

        result = evaluate_computed_thermo(db_session, thermo.id)
        assert result.checks["opt_source_present"] is EvidenceOutcome.passed
        assert result.checks["freq_source_present"] is EvidenceOutcome.passed
        assert result.checks["sp_or_composite_source_present_if_applicable"] is EvidenceOutcome.passed

    def test_missing_uncertainty_is_not_hard_fail(self, db_session):
        thermo = _make_thermo(db_session, scalar=True, uncertainty=False)
        result = evaluate_computed_thermo(db_session, thermo.id)
        assert result.checks["uncertainty_present"] is EvidenceOutcome.missing
        assert result.label is not EvidenceBadge.hard_failed
        assert result.hard_fail_reason is None

    def test_source_geometry_failure_is_advisory_not_a_hard_fail(self, db_session):
        # Rubric v2: an automated geometry-validation fail is curator attention, never a hard fail. It stays
        # visible as a warning on the geometry check and does not touch the non-hard-failed evidence check.
        thermo = _make_thermo(db_session, scalar=True)
        calc = _make_minimal_opt_calc(
            db_session,
            geom_validation=ValidationStatus.fail,
        )
        _link_thermo_source(
            db_session,
            thermo=thermo,
            calculation=calc,
            role=ThermoCalculationRole.opt,
        )

        result = evaluate_computed_thermo(db_session, thermo.id)
        assert result.label is not EvidenceBadge.hard_failed
        assert result.hard_fail_reason is None
        # The automated mismatch stays visible on the geometry check itself, as a warning (never passed, never
        # not_applicable): the demotion must not erase it.
        assert (
            result.checks["geometry_validation_not_failed_for_source_calculations"]
            is EvidenceOutcome.warning
        )
        assert (
            result.checks["source_calculation_has_non_hard_failed_evidence"]
            is EvidenceOutcome.passed
        )

    def test_a_custody_broken_source_still_hard_fails_and_fails_the_evidence_check(self, db_session):
        thermo = _make_thermo(db_session, scalar=True)
        calc = _make_minimal_opt_calc(db_session, custody_broken=True)
        _link_thermo_source(db_session, thermo=thermo, calculation=calc, role=ThermoCalculationRole.opt)

        result = evaluate_computed_thermo(db_session, thermo.id)
        assert result.label is EvidenceBadge.hard_failed
        assert result.hard_fail_reason is HardFailReason.source_calculation_hard_failed_for_required_role
        assert result.checks["source_calculation_has_non_hard_failed_evidence"] is EvidenceOutcome.missing

    def test_a_custody_break_on_an_optional_source_fails_the_check_and_does_not_hard_fail(self, db_session):
        thermo = _make_thermo(db_session, scalar=True)
        opt = _make_minimal_opt_calc(db_session)
        sp = _make_minimal_opt_calc(db_session)
        _link_thermo_source(db_session, thermo=thermo, calculation=opt, role=ThermoCalculationRole.opt)
        _link_thermo_source(db_session, thermo=thermo, calculation=sp, role=ThermoCalculationRole.sp)
        clean = evaluate_computed_thermo(db_session, thermo.id)
        assert clean.checks["source_calculation_has_non_hard_failed_evidence"] is EvidenceOutcome.passed

        break_custody(db_session, sp)
        db_session.expire_all()
        result = evaluate_computed_thermo(db_session, thermo.id)
        assert result.checks["source_calculation_has_non_hard_failed_evidence"] is EvidenceOutcome.missing
        assert result.label is not EvidenceBadge.hard_failed
        assert result.hard_fail_reason is None

    def test_source_geometry_warning_is_advisory(self, db_session):
        thermo = _make_thermo(db_session, scalar=True)
        calc = _make_minimal_opt_calc(
            db_session,
            geom_validation=ValidationStatus.warning,
        )
        _link_thermo_source(
            db_session,
            thermo=thermo,
            calculation=calc,
            role=ThermoCalculationRole.opt,
        )

        result = evaluate_computed_thermo(db_session, thermo.id)
        assert (
            result.checks["geometry_validation_not_failed_for_source_calculations"]
            is EvidenceOutcome.warning
        )
        assert result.label is not EvidenceBadge.hard_failed

    def test_loaded_thermo_matches_id_entrypoint(self, db_session):
        thermo = _make_thermo(db_session, scalar=True, uncertainty=True)
        calc = _make_minimal_opt_calc(db_session)
        _link_thermo_source(
            db_session,
            thermo=thermo,
            calculation=calc,
            role=ThermoCalculationRole.opt,
        )
        db_session.refresh(thermo)

        loaded = evaluate_loaded_thermo(thermo)
        by_id = evaluate_computed_thermo(db_session, thermo.id)
        assert loaded == by_id

    def test_evaluator_does_not_mutate_thermo(self, db_session):
        thermo = _make_thermo(db_session, scalar=True, uncertainty=True)
        before_h298 = thermo.h298_kj_mol
        before_tmin = thermo.tmin_k
        before_sources = len(thermo.source_calculations)

        evaluate_computed_thermo(db_session, thermo.id)
        db_session.refresh(thermo)

        assert thermo.h298_kj_mol == before_h298
        assert thermo.tmin_k == before_tmin
        assert len(thermo.source_calculations) == before_sources

    def test_thermo_evaluator_does_not_require_llm_config(
        self, db_session, monkeypatch
    ):
        for var in (
            "ANTHROPIC_API_KEY",
            "OPENAI_API_KEY",
            "GOOGLE_API_KEY",
            "GEMINI_API_KEY",
            "AZURE_OPENAI_API_KEY",
        ):
            monkeypatch.delenv(var, raising=False)

        thermo = _make_thermo(db_session, scalar=True)
        result = evaluate_computed_thermo(db_session, thermo.id)
        assert result.rubric == "computed_thermo"
        assert result.evidence_completeness >= 0.0
        assert result.is_certified is False


class TestCorrectionSchemeTrustChecks:
    """Correction-scheme provenance.

    A different axis from every check above: those ask whether an energy
    correction was *applied* to the record at all; these ask whether the
    *cited scheme itself* documents which software release computed its
    parameters and which literature it comes from. Both are worth having;
    neither substitutes for the other.

    ``applied_energy_correction`` targets a species entry
    (``target_species_entry_id``), not a specific thermo row, so a scheme
    is attached to the fixture via
    ``_make_applied_energy_correction_for_species_entry(thermo.species_entry, ...)``.
    """

    def test_software_scoped_scheme_without_release_reports_missing(
        self, db_session
    ):
        thermo = _make_thermo(db_session, scalar=True)
        scheme = _make_energy_correction_scheme(
            db_session, kind=EnergyCorrectionSchemeKind.bac_petersson
        )
        _make_applied_energy_correction_for_species_entry(
            db_session, species_entry=thermo.species_entry, scheme=scheme
        )

        result = evaluate_computed_thermo(db_session, thermo.id)
        assert (
            result.checks["correction_scheme_software_release_present"]
            is EvidenceOutcome.missing
        )

    def test_software_scoped_scheme_with_release_reports_passed(self, db_session):
        release = _make_software_release(db_session)
        thermo = _make_thermo(db_session, scalar=True)
        scheme = _make_energy_correction_scheme(
            db_session,
            kind=EnergyCorrectionSchemeKind.atom_energy,
            software_release=release,
        )
        _make_applied_energy_correction_for_species_entry(
            db_session, species_entry=thermo.species_entry, scheme=scheme
        )

        result = evaluate_computed_thermo(db_session, thermo.id)
        assert (
            result.checks["correction_scheme_software_release_present"]
            is EvidenceOutcome.passed
        )

    @pytest.mark.parametrize(
        "kind",
        [
            EnergyCorrectionSchemeKind.atom_hf,
            EnergyCorrectionSchemeKind.atom_thermal,
            EnergyCorrectionSchemeKind.soc,
        ],
    )
    def test_constant_kind_scheme_reports_not_applicable(self, db_session, kind):
        """atom_hf/atom_thermal/soc are physical/reference constants, not a
        program's output -- the software axis does not apply to them, and
        neither does the literature axis (same applicability condition)."""
        thermo = _make_thermo(db_session, scalar=True)
        scheme = _make_energy_correction_scheme(db_session, kind=kind)
        _make_applied_energy_correction_for_species_entry(
            db_session, species_entry=thermo.species_entry, scheme=scheme
        )

        result = evaluate_computed_thermo(db_session, thermo.id)
        assert (
            result.checks["correction_scheme_software_release_present"]
            is EvidenceOutcome.not_applicable
        )
        assert (
            result.checks["correction_scheme_literature_present"]
            is EvidenceOutcome.not_applicable
        )

    def test_no_scheme_cited_reports_not_applicable(self, db_session):
        """A record with no applied energy correction at all has nothing
        to check -- not_applicable, never a vacuous pass."""
        thermo = _make_thermo(db_session, scalar=True)

        result = evaluate_computed_thermo(db_session, thermo.id)
        assert (
            result.checks["correction_scheme_software_release_present"]
            is EvidenceOutcome.not_applicable
        )
        assert (
            result.checks["correction_scheme_literature_present"]
            is EvidenceOutcome.not_applicable
        )

    def test_scheme_with_literature_reports_literature_passed(self, db_session):
        literature = Literature(kind=LiteratureKind.article, title="Petersson 1998")
        db_session.add(literature)
        db_session.flush()
        thermo = _make_thermo(db_session, scalar=True)
        scheme = _make_energy_correction_scheme(
            db_session,
            kind=EnergyCorrectionSchemeKind.bac_petersson,
            source_literature_id=literature.id,
        )
        _make_applied_energy_correction_for_species_entry(
            db_session, species_entry=thermo.species_entry, scheme=scheme
        )

        result = evaluate_computed_thermo(db_session, thermo.id)
        assert (
            result.checks["correction_scheme_literature_present"]
            is EvidenceOutcome.passed
        )
        # Software release was never set on this scheme -- the two checks
        # are independent axes and must not leak into one another.
        assert (
            result.checks["correction_scheme_software_release_present"]
            is EvidenceOutcome.missing
        )

    def test_new_checks_never_gate_well_supported_label(self, db_session):
        """Optional checks are informational: their absence must never
        block a well_supported label (checks are "advised, not required"
        in the rubric exactly as in the upload).

        On this rubric a maximally-provisioned computed_thermo
        fixture tops out at evidence_completeness == 0.95 (19/20) even
        before these two checks exist -- one "missing" unit is already
        structurally unavoidable
        (``frequency_scale_factor_present_if_applicable`` is always
        "missing" once a frequency source is linked, since the schema has
        no scale-factor relationship on thermo yet). Every "optional"
        check ever added to this rubric contributes to the completeness
        *ratio* even when it does not gate reaching well_supported via
        ``all_required_passed`` -- that is true of the 20 optional checks
        besides these two, not something specific to
        them. What must never happen, and is asserted here, is this
        record's label moving because the *new* checks do not apply to
        it: a thermo record that cites no correction scheme at all.
        """
        thermo = _make_thermo(db_session, scalar=True, uncertainty=True)
        workflow_tool = WorkflowTool(name="trust-eval-well-supported-tool")
        db_session.add(workflow_tool)
        db_session.flush()
        workflow_tool_release = WorkflowToolRelease(
            workflow_tool_id=workflow_tool.id, version="1.0"
        )
        db_session.add(workflow_tool_release)
        db_session.flush()
        thermo.workflow_tool_release_id = workflow_tool_release.id
        db_session.flush()
        opt_calc = _make_minimal_opt_calc(db_session)
        sp_calc = _make_minimal_opt_calc(db_session)
        freq_calc = _make_minimal_opt_calc(db_session)
        _link_thermo_source(
            db_session, thermo=thermo, calculation=opt_calc, role=ThermoCalculationRole.opt
        )
        _link_thermo_source(
            db_session, thermo=thermo, calculation=sp_calc, role=ThermoCalculationRole.sp
        )
        _link_thermo_source(
            db_session, thermo=thermo, calculation=freq_calc, role=ThermoCalculationRole.freq
        )

        result = evaluate_computed_thermo(db_session, thermo.id)
        assert result.label is EvidenceBadge.well_supported
        assert (
            result.checks["correction_scheme_software_release_present"]
            is EvidenceOutcome.not_applicable
        )
        assert (
            result.checks["correction_scheme_literature_present"]
            is EvidenceOutcome.not_applicable
        )


# ---------------------------------------------------------------------------
# 12. Computed statmech rubric
# ---------------------------------------------------------------------------


class TestComputedStatmechEvaluator:
    """Focused tests for computed_statmech_v1 evidence completeness."""

    def test_statmech_rubric_registered(self):
        rubric = select_rubric("statmech")
        assert rubric is COMPUTED_STATMECH
        assert rubric.name == "computed_statmech"
        assert rubric.version == 2

    def test_missing_loaded_statmech_returns_hard_failed(self):
        result = evaluate_loaded_statmech(None)
        assert result.label is EvidenceBadge.hard_failed
        assert result.record_type == "statmech"
        assert result.record_id is None
        assert result.rubric == "computed_statmech"
        assert result.hard_fail_reason is HardFailReason.statmech_missing

    def test_sparse_computed_statmech_has_low_evidence(self, db_session):
        statmech = _make_statmech(db_session, metadata=False)
        result = evaluate_computed_statmech(db_session, statmech.id)
        assert result.label in {EvidenceBadge.sparse, EvidenceBadge.unsupported}
        assert result.checks["source_calculations_present"] is EvidenceOutcome.missing
        assert result.checks["statmech_treatment_present"] is EvidenceOutcome.missing
        assert result.checks["rigid_rotor_kind_present"] is EvidenceOutcome.missing

    def test_species_treatment_and_rotor_metadata_checks_pass(self, db_session):
        statmech = _make_statmech(db_session)
        result = evaluate_computed_statmech(db_session, statmech.id)
        assert result.checks["species_entry_present"] is EvidenceOutcome.passed
        assert result.checks["statmech_origin_is_computed"] is EvidenceOutcome.passed
        assert result.checks["statmech_treatment_present"] is EvidenceOutcome.passed
        assert result.checks["rigid_rotor_kind_present"] is EvidenceOutcome.passed
        assert result.checks["external_symmetry_present"] is EvidenceOutcome.passed
        assert result.checks["point_group_present"] is EvidenceOutcome.passed
        assert result.checks["is_linear_present"] is EvidenceOutcome.passed
        assert result.checks["uses_projected_frequencies_recorded"] is EvidenceOutcome.passed

    def test_frequency_scale_factor_passes_when_frequency_source_exists(
        self, db_session
    ):
        statmech = _make_statmech(db_session, frequency_scale_factor=True)
        freq_calc = _make_minimal_freq_calc(db_session)
        _link_statmech_source(
            db_session,
            statmech=statmech,
            calculation=freq_calc,
            role=StatmechCalculationRole.freq,
        )

        result = evaluate_computed_statmech(db_session, statmech.id)
        assert result.checks["frequency_scale_factor_present_if_applicable"] is EvidenceOutcome.passed

    def test_source_calculations_raise_evidence_completeness(self, db_session):
        sparse = _make_statmech(db_session)
        rich = _make_statmech(db_session)
        calc = _make_minimal_opt_calc(
            db_session,
        )
        _link_statmech_source(
            db_session,
            statmech=rich,
            calculation=calc,
            role=StatmechCalculationRole.opt,
        )

        sparse_result = evaluate_computed_statmech(db_session, sparse.id)
        rich_result = evaluate_computed_statmech(db_session, rich.id)

        assert rich_result.evidence_completeness > sparse_result.evidence_completeness
        assert rich_result.checks["source_calculations_present"] is EvidenceOutcome.passed
        assert rich_result.checks["source_calculation_lot_present"] is EvidenceOutcome.passed

    def test_opt_freq_and_sp_roles_pass_corresponding_checks(self, db_session):
        statmech = _make_statmech(db_session, frequency_scale_factor=True)
        opt_calc = _make_minimal_opt_calc(db_session)
        freq_calc = _make_minimal_freq_calc(db_session)
        sp_calc = _make_minimal_opt_calc(db_session)
        _link_statmech_source(
            db_session,
            statmech=statmech,
            calculation=opt_calc,
            role=StatmechCalculationRole.opt,
        )
        _link_statmech_source(
            db_session,
            statmech=statmech,
            calculation=freq_calc,
            role=StatmechCalculationRole.freq,
        )
        _link_statmech_source(
            db_session,
            statmech=statmech,
            calculation=sp_calc,
            role=StatmechCalculationRole.sp,
        )

        result = evaluate_computed_statmech(db_session, statmech.id)
        assert result.checks["opt_source_present"] is EvidenceOutcome.passed
        assert result.checks["freq_source_present"] is EvidenceOutcome.passed
        assert result.checks["sp_or_composite_source_present"] is EvidenceOutcome.passed

    def test_missing_frequency_source_reports_missing_not_hard_fail(self, db_session):
        statmech = _make_statmech(db_session)
        result = evaluate_computed_statmech(db_session, statmech.id)
        assert result.checks["freq_source_present"] is EvidenceOutcome.missing
        assert (
            result.checks["frequency_scale_factor_present_if_applicable"]
            is EvidenceOutcome.not_applicable
        )
        assert result.hard_fail_reason is None

    def test_torsion_checks_not_applicable_without_torsion_treatment(self, db_session):
        statmech = _make_statmech(db_session, treatment=StatmechTreatmentKind.rrho)
        result = evaluate_computed_statmech(db_session, statmech.id)
        assert (
            result.checks["torsions_recorded_if_hindered_rotor_treatment"]
            is EvidenceOutcome.not_applicable
        )
        assert result.checks["torsion_definitions_present"] is EvidenceOutcome.not_applicable
        assert result.checks["torsion_symmetry_recorded"] is EvidenceOutcome.not_applicable
        assert result.checks["scan_source_present_if_torsions_present"] is EvidenceOutcome.not_applicable

    @pytest.mark.parametrize("reason", ["rejected by the producer", "", "   "])
    def test_rejected_only_torsions_do_not_make_torsion_checks_apply(self, db_session, reason):
        statmech = _make_statmech(db_session, treatment=StatmechTreatmentKind.rrho)
        _add_statmech_torsion(db_session, statmech=statmech, symmetry_number=None, invalidated_reason=reason)

        result = evaluate_computed_statmech(db_session, statmech.id)
        assert result.checks["scan_source_present_if_torsions_present"] is EvidenceOutcome.not_applicable
        assert result.checks["torsion_definitions_present"] is EvidenceOutcome.not_applicable
        assert result.checks["torsion_symmetry_recorded"] is EvidenceOutcome.not_applicable

    def test_valid_torsion_without_scan_still_reads_missing(self, db_session):
        statmech = _make_statmech(db_session, treatment=StatmechTreatmentKind.rrho)
        _add_statmech_torsion(db_session, statmech=statmech)

        result = evaluate_computed_statmech(db_session, statmech.id)
        assert result.checks["scan_source_present_if_torsions_present"] is EvidenceOutcome.missing

    def test_rotor_aware_treatment_with_only_rejected_torsions_stays_applicable(self, db_session):
        statmech = _make_statmech(db_session, treatment=StatmechTreatmentKind.rrho_1d)
        _add_statmech_torsion(
            db_session, statmech=statmech, symmetry_number=None, invalidated_reason="rejected by the producer"
        )

        result = evaluate_computed_statmech(db_session, statmech.id)
        assert result.checks["scan_source_present_if_torsions_present"] is EvidenceOutcome.missing
        assert result.checks["torsion_definitions_present"] is not EvidenceOutcome.not_applicable
        assert result.checks["torsion_symmetry_recorded"] is not EvidenceOutcome.not_applicable

    def test_one_rejected_and_one_valid_torsion_without_scan_reads_missing(self, db_session):
        statmech = _make_statmech(db_session, treatment=StatmechTreatmentKind.rrho)
        _add_statmech_torsion(db_session, statmech=statmech, invalidated_reason="rejected by the producer")
        _add_statmech_torsion(db_session, statmech=statmech, torsion_index=2)

        result = evaluate_computed_statmech(db_session, statmech.id)
        assert result.checks["scan_source_present_if_torsions_present"] is EvidenceOutcome.missing

    def test_torsion_rows_and_definitions_pass_when_present(self, db_session):
        statmech = _make_statmech(
            db_session,
            treatment=StatmechTreatmentKind.rrho_1d,
        )
        scan_calc = _make_minimal_opt_calc(db_session)
        _link_statmech_source(
            db_session,
            statmech=statmech,
            calculation=scan_calc,
            role=StatmechCalculationRole.scan,
        )
        _add_statmech_torsion(db_session, statmech=statmech, source_scan=scan_calc)

        result = evaluate_computed_statmech(db_session, statmech.id)
        assert result.checks["torsions_recorded_if_hindered_rotor_treatment"] is EvidenceOutcome.passed
        assert result.checks["torsion_definitions_present"] is EvidenceOutcome.passed
        assert result.checks["torsion_symmetry_recorded"] is EvidenceOutcome.passed
        assert result.checks["scan_source_present_if_torsions_present"] is EvidenceOutcome.passed

    def test_source_geometry_failure_is_advisory_not_a_hard_fail(self, db_session):
        # Rubric v2: an automated geometry-validation fail is curator attention, never a hard fail. It stays
        # visible as a warning on the geometry check and does not touch the non-hard-failed evidence check.
        statmech = _make_statmech(db_session)
        calc = _make_minimal_opt_calc(
            db_session,
            geom_validation=ValidationStatus.fail,
        )
        _link_statmech_source(
            db_session,
            statmech=statmech,
            calculation=calc,
            role=StatmechCalculationRole.opt,
        )

        result = evaluate_computed_statmech(db_session, statmech.id)
        assert result.label is not EvidenceBadge.hard_failed
        assert result.hard_fail_reason is None
        # The automated mismatch stays visible on the geometry check itself, as a warning (never passed, never
        # not_applicable): the demotion must not erase it.
        assert (
            result.checks["geometry_validation_not_failed_for_source_calculations"]
            is EvidenceOutcome.warning
        )
        assert (
            result.checks["source_calculation_has_non_hard_failed_evidence"]
            is EvidenceOutcome.passed
        )

    def test_a_rejected_rotor_linked_to_a_failed_scan_is_not_a_hard_fail(self, db_session):
        statmech = _make_statmech(db_session, treatment=StatmechTreatmentKind.rrho)
        scan_calc = _make_minimal_opt_calc(db_session, custody_broken=True)
        _link_statmech_source(db_session, statmech=statmech, calculation=scan_calc, role=StatmechCalculationRole.scan)
        _add_statmech_torsion(
            db_session, statmech=statmech, source_scan=scan_calc, invalidated_reason="scan crashed"
        )

        result = evaluate_computed_statmech(db_session, statmech.id)
        assert result.label is not EvidenceBadge.hard_failed
        assert result.hard_fail_reason is None

    @pytest.mark.parametrize("reason", ["", "   "])
    def test_a_blank_rejection_reason_still_rejects_the_rotor(self, db_session, reason):
        statmech = _make_statmech(db_session, treatment=StatmechTreatmentKind.rrho)
        scan_calc = _make_minimal_opt_calc(db_session, custody_broken=True)
        _link_statmech_source(db_session, statmech=statmech, calculation=scan_calc, role=StatmechCalculationRole.scan)
        _add_statmech_torsion(db_session, statmech=statmech, source_scan=scan_calc, invalidated_reason=reason)

        assert evaluate_computed_statmech(db_session, statmech.id).hard_fail_reason is None

    def test_a_valid_rotor_linked_to_a_failed_scan_is_still_a_hard_fail(self, db_session):
        statmech = _make_statmech(db_session, treatment=StatmechTreatmentKind.rrho)
        scan_calc = _make_minimal_opt_calc(db_session, custody_broken=True)
        _link_statmech_source(db_session, statmech=statmech, calculation=scan_calc, role=StatmechCalculationRole.scan)
        _add_statmech_torsion(db_session, statmech=statmech, source_scan=scan_calc)

        result = evaluate_computed_statmech(db_session, statmech.id)
        assert result.label is EvidenceBadge.hard_failed
        assert result.hard_fail_reason is HardFailReason.source_calculation_hard_failed_for_required_role

    def test_a_rotor_aware_treatment_still_hard_fails_on_a_failed_scan_linked_to_a_rejected_rotor(self, db_session):
        statmech = _make_statmech(db_session, treatment=StatmechTreatmentKind.rrho_1d)
        scan_calc = _make_minimal_opt_calc(db_session, custody_broken=True)
        _link_statmech_source(db_session, statmech=statmech, calculation=scan_calc, role=StatmechCalculationRole.scan)
        _add_statmech_torsion(
            db_session, statmech=statmech, source_scan=scan_calc, invalidated_reason="scan crashed"
        )

        result = evaluate_computed_statmech(db_session, statmech.id)
        assert result.hard_fail_reason is HardFailReason.source_calculation_hard_failed_for_required_role

    def test_a_custody_broken_source_still_hard_fails_and_fails_the_evidence_check(self, db_session):
        statmech = _make_statmech(db_session)
        calc = _make_minimal_opt_calc(db_session, custody_broken=True)
        _link_statmech_source(db_session, statmech=statmech, calculation=calc, role=StatmechCalculationRole.opt)

        result = evaluate_computed_statmech(db_session, statmech.id)
        assert result.label is EvidenceBadge.hard_failed
        assert result.hard_fail_reason is HardFailReason.source_calculation_hard_failed_for_required_role
        assert result.checks["source_calculation_has_non_hard_failed_evidence"] is EvidenceOutcome.missing

    def test_source_geometry_warning_is_advisory(self, db_session):
        statmech = _make_statmech(db_session)
        calc = _make_minimal_opt_calc(
            db_session,
            geom_validation=ValidationStatus.warning,
        )
        _link_statmech_source(
            db_session,
            statmech=statmech,
            calculation=calc,
            role=StatmechCalculationRole.opt,
        )

        result = evaluate_computed_statmech(db_session, statmech.id)
        assert (
            result.checks["geometry_validation_not_failed_for_source_calculations"]
            is EvidenceOutcome.warning
        )
        assert result.label is not EvidenceBadge.hard_failed

    def test_loaded_statmech_matches_id_entrypoint(self, db_session):
        statmech = _make_statmech(db_session)
        calc = _make_minimal_opt_calc(db_session)
        _link_statmech_source(
            db_session,
            statmech=statmech,
            calculation=calc,
            role=StatmechCalculationRole.opt,
        )
        db_session.refresh(statmech)

        loaded = evaluate_loaded_statmech(statmech)
        by_id = evaluate_computed_statmech(db_session, statmech.id)
        assert loaded == by_id

    def test_evaluator_does_not_mutate_statmech(self, db_session):
        statmech = _make_statmech(db_session, frequency_scale_factor=True)
        before_treatment = statmech.statmech_treatment
        before_external_symmetry = statmech.external_symmetry
        before_sources = len(statmech.source_calculations)

        evaluate_computed_statmech(db_session, statmech.id)
        db_session.refresh(statmech)

        assert statmech.statmech_treatment is before_treatment
        assert statmech.external_symmetry == before_external_symmetry
        assert len(statmech.source_calculations) == before_sources

    def test_statmech_evaluator_does_not_require_llm_config(
        self, db_session, monkeypatch
    ):
        for var in (
            "ANTHROPIC_API_KEY",
            "OPENAI_API_KEY",
            "GOOGLE_API_KEY",
            "GEMINI_API_KEY",
            "AZURE_OPENAI_API_KEY",
        ):
            monkeypatch.delenv(var, raising=False)

        statmech = _make_statmech(db_session)
        result = evaluate_computed_statmech(db_session, statmech.id)
        assert result.rubric == "computed_statmech"
        assert result.evidence_completeness >= 0.0
        assert result.is_certified is False


# ---------------------------------------------------------------------------
# 13. Computed transport rubric
# ---------------------------------------------------------------------------


class TestComputedTransportEvaluator:
    """Focused tests for computed_transport_v1 evidence completeness."""

    def test_transport_rubric_registered(self):
        rubric = select_rubric("transport")
        assert rubric is COMPUTED_TRANSPORT
        assert rubric.name == "computed_transport"
        assert rubric.version == 2

    def test_missing_loaded_transport_returns_hard_failed(self):
        result = evaluate_loaded_transport(None)
        assert result.label is EvidenceBadge.hard_failed
        assert result.record_type == "transport"
        assert result.record_id is None
        assert result.rubric == "computed_transport"
        assert result.hard_fail_reason is HardFailReason.transport_missing

    def test_sparse_computed_transport_has_low_evidence(self, db_session):
        transport = _make_transport(db_session, lj=True)
        result = evaluate_computed_transport(db_session, transport.id)
        assert result.label in {EvidenceBadge.sparse, EvidenceBadge.partial}
        assert result.checks["source_calculations_present"] is EvidenceOutcome.missing
        assert result.checks["source_calculation_lot_present"] is EvidenceOutcome.missing

    def test_species_and_lj_pair_checks_pass(self, db_session):
        transport = _make_transport(db_session, lj=True)
        result = evaluate_computed_transport(db_session, transport.id)
        assert result.checks["species_entry_present"] is EvidenceOutcome.passed
        assert result.checks["transport_origin_is_computed"] is EvidenceOutcome.passed
        assert result.checks["transport_model_present"] is EvidenceOutcome.passed
        assert result.checks["transport_property_present"] is EvidenceOutcome.passed
        assert result.checks["lj_pair_present_if_applicable"] is EvidenceOutcome.passed
        assert result.checks["sigma_present"] is EvidenceOutcome.passed
        assert result.checks["epsilon_present"] is EvidenceOutcome.passed
        assert result.checks["sigma_epsilon_pair_consistent"] is EvidenceOutcome.passed

    def test_dipole_and_polarizability_property_checks_pass(self, db_session):
        transport = _make_transport(
            db_session,
            lj=False,
            dipole=True,
            polarizability=True,
            rotational_relaxation=True,
        )
        result = evaluate_computed_transport(db_session, transport.id)
        assert result.checks["dipole_present"] is EvidenceOutcome.passed
        assert result.checks["polarizability_present"] is EvidenceOutcome.passed
        assert result.checks["rotational_relaxation_present"] is EvidenceOutcome.passed
        assert result.checks["lj_pair_present_if_applicable"] is EvidenceOutcome.not_applicable

    def test_missing_all_transport_properties_hard_fails(self, db_session):
        transport = _make_transport(
            db_session,
            lj=False,
            dipole=False,
            polarizability=False,
            rotational_relaxation=False,
        )
        result = evaluate_computed_transport(db_session, transport.id)
        assert result.label is EvidenceBadge.hard_failed
        assert result.hard_fail_reason is HardFailReason.no_transport_property_present
        assert result.checks["transport_property_present"] is EvidenceOutcome.missing

    def test_invalid_lj_pair_hard_fails_loaded_object(self, db_session):
        entry = _make_species_entry(db_session, _make_species(db_session))
        transport = Transport(
            species_entry_id=entry.id,
            species_entry=entry,
            scientific_origin=ScientificOriginKind.computed,
            sigma_angstrom=3.8,
            epsilon_over_k_k=None,
        )
        result = evaluate_loaded_transport(transport)
        assert result.label is EvidenceBadge.hard_failed
        assert result.hard_fail_reason is HardFailReason.invalid_lj_pair
        assert result.checks["sigma_epsilon_pair_consistent"] is EvidenceOutcome.missing

    def test_source_calculations_raise_evidence_completeness(self, db_session):
        sparse = _make_transport(db_session, lj=True)
        rich = _make_transport(db_session, lj=True)
        calc = _make_minimal_opt_calc(db_session)
        _link_transport_source(
            db_session,
            transport=rich,
            calculation=calc,
            role=TransportCalculationRole.full_transport,
        )

        sparse_result = evaluate_computed_transport(db_session, sparse.id)
        rich_result = evaluate_computed_transport(db_session, rich.id)

        assert rich_result.evidence_completeness > sparse_result.evidence_completeness
        assert rich_result.checks["source_calculations_present"] is EvidenceOutcome.passed
        assert rich_result.checks["source_calculation_lot_present"] is EvidenceOutcome.passed

    def test_transport_source_roles_pass_corresponding_checks(self, db_session):
        transport = _make_transport(
            db_session,
            lj=True,
            dipole=True,
            polarizability=True,
        )
        full_calc = _make_minimal_opt_calc(db_session)
        dipole_calc = _make_minimal_opt_calc(db_session)
        polarizability_calc = _make_minimal_opt_calc(db_session)
        geometry_calc = _make_minimal_opt_calc(db_session)
        _link_transport_source(
            db_session,
            transport=transport,
            calculation=full_calc,
            role=TransportCalculationRole.full_transport,
        )
        _link_transport_source(
            db_session,
            transport=transport,
            calculation=dipole_calc,
            role=TransportCalculationRole.dipole,
        )
        _link_transport_source(
            db_session,
            transport=transport,
            calculation=polarizability_calc,
            role=TransportCalculationRole.polarizability,
        )
        _link_transport_source(
            db_session,
            transport=transport,
            calculation=geometry_calc,
            role=TransportCalculationRole.supporting_geometry,
        )

        result = evaluate_computed_transport(db_session, transport.id)
        assert result.checks["full_transport_source_present"] is EvidenceOutcome.passed
        assert result.checks["dipole_source_present_if_dipole_present"] is EvidenceOutcome.passed
        assert (
            result.checks["polarizability_source_present_if_polarizability_present"]
            is EvidenceOutcome.passed
        )
        assert result.checks["supporting_geometry_source_present"] is EvidenceOutcome.passed

    def test_missing_optional_source_roles_not_hard_fail(self, db_session):
        transport = _make_transport(db_session, lj=True, dipole=True)
        result = evaluate_computed_transport(db_session, transport.id)
        assert result.checks["full_transport_source_present"] is EvidenceOutcome.missing
        assert result.checks["dipole_source_present_if_dipole_present"] is EvidenceOutcome.missing
        assert (
            result.checks["polarizability_source_present_if_polarizability_present"]
            is EvidenceOutcome.not_applicable
        )
        assert result.hard_fail_reason is None

    def test_source_geometry_failure_is_advisory_not_a_hard_fail(self, db_session):
        # Rubric v2: an automated geometry-validation fail is curator attention, never a hard fail. It stays
        # visible as a warning on the geometry check and does not touch the non-hard-failed evidence check.
        transport = _make_transport(db_session, lj=True)
        calc = _make_minimal_opt_calc(
            db_session,
            geom_validation=ValidationStatus.fail,
        )
        _link_transport_source(
            db_session,
            transport=transport,
            calculation=calc,
            role=TransportCalculationRole.full_transport,
        )

        result = evaluate_computed_transport(db_session, transport.id)
        assert result.label is not EvidenceBadge.hard_failed
        assert result.hard_fail_reason is None
        # The automated mismatch stays visible on the geometry check itself, as a warning (never passed, never
        # not_applicable): the demotion must not erase it.
        assert (
            result.checks["geometry_validation_not_failed_for_source_calculations"]
            is EvidenceOutcome.warning
        )
        assert (
            result.checks["source_calculation_has_non_hard_failed_evidence"]
            is EvidenceOutcome.passed
        )

    def test_source_calculation_custody_break_affects_transport(self, db_session):
        transport = _make_transport(db_session, lj=True)
        calc = _make_minimal_opt_calc(
            db_session,
            custody_broken=True,
        )
        _link_transport_source(
            db_session,
            transport=transport,
            calculation=calc,
            role=TransportCalculationRole.full_transport,
        )

        result = evaluate_computed_transport(db_session, transport.id)
        assert result.label is EvidenceBadge.hard_failed
        assert (
            result.hard_fail_reason
            is HardFailReason.source_calculation_hard_failed_for_required_role
        )

    def test_source_geometry_warning_is_advisory(self, db_session):
        transport = _make_transport(db_session, lj=True)
        calc = _make_minimal_opt_calc(
            db_session,
            geom_validation=ValidationStatus.warning,
        )
        _link_transport_source(
            db_session,
            transport=transport,
            calculation=calc,
            role=TransportCalculationRole.full_transport,
        )

        result = evaluate_computed_transport(db_session, transport.id)
        assert (
            result.checks["geometry_validation_not_failed_for_source_calculations"]
            is EvidenceOutcome.warning
        )
        assert result.label is not EvidenceBadge.hard_failed

    def test_loaded_transport_matches_id_entrypoint(self, db_session):
        transport = _make_transport(db_session, lj=True, dipole=True)
        calc = _make_minimal_opt_calc(db_session)
        _link_transport_source(
            db_session,
            transport=transport,
            calculation=calc,
            role=TransportCalculationRole.full_transport,
        )

        by_id = evaluate_computed_transport(db_session, transport.id)
        loaded = evaluate_loaded_transport(transport)
        assert loaded == by_id

    def test_evaluator_does_not_mutate_transport(self, db_session):
        transport = _make_transport(db_session, lj=True, dipole=True)
        before_sigma = transport.sigma_angstrom
        before_dipole = transport.dipole_debye
        before_sources = len(transport.source_calculations)

        evaluate_computed_transport(db_session, transport.id)
        db_session.refresh(transport)

        assert transport.sigma_angstrom == before_sigma
        assert transport.dipole_debye == before_dipole
        assert len(transport.source_calculations) == before_sources

    def test_transport_evaluator_does_not_require_llm_config(
        self, db_session, monkeypatch
    ):
        for var in (
            "ANTHROPIC_API_KEY",
            "OPENAI_API_KEY",
            "GOOGLE_API_KEY",
            "GEMINI_API_KEY",
            "AZURE_OPENAI_API_KEY",
        ):
            monkeypatch.delenv(var, raising=False)

        transport = _make_transport(db_session, lj=True)
        result = evaluate_computed_transport(db_session, transport.id)
        assert result.rubric == "computed_transport"
        assert result.evidence_completeness >= 0.0
        assert result.is_certified is False


# ---------------------------------------------------------------------------
# 14. Temperature-range definitional predicate
# ---------------------------------------------------------------------------


class TestTemperatureRangeDefinitionalPredicate:
    """The hard-fail tier asserts a definition, never an expectation.

    These are pure-function tests on purpose. The ``thermo`` and ``kinetics``
    tables carry ``ck_*_tmin_k_gt_0`` and ``ck_*_tmin_le_tmax`` CHECK
    constraints, so a non-positive or inverted range cannot be inserted through
    Postgres at all; ``tmin == tmax`` is the only definitional violation
    reachable end-to-end (covered by
    ``test_invalid_temperature_range_hard_fails`` above). The predicate is
    tested directly so the definitional rule stays pinned regardless.
    """

    @pytest.mark.parametrize(
        "tmin_k, tmax_k",
        [
            (2000.0, 300.0),  # inverted
            (0.0, 2000.0),  # non-positive lower bound
            (-10.0, 2000.0),  # negative lower bound
            (300.0, 0.0),  # non-positive upper bound
        ],
    )
    def test_definitionally_invalid_ranges_are_rejected(self, tmin_k, tmax_k):
        assert validity_range_is_definitionally_invalid(tmin_k, tmax_k) is True
        assert fitting_interval_is_definitionally_invalid(tmin_k, tmax_k) is True

    def test_single_temperature_validity_range_is_accepted(self):
        """``tmin == tmax`` is a datum reported at one temperature.

        A rate constant measured at 298 K has a one-point validity range. The
        upload schema (``tmin_k <= tmax_k``) and the database
        (``ck_*_tmin_le_tmax``) both already permit it; before the split the
        read tier was the sole dissenter and would have labelled such a record
        ``hard_failed``.
        """
        assert validity_range_is_definitionally_invalid(298.15, 298.15) is False

    def test_zero_width_fitting_interval_is_rejected(self):
        """The same equality is degenerate for a polynomial piece.

        A NASA segment spanning ``[T, T]`` covers no temperatures and cannot be
        evaluated as a piece, which is precisely why the two predicates differ.
        """
        assert fitting_interval_is_definitionally_invalid(500.0, 500.0) is True

    @pytest.mark.parametrize(
        "tmin_k, tmax_k",
        [
            (300.0, 2000.0),  # ordinary combustion range
            (300.0, 15_000.0),  # shock tube / detonation
            (300.0, 25_000.0),  # above the graded NASA-Glenn cap
            (1000.0, 1.0e6),  # plasma
        ],
    )
    def test_hot_but_ordered_ranges_are_accepted(self, tmin_k, tmax_k):
        """An ordered, positive range is not wrong merely because it is hot.

        The upper bound is an expectation and lives in the graded rubric; it
        must not appear in the hard-fail predicate at any magnitude.
        """
        assert validity_range_is_definitionally_invalid(tmin_k, tmax_k) is False
        assert fitting_interval_is_definitionally_invalid(tmin_k, tmax_k) is False


# ---------------------------------------------------------------------------
# 9. The check map's own contract
# ---------------------------------------------------------------------------


class TestCheckMapShape:
    """``EvidenceEvaluation.checks`` replaced four parallel name lists.

    The arrays put the truth value in the container name, so a reader had to
    negate a name against its bucket — ``missing_checks:
    ["irc_evidence_present"]`` means *there is no IRC evidence*. The map puts
    the outcome in the value instead. These tests pin what that shape
    promises, over and above the outcomes the rest of this file already
    checks.
    """

    def test_key_order_is_the_rubrics_declared_check_order(self, db_session):
        """Not arbitrary: two records of one rubric line up check for check.

        The map is built by walking ``rubric.checks`` in order, so a diff
        between two evaluations reads down the page instead of requiring a
        sort. Consumers are told they may rely on this, so it needs a test.
        """
        calc = _make_minimal_opt_calc(db_session)
        result = evaluate_computed_calculation(db_session, calc.id)

        declared = [spec.name for spec in COMPUTED_CALCULATION.checks]
        position = {name: index for index, name in enumerate(declared)}
        keys = list(result.checks)
        assert keys == sorted(keys, key=position.__getitem__)

    def test_two_evaluations_of_one_record_serialise_identically(
        self, db_session
    ):
        """Same record, same bytes — including the order of the keys.

        Dict equality would pass even if the order flipped between calls, so
        this compares the serialised JSON, which is what a caller diffs.
        """
        calc = _make_minimal_opt_calc(db_session)
        first = evaluate_computed_calculation(db_session, calc.id)
        second = evaluate_computed_calculation(db_session, calc.id)

        assert json.dumps(
            build_trust_fragment(first).evidence["checks"]
        ) == json.dumps(build_trust_fragment(second).evidence["checks"])

    def test_every_name_appears_once_with_a_legal_outcome(self, db_session):
        """No check is duplicated, invented, or given a fifth state.

        A dict cannot hold a duplicate key, so the real content here is that
        every key is a check the rubric declares and every value is one of
        the four ``EvidenceOutcome`` members.
        """
        calc = _make_minimal_opt_calc(db_session)
        result = evaluate_computed_calculation(db_session, calc.id)

        declared = {spec.name for spec in COMPUTED_CALCULATION.checks}
        assert set(result.checks) <= declared
        assert set(result.checks.values()) <= set(EvidenceOutcome)

    def test_not_applicable_is_named_and_still_outside_the_denominator(
        self, db_session
    ):
        """The four states are not a boolean, and the count proves it.

        A scalar-only thermo record carries no NASA polynomial, so
        ``nasa_coefficients_present`` cannot be asked. The check must be
        *named* as ``not_applicable`` — a reader can see it exists — while
        staying outside ``possible_count``, which is what stops an
        unanswerable question from scoring as a failure. Asserting only the
        label would pass even if the check had been folded into the
        denominator, so the counts are asserted too.
        """
        thermo = _make_thermo(db_session, scalar=True, nasa=False, points=False)
        result = evaluate_computed_thermo(db_session, thermo.id)

        assert (
            result.checks["nasa_coefficients_present"]
            is EvidenceOutcome.not_applicable
        )
        outcomes = list(result.checks.values())
        n_na = outcomes.count(EvidenceOutcome.not_applicable)
        assert n_na > 0
        assert result.possible_count == (
            outcomes.count(EvidenceOutcome.passed)
            + outcomes.count(EvidenceOutcome.missing)
        )
        # …and the not-applicable checks are genuinely outside it.
        assert (
            result.possible_count
            + n_na
            + outcomes.count(EvidenceOutcome.warning)
            == len(result.checks)
        )

    def test_the_map_survives_json_serialisation_in_order(self, db_session):
        """What the reader receives is the map, in rubric order, as strings."""
        calc = _make_minimal_opt_calc(db_session)
        result = evaluate_computed_calculation(db_session, calc.id)

        serialised = json.loads(
            json.dumps(build_trust_fragment(result).evidence)
        )["checks"]
        assert list(serialised) == list(result.checks)
        assert serialised == {
            name: outcome.value for name, outcome in result.checks.items()
        }
