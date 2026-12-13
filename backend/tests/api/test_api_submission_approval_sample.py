"""A whole-submission approval needs every required record checked first: all of a small submission, the flagged and a fixed sample of a large one."""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from tckdb_schemas.upload_warning import UploadWarning

from app.db.models.common import (
    RecordReviewEventKind,
    RecordReviewStatus,
    ScientificCheckOutcome,
    SubmissionAuditEventKind,
    SubmissionKind,
    SubmissionRecordType,
)
from app.db.models.record_machine_review import RecordMachineReviewRow
from app.db.models.record_review import RecordReview, RecordReviewEvent
from app.db.models.submission import Submission, SubmissionAuditEvent
from app.db.models.submission_approval_sample import SubmissionApprovalSample, SubmissionApprovalSampleRecord
from app.services.deposit_warnings import insert_record_warning
from app.services.machine_review.query import SCIENTIFIC_CHECK_PROVIDER
from app.services.record_review import ensure_record_review
from app.services.submission import create_submission, link_record
from tests.api.test_api_gapped_approval import _gapped_thermo, _submission
from tests.id_leak import id_in_text
from tests.services.scientific_read._backing import approve_required_sources, back_with_outputs
from tests.services.scientific_read._factories import make_species, make_species_entry, make_thermo_scalar

T = SubmissionRecordType
CODE = "submission_review_incomplete"


def _approve(client, submission):
    return client.post(f"/api/v1/submissions/{submission.id}/approve")


def _check(client, record_type: str, record_id: int, **body):
    return client.post(f"/api/v1/record-reviews/{record_type}/{record_id}/check", json=body)


def _species_submission(session, uploader_id: int, count: int):
    submission = create_submission(session, created_by=uploader_id, submission_kind=SubmissionKind.thermo, title="s")
    session.flush()
    species = [make_species(session) for _ in range(count)]
    for item in species:
        ensure_record_review(session, record_type=T.species, record_id=item.id, submission_id=submission.id)
        link_record(session, submission=submission, record_type=T.species, record_id=item.id)
    session.flush()
    return submission, species


def _warn(session, submission, species, uploader_id: int) -> None:
    assert insert_record_warning(
        session,
        submission_id=submission.id,
        record_type=T.species,
        record_id=species.id,
        warning=UploadWarning.from_code(
            field="species[*]",
            code="level_of_theory_disagrees_with_artifact",
            context={"component": "method", "software": "molpro", "observed_in": "output_log",
                     "depositor_supplied": {"declared_value": "a", "observed_value": "b"}},
        ),
        written_by=uploader_id,
    )


def _sample(client, submission):
    response = client.get(f"/api/v1/submissions/{submission.id}/approval-sample")
    assert response.status_code == 200, response.text
    return response.json()


def _refs(entries, reason: str | None = None) -> set[str]:
    return {e["record_ref"] for e in entries if reason is None or e["reason"] == reason}


def _status(session, species) -> RecordReviewStatus:
    session.expire_all()
    review = session.scalar(
        select(RecordReview).where(RecordReview.record_type == T.species, RecordReview.record_id == species.id)
    )
    return review.status if review is not None else RecordReviewStatus.not_reviewed


def test_small_submission_needs_every_record_checked(client, db_session, login_as, _api_curator_user, _api_test_user):
    submission, species = _species_submission(db_session, _api_test_user, 4)
    login_as(_api_curator_user)

    refused = _approve(client, submission)

    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert body["code"] == CODE
    assert body["detail"].startswith(f"{CODE}: ")
    context = body["context"]
    assert context["submission_ref"] == submission.public_ref
    assert context["rule"] == "full_review"
    assert (context["required_count"], context["unchecked_count"]) == (4, 4)
    assert {(e["record_type"], e["record_ref"], e["reason"]) for e in context["unchecked_records"]} == {
        ("species", s.public_ref, "full_review") for s in species
    }
    named = f"{body['detail']} {context['submission_ref']} {context['unchecked_records']}"
    for row_id in (submission.id, *(s.id for s in species)):
        assert not id_in_text(row_id, named)

    for item in species:
        assert _check(client, "species", item.id).status_code == 200
    approved = _approve(client, submission)

    assert approved.status_code == 200, approved.text


