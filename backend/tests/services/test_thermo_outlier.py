"""Outlier comparison of a computed formation enthalpy with the other calculation-backed values of its species entry."""

from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import select

from app.db.models.common import (
    CalculationType,
    EnergyCorrectionApplicationRole,
    EnergyCorrectionSchemeKind,
    EnthalpyReferenceKind,
    PnoTruncation,
    RecordReviewStatus,
    ScientificCheckOutcome,
    ScientificOriginKind,
    SubmissionRecordType,
    ThermoCalculationRole,
    ThermoTargetKind,
)
from app.db.models.energy_correction import EnergyCorrectionScheme
from app.db.models.level_of_theory import LevelOfTheory
from app.db.models.thermo import Thermo
from app.services import method_groups
from app.services.consistency import outlier_groups, thermo_outlier
from app.services.consistency.record_checks import outcome_of_result
from app.services.method_groups import LevelFacts
from tests.services.scientific_read._factories import (
    attach_thermo_source_calculation,
    make_applied_energy_correction,
    make_calculation,
    make_energy_correction_scheme,
    make_lot,
    make_species,
    make_species_entry,
    make_thermo_scalar,
    set_review,
)

O = ScientificCheckOutcome  # noqa: E741
CC = method_groups.CC_BENCHMARK
G4 = method_groups.COMPOSITE
CCS = method_groups.CC_STANDARD
QB3 = method_groups.COMPOSITE_UNVALIDATED
BAC = method_groups.DFT_BAC
DFT = method_groups.DFT
MRCI = method_groups.MULTIREFERENCE
CORRELATED = method_groups.CORRELATED_WAVEFUNCTION
SEMI = method_groups.SEMIEMPIRICAL
UNCLASSIFIED = method_groups.UNCLASSIFIED


def _lot(session, method, basis=None, pno: PnoTruncation | None = None) -> LevelOfTheory:
    if pno is None:
        return make_lot(session, method=method, basis=basis)
    lot_hash = hashlib.sha256(f"{method}|{basis or ''}|{pno.value}".encode()).hexdigest()
    found = session.scalar(select(LevelOfTheory).where(LevelOfTheory.lot_hash == lot_hash))
    if found is not None:
        return found
    lot = LevelOfTheory(method=method, basis=basis, pno_truncation=pno, lot_hash=lot_hash)
    session.add(lot)
    session.flush()
    return lot


def _record(
    session,
    entry,
    lot,
    h298,
    *,
    bond=False,
    atom=False,
    origin=ScientificOriginKind.computed,
    reference=EnthalpyReferenceKind.formation_298k,
    target=ThermoTargetKind.equilibrium_ensemble,
    calculation_backed=True,
    group=None,
) -> Thermo:
    thermo = make_thermo_scalar(
        session,
        species_entry=entry,
        h298_kj_mol=h298,
        scientific_origin=origin,
        thermodynamic_target_kind=None if group is not None else target,
        backed=False,
    )
    thermo.enthalpy_reference_kind = reference
    if group is not None:
        thermo.thermodynamic_target_kind = ThermoTargetKind.single_conformer
        thermo.target_conformer_group_id = group.id
    session.flush()
    if calculation_backed:
        calc = make_calculation(session, type=CalculationType.sp, species_entry_id=entry.id, lot_id=lot.id)
        attach_thermo_source_calculation(session, thermo=thermo, calculation=calc, role=ThermoCalculationRole.sp)
        if bond:
            scheme = make_energy_correction_scheme(
                session, name=f"bac-{thermo.id}", kind=EnergyCorrectionSchemeKind.bac_petersson
            )
            make_applied_energy_correction(
                session,
                target_species_entry=entry,
                scheme=scheme,
                application_role=EnergyCorrectionApplicationRole.bac_total,
                source_calculation=calc,
            )
        if atom:
            scheme = make_energy_correction_scheme(
                session, name=f"aec-{thermo.id}", kind=EnergyCorrectionSchemeKind.atom_energy
            )
            make_applied_energy_correction(
                session,
                target_species_entry=entry,
                scheme=scheme,
                application_role=EnergyCorrectionApplicationRole.aec_total,
                source_calculation=calc,
            )
    session.flush()
    return thermo


