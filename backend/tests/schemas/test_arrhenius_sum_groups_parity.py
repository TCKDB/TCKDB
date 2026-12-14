"""The server and the shared package build the same sum groups and the same multi_plog refusal.

The groups are literals written out here, so a change to either side that moves them fails. Each test names the
mutation it kills.
"""

from __future__ import annotations

import copy
import json
import math

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from tckdb_schemas.coded_error import CodedValidationError
from tckdb_schemas.fragments.kinetics_arrhenius import (
    ArrheniusSumGroup,
    ArrheniusTerm,
    kinetics_sum_groups,
    plog_sum_groups,
)
from tckdb_schemas.fragments.kinetics_plog import (
    kinetics_sum_refusal,
    kinetics_sum_warnings,
    multi_plog_total_refusal,
)

from app.db.models.deposit_warning import DepositWarning
from app.schemas.workflows.kinetics_upload import KineticsUploadRequest, MultiArrheniusEntryUpload
from app.schemas.workflows.network_pdep_upload import NetworkKineticsIn
from app.services.upload_request_warnings import kinetics_request_warnings
from tests.api.test_api_kinetics_declarations import KINETICS, _standalone
from tests.schemas import test_kinetics_arrhenius_sum_schema as _arrhenius_cases
from tests.schemas import test_kinetics_upload_multi_plog as _plog_cases

AVOGADRO = 6.02214076e23


def _plog(index: int, pressure: float, a: float, *, units: str | None = None, n=0.0, ea=0.0) -> dict:
    entry = {"entry_index": index, "pressure_bar": pressure, "a": a, "n": n, "ea_kj_mol": ea}
    if units is not None:
        entry["a_units"] = units
    return entry


def _record(model_kind: str, **fields) -> dict:
    body = _standalone(model_kind=model_kind, **fields)
    for name in ("a", "a_units", "n", "reported_ea", "reported_ea_units"):
        body.pop(name, None)
    body.update({k: v for k, v in fields.items() if k == "a_units"})
    return {k: v for k, v in body.items() if v is not None}


_MULTI_ARRHENIUS = _record(
    "multi_arrhenius",
    a_units="cm3_mol_s",
    arrhenius_entries=[
        {"entry_index": 1, "a": 1e13, "n": 0.5, "reported_ea": 10.0, "reported_ea_units": "kcal_mol"},
        {
            "entry_index": 2,
            "a": -2e5,
            "a_units": "cm3_mol_s",
            "reported_ea": 500.0,
            "reported_ea_units": "cal_mol",
        },
        {"entry_index": 3, "a": 3e12, "n": 0.0, "reported_ea": 20000.0, "reported_ea_units": "j_mol"},
        {"entry_index": 4, "a": 4e11, "n": 1.5},
    ],
)
_MULTI_ARRHENIUS_GROUPS = [
    ArrheniusSumGroup(
        "arrhenius_entries",
        (
            ArrheniusTerm(1e13, 0.5, 10.0 * 4.184),
            ArrheniusTerm(-2e5, 0.0, 500.0 * (4.184 * 1e-3)),
            ArrheniusTerm(3e12, 0.0, 20000.0 * 1e-3),
            ArrheniusTerm(4e11, 1.5, 0.0),
        ),
        ("cm3_mol_s",) * 4,
    )
]

_PLOG = _record(
    "plog",
    a_units="per_s",
    plog_entries=[
        _plog(1, 1.0, 1e10, n=1.0, ea=5.0),
        _plog(2, 10.0, 2e10),
        _plog(3, 1.0, -3e9, units="per_s", n=0.5, ea=2.0),
    ],
)
_PLOG_GROUPS = [
    ArrheniusSumGroup(
        "plog_entries", (ArrheniusTerm(1e10, 1.0, 5.0), ArrheniusTerm(-3e9, 0.5, 2.0)), ("per_s", "per_s"), 1.0
    ),
    ArrheniusSumGroup("plog_entries", (ArrheniusTerm(2e10, 0.0, 0.0),), ("per_s",), 10.0),
]

