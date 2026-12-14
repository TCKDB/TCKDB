"""A sum of Arrhenius terms is in one unit and is a rate over its range, on every route that takes one.

A DUPLICATE set and the entries sharing one PLOG pressure are sums. A refusal arrives as a coded 422 before any
handler work, so nothing is stored and no job is queued; a warning is stored with the record. Each test names the
mutation it kills.
"""

from __future__ import annotations

import copy
import json
import math

import pytest
from sqlalchemy import func, select

from app.api.deps import get_write_db
from app.db.models.deposit_warning import DepositWarning
from app.db.models.kinetics import Kinetics
from app.db.models.network_pdep import NetworkKinetics, NetworkSolve
from app.db.models.upload_job import UploadJob
from tests.api.test_api_bundle_upload_warnings import (
    DRY_RUN,
    SUBMIT,
    _doi_metadata,  # noqa: F401  (autouse fixture)
    _kinetics_bundle,
)
from tests.api.test_api_kinetics_declarations import BUNDLE, KINETICS, _bundle, _standalone
from tests.workflows.test_network_table import _flat_plog, _payload

NOT_POSITIVE = "kinetics_arrhenius_sum_not_positive"
UNITS_DIFFER = "kinetics_arrhenius_sum_units_differ"
IN_WINDOW = "kinetics_arrhenius_sum_not_positive_in_window"
NEAR_CANCELLATION = "kinetics_arrhenius_sum_near_cancellation"
NETWORK = "/api/v1/uploads/networks/pdep"
JOBS = {KINETICS: "/api/v1/jobs/kinetics", NETWORK: "/api/v1/jobs/network/pdep"}
JSON = {"content-type": "application/json"}
#: kJ/mol: T^2 against exp(-Ea/RT) is at its closest at 1000 K.
EA_1000_K = 2 * 8.314462618 * 1000.0 / 1000.0
#: 1e13 exp(-10 kJ/mol / RT) - 1e12 is zero at T = 10000 / (R ln 10).
CROSSOVER_K = 10000.0 / (8.314462618 * math.log(10.0))

pytestmark = pytest.mark.usefixtures("stamped_scientific")


@pytest.fixture(autouse=True)
def _write_dependency_rolls_back_a_refused_request(client, db_session):
    def write_db():
        savepoint = db_session.begin_nested()
        try:
            yield db_session
            savepoint.commit()
        except Exception:
            savepoint.rollback()
            raise

    client.app.dependency_overrides[get_write_db] = write_db
    yield
    client.app.dependency_overrides.pop(get_write_db, None)


def _count(db_session, model) -> int:
    return db_session.scalar(select(func.count()).select_from(model))


def _post(client, url: str, payload: dict):
    return client.post(url, content=json.dumps(payload), headers=JSON)


def _term(index: int, a: float, *, n: float = 0.0, ea: float = 0.0, units: str | None = "cm3_mol_s") -> dict:
    term = {"entry_index": index, "a": a, "n": n, "reported_ea": ea, "reported_ea_units": "kj_mol"}
    if units is not None:
        term["a_units"] = units
    return term


def _multi(terms: list[dict], *, record_units: str | None = None, tmin: float | None = 300.0, tmax: float | None = 2000.0) -> dict:
    """A standalone DUPLICATE record; its own A, n and Ea are not stated."""
    body = _standalone(model_kind="multi_arrhenius", arrhenius_entries=terms, tmin_k=tmin, tmax_k=tmax)
    for name in ("a", "a_units", "n", "reported_ea", "reported_ea_units"):
        del body[name]
    if record_units is not None:
        body["a_units"] = record_units
    for name, value in (("tmin_k", tmin), ("tmax_k", tmax)):
        if value is None:
            del body[name]
    return body


def _entry(index: int, pressure: float, a: float, *, n: float = 0.0, ea: float = 0.0, units: str | None = "cm3_mol_s") -> dict:
    entry = {"entry_index": index, "pressure_bar": pressure, "a": a, "n": n, "ea_kj_mol": ea}
    if units is not None:
        entry["a_units"] = units
    return entry