def _entry(session):
    return make_species_entry(session, make_species(session))


def _run(session, thermo):
    session.expire_all()
    result = thermo_outlier.compare_thermo_outlier(session.get(Thermo, thermo.id))
    return result, thermo_outlier.assemble(f.message for f in result.findings)


def _outcome(session, thermo):
    result, payload = _run(session, thermo)
    return outcome_of_result(result), payload


# -- the classifier ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("facts", "bond", "group"),
    [
        (LevelFacts("W1U"), False, CC),
        (LevelFacts("W4"), False, CC),
        (LevelFacts("HEAT-345(Q)"), False, CC),
        (LevelFacts("ANL1"), False, CC),
        (LevelFacts("ANL0"), False, CC),
        (LevelFacts("CCSD(T)-F12", "cc-pVTZ-F12"), False, CC),
        (LevelFacts("CCSD(T)-F12b", "cc-pVQZ-F12"), False, CC),
        (LevelFacts("CCSD(T)-F12", "cc-pVDZ-F12"), False, CCS),
        (LevelFacts("CCSD(T)-F12", None), False, CCS),
        (LevelFacts("CCSD(T)-F12", "aug-cc-pVTZ"), False, CCS),
        (LevelFacts("CCSD(T)-F12", "cc-pVTZ"), False, CCS),
        (LevelFacts("CCSD(T)-F12b", "jun-cc-pVTZ"), False, CCS),
        (LevelFacts("CCSD(T)-F12a", "cc-pV5Z-F12"), False, CC),
        (LevelFacts("DLPNO-CCSD(T)", "def2-TZVP", "tight"), False, CC),
        (LevelFacts("DLPNO-CCSD(T)", "cc-pVTZ", "tight"), False, CC),
        (LevelFacts("DLPNO-CCSD(T)", "cc-pVTZ-F12", "tight"), False, CC),
        (LevelFacts("DLPNO-CCSD(T)", "aug-cc-pVQZ", "tight"), False, CC),
        (LevelFacts("DLPNO-CCSD(T)", "def2-SVP", "tight"), False, CCS),
        (LevelFacts("DLPNO-CCSD(T)", "cc-pVDZ", "tight"), False, CCS),
        (LevelFacts("DLPNO-CCSD(T)", "cc-pVDZ-F12", "tight"), False, CCS),
        (LevelFacts("DLPNO-CCSD(T)", None, "tight"), False, CCS),
        (LevelFacts("W1-F12"), False, CC),
        (LevelFacts("W2-F12"), False, CC),
        (LevelFacts("W3.2"), False, CC),
        (LevelFacts("W4lite"), False, CC),
        (LevelFacts("HEAT-456QP"), False, CC),
        (LevelFacts("HEAT-345(Q)"), False, CC),
        (LevelFacts("DLPNO-CCSD(T)", "def2-QZVPP", "tight"), False, CC),
        (LevelFacts("DLPNO-CCSD(T)", "def2-QZVPP", "normal"), False, CCS),
        (LevelFacts("DLPNO-CCSD(T)", "def2-QZVPP", "loose"), False, CCS),
        (LevelFacts("DLPNO-CCSD(T)", "def2-QZVPP", None), False, CCS),
        (LevelFacts("CCSD(T)", "cbs", None, "extrapolation", ("CCSD(T)", "CCSD(T)")), False, CC),
        (LevelFacts("CCSD(T)", "cbs", None, "extrapolation", ("CCSD(T)", "MP2")), False, UNCLASSIFIED),
        (LevelFacts("CCSD(T)", "cc-pVTZ"), False, CCS),
        (LevelFacts("G4"), False, G4),
        (LevelFacts("G3"), False, G4),
        (LevelFacts("CBS-APNO"), False, G4),
        (LevelFacts("CBS-QB3"), False, QB3),
        (LevelFacts("CBS-QB3"), True, QB3),
        (LevelFacts("G2"), False, QB3),
        (LevelFacts("B3LYP", "6-31G(d)"), True, BAC),
        (LevelFacts("B3LYP", "6-31G(d)"), False, DFT),
        (LevelFacts("wB97X-D3", "def2-TZVP"), False, DFT),
        (LevelFacts("MP2", "cc-pVTZ"), False, CORRELATED),
        (LevelFacts("MP2", "cc-pVTZ"), True, BAC),
        (LevelFacts("MP4", "cc-pVTZ"), True, BAC),
        (LevelFacts("CCSD", "cc-pVTZ"), False, CORRELATED),
        (LevelFacts("QCISD(T)", "cc-pVTZ"), False, CCS),
        (LevelFacts("BD(T)", "cc-pVTZ"), False, CCS),
        (LevelFacts("FCI", "cc-pVTZ"), False, CCS),
        (LevelFacts("CCSDT(Q)", "cc-pVTZ"), False, CCS),
        (LevelFacts("MRCI+Q", "cc-pVTZ"), False, MRCI),
        (LevelFacts("MRCI", "cc-pVTZ"), False, MRCI),
        (LevelFacts("CASPT2", "cc-pVTZ"), False, MRCI),
        (LevelFacts("NEVPT2", "def2-TZVP"), False, MRCI),
        (LevelFacts("RS2", "cc-pVTZ"), False, MRCI),
        (LevelFacts("CASSCF", "cc-pVTZ"), False, SEMI),
        (LevelFacts("MCSCF", "cc-pVTZ"), False, SEMI),
        (LevelFacts("RASSCF", "cc-pVTZ"), False, SEMI),
        (LevelFacts("xtb"), False, SEMI),
        (LevelFacts("GFN2-xTB"), False, SEMI),
        (LevelFacts("PM6"), False, SEMI),
        (LevelFacts("UFF"), False, SEMI),
        (LevelFacts("HF", "cc-pVTZ"), False, SEMI),
        (LevelFacts("ROHF", "cc-pVTZ"), False, SEMI),
        (LevelFacts("some-new-method"), False, UNCLASSIFIED),
        (None, False, UNCLASSIFIED),
    ],
)
def test_classifier_assigns_groups(facts, bond, group):
    assert method_groups.classify_level(facts, bond_correction=bond) == group