_MULTI_PLOG = _record(
    "multi_plog",
    a_units="per_s",
    plog_terms=[
        [_plog(1, 1.0, 1e10, ea=1.0), _plog(2, 1.0, 5e9, ea=30.0), _plog(3, 10.0, 2e10, ea=1.0)],
        [_plog(1, 0.1, 1e9, n=1.0), _plog(2, 100.0, 3e9, n=1.0)],
    ],
)
_MULTI_PLOG_GROUPS = [
    ArrheniusSumGroup(
        "plog_terms[0]", (ArrheniusTerm(1e10, 0.0, 1.0), ArrheniusTerm(5e9, 0.0, 30.0)), ("per_s", "per_s"), 1.0
    ),
    ArrheniusSumGroup("plog_terms[0]", (ArrheniusTerm(2e10, 0.0, 1.0),), ("per_s",), 10.0),
    ArrheniusSumGroup("plog_terms[1]", (ArrheniusTerm(1e9, 1.0, 0.0),), ("per_s",), 0.1),
    ArrheniusSumGroup("plog_terms[1]", (ArrheniusTerm(3e9, 1.0, 0.0),), ("per_s",), 100.0),
]

CASES = [
    pytest.param(_MULTI_ARRHENIUS, _MULTI_ARRHENIUS_GROUPS, id="multi_arrhenius"),
    pytest.param(_PLOG, _PLOG_GROUPS, id="plog_repeated_pressures"),
    pytest.param(_MULTI_PLOG, _MULTI_PLOG_GROUPS, id="multi_plog_two_grids"),
]


def _request(payload: dict) -> KineticsUploadRequest:
    body = copy.deepcopy(payload)
    if body["model_kind"] in ("plog", "multi_plog"):
        reaction = body["reaction"]
        body["reaction"] = {**reaction, "reactants": reaction["reactants"][:1]}
    return KineticsUploadRequest(**body)


@pytest.mark.parametrize(("payload", "expected"), CASES)
def test_the_server_builds_the_literal_groups(payload, expected) -> None:
    """Kills a change to the grouping, the unit factor, the Ea conversion or the field labels."""
    assert _request(payload)._arrhenius_sum_groups() == expected


@pytest.mark.parametrize(("payload", "expected"), CASES)
def test_the_package_builds_the_same_groups_from_the_model_and_from_its_json(payload, expected) -> None:
    """Kills a package builder that drifts from the server's, for a model or for the dict a producer sends."""
    request = _request(payload)
    assert kinetics_sum_groups(request) == expected
    assert kinetics_sum_groups(request.model_dump(mode="json")) == expected
    assert kinetics_sum_groups(request.model_dump(mode="json")) == request._arrhenius_sum_groups()


def test_mixed_units_keep_their_own_tokens_and_the_avogadro_factor() -> None:
    """Kills a builder that converts every term by the first unit, or drops the token of one that states none."""
    entries = [
        MultiArrheniusEntryUpload(entry_index=1, a=1e-10, a_units="cm3_molecule_s", n=0.0),
        MultiArrheniusEntryUpload(entry_index=2, a=1e13, a_units="cm3_mol_s", n=0.0),
        MultiArrheniusEntryUpload(entry_index=3, a=5e12, n=0.0),
    ]
    request = KineticsUploadRequest.model_construct(
        model_kind="multi_arrhenius", a_units=None, arrhenius_entries=entries, plog_entries=[], plog_terms=[]
    )
    expected = [
        ArrheniusSumGroup(
            "arrhenius_entries",
            (ArrheniusTerm(1e-10 * AVOGADRO), ArrheniusTerm(1e13), ArrheniusTerm(5e12)),
            ("cm3_molecule_s", "cm3_mol_s", None),
        )
    ]
    assert request._arrhenius_sum_groups() == expected
    assert kinetics_sum_groups(request) == expected


def _fit(entries: list[dict]) -> NetworkKineticsIn:
    return NetworkKineticsIn(
        channel_key="c",
        model_kind="plog",
        plog={"entries": entries},
        tmin_k=300.0,
        tmax_k=2000.0,
        rate_units="cm3_mol_s",
    )


