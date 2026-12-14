"""A ``multi_plog`` record is a sum of complete PLOG tables, judged term by term and as a whole.

Each test names the mutation it kills; every refusal has an accepted neighbour built from the same helpers.
"""

from __future__ import annotations

import copy

import pytest
from pydantic import ValidationError
from tckdb_schemas.coded_error import CodedValidationError

from app.schemas.workflows.kinetics_upload import KineticsUploadRequest
from tests.api.test_api_kinetics_declarations import _standalone

NOT_POSITIVE = "kinetics_arrhenius_sum_not_positive"
A_NOT_POSITIVE = "kinetics_arrhenius_a_not_positive"
UNITS_DIFFER = "kinetics_arrhenius_sum_units_differ"
IN_WINDOW = "kinetics_arrhenius_sum_not_positive_in_window"


def _entry(
    index: int, pressure: float, a: float, *, units: str | None = "cm3_mol_s", n: float = 0.0, ea: float = 0.0
) -> dict:
    entry = {"entry_index": index, "pressure_bar": pressure, "a": a, "n": n, "ea_kj_mol": ea}
    if units is not None:
        entry["a_units"] = units
    return entry


def _terms() -> list[list[dict]]:
    """Two terms on different pressure grids."""
    return [
        [_entry(1, 1.0, 1.0e13), _entry(2, 10.0, 2.0e13)],
        [_entry(1, 0.1, 3.0e12), _entry(2, 100.0, 1.0e12)],
    ]


def _multi(
    terms: list[list[dict]] | None = None, *, tmin: float | None = 300.0, tmax: float | None = 2000.0, **extra
) -> dict:
    plog_terms = _terms() if terms is None else terms
    body = _standalone(model_kind="multi_plog", plog_terms=plog_terms, tmin_k=tmin, tmax_k=tmax)
    for name in ("a", "a_units", "n", "reported_ea", "reported_ea_units"):
        body.pop(name, None)
    body.update(extra)
    for name in [k for k, v in body.items() if v is None]:
        body.pop(name)
    return body


def _error(payload) -> BaseException:
    with pytest.raises(ValidationError) as caught:
        KineticsUploadRequest(**copy.deepcopy(payload))
    return caught.value.errors()[0]["ctx"]["error"]


def _refusal(payload) -> CodedValidationError:
    error = _error(payload)
    assert isinstance(error, CodedValidationError), error
    return error


def test_two_terms_on_different_pressure_grids_are_accepted():
    """Kills: a shared grid required of the terms; the model kind unknown to the request."""
    request = KineticsUploadRequest(**_multi())
    assert request.model_kind.value == "multi_plog"
    assert [len(term) for term in request.plog_terms] == [2, 2]
    assert request.plog_entries == []


def test_one_term_is_refused_because_it_is_a_plain_plog_record():
    """Kills: a sum of one term stored as a multi_plog record."""
    with pytest.raises(ValidationError, match="at least two"):
        KineticsUploadRequest(**_multi(_terms()[:1]))


def test_an_empty_term_is_refused():
    """Kills: a term with no entries counted toward the two."""
    with pytest.raises(ValidationError):
        KineticsUploadRequest(**_multi([_terms()[0], []]))


def test_plog_entries_on_a_multi_plog_record_are_refused():
    """Kills: the two PLOG fields mixed on one record."""
    with pytest.raises(ValidationError, match="forbids plog_entries"):
        KineticsUploadRequest(**_multi(plog_entries=_terms()[0]))


def test_plog_terms_on_another_model_kind_are_refused():
    """Kills: terms carried by a record that is not read as a sum."""
    body = _standalone(model_kind="plog", plog_entries=_terms()[0], plog_terms=_terms())
    for name in ("a", "a_units", "n", "reported_ea", "reported_ea_units"):
        body.pop(name)
    with pytest.raises(ValidationError, match="forbids plog_terms"):
        KineticsUploadRequest(**body)


def test_a_scalar_a_is_refused():
    """Kills: a record whose rate is in its terms also carrying a rate of its own."""
    with pytest.raises(ValidationError, match="must not set the scalar 'a'"):
        KineticsUploadRequest(**_multi(a=1.0e13))


def test_a_third_body_multi_plog_is_refused():
    """Kills: is_third_body raising the expected unit order of a term."""
    with pytest.raises(ValidationError, match="third-body"):
        KineticsUploadRequest(**_multi(is_third_body=True))


def test_a_reference_temperature_other_than_one_kelvin_is_refused():
    """Kills: a T0 on a record whose terms carry none."""
    with pytest.raises(ValidationError, match="t0_k must be 1"):
        KineticsUploadRequest(**_multi(t0_k=2.0))


def test_a_repeated_entry_index_inside_a_term_is_refused_but_not_across_terms():
    """Kills: entry_index unique across the record; no uniqueness inside a term."""
    inside = _terms()
    inside[0][1]["entry_index"] = 1
    with pytest.raises(ValidationError, match="unique"):
        KineticsUploadRequest(**_multi(inside))
    assert KineticsUploadRequest(**_multi())  # entry_index 1 and 2 appear in both terms


