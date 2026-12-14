"""The rate of a ``multi_plog`` record is the sum of its terms, each interpolated on its own pressure grid.

Every reference value below is worked by hand: with ``n = 0`` and ``Ea = 0`` a PLOG entry is the number ``A`` at every
temperature, so the log-pressure interpolation can be done on paper. Each test names the mutation it kills.
"""

from __future__ import annotations

import math

import pytest

from app.chemistry.network_kinetics_eval import KineticsEvaluationError, PlogEntry, evaluate_multi_plog, evaluate_plog

SQRT_10 = math.sqrt(10.0)


def _flat(pressure: float, a: float) -> PlogEntry:
    return PlogEntry(pressure_bar=pressure, a=a, n=0.0, ea_kj_mol=0.0)


#: 1e10 at 1 bar, 1e12 at 10 bar.
RISING = [_flat(1.0, 1e10), _flat(10.0, 1e12)]
#: 1e12 at 1 bar, 1e10 at 10 bar.
FALLING = [_flat(1.0, 1e12), _flat(10.0, 1e10)]


def test_the_sum_of_the_interpolations_is_not_the_interpolation_of_the_summed_entries():
    """Kills: terms merged entry by entry before the interpolation.

    Midway in log P each term is 1e11, so the record is 2e11. Summing the entries first gives 1.01e12 at both
    pressures and so 1.01e12 between them.
    """
    point = evaluate_multi_plog(1000.0, SQRT_10, terms=[RISING, FALLING])
    assert point.k == pytest.approx(2.0e11, rel=1e-12)
    merged = evaluate_plog(1000.0, SQRT_10, entries=[*RISING, *FALLING])
    assert merged.k == pytest.approx(1.01e12, rel=1e-12)
    assert point.k != pytest.approx(merged.k, rel=0.5)


def test_each_term_is_interpolated_on_its_own_pressure_grid():
    """Kills: a shared grid, or a term interpolated on another term's pressures.

    Term two is fitted at 0.1 and 100 bar, so sqrt(10) bar is the log-midpoint of its grid as well: 1e11 from each.
    """
    wide = [_flat(0.1, 1e12), _flat(100.0, 1e10)]
    point = evaluate_multi_plog(1000.0, SQRT_10, terms=[RISING, wide])
    assert point.k == pytest.approx(2.0e11, rel=1e-12)
    assert point.in_range


def test_a_pressure_below_every_grid_holds_each_term_at_its_own_lowest_pressure():
    """Kills: extrapolation in log-log slope, or one term's floor applied to the other."""
    wide = [_flat(0.1, 1e12), _flat(100.0, 1e10)]
    point = evaluate_multi_plog(1000.0, 0.01, terms=[RISING, wide])
    assert point.k == pytest.approx(1e10 + 1e12, rel=1e-12)
    assert not point.in_range


def test_a_point_inside_one_terms_grid_and_outside_the_other_is_not_in_range():
    """Kills: in_range taken from the first term, or from any term."""
    wide = [_flat(0.1, 1e12), _flat(100.0, 1e10)]
    # 50 bar: inside the wide grid, above the 1 to 10 bar one (held at its 10 bar value, 1e12).
    point = evaluate_multi_plog(1000.0, 50.0, terms=[RISING, wide])
    assert not point.in_range
    expected_wide = 10.0 ** (12.0 + (math.log10(50.0) - math.log10(0.1)) / 3.0 * (10.0 - 12.0))
    assert point.k == pytest.approx(1e12 + expected_wide, rel=1e-12)


def test_the_temperature_bounds_apply_to_the_record():
    """Kills: temperature bounds dropped on the way to the terms."""
    inside = evaluate_multi_plog(1000.0, SQRT_10, terms=[RISING, FALLING], tmin_k=300.0, tmax_k=2000.0)
    outside = evaluate_multi_plog(3000.0, SQRT_10, terms=[RISING, FALLING], tmin_k=300.0, tmax_k=2000.0)
    assert inside.in_range and not outside.in_range


def test_a_term_is_a_complete_plog_table_so_its_entries_at_one_pressure_still_sum():
    """Kills: entries sharing a pressure inside a term taking the last, or the mean."""
    doubled = [_flat(1.0, 4e9), _flat(1.0, 6e9), _flat(10.0, 1e12)]
    point = evaluate_multi_plog(1000.0, SQRT_10, terms=[doubled, FALLING])
    assert point.k == pytest.approx(2.0e11, rel=1e-12)


def test_an_arrhenius_term_is_evaluated_at_the_temperature():
    """Kills: temperature dependence dropped from a term."""
    hot = [
        PlogEntry(pressure_bar=1.0, a=1e10, n=1.0, ea_kj_mol=0.0),
        PlogEntry(pressure_bar=10.0, a=1e10, n=1.0, ea_kj_mol=0.0),
    ]
    point = evaluate_multi_plog(500.0, 3.0, terms=[hot, hot])
    assert point.k == pytest.approx(2 * 1e10 * 500.0, rel=1e-12)


@pytest.mark.parametrize("terms", [[], [RISING, []]])
def test_no_terms_or_an_empty_term_cannot_be_evaluated(terms):
    """Kills: a record with nothing to sum served as a rate of zero."""
    with pytest.raises(KineticsEvaluationError):
        evaluate_multi_plog(1000.0, 1.0, terms=terms)


def test_a_term_that_is_not_positive_is_refused_by_its_own_evaluation():
    """Kills: a negative bracket in one term summed into the total without a refusal."""
    negative = [_flat(1.0, -1e10), _flat(10.0, -1e12)]
    with pytest.raises(KineticsEvaluationError):
        evaluate_multi_plog(1000.0, 3.0, terms=[RISING, negative])