def test_a_network_plog_fit_builds_the_literal_groups_under_its_own_field() -> None:
    """Kills a network fit that loses its field label, or a package builder that ignores the fit's rate units."""
    fit = _fit(
        [
            _plog(1, 10.0, 1e13, n=1.0, ea=10.0),
            _plog(2, 10.0, 1e12, units="cm3_mol_s", n=0.5, ea=2.0),
            _plog(1, 1.0, 5e12),
        ]
    )
    expected = [
        ArrheniusSumGroup(
            "plog.entries",
            (ArrheniusTerm(1e13, 1.0, 10.0), ArrheniusTerm(1e12, 0.5, 2.0)),
            ("cm3_mol_s", "cm3_mol_s"),
            10.0,
        ),
        ArrheniusSumGroup("plog.entries", (ArrheniusTerm(5e12),), ("cm3_mol_s",), 1.0),
    ]
    assert fit._arrhenius_sum_groups() == expected
    assert plog_sum_groups(fit.plog.entries, default_units=fit.rate_units, field="plog.entries") == expected
    assert plog_sum_groups(
        fit.model_dump(mode="json")["plog"]["entries"], default_units="cm3_mol_s", field="plog.entries"
    ) == expected


@pytest.mark.parametrize("tmin_tmax", [(300.0, 2000.0), (None, None)], ids=["stated", "window"])
def test_the_multi_plog_total_refusal_is_the_one_the_server_raises(tmin_tmax) -> None:
    """Kills a package check whose message, context or range differs from the server's."""
    tmin, tmax = tmin_tmax
    terms = [[_plog(1, 1.0, 1e308, units="per_s")], [_plog(1, 1.0, 1e308, units="per_s")]]
    body = _record("multi_plog", plog_terms=terms, tmin_k=tmin, tmax_k=tmax)
    body["reaction"] = {**body["reaction"], "reactants": body["reaction"]["reactants"][:1]}
    with pytest.raises(ValidationError) as caught:
        KineticsUploadRequest(**copy.deepcopy(body))
    served = caught.value.errors()[0]["ctx"]["error"]
    assert isinstance(served, CodedValidationError)
    shared = multi_plog_total_refusal(body["plog_terms"], default_units=body.get("a_units"), tmin_k=tmin, tmax_k=tmax)
    assert shared is not None
    assert (shared.code, shared.detail, shared.context) == (served.code, served.detail, served.context)


def _served(payload: dict) -> CodedValidationError | None:
    """The refusal the request model raises for a payload, or ``None`` when it accepts it."""
    try:
        KineticsUploadRequest(**copy.deepcopy(payload))
    except ValidationError as error:
        served = error.errors()[0]["ctx"]["error"]
        assert isinstance(served, CodedValidationError), error
        return served
    return None


_mixed_units = _plog_cases._terms()
_mixed_units[1] = [
    _plog_cases._entry(1, 0.1, 3.0e6, units="m3_mol_s"),
    _plog_cases._entry(2, 100.0, 1.0e6, units="m3_mol_s"),
]
_overflow = [[_plog_cases._entry(1, 1.0, 1e308)], [_plog_cases._entry(1, 1.0, 1e308)]]

A_NOT_POSITIVE = "kinetics_arrhenius_a_not_positive"
NOT_POSITIVE = "kinetics_arrhenius_sum_not_positive"
UNITS_DIFFER = "kinetics_arrhenius_sum_units_differ"
IN_WINDOW = "kinetics_arrhenius_sum_not_positive_in_window"
NEAR_CANCELLATION = "kinetics_arrhenius_sum_near_cancellation"
SUM_CODES = {IN_WINDOW, NEAR_CANCELLATION}
_e = _plog_cases._entry


def _troe(**extra) -> dict:
    return _standalone(model_kind="troe", falloff={**_arrhenius_cases._TROE, **extra.pop("falloff", {})}, **extra)