def test_large_submission_requires_flagged_and_sample(client, db_session, login_as, _api_curator_user, _api_test_user):
    submission, species = _species_submission(db_session, _api_test_user, 25)
    for item in species[:3]:
        _warn(db_session, submission, item, _api_test_user)
    login_as(_api_curator_user)

    refused = _approve(client, submission)

    assert refused.status_code == 409, refused.text
    context = refused.json()["context"]
    assert context["rule"] == "flagged_and_sample"
    assert (context["required_count"], context["unchecked_count"]) == (8, 8)
    assert _refs(context["unchecked_records"], "flagged") == {s.public_ref for s in species[:3]}
    assert len(_refs(context["unchecked_records"], "sampled")) == 5
    assert not _refs(context["unchecked_records"], "sampled") & {s.public_ref for s in species[:3]}


def test_sampled_records_still_required_after_flagged_checked(
    client, db_session, login_as, _api_curator_user, _api_test_user
):
    submission, species = _species_submission(db_session, _api_test_user, 25)
    for item in species[:3]:
        _warn(db_session, submission, item, _api_test_user)
    login_as(_api_curator_user)
    sampled = _refs(_sample(client, submission)["required_records"], "sampled")
    for item in species[:3]:
        assert _check(client, "species", item.id).status_code == 200

    refused = _approve(client, submission)

    assert refused.status_code == 409, refused.text
    assert _refs(refused.json()["context"]["unchecked_records"]) == sampled
    assert len(sampled) == 5


def test_approval_records_the_sample(client, db_session, login_as, _api_curator_user, _api_test_user):
    submission, species = _species_submission(db_session, _api_test_user, 22)
    _warn(db_session, submission, species[0], _api_test_user)
    login_as(_api_curator_user)
    before = _sample(client, submission)
    assert before["recorded"] is False
    by_ref = {s.public_ref: s for s in species}
    for entry in before["required_records"]:
        assert _check(client, "species", by_ref[entry["record_ref"]].id).status_code == 200

    approved = _approve(client, submission)

    assert approved.status_code == 200, approved.text
    db_session.expire_all()
    stored = db_session.scalar(select(SubmissionApprovalSample).where(SubmissionApprovalSample.submission_id == submission.id))
    event = db_session.scalar(
        select(SubmissionAuditEvent).where(
            SubmissionAuditEvent.submission_id == submission.id,
            SubmissionAuditEvent.event_kind == SubmissionAuditEventKind.curator_approved,
        )
    )
    assert stored.audit_event_id == event.id
    assert (stored.rule.value, stored.reviewable_count, stored.flagged_count, stored.unflagged_count) == (
        "flagged_and_sample", 22, 1, 21,
    )
    assert (stored.sample_size, stored.full_review_below, stored.sample_floor) == (5, 20, 5)
    assert (stored.seed_basis, stored.approved_by) == (submission.public_ref, _api_curator_user)
    rows = list(
        db_session.scalars(select(SubmissionApprovalSampleRecord).where(SubmissionApprovalSampleRecord.sample_id == stored.id))
    )
    assert {(r.record_ref, r.reason.value) for r in rows} == {
        (e["record_ref"], e["reason"]) for e in before["required_records"]
    }
    assert all(r.checked_by == _api_curator_user and r.checked_at is not None for r in rows)

    after = _sample(client, submission)
    assert after["recorded"] is True
    assert {(e["record_ref"], e["reason"], e["checked"]) for e in after["required_records"]} == {
        (e["record_ref"], e["reason"], True) for e in before["required_records"]
    }
    assert (after["rule"], after["required_count"], after["unchecked_count"]) == ("flagged_and_sample", 6, 0)
    assert after["seed_basis"] == submission.public_ref


def test_the_stored_sample_rows_are_append_only(client, db_session, login_as, _api_curator_user, _api_test_user):
    submission, species = _species_submission(db_session, _api_test_user, 2)
    login_as(_api_curator_user)
    for item in species:
        assert _check(client, "species", item.id).status_code == 200
    assert _approve(client, submission).status_code == 200

    for statement in (
        "UPDATE submission_approval_sample SET sample_size = sample_size",
        "DELETE FROM submission_approval_sample",
        "UPDATE submission_approval_sample_record SET reason = reason",
        "DELETE FROM submission_approval_sample_record",
    ):
        with pytest.raises(DBAPIError), db_session.begin_nested():
            db_session.execute(text(statement))


