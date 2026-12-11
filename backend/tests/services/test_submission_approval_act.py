"""Approving a submission carries out its plan and records the act on the audit event and on every review event."""

from __future__ import annotations

import dataclasses

from sqlalchemy import func, select, text

from app.db.models.common import (
    RecordReviewEventKind,
    RecordReviewStatus,
    SubmissionRecordType,
)
from app.db.models.record_review import RecordReviewEvent
from app.services import submission as submission_service
from app.services.record_review import RecordRef, bulk_set_record_review_status, ensure_record_review
from tests._approval_plan_world import (
    approval_event,
    approved_network,
    build_plan_world,
    calculations_of,
    entries,
    make_submission,
    ref,
)
from tests._approval_sample import check_required_records
from tests._approval_sources_world import entry, review_status
from tests.services.scientific_read._factories import make_species, make_statmech

T = SubmissionRecordType


def _keys(targets) -> list[tuple[SubmissionRecordType, int]]:
    return [(t.record_type, t.record_id) for t in targets]


def _last_event_id(session) -> int:
    session.flush()
    return session.scalar(select(func.coalesce(func.max(RecordReviewEvent.id), 0)))


def _events_after(session, last: int) -> list[RecordReviewEvent]:
    session.expire_all()
    return list(
        session.scalars(select(RecordReviewEvent).where(RecordReviewEvent.id > last).order_by(RecordReviewEvent.id))
    )