def test_the_table_is_the_decided_one():
    assert outlier_groups.TOLERANCE_KJ_MOL == {
        CC: 4.0,
        CCS: 8.0,
        G4: 8.0,
        QB3: 13.0,
        BAC: 20.0,
        DFT: 25.0,
        MRCI: 8.0,
        CORRELATED: 25.0,
        SEMI: 25.0,
        UNCLASSIFIED: 25.0,
    }


def test_a_pair_takes_the_widest_tolerance_of_its_groups():
    assert outlier_groups.pair_tolerance([CC, CC]) == 4.0
    assert outlier_groups.pair_tolerance([CC, G4]) == 8.0
    assert outlier_groups.pair_tolerance([CC, CCS]) == 8.0
    assert outlier_groups.pair_tolerance([G4, QB3, CC]) == 13.0
    assert outlier_groups.pair_tolerance([BAC, CC]) == 20.0
    assert outlier_groups.pair_tolerance([DFT, CC]) == 25.0
    assert outlier_groups.pair_tolerance([UNCLASSIFIED, CC]) == 25.0
    assert outlier_groups.pair_tolerance([MRCI, CC]) == 8.0
    assert outlier_groups.pair_tolerance([MRCI, DFT]) == 25.0
    assert outlier_groups.pair_tolerance([SEMI, CC]) == 25.0


# -- boundaries -------------------------------------------------------------------------------------------------

_GROUPS = [
    (CC, 4.0, {"method": "W1U"}, {}),
    (G4, 8.0, {"method": "G4"}, {}),
    (CCS, 8.0, {"method": "CCSD(T)", "basis": "cc-pVTZ"}, {}),
    (QB3, 13.0, {"method": "CBS-QB3"}, {}),
    (BAC, 20.0, {"method": "B3LYP", "basis": "6-31G(d)"}, {"bond": True}),
    (DFT, 25.0, {"method": "wB97XD", "basis": "def2-TZVP"}, {}),
    (MRCI, 8.0, {"method": "MRCI+Q", "basis": "cc-pVTZ"}, {}),
    (SEMI, 25.0, {"method": "GFN2-xTB"}, {}),
]