def test_a_term_unit_that_does_not_fit_the_reactions_molecularity_is_refused_naming_the_term():
    """Kills: terms not checked against the reaction's order."""
    terms = _terms()
    terms[1][0]["a_units"] = "per_s"
    with pytest.raises(ValidationError, match=r"plog_terms\[1\]\[0\]\.a_units"):
        KineticsUploadRequest(**_multi(terms))


def test_the_unit_and_the_lone_a_refusals_name_the_same_entry_by_list_position():
    """Kills: one refusal indexing an entry by its entry_index and the other by its list position."""
    unit = _terms()
    unit[1] = [_entry(5, 0.1, 3.0e12, units="per_s"), _entry(7, 100.0, 1.0e12)]
    with pytest.raises(ValidationError, match=r"plog_terms\[1\]\[0\]\.a_units"):
        KineticsUploadRequest(**_multi(unit))
    lone = _terms()
    lone[1] = [_entry(5, 0.1, -3.0e12), _entry(7, 100.0, 1.0e12)]
    assert _refusal(_multi(lone)).context["field"] == "plog_terms[1][0].a"


def test_terms_in_different_units_are_refused():
    """Kills: one unit required per pressure only, so a record sums numbers of two units."""
    terms = _terms()
    terms[1] = [_entry(1, 0.1, 3.0e6, units="m3_mol_s"), _entry(2, 100.0, 1.0e6, units="m3_mol_s")]
    error = _refusal(_multi(terms))
    assert error.code == UNITS_DIFFER and error.context["field"] == "plog_terms"
    assert error.context["units"] == ["cm3_mol_s", "m3_mol_s"]


def test_an_unstated_unit_beside_a_stated_one_across_terms_is_refused():
    """Kills: an unstated unit left out of the comparison."""
    terms = _terms()
    terms[1][0].pop("a_units")
    assert _refusal(_multi(terms)).code == UNITS_DIFFER


def test_a_pressure_group_inside_a_term_that_sums_below_zero_is_refused_naming_term_and_pressure():
    """Kills: terms' pressure groups not judged as sums; the term not named."""
    terms = _terms()
    terms[1] = [_entry(1, 0.1, 1.0e10), _entry(2, 0.1, -2.0e10), _entry(3, 100.0, 1.0e12)]
    error = _refusal(_multi(terms))
    assert error.code == NOT_POSITIVE
    assert error.context["field"] == "plog_terms[1]" and error.context["pressure_bar"] == 0.1
    assert error.context["range"] == "stated"


def test_a_pressure_group_with_a_negative_entry_and_a_positive_sum_is_accepted():
    """Kills: a negative entry inside a term's pressure group refused."""
    terms = _terms()
    terms[0] = [_entry(1, 1.0, 1.0e13), _entry(2, 1.0, -2.0e12), _entry(3, 10.0, 2.0e13)]
    assert KineticsUploadRequest(**_multi(terms))


def test_a_lone_entry_that_is_not_above_zero_is_refused_with_its_path():
    """Kills: the lone-A rule skipped for terms."""
    terms = _terms()
    terms[1][1]["a"] = -1.0e12
    error = _refusal(_multi(terms))
    assert error.code == A_NOT_POSITIVE and error.context["field"] == "plog_terms[1][1].a"


def test_entries_of_two_terms_at_one_pressure_are_not_a_sum_for_the_lone_rule():
    """Kills: pressure groups pooled across terms, which would let a negative lone entry ride on another term."""
    terms = [[_entry(1, 1.0, 1.0e13), _entry(2, 10.0, 2.0e13)], [_entry(1, 1.0, -1.0e12), _entry(2, 10.0, 1.0e12)]]
    error = _refusal(_multi(terms))
    assert error.code == A_NOT_POSITIVE and error.context["field"] == "plog_terms[1][0].a"


def test_a_total_that_is_not_finite_is_refused_although_each_term_is_finite():
    """Kills: no judgement of the record's total."""
    terms = [[_entry(1, 1.0, 1.0e308, units="per_s")], [_entry(1, 1.0, 1.0e308, units="per_s")]]
    reaction = _standalone()["reaction"]
    body = _multi(terms, reaction={**reaction, "reactants": reaction["reactants"][:1]})
    error = _refusal(body)
    assert error.code == NOT_POSITIVE
    assert error.context["field"] == "plog_terms" and error.context["reason"] == "not_finite"
    assert error.context["pressure_bar"] == 1.0
    one_term_each = [[_entry(1, 1.0, 1.0e300, units="per_s")], [_entry(1, 1.0, 1.0e300, units="per_s")]]
    assert KineticsUploadRequest(**_multi(one_term_each, reaction=body["reaction"]))


def test_a_term_partly_not_above_zero_without_a_stated_range_warns_and_names_the_term():
    """Kills: terms left out of the warnings the upload returns."""
    terms = _terms()
    terms[1] = [_entry(1, 0.1, 1.0e13, ea=10.0), _entry(2, 0.1, -1.0e12), _entry(3, 100.0, 1.0e12)]
    request = KineticsUploadRequest(**_multi(terms, tmin=None, tmax=None))
    (warning,) = [w for w in request.arrhenius_sum_warnings() if w[1] == IN_WINDOW]
    assert warning[0] == "plog_terms[1]" and warning[2]["pressure_bar"] == 0.1
    assert request.arrhenius_sum_warnings() == [warning]
