"""``GET /record-reviews/{record_type}/{record_id}/events``: a record's review history, oldest first."""

from __future__ import annotations

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from app.services.record_review import ensure_record_review
from tests.services.scientific_read._factories import make_species, make_species_entry, make_thermo_scalar

T = SubmissionRecordType
EVENT_KEYS = {"event_kind", "from_status", "to_status", "actor_user_id", "note", "created_at"}


def _events(client, record_type: str, record_id: int):
    return client.get(f"/api/v1/record-reviews/{record_type}/{record_id}/events")


def _thermo(session):
    return make_thermo_scalar(session, species_entry=make_species_entry(session, make_species(session)))


def test_a_check_is_listed_as_the_last_event(client, db_session, login_as, _api_curator_user):
    thermo = _thermo(db_session)
    login_as(_api_curator_user)
    checked = client.post(f"/api/v1/record-reviews/thermo/{thermo.id}/check", json={"note": "values match the paper"})
    assert checked.status_code == 200, checked.text

    response = _events(client, "thermo", thermo.id)

    assert response.status_code == 200, response.text
    events = response.json()
    assert events[-1]["event_kind"] == "checked"
    assert events[-1]["actor_user_id"] == _api_curator_user
    assert events[-1]["note"] == "values match the paper"
    assert events[-1]["from_status"] is None and events[-1]["to_status"] is None


def test_a_status_change_carries_both_statuses(client, db_session, login_as, _api_curator_user):
    thermo = _thermo(db_session)
    ensure_record_review(db_session, record_type=T.thermo, record_id=thermo.id)
    db_session.flush()
    login_as(_api_curator_user)
    changed = client.patch(
        f"/api/v1/record-reviews/thermo/{thermo.id}", json={"status": "under_review", "note": "looking"}
    )
    assert changed.status_code == 200, changed.text

    events = _events(client, "thermo", thermo.id).json()

    change = [event for event in events if event["event_kind"] == "status_change"]
    assert len(change) == 1
    assert (change[0]["from_status"], change[0]["to_status"]) == (
        RecordReviewStatus.not_reviewed.value,
        RecordReviewStatus.under_review.value,
    )
    assert change[0]["note"] == "looking"


def test_events_are_oldest_first_and_expose_no_other_keys(client, db_session, login_as, _api_curator_user):
    thermo = _thermo(db_session)
    login_as(_api_curator_user)
    for note in ("first", "second"):
        assert client.post(f"/api/v1/record-reviews/thermo/{thermo.id}/check", json={"note": note}).status_code == 200

    events = _events(client, "thermo", thermo.id).json()

    assert [event["note"] for event in events if event["event_kind"] == "checked"] == ["first", "second"]
    assert all(set(event) == EVENT_KEYS for event in events)
    assert [event["created_at"] for event in events] == sorted(event["created_at"] for event in events)


def test_a_record_with_no_review_row_has_no_events(client, db_session, login_as, _api_curator_user):
    thermo = _thermo(db_session)
    login_as(_api_curator_user)

    response = _events(client, "thermo", thermo.id)

    assert (response.status_code, response.json()) == (200, [])


def test_paging_applies(client, db_session, login_as, _api_curator_user):
    thermo = _thermo(db_session)
    login_as(_api_curator_user)
    for _ in range(2):
        assert client.post(f"/api/v1/record-reviews/thermo/{thermo.id}/check").status_code == 200

    page = client.get(f"/api/v1/record-reviews/thermo/{thermo.id}/events", params={"skip": 1, "limit": 1})

    assert page.status_code == 200
    assert [event["event_kind"] for event in page.json()] == ["checked"]


def test_events_are_refused_for_a_plain_user(client, db_session, login_as, _api_test_user):
    thermo = _thermo(db_session)
    login_as(_api_test_user)

    assert _events(client, "thermo", thermo.id).status_code == 403


def test_an_artifact_and_a_missing_record_are_refused(client, login_as, _api_curator_user):
    login_as(_api_curator_user)

    artifact = _events(client, "artifact", 1)
    missing = _events(client, "thermo", 2_000_000_000)

    assert (artifact.status_code, artifact.json()["code"]) == (422, "record_type_not_reviewable")
    assert (missing.status_code, missing.json()["code"]) == (404, "record_not_found")
