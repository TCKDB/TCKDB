"""The approval plan lists as blocked every record the review PATCH refuses, from the same check."""

from __future__ import annotations

from itertools import count

from sqlalchemy import func, select

from app.db.models.app_user import AppUser
from app.db.models.common import AppUserRole, RecordReviewStatus, SubmissionRecordType
from app.db.models.record_review import RecordReview
from app.db.models.submission import Submission, SubmissionAuditEvent
from app.services.record_refs import resolve_record_public_refs
from tests._approval_plan_world import make_submission
from tests._approval_sample import check_required_records
from tests._approval_sources_world import reaction_world
from tests.services.scientific_read._factories import (
    make_applied_energy_correction,
    make_energy_correction_scheme,
    make_species,
    make_species_entry,
)

T = SubmissionRecordType
S = RecordReviewStatus
_USERS = count()


def ref(session, record_type, record_id):
    """The public ref of a record, ``None`` for a type that has none."""
    return resolve_record_public_refs(session, [(record_type, record_id)]).get((record_type, record_id))


def entries(session, keys) -> list[dict]:
    """``{record_type, record_ref}`` of each key as the plan reads them; ``record_ref`` is ``None`` without a public ref."""
    return [{"record_type": k[0].value, "record_ref": ref(session, *k)} for k in keys]


def _as_refused(entries_read: list[dict]) -> list[dict]:
    """Plan entries as the 409 context gives them: the keys the plan fills in with a default are left out."""
    return [
        {key: value for key, value in item.items() if value not in (None, [])} for item in entries_read
    ]


def _plan(client, submission_id: int):
    return client.get(f"/api/v1/submissions/{submission_id}/approval-plan")


def _approve(client, submission_id: int):
    return client.post(f"/api/v1/submissions/{submission_id}/approve")


def _curator(session, name: str) -> AppUser:
    user = AppUser(username=f"{name}-{next(_USERS)}", role=AppUserRole.curator)
    session.add(user)
    session.flush()
    return user


def _reject(session, key, actor: AppUser) -> None:
    from app.services.record_review import ensure_record_review, set_record_review_status

    ensure_record_review(session, record_type=key[0], record_id=key[1])
    set_record_review_status(session, record_type=key[0], record_id=key[1], status=S.rejected, actor=actor)
    session.flush()


def _correction_on_a_rejected_ts_entry(session, uploader_id: int, curator: AppUser, *, link_entry: bool = False):
    """``(submission, correction key, ts entry key)``: a submission linking an applied energy correction resting on a rejected entry."""
    _reaction_entry, _ts, tse = reaction_world(session)
    correction = make_applied_energy_correction(
        session, target_transition_state_entry=tse, scheme=make_energy_correction_scheme(session)
    )
    tse_key = (T.transition_state_entry, tse.id)
    correction_key = (T.applied_energy_correction, correction.id)
    _reject(session, tse_key, curator)
    records = [correction_key, *([tse_key] if link_entry else [])]
    submission = make_submission(session, uploader_id, records)
    check_required_records(session, submission.id, curator)
    return submission, correction_key, tse_key


def _identity_block(session, correction_key, tse_key) -> dict:
    return {
        "record_type": "applied_energy_correction",
        "record_ref": ref(session, *correction_key),
        "review_status": "not_reviewed",
        "target_status": "approved",
        "refusal_code": "identity_record_rejected",
        "identity_records": [{"record_type": "transition_state_entry", "record_ref": ref(session, *tse_key)}],
    }


