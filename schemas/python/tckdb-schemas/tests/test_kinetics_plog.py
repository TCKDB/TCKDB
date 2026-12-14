"""The PLOG and multi_plog evaluator and the total check, shared with producers.

Each test names the mutation it kills.
"""

from __future__ import annotations

import math

import pytest

from tckdb_schemas.fragments.kinetics_arrhenius import (
    GAS_CONSTANT_J_MOL_K,
    W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE,
)
from tckdb_schemas.fragments.kinetics_plog import (
    EvaluatedKPoint,
    KineticsEvaluationError,
    PlogEntry,
    evaluate_multi_plog,
    evaluate_plog,
    kinetics_sum_refusal,
    multi_plog_total_refusal,
)

R = GAS_CONSTANT_J_MOL_K


def _entry(pressure: float, a: float, ea: float = 0.0, n: float = 0.0) -> dict:
    return {"pressure_bar": pressure, "a": a, "n": n, "ea_kj_mol": ea}


def test_a_multi_plog_total_equals_the_hand_computed_sum_of_its_terms() -> None:
    """Kills a total that interpolates the terms' entries together, or one that drops a term.

    Term one is 1e13 exp(-1) at 1000 K. Term two is 1e12 at 0.1 bar and 1e14 at 10 bar, so log-linear at 1 bar it is 1e13.
    """
    ea_one_over_e = R * 1000.0 / 1000.0
    one = [PlogEntry(1.0, 1e13, 0.0, ea_one_over_e)]
    two = [PlogEntry(0.1, 1e12, 0.0, 0.0), PlogEntry(10.0, 1e14, 0.0, 0.0)]
    point = evaluate_multi_plog(1000.0, 1.0, terms=[one, two])
    assert point.k == pytest.approx(1e13 * (1.0 + math.exp(-1.0)), rel=1e-12)
    assert point.in_range
    assert point == EvaluatedKPoint(1000.0, 1.0, point.k, True)


def test_a_repeated_pressure_is_summed_before_interpolating() -> None:
    """Kills a PLOG evaluation that keeps one entry per pressure."""
    entries = [PlogEntry(1.0, 1e10, 0.0, 0.0), PlogEntry(1.0, 3e10, 0.0, 0.0)]
    assert evaluate_plog(500.0, 1.0, entries=entries).k == pytest.approx(4e10, rel=1e-12)


def test_a_point_outside_the_table_is_flagged_and_flat() -> None:
    """Kills an extrapolation that is not flat, and an in_range that ignores pressure."""
    entries = [PlogEntry(1.0, 1e10, 0.0, 0.0), PlogEntry(10.0, 1e12, 0.0, 0.0)]
    point = evaluate_plog(500.0, 100.0, entries=entries)
    assert point.k == pytest.approx(1e12, rel=1e-12)
    assert not point.in_range


def test_a_multi_plog_with_no_terms_has_no_value() -> None:
    """Kills a total of zero for a record with nothing to evaluate."""
    with pytest.raises(KineticsEvaluationError):
        evaluate_multi_plog(500.0, 1.0, terms=[])


def test_two_terms_that_overflow_together_are_refused_with_the_server_message() -> None:
    """Kills a check that judges each term alone, and a changed message or context."""
    terms = [[_entry(1.0, 1e308)], [_entry(1.0, 1e308)]]
    refusal = multi_plog_total_refusal(terms, default_units="per_s", tmin_k=300.0, tmax_k=3000.0)
    assert refusal is not None
    assert refusal.code == W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE
    assert refusal.detail == (
        "The total of plog_terms at 1.0 bar is not finite at 300 K (k = inf); a summed rate must be finite and "
        "above zero at every temperature of its stated range 300 to 3000 K."
    )
    assert refusal.context == {
        "field": "plog_terms",
        "pressure_bar": 1.0,
        "temperature_k": 300.0,
        "k": "inf",
        "reason": "not_finite",
        "range": "stated",
        "tmin_k": 300.0,
        "tmax_k": 3000.0,
    }


