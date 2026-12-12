"""Approving a submission approves its records in dependency order and refuses a record whose sources stay open."""

from __future__ import annotations

from sqlalchemy import select

from app.db.models.common import SubmissionAuditEventKind, SubmissionKind
from app.db.models.submission import SubmissionAuditEvent
from app.services.record_refs import resolve_record_public_refs
from app.services.record_review import ensure_record_review
from app.services.submission import create_submission, link_record
from tests._approval_plan_world import without_act_keys
from tests._approval_sample import check_required_records
from tests._approval_sources_world import (
    T,
    approval_order,
    approve,
    approve_calculations,
    entry,
    linked_calculations,
    reaction_world,
    review_status,
    transition_state_entries_of,
)
from tests.services.scientific_read._backing import back_with_outputs
from tests.services.scientific_read._factories import make_kinetics, make_statmech, make_thermo_scalar


def _submission(session, uploader_id: int, records, *, supersedes=None):
    submission = create_submission(
        session,
        created_by=uploader_id,
        submission_kind=SubmissionKind.thermo,
        title="sources",
        supersedes_submission_id=supersedes.id if supersedes is not None else None,
    )
    session.flush()
    for record_type, record_id in records:
        ensure_record_review(session, record_type=record_type, record_id=record_id, submission_id=submission.id)
        link_record(session, submission=submission, record_type=record_type, record_id=record_id)
    session.flush()
    return submission


def _approve(client, session, submission, curator_id: int):
    check_required_records(session, submission.id, curator_id)
    return client.post(f"/api/v1/submissions/{submission.id}/approve")


def _ref(session, record_type, record_id) -> str:
    return resolve_record_public_refs(session, [(record_type, record_id)])[(record_type, record_id)]


def _calculations_of(session, *records):
    return [(T.calculation, c) for record_type, record_id in records for c, _ in linked_calculations(session, record_type, record_id)]


def _statmech_and_thermo(session):
    species_entry = entry(session)
    statmech = make_statmech(session, species_entry=species_entry)
    thermo = make_thermo_scalar(session, species_entry=species_entry, statmech_id=statmech.id)
    back_with_outputs(session, T.thermo, thermo.id)
    return statmech, thermo