def _plog(entries: list[dict], *, tmin: float | None = 300.0, tmax: float | None = 2000.0) -> dict:
    body = _standalone(model_kind="plog", plog_entries=entries, tmin_k=tmin, tmax_k=tmax)
    for name in ("a", "a_units", "n", "reported_ea", "reported_ea_units"):
        del body[name]
    for name, value in (("tmin_k", tmin), ("tmax_k", tmax)):
        if value is None:
            del body[name]
    return body


def _negative_inside() -> list[dict]:
    """Positive at 300 K and 2000 K, negative around 1000 K."""
    return [_term(1, 1.0, n=2.0), _term(2, -1.3e6 * math.exp(2.0), ea=EA_1000_K)]


def _positive_with_a_negative_term() -> list[dict]:
    return [_term(1, 1.0e13), _term(2, -2.0e12)]


def _partly_negative() -> list[dict]:
    """Below zero from 300 K up to about 522 K and above it after."""
    return [_term(1, 1.0e13, ea=10.0), _term(2, -1.0e12)]


def _near_cancellation() -> list[dict]:
    return [_term(1, 1.0e13, n=1.0, ea=5.0), _term(2, -0.9995e13, n=1.0, ea=5.0)]


def _refused(response, code: str) -> dict:
    assert response.status_code == 422, response.text[:800]
    body = response.json()
    assert body["code"] == code, body
    return body


def _network(first: dict | None = None, second: dict | None = None, *, tmin: float | None = 300.0, tmax: float | None = 2000.0) -> dict:
    """A PLOG fit at 1 and 10 bar; ``first`` and ``second`` add entries at 10 bar (entry indexes 1 and 2)."""
    fit = _flat_plog()
    entries = fit["plog"]["entries"]
    if first is not None:
        entries[1] = {**entries[1], **first}
    if second is not None:
        entries.append({**entries[1], "entry_index": 2, **second})
    for name, value in (("tmin_k", tmin), ("tmax_k", tmax)):
        if value is None:
            del fit[name]
        else:
            fit[name] = value
    return _payload(fit)


def _bundle_record(body: dict) -> dict:
    bundle = _kinetics_bundle()
    record = bundle["records"]["kinetics_uploads"][0]
    for name in ("a", "a_units", "n", "reported_ea", "reported_ea_units"):
        record.pop(name, None)
    for name in ("tmin_k", "tmax_k"):
        record.pop(name, None)
    record.update({k: v for k, v in body.items() if k not in ("reaction", "workflow_tool_release")})
    return bundle


def _warning_rows(db_session, code: str) -> list[DepositWarning]:
    return list(db_session.scalars(select(DepositWarning).where(DepositWarning.code == code)))


# ---------------------------------------------------------------------------
# A sum that is not a rate over its stated range
# ---------------------------------------------------------------------------


def test_a_sum_negative_inside_its_range_is_refused_on_the_upload_route(client, db_session):
    """Kills: a judgement of the two endpoints only, which both pass; a refusal that stores the record."""
    before = _count(db_session, Kinetics)
    body = _refused(_post(client, KINETICS, _multi(_negative_inside())), NOT_POSITIVE)
    context = body["context"]
    assert context["field"] == "arrhenius_entries"
    assert context["reason"] == "not_positive" and context["range"] == "stated"
    assert 300.0 < context["temperature_k"] < 2000.0 and context["k"] < 0
    assert (context["tmin_k"], context["tmax_k"]) == (300.0, 2000.0)
    assert _count(db_session, Kinetics) == before


def test_the_job_counterpart_refuses_and_queues_nothing(client, db_session):
    """Kills: a job route that defers the check to the worker."""
    before = _count(db_session, UploadJob)
    _refused(_post(client, JOBS[KINETICS], _multi(_negative_inside())), NOT_POSITIVE)
    assert _count(db_session, UploadJob) == before


