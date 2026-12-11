"""``GET /submissions/{id}/approval-plan``: a curator's dry run of approving a submission, written to nothing."""

from __future__ import annotations

import re

from sqlalchemy import text

from app.db.models.common import SubmissionRecordType
from tests._approval_plan_world import approved_network, build_plan_world, entries, make_submission, ref, row_counts
from tests._approval_sample import check_required_records
from tests.api._machine_review_job_routes_support import anon_client  # noqa: F401

T = SubmissionRecordType
_REF = re.compile(r"^[a-z]+_[a-z0-9]{8,}$")


def _plan(client, submission_id: int):
    return client.get(f"/api/v1/submissions/{submission_id}/approval-plan")


def _walk(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key, item
            yield from _walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


def test_approval_plan_writes_nothing(client, db_session, login_as, _api_curator_user, _api_test_user) -> None:
    curator = login_as(_api_curator_user)
    world = build_plan_world(db_session, _api_test_user, curator)
    # A stored basis that no longer matches what the records derive to: approving would restamp it, the plan must not.
    db_session.execute(
        text(
            "UPDATE record_review SET evidence_basis = 'none', evidence_gaps = '{}' "
            "WHERE record_type = 'thermo' AND record_id = :i"
        ),
        {"i": world.clean_thermo[1]},
    )
    db_session.flush()
    stale = db_session.execute(
        text(
            "SELECT evidence_basis::text, basis_checked_at FROM record_review "
            "WHERE record_type = 'thermo' AND record_id = :i"
        ),
        {"i": world.clean_thermo[1]},
    ).one()
    before = row_counts(db_session)

    resp = _plan(client, world.submission.id)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["submission_ref"] == world.submission.public_ref
    assert entries(db_session, [world.clean_thermo])[0] in body["would_approve"]
    assert row_counts(db_session) == before
    assert (
        db_session.execute(
            text(
                "SELECT evidence_basis::text, basis_checked_at FROM record_review "
                "WHERE record_type = 'thermo' AND record_id = :i"
            ),
            {"i": world.clean_thermo[1]},
        ).one()
        == stale
    )


def test_approval_plan_is_curator_only(
    client, db_session, login_as, anon_client, _api_curator_user, _api_admin_user, _api_test_user  # noqa: F811
) -> None:
    curator = login_as(_api_curator_user)
    world = build_plan_world(db_session, _api_test_user, curator)
    path = f"/api/v1/submissions/{world.submission.id}/approval-plan"

    login_as(_api_test_user)
    assert client.get(path).status_code == 403
    assert anon_client.get(path).status_code == 401
    login_as(_api_curator_user)
    assert client.get(path).status_code == 200
    login_as(_api_admin_user)
    assert client.get(path).status_code == 200


def test_approval_plan_of_a_missing_submission_is_404(client, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)

    assert _plan(client, 2_000_000_000).status_code == 404


def test_approval_plan_names_records_by_ref_only(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    curator = login_as(_api_curator_user)
    world = build_plan_world(db_session, _api_test_user, curator)

    body = _plan(client, world.submission.id).json()

    assert not [key for key, _ in _walk(body) if key.endswith("_id") or key == "id"]
    refs = [item for key, item in _walk(body) if key in {"record_ref", "superseded_by_ref", "submission_ref"}]
    assert refs and all(_REF.match(item) for item in refs), refs
    assert body["submission_ref"] == world.submission.public_ref
    kinetics = next(e for e in body["would_refuse"] if e["record_type"] == "kinetics")
    assert kinetics["record_ref"] == ref(db_session, *world.source_refused_kinetics)
    assert kinetics["reason"] == "required_sources_not_approved"
    assert body["refusal_code"] == "submission_review_incomplete"


def test_approval_plan_of_an_approved_submission_is_refused_as_the_approval_is(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    curator = login_as(_api_curator_user)
    network = approved_network(db_session, "plan-closed", curator)
    submission = make_submission(db_session, _api_test_user, [(T.network, network.id)])
    check_required_records(db_session, submission.id, curator)
    assert client.post(f"/api/v1/submissions/{submission.id}/approve").status_code == 200

    planned = _plan(client, submission.id)
    approved_again = client.post(f"/api/v1/submissions/{submission.id}/approve")

    assert planned.status_code == approved_again.status_code == 400
    assert planned.json()["detail"] == approved_again.json()["detail"]