def test_submission_approves_sources_and_products_in_one_act(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    statmech, thermo = _statmech_and_thermo(db_session)
    calculations = _calculations_of(db_session, (T.statmech, statmech.id), (T.thermo, thermo.id))
    # The records come first and the calculations they rest on last.
    records = [(T.thermo, thermo.id), (T.statmech, statmech.id), *calculations]
    submission = _submission(db_session, _api_test_user, records)

    resp = _approve(client, db_session, submission, _api_curator_user)

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == []
    for record_type, record_id in records:
        assert review_status(db_session, record_type, record_id) == "approved", (record_type, record_id)
    order = approval_order(db_session, records)
    for source, product in (
        ((T.statmech, statmech.id), (T.thermo, thermo.id)),
        *[((T.calculation, c), (T.statmech, statmech.id)) for c, _ in linked_calculations(db_session, T.statmech, statmech.id)],
        *[((T.calculation, c), (T.thermo, thermo.id)) for c, _ in linked_calculations(db_session, T.thermo, thermo.id)],
    ):
        assert order.index(source) < order.index(product)


def test_kinetics_with_outside_source_skipped_and_submission_approved(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    reaction_entry, _ts, tse = reaction_world(db_session)
    kinetics = make_kinetics(db_session, reaction_entry=reaction_entry)
    outside = next(c for c, role in linked_calculations(db_session, T.kinetics, kinetics.id) if role == "freq")
    clean = make_thermo_scalar(db_session, species_entry=entry(db_session))
    own = [c for c, _ in linked_calculations(db_session, T.kinetics, kinetics.id) if c != outside]
    own_thermo = [c for c, _ in linked_calculations(db_session, T.thermo, clean.id)]
    records = [
        (T.kinetics, kinetics.id),
        (T.thermo, clean.id),
        (T.transition_state_entry, tse.id),
        *[(T.calculation, c) for c in dict.fromkeys(own + own_thermo)],
    ]
    submission = _submission(db_session, _api_test_user, records)

    resp = _approve(client, db_session, submission, _api_curator_user)

    assert resp.status_code == 200, resp.text
    skipped = [
        {
            "record_type": "kinetics",
            "record_ref": _ref(db_session, T.kinetics, kinetics.id),
            "evidence_basis": "calculations_with_outputs",
            "evidence_gaps": [],
            "reason": "required_sources_not_approved",
            "superseded_record_refs": [],
            "required_sources": [
                {
                    "record_type": "calculation",
                    "record_ref": _ref(db_session, T.calculation, outside),
                    "role": "freq",
                    "review_status": "not_reviewed",
                }
            ],
        }
    ]
    assert resp.json()["skipped_records"] == skipped
    assert review_status(db_session, T.kinetics, kinetics.id) == "not_reviewed"
    assert review_status(db_session, T.thermo, clean.id) == "approved"
    for record_type, record_id in records[1:]:
        assert review_status(db_session, record_type, record_id) == "approved"
    event = db_session.scalar(
        select(SubmissionAuditEvent).where(
            SubmissionAuditEvent.submission_id == submission.id,
            SubmissionAuditEvent.event_kind == SubmissionAuditEventKind.curator_approved,
        )
    )
    assert without_act_keys(event.details_json) == {"skipped_unapprovable_records": skipped}


def test_refused_statmech_refuses_citing_thermo_and_names_it(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    statmech, thermo = _statmech_and_thermo(db_session)
    clean = make_thermo_scalar(db_session, species_entry=entry(db_session))
    approve_calculations(db_session, T.thermo, thermo.id)
    approve_calculations(db_session, T.statmech, statmech.id, leave_roles=frozenset({"freq"}))
    records = [
        (T.statmech, statmech.id),
        (T.thermo, thermo.id),
        (T.thermo, clean.id),
        *[(T.calculation, c) for c, _ in linked_calculations(db_session, T.thermo, clean.id)],
    ]
    submission = _submission(db_session, _api_test_user, records)

    resp = _approve(client, db_session, submission, _api_curator_user)

    assert resp.status_code == 200, resp.text
    skipped = {e["record_type"]: e for e in resp.json()["skipped_records"]}
    assert set(skipped) == {"statmech", "thermo"}
    assert skipped["thermo"]["reason"] == "required_sources_not_approved"
    assert skipped["thermo"]["required_sources"] == [
        {
            "record_type": "statmech",
            "record_ref": _ref(db_session, T.statmech, statmech.id),
            "role": "statmech",
            "review_status": "not_reviewed",
        }
    ]
    assert review_status(db_session, T.thermo, thermo.id) == "not_reviewed"
    assert review_status(db_session, T.thermo, clean.id) == "approved"


def test_only_source_refused_products_refuses_the_approval(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    thermo = make_thermo_scalar(db_session, species_entry=entry(db_session))
    approve_calculations(db_session, T.thermo, thermo.id, leave_roles=frozenset({"freq"}))
    submission = _submission(db_session, _api_test_user, [(T.thermo, thermo.id)])

    resp = _approve(client, db_session, submission, _api_curator_user)

    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["code"] == "submission_has_no_approvable_record"
    assert [(r["record_type"], r.get("record_ref")) for r in body["context"]["blocking_records"]] == [
        ("thermo", _ref(db_session, T.thermo, thermo.id))
    ]
    assert review_status(db_session, T.thermo, thermo.id) == "not_reviewed"


def test_superseded_records_kept_when_replacement_refused_for_sources(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    species_entry = entry(db_session)
    kept = make_statmech(db_session, species_entry=species_entry)
    old_records = [(T.statmech, kept.id), *_calculations_of(db_session, (T.statmech, kept.id))]
    old = _submission(db_session, _api_test_user, old_records)
    assert _approve(client, db_session, old, _api_curator_user).status_code == 200
    assert review_status(db_session, T.statmech, kept.id) == "approved"

    replacement = make_statmech(db_session, species_entry=species_entry)
    clean = make_thermo_scalar(db_session, species_entry=entry(db_session))
    new_records = [(T.statmech, replacement.id), (T.thermo, clean.id), *_calculations_of(db_session, (T.thermo, clean.id))]
    new = _submission(db_session, _api_test_user, new_records, supersedes=old)

    resp = _approve(client, db_session, new, _api_curator_user)

    assert resp.status_code == 200, resp.text
    (entry_out,) = resp.json()["skipped_records"]
    assert entry_out["reason"] == "required_sources_not_approved"
    assert entry_out["superseded_record_refs"] == [_ref(db_session, T.statmech, kept.id)]
    assert review_status(db_session, T.statmech, replacement.id) == "not_reviewed"
    assert review_status(db_session, T.statmech, kept.id) == "approved"


def test_superseded_source_of_an_approved_record_is_kept_not_deprecated(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    species_entry = entry(db_session)
    statmech = make_statmech(db_session, species_entry=species_entry)
    back_with_outputs(db_session, T.statmech, statmech.id)
    old_records = [(T.statmech, statmech.id), *_calculations_of(db_session, (T.statmech, statmech.id))]
    old = _submission(db_session, _api_test_user, old_records)
    assert _approve(client, db_session, old, _api_curator_user).status_code == 200

    thermo = make_thermo_scalar(db_session, species_entry=species_entry, statmech_id=statmech.id)
    back_with_outputs(db_session, T.thermo, thermo.id)
    new_records = [(T.thermo, thermo.id), *_calculations_of(db_session, (T.thermo, thermo.id))]
    new = _submission(db_session, _api_test_user, new_records, supersedes=old)

    planned = client.get(f"/api/v1/submissions/{new.id}/approval-plan").json()
    statmech_ref = _ref(db_session, T.statmech, statmech.id)
    assert statmech_ref not in [r.get("record_ref") for r in planned["would_deprecate"]]
    assert {"record_type": "statmech", "record_ref": statmech_ref} in planned["superseded_records_kept"]

    resp = _approve(client, db_session, new, _api_curator_user)

    assert resp.status_code == 200, resp.text
    assert review_status(db_session, T.thermo, thermo.id) == "approved"
    assert review_status(db_session, T.statmech, statmech.id) == "approved"


def test_superseded_source_of_a_correction_record_approved_on_its_own_is_kept(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    species_entry = entry(db_session)
    statmech = make_statmech(db_session, species_entry=species_entry)
    back_with_outputs(db_session, T.statmech, statmech.id)
    old_records = [(T.statmech, statmech.id), *_calculations_of(db_session, (T.statmech, statmech.id))]
    old = _submission(db_session, _api_test_user, old_records)
    assert _approve(client, db_session, old, _api_curator_user).status_code == 200

    thermo = make_thermo_scalar(db_session, species_entry=species_entry, statmech_id=statmech.id)
    back_with_outputs(db_session, T.thermo, thermo.id)
    approve_calculations(db_session, T.thermo, thermo.id)
    approve(db_session, T.thermo, thermo.id)
    new_records = [(T.thermo, thermo.id), *_calculations_of(db_session, (T.thermo, thermo.id))]
    new = _submission(db_session, _api_test_user, new_records, supersedes=old)

    statmech_ref = _ref(db_session, T.statmech, statmech.id)
    planned = client.get(f"/api/v1/submissions/{new.id}/approval-plan").json()
    assert statmech_ref not in [r.get("record_ref") for r in planned["would_deprecate"]]
    assert {"record_type": "statmech", "record_ref": statmech_ref} in planned["superseded_records_kept"]

    resp = _approve(client, db_session, new, _api_curator_user)

    assert resp.status_code == 200, resp.text
    assert {"record_type": "statmech", "record_ref": statmech_ref} in resp.json()["superseded_records_kept"]
    assert review_status(db_session, T.statmech, statmech.id) == "approved"
    assert review_status(db_session, T.thermo, thermo.id) == "approved"


def test_a_source_replaced_through_an_earlier_submission_is_kept_and_reported(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    """The plan lists only what the immediate predecessor links; the approval also keeps what the chain replaces."""
    login_as(_api_curator_user)
    species_entry = entry(db_session)
    statmech = make_statmech(db_session, species_entry=species_entry)
    back_with_outputs(db_session, T.statmech, statmech.id)
    first = _submission(
        db_session, _api_test_user, [(T.statmech, statmech.id), *_calculations_of(db_session, (T.statmech, statmech.id))]
    )
    assert _approve(client, db_session, first, _api_curator_user).status_code == 200
    middle = _submission(db_session, _api_test_user, [], supersedes=first)

    replacement = make_statmech(db_session, species_entry=species_entry)
    back_with_outputs(db_session, T.statmech, replacement.id)
    thermo = make_thermo_scalar(db_session, species_entry=species_entry, statmech_id=statmech.id)
    back_with_outputs(db_session, T.thermo, thermo.id)
    last = _submission(
        db_session,
        _api_test_user,
        [
            (T.statmech, replacement.id),
            (T.thermo, thermo.id),
            *_calculations_of(db_session, (T.statmech, replacement.id), (T.thermo, thermo.id)),
        ],
        supersedes=middle,
    )
    statmech_ref = _ref(db_session, T.statmech, statmech.id)
    planned = client.get(f"/api/v1/submissions/{last.id}/approval-plan").json()
    assert planned["superseded_records_kept"] == []

    resp = _approve(client, db_session, last, _api_curator_user)

    assert resp.status_code == 200, resp.text
    assert review_status(db_session, T.statmech, statmech.id) == "approved"
    assert resp.json()["superseded_records_kept"] == [{"record_type": "statmech", "record_ref": statmech_ref}]
    event = db_session.scalars(
        select(SubmissionAuditEvent).where(
            SubmissionAuditEvent.submission_id == last.id,
            SubmissionAuditEvent.event_kind == SubmissionAuditEventKind.curator_approved,
        )
    ).one()
    assert event.details_json["superseded_records_kept"] == resp.json()["superseded_records_kept"]


def test_a_transition_state_entry_in_the_submission_is_approved_before_the_kinetics_resting_on_it(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    reaction_entry, _ts, tse = reaction_world(db_session)
    kinetics = make_kinetics(db_session, reaction_entry=reaction_entry)
    calculations = _calculations_of(db_session, (T.kinetics, kinetics.id))
    assert transition_state_entries_of(db_session, [c for _, c in calculations]) == [tse.id]
    records = [(T.kinetics, kinetics.id), (T.transition_state_entry, tse.id), *calculations]
    submission = _submission(db_session, _api_test_user, records)

    resp = _approve(client, db_session, submission, _api_curator_user)

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == []
    assert review_status(db_session, T.kinetics, kinetics.id) == "approved"


def test_an_entry_never_carries_a_null_basis() -> None:
    from app.services.record_review import unapprovable_entry

    assert unapprovable_entry(T.thermo, "ref", None)["evidence_basis"] == "none"