def test_a_sum_with_a_negative_term_that_is_positive_everywhere_is_accepted(client):
    """Kills: a rule that refuses any negative term."""
    response = _post(client, KINETICS, _multi(_positive_with_a_negative_term()))
    assert response.status_code == 201, response.text[:600]
    assert response.json()["warnings"] == [] or all(
        w["code"] not in (NOT_POSITIVE, IN_WINDOW, NEAR_CANCELLATION) for w in response.json()["warnings"]
    )


def test_every_term_negative_is_refused(client):
    """Kills: a sum of negative terms stored because each term alone may be negative."""
    body = _refused(_post(client, KINETICS, _multi([_term(1, -1.0e13), _term(2, -2.0e12)])), NOT_POSITIVE)
    assert body["context"]["temperature_k"] == 300.0


def test_an_all_positive_sum_that_overflows_is_refused_as_not_finite(client):
    """Kills: a rule that judges only non-positive sums; a non-finite k breaking the JSON body."""
    body = _refused(_post(client, KINETICS, _multi([_term(1, 1.0e300, n=10.0), _term(2, 1.0)])), NOT_POSITIVE)
    assert body["context"]["reason"] == "not_finite" and body["context"]["k"] == "inf"


def test_a_non_finite_term_keeps_the_a_refusal(client):
    """Kills: the sum rule running before the per-term rule."""
    body = _refused(_post(client, KINETICS, _multi([_term(1, 1.0e13), _term(2, math.nan)])), "kinetics_arrhenius_a_not_positive")
    assert body["context"]["expression"] == "term_of_sum"


# ---------------------------------------------------------------------------
# No stated range
# ---------------------------------------------------------------------------


def test_a_sum_partly_negative_over_the_window_is_stored_with_a_warning_and_no_range(client, db_session):
    """Kills: a refusal of a record with no range; an invented tmin_k and tmax_k; a warning that is not stored."""
    response = _post(client, KINETICS, _multi(_partly_negative(), tmin=None, tmax=None))
    assert response.status_code == 201, response.text[:600]
    body = response.json()
    (warning,) = [w for w in body["warnings"] if w["code"] == IN_WINDOW]
    context = warning["context"]
    assert (context["window_tmin_k"], context["window_tmax_k"]) == (300.0, 3000.0)
    ((low, high),) = context["intervals"]
    assert low == 300.0 and high == pytest.approx(CROSSOVER_K, abs=5.0)
    assert warning["field"] == "arrhenius_entries"
    row = db_session.scalar(select(Kinetics).order_by(Kinetics.id.desc()).limit(1))
    assert row.tmin_k is None and row.tmax_k is None
    (stored,) = _warning_rows(db_session, IN_WINDOW)
    assert stored.message == warning["message"] and stored.register_entry == 103
    assert (stored.record_type.value, stored.record_id) == ("kinetics", row.id)


def test_a_sum_negative_at_every_window_point_is_refused_without_a_range(client):
    """Kills: a window rule that stores a sum that is never a rate."""
    body = _refused(_post(client, KINETICS, _multi([_term(1, 1.0e12), _term(2, -1.0e13)], tmin=None, tmax=None)), NOT_POSITIVE)
    assert body["context"]["range"] == "window" and body["context"]["reason"] == "not_positive"


def test_one_stated_bound_is_not_a_range(client):
    """Kills: a half-stated range judged as stated."""
    body = _refused(_post(client, KINETICS, _multi([_term(1, 1.0e12), _term(2, -1.0e13)], tmin=300.0, tmax=None)), NOT_POSITIVE)
    assert body["context"]["range"] == "window"


# ---------------------------------------------------------------------------
# Near cancellation
# ---------------------------------------------------------------------------


def test_near_cancellation_is_stored_with_a_warning_built_from_its_values(client, db_session):
    """Kills: a refusal for a positive sum; a warning message that is not the code's sentence."""
    from tckdb_schemas.deposit_warning_messages import render_message

    response = _post(client, KINETICS, _multi(_near_cancellation()))
    assert response.status_code == 201, response.text[:600]
    (warning,) = [w for w in response.json()["warnings"] if w["code"] == NEAR_CANCELLATION]
    assert warning["message"] == render_message(NEAR_CANCELLATION, warning["context"])
    assert warning["context"]["ratio"] == pytest.approx(5e-4, rel=1e-6)
    assert len(_warning_rows(db_session, NEAR_CANCELLATION)) == 1


