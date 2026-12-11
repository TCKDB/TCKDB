"""The plan of a submission approval: where each linked record goes, read without writing."""

from __future__ import annotations

from sqlalchemy import select

from app.db.models.common import RecordReviewStatus, SubmissionAuditEventKind, SubmissionRecordType
from app.db.models.record_review import RecordReview
from app.db.models.submission import SubmissionAuditEvent
from app.services import submission as submission_service
from app.services.evidence_basis_recheck import RECHECKED_KEY
from app.services.record_review import ensure_record_review, set_record_review_status
from tests._approval_plan_world import build_plan_world, entries, make_submission, ref, row_counts
from tests._approval_sample import check_required_records
from tests._approval_sources_world import linked_calculations
from tests.services.scientific_read._factories import make_species, make_species_entry, make_thermo_scalar

T = SubmissionRecordType


def _keys(targets) -> list[tuple[SubmissionRecordType, int]]:
    return [(t.record_type, t.record_id) for t in targets]


def _pairs(records) -> list[tuple[str, str]]:
    return [(e["record_type"], e["record_ref"]) for e in records]


def test_the_plan_puts_every_linked_record_in_one_bucket(
    db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    curator = login_as(_api_curator_user)
    world = build_plan_world(db_session, _api_test_user, curator)

    plan = submission_service.plan_submission_approval(db_session, world.submission)

    approve = _keys(plan.would_approve)
    assert world.clean_thermo in approve
    assert world.statmech in approve
    assert world.statmech_thermo in approve
    assert world.source_refused_kinetics not in approve
    assert world.reference_thermo not in approve

    refused = {(e["record_type"], e["record_ref"]): e for e in plan.would_refuse}
    kinetics = refused[("kinetics", ref(db_session, *world.source_refused_kinetics))]
    assert kinetics["reason"] == "required_sources_not_approved"
    assert kinetics["required_sources"] == [
        {
            "record_type": "calculation",
            "record_ref": ref(db_session, T.calculation, world.outside_calculation),
            "role": "freq",
            "review_status": "not_reviewed",
        }
    ]
    reference = refused[("thermo", ref(db_session, *world.reference_thermo))]
    assert reference["reason"] == "evidence_basis_not_approvable"
    assert len(refused) == 2

    assert plan.skipped_superseded == [
        {
            "record_type": "network",
            "record_ref": ref(db_session, *world.superseded_network),
            "superseded_by_ref": ref(db_session, *world.successor_network),
        }
    ]
    assert _keys(plan.already_approved) == [world.successor_network]

    buckets = [
        _pairs(plan.entries(plan.would_approve)),
        _pairs(plan.entries(plan.already_approved)),
        _pairs(plan.would_refuse),
        _pairs(plan.skipped_superseded),
    ]
    linked = _pairs(entries(db_session, world.records))
    assert sum(len(bucket) for bucket in buckets) == len(linked)
    assert set().union(*map(set, buckets)) == set(linked)


def test_every_source_is_planned_before_the_record_resting_on_it(
    db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    curator = login_as(_api_curator_user)
    world = build_plan_world(db_session, _api_test_user, curator)

    approve = _keys(submission_service.plan_submission_approval(db_session, world.submission).would_approve)

    for record in (world.statmech, world.statmech_thermo, world.clean_thermo):
        for calculation_id, _role in linked_calculations(db_session, *record):
            assert approve.index((T.calculation, calculation_id)) < approve.index(record), record
    assert approve.index(world.statmech) < approve.index(world.statmech_thermo)


def test_plan_refusal_code_tracks_the_sample(db_session, login_as, _api_curator_user, _api_test_user) -> None:
    curator = login_as(_api_curator_user)
    world = build_plan_world(db_session, _api_test_user, curator)

    unchecked = submission_service.plan_submission_approval(db_session, world.submission)
    assert unchecked.refusal_code == "submission_review_incomplete"

    check_required_records(db_session, world.submission.id, curator)

    assert submission_service.plan_submission_approval(db_session, world.submission).refusal_code is None


def test_plan_names_the_code_approval_refuses_with(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    curator = login_as(_api_curator_user)
    unbacked = make_thermo_scalar(
        db_session, species_entry=make_species_entry(db_session, make_species(db_session)), backed=False
    )
    nothing = make_submission(db_session, _api_test_user, [(T.thermo, unbacked.id)])
    rejected_species = make_species(db_session)
    ensure_record_review(db_session, record_type=T.species, record_id=rejected_species.id)
    set_record_review_status(
        db_session,
        record_type=T.species,
        record_id=rejected_species.id,
        status=RecordReviewStatus.rejected,
        actor=curator,
    )
    blocked = make_submission(db_session, _api_test_user, [(T.species, rejected_species.id)])

    cases = ((nothing, "submission_has_no_approvable_record"), (blocked, "submission_approval_blocked"))
    for submission, code in cases:
        plan = submission_service.plan_submission_approval(db_session, submission)
        assert plan.refusal_code == code
        resp = client.post(f"/api/v1/submissions/{submission.id}/approve")
        assert resp.status_code == 409, resp.text
        assert resp.json()["code"] == code


def test_the_plan_writes_nothing_and_stamps_no_basis(db_session, login_as, _api_curator_user, _api_test_user) -> None:
    curator = login_as(_api_curator_user)
    world = build_plan_world(db_session, _api_test_user, curator)
    before = row_counts(db_session)
    stored = {
        row.id: (row.evidence_basis, row.basis_checked_at, row.evidence_gaps)
        for row in db_session.scalars(select(RecordReview))
    }

    submission_service.plan_submission_approval(db_session, world.submission)

    assert row_counts(db_session) == before
    db_session.expire_all()
    assert stored == {
        row.id: (row.evidence_basis, row.basis_checked_at, row.evidence_gaps)
        for row in db_session.scalars(select(RecordReview))
    }
    assert RECHECKED_KEY not in db_session.info
    assert (
        db_session.scalar(
            select(SubmissionAuditEvent.id).where(
                SubmissionAuditEvent.submission_id == world.submission.id,
                SubmissionAuditEvent.event_kind == SubmissionAuditEventKind.curator_approved,
            )
        )
        is None
    )
