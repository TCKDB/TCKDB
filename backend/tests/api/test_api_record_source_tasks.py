"""Curator routes over the tasks a withdrawn source opens."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api.app import create_app
from app.api.deps import get_db, get_write_db
from app.db.models.common import RecordReviewStatus
from app.services.record_review import set_record_review_status
from tests._approval_sources_world import T, approve, chain_world
from tests.api.scientific._integer_id_keys import integer_id_leaks
from tests.services.test_record_source_tasks import _shared_world

URL = "/api/v1/record-source-tasks"


@pytest.fixture
def curator(login_as, _api_curator_user):
    return login_as(_api_curator_user)


@pytest.fixture
def anon_client(db_session):
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_write_db] = lambda: db_session
    with TestClient(app) as c:
        yield c


def _opened(db_session, curator):
    shared, thermos = _shared_world(db_session)
    set_record_review_status(
        db_session, record_type=T.calculation, record_id=shared.id, status=RecordReviewStatus.rejected, actor=curator
    )
    return shared, thermos


def test_anonymous_is_refused(anon_client):
    assert anon_client.get(URL).status_code == 401
    assert anon_client.post(f"{URL}/rstk_whatever/resolve").status_code == 401


def test_a_contributor_is_refused(client):
    assert client.get(URL).status_code == 403
    assert client.post(f"{URL}/rstk_whatever/resolve").status_code == 403


def test_a_curator_lists_open_tasks_by_ref(client, db_session, curator):
    shared, thermos = _opened(db_session, curator)

    response = client.get(URL)

    assert response.status_code == 200, response.text[:800]
    body = response.json()
    assert body["total"] == 2
    assert {item["record_ref"] for item in body["items"]} == {t.public_ref for t in thermos[:2]}
    assert {item["source_ref"] for item in body["items"]} == {shared.public_ref}
    item = body["items"][0]
    assert item["state"] == "open" and item["record_type"] == "thermo" and item["source_type"] == "calculation"
    assert item["source_status_at_open"] == "rejected" and item["source_status_now"] == "rejected"
    assert item["task_ref"].startswith("rstk_")
    assert item["outcome"] is None
    assert item["root_source_type"] == "calculation" and item["root_source_ref"] == shared.public_ref
    assert integer_id_leaks(body) == []


def test_a_chain_task_names_the_direct_source_and_the_root(client, db_session, curator):
    world = chain_world(db_session)
    set_record_review_status(
        db_session, record_type=T.calculation, record_id=world.freq.id, status=RecordReviewStatus.rejected, actor=curator
    )

    items = {item["record_type"]: item for item in client.get(URL).json()["items"]}

    assert set(items) == {"statmech", "thermo"}
    direct, through = items["statmech"], items["thermo"]
    assert (direct["source_type"], direct["source_ref"]) == ("calculation", world.freq.public_ref)
    assert (direct["root_source_type"], direct["root_source_ref"]) == ("calculation", world.freq.public_ref)
    assert (through["source_type"], through["source_ref"]) == ("statmech", world.statmech.public_ref)
    assert (through["root_source_type"], through["root_source_ref"]) == ("calculation", world.freq.public_ref)
    assert integer_id_leaks(items) == []


def test_the_source_status_now_follows_the_source(client, db_session, curator):
    shared, _ = _opened(db_session, curator)
    set_record_review_status(
        db_session, record_type=T.calculation, record_id=shared.id, status=RecordReviewStatus.under_review, actor=curator
    )
    approve(db_session, T.calculation, shared.id)

    items = client.get(URL).json()["items"]

    assert {i["state"] for i in items} == {"open"}
    assert {i["source_status_now"] for i in items} == {"approved"}
    assert {i["source_status_at_open"] for i in items} == {"rejected"}


def test_resolve_closes_the_task_and_is_idempotent(client, db_session, curator):
    _opened(db_session, curator)
    (first, second) = client.get(URL).json()["items"]

    resolved = client.post(f"{URL}/{first['task_ref']}/resolve", json={"outcome": "stands", "note": "source re-reviewed"})
    again = client.post(f"{URL}/{first['task_ref']}/resolve", json={"outcome": "affected", "note": "ignored"})

    assert resolved.status_code == 200, resolved.text[:800]
    assert resolved.json()["state"] == "resolved" and resolved.json()["resolution_note"] == "source re-reviewed"
    assert resolved.json()["outcome"] == "stands"
    assert resolved.json()["resolved_at"] is not None
    assert again.status_code == 200 and again.json() == resolved.json()
    assert integer_id_leaks(resolved.json()) == []
    assert [i["task_ref"] for i in client.get(URL).json()["items"]] == [second["task_ref"]]
    assert client.get(f"{URL}?state=resolved").json()["total"] == 1
    assert client.get(f"{URL}?state=all").json()["total"] == 2
    assert client.get(f"{URL}/{first['task_ref']}").json()["state"] == "resolved"


def test_resolve_without_an_outcome_is_refused(client, db_session, curator):
    _opened(db_session, curator)
    (first, _second) = client.get(URL).json()["items"]
    path = f"{URL}/{first['task_ref']}/resolve"

    assert client.post(path).status_code == 422
    assert client.post(path, json={}).status_code == 422
    assert client.post(path, json={"note": "only a note"}).status_code == 422
    assert client.post(path, json={"outcome": "maybe"}).status_code == 422
    assert client.get(f"{URL}/{first['task_ref']}").json()["state"] == "open"


def test_a_note_is_optional(client, db_session, curator):
    _opened(db_session, curator)
    (first, _second) = client.get(URL).json()["items"]

    resolved = client.post(f"{URL}/{first['task_ref']}/resolve", json={"outcome": "affected"})

    assert resolved.status_code == 200, resolved.text[:500]
    assert resolved.json()["outcome"] == "affected" and resolved.json()["resolution_note"] is None


def test_unknown_and_foreign_refs(client, db_session, curator):
    shared, _ = _opened(db_session, curator)

    unknown = client.get(f"{URL}/rstk_{'a' * 26}")
    wrong_prefix = client.get(f"{URL}/{shared.public_ref}")

    assert unknown.status_code == 404
    assert unknown.json()["code"] == "handle_not_found"
    assert wrong_prefix.status_code == 422
    assert wrong_prefix.json()["code"] == "handle_type_mismatch"