def test_plan_blocks_a_correction_resting_on_a_rejected_transition_state_entry(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    curator = login_as(_api_curator_user)
    submission, correction, tse = _correction_on_a_rejected_ts_entry(db_session, _api_test_user, curator)

    body = _plan(client, submission.id).json()

    assert entries(db_session, [correction])[0] not in body["would_approve"]
    assert body["refusal_code"] == "submission_approval_blocked"
    assert body["blocking_records"] == [_identity_block(db_session, correction, tse)]


def test_the_plan_names_the_identity_records_the_patch_names(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    curator = login_as(_api_curator_user)
    submission, correction, tse = _correction_on_a_rejected_ts_entry(db_session, _api_test_user, curator)

    planned = _plan(client, submission.id).json()["blocking_records"][0]
    patched = client.patch(f"/api/v1/record-reviews/applied_energy_correction/{correction[1]}", json={"status": "approved"})

    assert patched.status_code == 409, patched.text
    assert patched.json()["code"] == planned["refusal_code"] == "identity_record_rejected"
    assert patched.json()["context"]["identity_records"] == planned["identity_records"]


def test_approval_of_a_correction_on_a_rejected_identity_is_refused_as_the_plan_says_and_writes_nothing(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    curator = login_as(_api_curator_user)
    submission, correction, tse = _correction_on_a_rejected_ts_entry(db_session, _api_test_user, curator)
    planned = _plan(client, submission.id).json()
    events = db_session.scalar(select(func.count()).select_from(SubmissionAuditEvent))

    refused = _approve(client, submission.id)

    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "submission_approval_blocked"
    assert refused.json()["context"]["blocking_records"] == _as_refused(planned["blocking_records"])
    db_session.expire_all()
    assert db_session.get(Submission, submission.id).status.value == "pending"
    review = db_session.scalar(
        select(RecordReview).where(
            RecordReview.record_type == T.applied_energy_correction, RecordReview.record_id == correction[1]
        )
    )
    assert review.status is S.not_reviewed
    assert db_session.scalar(select(func.count()).select_from(SubmissionAuditEvent)) == events


def test_a_linked_rejected_entry_and_the_correction_on_it_are_both_blocking(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    curator = login_as(_api_curator_user)
    submission, correction, tse = _correction_on_a_rejected_ts_entry(
        db_session, _api_test_user, curator, link_entry=True
    )

    body = _plan(client, submission.id).json()

    assert body["refusal_code"] == "submission_approval_blocked"
    assert body["would_approve"] == []
    assert sorted(body["blocking_records"], key=lambda item: item["record_type"]) == [
        _identity_block(db_session, correction, tse),
        {
            "record_type": "transition_state_entry",
            "record_ref": ref(db_session, *tse),
            "review_status": "rejected",
            "target_status": "approved",
            "refusal_code": None,
            "identity_records": [],
        },
    ]


def test_a_rejected_linked_record_is_not_listed_under_would_approve(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    curator = login_as(_api_curator_user)
    species = make_species(db_session)
    key = (T.species, species.id)
    _reject(db_session, key, curator)
    submission = make_submission(db_session, _api_test_user, [key])
    check_required_records(db_session, submission.id, curator)

    body = _plan(client, submission.id).json()

    assert [item["record_ref"] for item in body["blocking_records"]] == [ref(db_session, *key)]
    assert entries(db_session, [key])[0] not in body["would_approve"]
    assert body["refusal_code"] == "submission_approval_blocked"


def _deposited_by(session, depositor: AppUser, uploader_id: int, checker: AppUser):
    """A submission another account uploaded, linking a record ``depositor`` deposited; the sample checked by ``checker``."""
    from app.services.record_review import ensure_record_review

    correction = make_applied_energy_correction(
        session,
        target_species_entry=make_species_entry(session, make_species(session)),
        scheme=make_energy_correction_scheme(session),
    )
    key = (T.applied_energy_correction, correction.id)
    ensure_record_review(session, record_type=key[0], record_id=key[1], created_by=depositor.id)
    submission = make_submission(session, uploader_id, [key])
    check_required_records(session, submission.id, checker)
    return submission, key


def test_plan_blocks_a_record_the_requesting_curator_deposited(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    depositor = login_as(_api_curator_user)
    other = _curator(db_session, "checker")
    submission, key = _deposited_by(db_session, depositor, _api_test_user, other)

    own = _plan(client, submission.id).json()
    refused = _approve(client, submission.id)
    login_as(other.id)
    others = _plan(client, submission.id).json()

    assert own["refusal_code"] == "submission_approval_blocked"
    assert entries(db_session, [key])[0] not in own["would_approve"]
    assert own["blocking_records"] == [
        {
            "record_type": "applied_energy_correction",
            "record_ref": None,
            "review_status": "not_reviewed",
            "target_status": "approved",
            "refusal_code": "record_self_approval",
            "identity_records": [],
        }
    ]
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "submission_approval_blocked"
    assert refused.json()["context"]["blocking_records"] == _as_refused(own["blocking_records"])
    assert entries(db_session, [key])[0] in others["would_approve"]
    assert others["blocking_records"] == []
    assert others["refusal_code"] is None


def test_the_uploaders_plan_names_submission_self_approval(
    client, db_session, login_as, _api_curator_user
) -> None:
    uploader = login_as(_api_curator_user)
    other = _curator(db_session, "checker")
    submission, _key = _deposited_by(db_session, other, uploader.id, uploader)

    planned = _plan(client, submission.id)
    approved = _approve(client, submission.id)

    assert planned.status_code == 200, planned.text
    assert planned.json()["refusal_code"] == "submission_self_approval"
    assert planned.json()["blocking_records"] == []
    assert approved.status_code == 403, approved.text
    assert approved.json()["code"] == "submission_self_approval"


def test_reopening_the_identity_clears_the_block_and_the_approval_approves_the_correction(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    curator = login_as(_api_curator_user)
    submission, correction, tse = _correction_on_a_rejected_ts_entry(db_session, _api_test_user, curator)

    reopened = client.patch(f"/api/v1/record-reviews/transition_state_entry/{tse[1]}", json={"status": "under_review"})
    assert reopened.status_code == 200, reopened.text
    planned = _plan(client, submission.id).json()

    assert planned["refusal_code"] is None
    assert planned["blocking_records"] == []
    assert entries(db_session, [correction])[0] in planned["would_approve"]
    assert _approve(client, submission.id).status_code == 200
    db_session.expire_all()
    review = db_session.scalar(
        select(RecordReview).where(
            RecordReview.record_type == T.applied_energy_correction, RecordReview.record_id == correction[1]
        )
    )
    assert review.status is S.approved