def test_check_does_not_cascade_or_approve(client, db_session, login_as, _api_curator_user, _api_test_user):
    submission, species = _species_submission(db_session, _api_test_user, 3)
    login_as(_api_curator_user)

    first = _check(client, "species", species[0].id, note="looked")

    assert first.status_code == 200, first.text
    assert first.json()["record_ref"] == species[0].public_ref
    assert first.json()["checked_by"] == _api_curator_user
    sample = _sample(client, submission)
    assert {e["record_ref"]: e["checked"] for e in sample["required_records"]} == {
        species[0].public_ref: True, species[1].public_ref: False, species[2].public_ref: False,
    }
    assert sample["unchecked_count"] == 2
    for item in species:
        assert _status(db_session, item) is RecordReviewStatus.not_reviewed
    review = db_session.scalar(select(RecordReview).where(RecordReview.record_id == species[0].id, RecordReview.record_type == T.species))
    events = list(db_session.scalars(select(RecordReviewEvent).where(RecordReviewEvent.record_review_id == review.id).order_by(RecordReviewEvent.id)))
    checked = [e for e in events if e.event_kind is RecordReviewEventKind.checked]
    assert len(checked) == 1
    assert (checked[0].actor_user_id, checked[0].from_status, checked[0].to_status, checked[0].reason) == (
        _api_curator_user, None, None, "looked",
    )
    assert (review.reviewed_by, review.reviewed_at) == (None, None)

    for item in species[1:]:
        assert _check(client, "species", item.id).status_code == 200
    for item in species:
        assert _status(db_session, item) is RecordReviewStatus.not_reviewed
    assert db_session.get(Submission, submission.id).status.value != "approved"


def test_check_refusals(client, db_session, login_as, _api_curator_user, _api_test_user):
    own_entry = make_species_entry(db_session, make_species(db_session))
    own = make_thermo_scalar(db_session, species_entry=own_entry)
    submission = create_submission(db_session, created_by=_api_curator_user, submission_kind=SubmissionKind.thermo, title="mine")
    db_session.flush()
    link_record(db_session, submission=submission, record_type=T.thermo, record_id=own.id)
    db_session.flush()
    other = make_species(db_session)

    login_as(_api_curator_user)
    own_check = _check(client, "thermo", own.id)
    assert own_check.status_code == 403, own_check.text
    assert own_check.json()["code"] == "record_self_check"
    assert own_check.json()["context"] == {"record_type": "thermo", "record_ref": own.public_ref}
    assert not id_in_text(own.id, own_check.text)
    assert _check(client, "artifact", 1).status_code == 422
    assert _check(client, "artifact", 1).json()["code"] == "record_type_not_reviewable"
    missing = _check(client, "species", 2_000_000_000)
    assert (missing.status_code, missing.json()["code"]) == (404, "record_not_found")

    login_as(_api_test_user)
    assert _check(client, "species", other.id).status_code == 403
    db_session.expire_all()
    assert not db_session.scalars(
        select(RecordReviewEvent).where(RecordReviewEvent.event_kind == RecordReviewEventKind.checked)
    ).all()


def test_read_lists_reasons_and_checked_state_for_curators_only(
    client, db_session, login_as, _api_curator_user, _api_test_user
):
    submission, species = _species_submission(db_session, _api_test_user, 21)
    _warn(db_session, submission, species[0], _api_test_user)
    login_as(_api_curator_user)
    assert _check(client, "species", species[0].id).status_code == 200

    body = _sample(client, submission)

    assert body["submission_ref"] == submission.public_ref
    assert body["rule"] == "flagged_and_sample"
    assert (body["reviewable_count"], body["flagged_count"], body["unflagged_count"], body["sample_size"]) == (21, 1, 20, 5)
    assert (body["full_review_below"], body["sample_floor"], body["seed_basis"]) == (20, 5, submission.public_ref)
    assert body["order_rule"]
    assert [(e["record_ref"], e["reason"], e["checked"]) for e in body["required_records"][:1]] == [
        (species[0].public_ref, "flagged", True)
    ]
    assert [e["reason"] for e in body["required_records"][1:]] == ["sampled"] * 5
    assert all(e["checked"] is False for e in body["required_records"][1:])
    assert {e["record_id"] for e in body["required_records"]} <= {s.id for s in species}

    login_as(_api_test_user)
    assert client.get(f"/api/v1/submissions/{submission.id}/approval-sample").status_code == 403


