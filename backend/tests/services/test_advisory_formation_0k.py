"""Formation enthalpy at 0 K against 298 K, against hand formulas only.

The relation under test is dfH(298) = dfH(0) + [H(298) - H(0)]_species - sum_e nu_e [H(298) - H(0)]_e.
Expected numbers are written out here from SI constants and the cited tables, never read from the production evaluator.

Cited values:

* ATcT ver. 1.228 (Ruscic and Bross), kJ/mol: CH4(g) dfH(0 K) = -66.531, dfH(298.15 K) = -74.500;
  H2O(g) dfH(0 K) = -238.895, dfH(298.15 K) = -241.798.
* Observed fundamentals (cm^-1), NIST CCCBDB: CH4 2917, 1534 x2, 3019 x3, 1306 x3; H2O 3657, 1595, 3756.
* Element increments H(298.15) - H(0), CODATA Key Values for Thermodynamics (Cox, Wagman and Medvedev 1989), kJ/mol:
  H2(g) 8.468, C(graphite) 1.050, O2(g) 8.680, N2(g) 8.670, F2(g) 8.825, Cl2(g) 9.181, Br2(l) 24.52, I2(cr) 13.196,
  S(rhombic) 4.412, Si(cr) 3.217, P(white) 5.360, noble gases 6.197.
"""

from __future__ import annotations

from math import exp

import pytest
from sqlalchemy import event

from app.chemistry import element_reference_enthalpy as elements
from app.db.models.common import (
    CalculationType,
    PhaseKind,
    RigidRotorKind,
    StatmechCalculationRole,
    StatmechTreatmentKind,
    SubmissionRecordType,
    TorsionTreatmentKind,
)
from app.services.consistency import formation_0k
from app.services.consistency.record_checks import RECORD_CHECKS, outcome_of_result, run_record_checks
from tests.services.scientific_read._factories import (
    attach_freq_result,
    attach_statmech_electronic_level,
    attach_statmech_source_calculation,
    attach_statmech_torsion,
    make_calculation,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
)
from tests.services.scientific_read._factories import bare as bare_factory

make_statmech = bare_factory(make_statmech)
make_thermo_scalar = bare_factory(make_thermo_scalar)

R = 8.314462618e-3  # kJ/mol/K
C2 = 1.438776877  # hc/k, cm K
T = 298.15

CH4_MODES = [2917.0, 1534.0, 1534.0, 3019.0, 3019.0, 3019.0, 1306.0, 1306.0, 1306.0]
H2O_MODES = [3657.0, 1595.0, 3756.0]

# CODATA increments used by the hand formulas below.
H2_INC, C_INC, O2_INC = 8.468, 1.050, 8.680


def vib_term(modes, scale=1.0, zpe=False):
    """Sum of N_A h nu / (exp(x) - 1) over the modes, x = hc nu / kT; ``zpe`` adds the 1/2 h nu each."""
    total = 0.0
    for nu in modes:
        x = C2 * nu * scale / T
        total += R * T * x / (exp(x) - 1.0) + (0.5 * R * T * x if zpe else 0.0)
    return total


def increment(shape, modes, scale=1.0):
    rotation = {"atom": 0.0, "linear": 1.0, "nonlinear": 1.5}[shape]
    return (2.5 + rotation) * R * T + vib_term(modes, scale)


CH4_INCREMENT = increment("nonlinear", CH4_MODES)
CH4_ELEMENTS = C_INC + 2 * H2_INC
H2O_ELEMENTS = H2_INC + 0.5 * O2_INC
CH4_PREDICTED = -66.531 + CH4_INCREMENT - CH4_ELEMENTS


