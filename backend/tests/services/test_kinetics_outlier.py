"""Outlier comparison of a computed rate coefficient with the other calculation-backed rates of its reaction entry."""

from __future__ import annotations

import math
from uuid import uuid4

import pytest

from app.db.models.common import (
    ArrheniusAUnits,
    KineticsCalculationRole,
    KineticsDegeneracyConvention,
    KineticsDeterminationTargetKind,
    KineticsDirection,
    KineticsModelKind,
    KineticsRepresentationRole,
    PressureContext,
    ScientificCheckOutcome,
    ScientificOriginKind,
)
from app.db.models.kinetics import Kinetics, KineticsDetermination, KineticsSourceCalculation
from app.services.consistency import kinetics_outlier
from app.services.consistency.record_checks import outcome_of_result
from tests.services.scientific_read._factories import (
    attach_kinetics_arrhenius_entry,
    attach_kinetics_plog_entry,
    make_calculation,
    make_chem_reaction,
    make_kinetics,
    make_literature,
    make_reaction_entry,
    make_species,
    make_species_entry,
)
from tests.services.scientific_read._factories import bare as bare_factory

make_kinetics = bare_factory(make_kinetics)

O = ScientificCheckOutcome  # noqa: E741
U = ArrheniusAUnits
R = 8.314462618
NA = 6.02214076e23


def _reaction_entry(session):
    reactants = [make_species(session), make_species(session)]
    product = make_species(session)
    reaction = make_chem_reaction(session, reactants=reactants, products=[product])
    return make_reaction_entry(
        session,
        reaction=reaction,
        reactant_entries=[make_species_entry(session, s) for s in reactants],
        product_entries=[make_species_entry(session, product)],
    )


def _rate(
    session,
    entry,
    a,
    *,
    n=0.0,
    ea=0.0,
    tmin=300.0,
    tmax=2000.0,
    units=U.cm3_mol_s,
    direction=KineticsDirection.forward,
    model=KineticsModelKind.modified_arrhenius,
    origin=ScientificOriginKind.computed,
    backed=True,
    context=None,
    bar=None,
    convention=KineticsDegeneracyConvention.already_applied,
    degeneracy=None,
    role=None,
    third_body=False,
) -> Kinetics:
    k = make_kinetics(
        session,
        reaction_entry=entry,
        scientific_origin=origin,
        model_kind=model,
        a=a,
        a_units=units,
        n=n,
        ea_kj_mol=ea,
        tmin_k=tmin,
        tmax_k=tmax,
        direction=direction,
        pressure_context=context,
        pressure_bar=bar,
        degeneracy=degeneracy,
        is_third_body=third_body,
    )
    k.degeneracy_convention = convention
    if role is not None:
        determination = KineticsDetermination(
            reaction_entry_id=entry.id,
            direction=KineticsDirection.forward,
            target_kind=KineticsDeterminationTargetKind.whole_reaction,
            literature_id=make_literature(session).id,
            determination_key="outlier-test",
            identity_hash=uuid4().hex * 2,
        )
        session.add(determination)
        session.flush()
        k.determination_id = determination.id
        k.representation_role = role
    session.flush()
    if backed:
        calc = make_calculation(session, species_entry_id=make_species_entry(session, make_species(session)).id)
        session.add(KineticsSourceCalculation(kinetics_id=k.id, calculation_id=calc.id, role=KineticsCalculationRole.ts_energy))
        session.flush()
    return k


def _run(session, kinetics):
    session.expire_all()
    result = kinetics_outlier.compare_kinetics_outlier(session.get(Kinetics, kinetics.id))
    return outcome_of_result(result), kinetics_outlier.assemble(f.message for f in result.findings), result


def _at(payload, temperature, pressure=None):
    (point,) = [p for p in payload["points"] if p["temperature_k"] == temperature and p["pressure_bar"] == pressure]
    return point


# -- the factor ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("temperature", [300.0, 400.0, 500.0, 600.0, 800.0, 1000.0, 1500.0, 2000.0])
def test_the_factor_is_the_stated_function_of_temperature(temperature):
    expected = max(3.0, math.exp(8000.0 / (R * temperature)))
    assert kinetics_outlier.tolerance_factor(temperature) == pytest.approx(expected)


