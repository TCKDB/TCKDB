"""Over HTTP, a release refuses a selection whose required source is rejected or deprecated."""

from __future__ import annotations

import pytest

from app.db.models.app_user import AppUser
from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from app.services.record_review import set_record_review_status
from tests._approval_sources_world import T, linked_calculations
from tests.api.test_api_dataset_releases import POLICY, RELEASE
from tests.services.release._attest import attest_thermo
from tests.services.scientific_read._backing import back_before_approval
from tests.services.scientific_read._factories import make_species, make_species_entry, make_thermo_scalar, set_review

CODE = "selection_source_withdrawn"


@pytest.fixture
def thermo(db_session, _api_curator_user):
    curator = db_session.get(AppUser, _api_curator_user)
    entry = make_species_entry(db_session, species=make_species(db_session, smiles="CCO"))
    row = make_thermo_scalar(db_session, species_entry=entry, h298_kj_mol=-234.5, s298_j_mol_k=281.6)
    back_before_approval(db_session, SubmissionRecordType.thermo, row.id, RecordReviewStatus.approved)
    set_record_review_status(
        db_session,
        record_type=SubmissionRecordType.thermo,
        record_id=row.id,
        status=RecordReviewStatus.approved,
        actor=curator,
    )
    attest_thermo(db_session, depositor=curator, rows=[row])
    db_session.flush()
    return row


def _withdraw_freq(session, thermo, status):
    (freq_id,) = [c for c, role in linked_calculations(session, T.thermo, thermo.id) if role == "freq"]
    set_review(session, record_type=T.calculation, record_id=freq_id, status=status)


def _open_release(client, login_as, curator_id):
    login_as(curator_id)
    assert client.post("/api/v1/releases/policies", json=POLICY).status_code == 201
    assert client.post("/api/v1/releases", json=RELEASE).status_code == 201


def test_selecting_a_record_with_a_rejected_source_is_422(client, login_as, _api_curator_user, db_session, thermo):
    _withdraw_freq(db_session, thermo, RecordReviewStatus.rejected)
    _open_release(client, login_as, _api_curator_user)

    response = client.post(
        f"/api/v1/releases/{RELEASE['tag']}/selections",
        json={"record_ref": thermo.public_ref, "rationale": "Looks fine."},
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"].startswith(f"{CODE}:")
    assert thermo.public_ref in response.text and "rejected" in response.text


def test_publishing_after_a_source_is_deprecated_is_422_and_the_release_stays_a_draft(
    client, login_as, _api_curator_user, db_session, thermo
):
    _open_release(client, login_as, _api_curator_user)
    selected = client.post(
        f"/api/v1/releases/{RELEASE['tag']}/selections",
        json={"record_ref": thermo.public_ref, "rationale": "Looks fine."},
    )
    assert selected.status_code == 201, selected.text
    _withdraw_freq(db_session, thermo, RecordReviewStatus.deprecated)

    response = client.post(f"/api/v1/releases/{RELEASE['tag']}/publish")

    assert response.status_code == 422, response.text
    assert response.json()["detail"].startswith(f"{CODE}:")
    assert "deprecated" in response.text
    detail = client.get(f"/api/v1/scientific/releases/{RELEASE['tag']}")
    assert detail.json()["record"]["status"] == "draft"