def build(session, *, smiles="C", h298=-74.500, h0=-66.531, modes=tuple(CH4_MODES), rotor=RigidRotorKind.spherical_top,
          is_linear=False, treatment=StatmechTreatmentKind.rrho, phase=PhaseKind.gas, reference="formation_298k",
          cite=True, freq_calcs=1, scale=None, levels=(), torsion=None, torsion_invalidated=None, other_entry=False):
    entry = make_species_entry(session, make_species(session, smiles=smiles))
    thermo = make_thermo_scalar(session, species_entry=entry, h298_kj_mol=h298)
    thermo.enthalpy_formation_0k_kj_mol = h0
    thermo.phase = phase
    thermo.enthalpy_reference_kind = reference
    if cite:
        subject = make_species_entry(session, make_species(session, smiles="[Ne]")) if other_entry else entry
        statmech = make_statmech(session, species_entry=subject, is_linear=is_linear, statmech_treatment=treatment,
                                 frequency_scale_factor_id=scale)
        statmech.rigid_rotor_kind = rotor
        for index, (energy, degeneracy) in enumerate(levels, start=1):
            attach_statmech_electronic_level(session, statmech=statmech, level_index=index, energy_cm1=energy,
                                             degeneracy=degeneracy)
        if torsion is not None:
            attach_statmech_torsion(session, statmech=statmech, treatment_kind=torsion,
                                    invalidated_reason=torsion_invalidated)
        for _ in range(freq_calcs):
            calculation = make_calculation(session, type=CalculationType.freq, species_entry_id=subject.id)
            attach_freq_result(session, calculation=calculation, frequencies_cm1=list(modes))
            attach_statmech_source_calculation(session, statmech=statmech, calculation=calculation,
                                               role=StatmechCalculationRole.freq)
        thermo.statmech_id = statmech.id
    session.flush()
    session.expire_all()
    return thermo


def run(session, thermo):
    with session.no_autoflush:
        return formation_0k.compare_formation_0k(thermo)


def one(result):
    """The summary of the run with its element rows assembled beside it."""
    assert result.runner == formation_0k.RUNNER
    assert all(f.severity.value == "info" and f.category.value == "consistency" for f in result.findings)
    assert all(len(f.message) <= 1000 for f in result.findings)
    return formation_0k.assemble(f.message for f in result.findings)


def skipped(payload, reason, detail=None):
    assert payload["reason"] == reason
    assert payload["residual_kj_mol"] is None and payload["predicted_h298_kj_mol"] is None
    if detail is not None:
        assert payload["detail"] == detail


# -- the element table --------------------------------------------------------------


@pytest.mark.parametrize(
    ("element", "per_formula_unit", "atoms"),
    [("H", 8.468, 2), ("He", 6.197, 1), ("Li", 4.632, 1), ("Be", 1.950, 1), ("B", 1.222, 1), ("C", 1.050, 1),
     ("N", 8.670, 2), ("O", 8.680, 2), ("F", 8.825, 2), ("Ne", 6.197, 1), ("Na", 6.460, 1), ("Mg", 4.998, 1),
     ("Al", 4.540, 1), ("Si", 3.217, 1), ("P", 5.360, 1), ("S", 4.412, 1), ("Cl", 9.181, 2), ("Ar", 6.197, 1),
     ("Br", 24.520, 2), ("I", 13.196, 2)],
)
def test_the_element_table_holds_the_cited_values(element, per_formula_unit, atoms):
    row = elements.ELEMENT_REFERENCE_ENTHALPY[element]
    assert (row.increment_kj_mol, row.atoms_per_formula_unit) == (per_formula_unit, atoms)
    assert elements.increment_per_atom_kj_mol(element) == pytest.approx(per_formula_unit / atoms)
    assert "CODATA" in elements.SOURCE


def test_an_element_outside_the_table_has_no_increment():
    assert elements.increment_per_atom_kj_mol("Ge") is None


# -- agreement -----------------------------------------------------------------------


