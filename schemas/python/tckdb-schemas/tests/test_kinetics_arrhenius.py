"""The sign rule on an Arrhenius pre-exponential factor, as producers can run it before sending."""

from __future__ import annotations

import math

import pytest

from tckdb_schemas.fragments.kinetics_arrhenius import (
    W_KINETICS_ARRHENIUS_A_NOT_POSITIVE,
    arrhenius_a_refusal,
    summed_arrhenius_a_refusal,
)

CODE = "kinetics_arrhenius_a_not_positive"


@pytest.mark.parametrize(
    ("a", "alone", "refused", "reason"),
    [
        (None, True, False, None),
        (None, False, False, None),
        (1e13, True, False, None),
        (1e-30, True, False, None),
        (0.0, True, True, "not_positive"),
        (-0.0, True, True, "not_positive"),
        (-1.0, True, True, "not_positive"),
        (-1e13, True, True, "not_positive"),
        (math.nan, True, True, "not_finite"),
        (math.inf, True, True, "not_finite"),
        (-math.inf, True, True, "not_finite"),
        (0.0, False, False, None),
        (-1.0, False, False, None),
        (math.nan, False, True, "not_finite"),
        (math.inf, False, True, "not_finite"),
        (-math.inf, False, True, "not_finite"),
    ],
)
def test_single_value_verdicts(a, alone, refused, reason):
    """Kills: the sign test applied to a term of a sum; non-finite let through on any term."""
    refusal = arrhenius_a_refusal(a, field="a", alone=alone)
    assert (refusal is not None) is refused
    if refusal is not None:
        assert refusal.code == CODE == W_KINETICS_ARRHENIUS_A_NOT_POSITIVE
        assert refusal.context["reason"] == reason
        assert refusal.context["field"] == "a"
        assert refusal.context["expression"] == ("single" if alone else "term_of_sum")
        assert set(refusal.context) == {"field", "a", "expression", "reason"}


@pytest.mark.parametrize(("a", "text"), [(math.nan, "nan"), (math.inf, "inf"), (-math.inf, "-inf")])
def test_a_non_finite_value_is_carried_as_text_so_the_body_stays_json(a, text):
    """Kills: a float inf/nan in the context breaking the 422 body."""
    assert arrhenius_a_refusal(a, field="a", alone=True).context["a"] == text


def test_the_value_is_never_changed():
    """Kills: abs() or clamping inside the rule."""
    assert arrhenius_a_refusal(-2.5, field="a", alone=True).context["a"] == -2.5


def test_a_positive_value_in_a_sum_is_fine():
    assert arrhenius_a_refusal(3.0, field="a", alone=False) is None


def test_two_terms_at_one_point_are_a_sum_of_any_finite_sign():
    """Kills: the sum evaluated, or the sign checked per term."""
    terms = [(1.0, "p[0]", 3.8e12), (1.0, "p[1]", -8e21), (10.0, "p[2]", 1e13)]
    assert summed_arrhenius_a_refusal(terms) is None


def test_a_point_with_one_term_is_a_single_expression():
    """Kills: every term treated as part of a sum."""
    refusal = summed_arrhenius_a_refusal([(1.0, "p[0]", 1e13), (10.0, "p[1]", -1e10)])
    assert refusal is not None
    assert refusal.context["field"] == "p[1]"
    assert refusal.context["expression"] == "single"


def test_non_finite_in_a_sum_is_refused_and_named():
    refusal = summed_arrhenius_a_refusal([(1.0, "p[0]", 1e13), (1.0, "p[1]", math.nan)])
    assert refusal is not None
    assert refusal.code == CODE
    assert refusal.context["field"] == "p[1]"
    assert refusal.context["expression"] == "term_of_sum"
    assert refusal.context["reason"] == "not_finite"


def test_a_lone_group_of_one_with_zero_is_refused():
    refusal = summed_arrhenius_a_refusal([("all", "arrhenius_entries[0].a", 0.0)])
    assert refusal is not None and refusal.context["reason"] == "not_positive"


def test_the_first_refusal_in_input_order_is_returned():
    refusal = summed_arrhenius_a_refusal([(1.0, "p[0]", -1.0), (2.0, "p[1]", -2.0)])
    assert refusal.context["field"] == "p[0]"


def test_an_empty_input_is_not_refused():
    assert summed_arrhenius_a_refusal([]) is None


def test_none_terms_are_skipped():
    assert summed_arrhenius_a_refusal([(1.0, "p[0]", None)]) is None