def test_the_factor_table_values():
    f = kinetics_outlier.tolerance_factor
    assert (round(f(300.0)), round(f(400.0)), round(f(500.0), 1), round(f(600.0), 1), round(f(800.0), 1)) == (
        25, 11, 6.9, 5.0, 3.3,
    )
    assert f(1000.0) == 3.0 and f(1500.0) == 3.0 and f(2000.0) == 3.0


@pytest.mark.parametrize(
    ("temperature", "ratio", "flagged"),
    [(300.0, 24.0, False), (300.0, 25.5, True), (1000.0, 2.9, False), (1000.0, 3.1, True)],
)
def test_factor_at_300_and_1000_k(db_session, temperature, ratio, flagged):
    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 1e10, tmin=temperature, tmax=temperature)
    new = _rate(db_session, entry, 1e10 * ratio, tmin=temperature, tmax=temperature)
    outcome, payload, _ = _run(db_session, new)
    point = _at(payload, temperature)
    assert point["factor"] == pytest.approx(ratio)
    assert point["tolerance_factor"] == pytest.approx(kinetics_outlier.tolerance_factor(temperature))
    assert point["within"] is (not flagged)
    expected = (O.finding, "rate_differs_from_other_calculations") if flagged else (
        O.passed, "rate_within_factor_of_other_calculations")
    assert outcome == expected


def test_a_rate_below_the_others_is_flagged_by_the_same_factor(db_session):
    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 1e10, tmin=1000.0, tmax=1000.0)
    new = _rate(db_session, entry, 1e10 / 3.1, tmin=1000.0, tmax=1000.0)
    assert _run(db_session, new)[0] == (O.finding, "rate_differs_from_other_calculations")


def test_every_difference_is_reported_whether_or_not_it_is_flagged(db_session):
    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 1e10, tmin=1000.0, tmax=1000.0)
    new = _rate(db_session, entry, 2e10, tmin=1000.0, tmax=1000.0)
    _, payload, _ = _run(db_session, new)
    point = _at(payload, 1000.0)
    assert point["factor"] == pytest.approx(2.0)
    assert point["k"] == pytest.approx(2e10)
    assert point["reference_k"] == pytest.approx(1e10)


# -- the temperatures ---------------------------------------------------------------------------------------------


def test_out_of_range_temperatures_are_skipped(db_session):
    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 1e10, tmin=300.0, tmax=900.0)
    new = _rate(db_session, entry, 1e12, tmin=600.0, tmax=2000.0)
    outcome, payload, _ = _run(db_session, new)
    assert [p["temperature_k"] for p in payload["points"]] == [600.0, 800.0]
    assert outcome == (O.finding, "rate_differs_from_other_calculations")


def test_no_shared_temperature_is_not_judged(db_session):
    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 1e10, tmin=300.0, tmax=900.0)
    new = _rate(db_session, entry, 1e12, tmin=1500.0, tmax=2000.0)
    outcome, payload, _ = _run(db_session, new)
    assert outcome == (O.not_judged, "no_shared_temperature")
    assert payload["points"] == []


def test_a_peer_with_no_range_is_skipped(db_session):
    entry = _reaction_entry(db_session)
    open_range = _rate(db_session, entry, 1e10, tmin=None, tmax=None)
    new = _rate(db_session, entry, 1e12)
    outcome, payload, _ = _run(db_session, new)
    assert outcome == (O.not_judged, "no_other_comparable_rate")
    assert payload["skipped"] == [{"ref": open_range.public_ref, "reason": "temperature_range_not_stated"}]


# -- the reference value ------------------------------------------------------------------------------------------


