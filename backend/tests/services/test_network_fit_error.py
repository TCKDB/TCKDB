"""The error of a fitted k(T,P) against a tabulated one, measured by TCKDB.

Pure arithmetic over plain floats: the metric, the validity-range filter, the minimum number of points and the rule that
decides when a stated error disagrees with the computed one. Each test fixes a case whose answer is known by hand.
"""

from __future__ import annotations

import math

import pytest

from app.chemistry.network_fit_error import (
    MIN_POINTS_IN_RANGE,
    STATED_ERROR_TOLERANCE,
    FitBounds,
    FitError,
    FitErrorNotComputed,
    TablePoint,
    compare_fit_to_table,
    stated_error_disagrees,
)
from app.chemistry.network_kinetics_eval import PlogEntry, evaluate_chebyshev, evaluate_plog

BOUNDS = FitBounds(tmin_k=300.0, tmax_k=2000.0, pmin_bar=0.1, pmax_bar=100.0)


def _flat_fit(log10_k: float):
    """A Chebyshev fit whose only coefficient is ``log10_k``: k is 10**log10_k at every (T, P)."""

    def evaluate(t: float, p: float) -> float:
        return evaluate_chebyshev(
            t, p, coefficients=[[log10_k]], tmin_k=300.0, tmax_k=2000.0, pmin_bar=0.1, pmax_bar=100.0
        ).k

    return evaluate


def _grid(temperatures, pressures, k):
    return [TablePoint(t, p, k) for t in temperatures for p in pressures]


IN_T = (300.0, 500.0, 1000.0, 2000.0)
IN_P = (0.1, 1.0, 100.0)


def test_a_constant_offset_of_one_tenth_in_log10_is_the_max_and_the_rms() -> None:
    table = _grid(IN_T, IN_P, 10 ** (5.0 + 0.1))
    result = compare_fit_to_table(table, evaluate=_flat_fit(5.0), bounds=BOUNDS)
    assert isinstance(result, FitError)
    assert result.points_used == 12 and result.points_outside_range == 0
    assert result.max_log10_error == pytest.approx(0.1)
    assert result.rms_log10_error == pytest.approx(0.1)
    assert result.max_relative_error == pytest.approx(1 - 10**-0.1)


def test_rms_is_below_max_when_the_error_is_not_uniform() -> None:
    table = _grid(IN_T, IN_P, 1.0e5)
    table[0] = TablePoint(table[0].temperature_k, table[0].pressure_bar, 1.0e5 * 10**0.4)
    result = compare_fit_to_table(table, evaluate=_flat_fit(5.0), bounds=BOUNDS)
    assert isinstance(result, FitError)
    assert result.max_log10_error == pytest.approx(0.4)
    assert result.rms_log10_error == pytest.approx(math.sqrt(0.4**2 / 12))


def test_the_error_is_unsigned_so_a_fit_above_and_below_the_table_do_not_cancel() -> None:
    table = _grid(IN_T, IN_P, 1.0e5)
    table[0] = TablePoint(table[0].temperature_k, table[0].pressure_bar, 1.0e5 * 10**0.3)
    table[1] = TablePoint(table[1].temperature_k, table[1].pressure_bar, 1.0e5 * 10**-0.3)
    result = compare_fit_to_table(table, evaluate=_flat_fit(5.0), bounds=BOUNDS)
    assert isinstance(result, FitError)
    assert result.max_log10_error == pytest.approx(0.3)
    assert result.rms_log10_error == pytest.approx(math.sqrt(2 * 0.3**2 / 12))


def test_points_outside_the_validity_range_are_not_used_and_are_counted() -> None:
    inside = _grid(IN_T, IN_P, 10 ** (5.0 + 0.1))
    outside = [
        TablePoint(250.0, 1.0, 1.0),  # below tmin, wildly wrong
        TablePoint(2500.0, 1.0, 1.0),  # above tmax
        TablePoint(500.0, 0.01, 1.0),  # below pmin
        TablePoint(500.0, 1000.0, 1.0),  # above pmax
    ]
    result = compare_fit_to_table([*inside, *outside], evaluate=_flat_fit(5.0), bounds=BOUNDS)
    assert isinstance(result, FitError)
    assert result.points_used == 12
    assert result.points_outside_range == 4
    # Had the four wild points been used the max would be ~5.
    assert result.max_log10_error == pytest.approx(0.1)


