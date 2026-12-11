"""A record with a named gap cannot be approved, whatever its calculations back.

Covers the single-record route, the submission route, the review queue and the reads of the gap list.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select, text

from app.db.models.common import (
    EvidenceBasis,
    RecordReviewStatus,
    SubmissionAuditEventKind,
    SubmissionKind,
    SubmissionRecordType,
    ThermoTargetKind,
)
from app.db.models.submission import SubmissionAuditEvent
from app.services.artifact_persistence import persist_artifact_batch
from app.services.record_review import ensure_record_review, get_record_review
from app.services.submission import create_submission, link_record
from tests._approval_plan_world import without_act_keys
from tests._approval_sample import check_required_records
from tests.api.test_api_reference_approval import _log, _queue, _stub_store  # noqa: F401
from tests.services.scientific_read._backing import approve_required_sources, back_with_outputs
from tests.services.scientific_read._factories import (
    bare,
    make_species,
    make_species_entry,
    make_thermo_scalar,
)

make_thermo_scalar = bare(make_thermo_scalar)

T = SubmissionRecordType

_GAP_DETAIL = (
    "evidence_gaps_open: this record states less than approval needs: thermo_target_not_stated; "
    "fill the fields named, then approve it."
)


def _entry(session):
    return make_species_entry(session, make_species(session))


def _gapped_thermo(session, *, backed: bool = True, entry=None):
    """A thermo record with every calculation and log it needs and no thermodynamic target."""
    thermo = make_thermo_scalar(session, species_entry=entry or _entry(session))
    if backed:
        back_with_outputs(session, T.thermo, thermo.id)
    session.execute(text("UPDATE thermo SET thermodynamic_target_kind = NULL WHERE id = :i"), {"i": thermo.id})
    session.expire_all()
    return thermo


def _set_target(session, thermo) -> None:
    session.execute(
        text("UPDATE thermo SET thermodynamic_target_kind = 'equilibrium_ensemble' WHERE id = :i"), {"i": thermo.id}
    )
    session.expire_all()


def _approve_in_the_database(session, thermo, curator_id: int) -> None:
    """An approval that predates the gap check: the review row only, written outside the service."""
    review = ensure_record_review(session, record_type=T.thermo, record_id=thermo.id)
    session.execute(
        text(
            "UPDATE record_review SET status = 'approved', reviewed_by = :u, reviewed_at = now(), "
            "first_approved_at = now() WHERE id = :r"
        ),
        {"u": curator_id, "r": review.id},
    )
    session.expire_all()


def _review(session, thermo):
    session.expire_all()
    return get_record_review(session, record_type=T.thermo, record_id=thermo.id)


def _submission(session, uploader_id, records):
    submission = create_submission(
        session, created_by=uploader_id, submission_kind=SubmissionKind.thermo, title="gapped"
    )
    session.flush()
    for record_type, record in records:
        ensure_record_review(session, record_type=record_type, record_id=record.id, submission_id=submission.id)
        link_record(session, submission=submission, record_type=record_type, record_id=record.id)
    session.flush()
    return submission


def test_a_gapped_thermo_cannot_be_approved_until_the_target_is_set(
    client, db_session, login_as, _api_curator_user
) -> None:
    login_as(_api_curator_user)
    thermo = _gapped_thermo(db_session)
    approve_required_sources(db_session, T.thermo, thermo.id)

    refused = client.patch(f"/api/v1/record-reviews/thermo/{thermo.id}", json={"status": "approved"})

    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert body["code"] == "evidence_gaps_open"
    assert body["detail"] == _GAP_DETAIL
    assert body["context"] == {
        "record_type": "thermo",
        "record_ref": thermo.public_ref,
        "evidence_gaps": ["thermo_target_not_stated"],
    }
    review = _review(db_session, thermo)
    assert review.status is RecordReviewStatus.not_reviewed
    assert review.evidence_basis is EvidenceBasis.calculations_with_outputs
    assert review.evidence_gaps == ["thermo_target_not_stated"]

    _set_target(db_session, thermo)
    approved = client.patch(f"/api/v1/record-reviews/thermo/{thermo.id}", json={"status": "approved"})

    assert approved.status_code == 200, approved.text
    review = _review(db_session, thermo)
    assert (review.status, review.evidence_gaps) == (RecordReviewStatus.approved, [])


@pytest.mark.parametrize("status", ["under_review", "rejected", "deprecated"])
def test_every_other_status_stays_open_to_a_gapped_record(client, db_session, login_as, _api_curator_user, status) -> None:
    login_as(_api_curator_user)
    thermo = _gapped_thermo(db_session)

    resp = client.patch(f"/api/v1/record-reviews/thermo/{thermo.id}", json={"status": status})

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == status


def test_a_gap_is_judged_after_the_basis(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    thermo = _gapped_thermo(db_session, backed=False)

    resp = client.patch(f"/api/v1/record-reviews/thermo/{thermo.id}", json={"status": "approved"})

    assert resp.status_code == 409, resp.text
    assert resp.json()["code"] == "reference_record_not_approvable"


def test_the_gap_is_stamped_again_by_the_approval_before_it_is_judged(
    client, db_session, login_as, _api_curator_user
) -> None:
    login_as(_api_curator_user)
    thermo = _gapped_thermo(db_session)
    approve_required_sources(db_session, T.thermo, thermo.id)
    ensure_record_review(db_session, record_type=T.thermo, record_id=thermo.id)
    # The target is filled outside the service, so the stored gap list is behind the row.
    _set_target(db_session, thermo)
    assert _review(db_session, thermo).evidence_gaps == ["thermo_target_not_stated"]

    resp = client.patch(f"/api/v1/record-reviews/thermo/{thermo.id}", json={"status": "approved"})

    assert resp.status_code == 200, resp.text
    assert _review(db_session, thermo).evidence_gaps == []


def test_submission_approval_skips_a_gapped_record(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    entry = _entry(db_session)
    clean = make_thermo_scalar(db_session, species_entry=_entry(db_session))
    back_with_outputs(db_session, T.thermo, clean.id)
    approve_required_sources(db_session, T.thermo, clean.id)
    gapped = _gapped_thermo(db_session, entry=entry)
    submission = _submission(db_session, _api_test_user, [(T.species_entry, entry), (T.thermo, clean), (T.thermo, gapped)])
    skipped = [
        {
            "record_type": "thermo",
            "record_ref": gapped.public_ref,
            "evidence_basis": "calculations_with_outputs",
            "evidence_gaps": ["thermo_target_not_stated"],
            "reason": "evidence_gaps_open",
            "superseded_record_refs": [],
        }
    ]
    listed = [{**entry_, "required_sources": []} for entry_ in skipped]

    check_required_records(db_session, submission.id, _api_curator_user)
    resp = client.post(f"/api/v1/submissions/{submission.id}/approve")

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == listed
    assert _review(db_session, clean).status is RecordReviewStatus.approved
    assert _review(db_session, gapped).status is RecordReviewStatus.not_reviewed
    event = db_session.scalar(
        select(SubmissionAuditEvent).where(
            SubmissionAuditEvent.submission_id == submission.id,
            SubmissionAuditEvent.event_kind == SubmissionAuditEventKind.curator_approved,
        )
    )
    assert without_act_keys(event.details_json) == {"skipped_unapprovable_records": skipped}


def test_a_submission_of_only_gapped_records_is_refused(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    gapped = _gapped_thermo(db_session)
    submission = _submission(db_session, _api_test_user, [(T.thermo, gapped)])

    resp = client.post(f"/api/v1/submissions/{submission.id}/approve")

    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["code"] == "submission_has_no_approvable_record"
    assert body["context"]["blocking_records"] == [
        {
            "record_type": "thermo",
            "record_ref": gapped.public_ref,
            "evidence_basis": "calculations_with_outputs",
            "evidence_gaps": ["thermo_target_not_stated"],
        }
    ]
    assert _review(db_session, gapped).status is RecordReviewStatus.not_reviewed


def test_an_approved_gapped_record_is_not_revoked_by_a_recheck_or_a_reapproval(
    client, db_session, login_as, _api_curator_user, _api_test_user, monkeypatch
) -> None:
    monkeypatch.setattr(
        "app.services.artifact_persistence.store_artifact", lambda content, sha256: f"s3://test-bucket/{sha256}"
    )
    login_as(_api_curator_user)
    thermo = _gapped_thermo(db_session)
    _approve_in_the_database(db_session, thermo, _api_curator_user)
    calculation_id = db_session.scalar(
        text("SELECT calculation_id FROM thermo_source_calculation WHERE thermo_id = :i LIMIT 1"), {"i": thermo.id}
    )

    # A recheck of the record, by attaching a log to one of its calculations.
    persist_artifact_batch(db_session, calculation_id=calculation_id, artifacts=[_log()])
    review = _review(db_session, thermo)
    assert (review.status, review.evidence_gaps) == (RecordReviewStatus.approved, ["thermo_target_not_stated"])

    # Approving it again through its submission leaves it as it is.
    submission = _submission(db_session, _api_test_user, [(T.thermo, thermo)])
    check_required_records(db_session, submission.id, _api_curator_user)
    resp = client.post(f"/api/v1/submissions/{submission.id}/approve")

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == []
    assert _review(db_session, thermo).status is RecordReviewStatus.approved


def test_the_queue_counts_a_gapped_record_as_reference_tier_and_lists_it_with_its_gaps(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    clean = make_thermo_scalar(db_session, species_entry=_entry(db_session))
    back_with_outputs(db_session, T.thermo, clean.id)
    approve_required_sources(db_session, T.thermo, clean.id)
    gapped = _gapped_thermo(db_session)
    submission = _submission(db_session, _api_test_user, [(T.thermo, clean), (T.thermo, gapped)])
    gap = {
        "code": "thermo_target_not_stated",
        "field": "thermodynamic_target",
        "message": "No thermodynamic target is stated for this record.",
    }

    page = _queue(client, submission_id=submission.id)

    assert [record["record_public_ref"] for subject in page["subjects"] for record in subject["records"]] == [
        clean.public_ref
    ]
    assert page["subjects"][0]["records"][0]["evidence_gaps"] == []
    assert page["reference_tier"]["not_shown"] == 1
    assert page["reference_subjects"] is None

    page = _queue(client, submission_id=submission.id, include_reference=True)

    assert [record["record_public_ref"] for subject in page["subjects"] for record in subject["records"]] == [
        clean.public_ref
    ]
    reference = [record for subject in page["reference_subjects"] for record in subject["records"]]
    assert [record["record_public_ref"] for record in reference] == [gapped.public_ref]
    assert reference[0]["evidence_gaps"] == [gap]
    assert page["reference_tier"]["not_shown"] == 0


def test_an_approved_gapped_record_stays_in_the_approved_queue(
    client, db_session, login_as, _api_curator_user
) -> None:
    login_as(_api_curator_user)
    thermo = _gapped_thermo(db_session)
    _approve_in_the_database(db_session, thermo, _api_curator_user)

    page = _queue(client, status="approved")

    assert [record["record_public_ref"] for subject in page["subjects"] for record in subject["records"]] == [
        thermo.public_ref
    ]
    assert page["reference_tier"]["not_shown"] == 0


def test_the_review_row_carries_the_gaps(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    gapped = _gapped_thermo(db_session)
    ensure_record_review(db_session, record_type=T.thermo, record_id=gapped.id)
    clean = make_thermo_scalar(
        db_session, species_entry=_entry(db_session), thermodynamic_target_kind=ThermoTargetKind.equilibrium_ensemble
    )
    ensure_record_review(db_session, record_type=T.thermo, record_id=clean.id)

    resp = client.patch(f"/api/v1/record-reviews/thermo/{gapped.id}", json={"status": "under_review"})

    assert resp.status_code == 200, resp.text
    assert resp.json()["evidence_gaps"] == [
        {
            "code": "thermo_target_not_stated",
            "field": "thermodynamic_target",
            "message": "No thermodynamic target is stated for this record.",
        }
    ]
    other = client.patch(f"/api/v1/record-reviews/thermo/{clean.id}", json={"status": "under_review"})
    assert other.json()["evidence_gaps"] == []
    assert "evidence_basis" not in resp.json()


def test_the_product_read_review_badge_carries_the_gaps(client, db_session) -> None:
    species = make_species(db_session, smiles="CC")
    gapped = _gapped_thermo(db_session, entry=make_species_entry(db_session, species))
    ensure_record_review(db_session, record_type=T.thermo, record_id=gapped.id)

    resp = client.get(f"/api/v1/scientific/thermo/search?inchi_key={species.inchi_key}")

    assert resp.status_code == 200, resp.text
    records = resp.json()["records"]
    assert [record["thermo"]["thermo_ref"] for record in records] == [gapped.public_ref]
    assert records[0]["thermo"]["review"]["evidence_gaps"] == [
        {
            "code": "thermo_target_not_stated",
            "field": "thermodynamic_target",
            "message": "No thermodynamic target is stated for this record.",
        }
    ]