def test_median_on_log_k(db_session):
    entry = _reaction_entry(db_session)
    for a in (1.0, 1.0, 1000.0):
        _rate(db_session, entry, a, tmin=1000.0, tmax=1000.0)
    new = _rate(db_session, entry, 2.0, tmin=1000.0, tmax=1000.0)
    outcome, payload, _ = _run(db_session, new)
    # A mean of ln k would put the reference at 10 and flag a factor of 5.
    assert outcome == (O.passed, "rate_within_factor_of_other_calculations")
    assert _at(payload, 1000.0)["reference_k"] == pytest.approx(1.0)
    assert _at(payload, 1000.0)["peers"] == 3


def test_the_median_of_two_is_the_geometric_mean(db_session):
    entry = _reaction_entry(db_session)
    for a in (1.0, 100.0):
        _rate(db_session, entry, a, tmin=1000.0, tmax=1000.0)
    new = _rate(db_session, entry, 10.5, tmin=1000.0, tmax=1000.0)
    outcome, payload, _ = _run(db_session, new)
    assert _at(payload, 1000.0)["reference_k"] == pytest.approx(10.0)
    assert outcome[0] is O.passed


def test_a_peer_outside_the_temperature_is_not_part_of_the_median_there(db_session):
    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 1.0, tmin=300.0, tmax=500.0)
    _rate(db_session, entry, 1.0, tmin=300.0, tmax=500.0)
    _rate(db_session, entry, 1e9, tmin=300.0, tmax=2000.0)
    new = _rate(db_session, entry, 1e9, tmin=300.0, tmax=2000.0)
    _, payload, _ = _run(db_session, new)
    assert _at(payload, 400.0)["peers"] == 3
    assert _at(payload, 1000.0)["peers"] == 1
    assert _at(payload, 1000.0)["reference_k"] == pytest.approx(1e9)


def test_a_peer_that_cannot_be_evaluated_is_skipped_where_it_fails_not_the_record(db_session):
    entry = _reaction_entry(db_session)
    good = [_rate(db_session, entry, 1e10), _rate(db_session, entry, 1e10)]
    broken = _rate(db_session, entry, 1e10, ea=5000.0)  # underflows below about 1000 K
    new = _rate(db_session, entry, 1e10)
    outcome, payload, _ = _run(db_session, new)
    assert outcome == (O.passed, "rate_within_factor_of_other_calculations")
    assert {p["temperature_k"]: p["peers"] for p in payload["points"]} == {
        300.0: 2, 400.0: 2, 500.0: 2, 600.0: 2, 800.0: 2, 1000.0: 3, 1500.0: 3, 2000.0: 3,
    }
    assert payload["skipped"] == [{"ref": broken.public_ref, "reason": kinetics_outlier.PEER_NOT_EVALUABLE}]
    assert payload["peers"] == sorted([*(g.public_ref for g in good), broken.public_ref])


def test_a_peer_that_overflows_everywhere_does_not_stop_the_comparison(db_session):
    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 1e10)
    broken = _rate(db_session, entry, 1e10, ea=-50000.0)
    new = _rate(db_session, entry, 3.5e10)
    outcome, payload, _ = _run(db_session, new)
    assert outcome == (O.finding, "rate_differs_from_other_calculations")
    assert len(payload["points"]) == 8 and all(p["peers"] == 1 for p in payload["points"])
    assert {"ref": broken.public_ref, "reason": kinetics_outlier.PEER_NOT_EVALUABLE} in payload["skipped"]


def test_a_record_whose_own_rate_cannot_be_evaluated_is_not_judged(db_session):
    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 1e10)
    new = _rate(db_session, entry, 1e10, ea=5000.0)
    outcome, payload, _ = _run(db_session, new)
    assert outcome == (O.not_judged, "rate_not_evaluable_not_judged")
    assert payload["points"] == []


def test_no_others_is_not_judged(db_session):
    entry = _reaction_entry(db_session)
    only = _rate(db_session, entry, 1e10)
    outcome, payload, _ = _run(db_session, only)
    assert outcome == (O.not_judged, "no_other_comparable_rate")
    assert payload["skipped"] == []


# -- who is compared ----------------------------------------------------------------------------------------------