def test_methane_agrees_with_atct(db_session):
    thermo = build(db_session)
    result = run(db_session, thermo)
    payload = one(result)
    assert payload["reason"] == formation_0k.AGREE
    assert payload["reason"] == "formation_0k_and_298k_agree"
    assert payload["residual_kj_mol"] == pytest.approx(-74.500 - CH4_PREDICTED, abs=1e-9)
    assert abs(payload["residual_kj_mol"]) < 0.1
    assert payload["predicted_h298_kj_mol"] == pytest.approx(CH4_PREDICTED, abs=1e-9)
    assert payload["h298_kj_mol"] == -74.500 and payload["h0_kj_mol"] == -66.531
    assert payload["species_increment_kj_mol"]["total"] == pytest.approx(CH4_INCREMENT, abs=1e-9)
    assert payload["element_increment_kj_mol"] == pytest.approx(CH4_ELEMENTS, abs=1e-9)
    assert payload["tolerance_kj_mol"] == formation_0k.TOLERANCE_KJ_MOL == 1.0
    assert payload["within_tolerance"] is True
    assert outcome_of_result(result)[1] == "formation_0k_and_298k_agree"


def test_water_agrees_with_atct(db_session):
    thermo = build(db_session, smiles="O", h298=-241.798, h0=-238.895, modes=tuple(H2O_MODES),
                   rotor=RigidRotorKind.asymmetric_top)
    payload = one(run(db_session, thermo))
    predicted = -238.895 + increment("nonlinear", H2O_MODES) - H2O_ELEMENTS
    assert payload["reason"] == formation_0k.AGREE
    assert payload["predicted_h298_kj_mol"] == pytest.approx(predicted, abs=1e-9)
    assert abs(payload["residual_kj_mol"]) < 0.1
    assert {row["element"]: row["count"] for row in payload["elements"]} == {"H": 2, "O": 1}


def test_a_linear_molecule_has_rt_of_rotation(db_session):
    # CO2: 2349, 1333, 667 x2 (CCCBDB); dfH 0 K = -393.1 (ATcT), 298 K = -393.5; C + O2.
    modes = [1333.0, 667.0, 667.0, 2349.0]
    thermo = build(db_session, smiles="O=C=O", h298=-393.5, h0=-393.1, modes=tuple(modes),
                   rotor=RigidRotorKind.linear, is_linear=True)
    payload = one(run(db_session, thermo))
    assert payload["species_increment_kj_mol"]["rotation"] == pytest.approx(R * T, abs=1e-9)
    assert payload["predicted_h298_kj_mol"] == pytest.approx(
        -393.1 + increment("linear", modes) - (C_INC + O2_INC), abs=1e-9)


def test_an_atom_has_only_translation_and_electronic_terms(db_session):
    # O(3P): levels 0, 158.265, 226.977 cm^-1 with g = 5, 3, 1 (NIST ASD).
    levels = ((0.0, 5), (158.265, 3), (226.977, 1))
    thermo = build(db_session, smiles="[O]", h298=249.2, h0=246.8, modes=(), rotor=RigidRotorKind.atom,
                   is_linear=None, levels=levels)
    payload = one(run(db_session, thermo))
    weights = [g * exp(-C2 * e / T) for e, g in levels]
    mean = sum(w * C2 * e * R for w, (e, _) in zip(weights, levels, strict=True)) / sum(weights)
    parts = payload["species_increment_kj_mol"]
    assert parts["translation"] == pytest.approx(2.5 * R * T, abs=1e-9)
    assert parts["rotation"] == 0.0 and parts["vibration"] == 0.0
    assert parts["electronic"] == pytest.approx(mean, abs=1e-9)
    assert payload["elements"][0]["increment_per_atom_kj_mol"] == pytest.approx(O2_INC / 2)


def test_the_stored_frequency_scale_factor_is_applied_and_stated(db_session):
    from tests.services.scientific_read._factories import make_frequency_scale_factor, make_lot

    lot = make_lot(db_session, method="b3lyp", basis="6-31g")
    factor = make_frequency_scale_factor(db_session, lot=lot, value=0.97)
    thermo = build(db_session, scale=factor.id)
    payload = one(run(db_session, thermo))
    assert payload["species_increment_kj_mol"]["vibration"] == pytest.approx(vib_term(CH4_MODES, 0.97), abs=1e-9)
    assert payload["frequency_scale"]["value"] == 0.97 and payload["frequency_scale"]["applied"] is True


