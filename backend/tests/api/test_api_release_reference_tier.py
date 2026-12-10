"""Selecting a reference-tier record into a release, over HTTP."""

from __future__ import annotations

from app.db.models.app_user import AppUser
from tests.api.test_api_dataset_releases import POLICY, RELEASE
from tests.services.release._reference_tier_world import reference_records_of_every_pinnable_type


def test_selecting_a_reference_tier_record_over_http_is_a_422(client, login_as, _api_curator_user, db_session):
    assert db_session.get(AppUser, _api_curator_user) is not None
    records = reference_records_of_every_pinnable_type(db_session)
    login_as(_api_curator_user)
    assert client.post("/api/v1/releases/policies", json=POLICY).status_code == 201
    assert client.post("/api/v1/releases", json=RELEASE).status_code == 201

    for kind, record in records.items():
        response = client.post(
            f"/api/v1/releases/{RELEASE['tag']}/selections",
            json={"record_ref": record.row.public_ref, "rationale": "Chosen anyway."},
        )
        assert response.status_code == 422, (kind, response.text)
        assert "release_selection_reference_tier" in response.text, (kind, response.text)
        assert "record_not_approved" not in response.text, (kind, response.text)
