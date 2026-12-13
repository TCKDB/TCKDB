"""A lone Arrhenius expression needs a finite A > 0, on every route that takes a rate.

The rule is judged on single expressions only: a term of a real sum may have any finite sign. A
refusal arrives as a coded 422 before any handler work, so nothing is stored and no job is queued.
Each test names the mutation it kills.
"""

from __future__ import annotations

import copy
import json
import math

import pytest
from sqlalchemy import func, select

from app.api.deps import get_write_db
from app.db.models.kinetics import Kinetics
from app.db.models.network_pdep import NetworkKinetics
from app.db.models.upload_job import UploadJob
from tests.api.test_api_bundle_upload_warnings import (
    DRY_RUN,
    SUBMIT,
    _doi_metadata,  # noqa: F401  (autouse fixture)
    _kinetics_bundle,
)
from tests.api.test_api_kinetics_declarations import BUNDLE, KINETICS, _bundle, _standalone
from tests.workflows.test_network_table import _flat_plog, _payload

CODE = "kinetics_arrhenius_a_not_positive"
NETWORK = "/api/v1/uploads/networks/pdep"
JOBS = {
    KINETICS: "/api/v1/jobs/kinetics",
    BUNDLE: "/api/v1/jobs/computed-reaction",
    NETWORK: "/api/v1/jobs/network/pdep",
}
BAD = [0.0, -1.0, -1e13]
NON_FINITE = [math.nan, math.inf, -math.inf]
JSON = {"content-type": "application/json"}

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
    """Post with ``json.dumps`` so NaN and Infinity reach the server, as a producer's raw JSON would."""
    return client.post(url, content=json.dumps(payload), headers=JSON)


def _network(a: float | None = None, *, second: float | None = None) -> dict:
    """A PLOG fit at 1 and 10 bar; ``a`` replaces the 10 bar entry, ``second`` adds a second 10 bar entry."""
    fit = _flat_plog()
    entries = fit["plog"]["entries"]
    if a is not None:
        entries[1]["a"] = a
    if second is not None:
        entries.append({**entries[1], "entry_index": 2, "a": second})
    return _payload(fit)


def _body(url: str, a: float) -> dict:
    if url == KINETICS:
        return _standalone(a=a)
    if url == BUNDLE:
        return _bundle(a=a)
    return _network(a)


def _bundle_record(a: float) -> dict:
    bundle = _kinetics_bundle()
    bundle["records"]["kinetics_uploads"][0]["a"] = a
    return bundle


def _refused(response) -> dict:
    assert response.status_code == 422, response.text[:800]
    body = response.json()
    assert body["code"] == CODE, body
    return body


ROUTES = [KINETICS, BUNDLE, NETWORK]


# ---------------------------------------------------------------------------
# Synchronous and job routes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("url", ROUTES)
@pytest.mark.parametrize("a", [*BAD, *NON_FINITE], ids=lambda a: repr(a))
def test_a_lone_expression_with_a_bad_a_is_refused_on_the_upload_route(client, db_session, url, a):
    """Kills: the rule missing from one route; a non-finite a turning the 422 into a 500."""
    models = (Kinetics, NetworkKinetics)
    before = [_count(db_session, m) for m in models]
    body = _refused(_post(client, url, _body(url, a)))
    assert body["context"]["a"] == (a if math.isfinite(a) else str(a))
    assert [_count(db_session, m) for m in models] == before


@pytest.mark.parametrize("url", ROUTES)
@pytest.mark.parametrize("a", [-1e13, math.nan], ids=lambda a: repr(a))
def test_the_job_counterpart_refuses_and_queues_nothing(client, db_session, url, a):
    """Kills: a job route that defers the check to the worker."""
    before = _count(db_session, UploadJob)
    _refused(_post(client, JOBS[url], _body(url, a)))
    assert _count(db_session, UploadJob) == before


@pytest.mark.parametrize("url", ROUTES)
def test_a_positive_a_is_accepted_on_the_upload_and_job_routes(client, url):
    """Kills: a positive A refused."""
    payload = _body(url, 1.0e13) if url != NETWORK else _network()
    assert _post(client, url, payload).status_code == 201
    assert _post(client, JOBS[url], payload).status_code in (201, 202)


def test_the_standalone_refusal_names_the_field_and_the_value(client):
    body = _refused(client.post(KINETICS, json=_standalone(a=-1.0e13)))
    assert body["context"]["field"] == "a"
    assert body["context"]["a"] == -1.0e13
    assert body["context"]["expression"] == "single"


