"""A sum of Arrhenius terms is judged by the request models that carry one. Each test names the mutation it kills."""

from __future__ import annotations

import copy
import math

import pytest
from pydantic import ValidationError
from tckdb_schemas.coded_error import CodedValidationError

from app.schemas.workflows.kinetics_upload import KineticsUploadRequest
from app.schemas.workflows.network_pdep_upload import NetworkKineticsIn
from tests.api.test_api_kinetics_declarations import _standalone

NOT_POSITIVE = "kinetics_arrhenius_sum_not_positive"
UNITS_DIFFER = "kinetics_arrhenius_sum_units_differ"
IN_WINDOW = "kinetics_arrhenius_sum_not_positive_in_window"
NEAR = "kinetics_arrhenius_sum_near_cancellation"
_TROE = {"low_a": 1.0e30, "low_a_units": "cm6_mol2_s", "low_n": -3.0, "low_ea_kj_mol": 0.0,
         "troe_alpha": 0.5, "troe_t3": 100.0, "troe_t1": 1000.0, "troe_t2": 5000.0}


def _terms(*values: float, units=("cm3_mol_s", "cm3_mol_s")) -> list[dict]:
    out = []
    for i, (a, u) in enumerate(zip(values, units, strict=True), start=1):
        term = {"entry_index": i, "a": a, "n": 0.0}
        if u is not None:
            term["a_units"] = u
        out.append(term)
    return out


def _multi(terms: list[dict], **extra) -> dict:
    body = _standalone(model_kind="multi_arrhenius", arrhenius_entries=terms)
    for key in ("a", "a_units", "n", "reported_ea", "reported_ea_units"):
        body.pop(key, None)
    body.update(extra)
    for key in [k for k, v in body.items() if v is None]:
        body.pop(key)
    return body


def _refusal(model, payload) -> CodedValidationError:
    with pytest.raises(ValidationError) as caught:
        model(**copy.deepcopy(payload))
    error = caught.value.errors()[0]["ctx"]["error"]
    assert isinstance(error, CodedValidationError), caught.value
    return error


def test_a_sum_that_is_not_above_zero_is_refused_with_its_field_and_range():
    """Kills: a request model that does not judge its sum."""
    error = _refusal(KineticsUploadRequest, _multi(_terms(-1.0e13, -2.0e12)))
    assert error.code == NOT_POSITIVE
    assert error.context["field"] == "arrhenius_entries" and error.context["range"] == "stated"


def test_an_omitted_term_unit_takes_the_records_unit():
    """Kills: an omitted unit compared as a unit of its own when the record states one."""
    body = _multi(_terms(1.0e13, 1.0e12, units=("cm3_mol_s", None)), a_units="cm3_mol_s")
    assert KineticsUploadRequest(**body)


def test_an_omitted_term_unit_differs_from_a_stated_one_when_the_record_states_none():
    """Kills: unstated units ignored."""
    error = _refusal(KineticsUploadRequest, _multi(_terms(1.0e13, 1.0e12, units=("cm3_mol_s", None))))
    assert error.code == UNITS_DIFFER and error.context["units"] == ["cm3_mol_s", "not_stated"]


def test_a_term_unit_that_differs_from_the_records_is_refused():
    """Kills: the record's unit overriding a stated term unit."""
    body = _multi(_terms(1.0e13, 1.0e12, units=("cm3_mol_s", "cm3_molecule_s")), a_units="cm3_mol_s")
    assert _refusal(KineticsUploadRequest, body).code == UNITS_DIFFER


def test_terms_in_a_unit_the_whole_sum_shares_are_judged_in_it():
    """Kills: a sum with a molecule-based unit refused as mixed, or its units not compared."""
    terms = _terms(1.0e13, -1.0e-11, units=("cm3_mol_s", "cm3_molecule_s"))
    body = _multi(terms)
    assert _refusal(KineticsUploadRequest, body).code == UNITS_DIFFER
    same = _multi(_terms(1.0e13, -1.0e-11, units=("cm3_molecule_s", "cm3_molecule_s")))
    assert KineticsUploadRequest(**same)


def test_a_non_finite_term_keeps_the_a_refusal_code():
    """Kills: the sum rule declared ahead of the per-term rule."""
    error = _refusal(KineticsUploadRequest, _multi(_terms(1.0e13, math.nan)))
    assert error.code == "kinetics_arrhenius_a_not_positive"


def test_a_converted_activation_energy_is_part_of_the_sum():
    """Kills: reported_ea ignored: with Ea in cal/mol the second term is far smaller at 300 K."""
    terms = _terms(1.0e13, -1.0e13)
    terms[1].update({"reported_ea": 20.0, "reported_ea_units": "kcal_mol"})
    assert KineticsUploadRequest(**_multi(terms))


def test_a_falloff_record_is_not_judged():
    """Kills: the sum rule applied to a record that carries no sum."""
    body = _standalone(model_kind="troe", falloff=_TROE)
    assert KineticsUploadRequest(**body).arrhenius_sum_warnings() == []


def test_warnings_name_their_group_field():
    """Kills: a window warning without the field of its terms."""
    terms = _terms(1.0e13, -1.0e12)
    terms[0].update({"reported_ea": 10.0, "reported_ea_units": "kj_mol"})
    request = KineticsUploadRequest(**_multi(terms, tmin_k=None, tmax_k=None))
    ((field, code, context),) = request.arrhenius_sum_warnings()
    assert (field, code) == ("arrhenius_entries", IN_WINDOW)
    assert context["window_tmin_k"] == 300.0


def _fit(entries: list[dict], **extra) -> dict:
    return {
        "channel_key": "c",
        "model_kind": "plog",
        "plog": {"entries": entries},
        "tmin_k": 300.0,
        "tmax_k": 2000.0,
        "rate_units": "cm3_mol_s",
        **extra,
    }


def _entry(pressure: float, a: float, index: int = 1, **extra) -> dict:
    return {"pressure_bar": pressure, "a": a, "n": 0.0, "ea_kj_mol": 0.0, "entry_index": index, **extra}


def test_a_network_plog_pressure_is_judged_on_the_fits_range():
    """Kills: the network fit left out of the rule; a refusal that omits the pressure."""
    error = _refusal(NetworkKineticsIn, _fit([_entry(1.0, 1.0e5), _entry(10.0, 1.0e5), _entry(10.0, -3.0e5, 2)]))
    assert error.code == NOT_POSITIVE and error.context["pressure_bar"] == 10.0
    assert error.context["field"] == "plog.entries"


def test_a_network_plog_entry_without_a_unit_takes_the_fits_rate_units():
    """Kills: the fit's rate_units ignored."""
    assert NetworkKineticsIn(**_fit([_entry(10.0, 1.0e5), _entry(10.0, 1.0e4, 2, a_units="cm3_mol_s")]))
    error = _refusal(
        NetworkKineticsIn, _fit([_entry(10.0, 1.0e5), _entry(10.0, 1.0e4, 2, a_units="cm3_molecule_s")])
    )
    assert error.code == UNITS_DIFFER


def test_a_network_fit_without_a_range_reports_the_window_warning():
    """Kills: warnings missing from the network fit."""
    fit = _fit(
        [_entry(10.0, 1.0e13, ea_kj_mol=10.0), _entry(10.0, -1.0e12, 2)], tmin_k=None, tmax_k=None
    )
    ((code, context),) = NetworkKineticsIn(**fit).arrhenius_sum_warnings()
    assert code == IN_WINDOW and context["pressure_bar"] == 10.0