def test_a_finding_flags_a_record_for_the_sample(client, db_session, login_as, _api_curator_user, _api_test_user):
    uploaded = client.post(
        "/api/v1/uploads/thermo",
        json={
            "enthalpy_reference_kind": "formation_298k",
            "species_entry": {"smiles": "C", "charge": 0, "multiplicity": 1},
            "scientific_origin": "computed",
            "h298_kj_mol": -74.6,
            "thermodynamic_target": {"kind": "equilibrium_ensemble"},
            "points": [{"temperature_k": 500.0, "h_kj_mol": -50.0, "s_j_mol_k": 200.0, "g_kj_mol": -100.0}],
        },
    )
    assert uploaded.status_code == 201, uploaded.text
    submission_id = uploaded.json()["submission_id"]
    login_as(_api_curator_user)
    queue = client.get("/api/v1/record-reviews/queue", params={"limit": 200, "include_reference": "true"}).json()
    queued = [
        r
        for subject in [*queue["subjects"], *(queue["reference_subjects"] or [])]
        for r in subject["records"]
        if (r["record_type"], r["record_id"]) == ("thermo", uploaded.json()["id"])
    ]
    assert [r["flagged"] for r in queued] == [True]

    from app.services.submission_approval_sample import approval_sample

    sample = approval_sample(db_session, db_session.get(Submission, submission_id))

    assert sample.flagged_count >= 1
    assert any(r.record_type is T.thermo and r.record_id == uploaded.json()["id"] for r in sample.required)


def test_existing_refusals_keep_precedence(client, db_session, login_as, _api_curator_user, _api_test_user):
    gapped = _gapped_thermo(db_session)
    submission = _submission(db_session, _api_test_user, [(T.thermo, gapped)])
    login_as(_api_curator_user)

    refused = _approve(client, submission)

    assert refused.status_code == 409
    assert refused.json()["code"] == "submission_has_no_approvable_record"


def test_a_refusal_entry_carries_only_type_ref_and_reason(
    client, db_session, login_as, _api_curator_user, _api_test_user
):
    submission, species = _species_submission(db_session, _api_test_user, 1)
    login_as(_api_curator_user)

    refused = _approve(client, submission)

    assert refused.status_code == 409
    assert set(refused.json()["context"]["unchecked_records"][0]) == {"record_type", "record_ref", "reason"}


def _finding(session, record_type, record_id) -> None:
    session.add(RecordMachineReviewRow(
        record_type=record_type, record_id=record_id, status="machine_screened_pass", findings_json=[],
        model="gibbs_self_consistency", provider=SCIENTIFIC_CHECK_PROVIDER, context_hash="0" * 64,
        context_schema_version=1, prompt_name="gibbs_self_consistency", prompt_version=1,
        rubric_name="gibbs_self_consistency", rubric_version=1, reviewed_at=datetime(2026, 1, 1),
        check_outcome=ScientificCheckOutcome.finding, check_code="gibbs_point_identity_broken",
    ))
    session.flush()


def _thermo_submission(session, uploader_id: int, count: int, *, warned=(), found=(), gapped=()):
    """A submission of ``count`` thermo records; the indexes in ``warned``, ``found`` and ``gapped`` carry that signal."""
    submission = create_submission(session, created_by=uploader_id, submission_kind=SubmissionKind.thermo, title="t")
    session.flush()
    records = []
    for index in range(count):
        entry = make_species_entry(session, make_species(session))
        thermo = (
            make_thermo_scalar(session, species_entry=entry, thermodynamic_target_kind=None)
            if index in gapped
            else make_thermo_scalar(session, species_entry=entry)
        )
        ensure_record_review(session, record_type=T.thermo, record_id=thermo.id, submission_id=submission.id)
        link_record(session, submission=submission, record_type=T.thermo, record_id=thermo.id)
        session.flush()
        if index in warned:
            assert insert_record_warning(
                session, submission_id=submission.id, record_type=T.thermo, record_id=thermo.id,
                warning=UploadWarning.from_code(field="thermo", code="reaction_atom_map_absent"), written_by=uploader_id,
            )
        if index in found:
            _finding(session, T.thermo, thermo.id)
        records.append(thermo)
    return submission, records


