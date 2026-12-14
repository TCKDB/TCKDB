"""A ``multi_plog`` record is uploaded, stored term by term and read back as terms, on every route that takes one.

A refusal arrives as a coded 422 before any handler work, so nothing is stored. Each test names the mutation it kills.
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import func, select

from app.api.deps import get_write_db
from app.db.models.kinetics import Kinetics, KineticsPlog
from app.db.models.upload_job import UploadJob
from tests.api.test_api_bundle_upload_warnings import (
    DRY_RUN,
    SUBMIT,
    _doi_metadata,  # noqa: F401  (autouse fixture)
    _kinetics_bundle,
)
from tests.api.test_api_kinetics_arrhenius_sum import _bundle_record
from tests.api.test_api_kinetics_declarations import BUNDLE, KINETICS, _bundle, _read, _standalone

JSON = {"content-type": "application/json"}
JOBS = "/api/v1/jobs/kinetics"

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


def _entry(index: int, pressure: float, a: float, *, n: float = 0.0, ea: float = 0.0) -> dict:
    return {"entry_index": index, "pressure_bar": pressure, "a": a, "a_units": "cm3_mol_s", "n": n, "ea_kj_mol": ea}


def _terms() -> list[list[dict]]:
    """Two terms on different grids; the second is listed with its entries out of pressure order."""
    return [
        [_entry(1, 1.0, 1.0e13, n=0.5, ea=10.0), _entry(2, 10.0, 2.0e13)],
        [_entry(1, 100.0, 1.0e12), _entry(2, 0.1, 3.0e12, ea=5.0)],
    ]


def _multi(terms: list[list[dict]] | None = None, **extra) -> dict:
    body = _standalone(model_kind="multi_plog", plog_terms=_terms() if terms is None else terms, **extra)
    for name in ("a", "a_units", "n", "reported_ea", "reported_ea_units"):
        del body[name]
    return body


def _post(client, url: str, payload: dict):
    return client.post(url, content=json.dumps(payload), headers=JSON)


def _count(db_session, model) -> int:
    return db_session.scalar(select(func.count()).select_from(model))


def test_an_upload_stores_each_term_under_its_own_term_index_and_reads_back_as_terms(client, db_session):
    """Kills: terms flattened into one PLOG table, terms stored under one index, a read that drops the terms."""
    response = _post(client, KINETICS, _multi())
    assert response.status_code == 201, response.text[:800]
    row = db_session.scalars(select(Kinetics).order_by(Kinetics.id.desc()).limit(1)).one()
    assert row.model_kind.value == "multi_plog" and row.a is None
    stored = db_session.execute(
        select(KineticsPlog.term_index, KineticsPlog.entry_index, KineticsPlog.pressure_bar)
        .where(KineticsPlog.kinetics_id == row.id)
        .order_by(KineticsPlog.term_index, KineticsPlog.entry_index)
    ).all()
    assert stored == [(1, 1, 1.0), (1, 2, 10.0), (2, 1, 100.0), (2, 2, 0.1)]

    record = _read(client, row)
    assert record["model_kind"] == "multi_plog"
    assert record["plog_entries"] is None
    assert [term["term_index"] for term in record["plog_terms"]] == [1, 2]
    pressures = [[e["pressure_bar"] for e in term["entries"]] for term in record["plog_terms"]]
    assert pressures == [[1.0, 10.0], [100.0, 0.1]]
    first = record["plog_terms"][0]["entries"][0]
    assert (first["A"], first["A_units"], first["n"], first["Ea_kj_mol"]) == (1.0e13, "cm3_mol_s", 0.5, 10.0)


def test_a_plain_plog_record_reads_as_before_and_carries_no_terms(client, db_session):
    """Kills: plain PLOG entries moved under plog_terms, or stored under a later term."""
    body = _standalone(model_kind="plog", plog_entries=[_entry(1, 1.0, 1.0e13), _entry(2, 10.0, 2.0e13)])
    for name in ("a", "a_units", "n", "reported_ea", "reported_ea_units"):
        del body[name]
    assert _post(client, KINETICS, body).status_code == 201
    row = db_session.scalars(select(Kinetics).order_by(Kinetics.id.desc()).limit(1)).one()
    assert {e.term_index for e in row.plog_entries} == {0}
    record = _read(client, row)
    assert len(record["plog_entries"]) == 2 and record["plog_terms"] is None


def test_the_pressure_coverage_is_the_overlap_of_the_terms_ranges(client, db_session):
    """Kills: coverage from every entry pooled (0.1 to 100 bar), which no single term's pair of ranges supports."""
    assert _post(client, KINETICS, _multi()).status_code == 201
    row = db_session.scalars(select(Kinetics).order_by(Kinetics.id.desc()).limit(1)).one()
    base = f"/api/v1/scientific/reaction-entries/{row.reaction_entry_id}/kinetics"
    inside = client.get(base, params={"pressure_bar": 5.0}).json()["records"]
    outside = client.get(base, params={"pressure_bar": 50.0}).json()["records"]
    assert [r["pressure_coverage"]["record_pressure_min_bar"] for r in inside] == [1.0]
    assert [r["pressure_coverage"]["record_pressure_max_bar"] for r in inside] == [10.0]
    assert [r["kinetics_ref"] for r in outside if r["pressure_coverage"] is not None] == []


@pytest.mark.parametrize("url", [KINETICS, JOBS])
def test_a_refused_upload_stores_nothing_on_the_record_and_job_routes(client, db_session, url):
    """Kills: a route that skips the model rule; a refusal that leaves a job or a record behind."""
    before = (_count(db_session, Kinetics), _count(db_session, UploadJob), _count(db_session, KineticsPlog))
    response = _post(client, url, _multi(_terms()[:1]))
    assert response.status_code == 422, response.text[:600]
    assert (_count(db_session, Kinetics), _count(db_session, UploadJob), _count(db_session, KineticsPlog)) == before


def test_the_jobs_route_accepts_the_record_and_queues_one_job(client, db_session):
    """Kills: the jobs route without the model kind."""
    before = _count(db_session, UploadJob)
    response = _post(client, JOBS, _multi())
    assert response.status_code in (200, 201, 202), response.text[:600]
    assert _count(db_session, UploadJob) == before + 1


@pytest.mark.parametrize("url", [DRY_RUN, SUBMIT])
def test_a_bundle_kinetics_record_is_accepted_and_a_refused_one_is_not(client, db_session, url):
    """Kills: the bundle importer taking its kinetics records past the model."""
    before = _count(db_session, Kinetics)
    refused = _post(client, url, _bundle_record(_multi(_terms()[:1])))
    assert refused.status_code == 422, refused.text[:600]
    assert _count(db_session, Kinetics) == before
    accepted = _post(client, url, _bundle_record(_multi()))
    assert accepted.status_code in (200, 201), accepted.text[:600]


def test_the_bundle_example_record_is_the_neighbour_of_the_refusals_above(client):
    """Kills: refusals that would pass for any bundle record."""
    assert _post(client, DRY_RUN, _kinetics_bundle()).status_code in (200, 201)


def test_the_computed_reaction_route_does_not_take_a_multi_plog_record(client):
    """Kills: the computed-reaction route gaining a sum form its payload cannot carry."""
    response = _post(client, BUNDLE, _bundle(model_kind="multi_plog"))
    assert response.status_code == 422
    assert response.json()["code"] == "request_validation_error"
