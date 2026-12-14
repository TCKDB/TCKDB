"""A single Arrhenius expression needs a finite A > 0; a term of a sum may have any finite sign.

Every model that carries a pre-exponential factor applies the one shared rule
(``tckdb_schemas.fragments.kinetics_arrhenius``). Each test names the mutation it kills.
"""

from __future__ import annotations

import copy
import math

import pytest
from pydantic import ValidationError
from tckdb_schemas.coded_error import CodedValidationError
from tckdb_schemas.fragments.kinetics_arrhenius import arrhenius_a_refusal, summed_arrhenius_a_refusal
from tckdb_schemas.workflows.computed_reaction_upload import BundleKineticsIn

from app.schemas.workflows.kinetics_upload import KineticsUploadRequest
from app.schemas.workflows.network_pdep_upload import PlogKineticsIn
from tests.api.test_api_kinetics_declarations import _standalone

CODE = "kinetics_arrhenius_a_not_positive"
BAD = [0.0, -1.0, -1e13, math.nan, math.inf, -math.inf]
_FALLOFF = {"low_a": 1.0e30, "low_a_units": "cm6_mol2_s", "low_n": -3.0, "low_ea_kj_mol": 0.0}
_TROE = {**_FALLOFF, "troe_alpha": 0.5, "troe_t3": 100.0, "troe_t1": 1000.0, "troe_t2": 5000.0}


def _plog(*pairs: tuple[float, float]) -> list[dict]:
    return [
        {"entry_index": i, "pressure_bar": p, "a": a, "a_units": "cm3_mol_s", "n": 0.0, "ea_kj_mol": 10.0}
        for i, (p, a) in enumerate(pairs, start=1)
    ]


def _terms(*values: float) -> list[dict]:
    return [{"entry_index": i, "a": a, "a_units": "cm3_mol_s", "n": 0.0} for i, a in enumerate(values, start=1)]


def _request(**kwargs) -> dict:
    body = _standalone(**kwargs)
    for key in [k for k, v in body.items() if v is None]:
        body.pop(key)
    return body


def _refusal(model, payload) -> CodedValidationError:
    with pytest.raises(ValidationError) as caught:
        model(**copy.deepcopy(payload))
    error = caught.value.errors()[0]["ctx"]["error"]
    assert isinstance(error, CodedValidationError), caught.value
    assert error.code == CODE
    return error


def _plog_request(*pairs, **extra) -> dict:
    body = _request(model_kind="plog", plog_entries=_plog(*pairs), **extra)
    for key in ("a", "a_units", "n", "reported_ea", "reported_ea_units"):
        body.pop(key, None)
    return body


def _multi_request(*values) -> dict:
    body = _request(model_kind="multi_arrhenius", arrhenius_entries=_terms(*values))
    for key in ("a", "a_units", "n", "reported_ea", "reported_ea_units"):
        body.pop(key, None)
    return body


# ---------------------------------------------------------------------------
# One expression
# ---------------------------------------------------------------------------


def test_positive_a_is_accepted_as_before():
    assert KineticsUploadRequest(**_request()).a == 1.0e13


@pytest.mark.parametrize("a", BAD)
@pytest.mark.parametrize("kind", ["arrhenius", "modified_arrhenius"])
def test_single_expression_a_is_refused(kind, a):
    """Kills: no bound on the scalar a; non-finite let through."""
    error = _refusal(KineticsUploadRequest, _request(model_kind=kind, a=a))
    assert error.context["field"] == "a"
    assert error.context["expression"] == "single"


@pytest.mark.parametrize("a", [-1e13, 0.0])
def test_modified_arrhenius_with_a_temperature_exponent_is_still_one_expression(a):
    """Kills: the check skipped when n is not 0."""
    _refusal(KineticsUploadRequest, _request(n=2.5, a=a))