def _plog_record(entries: list[dict], **extra) -> dict:
    body = _standalone(model_kind="plog", plog_entries=entries, **extra)
    for name in ("n", "reported_ea", "reported_ea_units", "a_units"):
        body.pop(name, None)
    if "a" not in extra:
        body.pop("a")
    return {k: v for k, v in body.items() if v is not None}


REFUSAL_CASES = [
    pytest.param(
        _plog_cases._multi(_mixed_units), "kinetics_arrhenius_sum_units_differ", "plog_terms", id="mixed_units"
    ),
    pytest.param(
        _plog_cases._multi(_overflow), "kinetics_arrhenius_sum_not_positive", "plog_terms", id="overflowing_total"
    ),
    pytest.param(
        _arrhenius_cases._multi(_arrhenius_cases._terms(-1.0e13, -2.0e12)),
        "kinetics_arrhenius_sum_not_positive",
        "arrhenius_entries",
        id="negative_sum",
    ),
    pytest.param(_plog_cases._multi(), None, None, id="valid_record"),
    # One check at a time, in the server's order.
    pytest.param(_troe(a=-1.0), A_NOT_POSITIVE, "a", id="lone_a"),
    pytest.param(_troe(falloff={"low_a": -1.0e16}), A_NOT_POSITIVE, "falloff.low_a", id="falloff_low_a"),
    pytest.param(
        _plog_record([_e(1, 1.0, 1.0e13), _e(2, 10.0, -2.0e12)]),
        A_NOT_POSITIVE,
        "plog_entries[1].a",
        id="plog_entries_lone_negative",
    ),
    pytest.param(
        _plog_record([_e(1, 1.0, 1.0e13), _e(2, 1.0, math.nan)]),
        A_NOT_POSITIVE,
        "plog_entries[1].a",
        id="plog_entries_non_finite_term",
    ),
    pytest.param(
        _plog_cases._multi([[_e(1, 1.0, 1.0e13)], [_e(1, 0.1, 1.0e12), _e(2, 10.0, 2.0e12)]]),
        None,
        None,
        id="plog_terms_one_per_pressure_is_accepted",
    ),
    pytest.param(
        _plog_cases._multi([[_e(1, 1.0, 1.0e13)], [_e(1, 0.1, -1.0e12), _e(2, 10.0, 2.0e12)]]),
        A_NOT_POSITIVE,
        "plog_terms[1][0].a",
        id="plog_terms_lone_negative",
    ),
    # Two checks would fire: the earlier one is the one served.
    pytest.param(_troe(a=-1.0, falloff={"low_a": -1.0e16}), A_NOT_POSITIVE, "a", id="a_before_low_a"),
    pytest.param(
        _plog_record([_e(1, 1.0, 1.0e13), _e(2, 10.0, -2.0e12)], a=math.nan),
        A_NOT_POSITIVE,
        "a",
        id="scalar_a_before_entries",
    ),
    pytest.param(
        _plog_record([_e(1, 1.0, 1.0e12, ea=10.0), _e(2, 1.0, -3.0e12), _e(3, 10.0, -2.0e12)]),
        A_NOT_POSITIVE,
        "plog_entries[2].a",
        id="a_rule_before_sum_sign",
    ),
    pytest.param(
        _plog_record(
            [_e(1, 1.0, 1.0e12), _e(2, 1.0, -3.0e12), _e(3, 10.0, 1.0e12), _e(4, 10.0, 1.0e12, units="cm3_molecule_s")]
        ),
        UNITS_DIFFER,
        "plog_entries",
        id="units_of_every_group_before_any_sign",
    ),
    pytest.param(
        _plog_cases._multi(
            [
                [_e(1, 1.0, 1.0e12), _e(2, 1.0, -3.0e12)],
                [_e(1, 1.0, 1.0e6, units="m3_mol_s")],
            ]
        ),
        NOT_POSITIVE,
        "plog_terms[0]",
        id="group_sum_before_multi_plog_units",
    ),
    pytest.param(
        _plog_cases._multi(
            [
                [_e(1, 1.0, 2.0e284, units="cm3_molecule_s")],
                [_e(1, 1.0, 1.5e284, units="cm3_mol_s")],
            ]
        ),
        UNITS_DIFFER,
        "plog_terms",
        id="multi_plog_units_before_total",
    ),
    pytest.param(
        _plog_cases._multi([[_e(1, 1.0, 1.0e308)], [_e(1, 1.0, 1.0e308), _e(2, 10.0, -1.0)]]),
        A_NOT_POSITIVE,
        "plog_terms[1][1].a",
        id="a_rule_before_total",
    ),
]