def test_a_check_older_than_the_flag_is_refused_until_the_record_is_checked_again(
    client, db_session, login_as, _api_curator_user, _api_test_user
):
    submission, species = _species_submission(db_session, _api_test_user, 2)
    for item in species:
        review = db_session.scalar(
            select(RecordReview).where(RecordReview.record_type == T.species, RecordReview.record_id == item.id)
        )
        db_session.add(RecordReviewEvent(
            record_review_id=review.id, event_kind=RecordReviewEventKind.checked, actor_user_id=_api_curator_user,
            created_at=datetime(2000, 1, 1),
        ))
    db_session.flush()
    _warn(db_session, submission, species[0], _api_test_user)
    login_as(_api_curator_user)

    read = _sample(client, submission)
    assert {e["record_ref"]: (e["reason"], e["checked"]) for e in read["required_records"]} == {
        species[0].public_ref: ("flagged", False), species[1].public_ref: ("full_review", True),
    }
    refused = _approve(client, submission)
    assert refused.status_code == 409, refused.text
    assert refused.json()["context"]["unchecked_records"] == [
        {"record_type": "species", "record_ref": species[0].public_ref, "reason": "flagged"}
    ]

    assert _check(client, "species", species[0].id).status_code == 200

    assert _approve(client, submission).status_code == 200


@pytest.mark.parametrize("count", [6, 24])
def test_the_sample_read_flags_what_the_queue_flags(
    client, db_session, login_as, _api_curator_user, _api_test_user, count
):
    submission, records = _thermo_submission(
        db_session, _api_test_user, count, warned={0}, found={1}, gapped={2}
    )
    login_as(_api_curator_user)
    queue = client.get("/api/v1/record-reviews/queue", params={"limit": 200, "include_reference": "true"})
    assert queue.status_code == 200, queue.text
    body = queue.json()
    queued = {
        r["record_id"]: r["flagged"]
        for subject in [*body["subjects"], *(body["reference_subjects"] or [])]
        for r in subject["records"]
        if r["record_type"] == "thermo"
    }
    assert {records[0].id, records[1].id, records[2].id} == {i for i, flagged in queued.items() if flagged}
    assert set(queued) == {r.id for r in records}

    read = _sample(client, submission)

    required = {e["record_id"]: e["reason"] for e in read["required_records"]}
    assert {i for i, reason in required.items() if reason == "flagged"} == {i for i, flagged in queued.items() if flagged}
    for record_id, reason in required.items():
        assert (reason == "flagged") is queued[record_id]
    assert read["flagged_count"] == 3
    assert read["rule"] == ("full_review" if count < 20 else "flagged_and_sample")
    if count >= 20:
        assert read["sample_size"] == 5
        assert sorted(set(required.values())) == ["flagged", "sampled"]
    else:
        assert read["sample_size"] == 0
        assert sorted(set(required.values())) == ["flagged", "full_review"]


def test_a_check_finding_alone_flags_a_record_of_a_large_submission(
    client, db_session, login_as, _api_curator_user, _api_test_user
):
    submission, records = _thermo_submission(db_session, _api_test_user, 22, found={7})
    login_as(_api_curator_user)

    read = _sample(client, submission)

    assert (read["rule"], read["reviewable_count"], read["flagged_count"], read["unflagged_count"]) == (
        "flagged_and_sample", 22, 1, 21,
    )
    assert read["required_records"][0]["record_ref"] == records[7].public_ref
    assert read["required_records"][0]["reason"] == "flagged"
    assert [e["reason"] for e in read["required_records"][1:]] == ["sampled"] * 5


def test_a_required_thermo_record_carries_its_container_live_and_after_approval(
    client, db_session, login_as, _api_curator_user, _api_test_user
):
    submission, records = _thermo_submission(db_session, _api_test_user, 2)
    for item in records:
        back_with_outputs(db_session, T.thermo, item.id)
        approve_required_sources(db_session, T.thermo, item.id)
    login_as(_api_curator_user)
    for item in records:
        assert _check(client, "thermo", item.id).status_code == 200
    live = {e["record_ref"]: e for e in _sample(client, submission)["required_records"]}
    assert _approve(client, submission).status_code == 200

    stored = _sample(client, submission)
    assert stored["recorded"] is True
    for sample in (live, {e["record_ref"]: e for e in stored["required_records"]}):
        for item in records:
            entry = sample[item.public_ref]
            assert entry["container_type"] == "species_entry"
            assert entry["container_ref"] == item.species_entry.public_ref


def test_a_record_with_no_container_has_neither_container_field(
    client, db_session, login_as, _api_curator_user, _api_test_user
):
    submission, _species = _species_submission(db_session, _api_test_user, 1)
    login_as(_api_curator_user)

    entry = _sample(client, submission)["required_records"][0]

    assert entry["container_type"] is None and entry["container_ref"] is None