# ---------------------------------------------------------------------------
# Units
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("units", [("cm3_mol_s", "cm3_molecule_s"), ("cm3_mol_s", None)])
def test_terms_in_different_units_are_refused(client, units):
    """Kills: a sum of numbers in different units; an unstated unit treated as the same as a stated one."""
    terms = [_term(1, 1.0e13, units=units[0]), _term(2, 1.0e12, units=units[1])]
    body = _refused(_post(client, KINETICS, _multi(terms)), UNITS_DIFFER)
    assert body["context"]["field"] == "arrhenius_entries"
    assert sorted(body["context"]["units"]) == sorted(u or "not_stated" for u in units)


def test_a_term_that_omits_its_unit_takes_the_records(client):
    """Kills: an omitted unit counted as a different one when the record states it."""
    terms = [_term(1, 1.0e13, units="cm3_mol_s"), _term(2, 1.0e12, units=None)]
    assert _post(client, KINETICS, _multi(terms, record_units="cm3_mol_s")).status_code == 201


# ---------------------------------------------------------------------------
# PLOG pressures
# ---------------------------------------------------------------------------


def test_one_failing_pressure_refuses_the_record_and_names_it(client, db_session):
    """Kills: pressures pooled into one sum; a refusal that does not say which pressure failed."""
    entries = [
        _entry(1, 1.0, 1.0e13),
        _entry(2, 1.0, -2.0e12),
        _entry(3, 10.0, 1.0e12),
        _entry(4, 10.0, -1.0e13),
    ]
    before = _count(db_session, Kinetics)
    body = _refused(_post(client, KINETICS, _plog(entries)), NOT_POSITIVE)
    assert body["context"]["pressure_bar"] == 10.0 and body["context"]["field"] == "plog_entries"
    assert _count(db_session, Kinetics) == before


def test_a_pressure_with_a_negative_entry_and_a_positive_sum_is_accepted(client):
    """Kills: a PLOG pressure refused for holding a negative entry."""
    entries = [_entry(1, 1.0, 1.0e13), _entry(2, 1.0, -2.0e12), _entry(3, 10.0, 5.0e13)]
    assert _post(client, KINETICS, _plog(entries)).status_code == 201


def test_plog_entries_at_one_pressure_in_different_units_are_refused(client):
    """Kills: the units rule applied to DUPLICATE sets only."""
    entries = [_entry(1, 1.0, 1.0e13), _entry(2, 1.0, 1.0e12, units="cm3_molecule_s"), _entry(3, 10.0, 5.0e13)]
    body = _refused(_post(client, KINETICS, _plog(entries)), UNITS_DIFFER)
    assert body["context"]["pressure_bar"] == 1.0


def test_a_plog_pressure_partly_negative_without_a_range_warns_and_names_the_pressure(client):
    """Kills: PLOG pressures excluded from the window rule."""
    entries = [
        _entry(1, 1.0, 1.0e13, ea=10.0),
        _entry(2, 1.0, -1.0e12),
        _entry(3, 10.0, 5.0e13),
    ]
    response = _post(client, KINETICS, _plog(entries, tmin=None, tmax=None))
    assert response.status_code == 201, response.text[:600]
    (warning,) = [w for w in response.json()["warnings"] if w["code"] == IN_WINDOW]
    assert warning["context"]["pressure_bar"] == 1.0 and warning["field"] == "plog_entries"


# ---------------------------------------------------------------------------
# Network PLOG
# ---------------------------------------------------------------------------