def test_a_point_on_the_edge_of_the_range_is_inside_it() -> None:
    table = _grid(IN_T, IN_P, 1.0e5)
    result = compare_fit_to_table(table, evaluate=_flat_fit(5.0), bounds=BOUNDS)
    assert isinstance(result, FitError)
    assert result.points_used == 12 and result.points_outside_range == 0


def test_a_point_a_rounding_error_off_the_edge_is_still_inside() -> None:
    table = _grid(IN_T, IN_P, 1.0e5)
    table.append(TablePoint(300.0 * (1 - 1e-12), 1.0, 1.0e5))
    result = compare_fit_to_table(table, evaluate=_flat_fit(5.0), bounds=BOUNDS)
    assert isinstance(result, FitError)
    assert result.points_used == 13


def test_a_bound_the_fit_does_not_state_does_not_exclude_anything_on_that_side() -> None:
    open_above = FitBounds(tmin_k=300.0, tmax_k=None, pmin_bar=None, pmax_bar=None)
    table = [TablePoint(t, p, 1.0e5) for t in (400.0, 800.0, 1600.0) for p in (0.001, 1.0, 1000.0)]
    result = compare_fit_to_table(table, evaluate=_flat_fit(5.0), bounds=open_above)
    assert isinstance(result, FitError)
    assert result.points_used == 9 and result.points_outside_range == 0


def test_fewer_than_the_minimum_in_range_points_computes_nothing() -> None:
    assert MIN_POINTS_IN_RANGE == 6
    five = _grid((300.0, 500.0), (0.1, 1.0, 100.0), 1.0e5)[:5]
    short = compare_fit_to_table(five, evaluate=_flat_fit(5.0), bounds=BOUNDS)
    assert short == FitErrorNotComputed(reason="too_few_points", points_used=5, points_outside_range=0)
    six = _grid((300.0, 500.0), (0.1, 1.0, 100.0), 1.0e5)
    assert isinstance(compare_fit_to_table(six, evaluate=_flat_fit(5.0), bounds=BOUNDS), FitError)


def test_the_minimum_counts_points_inside_the_range_not_points_in_the_table() -> None:
    inside = _grid((300.0, 500.0), (0.1, 1.0), 1.0e5)  # four
    outside = [TablePoint(5000.0, p, 1.0e5) for p in (0.1, 1.0, 10.0, 100.0)]
    result = compare_fit_to_table([*inside, *outside], evaluate=_flat_fit(5.0), bounds=BOUNDS)
    assert result == FitErrorNotComputed(reason="too_few_points", points_used=4, points_outside_range=4)


def test_a_fit_that_cannot_be_evaluated_computes_nothing() -> None:
    entries = [PlogEntry(pressure_bar=1.0, a=-1.0, n=0.0, ea_kj_mol=0.0)]  # a negative rate

    def evaluate(t: float, p: float) -> float:
        return evaluate_plog(t, p, entries=entries).k

    result = compare_fit_to_table(_grid(IN_T, IN_P, 1.0e5), evaluate=evaluate, bounds=BOUNDS)
    assert isinstance(result, FitErrorNotComputed) and result.reason == "fit_not_evaluable"


def test_a_non_positive_fitted_rate_computes_nothing() -> None:
    result = compare_fit_to_table(_grid(IN_T, IN_P, 1.0e5), evaluate=lambda t, p: -1.0, bounds=BOUNDS)
    assert isinstance(result, FitErrorNotComputed) and result.reason == "fit_not_evaluable"


def test_the_scale_puts_the_fit_in_the_units_of_the_table() -> None:
    avogadro = 6.02214076e23
    table = _grid(IN_T, IN_P, 1.0e5 / avogadro)  # the same rate, per molecule
    result = compare_fit_to_table(table, evaluate=_flat_fit(5.0), bounds=BOUNDS, scale=1.0 / avogadro)
    assert isinstance(result, FitError)
    assert result.max_log10_error == pytest.approx(0.0, abs=1e-12)