@pytest.mark.parametrize("kind", ["lindemann", "troe", "sri"])
@pytest.mark.parametrize("a", [-1e13, 0.0, math.nan])
def test_falloff_k_infinity_is_one_expression(kind, a):
    """Kills: the high-pressure limit left unchecked."""
    body = _request(model_kind=kind, a=a, falloff=_TROE, a_units="cm3_mol_s")
    error = _refusal(KineticsUploadRequest, body)
    assert error.context["field"] == "a"


@pytest.mark.parametrize("low_a", [-1e16, 0.0, math.nan, math.inf])
def test_falloff_low_pressure_limit_is_one_expression(low_a):
    """Kills: k0 left unchecked."""
    body = _request(model_kind="troe", falloff={**_TROE, "low_a": low_a})
    error = _refusal(KineticsUploadRequest, body)
    assert error.context["field"] == "falloff.low_a"


def test_falloff_with_positive_limits_is_accepted():
    request = KineticsUploadRequest(**_request(model_kind="troe", falloff=_TROE))
    assert request.falloff.low_a == 1.0e30


# ---------------------------------------------------------------------------
# Sums
# ---------------------------------------------------------------------------


def test_multi_arrhenius_with_one_negative_term_among_positives_is_accepted():
    """Kills: the sign checked on each term of a sum."""
    request = KineticsUploadRequest(**_multi_request(1.0e13, -2.0e12))
    assert [e.a for e in request.arrhenius_entries] == [1.0e13, -2.0e12]


def test_multi_arrhenius_with_every_term_negative_is_refused_as_a_sum():
    """Kills: a sum of negative terms accepted because the per-term rule lets each term have either sign."""
    with pytest.raises(ValidationError) as caught:
        KineticsUploadRequest(**_multi_request(-1.0e13, -2.0e12))
    error = caught.value.errors()[0]["ctx"]["error"]
    assert error.code == "kinetics_arrhenius_sum_not_positive"


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
def test_non_finite_term_of_a_multi_arrhenius_sum_is_refused(bad):
    """Kills: non-finite allowed on a term of a sum."""
    error = _refusal(KineticsUploadRequest, _multi_request(1.0e13, bad))
    assert error.context["field"] == "arrhenius_entries[1].a"
    assert error.context["expression"] == "term_of_sum"
    assert error.context["reason"] == "not_finite"


def test_a_one_term_multi_arrhenius_is_still_refused_by_the_two_term_rule():
    with pytest.raises(ValidationError, match="at least two"):
        KineticsUploadRequest(**_multi_request(-1.0e13))


def test_two_entries_at_one_pressure_may_have_either_sign():
    """Kills: a PLOG entry judged alone when it shares its pressure."""
    body = _plog_request((1.0, 3.8e12), (1.0, -8e11), (10.0, 1e13))
    assert len(KineticsUploadRequest(**body).plog_entries) == 3


def test_a_two_term_plog_pressure_with_a_negative_term_and_a_positive_sum_is_accepted():
    """Kills: a CHEMKIN duplicate PLOG pressure refused for holding a negative term."""
    assert KineticsUploadRequest(**_plog_request((0.01, 3.8e12), (0.01, -8e11), (0.1, 5e12)))


@pytest.mark.parametrize("a", [-1e10, 0.0])
def test_a_pressure_with_one_entry_is_one_expression(a):
    """Kills: PLOG entries unchecked."""
    error = _refusal(KineticsUploadRequest, _plog_request((1.0, 3.8e12), (1.0, 1e12), (10.0, a)))
    assert error.context["field"] == "plog_entries[2].a"
    assert error.context["expression"] == "single"


@pytest.mark.parametrize("bad", [math.nan, math.inf])
def test_non_finite_plog_entry_in_a_sum_is_refused(bad):
    error = _refusal(KineticsUploadRequest, _plog_request((1.0, 1e12), (1.0, bad)))
    assert error.context["field"] == "plog_entries[1].a"
    assert error.context["expression"] == "term_of_sum"