@pytest.mark.parametrize(("group", "tolerance", "lot_args", "extra"), _GROUPS, ids=[g[0] for g in _GROUPS])
def test_a_difference_over_the_tolerance_is_a_finding(db_session, group, tolerance, lot_args, extra):
    lot = _lot(db_session, **lot_args)
    entry = _entry(db_session)
    _record(db_session, entry, lot, -100.0, **extra)
    over = _record(db_session, entry, lot, -100.0 + tolerance + 0.01, **extra)
    outcome, payload = _outcome(db_session, over)
    assert outcome == (O.finding, "h298_differs_from_other_calculations")
    assert payload["within_tolerance"] is False
    assert payload["tolerance_kj_mol"] == tolerance
    assert payload["difference_kj_mol"] == pytest.approx(tolerance + 0.01)


@pytest.mark.parametrize(("group", "tolerance", "lot_args", "extra"), _GROUPS, ids=[g[0] for g in _GROUPS])
def test_a_difference_under_the_tolerance_passes_and_is_still_reported(db_session, group, tolerance, lot_args, extra):
    lot = _lot(db_session, **lot_args)
    entry = _entry(db_session)
    _record(db_session, entry, lot, -100.0, **extra)
    under = _record(db_session, entry, lot, -100.0 + tolerance - 0.01, **extra)
    outcome, payload = _outcome(db_session, under)
    assert outcome == (O.passed, "h298_within_tolerance_of_other_calculations")
    assert payload["difference_kj_mol"] == pytest.approx(tolerance - 0.01)


def test_an_mrci_pair_ten_kj_apart_is_a_finding_and_names_the_rubric_version(db_session):
    entry = _entry(db_session)
    lot = _lot(db_session, "MRCI+Q", "cc-pVTZ")
    _record(db_session, entry, lot, -100.0)
    new = _record(db_session, entry, lot, -90.0)
    result, payload = _run(db_session, new)
    assert payload["group"] == MRCI and payload["tolerance_kj_mol"] == 8.0
    assert payload["within_tolerance"] is False
    assert (result.rubric.name, result.rubric.version) == ("thermo_outlier_comparison", 2)


def test_an_xtb_pair_ten_kj_apart_is_within_its_tolerance(db_session):
    entry = _entry(db_session)
    lot = _lot(db_session, "GFN2-xTB")
    _record(db_session, entry, lot, -100.0)
    new = _record(db_session, entry, lot, -90.0)
    outcome, payload = _outcome(db_session, new)
    assert outcome[0] is O.passed
    assert payload["group"] == SEMI and payload["tolerance_kj_mol"] == 25.0


def test_a_pair_of_different_groups_uses_the_wider_tolerance(db_session):
    entry = _entry(db_session)
    _record(db_session, entry, _lot(db_session, "W1U"), -100.0)
    new = _record(db_session, entry, _lot(db_session, "wB97XD", "def2-TZVP"), -100.0 + 24.0)
    outcome, payload = _outcome(db_session, new)
    assert outcome[0] is O.passed
    assert payload["tolerance_kj_mol"] == 25.0
    assert payload["group"] == DFT
    assert [p["group"] for p in payload["peers"]] == [CC]


def test_unclassified_method_uses_widest_tolerance_and_is_named(db_session):
    entry = _entry(db_session)
    _record(db_session, entry, _lot(db_session, "W1U"), -100.0)
    new = _record(db_session, entry, _lot(db_session, "some-new-method"), -100.0 + 26.0)
    outcome, payload = _outcome(db_session, new)
    assert outcome == (O.finding, "h298_differs_from_other_calculations")
    assert payload["group"] == "unclassified"
    assert payload["tolerance_kj_mol"] == 25.0


def test_a_record_with_no_energy_level_is_unclassified(db_session):
    entry = _entry(db_session)
    _record(db_session, entry, _lot(db_session, "W1U"), -100.0)
    thermo = make_thermo_scalar(db_session, species_entry=entry, h298_kj_mol=-70.0)
    calc = make_calculation(db_session, type=CalculationType.sp, species_entry_id=entry.id)
    attach_thermo_source_calculation(db_session, thermo=thermo, calculation=calc)
    _, payload = _outcome(db_session, thermo)
    assert payload["group"] == "unclassified"
    assert payload["tolerance_kj_mol"] == 25.0