@pytest.mark.parametrize(("payload", "code", "field"), REFUSAL_CASES)
def test_the_package_gives_the_first_refusal_the_server_gives(payload, code, field) -> None:
    """Kills a package flow that skips a check the server runs, or runs the checks in another order."""
    served = _served(payload)
    shared = kinetics_sum_refusal(payload)
    if code is None:
        assert served is None and shared is None
        return
    assert served is not None and shared is not None
    assert (served.code, served.context["field"]) == (code, field)
    assert (shared.code, shared.detail, shared.context) == (served.code, served.detail, served.context)


def _sum_term(index: int, a: float, *, n: float = 0.0, ea: float = 0.0) -> dict:
    return {
        "entry_index": index,
        "a": a,
        "n": n,
        "reported_ea": ea,
        "reported_ea_units": "kj_mol",
        "a_units": "cm3_mol_s",
    }


def _unstated_range(body: dict) -> dict:
    return {k: v for k, v in body.items() if k not in ("tmin_k", "tmax_k")}


_PARTLY_NEGATIVE = [_sum_term(1, 1.0e13, ea=10.0), _sum_term(2, -1.0e12)]
_NEAR_CANCELLATION = [_sum_term(1, 1.0e13, n=1.0, ea=5.0), _sum_term(2, -0.9995e13, n=1.0, ea=5.0)]
_PARTLY_NEGATIVE_PRESSURE = [_e(1, 1.0, 1.0e13, ea=10.0), _e(2, 1.0, -1.0e12), _e(3, 10.0, 5.0e13)]
_PARTLY_NEGATIVE_TERM = [_e(1, 0.1, 1.0e13, ea=10.0), _e(2, 0.1, -1.0e12), _e(3, 100.0, 1.0e12)]

#: k = 1e13 exp(-10 kJ/mol / RT) - 1e12 is zero at T = 10000 / (R ln 10), the same for every partly negative sum here.
GAS_CONSTANT_J_MOL_K = 8.314462618
CROSSOVER_K = 10000.0 / (GAS_CONSTANT_J_MOL_K * math.log(10.0))
#: The reported interval is bracketed by grid points, so its end is the first grid point past the crossover.
GRID_TOLERANCE_K = 5.0


def _in_window(*, pressure_bar: float | None = None) -> dict:
    """The context of a range-less sum that is below zero from 300 K up to the crossover, then above it."""
    context = {
        "window_tmin_k": 300.0,
        "window_tmax_k": 3000.0,
        "intervals": [[300.0, CROSSOVER_K]],
    }
    if pressure_bar is not None:
        context["pressure_bar"] = pressure_bar
    return context


#: (1e13 - 0.9995e13) / 1e13 at every temperature, so the flat ratio's lowest point can be any grid point.
_NEAR_CANCELLATION_CONTEXT = {
    "temperature_k": pytest.approx(1150.0, abs=850.0),
    "ratio": pytest.approx(5.0e-4, rel=1e-6),
    "threshold": 1.0e-3,
    "tmin_k": 300.0,
    "tmax_k": 2000.0,
}