def test_peers_that_are_not_calculation_backed_are_skipped(db_session):
    entry = _reaction_entry(db_session)
    no_calculation = _rate(db_session, entry, 1e5, backed=False)
    experimental = _rate(db_session, entry, 1e5, origin=ScientificOriginKind.experimental)
    new = _rate(db_session, entry, 1e10)
    outcome, payload, _ = _run(db_session, new)
    assert outcome == (O.not_judged, "no_other_comparable_rate")
    assert {s["ref"]: s["reason"] for s in payload["skipped"]} == {
        no_calculation.public_ref: "not_calculation_backed",
        experimental.public_ref: "not_calculation_backed",
    }


def test_a_record_that_is_not_calculation_backed_is_not_judged(db_session):
    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 1e10)
    new = _rate(db_session, entry, 1e10, origin=ScientificOriginKind.experimental)
    assert _run(db_session, new)[0] == (O.not_judged, "record_not_calculation_backed_not_judged")


def test_additive_component_direction_and_order_mismatch_skipped(db_session):
    entry = _reaction_entry(db_session)
    component = _rate(db_session, entry, 1e5, role=KineticsRepresentationRole.additive_component)
    reverse = _rate(db_session, entry, 1e5, direction=KineticsDirection.reverse)
    unstated = _rate(db_session, entry, 1e5, direction=None)
    first_order = _rate(db_session, entry, 1e5, units=U.per_s)
    third_body = _rate(db_session, entry, 1e5, third_body=True)
    new = _rate(db_session, entry, 1e10)
    outcome, payload, _ = _run(db_session, new)
    assert outcome == (O.not_judged, "no_other_comparable_rate")
    assert {s["ref"]: s["reason"] for s in payload["skipped"]} == {
        component.public_ref: "additive_component",
        reverse.public_ref: "direction_differs",
        unstated.public_ref: "direction_not_stated",
        first_order.public_ref: "reaction_order_differs",
        third_body.public_ref: "third_body_differs",
    }


def test_falloff_and_chebyshev_fits_are_not_compared(db_session):
    entry = _reaction_entry(db_session)
    troe = _rate(db_session, entry, 1e5, model=KineticsModelKind.troe)
    chebyshev = _rate(db_session, entry, 1e5, model=KineticsModelKind.chebyshev)
    new = _rate(db_session, entry, 1e10)
    _, payload, _ = _run(db_session, new)
    assert {s["ref"]: s["reason"] for s in payload["skipped"]} == {
        troe.public_ref: "representation_not_compared",
        chebyshev.public_ref: "representation_not_compared",
    }
    new_falloff = _rate(db_session, entry, 1e10, model=KineticsModelKind.lindemann)
    assert _run(db_session, new_falloff)[0] == (O.not_judged, "rate_not_evaluable_not_judged")


def test_an_unknown_degeneracy_convention_is_not_compared(db_session):
    entry = _reaction_entry(db_session)
    unknown = _rate(db_session, entry, 1e5, convention=KineticsDegeneracyConvention.unknown)
    new = _rate(db_session, entry, 1e10)
    _, payload, _ = _run(db_session, new)
    assert payload["skipped"] == [{"ref": unknown.public_ref, "reason": "degeneracy_convention_unknown"}]
    new_unknown = _rate(db_session, entry, 1e10, convention=KineticsDegeneracyConvention.unknown)
    outcome, payload, _ = _run(db_session, new_unknown)
    assert outcome == (O.not_judged, "rate_not_evaluable_not_judged")
    assert payload["detail"] == "degeneracy_convention_unknown"


# -- pressure -----------------------------------------------------------------------------------------------------


def test_pdep_never_against_high_p_limit(db_session):
    entry = _reaction_entry(db_session)
    limit = _rate(db_session, entry, 1e5, context=PressureContext.high_p_limit)
    apparent = _rate(db_session, entry, 1e10, context=PressureContext.apparent_at_pressure, bar=1.0)
    outcome, payload, _ = _run(db_session, apparent)
    assert outcome == (O.not_judged, "no_other_comparable_rate")
    assert payload["skipped"] == [{"ref": limit.public_ref, "reason": "pressure_context_differs"}]
    new_limit = _rate(db_session, entry, 1e10, context=PressureContext.high_p_limit)
    _, payload, _ = _run(db_session, new_limit)
    assert {p["pressure_bar"] for p in payload["points"]} == {None}
    assert payload["peers"] == [limit.public_ref]
    assert {s["ref"]: s["reason"] for s in payload["skipped"]} == {apparent.public_ref: "pressure_context_differs"}