def test_without_a_scale_factor_the_modes_are_unscaled_and_the_payload_says_so(db_session):
    payload = one(run(db_session, build(db_session)))
    assert payload["frequency_scale"] == {"applied": False, "value": None, "kind": None, "decided_by": None}


def _declare_recipe(db_session, thermo, recipe):
    import hashlib

    from app.db.models.common import StatmechModelScopeKind
    from app.db.models.statmech_declaration import StatmechModelDeclaration
    from tests.services.scientific_read._factories import make_literature

    db_session.add(StatmechModelDeclaration(
        statmech_id=thermo.statmech_id, schema_version=1, scope_kind=StatmechModelScopeKind.atom,
        literature_id=make_literature(db_session).id, recipe=recipe,
        content_hash=hashlib.sha256(repr(recipe).encode()).hexdigest()))
    db_session.flush()
    db_session.expire_all()


@pytest.mark.parametrize(
    ("recipe", "applied"),
    [
        ({"scale_application": "not_applied"}, False),
        ({"scale_application": "applied", "scale_contributions": ["zero_point_energy"]}, False),
        ({"scale_application": "applied", "scale_contributions": ["vibrational_entropy"]}, False),
        ({"scale_application": "applied", "scale_contributions": ["vibrational_enthalpy"]}, True),
        ({"scale_application": "applied", "scale_contributions": ["fundamental"]}, True),
        ({"scale_application": "unknown"}, True),
        ({}, True),
    ],
)
def test_the_declared_recipe_decides_whether_the_scale_factor_was_applied(db_session, recipe, applied):
    from tests.services.scientific_read._factories import make_frequency_scale_factor, make_lot

    lot = make_lot(db_session, method="b3lyp", basis="6-31g")
    factor = make_frequency_scale_factor(db_session, lot=lot, value=0.97)
    thermo = build(db_session, scale=factor.id)
    _declare_recipe(db_session, thermo, recipe)
    payload = one(run(db_session, thermo))
    assert payload["frequency_scale"]["applied"] is applied
    assert payload["species_increment_kj_mol"]["vibration"] == pytest.approx(
        vib_term(CH4_MODES, 0.97 if applied else 1.0), abs=1e-9)
    assert payload["frequency_scale"]["decided_by"] == ("recipe" if recipe.get("scale_application") in
                                                         {"applied", "not_applied"} else "factor_kind")


# -- disagreement ----------------------------------------------------------------------


def test_an_arkane_style_zero_k_value_is_flagged_with_both_numbers_and_the_difference(db_session):
    # Arkane's E0 is dfH(0) less the element increments: it is not dfH(0 K).
    e0 = -66.531 - CH4_ELEMENTS
    thermo = build(db_session, h0=e0)
    result = run(db_session, thermo)
    payload = one(result)
    assert payload["reason"] == formation_0k.DISAGREE
    assert payload["within_tolerance"] is False
    assert payload["h298_kj_mol"] == -74.500 and payload["h0_kj_mol"] == e0
    assert payload["residual_kj_mol"] == pytest.approx(17.987, abs=0.05)
    assert payload["residual_kj_mol"] == pytest.approx(-74.500 - (e0 + CH4_INCREMENT - CH4_ELEMENTS), abs=1e-9)
    assert payload["predicted_h298_kj_mol"] == pytest.approx(e0 + CH4_INCREMENT - CH4_ELEMENTS, abs=1e-9)
    assert outcome_of_result(result)[1] == "formation_0k_and_298k_disagree"