WARNING_CASES = [
    pytest.param(
        _arrhenius_cases._multi([_sum_term(1, 1.0e13), _sum_term(2, -2.0e12)]),
        [],
        id="negative_term_positive_sum",
    ),
    pytest.param(
        _unstated_range(_arrhenius_cases._multi(_PARTLY_NEGATIVE)),
        [("arrhenius_entries", IN_WINDOW, _in_window())],
        id="range_less_sum_partly_negative",
    ),
    pytest.param(
        _arrhenius_cases._multi(_NEAR_CANCELLATION),
        [("arrhenius_entries", NEAR_CANCELLATION, _NEAR_CANCELLATION_CONTEXT)],
        id="near_cancellation",
    ),
    pytest.param(
        _unstated_range(_plog_record(_PARTLY_NEGATIVE_PRESSURE)),
        [("plog_entries", IN_WINDOW, _in_window(pressure_bar=1.0))],
        id="range_less_plog_pressure_partly_negative",
    ),
    pytest.param(
        _unstated_range(
            _plog_record(
                [_e(1, 10.0, 1.0e13, ea=10.0), _e(2, 10.0, -1.0e12), _e(3, 1.0, 1.0e13, ea=10.0), _e(4, 1.0, -1.0e12)]
            )
        ),
        [
            ("plog_entries", IN_WINDOW, _in_window(pressure_bar=10.0)),
            ("plog_entries", IN_WINDOW, _in_window(pressure_bar=1.0)),
        ],
        id="plog_two_pressures_in_first_seen_order",
    ),
    pytest.param(
        _unstated_range(_plog_cases._multi([_PARTLY_NEGATIVE_PRESSURE, _PARTLY_NEGATIVE_TERM])),
        [
            ("plog_terms[0]", IN_WINDOW, _in_window(pressure_bar=1.0)),
            ("plog_terms[1]", IN_WINDOW, _in_window(pressure_bar=0.1)),
        ],
        id="multi_plog_range_less_terms",
    ),
    pytest.param(_plog_cases._multi(), [], id="multi_plog_clean"),
]


def _assert_warnings(actual, expected) -> None:
    """Each warning has the expected field, code and whole context: the same keys and values, intervals on the grid."""
    assert [(w[0], w[1]) for w in actual] == [(field, code) for field, code, _ in expected]
    for (_, _, context), (_, _, golden) in zip(actual, expected, strict=True):
        assert context.keys() == golden.keys()
        for key, value in golden.items():
            if key == "intervals":
                assert context[key] == [[pytest.approx(end, abs=GRID_TOLERANCE_K) for end in run] for run in value]
            else:
                assert context[key] == value, key


def _stored_sum_warnings(request: KineticsUploadRequest) -> list[tuple[str, str, dict]]:
    return [(w.field, w.code, w.context) for w in kinetics_request_warnings(request) if w.code in SUM_CODES]


@pytest.mark.parametrize(("payload", "expected"), WARNING_CASES)
def test_the_package_lists_the_sum_warnings_the_server_stores(payload, expected) -> None:
    """Kills a package list that differs from the literal warnings in code, field, context or order, or the server."""
    request = KineticsUploadRequest(**copy.deepcopy(payload))
    shared = kinetics_sum_warnings(payload)
    _assert_warnings(shared, expected)
    assert shared == kinetics_sum_warnings(request)
    assert shared == _stored_sum_warnings(request)


@pytest.mark.parametrize(("payload", "expected"), WARNING_CASES)
def test_the_package_lists_the_warnings_a_stored_upload_carries(
    client, db_session, stamped_scientific, payload, expected
):
    """Kills a stored, returned or listed warning whose field, code or context differs from the literal one."""
    response = client.post(KINETICS, content=json.dumps(payload), headers={"content-type": "application/json"})
    assert response.status_code == 201, response.text[:600]
    shared = kinetics_sum_warnings(payload)
    _assert_warnings(shared, expected)
    returned = [(w["field"], w["code"], w["context"]) for w in response.json()["warnings"] if w["code"] in SUM_CODES]
    _assert_warnings(returned, expected)
    rows = db_session.scalars(
        select(DepositWarning).where(DepositWarning.code.in_(SUM_CODES)).order_by(DepositWarning.id)
    )
    _assert_warnings([(row.field, row.code, row.context) for row in rows], expected)