def test_a_scalar_main_line_a_on_a_plog_record_is_a_placeholder_not_a_rate():
    """Kills: the sign check applied to a placeholder a on PLOG."""
    body = _plog_request((1.0, 1e12), (10.0, 1e13))
    body["a"] = 0.0
    assert KineticsUploadRequest(**body).a == 0.0
    body["a"] = math.nan
    _refusal(KineticsUploadRequest, body)


def test_a_null_a_is_unchanged():
    """Kills: a null a refused under the new code instead of the existing missing-a rule."""
    body = _request()
    body.pop("a")
    with pytest.raises(ValidationError, match="requires scalar a") as caught:
        KineticsUploadRequest(**body)
    assert CODE not in str(caught.value)


# ---------------------------------------------------------------------------
# The bundle fit
# ---------------------------------------------------------------------------


def _fit(**kwargs) -> dict:
    return {"reactant_keys": ["a"], "product_keys": ["b"], "a_units": "per_s", "n": 0.0, **kwargs}


@pytest.mark.parametrize("a", BAD)
def test_bundle_fit_a_is_refused(a):
    error = _refusal(BundleKineticsIn, _fit(a=a))
    assert error.context["field"] == "a"


def test_bundle_fit_positive_or_absent_a_is_accepted():
    assert BundleKineticsIn(**_fit(a=1e13)).a == 1e13
    assert BundleKineticsIn(**_fit()).a is None


# ---------------------------------------------------------------------------
# Network PLOG
# ---------------------------------------------------------------------------


def _network_entries(*pairs: tuple[float, float]) -> dict:
    return {
        "entries": [
            {"pressure_bar": p, "a": a, "a_units": "cm3_mol_s", "n": 0.0, "ea_kj_mol": 0.0, "entry_index": i}
            for i, (p, a) in enumerate(pairs, start=1)
        ]
    }


@pytest.mark.parametrize("a", BAD)
def test_network_plog_single_entry_is_refused(a):
    """Kills: network PLOG unchecked."""
    error = _refusal(PlogKineticsIn, _network_entries((1.0, 1e5), (10.0, a)))
    assert error.context["field"] == "entries[1].a"


def test_network_plog_two_entries_at_one_pressure_may_have_either_sign():
    assert len(PlogKineticsIn(**_network_entries((1.0, 3.8e12), (1.0, -8e21), (10.0, 1e5))).entries) == 3


def test_network_plog_non_finite_in_a_sum_is_refused():
    error = _refusal(PlogKineticsIn, _network_entries((1.0, 1e5), (1.0, math.nan)))
    assert error.context["expression"] == "term_of_sum"


# ---------------------------------------------------------------------------
# The models agree with the exported function
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("a", [1e13, 0.0, -1.0, math.nan, math.inf, -math.inf, 1e-300])
def test_models_and_function_give_the_same_verdict(a):
    """Kills: a model re-implementing the rule and drifting from the exported function."""
    expected = arrhenius_a_refusal(a, field="a", alone=True)
    for model, payload in (
        (KineticsUploadRequest, _request(a=a)),
        (BundleKineticsIn, _fit(a=a)),
    ):
        if expected is None:
            model(**copy.deepcopy(payload))
        else:
            assert _refusal(model, payload).context == expected.context


@pytest.mark.parametrize(
    "pairs",
    [
        [(1.0, 1e5), (10.0, -1.0)],
        [(1.0, 1e5), (1.0, -1.0)],
        [(1.0, -1.0)],
        [(1.0, math.nan), (1.0, 2.0)],
    ],
)
def test_plog_models_and_function_give_the_same_verdict(pairs):
    expected = summed_arrhenius_a_refusal((p, f"entries[{i}].a", a) for i, (p, a) in enumerate(pairs))
    if expected is None:
        PlogKineticsIn(**_network_entries(*pairs))
    else:
        assert _refusal(PlogKineticsIn, _network_entries(*pairs)).context == expected.context