def test_a_limit_is_not_compared_with_a_rate_that_states_no_pressure(db_session):
    entry = _reaction_entry(db_session)
    unstated = _rate(db_session, entry, 1e5, context=None)
    new = _rate(db_session, entry, 1e10, context=PressureContext.high_p_limit)
    outcome, payload, _ = _run(db_session, new)
    assert outcome == (O.not_judged, "no_other_comparable_rate")
    assert payload["skipped"] == [{"ref": unstated.public_ref, "reason": "pressure_context_differs"}]


def test_only_equal_pressures_are_compared(db_session):
    entry = _reaction_entry(db_session)
    same = _rate(db_session, entry, 1e8, context=PressureContext.apparent_at_pressure, bar=1.0)
    other = _rate(db_session, entry, 1e5, context=PressureContext.apparent_at_pressure, bar=10.0)
    plog = _rate(
        db_session, entry, None, model=KineticsModelKind.plog, context=PressureContext.pressure_dependent, units=None
    )
    plog.a = None
    plog.n = None
    plog.ea_kj_mol = None
    attach_kinetics_plog_entry(db_session, kinetics=plog, entry_index=1, pressure_bar=1.0, a=1e10, a_units=U.cm3_mol_s)
    attach_kinetics_plog_entry(db_session, kinetics=plog, entry_index=2, pressure_bar=100.0, a=1e10, a_units=U.cm3_mol_s)
    db_session.flush()
    outcome, payload, _ = _run(db_session, plog)
    assert {p["pressure_bar"] for p in payload["points"]} == {1.0}
    assert outcome == (O.finding, "rate_differs_from_other_calculations")
    assert _at(payload, 300.0, 1.0)["reference_k"] == pytest.approx(1e8)
    assert {s["ref"]: s["reason"] for s in payload["skipped"]} == {other.public_ref: "pressure_differs"}
    assert payload["peers"] == [same.public_ref]


# -- units and sums -----------------------------------------------------------------------------------------------


def test_units_and_degeneracy_normalised(db_session):
    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 1e-12, units=U.cm3_molecule_s, tmin=1000.0, tmax=1000.0)
    per_mole = _rate(db_session, entry, 1e-12 * NA, units=U.cm3_mol_s, tmin=1000.0, tmax=1000.0)
    _, payload, _ = _run(db_session, per_mole)
    assert _at(payload, 1000.0)["factor"] == pytest.approx(1.0)

    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 1e10, tmin=1000.0, tmax=1000.0)
    applied_later = _rate(
        db_session, entry, 0.5e10, tmin=1000.0, tmax=1000.0,
        convention=KineticsDegeneracyConvention.not_applied, degeneracy=2.0,
    )
    _, payload, _ = _run(db_session, applied_later)
    assert _at(payload, 1000.0)["factor"] == pytest.approx(1.0)

    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 1e10, units=U.m3_mol_s, tmin=1000.0, tmax=1000.0)
    in_cm3 = _rate(db_session, entry, 1e16, units=U.cm3_mol_s, tmin=1000.0, tmax=1000.0)
    _, payload, _ = _run(db_session, in_cm3)
    assert _at(payload, 1000.0)["factor"] == pytest.approx(1.0)


def test_a_modified_arrhenius_is_evaluated_at_its_reference_temperature(db_session):
    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 1e10, n=2.0, ea=10.0, tmin=500.0, tmax=500.0)
    new = _rate(db_session, entry, 1e10 * 1.0, n=2.0, ea=10.0, tmin=500.0, tmax=500.0)
    new.t0_k = 500.0
    db_session.flush()
    _, payload, _ = _run(db_session, new)
    # k_new = A (T/500)^2 exp(-Ea/RT) = k_old / 500^2 at T = 500 K
    assert _at(payload, 500.0)["factor"] == pytest.approx(500.0**2)