def test_the_vibrational_term_leaves_out_the_zero_point_energy(db_session):
    payload = one(run(db_session, build(db_session)))
    vibration = payload["species_increment_kj_mol"]["vibration"]
    assert vibration == pytest.approx(vib_term(CH4_MODES), abs=1e-9) and vibration < 0.2
    # A zero-point-inclusive sum is ~117 kJ/mol larger and would put the pair far outside the tolerance.
    with_zpe = -66.531 + (increment("nonlinear", CH4_MODES) - vib_term(CH4_MODES) + vib_term(CH4_MODES, zpe=True)) \
        - CH4_ELEMENTS
    assert abs(-74.500 - with_zpe) > 100 * formation_0k.TOLERANCE_KJ_MOL


def test_the_tolerance_is_inclusive_at_the_boundary(db_session):
    thermo = build(db_session, h298=CH4_PREDICTED + 0.9)
    assert one(run(db_session, thermo))["reason"] == formation_0k.AGREE
    thermo = build(db_session, h298=CH4_PREDICTED + 1.1)
    assert one(run(db_session, thermo))["reason"] == formation_0k.DISAGREE


# -- skips -----------------------------------------------------------------------------


def test_no_statmech_cited_is_not_judged(db_session):
    skipped(one(run(db_session, build(db_session, cite=False))), "statmech_not_cited_not_judged")


def test_no_zero_k_value_is_not_judged(db_session):
    skipped(one(run(db_session, build(db_session, h0=None))), "formation_0k_absent_not_judged")


def test_no_298_value_is_not_judged(db_session):
    skipped(one(run(db_session, build(db_session, h298=None))), "formation_298k_absent_not_judged")


def test_an_undeclared_enthalpy_reference_is_not_judged(db_session):
    skipped(one(run(db_session, build(db_session, reference=None))), "enthalpy_reference_not_stated_not_judged")


@pytest.mark.parametrize(
    ("phase", "detail"), [(None, "phase_not_recorded"), (PhaseKind.liquid, "non_gas_phase_unsupported")]
)
def test_a_record_not_stated_as_gas_is_not_judged(db_session, phase, detail):
    skipped(one(run(db_session, build(db_session, phase=phase))), "phase_not_gas_not_judged", detail)


def test_an_element_outside_the_table_is_not_judged_and_named(db_session):
    thermo = build(db_session, smiles="[GeH4]", cite=False)
    payload = one(run(db_session, thermo))
    skipped(payload, "element_outside_reference_table_not_judged")
    assert payload["elements_outside_table"] == ["Ge"]


@pytest.mark.parametrize(
    ("smiles", "expected"),
    [("[NH4+]", "charged_species_out_of_scope"), ("[2H]O[2H]", "isotope_labelled_species_out_of_scope")],
)
def test_ions_and_labelled_species_are_not_judged(db_session, smiles, expected):
    charge = 1 if "+" in smiles else 0
    entry = make_species_entry(
        db_session, make_species(db_session, smiles=smiles, charge=charge, multiplicity=1))
    thermo = make_thermo_scalar(db_session, species_entry=entry, h298_kj_mol=-1.0)
    thermo.enthalpy_formation_0k_kj_mol = -2.0
    thermo.phase = PhaseKind.gas
    db_session.flush()
    db_session.expire_all()
    payload = one(run(db_session, thermo))
    skipped(payload, "species_out_of_scope_not_judged")
    assert payload["detail"] == expected


@pytest.mark.parametrize(
    ("kwargs", "detail"),
    [
        ({"treatment": StatmechTreatmentKind.rrho_1d}, "treatment_not_rrho"),
        ({"treatment": None}, "treatment_not_rrho"),
        ({"torsion": TorsionTreatmentKind.hindered_rotor}, "torsion_not_rigid"),
        ({"rotor": None, "is_linear": None}, "rotor_kind_not_stated"),
        ({"freq_calcs": 0}, "no_frequency_calculation"),
        ({"freq_calcs": 2}, "frequency_calculation_ambiguous"),
        ({"modes": (*CH4_MODES[:-1], -100.0)}, "imaginary_mode"),
        ({"modes": tuple(CH4_MODES[:-1])}, "mode_count_mismatch"),
        ({"other_entry": True}, "statmech_of_another_subject"),
    ],
)
def test_a_statmech_that_cannot_give_the_increment_is_not_judged(db_session, kwargs, detail):
    payload = one(run(db_session, build(db_session, **kwargs)))
    skipped(payload, "statmech_increment_unavailable_not_judged", detail)


