"""The shared judgement of a sum of Arrhenius terms.

Each test names the mutation it kills.
"""

from __future__ import annotations

import math

import pytest
from tckdb_schemas.deposit_warning_messages import context_problems, render_message
from tckdb_schemas.fragments.kinetics_arrhenius import (
    GAS_CONSTANT_J_MOL_K,
    UNSTATED_RANGE_WINDOW_K,
    W_KINETICS_ARRHENIUS_SUM_NEAR_CANCELLATION,
    W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE,
    W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE_IN_WINDOW,
    W_KINETICS_ARRHENIUS_SUM_UNITS_DIFFER,
    ArrheniusSumGroup,
    ArrheniusTerm,
    arrhenius_sum_k,
    _intervals,
    effective_units_refusal,
    judge_arrhenius_sum,
    judge_arrhenius_sums,
    temperature_grid,
)

R = GAS_CONSTANT_J_MOL_K


def _ea_for(temperature_k: float) -> float:
    """kJ/mol at which exp(-Ea/RT) = exp(-1) at ``temperature_k``."""
    return R * temperature_k / 1000.0


def _inside_negative_pair() -> tuple[ArrheniusTerm, ArrheniusTerm]:
    """T^2 minus c exp(-Ea/RT) with Ea = 2 R (1000 K): the ratio of the two has its minimum at 1000 K."""
    ea = 2 * _ea_for(1000.0)
    return ArrheniusTerm(1.0, 2.0, 0.0), ArrheniusTerm(-1.3 * 1e6 * math.exp(2.0), 0.0, ea)


def test_the_grid_has_both_endpoints_and_equal_steps_in_inverse_temperature() -> None:
    """Kills a grid that omits an endpoint, is uniform in T, or has the wrong count."""
    grid = temperature_grid(300.0, 3000.0)
    assert len(grid) == 201
    assert grid[0] == 300.0 and grid[-1] == 3000.0
    steps = [1 / a - 1 / b for a, b in zip(grid, grid[1:], strict=False)]
    assert max(steps) - min(steps) < 1e-12 * max(steps)


def test_a_range_of_one_temperature_is_one_point() -> None:
    """Kills a grid that divides by zero or repeats the point."""
    assert temperature_grid(500.0, 500.0) == (500.0,)


def test_two_terms_negative_strictly_inside_a_stated_range_are_refused() -> None:
    """Kills a judgement that looks only at the endpoints."""
    pair = _inside_negative_pair()
    assert arrhenius_sum_k(300.0, pair) > 0 and arrhenius_sum_k(2000.0, pair) > 0
    assert arrhenius_sum_k(1000.0, pair) < 0
    judged = judge_arrhenius_sum(pair, tmin_k=300.0, tmax_k=2000.0, field="arrhenius_entries")
    assert judged.refusal is not None
    assert judged.refusal.code == W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE
    context = judged.refusal.context
    assert context["field"] == "arrhenius_entries"
    assert context["reason"] == "not_positive"
    assert context["range"] == "stated"
    assert 300.0 < context["temperature_k"] < 2000.0
    assert context["k"] == arrhenius_sum_k(context["temperature_k"], pair)
    assert "pressure_bar" not in context


def test_a_sum_with_a_negative_term_that_is_positive_everywhere_passes() -> None:
    """Kills a rule that refuses any negative term."""
    terms = (ArrheniusTerm(1e13), ArrheniusTerm(-2e12))
    judged = judge_arrhenius_sum(terms, tmin_k=300.0, tmax_k=2000.0, field="arrhenius_entries")
    assert judged.refusal is None and judged.warnings == ()


def test_a_sum_that_is_zero_at_a_stated_endpoint_is_refused() -> None:
    """Kills a tolerance: a point passes only if k is above zero."""
    terms = (ArrheniusTerm(1e13), ArrheniusTerm(-1e13))
    judged = judge_arrhenius_sum(terms, tmin_k=300.0, tmax_k=2000.0, field="f")
    assert judged.refusal is not None and judged.refusal.context["temperature_k"] == 300.0


