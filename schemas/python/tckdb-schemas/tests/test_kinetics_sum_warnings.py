"""The sum warnings the server stores with a kinetics record, listed for producers.

Each test names the mutation it kills.
"""

from __future__ import annotations

import math

import pytest

from tckdb_schemas.fragments.kinetics_arrhenius import (
    W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE_IN_WINDOW,
)
from tckdb_schemas.fragments.kinetics_plog import (
    KineticsSumWarning,
    kinetics_sum_warnings,
)

IN_WINDOW = W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE_IN_WINDOW
#: 1e13 exp(-10 kJ/mol / RT) - 1e12 is zero at T = 10000 / (R ln 10).
CROSSOVER_K = 10000.0 / (8.314462618 * math.log(10.0))


def _term(a: float, ea: float = 0.0, n: float = 0.0) -> dict:
    return {"a": a, "n": n, "reported_ea": ea, "reported_ea_units": "kj_mol", "a_units": "cm3_mol_s"}


def _entry(pressure: float, a: float, ea: float = 0.0) -> dict:
    return {"pressure_bar": pressure, "a": a, "n": 0.0, "ea_kj_mol": ea, "a_units": "per_s"}


def _partly_negative() -> list[dict]:
    """Below zero from 300 K to about 522 K, above it after."""
    return [_term(1.0e13, ea=10.0), _term(-1.0e12)]


def _multi_arrhenius(terms: list[dict], **extra) -> dict:
    return {"model_kind": "multi_arrhenius", "arrhenius_entries": terms, **extra}


def _plog(entries: list[dict], **extra) -> dict:
    return {"model_kind": "plog", "plog_entries": entries, **extra}


def _multi_plog(terms: list[list[dict]], **extra) -> dict:
    return {"model_kind": "multi_plog", "plog_terms": terms, **extra}


def test_a_record_with_no_warning_gives_an_empty_list() -> None:
    """Kills a function that warns on any negative term instead of on the judged sum."""
    positive = _multi_arrhenius([_term(1.0e13), _term(-2.0e12)], tmin_k=300.0, tmax_k=2000.0)
    assert kinetics_sum_warnings(positive) == []
    assert kinetics_sum_warnings({"model_kind": "modified_arrhenius", "a": 1.0e13, "n": 0.5}) == []


def test_a_range_less_partly_negative_sum_warns_under_the_field_of_its_terms() -> None:
    """Kills a lost field, code or window in the context."""
    ((field, code, context),) = kinetics_sum_warnings(_multi_arrhenius(_partly_negative()))
    assert (field, code) == ("arrhenius_entries", IN_WINDOW)
    assert context["window_tmin_k"] == 300.0 and context["window_tmax_k"] == 3000.0
    ((low, high),) = context["intervals"]
    assert low == 300.0 and high == pytest.approx(CROSSOVER_K, abs=5.0)


def test_each_item_has_attributes_and_unpacks_as_three() -> None:
    """Kills a bare tuple, which a caller cannot read by name."""
    (warning,) = kinetics_sum_warnings(_multi_arrhenius(_partly_negative()))
    assert isinstance(warning, KineticsSumWarning)
    field, code, context = warning
    assert (warning.field, warning.code, warning.context) == (field, code, context)
    assert warning == (field, code, context)


def test_plog_pressures_warn_in_the_order_they_first_appear_with_their_pressure() -> None:
    """Kills a lost pressure_bar, or pressures sorted instead of kept in first-seen order."""
    entries = [
        _entry(10.0, 1.0e13, ea=10.0),
        _entry(10.0, -1.0e12),
        _entry(1.0, 1.0e13, ea=10.0),
        _entry(1.0, -1.0e12),
    ]
    warnings = kinetics_sum_warnings(_plog(entries))
    assert [(w.field, w.code, w.context["pressure_bar"]) for w in warnings] == [
        ("plog_entries", IN_WINDOW, 10.0),
        ("plog_entries", IN_WINDOW, 1.0),
    ]


def test_multi_plog_terms_warn_in_term_order() -> None:
    """Kills groups reordered, or both terms reported under one field."""
    term = [_entry(1.0, 1.0e13, ea=10.0), _entry(1.0, -1.0e12)]
    warnings = kinetics_sum_warnings(_multi_plog([term, term]))
    assert [w.field for w in warnings] == ["plog_terms[0]", "plog_terms[1]"]


def test_a_payload_and_a_model_give_the_same_list() -> None:
    """Kills a function that reads only mappings."""

    payload = _multi_arrhenius(_partly_negative())
    record = type("Record", (), {})()
    record.model_kind = "multi_arrhenius"
    record.tmin_k = record.tmax_k = None
    record.arrhenius_entries = [type("Entry", (), term)() for term in payload["arrhenius_entries"]]
    assert kinetics_sum_warnings(record) == kinetics_sum_warnings(payload)
    assert kinetics_sum_warnings(record) != []


@pytest.mark.parametrize("pressure", [1, 1.0])
def test_an_int_pressure_gives_the_same_group_as_a_float(pressure) -> None:
    """Kills a grouping that keys pressures by their type."""
    entries = [_entry(pressure, 1.0e13, ea=10.0), _entry(1.0, -1.0e12)]
    (warning,) = kinetics_sum_warnings(_plog(entries))
    assert warning.context["pressure_bar"] == 1.0