def test_a_plog_fit_is_compared_through_the_shared_evaluator() -> None:
    entries = [
        PlogEntry(pressure_bar=1.0, a=1.0e13, n=0.0, ea_kj_mol=0.0),
        PlogEntry(pressure_bar=10.0, a=1.0e13, n=0.0, ea_kj_mol=0.0),
    ]

    def evaluate(t: float, p: float) -> float:
        return evaluate_plog(t, p, entries=entries).k

    table = _grid((300.0, 600.0, 1200.0), (1.0, 3.0, 10.0), 1.0e13 * 10**0.2)
    bounds = FitBounds(tmin_k=300.0, tmax_k=2000.0, pmin_bar=1.0, pmax_bar=10.0)
    result = compare_fit_to_table(table, evaluate=evaluate, bounds=bounds)
    assert isinstance(result, FitError)
    assert result.points_used == 9
    assert result.max_log10_error == pytest.approx(0.2)


# ---------------------------------------------------------------------------
# A stated error against the computed one
# ---------------------------------------------------------------------------


def _result(offset: float) -> FitError:
    table = _grid(IN_T, IN_P, 10 ** (5.0 + offset))
    result = compare_fit_to_table(table, evaluate=_flat_fit(5.0), bounds=BOUNDS)
    assert isinstance(result, FitError)
    return result


def test_a_stated_error_within_the_tolerance_of_the_computed_one_agrees() -> None:
    assert STATED_ERROR_TOLERANCE == 0.05
    computed = _result(0.30)
    assert stated_error_disagrees("max_log10_error", 0.30 + 0.04, computed.residuals) is False
    assert stated_error_disagrees("rms_log10_error", 0.30 - 0.04, computed.residuals) is False


def test_a_stated_error_beyond_the_tolerance_disagrees() -> None:
    computed = _result(0.30)
    assert stated_error_disagrees("max_log10_error", 0.01, computed.residuals) is True
    assert stated_error_disagrees("rms_log10_error", 0.90, computed.residuals) is True
    assert stated_error_disagrees("max_relative_error", 0.01, computed.residuals) is True


def test_a_large_relative_error_is_compared_as_a_ratio_not_a_fixed_gap() -> None:
    computed = _result(-math.log10(3.0))
    assert computed.max_relative_error == pytest.approx(2.0)
    assert stated_error_disagrees("max_relative_error", 2.1, computed.residuals) is False
    assert stated_error_disagrees("max_relative_error", 2.5, computed.residuals) is True
    small = _result(-math.log10(1.1))
    assert stated_error_disagrees("max_relative_error", 0.14, small.residuals) is False
    assert stated_error_disagrees("max_relative_error", 0.30, small.residuals) is True


def test_a_stated_domain_restricts_the_points_the_computed_error_is_taken_over() -> None:
    table = _grid(IN_T, IN_P, 1.0e5)
    bad = [i for i, point in enumerate(table) if point.temperature_k == 2000.0]
    for i in bad:
        table[i] = TablePoint(table[i].temperature_k, table[i].pressure_bar, 1.0e5 * 10**0.5)
    computed = compare_fit_to_table(table, evaluate=_flat_fit(5.0), bounds=BOUNDS)
    assert isinstance(computed, FitError)
    cool = {"temperature_min_k": 300.0, "temperature_max_k": 1000.0, "pressure_min_bar": 0.1, "pressure_max_bar": 100.0}
    # Over the whole range the error is 0.5; over the cool part it is 0, so a stated 0.0 agrees there only.
    assert stated_error_disagrees("max_log10_error", 0.0, computed.residuals) is True
    assert stated_error_disagrees("max_log10_error", 0.0, computed.residuals, domain=cool) is False


def test_a_stated_domain_with_too_few_computed_points_cannot_be_compared() -> None:
    computed = _result(0.30)
    tiny = {"temperature_min_k": 300.0, "temperature_max_k": 300.0, "pressure_min_bar": 0.1, "pressure_max_bar": 100.0}
    assert stated_error_disagrees("max_log10_error", 9.0, computed.residuals, domain=tiny) is None
