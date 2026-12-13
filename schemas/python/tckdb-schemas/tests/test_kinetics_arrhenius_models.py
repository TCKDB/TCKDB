"""The shared sign rule as the bundle fit model applies it."""

from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from tckdb_schemas.coded_error import CodedValidationError
from tckdb_schemas.fragments.kinetics_arrhenius import arrhenius_a_refusal
from tckdb_schemas.workflows.computed_reaction_upload import BundleKineticsIn


def _fit(**kwargs) -> BundleKineticsIn:
    base = {"reactant_keys": ["a"], "product_keys": ["b"], "a_units": "per_s", "n": 0.0}
    return BundleKineticsIn(**{**base, **kwargs})


@pytest.mark.parametrize(
    "a", [1e13, 1e-30, None, 0.0, -1.0, -1e13, math.nan, math.inf, -math.inf]
)
def test_bundle_fit_agrees_with_the_pure_function(a):
    """Kills: the model and the exported function disagreeing about a verdict."""
    expected = arrhenius_a_refusal(a, field="a", alone=True)
    if expected is None:
        assert _fit(a=a).a == a or a is None
        return
    with pytest.raises(ValidationError) as caught:
        _fit(a=a)
    error = caught.value.errors()[0]["ctx"]["error"]
    assert isinstance(error, CodedValidationError)
    assert error.code == expected.code
    assert error.context["reason"] == expected.context["reason"]


def test_modified_arrhenius_with_n_and_negative_a_is_refused():
    with pytest.raises(ValidationError):
        _fit(a=-1e13, n=2.5)