def test_approve_approves_exactly_would_approve_and_refuses_exactly_would_refuse(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    curator = login_as(_api_curator_user)
    world = build_plan_world(db_session, _api_test_user, curator)
    check_required_records(db_session, world.submission.id, curator)
    planned = client.get(f"/api/v1/submissions/{world.submission.id}/approval-plan")
    assert planned.status_code == 200, planned.text
    plan = planned.json()
    assert plan["refusal_code"] is None
    last = _last_event_id(db_session)

    resp = client.post(f"/api/v1/submissions/{world.submission.id}/approve")

    assert resp.status_code == 200, resp.text
    approved = [
        (e.record_review.record_type, e.record_review.record_id)
        for e in _events_after(db_session, last)
        if e.to_status is RecordReviewStatus.approved
    ]
    assert entries(db_session, approved) == plan["would_approve"]
    assert resp.json()["approved_record_count"] == len(plan["would_approve"])
    assert [(r["record_type"], r["record_ref"], r["reason"]) for r in resp.json()["skipped_records"]] == [
        (e["record_type"], e["record_ref"], e["reason"]) for e in plan["would_refuse"]
    ]
    for record in (world.source_refused_kinetics, world.reference_thermo, world.superseded_network):
        assert review_status(db_session, *record) != "approved"
    assert review_status(db_session, *world.superseded_network) == "deprecated"
    assert review_status(db_session, *world.source_refused_kinetics) == "not_reviewed"


def test_approve_follows_the_plan_it_is_given(
    client, db_session, login_as, monkeypatch, _api_curator_user, _api_test_user
) -> None:
    curator = login_as(_api_curator_user)
    world = build_plan_world(db_session, _api_test_user, curator)
    check_required_records(db_session, world.submission.id, curator)
    real = submission_service.plan_submission_approval
    dropped = RecordRef(*world.clean_thermo)

    def without_one(*args, **kwargs):
        plan = real(*args, **kwargs)
        return dataclasses.replace(
            plan,
            approve_targets=[t for t in plan.approve_targets if t != dropped],
            would_approve=[t for t in plan.would_approve if t != dropped],
        )

    monkeypatch.setattr(submission_service, "plan_submission_approval", without_one)

    resp = client.post(f"/api/v1/submissions/{world.submission.id}/approve")

    assert resp.status_code == 200, resp.text
    assert review_status(db_session, *world.clean_thermo) == "not_reviewed"
    assert review_status(db_session, *world.statmech_thermo) == "approved"
    listed = approval_event(db_session, world.submission.id).details_json["approved_records"]
    assert entries(db_session, [world.clean_thermo])[0] not in listed
    assert entries(db_session, [world.statmech_thermo])[0] in listed
    assert resp.json()["approved_record_count"] == len(listed)


def _superseding_world(session, uploader_id: int, curator, client):
    """A submission superseding an approved one; 24 of its records have no review row, so the approval creates them."""
    species_entry = entry(session)
    kept = make_statmech(session, species_entry=species_entry)
    old_records = [(T.statmech, kept.id), *calculations_of(session, (T.statmech, kept.id))]
    old = make_submission(session, uploader_id, old_records)
    check_required_records(session, old.id, curator)
    assert client.post(f"/api/v1/submissions/{old.id}/approve").status_code == 200

    replacement = make_statmech(session, species_entry=species_entry)
    records = [(T.statmech, replacement.id), *calculations_of(session, (T.statmech, replacement.id))]
    filler = [(T.species, make_species(session).id) for _ in range(24)]
    new = make_submission(session, uploader_id, records, supersedes=old, unreviewed=filler)
    return old, new, (T.statmech, kept.id), (T.statmech, replacement.id)


def test_every_event_of_the_act_points_at_its_audit_event(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    curator = login_as(_api_curator_user)
    _old, new, kept, replacement = _superseding_world(db_session, _api_test_user, curator, client)
    check_required_records(db_session, new.id, curator)
    last = _last_event_id(db_session)

    resp = client.post(f"/api/v1/submissions/{new.id}/approve")

    assert resp.status_code == 200, resp.text
    event = approval_event(db_session, new.id)
    written = [e for e in _events_after(db_session, last) if e.event_kind is not RecordReviewEventKind.basis_change]
    kinds = {e.event_kind for e in written}
    assert RecordReviewEventKind.created in kinds and RecordReviewEventKind.status_change in kinds
    assert RecordReviewStatus.deprecated in {e.to_status for e in written}
    assert {e.submission_audit_event_id for e in written} == {event.id}
    approved = [
        (e.record_review.record_type, e.record_review.record_id)
        for e in written
        if e.to_status is RecordReviewStatus.approved
    ]
    assert entries(db_session, approved) == event.details_json["approved_records"]
    assert review_status(db_session, *kept) == "deprecated"
    assert review_status(db_session, *replacement) == "approved"


def test_a_replacing_record_is_approved_in_the_order_the_plan_lists(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    """Two same-depth products, the first in link order replacing an earlier record: plan, act and event agree."""
    curator = login_as(_api_curator_user)
    species_entry = entry(db_session)
    earlier = make_statmech(db_session, species_entry=species_entry)
    old_records = [(T.statmech, earlier.id), *calculations_of(db_session, (T.statmech, earlier.id))]
    old = make_submission(db_session, _api_test_user, old_records)
    check_required_records(db_session, old.id, curator)
    assert client.post(f"/api/v1/submissions/{old.id}/approve").status_code == 200

    replacement = make_statmech(db_session, species_entry=species_entry)
    unrelated = make_statmech(db_session, species_entry=entry(db_session))
    records = [
        (T.statmech, replacement.id),
        (T.statmech, unrelated.id),
        *calculations_of(db_session, (T.statmech, replacement.id), (T.statmech, unrelated.id)),
    ]
    new = make_submission(db_session, _api_test_user, records, supersedes=old)
    check_required_records(db_session, new.id, curator)
    plan = client.get(f"/api/v1/submissions/{new.id}/approval-plan").json()
    last = _last_event_id(db_session)

    resp = client.post(f"/api/v1/submissions/{new.id}/approve")

    assert resp.status_code == 200, resp.text
    written = [
        e
        for e in _events_after(db_session, last)
        if e.event_kind is RecordReviewEventKind.status_change and e.to_status is RecordReviewStatus.approved
    ]
    approved = [(e.record_review.record_type, e.record_review.record_id) for e in written]
    assert entries(db_session, approved) == plan["would_approve"]
    assert approval_event(db_session, new.id).details_json["approved_records"] == plan["would_approve"]
    listed = [e["record_ref"] for e in plan["would_approve"]]
    assert listed.index(ref(db_session, T.statmech, unrelated.id)) < listed.index(
        ref(db_session, T.statmech, replacement.id)
    )


def test_the_approval_event_lists_approved_and_refused_records(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    curator = login_as(_api_curator_user)
    world = build_plan_world(db_session, _api_test_user, curator)
    check_required_records(db_session, world.submission.id, curator)
    plan = client.get(f"/api/v1/submissions/{world.submission.id}/approval-plan").json()

    resp = client.post(f"/api/v1/submissions/{world.submission.id}/approve")

    assert resp.status_code == 200, resp.text
    details = approval_event(db_session, world.submission.id).details_json
    assert details["scope"] == {"kind": "submission", "submission_ref": world.submission.public_ref}
    assert details["approved_records"] == plan["would_approve"]
    assert details["refused_records"] == [
        {"record_type": e["record_type"], "record_ref": e["record_ref"], "reason": e["reason"]}
        for e in plan["would_refuse"]
    ]
    assert {e["reason"] for e in details["refused_records"]} == {
        "required_sources_not_approved",
        "evidence_basis_not_approvable",
    }
    assert [e["record_ref"] for e in details["skipped_superseded_records"]] == [
        ref(db_session, *world.superseded_network)
    ]


def test_a_submission_that_approves_nothing_still_records_its_scope(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    curator = login_as(_api_curator_user)
    network = approved_network(db_session, "act-held", curator)
    submission = make_submission(db_session, _api_test_user, [(T.network, network.id)])
    check_required_records(db_session, submission.id, curator)

    resp = client.post(f"/api/v1/submissions/{submission.id}/approve")

    assert resp.status_code == 200, resp.text
    details = approval_event(db_session, submission.id).details_json
    assert details["scope"] == {"kind": "submission", "submission_ref": submission.public_ref}
    assert details["approved_records"] == []
    assert details["refused_records"] == []


def test_single_and_bulk_approvals_leave_the_act_column_null(
    client, db_session, login_as, _api_curator_user
) -> None:
    curator = login_as(_api_curator_user)
    single = make_species(db_session)
    ensure_record_review(db_session, record_type=T.species, record_id=single.id)
    resp = client.patch(f"/api/v1/record-reviews/species/{single.id}", json={"status": "approved"})
    assert resp.status_code == 200, resp.text

    bulk = [make_species(db_session) for _ in range(2)]
    for item in bulk:
        ensure_record_review(db_session, record_type=T.species, record_id=item.id)
    bulk_set_record_review_status(
        db_session,
        targets=[RecordRef(T.species, item.id) for item in bulk],
        status=RecordReviewStatus.approved,
        actor=curator,
    )

    approved, stamped = db_session.execute(
        text(
            "SELECT count(*) FILTER (WHERE to_status = 'approved'), "
            "count(*) FILTER (WHERE submission_audit_event_id IS NOT NULL) FROM record_review_event"
        )
    ).one()
    assert approved == 3
    assert stamped == 0