@pytest.mark.parametrize("a", NON_FINITE, ids=lambda a: repr(a))
def test_a_non_finite_a_is_a_422_not_a_500(client, a):
    body = _refused(_post(client, KINETICS, _standalone(a=a)))
    assert body["context"]["reason"] == "not_finite"
    assert body["context"]["a"] in {"nan", "inf", "-inf"}


def test_a_modified_arrhenius_with_a_temperature_exponent_is_refused(client):
    """Kills: the check skipped when n is not 0."""
    _refused(client.post(KINETICS, json=_standalone(a=-1.0e13, n=2.5)))


def test_a_falloff_limit_with_a_negative_a_is_refused(client):
    falloff = {"low_a": -1.0e30, "low_a_units": "cm6_mol2_s", "troe_alpha": 0.5, "troe_t3": 100.0,
               "troe_t1": 1000.0, "troe_t2": 5000.0}
    body = _refused(client.post(KINETICS, json=_standalone(model_kind="troe", falloff=falloff)))
    assert body["context"]["field"] == "falloff.low_a"


def test_a_plog_pressure_with_one_negative_entry_is_refused_and_two_entries_are_a_sum(client, db_session):
    """Kills: PLOG entries judged alone when several share a pressure."""
    entries = [
        {"entry_index": 1, "pressure_bar": 1.0, "a": 3.8e12, "a_units": "cm3_mol_s", "n": 0.0, "ea_kj_mol": 10.0},
        {"entry_index": 2, "pressure_bar": 1.0, "a": -8e21, "a_units": "cm3_mol_s", "n": 0.0, "ea_kj_mol": 10.0},
        {"entry_index": 3, "pressure_bar": 10.0, "a": 1e13, "a_units": "cm3_mol_s", "n": 0.0, "ea_kj_mol": 10.0},
    ]
    base = {k: v for k, v in _standalone(model_kind="plog", plog_entries=entries).items()
            if k not in ("a", "a_units", "n", "reported_ea", "reported_ea_units")}
    assert client.post(KINETICS, json=base).status_code == 201

    lone = copy.deepcopy(base)
    lone["plog_entries"][2]["a"] = -1e13
    body = _refused(client.post(KINETICS, json=lone))
    assert body["context"]["field"] == "plog_entries[2].a"


def test_a_multi_arrhenius_sum_may_hold_a_negative_term(client):
    terms = [
        {"entry_index": 1, "a": 1.0e13, "a_units": "cm3_mol_s", "n": 0.0},
        {"entry_index": 2, "a": -2.0e12, "a_units": "cm3_mol_s", "n": 0.0},
    ]
    base = {k: v for k, v in _standalone(model_kind="multi_arrhenius", arrhenius_entries=terms).items()
            if k not in ("a", "a_units", "n", "reported_ea", "reported_ea_units")}
    assert client.post(KINETICS, json=base).status_code == 201
    base["arrhenius_entries"][1]["a"] = math.nan
    body = _refused(_post(client, KINETICS, base))
    assert body["context"]["expression"] == "term_of_sum"


# ---------------------------------------------------------------------------
# Network PLOG
# ---------------------------------------------------------------------------


def test_a_network_plog_pressure_with_two_entries_may_hold_a_negative_a(client):
    """Kills: network PLOG entries judged alone when they share a pressure."""
    assert client.post(NETWORK, json=_network(1.0e5, second=-2.0e4)).status_code == 201


def test_a_network_plog_lone_negative_entry_is_refused_with_its_path(client):
    body = _refused(client.post(NETWORK, json=_network(-1.0e5)))
    assert body["context"]["field"] == "entries[1].a"


def test_nan_in_a_network_plog_sum_is_refused(client):
    body = _refused(_post(client, NETWORK, _network(1.0e5, second=math.nan)))
    assert body["context"]["expression"] == "term_of_sum"


# ---------------------------------------------------------------------------
# Contribution bundles
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("url", [DRY_RUN, SUBMIT])
@pytest.mark.parametrize("a", [-1.0e13, 0.0, math.nan], ids=lambda a: repr(a))
def test_a_bundle_kinetics_record_with_a_bad_a_is_refused(client, db_session, url, a):
    """Kills: the bundle importer taking its kinetics records past the model rule."""
    before = _count(db_session, Kinetics)
    _refused(_post(client, url, _bundle_record(a)))
    assert _count(db_session, Kinetics) == before


@pytest.mark.parametrize("url", [DRY_RUN, SUBMIT])
def test_a_bundle_kinetics_record_with_a_positive_a_is_accepted(client, url):
    response = _post(client, url, _bundle_record(1.0e13))
    assert response.status_code in (200, 201), response.text[:600]