# -- the reference value ----------------------------------------------------------------------------------------


def test_median_of_several(db_session):
    entry = _entry(db_session)
    lot = _lot(db_session, "G4")
    for value in (0.0, 0.0, 100.0):
        _record(db_session, entry, lot, value)
    new = _record(db_session, entry, lot, 5.0)
    outcome, payload = _outcome(db_session, new)
    assert outcome == (O.passed, "h298_within_tolerance_of_other_calculations")
    assert payload["reference_kj_mol"] == 0.0
    assert payload["reference_rule"] == "median"
    # A mean would be 25 and would have flagged the value.
    assert abs(5.0 - 100.0 / 3) > 8.0


def test_median_of_an_even_count_is_the_mean_of_the_middle_two(db_session):
    entry = _entry(db_session)
    lot = _lot(db_session, "G4")
    for value in (0.0, 4.0, 100.0, 200.0):
        _record(db_session, entry, lot, value)
    new = _record(db_session, entry, lot, 52.0)
    _, payload = _outcome(db_session, new)
    assert payload["reference_kj_mol"] == 52.0


def test_single_other_value_is_the_reference(db_session):
    entry = _entry(db_session)
    lot = _lot(db_session, "G4")
    _record(db_session, entry, lot, -50.0)
    new = _record(db_session, entry, lot, -45.0)
    outcome, payload = _outcome(db_session, new)
    assert outcome[0] is O.passed
    assert payload["reference_kj_mol"] == -50.0
    assert payload["reference_rule"] == "single_other_value"
    assert payload["difference_kj_mol"] == pytest.approx(5.0)
    assert len(payload["peers"]) == 1


def test_no_others_is_not_judged_with_reason(db_session):
    entry = _entry(db_session)
    only = _record(db_session, entry, _lot(db_session, "G4"), -50.0)
    outcome, payload = _outcome(db_session, only)
    assert outcome == (O.not_judged, "no_other_calculation_backed_h298")
    assert payload["reason"] == "no_other_calculation_backed_h298"
    assert payload["skipped"] == []


def test_a_record_of_another_species_entry_is_not_a_peer(db_session):
    lot = _lot(db_session, "G4")
    _record(db_session, _entry(db_session), lot, -50.0)
    new = _record(db_session, _entry(db_session), lot, 500.0)
    outcome, _ = _outcome(db_session, new)
    assert outcome == (O.not_judged, "no_other_calculation_backed_h298")


# -- who is compared --------------------------------------------------------------------------------------------


def test_a_peer_with_no_enthalpy_reference_is_skipped_and_listed(db_session):
    entry = _entry(db_session)
    lot = _lot(db_session, "G4")
    unreferenced = _record(db_session, entry, lot, 400.0, reference=None)
    good = _record(db_session, entry, lot, -50.0)
    new = _record(db_session, entry, lot, -48.0)
    outcome, payload = _outcome(db_session, new)
    assert outcome[0] is O.passed
    assert payload["reference_kj_mol"] == -50.0
    assert [p["ref"] for p in payload["peers"]] == [good.public_ref]
    assert payload["skipped"] == [{"ref": unreferenced.public_ref, "reason": "enthalpy_reference_not_stated"}]


def test_a_record_with_no_enthalpy_reference_is_not_judged(db_session):
    entry = _entry(db_session)
    lot = _lot(db_session, "G4")
    _record(db_session, entry, lot, -50.0)
    new = _record(db_session, entry, lot, 400.0, reference=None)
    outcome, payload = _outcome(db_session, new)
    assert outcome == (O.not_judged, "enthalpy_reference_not_stated_not_judged")
    assert payload["reason"] == "enthalpy_reference_not_stated_not_judged"