def test_a_stated_range_with_one_bound_is_judged_on_the_window() -> None:
    """Kills treating a half-stated range as stated."""
    terms = (ArrheniusTerm(1e13), ArrheniusTerm(-2e13))
    judged = judge_arrhenius_sum(terms, tmin_k=300.0, tmax_k=None, field="f")
    assert judged.refusal is not None and judged.refusal.context["range"] == "window"


def test_a_sum_negative_over_part_of_the_window_is_kept_with_a_warning() -> None:
    """Kills a refusal where a record states no range, and a warning that omits the interval."""
    terms = (ArrheniusTerm(1e13, 0.0, 10.0), ArrheniusTerm(-1e12))
    judged = judge_arrhenius_sum(terms, tmin_k=None, tmax_k=None, field="arrhenius_entries")
    assert judged.refusal is None
    ((code, context),) = judged.warnings
    assert code == W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE_IN_WINDOW
    assert (context["window_tmin_k"], context["window_tmax_k"]) == UNSTATED_RANGE_WINDOW_K
    ((low, high),) = context["intervals"]
    assert low == 300.0 and 300.0 < high < 3000.0
    assert arrhenius_sum_k(300.0, terms) <= 0 < arrhenius_sum_k(3000.0, terms)
    assert context_problems(code, context) == []
    assert "300" in render_message(code, context) and "3000" in render_message(code, context)


def test_the_window_interval_brackets_the_true_crossing() -> None:
    """Kills an interval of the failing grid points only, which stops short of the crossing."""
    crossing = 10.0 * 1000.0 / (R * math.log(10.0))
    terms = (ArrheniusTerm(1e13, 0.0, 10.0), ArrheniusTerm(-1e12))
    ((low, high),) = judge_arrhenius_sum(terms, tmin_k=None, tmax_k=None, field="f").warnings[0][1]["intervals"]
    assert low == 300.0
    assert crossing <= high < crossing + 5.0
    assert arrhenius_sum_k(high, terms) > 0


def test_an_interval_in_the_middle_of_the_grid_is_widened_to_the_passing_points_beside_it() -> None:
    """Kills a run reported by its failing points, and a run at either end that reaches past the window."""
    grid = [100.0, 200.0, 300.0, 400.0, 500.0, 600.0]
    assert _intervals(grid, [False, False, True, True, False, False]) == [[200.0, 500.0]]
    assert _intervals(grid, [True, False, False, False, False, False]) == [[100.0, 200.0]]
    assert _intervals(grid, [False, False, False, False, True, True]) == [[400.0, 600.0]]
    assert _intervals(grid, [False, True, False, True, False, False]) == [[100.0, 300.0], [300.0, 500.0]]
    assert _intervals([300.0], [True]) == [[300.0, 300.0]]
    assert _intervals(grid, [False] * 6) == []


def test_an_interval_is_rounded_outward() -> None:
    """Kills a rounding to the nearest 0.1 K, which can move a bound into the run."""
    assert _intervals([100.04, 200.06, 300.06, 400.04], [False, True, True, False]) == [[100.0, 400.1]]


def test_a_single_point_interval_is_not_rendered_as_a_range() -> None:
    """Kills a sentence that reads 'at 300 to 300 K'."""
    context = {"window_tmin_k": 300.0, "window_tmax_k": 3000.0, "intervals": [[300.0, 300.0], [500.0, 600.0]]}
    message = render_message(W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE_IN_WINDOW, context)
    assert "at 300 K" in message and "300 to 300 K" not in message
    assert "within 500 to 600 K" in message


@pytest.mark.parametrize(
    "terms",
    [
        (ArrheniusTerm(1e13, math.inf), ArrheniusTerm(1.0)),
        (ArrheniusTerm(1e13, 0.0, -math.inf), ArrheniusTerm(1.0)),
        (ArrheniusTerm(1e13, math.nan), ArrheniusTerm(-1.0)),
        (ArrheniusTerm(-1e13, math.inf), ArrheniusTerm(1.0)),
    ],
)
def test_a_term_with_a_non_finite_exponent_or_energy_is_not_finite_not_non_positive(terms) -> None:
    """Kills the label 'not_positive' on a sum whose k is inf or nan."""
    judged = judge_arrhenius_sum(terms, tmin_k=500.0, tmax_k=2000.0, field="f")
    assert judged.refusal is not None
    assert judged.refusal.context["reason"] == "not_finite"
    assert judged.refusal.context["k"] in ("inf", "nan", "-inf")


