"""The symmetry factor of a barrierless rate against the one its parts imply.

The worked cases are the three real runs the rule was checked against. Each test names the mutation it kills.
"""

from __future__ import annotations

import pytest

from tckdb_schemas.barrierless_symmetry import (
    BARRIERLESS_SYMMETRY_TOLERANCE,
    W_KINETICS_BARRIERLESS_SYMMETRY_FACTOR_MISMATCH,
    BarrierlessSymmetryWarning,
    barrierless_symmetry_warnings,
)
from tckdb_schemas.enums import RateTreatment

CH3_CH3_VRC = {
    "method": "vrc_tst",
    "fragment_symmetry_numbers": [6, 6],
    "identical_fragments": True,
    "facets_sampled": 1,
    "facets_total": 4,
}
CH3_H_VRC = {
    "method": "vrc_tst",
    "fragment_symmetry_numbers": [6, 1],
    "identical_fragments": False,
    "facets_sampled": 1,
    "facets_total": 2,
}
CH3_H_PST = {"method": "phase_space_theory", "fragment_symmetry_numbers": [6, 1], "identical_fragments": False}


def _warnings(case: dict, stated: float, kappa: float | None = None) -> list[BarrierlessSymmetryWarning]:
    return barrierless_symmetry_warnings(
        **case, master_equation_symmetry_factor=stated, dynamical_correction_factor=kappa
    )


@pytest.mark.parametrize(
    ("case", "stated", "kappa"),
    [
        (CH3_CH3_VRC, 18, None),
        (CH3_CH3_VRC, 21.18, 0.85),
        (CH3_H_VRC, 3, None),
        (CH3_H_PST, 6, None),
    ],
    ids=["ch3-ch3-vrc", "ch3-ch3-vrc-folded", "ch3-h-vrc", "ch3-h-pst"],
)
def test_the_value_of_a_real_run_that_matches_does_not_warn(case, stated, kappa) -> None:
    """Kills a function that warns on a correct value, or ignores the folded convention."""
    assert _warnings(case, stated, kappa) == []


@pytest.mark.parametrize(
    ("case", "stated", "product"),
    [(CH3_CH3_VRC, 72, 18), (CH3_H_VRC, 6, 3), (CH3_H_PST, 3, 6)],
    ids=["ch3-ch3-vrc", "ch3-h-vrc", "ch3-h-pst"],
)
def test_the_wrong_value_of_a_real_run_warns_with_its_context(case, stated, product) -> None:
    """Kills a lost code or context field, and a facet term applied to phase space theory."""
    ((code, context),) = _warnings(case, stated)
    assert code == W_KINETICS_BARRIERLESS_SYMMETRY_FACTOR_MISMATCH
    assert context == {
        "method": case["method"],
        "stated": float(stated),
        "product": float(product),
        "product_over_kappa": None,
        "tolerance": BARRIERLESS_SYMMETRY_TOLERANCE,
    }


def test_the_context_carries_the_product_over_kappa_when_a_factor_is_stated() -> None:
    """Kills a context that drops the folded value, or divides by the wrong thing."""
    ((_, context),) = _warnings(CH3_CH3_VRC, 72, 0.85)
    assert context["product"] == 18.0
    assert context["product_over_kappa"] == pytest.approx(18 / 0.85)


def test_the_comparison_is_relative_with_the_stated_tolerance() -> None:
    """Kills an absolute tolerance, and a tolerance that is wider or narrower than a thousandth."""
    assert _warnings(CH3_CH3_VRC, 18 * (1 + 0.9e-3)) == []
    assert len(_warnings(CH3_CH3_VRC, 18 * (1 + 1.5e-3))) == 1
    assert _warnings(CH3_H_PST, 6.004) == []
    assert len(_warnings(CH3_H_PST, 6.1)) == 1
    assert len(barrierless_symmetry_warnings(**CH3_H_PST, master_equation_symmetry_factor=6.004, tolerance=1e-4)) == 1


def test_a_method_value_or_enum_member_is_the_same() -> None:
    """Kills a function that compares the method only as an enum member."""
    case = {**CH3_H_PST, "method": RateTreatment.phase_space_theory}
    assert _warnings(case, 6) == []
    assert len(_warnings(case, 3)) == 1


def test_phase_space_theory_has_no_facet_term() -> None:
    """Kills a facet term applied to phase space theory: a stated count changes nothing."""
    with_facets = {**CH3_H_PST, "facets_sampled": 1, "facets_total": 2}
    assert _warnings(with_facets, 6) == []


@pytest.mark.parametrize(
    "case",
    [
        {**CH3_H_VRC, "facets_total": None},
        {**CH3_H_VRC, "facets_sampled": None},
        {**CH3_H_VRC, "method": "capture"},
        {**CH3_H_VRC, "fragment_symmetry_numbers": [6]},
        {**CH3_H_VRC, "fragment_symmetry_numbers": [6, 0]},
    ],
    ids=["no-total", "no-sampled", "other-method", "one-number", "zero-number"],
)
def test_a_rate_that_cannot_be_judged_does_not_warn(case) -> None:
    """Kills a warning raised for a rate whose product cannot be formed."""
    assert barrierless_symmetry_warnings(**case, master_equation_symmetry_factor=1234.0) == []