def test_a_peer_that_is_not_calculation_backed_is_skipped(db_session):
    entry = _entry(db_session)
    lot = _lot(db_session, "G4")
    no_calculation = _record(db_session, entry, lot, 400.0, calculation_backed=False)
    experimental = _record(db_session, entry, lot, 400.0, origin=ScientificOriginKind.experimental)
    estimated = _record(db_session, entry, lot, 400.0, origin=ScientificOriginKind.estimated)
    new = _record(db_session, entry, lot, -48.0)
    outcome, payload = _outcome(db_session, new)
    assert outcome == (O.not_judged, "no_other_calculation_backed_h298")
    assert {s["ref"]: s["reason"] for s in payload["skipped"]} == {
        no_calculation.public_ref: "not_calculation_backed",
        experimental.public_ref: "not_calculation_backed",
        estimated.public_ref: "not_calculation_backed",
    }


@pytest.mark.parametrize("origin", [ScientificOriginKind.experimental, ScientificOriginKind.estimated])
def test_a_record_that_is_not_computed_is_not_judged(db_session, origin):
    entry = _entry(db_session)
    lot = _lot(db_session, "G4")
    _record(db_session, entry, lot, -50.0)
    new = _record(db_session, entry, lot, 400.0, origin=origin)
    assert _outcome(db_session, new)[0] == (O.not_judged, "record_not_calculation_backed_not_judged")


def test_a_record_with_no_enthalpy_is_not_judged(db_session):
    entry = _entry(db_session)
    lot = _lot(db_session, "G4")
    _record(db_session, entry, lot, -50.0)
    new = _record(db_session, entry, lot, -50.0)
    new.h298_kj_mol = None
    db_session.flush()
    assert _outcome(db_session, new)[0] == (O.not_judged, "record_without_h298_not_judged")


def test_a_peer_with_another_target_is_skipped(db_session):
    from tests.services.scientific_read._factories import make_conformer_group

    entry = _entry(db_session)
    lot = _lot(db_session, "G4")
    ensemble = _record(db_session, entry, lot, -50.0)
    single = _record(db_session, entry, lot, 400.0, group=make_conformer_group(db_session, entry))
    unstated = _record(db_session, entry, lot, 400.0, target=None)
    db_session.flush()
    new = _record(db_session, entry, lot, -48.0)
    outcome, payload = _outcome(db_session, new)
    assert outcome[0] is O.passed
    assert [p["ref"] for p in payload["peers"]] == [ensemble.public_ref]
    assert {s["ref"]: s["reason"] for s in payload["skipped"]} == {
        single.public_ref: "thermodynamic_target_differs",
        unstated.public_ref: "thermodynamic_target_not_stated",
    }


def test_a_record_with_no_target_is_not_judged(db_session):
    entry = _entry(db_session)
    lot = _lot(db_session, "G4")
    _record(db_session, entry, lot, -50.0)
    new = _record(db_session, entry, lot, 400.0, target=None)
    assert _outcome(db_session, new)[0] == (O.not_judged, "thermodynamic_target_not_stated_not_judged")


def test_a_rejected_peer_is_skipped(db_session):
    entry = _entry(db_session)
    lot = _lot(db_session, "G4")
    rejected = _record(db_session, entry, lot, 400.0)
    set_review(
        db_session, record_type=SubmissionRecordType.thermo, record_id=rejected.id, status=RecordReviewStatus.rejected
    )
    new = _record(db_session, entry, lot, -48.0)
    outcome, payload = _outcome(db_session, new)
    assert outcome == (O.not_judged, "no_other_calculation_backed_h298")
    assert payload["skipped"] == [{"ref": rejected.public_ref, "reason": "rejected"}]


# -- corrections ------------------------------------------------------------------------------------------------