def test_a_network_plog_pressure_that_sums_below_zero_is_refused_on_both_routes(client, db_session):
    """Kills: the rule missing from the network route or its job counterpart; a stored fit."""
    payload = _network({"a": 1.0e5}, {"a": -3.0e5})
    before = (_count(db_session, NetworkKinetics), _count(db_session, UploadJob))
    for url in (NETWORK, JOBS[NETWORK]):
        body = _refused(_post(client, url, payload), NOT_POSITIVE)
        assert body["context"]["pressure_bar"] == 10.0 and body["context"]["field"] == "plog.entries"
    assert (_count(db_session, NetworkKinetics), _count(db_session, UploadJob)) == before


def test_a_network_plog_pressure_with_a_negative_entry_and_a_positive_sum_is_accepted(client):
    """Kills: a negative network entry refused."""
    assert _post(client, NETWORK, _network({"a": 1.0e5}, {"a": -2.0e4})).status_code == 201


def test_network_plog_entries_in_different_units_are_refused(client):
    """Kills: the units rule missing from the network route."""
    body = _refused(
        _post(client, NETWORK, _network({"a": 1.0e5}, {"a": 2.0e4, "a_units": "cm3_molecule_s"})), UNITS_DIFFER
    )
    assert body["context"]["pressure_bar"] == 10.0


def test_a_network_plog_with_no_range_that_is_partly_negative_is_stored_with_a_warning(client, db_session):
    """Kills: no warning on the network route; a warning placed on the wrong field."""
    payload = _network({"a": 1.0e13, "ea_kj_mol": 10.0}, {"a": -1.0e12, "ea_kj_mol": 0.0}, tmin=None, tmax=None)
    response = _post(client, NETWORK, payload)
    assert response.status_code == 201, response.text[:600]
    (warning,) = [w for w in response.json()["warnings"] if w["code"] == IN_WINDOW]
    assert warning["field"] == "solve.channel_kinetics[0].plog"
    assert warning["context"]["pressure_bar"] == 10.0
    (stored,) = _warning_rows(db_session, IN_WINDOW)
    solve = db_session.scalar(select(NetworkSolve).order_by(NetworkSolve.id.desc()).limit(1))
    assert (stored.record_type.value, stored.record_id) == ("network_solve", solve.id)


# ---------------------------------------------------------------------------
# Contribution bundles and the computed-reaction route
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("url", [DRY_RUN, SUBMIT])
def test_a_bundle_kinetics_record_with_a_failing_sum_is_refused(client, db_session, url):
    """Kills: the bundle importer taking its kinetics records past the model rule."""
    before = _count(db_session, Kinetics)
    _refused(_post(client, url, _bundle_record(_multi(_negative_inside()))), NOT_POSITIVE)
    assert _count(db_session, Kinetics) == before


@pytest.mark.parametrize("url", [DRY_RUN, SUBMIT])
def test_a_bundle_kinetics_record_with_a_range_less_partly_negative_sum_reports_the_warning(client, url):
    """Kills: a bundle that drops the sum warning the direct route reports."""
    response = _post(client, url, _bundle_record(_multi(_partly_negative(), tmin=None, tmax=None)))
    assert response.status_code in (200, 201), response.text[:600]
    codes = [m["code"] for m in response.json()["messages"] if m["level"] == "warning"]
    assert IN_WINDOW in codes


def test_the_computed_reaction_route_still_refuses_a_sum_form_before_the_rule(client):
    """The bundle kinetics payload carries no sum, so the sum rule has nothing to judge there."""
    body = _bundle(model_kind="multi_arrhenius", arrhenius_entries=_negative_inside())
    response = _post(client, BUNDLE, body)
    assert response.status_code == 422
    payload = response.json()
    assert payload["code"] == "request_validation_error"
    assert [(e["type"], e["loc"][-1]) for e in payload["detail"]] == [("extra_forbidden", "arrhenius_entries")]


def test_a_refusal_leaves_a_copy_of_the_payload_untouched(client):
    """Kills: a validator that mutates the request it judges."""
    payload = _multi(_negative_inside())
    before = copy.deepcopy(payload)
    _refused(_post(client, KINETICS, payload), NOT_POSITIVE)
    assert payload == before