@pytest.mark.parametrize("terms", [(ArrheniusTerm(-1e13), ArrheniusTerm(-2e12)), (ArrheniusTerm(1e12), ArrheniusTerm(-1e13))])
def test_a_sum_that_is_not_above_zero_anywhere_in_the_window_is_refused(terms) -> None:
    """Kills storing a sum that is never a rate."""
    judged = judge_arrhenius_sum(terms, tmin_k=None, tmax_k=None, field="f")
    assert judged.refusal is not None
    assert judged.refusal.context["range"] == "window" and judged.refusal.context["reason"] == "not_positive"
    assert judged.refusal.context["temperature_k"] == 300.0


def test_an_all_positive_sum_that_overflows_is_refused_as_not_finite() -> None:
    """Kills a judgement that treats only non-positive sums as failures; k reaches the context as a string."""
    terms = (ArrheniusTerm(1e300, 10.0), ArrheniusTerm(1.0))
    judged = judge_arrhenius_sum(terms, tmin_k=300.0, tmax_k=3000.0, field="f")
    assert judged.refusal is not None
    assert judged.refusal.context["reason"] == "not_finite"
    assert judged.refusal.context["k"] == "inf"


def test_an_overflow_inside_the_window_is_refused_even_where_a_range_is_not_stated() -> None:
    """Kills the window rule that stores a sum that is not finite."""
    judged = judge_arrhenius_sum((ArrheniusTerm(1e300, 10.0),), tmin_k=None, tmax_k=None, field="f")
    assert judged.refusal is not None and judged.refusal.context["reason"] == "not_finite"


def test_a_positive_sum_whose_exponential_underflows_is_not_judged_non_positive() -> None:
    """Kills a linear-arithmetic judgement."""
    terms = (ArrheniusTerm(1.0, 0.0, 2500.0), ArrheniusTerm(1.0, 0.0, 2600.0))
    assert arrhenius_sum_k(300.0, terms) == 0.0
    judged = judge_arrhenius_sum(terms, tmin_k=300.0, tmax_k=3000.0, field="f")
    assert judged.refusal is None


def test_near_cancellation_warns_and_never_refuses() -> None:
    """Kills a threshold on the wrong side and a refusal for a sum that is positive."""
    terms = (ArrheniusTerm(1e13, 1.0, 5.0), ArrheniusTerm(-0.9995e13, 1.0, 5.0))
    judged = judge_arrhenius_sum(terms, tmin_k=300.0, tmax_k=2000.0, field="f")
    assert judged.refusal is None
    ((code, context),) = judged.warnings
    assert code == W_KINETICS_ARRHENIUS_SUM_NEAR_CANCELLATION
    assert context["ratio"] == pytest.approx(5e-4, rel=1e-6)
    assert context["threshold"] == 1e-3
    assert context_problems(code, context) == []
    assert "0.001" in render_message(code, context) or "1e-03" in render_message(code, context)


def test_a_sum_above_the_near_cancellation_threshold_does_not_warn() -> None:
    """Kills a threshold that is too loose."""
    terms = (ArrheniusTerm(1e13, 1.0, 5.0), ArrheniusTerm(-0.99e13, 1.0, 5.0))
    judged = judge_arrhenius_sum(terms, tmin_k=300.0, tmax_k=2000.0, field="f")
    assert judged.refusal is None and judged.warnings == ()


def test_a_sum_that_already_carries_the_window_warning_does_not_also_warn_of_cancellation() -> None:
    """Kills two warnings for one sum."""
    terms = (ArrheniusTerm(1e13, 0.0, 10.0), ArrheniusTerm(-1e12))
    codes = [c for c, _ in judge_arrhenius_sum(terms, tmin_k=None, tmax_k=None, field="f").warnings]
    assert codes == [W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE_IN_WINDOW]