def test_correction_scheme_reported_and_attributed_per_record(db_session):
    entry = _entry(db_session)
    dft = _lot(db_session, "B3LYP", "6-31G(d)")
    corrected = _record(db_session, entry, dft, -100.0, bond=True, atom=True)
    plain = _record(db_session, entry, dft, -90.0)
    plain_result, plain_payload = _outcome(db_session, plain)
    corrected_result, corrected_payload = _outcome(db_session, corrected)

    # Only the record that cites a bond correction through its own source calculation is a BAC record.
    assert corrected_payload["group"] == BAC
    assert plain_payload["group"] == DFT
    assert plain_payload["tolerance_kj_mol"] == 25.0
    assert corrected_payload["tolerance_kj_mol"] == 25.0, "the peer without a correction widens the pair"

    refs = {
        name: db_session.scalar(select(EnergyCorrectionScheme.public_ref).where(EnergyCorrectionScheme.name == name))
        for name in (f"aec-{corrected.id}", f"bac-{corrected.id}")
    }
    assert all(refs.values())
    attributed = [
        {"kind": "atom_energy", "role": "atom", "scheme": refs[f"aec-{corrected.id}"]},
        {"kind": "bac_petersson", "role": "bond", "scheme": refs[f"bac-{corrected.id}"]},
    ]
    assert corrected_payload["record"]["corrections"] == attributed
    assert plain_payload["record"]["corrections"] == []
    assert plain_payload["peers"][0]["ref"] == corrected.public_ref
    assert plain_payload["peers"][0]["corrections"] == attributed


def test_a_correction_is_attributed_through_its_scheme_level_too(db_session):
    entry = _entry(db_session)
    dft = _lot(db_session, "B3LYP", "6-31G(d)")
    thermo = _record(db_session, entry, dft, -100.0)
    scheme = make_energy_correction_scheme(
        db_session, name="by-level", kind=EnergyCorrectionSchemeKind.bac_melius, lot=dft
    )
    make_applied_energy_correction(
        db_session,
        target_species_entry=entry,
        scheme=scheme,
        application_role=EnergyCorrectionApplicationRole.bac_total,
    )
    _, payload = _outcome(db_session, thermo)
    assert payload["group"] == BAC


def test_a_correction_that_names_no_calculation_or_level_of_this_record_is_not_attributed(db_session):
    entry = _entry(db_session)
    dft = _lot(db_session, "B3LYP", "6-31G(d)")
    thermo = _record(db_session, entry, dft, -100.0)
    scheme = make_energy_correction_scheme(db_session, name="orphan", kind=EnergyCorrectionSchemeKind.bac_petersson)
    make_applied_energy_correction(
        db_session,
        target_species_entry=entry,
        scheme=scheme,
        application_role=EnergyCorrectionApplicationRole.bac_total,
    )
    _, payload = _outcome(db_session, thermo)
    assert payload["group"] == DFT


# -- what is stored ---------------------------------------------------------------------------------------------


_DEPOSITOR_TEXT = "DEPOSITOR_SECRET_TEXT"


def test_the_stored_payload_holds_no_depositor_text(db_session):
    entry = _entry(db_session)
    lot = _lot(db_session, f"{_DEPOSITOR_TEXT}-method", _DEPOSITOR_TEXT)
    scheme = make_energy_correction_scheme(
        db_session, name=_DEPOSITOR_TEXT, kind=EnergyCorrectionSchemeKind.bac_petersson, note=_DEPOSITOR_TEXT
    )
    first = _record(db_session, entry, lot, -100.0)
    first.note = _DEPOSITOR_TEXT
    make_applied_energy_correction(
        db_session,
        target_species_entry=entry,
        scheme=scheme,
        application_role=EnergyCorrectionApplicationRole.bac_total,
        source_calculation=first.source_calculations[0].calculation,
        note=_DEPOSITOR_TEXT,
    )
    second = _record(db_session, entry, lot, -10.0)
    db_session.expire_all()
    result = thermo_outlier.compare_thermo_outlier(db_session.get(Thermo, second.id))
    assert result.findings
    assert all(_DEPOSITOR_TEXT not in f.message for f in result.findings)
    assert all(_DEPOSITOR_TEXT not in key for f in result.findings for key in f.evidence_keys)


def test_a_new_peer_changes_the_digest_and_unchanged_inputs_do_not(db_session):
    entry = _entry(db_session)
    lot = _lot(db_session, "G4")
    _record(db_session, entry, lot, -50.0)
    new = _record(db_session, entry, lot, -48.0)
    first, _ = _run(db_session, new)
    again, _ = _run(db_session, new)
    assert first.digest.context_hash == again.digest.context_hash
    _record(db_session, entry, lot, -52.0)
    changed, _ = _run(db_session, new)
    assert changed.digest.context_hash != first.digest.context_hash