def test_a_rotor_the_producer_rejected_does_not_stop_the_plain_rrho_judgement(db_session):
    thermo = build(db_session, torsion=TorsionTreatmentKind.hindered_rotor,
                   torsion_invalidated="rejected by the producer")
    assert one(run(db_session, thermo))["reason"] == formation_0k.AGREE


# -- never writes ----------------------------------------------------------------------


def test_the_check_never_writes_either_enthalpy(db_session):
    thermo = build(db_session, h0=-66.531 - CH4_ELEMENTS)
    statements: list[str] = []

    def _record(conn, cursor, statement, *args):
        statements.append(statement)

    engine = db_session.connection().engine
    event.listen(engine, "before_cursor_execute", _record)
    try:
        run(db_session, thermo)
        run_record_checks(db_session, [(SubmissionRecordType.thermo, thermo.id)])
    finally:
        event.remove(engine, "before_cursor_execute", _record)
    assert statements, "nothing was executed"
    assert not [s for s in statements if s.lstrip().upper().startswith("UPDATE THERMO")]
    db_session.refresh(thermo)
    assert (thermo.h298_kj_mol, thermo.enthalpy_formation_0k_kj_mol) == (-74.500, -66.531 - CH4_ELEMENTS)


# -- deposit-time wiring -----------------------------------------------------------------


def test_the_check_is_one_of_the_thermo_record_checks():
    assert formation_0k.RUNNER in {check.runner for check in RECORD_CHECKS[SubmissionRecordType.thermo]}


def test_the_stored_result_names_the_outcome_and_a_second_run_appends_nothing(db_session):
    from sqlalchemy import select

    from app.db.models.record_machine_review import RecordMachineReviewRow

    thermo = build(db_session, h0=-66.531 - CH4_ELEMENTS)

    def rows():
        return list(db_session.scalars(
            select(RecordMachineReviewRow).where(
                RecordMachineReviewRow.record_id == thermo.id, RecordMachineReviewRow.model == formation_0k.RUNNER)))

    run_record_checks(db_session, [(SubmissionRecordType.thermo, thermo.id)])
    (row,) = rows()
    assert (row.check_outcome.value, row.check_code) == ("finding", "formation_0k_and_298k_disagree")
    run_record_checks(db_session, [(SubmissionRecordType.thermo, thermo.id)])
    assert len(rows()) == 1


def test_a_changed_mode_restales_the_stored_result(db_session):
    thermo = build(db_session)
    before = run(db_session, thermo).digest.context_hash
    thermo.statmech.source_calculations[0].calculation.freq_result.modes[0].frequency_cm1 = 2900.0
    db_session.flush()
    assert run(db_session, thermo).digest.context_hash != before


def _statements(session, thermo) -> int:
    count = 0

    def _count(*args):
        nonlocal count
        count += 1

    session.expire_all()
    engine = session.connection().engine
    event.listen(engine, "before_cursor_execute", _count)
    try:
        run_record_checks(session, [(SubmissionRecordType.thermo, thermo.id)])
    finally:
        event.remove(engine, "before_cursor_execute", _count)
    return count


def test_the_check_costs_the_same_statements_for_any_number_of_modes(db_session):
    small = build(db_session)
    modes = tuple(500.0 + 40.0 * i for i in range(36))
    large = build(db_session, smiles="CCCC", h298=-125.0, h0=-100.0, modes=modes,
                  rotor=RigidRotorKind.asymmetric_top)
    assert _statements(db_session, large) == _statements(db_session, small)