def test_a_zero_term_is_skipped_by_the_evaluation() -> None:
    """Kills a log of zero."""
    terms = (ArrheniusTerm(0.0, 1.0, 5.0), ArrheniusTerm(1e13))
    assert arrhenius_sum_k(500.0, terms) == pytest.approx(1e13)
    assert judge_arrhenius_sum(terms, tmin_k=500.0, tmax_k=500.0, field="f").refusal is None


def test_a_sum_of_only_zero_terms_is_refused() -> None:
    """Kills a sum of nothing passing."""
    judged = judge_arrhenius_sum((ArrheniusTerm(0.0), ArrheniusTerm(0.0)), tmin_k=300.0, tmax_k=500.0, field="f")
    assert judged.refusal is not None


def test_the_sum_uses_the_reference_temperature_of_its_terms() -> None:
    """Kills a sum that ignores t0_k."""
    assert arrhenius_sum_k(600.0, (ArrheniusTerm(1.0, 2.0, 0.0, 300.0),)) == pytest.approx(4.0)


@pytest.mark.parametrize(
    ("units", "refused"),
    [
        (["cm3_mol_s", "cm3_molecule_s"], True),
        (["cm3_mol_s", None], True),
        (["cm3_mol_s", "cm3_mol_s"], False),
        ([None, None], False),
        (["cm3_mol_s"], False),
    ],
)
def test_the_terms_of_one_sum_share_one_unit(units, refused) -> None:
    """Kills a units check that accepts a mixed set, or one that refuses an unstated pair."""
    refusal = effective_units_refusal(units, field="f")
    assert (refusal is not None) is refused
    if refusal is not None:
        assert refusal.code == W_KINETICS_ARRHENIUS_SUM_UNITS_DIFFER
        assert refusal.context["units"] == sorted({u or "not_stated" for u in units})


def test_plog_pressures_are_judged_one_at_a_time_and_the_refusal_names_the_pressure() -> None:
    """Kills a judgement that pools the pressures, or a refusal that does not say which one failed."""
    good = ArrheniusSumGroup("plog_entries", (ArrheniusTerm(1e13), ArrheniusTerm(-2e12)), ("a", "a"), 1.0)
    bad = ArrheniusSumGroup("plog_entries", (ArrheniusTerm(1e12), ArrheniusTerm(-1e13)), ("a", "a"), 10.0)
    judged = judge_arrhenius_sums([good, bad], tmin_k=300.0, tmax_k=2000.0)
    assert judged.refusal is not None and judged.refusal.context["pressure_bar"] == 10.0
    assert judge_arrhenius_sums([good], tmin_k=300.0, tmax_k=2000.0).refusal is None


def test_the_units_of_every_group_are_judged_before_any_sum() -> None:
    """Kills an order in which a numeric refusal hides a units refusal."""
    bad_sum = ArrheniusSumGroup("f", (ArrheniusTerm(1.0), ArrheniusTerm(-2.0)), ("a", "a"), 1.0)
    bad_units = ArrheniusSumGroup("f", (ArrheniusTerm(1.0), ArrheniusTerm(2.0)), ("a", "b"), 10.0)
    judged = judge_arrhenius_sums([bad_sum, bad_units], tmin_k=300.0, tmax_k=2000.0)
    assert judged.refusal is not None and judged.refusal.code == W_KINETICS_ARRHENIUS_SUM_UNITS_DIFFER


def test_the_warnings_of_every_group_are_returned_in_order() -> None:
    """Kills a loop that stops at the first group with a warning."""
    one = ArrheniusSumGroup("f", (ArrheniusTerm(1e13), ArrheniusTerm(-0.9995e13)), ("a", "a"), 1.0)
    two = ArrheniusSumGroup("f", (ArrheniusTerm(1e13), ArrheniusTerm(-0.9995e13)), ("a", "a"), 10.0)
    judged = judge_arrhenius_sums([one, two], tmin_k=300.0, tmax_k=2000.0)
    assert [context["pressure_bar"] for _, context in judged.warnings] == [1.0, 10.0]