def test_a_sum_of_arrhenius_terms_is_summed(db_session):
    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 1e10, tmin=1000.0, tmax=1000.0)
    total = _rate(db_session, entry, None, model=KineticsModelKind.multi_arrhenius, tmin=1000.0, tmax=1000.0)
    total.a = None
    total.n = None
    total.ea_kj_mol = None
    attach_kinetics_arrhenius_entry(db_session, kinetics=total, entry_index=1, a=6e9, a_units=U.cm3_mol_s)
    attach_kinetics_arrhenius_entry(db_session, kinetics=total, entry_index=2, a=4e9, a_units=U.cm3_mol_s)
    db_session.flush()
    _, payload, _ = _run(db_session, total)
    assert _at(payload, 1000.0)["factor"] == pytest.approx(1.0)


def _sum_rate(session, entry, terms, *, tmin=1000.0, tmax=1000.0, units=None) -> Kinetics:
    total = _rate(session, entry, None, model=KineticsModelKind.multi_arrhenius, tmin=tmin, tmax=tmax, units=units)
    total.a = None
    total.n = None
    total.ea_kj_mol = None
    for index, (a, n, ea, term_units) in enumerate(terms, start=1):
        attach_kinetics_arrhenius_entry(
            session, kinetics=total, entry_index=index, a=a, a_units=term_units, n=n, ea_kj_mol=ea
        )
    session.flush()
    return total


def test_a_sum_with_a_negative_term_is_evaluated_as_a_sum(db_session):
    """Kills: a sum dropped from the comparison because one of its terms is negative."""
    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 8e12, tmin=1000.0, tmax=1000.0)
    total = _sum_rate(db_session, entry, [(1e13, 0.0, 0.0, U.cm3_mol_s), (-2e12, 0.0, 0.0, U.cm3_mol_s)])
    outcome, payload, _ = _run(db_session, total)
    assert outcome == (O.passed, "rate_within_factor_of_other_calculations")
    assert _at(payload, 1000.0)["factor"] == pytest.approx(1.0)


def test_a_term_that_states_no_unit_takes_the_records(db_session):
    """Kills: a sum whose terms omit their unit judged as not evaluable."""
    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 8e12, tmin=1000.0, tmax=1000.0)
    total = _sum_rate(db_session, entry, [(1e13, 0.0, 0.0, None), (-2e12, 0.0, 0.0, None)], units=U.cm3_mol_s)
    outcome, payload, _ = _run(db_session, total)
    assert outcome == (O.passed, "rate_within_factor_of_other_calculations")
    assert _at(payload, 1000.0)["factor"] == pytest.approx(1.0)


def test_a_sum_that_is_not_above_zero_at_a_grid_temperature_is_not_evaluable_there(db_session):
    """Kills: a crash, or a rate of zero compared, where a sum is not a rate."""
    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 1e10)
    _rate(db_session, entry, 1e10)
    negative = _sum_rate(
        db_session, entry, [(1e10, 0.0, 0.0, U.cm3_mol_s), (-2e10, 0.0, 0.0, U.cm3_mol_s)], tmin=300.0, tmax=2000.0
    )
    new = _rate(db_session, entry, 1e10)
    outcome, payload, _ = _run(db_session, new)
    assert outcome == (O.passed, "rate_within_factor_of_other_calculations")
    assert payload["skipped"] == [{"ref": negative.public_ref, "reason": kinetics_outlier.PEER_NOT_EVALUABLE}]
    outcome, payload, _ = _run(db_session, negative)
    assert outcome == (O.not_judged, "rate_not_evaluable_not_judged")


# -- what is stored -----------------------------------------------------------------------------------------------


def test_the_digest_follows_the_peers(db_session):
    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 1e10)
    new = _rate(db_session, entry, 2e10)
    first = _run(db_session, new)[2]
    assert _run(db_session, new)[2].digest.context_hash == first.digest.context_hash
    _rate(db_session, entry, 3e10)
    assert _run(db_session, new)[2].digest.context_hash != first.digest.context_hash