def test_an_unstated_range_is_judged_on_the_window_and_says_so() -> None:
    """Kills a check that skips a record with no stated range."""
    terms = [[_entry(1.0, 1e308)], [_entry(1.0, 1e308)]]
    refusal = multi_plog_total_refusal(terms, tmin_k=None, tmax_k=None)
    assert refusal is not None
    assert refusal.context["range"] == "window"
    assert (refusal.context["tmin_k"], refusal.context["tmax_k"]) == (300.0, 3000.0)
    assert "its stated range" not in refusal.detail


def test_a_total_that_stays_finite_is_not_refused() -> None:
    """Kills a threshold that refuses a large finite total."""
    terms = [[_entry(1.0, 1e300)], [_entry(1.0, 1e300)]]
    assert multi_plog_total_refusal(terms, default_units="per_s", tmin_k=300.0, tmax_k=3000.0) is None


def test_a_term_with_no_rate_at_a_point_is_left_to_its_own_warning() -> None:
    """Kills a check that refuses where a term has no rate, which the sum's own judgement owns."""
    terms = [[_entry(1.0, 1e308)], [_entry(1.0, -1.0)]]
    assert multi_plog_total_refusal(terms, default_units="per_s", tmin_k=300.0, tmax_k=3000.0) is None


def test_the_unit_of_the_record_scales_every_term_before_the_total() -> None:
    """Kills a check that ignores the unit: 2e284 per molecule is 1.2e308 per mole and two of them overflow, and 2e284 per s does not."""
    terms = [[_entry(1.0, 2e284)], [_entry(1.0, 2e284)]]
    assert multi_plog_total_refusal(terms, default_units="per_s", tmin_k=300.0, tmax_k=3000.0) is None
    refusal = multi_plog_total_refusal(terms, default_units="cm3_molecule_s", tmin_k=300.0, tmax_k=3000.0)
    assert refusal is not None and refusal.context["k"] == "inf"
    stated = [[{**_entry(1.0, 2e284), "a_units": "cm3_molecule_s"}], [_entry(1.0, 2e284)]]
    assert multi_plog_total_refusal(stated, default_units="per_s", tmin_k=300.0, tmax_k=3000.0) is not None


@pytest.mark.parametrize("terms", [[[], [_entry(1.0, 1e10)]], [[_entry(1.0, 1e10)], []], [[], []]])
def test_an_empty_term_is_left_to_the_schema(terms) -> None:
    """Kills a check that indexes the first entry of the first term, or reads a term with no entries."""
    assert multi_plog_total_refusal(terms, default_units="per_s", tmin_k=300.0, tmax_k=3000.0) is None
    assert kinetics_sum_refusal({"model_kind": "multi_plog", "plog_terms": terms, "a_units": "per_s"}) is None


def test_the_sum_refusal_checks_the_lone_a_before_the_sums_the_units_before_the_total() -> None:
    """Kills a flow that runs the sum checks in another order than the server's."""
    mixed = [[{**_entry(1.0, 1e308), "a_units": "per_s"}], [{**_entry(1.0, 1e308), "a_units": "cm3_mol_s"}]]
    record = {"model_kind": "multi_plog", "plog_terms": mixed, "tmin_k": 300.0, "tmax_k": 3000.0}
    assert kinetics_sum_refusal(record).code == "kinetics_arrhenius_sum_units_differ"
    record["plog_terms"] = [[{**_entry(1.0, float("nan")), "a_units": "per_s"}], mixed[1]]
    assert kinetics_sum_refusal(record).code == "kinetics_arrhenius_a_not_positive"
    record["plog_terms"] = [[{**_entry(1.0, 1e308), "a_units": "per_s"}], [{**_entry(1.0, 1e308), "a_units": "per_s"}]]
    assert kinetics_sum_refusal(record).context["reason"] == "not_finite"


def test_a_lone_a_that_is_not_above_zero_is_refused_and_a_record_without_sums_is_accepted() -> None:
    """Kills a flow that skips the scalar and falloff A, or refuses a record with nothing to sum."""
    assert kinetics_sum_refusal({"model_kind": "modified_arrhenius", "a": -1.0}).context["field"] == "a"
    falloff = {"model_kind": "modified_arrhenius", "a": 1.0, "falloff": {"low_a": 0.0}}
    assert kinetics_sum_refusal(falloff).context["field"] == "falloff.low_a"
    assert kinetics_sum_refusal({"model_kind": "modified_arrhenius", "a": 1.0}) is None
