"""A standalone kinetics upload cannot start a determination whose only record is an additive component.

An additive component is one term of a rate that is a sum of records. Alone it is a partial rate, so the standalone
route and its job counterpart refuse one that states a determination by key; a contribution bundle states the group of
terms together and still imports it. Each test names the mutation it kills.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.api.deps import get_write_db
from app.db.models.kinetics import Kinetics, KineticsDetermination
from app.db.models.upload_job import UploadJob
from tests.api.test_api_bundle_upload_warnings import (
    SUBMIT,
    _doi_metadata,  # noqa: F401  (autouse fixture)
)
from tests.api.test_api_kinetics_declarations import KINETICS, _additive_bundle, _determination, _standalone

CODE = "kinetics_additive_component_needs_group"
JOBS = "/api/v1/jobs/kinetics"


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


def _lone_component() -> dict:
    return _standalone(determination=_determination("parts", role="additive_component"))


def test_the_standalone_route_refuses_a_component_stated_by_key(client, db_session):
    """Kills: a lone additive component stored as a record on its own."""
    response = client.post(KINETICS, json=_lone_component())

    assert response.status_code == 422, response.text[:600]
    body = response.json()
    assert body["code"] == CODE
    assert body["context"]["field"] == "determination.representation_role"
    assert (_count(db_session, Kinetics), _count(db_session, KineticsDetermination)) == (0, 0)


def test_the_job_route_refuses_it_at_enqueue_and_queues_nothing(client, db_session):
    """Kills: a job route that defers the refusal to the worker."""
    response = client.post(JOBS, json=_lone_component())

    assert response.status_code == 422, response.text[:600]
    assert response.json()["code"] == CODE
    assert _count(db_session, UploadJob) == 0


def test_a_complete_record_is_still_accepted_on_both_routes(client):
    """Kills: a refusal that catches every determination."""
    complete = _standalone(determination=_determination("whole"))
    assert client.post(KINETICS, json=complete).status_code == 201
    assert client.post(JOBS, json=_standalone(determination=_determination("whole-2"))).status_code in (201, 202)


def test_a_bundle_group_of_additive_components_still_imports(client, db_session):
    """Kills: the refusal firing on the bundle importer, which states the group of terms together."""
    response = client.post(SUBMIT, json=_additive_bundle())

    assert response.status_code in (200, 201), response.text[:800]
    rows = db_session.scalars(select(Kinetics).order_by(Kinetics.id)).all()
    assert len(rows) == 2
    assert rows[0].determination_id == rows[1].determination_id is not None
    assert {row.representation_role.value for row in rows} == {"additive_component"}
    assert _count(db_session, KineticsDetermination) == 1


def test_a_term_citing_a_determination_a_bundle_made_joins_it(client, db_session):
    """Kills: the refusal also catching a term added to an existing summed determination."""
    assert client.post(SUBMIT, json=_additive_bundle()).status_code in (200, 201)
    det = db_session.scalars(select(KineticsDetermination)).one()
    joined = _standalone(determination={"determination_ref": det.public_ref, "representation_role": "additive_component"})

    response = client.post(KINETICS, json=joined)

    assert response.status_code == 201, response.text[:600]
    assert _count(db_session, Kinetics) == 3