def test_the_stored_payload_holds_no_depositor_text(db_session):
    entry = _reaction_entry(db_session)
    peer = _rate(db_session, entry, 1e10)
    peer.note = "DEPOSITOR_SECRET_TEXT"
    new = _rate(db_session, entry, 2e10)
    new.note = "DEPOSITOR_SECRET_TEXT"
    db_session.flush()
    findings = _run(db_session, new)[2].findings
    assert findings
    assert all("DEPOSITOR_SECRET_TEXT" not in f.message for f in findings)


# -- multi_plog ---------------------------------------------------------------------------------------------------


def _multi_plog(session, entry, terms, **kwargs) -> Kinetics:
    """A ``multi_plog`` rate from ``terms``, each a list of ``(pressure_bar, a)`` at n = 0 and Ea = 0."""
    k = _rate(
        session,
        entry,
        None,
        model=KineticsModelKind.multi_plog,
        context=PressureContext.pressure_dependent,
        units=None,
        **kwargs,
    )
    k.a = None
    k.n = None
    k.ea_kj_mol = None
    for term_index, entries in enumerate(terms, start=1):
        for entry_index, (pressure, a) in enumerate(entries, start=1):
            attach_kinetics_plog_entry(
                session, kinetics=k, term_index=term_index, entry_index=entry_index, pressure_bar=pressure, a=a,
                a_units=U.cm3_mol_s,
            )
    session.flush()
    return k


def test_a_multi_plog_rate_is_compared_where_every_term_was_fitted_as_the_sum_of_the_terms(db_session):
    """Kills: a multi_plog rate left out of the comparison; terms not summed; a pressure one term lacks used."""
    entry = _reaction_entry(db_session)
    peer = _rate(db_session, entry, 3e10, context=PressureContext.apparent_at_pressure, bar=1.0)
    other = _rate(db_session, entry, 1e5, context=PressureContext.apparent_at_pressure, bar=100.0)
    # Fitted at 1 bar by both terms (1e10 + 2e10 = 3e10); 100 bar by the first only, 10 bar by the second only.
    new = _multi_plog(db_session, entry, [[(1.0, 1e10), (100.0, 5e12)], [(1.0, 2e10), (10.0, 7e11)]])
    outcome, payload, _ = _run(db_session, new)
    assert {p["pressure_bar"] for p in payload["points"]} == {1.0}
    assert _at(payload, 300.0, 1.0)["factor"] == pytest.approx(1.0)
    assert outcome == (O.passed, "rate_within_factor_of_other_calculations")
    assert payload["peers"] == [peer.public_ref]
    assert {s["ref"]: s["reason"] for s in payload["skipped"]} == {other.public_ref: "pressure_differs"}


def test_a_multi_plog_rate_whose_terms_share_no_pressure_is_not_compared_and_says_why(db_session):
    """Kills: a sum taken over pressures one term does not state; a silent skip with no named reason."""
    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 3e10, context=PressureContext.apparent_at_pressure, bar=1.0)
    new = _multi_plog(db_session, entry, [[(1.0, 1e10), (10.0, 5e12)], [(0.1, 2e10), (100.0, 7e11)]])
    outcome, payload, _ = _run(db_session, new)
    assert outcome == (O.not_judged, "rate_not_evaluable_not_judged")
    assert payload["detail"] == "terms_share_no_pressure"


def test_a_peer_multi_plog_rate_with_no_shared_pressure_is_listed_as_skipped_with_its_reason(db_session):
    """Kills: a multi_plog peer that makes the comparison crash, or that is dropped without a reason."""
    entry = _reaction_entry(db_session)
    peer = _multi_plog(db_session, entry, [[(1.0, 1e10)], [(10.0, 2e10)]])
    new = _rate(db_session, entry, 3e10, context=PressureContext.apparent_at_pressure, bar=1.0)
    _, payload, _ = _run(db_session, new)
    assert payload["skipped"] == [{"ref": peer.public_ref, "reason": "terms_share_no_pressure"}]
