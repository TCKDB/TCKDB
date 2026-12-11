"""Rejecting a submission leaves an identity record that other records use.

Identity records (species entry, reaction entry, conformer group) are shared
between deposits, so each case uploads twice through the real routes and rejects
or approves one of the two.
"""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import delete, select

from app.db.models.app_user import AppUser
from app.db.models.common import (
    RecordReviewStatus,
    SubmissionAuditEventKind,
    SubmissionRecordType,
    SubmissionStatus,
)
from app.db.models.kinetics import KineticsDetermination
from app.db.models.record_review import RecordReview
from app.db.models.submission import (
    Submission,
    SubmissionAuditEvent,
    SubmissionRecordLink,
)
from app.services.identity_dependents import identity_records_held_by
from app.services.record_refs import resolve_record_public_refs
from tests._approval_sample import check_required_as_logged_in_user
from tests.api.test_api_kinetics_declarations import (
    CHEBYSHEV,
    _determination,
    _standalone,
)
from tests.api.test_api_provenance_warnings import _thermo_payload
from tests.api.test_api_record_reviews import _hydrogen_conformer_payload
from tests.services.scientific_read._backing import approve_with_open_sources, back_submission

THERMO = "/api/v1/uploads/thermo"
KINETICS = "/api/v1/uploads/kinetics"
CONFORMERS = "/api/v1/uploads/conformers"
REUSED = "in_use_by_other_records"

T = SubmissionRecordType
S = RecordReviewStatus


def _upload(client, path: str, payload: dict) -> dict:
    resp = client.post(path, json=payload)
    assert resp.status_code == 201, resp.text[:800]
    return resp.json()


def _linked(db_session, submission_id: int) -> set[tuple[SubmissionRecordType, int]]:
    return {
        (link.record_type, link.record_id)
        for link in db_session.scalars(
            select(SubmissionRecordLink).where(
                SubmissionRecordLink.submission_id == submission_id,
                SubmissionRecordLink.record_type != T.artifact,
            )
        )
    }


def _statuses(db_session, submission_id: int) -> dict[tuple[SubmissionRecordType, int], RecordReviewStatus]:
    db_session.expire_all()
    keys = _linked(db_session, submission_id)
    out = {}
    for record_type, record_id in keys:
        out[(record_type, record_id)] = db_session.scalar(
            select(RecordReview.status).where(
                RecordReview.record_type == record_type,
                RecordReview.record_id == record_id,
            )
        )
    return out


def _deposited(statuses: dict) -> dict:
    """The statuses without the calculations a test added to back the deposit."""
    return {key: status for key, status in statuses.items() if key[0] is not T.calculation}


def _backing(statuses: dict) -> list:
    """The review status of each calculation linked to back the deposit."""
    return [status for key, status in sorted(statuses.items()) if key[0] is T.calculation]


def _ref(db_session, key: tuple[SubmissionRecordType, int]) -> str:
    return resolve_record_public_refs(db_session, [key])[key]


def _skipped(db_session, keys) -> list[dict]:
    return sorted(
        (
            {"record_type": key[0].value, "record_ref": _ref(db_session, key), "reason": REUSED}
            for key in keys
        ),
        key=lambda item: (item["record_type"], item["record_ref"]),
    )


def _reject(client, submission_id: int):
    return client.post(f"/api/v1/submissions/{submission_id}/reject", json={"reason": "wrong enthalpy"})


def _approve(client, submission_id: int):
    """Approve a deposit whose product records have the calculations and output logs approval needs."""
    back_submission(client._db_session, submission_id)
    check_required_as_logged_in_user(client, client._db_session, submission_id)
    return client.post(f"/api/v1/submissions/{submission_id}/approve")


def _sorted_skipped(body: dict) -> list[dict]:
    return sorted(body["skipped_records"], key=lambda item: (item["record_type"], item["record_ref"]))


def _two_thermo_deposits(client) -> tuple[dict, dict]:
    first = _upload(client, THERMO, _thermo_payload(h298_kj_mol=217.998))
    second = _upload(client, THERMO, _thermo_payload(h298_kj_mol=999.0))
    assert first["species_entry_id"] == second["species_entry_id"]
    return first, second


def _two_kinetics_deposits_on_one_reaction_entry(client, db_session, between=None) -> tuple[dict, dict, int]:
    first = _upload(client, KINETICS, _standalone(determination=_determination("set-A")))
    if between is not None:
        between(first)
    det = db_session.scalars(select(KineticsDetermination)).one()
    second = _upload(
        client,
        KINETICS,
        _standalone(**CHEBYSHEV, determination={"determination_ref": det.public_ref, "representation_role": "complete"}),
    )
    return first, second, det.reaction_entry_id


# ---------------------------------------------------------------------------
# A shared species entry
# ---------------------------------------------------------------------------


def test_rejecting_a_deposit_leaves_an_approved_species_entry_it_reused(
    client, db_session, login_as, _api_curator_user, _api_test_user
):
    first = _upload(client, THERMO, _thermo_payload(h298_kj_mol=217.998))
    login_as(_api_curator_user)
    assert _approve(client, first["submission_id"]).status_code == 200
    entry = (T.species_entry, first["species_entry_id"])

    login_as(_api_test_user)
    second = _upload(client, THERMO, _thermo_payload(h298_kj_mol=999.0))
    assert second["species_entry_id"] == first["species_entry_id"]

    login_as(_api_curator_user)
    resp = _reject(client, second["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "rejected"
    assert resp.json()["skipped_records"] == _skipped(db_session, [entry])
    assert _statuses(db_session, second["submission_id"]) == {
        (T.thermo, second["id"]): S.rejected,
        entry: S.approved,
    }
    assert _statuses(db_session, first["submission_id"]) == {
        (T.thermo, first["id"]): S.approved,
        entry: S.approved,
    }


def test_rejecting_a_deposit_leaves_a_not_reviewed_species_entry_it_reused(
    client, db_session, login_as, _api_curator_user
):
    first, second = _two_thermo_deposits(client)
    entry = (T.species_entry, first["species_entry_id"])
    login_as(_api_curator_user)

    resp = _reject(client, second["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == _skipped(db_session, [entry])
    assert _statuses(db_session, second["submission_id"]) == {
        (T.thermo, second["id"]): S.rejected,
        entry: S.not_reviewed,
    }

    # The deposit that created the entry is still approvable, and readers still see it.
    approved = _approve(client, first["submission_id"])
    assert approved.status_code == 200, approved.text
    assert _statuses(db_session, first["submission_id"]) == {
        (T.thermo, first["id"]): S.approved,
        entry: S.approved,
    }
    read = client.get(f"/api/v1/scientific/species-entries/{first['species_entry_id']}/thermo")
    assert read.status_code == 200, read.text
    assert [r["thermo_ref"] for r in read.json()["records"]] == [_ref(db_session, (T.thermo, first["id"]))]
    found = client.get("/api/v1/scientific/species/search", params={"smiles": "[H]"})
    assert found.status_code == 200, found.text
    assert _ref(db_session, entry) in found.text


def test_the_skipped_records_are_recorded_on_the_rejection_event(
    client, db_session, login_as, _api_curator_user
):
    first, second = _two_thermo_deposits(client)
    login_as(_api_curator_user)

    assert _reject(client, second["submission_id"]).status_code == 200

    event = db_session.scalars(
        select(SubmissionAuditEvent).where(
            SubmissionAuditEvent.submission_id == second["submission_id"],
            SubmissionAuditEvent.event_kind == SubmissionAuditEventKind.curator_rejected,
        )
    ).one()
    assert event.details_json == {
        "skipped_in_use_records": _skipped(db_session, [(T.species_entry, first["species_entry_id"])])
    }


def test_rejecting_the_first_deposit_leaves_the_species_entry_the_second_uses(
    client, db_session, login_as, _api_curator_user
):
    first, second = _two_thermo_deposits(client)
    entry = (T.species_entry, first["species_entry_id"])
    login_as(_api_curator_user)

    resp = _reject(client, first["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == _skipped(db_session, [entry])
    assert _statuses(db_session, first["submission_id"]) == {
        (T.thermo, first["id"]): S.rejected,
        entry: S.not_reviewed,
    }
    approved = _approve(client, second["submission_id"])
    assert approved.status_code == 200, approved.text
    assert _statuses(db_session, second["submission_id"]) == {
        (T.thermo, second["id"]): S.approved,
        entry: S.approved,
    }


def test_a_species_entry_nothing_else_uses_is_rejected_with_its_deposit(
    client, db_session, login_as, _api_curator_user
):
    only = _upload(client, THERMO, _thermo_payload())
    login_as(_api_curator_user)

    resp = _reject(client, only["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == []
    assert _statuses(db_session, only["submission_id"]) == {
        (T.thermo, only["id"]): S.rejected,
        (T.species_entry, only["species_entry_id"]): S.rejected,
    }


# ---------------------------------------------------------------------------
# A shared reaction entry and a shared conformer group
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("first_is_approved", [True, False])
def test_rejecting_a_deposit_leaves_a_reaction_entry_it_reused(
    client, db_session, login_as, _api_curator_user, _api_test_user, first_is_approved
):
    def approve_first(first: dict) -> None:
        if first_is_approved:
            login_as(_api_curator_user)
            assert _approve(client, first["submission_id"]).status_code == 200
            login_as(_api_test_user)

    first, second, reaction_entry_id = _two_kinetics_deposits_on_one_reaction_entry(
        client, db_session, between=approve_first
    )
    shared = _linked(db_session, first["submission_id"]) & _linked(db_session, second["submission_id"])
    assert (T.reaction_entry, reaction_entry_id) in shared
    own = _linked(db_session, second["submission_id"]) - shared
    assert (T.kinetics, second["id"]) in own
    kept = S.approved if first_is_approved else S.not_reviewed
    login_as(_api_curator_user)

    resp = _reject(client, second["submission_id"])

    assert resp.status_code == 200, resp.text
    assert _sorted_skipped(resp.json()) == _skipped(db_session, shared)
    statuses = _statuses(db_session, second["submission_id"])
    assert {key: statuses[key] for key in shared} == dict.fromkeys(shared, kept)
    assert {key: statuses[key] for key in own} == dict.fromkeys(own, S.rejected)
    if not first_is_approved:
        assert _approve(client, first["submission_id"]).status_code == 200
        assert set(_statuses(db_session, first["submission_id"]).values()) == {S.approved}


@pytest.mark.parametrize("first_is_approved", [True, False])
def test_rejecting_a_deposit_leaves_a_conformer_group_it_reused(
    client, db_session, login_as, _api_curator_user, _api_test_user, first_is_approved
):
    first = _upload(client, CONFORMERS, _hydrogen_conformer_payload(label="first"))
    if first_is_approved:
        login_as(_api_curator_user)
        assert _approve(client, first["submission_id"]).status_code == 200
        login_as(_api_test_user)
    second = _upload(client, CONFORMERS, _hydrogen_conformer_payload(label="second"))
    assert second["conformer_group_id"] == first["conformer_group_id"]
    shared = _linked(db_session, first["submission_id"]) & _linked(db_session, second["submission_id"])
    assert {key[0] for key in shared} == {T.conformer_group, T.species_entry}
    own = _linked(db_session, second["submission_id"]) - shared
    assert {key[0] for key in own} == {T.conformer_observation, T.calculation}
    kept = S.approved if first_is_approved else S.not_reviewed
    login_as(_api_curator_user)

    resp = _reject(client, second["submission_id"])

    assert resp.status_code == 200, resp.text
    assert _sorted_skipped(resp.json()) == _skipped(db_session, shared)
    statuses = _statuses(db_session, second["submission_id"])
    assert {key: statuses[key] for key in shared} == dict.fromkeys(shared, kept)
    assert {key: statuses[key] for key in own} == dict.fromkeys(own, S.rejected)
    if not first_is_approved:
        assert _approve(client, first["submission_id"]).status_code == 200
        assert set(_statuses(db_session, first["submission_id"]).values()) == {S.approved}


# ---------------------------------------------------------------------------
# A rejected record, or a rejected submission, does not hold an identity record
# ---------------------------------------------------------------------------


def test_rejecting_the_second_of_two_deposits_rejects_the_entry_the_first_no_longer_holds(
    client, db_session, login_as, _api_curator_user
):
    first, second = _two_thermo_deposits(client)
    entry = (T.species_entry, first["species_entry_id"])
    login_as(_api_curator_user)
    assert _reject(client, first["submission_id"]).json()["skipped_records"] == _skipped(db_session, [entry])

    resp = _reject(client, second["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == []
    assert _statuses(db_session, second["submission_id"]) == {
        (T.thermo, second["id"]): S.rejected,
        entry: S.rejected,
    }


def test_rejecting_the_second_of_two_deposits_rejects_the_reaction_entry_the_first_no_longer_holds(
    client, db_session, login_as, _api_curator_user
):
    first, second, reaction_entry_id = _two_kinetics_deposits_on_one_reaction_entry(client, db_session)
    shared = _linked(db_session, first["submission_id"]) & _linked(db_session, second["submission_id"])
    assert (T.reaction_entry, reaction_entry_id) in shared
    login_as(_api_curator_user)
    held = _reject(client, first["submission_id"]).json()["skipped_records"]
    assert _ref(db_session, (T.reaction_entry, reaction_entry_id)) in {item["record_ref"] for item in held}

    resp = _reject(client, second["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == []
    assert set(_statuses(db_session, second["submission_id"]).values()) == {S.rejected}


def test_a_rejected_record_that_no_submission_links_does_not_hold_the_entry(
    client, db_session, login_as, _api_curator_user
):
    first, second = _two_thermo_deposits(client)
    entry = (T.species_entry, first["species_entry_id"])
    login_as(_api_curator_user)
    rejected = client.patch(f"/api/v1/record-reviews/thermo/{first['id']}", json={"status": "rejected"})
    assert rejected.status_code == 200, rejected.text
    db_session.execute(delete(SubmissionRecordLink).where(SubmissionRecordLink.submission_id == first["submission_id"]))
    db_session.flush()

    resp = _reject(client, second["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == []
    assert _statuses(db_session, second["submission_id"])[entry] is S.rejected


def test_a_thermo_record_that_is_not_rejected_still_holds_the_entry_of_a_rejected_deposit(
    client, db_session, login_as, _api_curator_user
):
    """Only the rejected record stops counting: the first deposit's thermo is
    approved, so the entry stays with it even though the second deposit is rejected."""
    first, second = _two_thermo_deposits(client)
    entry = (T.species_entry, first["species_entry_id"])
    login_as(_api_curator_user)
    assert _approve(client, first["submission_id"]).status_code == 200

    resp = _reject(client, second["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == _skipped(db_session, [entry])
    assert _statuses(db_session, second["submission_id"])[entry] is S.approved


def test_a_thermo_record_under_review_still_holds_the_entry(client, db_session, login_as, _api_curator_user):
    first, second = _two_thermo_deposits(client)
    entry = (T.species_entry, first["species_entry_id"])
    login_as(_api_curator_user)
    reopened = client.patch(f"/api/v1/record-reviews/thermo/{first['id']}", json={"status": "under_review"})
    assert reopened.status_code == 200, reopened.text
    db_session.execute(delete(SubmissionRecordLink).where(SubmissionRecordLink.submission_id == first["submission_id"]))
    db_session.flush()

    resp = _reject(client, second["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == _skipped(db_session, [entry])


def test_a_rejected_record_of_another_type_with_the_same_id_does_not_free_the_entry(
    client, db_session, login_as, _api_curator_user
):
    """A rejected calculation that happens to share the thermo record's id is not that thermo record."""
    first, second = _two_thermo_deposits(client)
    entry = (T.species_entry, first["species_entry_id"])
    db_session.add(
        RecordReview(
            record_type=T.calculation,
            record_id=first["id"],
            status=S.rejected,
            reviewed_by=_api_curator_user,
            reviewed_at=datetime(2026, 1, 1),
        )
    )
    db_session.execute(delete(SubmissionRecordLink).where(SubmissionRecordLink.submission_id == first["submission_id"]))
    db_session.flush()
    login_as(_api_curator_user)

    resp = _reject(client, second["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == _skipped(db_session, [entry])


def _rejected_kinetics_deposit_then_a_thermo_deposit(client, db_session, login_as, curator):
    """Species entry [H] is a participant of the reaction entry the kinetics deposit made. The kinetics deposit is
    rejected, so only its rejected submission links the reaction entry; a thermo deposit then uses [H]."""
    kinetics = _upload(client, KINETICS, _standalone(determination=_determination("set-A")))
    thermo = _upload(client, THERMO, _thermo_payload())
    entry = (T.species_entry, thermo["species_entry_id"])
    reaction_entry = db_session.scalars(select(KineticsDetermination)).one().reaction_entry_id
    login_as(curator)
    assert _reject(client, kinetics["submission_id"]).status_code == 200
    return thermo, entry, reaction_entry


def test_a_reaction_entry_reopened_after_its_deposit_was_rejected_still_holds_a_species_entry(
    client, db_session, login_as, _api_curator_user
):
    """The reaction entry is live again, so it holds its participant whatever submission links it."""
    thermo, entry, reaction_entry = _rejected_kinetics_deposit_then_a_thermo_deposit(
        client, db_session, login_as, _api_curator_user
    )
    # The identity records it rests on are reopened first.
    for record_type, record_id in sorted(
        identity_records_held_by(db_session, record_type=T.reaction_entry, record_id=reaction_entry),
        key=lambda key: (key[0].value, key[1]),
    ):
        if db_session.scalar(
            select(RecordReview.status).where(
                RecordReview.record_type == record_type, RecordReview.record_id == record_id
            )
        ) is S.rejected:
            reopened = client.patch(
                f"/api/v1/record-reviews/{record_type.value}/{record_id}", json={"status": "under_review"}
            )
            assert reopened.status_code == 200, reopened.text
    reopened = client.patch(f"/api/v1/record-reviews/reaction_entry/{reaction_entry}", json={"status": "under_review"})
    assert reopened.status_code == 200, reopened.text

    resp = _reject(client, thermo["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == _skipped(db_session, [entry])
    assert _statuses(db_session, thermo["submission_id"])[entry] is not S.rejected


def test_a_reaction_entry_rejected_with_its_deposit_does_not_hold_a_species_entry(
    client, db_session, login_as, _api_curator_user
):
    thermo, entry, _ = _rejected_kinetics_deposit_then_a_thermo_deposit(
        client, db_session, login_as, _api_curator_user
    )

    resp = _reject(client, thermo["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == []
    assert _statuses(db_session, thermo["submission_id"])[entry] is S.rejected


@pytest.mark.parametrize(
    "status",
    [
        SubmissionStatus.pending,
        SubmissionStatus.precheck_passed,
        SubmissionStatus.auto_flagged,
        SubmissionStatus.approved,
        SubmissionStatus.superseded,
        SubmissionStatus.failed,
    ],
)
def test_a_submission_that_is_not_rejected_holds_the_entry_it_links_whatever_its_status(
    client, db_session, login_as, _api_curator_user, status
):
    """Its thermo is rejected, so only the other submission's link can hold the entry."""
    first, second = _two_thermo_deposits(client)
    entry = (T.species_entry, first["species_entry_id"])
    login_as(_api_curator_user)
    rejected = client.patch(f"/api/v1/record-reviews/thermo/{first['id']}", json={"status": "rejected"})
    assert rejected.status_code == 200, rejected.text
    held = db_session.get(Submission, first["submission_id"])
    held.status = status
    if status is SubmissionStatus.approved:
        held.approved_by = _api_curator_user
    db_session.flush()

    resp = _reject(client, second["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == _skipped(db_session, [entry])
    assert _statuses(db_session, second["submission_id"])[entry] is not S.rejected


def test_a_pending_submission_that_links_the_entry_still_holds_it_when_its_thermo_is_rejected(
    client, db_session, login_as, _api_curator_user
):
    first, second = _two_thermo_deposits(client)
    entry = (T.species_entry, first["species_entry_id"])
    login_as(_api_curator_user)
    rejected = client.patch(f"/api/v1/record-reviews/thermo/{first['id']}", json={"status": "rejected"})
    assert rejected.status_code == 200, rejected.text

    resp = _reject(client, second["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == _skipped(db_session, [entry])


# ---------------------------------------------------------------------------
# Nothing shared, and a record the submission created that is already approved
# ---------------------------------------------------------------------------


def test_a_deposit_that_shares_nothing_has_every_linked_record_rejected(
    client, db_session, login_as, _api_curator_user
):
    only = _upload(client, CONFORMERS, _hydrogen_conformer_payload(label="only"))
    linked = _linked(db_session, only["submission_id"])
    assert {key[0] for key in linked} == {
        T.species_entry,
        T.conformer_group,
        T.conformer_observation,
        T.calculation,
    }
    login_as(_api_curator_user)

    resp = _reject(client, only["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "rejected"
    assert resp.json()["skipped_records"] == []
    assert _statuses(db_session, only["submission_id"]) == dict.fromkeys(linked, S.rejected)
    event = db_session.scalars(
        select(SubmissionAuditEvent).where(
            SubmissionAuditEvent.submission_id == only["submission_id"],
            SubmissionAuditEvent.event_kind == SubmissionAuditEventKind.curator_rejected,
        )
    ).one()
    assert event.details_json is None


def test_rejection_is_refused_when_a_record_the_deposit_created_is_approved(
    client, db_session, login_as, _api_curator_user
):
    only = _upload(client, THERMO, _thermo_payload())
    thermo = (T.thermo, only["id"])
    entry = (T.species_entry, only["species_entry_id"])
    login_as(_api_curator_user)
    back_submission(db_session, only["submission_id"], link_calculations=True)
    approve_with_open_sources(db_session, T.thermo, only["id"], db_session.get(AppUser, _api_curator_user))

    resp = _reject(client, only["submission_id"])

    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["code"] == "submission_rejection_blocked"
    assert body["context"] == {
        "submission_ref": db_session.get(Submission, only["submission_id"]).public_ref,
        "blocking_records": [
            {
                "record_type": "thermo",
                "record_ref": _ref(db_session, thermo),
                "review_status": "approved",
                "target_status": "rejected",
            }
        ],
    }
    # Refused before anything is written: the submission and its other record are as they were.
    db_session.expire_all()
    assert db_session.get(Submission, only["submission_id"]).status is SubmissionStatus.pending
    statuses = _statuses(db_session, only["submission_id"])
    assert _deposited(statuses) == {thermo: S.approved, entry: S.not_reviewed}
    assert _backing(statuses) == [S.not_reviewed]

    # Reopening the record is the way through.
    reopened = client.patch(f"/api/v1/record-reviews/thermo/{only['id']}", json={"status": "under_review"})
    assert reopened.status_code == 200, reopened.text
    assert _reject(client, only["submission_id"]).status_code == 200
    statuses = _statuses(db_session, only["submission_id"])
    assert _deposited(statuses) == {thermo: S.rejected, entry: S.rejected}
    # Rejecting the deposit rejects the calculations linked to it as well.
    assert _backing(statuses) == [S.rejected]


# ---------------------------------------------------------------------------
# Approval of a deposit that reuses a rejected record
# ---------------------------------------------------------------------------


def _thermo_deposit_on_a_rejected_entry(client, login_as, curator_id: int, uploader_id: int) -> tuple[dict, dict]:
    first = _upload(client, THERMO, _thermo_payload(h298_kj_mol=217.998))
    login_as(curator_id)
    assert _reject(client, first["submission_id"]).status_code == 200
    login_as(uploader_id)
    second = _upload(client, THERMO, _thermo_payload(h298_kj_mol=999.0))
    assert second["species_entry_id"] == first["species_entry_id"]
    login_as(curator_id)
    return first, second


def test_approving_a_deposit_that_reuses_a_rejected_species_entry_is_refused(
    client, db_session, login_as, _api_curator_user, _api_test_user
):
    """Approval vouches for the identity a result hangs on, so a rejected entry
    has to be reopened before a deposit that reuses it can be approved."""
    first, second = _thermo_deposit_on_a_rejected_entry(client, login_as, _api_curator_user, _api_test_user)
    entry = (T.species_entry, first["species_entry_id"])

    refused = _approve(client, second["submission_id"])

    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert body["code"] == "submission_approval_blocked"
    assert body["context"] == {
        "submission_ref": db_session.get(Submission, second["submission_id"]).public_ref,
        "blocking_records": [
            {
                "record_type": "species_entry",
                "record_ref": _ref(db_session, entry),
                "review_status": "rejected",
                "target_status": "approved",
            }
        ],
    }
    # Refused before anything is written.
    db_session.expire_all()
    assert db_session.get(Submission, second["submission_id"]).status is SubmissionStatus.pending
    assert _statuses(db_session, second["submission_id"]) == {
        (T.thermo, second["id"]): S.not_reviewed,
        entry: S.rejected,
    }


def test_a_blocking_record_is_named_before_the_absence_of_an_approvable_record(
    client, db_session, login_as, _api_curator_user, _api_test_user
):
    """The deposit has no calculations, so nothing in it could be approved either; the blocking record comes first."""
    first, second = _thermo_deposit_on_a_rejected_entry(client, login_as, _api_curator_user, _api_test_user)

    check_required_as_logged_in_user(client, db_session, second["submission_id"])
    refused = client.post(f"/api/v1/submissions/{second['submission_id']}/approve")

    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert body["code"] == "submission_approval_blocked"
    assert [record["record_type"] for record in body["context"]["blocking_records"]] == ["species_entry"]


def test_a_reopened_species_entry_lets_the_deposit_that_reuses_it_be_approved(
    client, db_session, login_as, _api_curator_user, _api_test_user
):
    first, second = _thermo_deposit_on_a_rejected_entry(client, login_as, _api_curator_user, _api_test_user)
    entry = (T.species_entry, first["species_entry_id"])
    refused = _approve(client, second["submission_id"])
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "submission_approval_blocked"
    assert [item["record_ref"] for item in refused.json()["context"]["blocking_records"]] == [
        _ref(db_session, entry)
    ]
    reopened = client.patch(
        f"/api/v1/record-reviews/species_entry/{first['species_entry_id']}", json={"status": "under_review"}
    )
    assert reopened.status_code == 200, reopened.text

    assert _approve(client, second["submission_id"]).status_code == 200
    assert _statuses(db_session, second["submission_id"]) == {
        (T.thermo, second["id"]): S.approved,
        entry: S.approved,
    }



# ---------------------------------------------------------------------------
# Reopening a record whose identity record is rejected
# ---------------------------------------------------------------------------

REOPEN_REFUSED = "identity_record_rejected"


def _both_thermo_deposits_rejected(client, db_session, login_as, curator):
    first, second = _two_thermo_deposits(client)
    entry = (T.species_entry, first["species_entry_id"])
    login_as(curator)
    assert _reject(client, first["submission_id"]).status_code == 200
    assert _reject(client, second["submission_id"]).status_code == 200
    assert _statuses(db_session, second["submission_id"])[entry] is S.rejected
    return first, second, entry


def _review_status(client, record_type: str, record_id: int) -> str:
    resp = client.get(f"/api/v1/record-reviews/{record_type}/{record_id}")
    assert resp.status_code == 200, resp.text
    return resp.json()["status"]


def test_reopening_a_record_on_a_rejected_entry_is_refused_naming_the_entry(
    client, db_session, login_as, _api_curator_user
):
    first, second, entry = _both_thermo_deposits_rejected(client, db_session, login_as, _api_curator_user)

    refused = client.patch(f"/api/v1/record-reviews/thermo/{first['id']}", json={"status": "under_review"})

    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert body["code"] == REOPEN_REFUSED
    assert _ref(db_session, entry) in body["detail"]
    assert body["context"] == {
        "record_type": "thermo",
        "record_ref": _ref(db_session, (T.thermo, first["id"])),
        "identity_records": [{"record_type": "species_entry", "record_ref": _ref(db_session, entry)}],
    }
    assert _review_status(client, "thermo", first["id"]) == "rejected"
    assert _review_status(client, "species_entry", entry[1]) == "rejected"


def test_the_entry_is_reopened_first_then_the_record_and_nothing_cascades(
    client, db_session, login_as, _api_curator_user
):
    first, second, entry = _both_thermo_deposits_rejected(client, db_session, login_as, _api_curator_user)

    assert client.patch(f"/api/v1/record-reviews/thermo/{first['id']}", json={"status": "under_review"}).status_code == 409
    reopened_entry = client.patch(f"/api/v1/record-reviews/species_entry/{entry[1]}", json={"status": "under_review"})
    assert reopened_entry.status_code == 200, reopened_entry.text
    # Reopening the entry reopens neither thermo record.
    assert _review_status(client, "thermo", first["id"]) == "rejected"
    assert _review_status(client, "thermo", second["id"]) == "rejected"

    reopened = client.patch(f"/api/v1/record-reviews/thermo/{first['id']}", json={"status": "under_review"})

    assert reopened.status_code == 200, reopened.text
    assert _review_status(client, "thermo", first["id"]) == "under_review"
    assert _review_status(client, "thermo", second["id"]) == "rejected"
    assert _review_status(client, "species_entry", entry[1]) == "under_review"


def test_reopening_a_record_whose_entry_is_not_rejected_is_allowed(client, db_session, login_as, _api_curator_user):
    first, second = _two_thermo_deposits(client)
    login_as(_api_curator_user)
    assert client.patch(f"/api/v1/record-reviews/thermo/{first['id']}", json={"status": "rejected"}).status_code == 200

    reopened = client.patch(f"/api/v1/record-reviews/thermo/{first['id']}", json={"status": "under_review"})

    assert reopened.status_code == 200, reopened.text


def test_deprecating_is_still_allowed_on_a_rejected_entry(client, db_session, login_as, _api_curator_user):
    """Deprecating the rejected record activates nothing; the refusal is for ``under_review`` and ``approved``."""
    first, second, entry = _both_thermo_deposits_rejected(client, db_session, login_as, _api_curator_user)

    deprecated = client.patch(f"/api/v1/record-reviews/thermo/{first['id']}", json={"status": "deprecated"})

    assert deprecated.status_code == 200, deprecated.text


def _patch_status(client, record_type: str, record_id: int, status: str):
    return client.patch(f"/api/v1/record-reviews/{record_type}/{record_id}", json={"status": status})


def test_reopening_through_deprecated_is_refused_on_a_rejected_entry(client, db_session, login_as, _api_curator_user):
    first, second, entry = _both_thermo_deposits_rejected(client, db_session, login_as, _api_curator_user)

    assert _patch_status(client, "thermo", first["id"], "deprecated").status_code == 200
    refused = _patch_status(client, "thermo", first["id"], "under_review")

    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert body["code"] == REOPEN_REFUSED
    assert body["context"]["identity_records"] == [
        {"record_type": "species_entry", "record_ref": _ref(db_session, entry)}
    ]
    assert _review_status(client, "thermo", first["id"]) == "deprecated"
    assert _review_status(client, "species_entry", entry[1]) == "rejected"


def test_approving_through_deprecated_is_refused_on_a_rejected_entry(client, db_session, login_as, _api_curator_user):
    first, second, entry = _both_thermo_deposits_rejected(client, db_session, login_as, _api_curator_user)
    back_submission(db_session, first["submission_id"], link_calculations=True)

    assert _patch_status(client, "thermo", first["id"], "deprecated").status_code == 200
    refused = _patch_status(client, "thermo", first["id"], "approved")

    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == REOPEN_REFUSED
    assert _review_status(client, "thermo", first["id"]) == "deprecated"
    assert _review_status(client, "species_entry", entry[1]) == "rejected"


def test_approving_a_record_on_a_rejected_entry_is_refused_from_any_status(
    client, db_session, login_as, _api_curator_user
):
    """The guard is on the target status, so ``under_review`` to ``approved`` is refused as well."""
    first, second, entry = _both_thermo_deposits_rejected(client, db_session, login_as, _api_curator_user)
    back_submission(db_session, first["submission_id"], link_calculations=True)
    # Put the thermo record under review without the guard's help: its entry is rejected, so set the row directly.
    review = db_session.scalars(
        select(RecordReview).where(RecordReview.record_type == T.thermo, RecordReview.record_id == first["id"])
    ).one()
    review.status = S.under_review
    db_session.flush()

    refused = _patch_status(client, "thermo", first["id"], "approved")

    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == REOPEN_REFUSED
    assert _review_status(client, "thermo", first["id"]) == "under_review"


def test_every_rejected_identity_record_is_named(client, db_session, login_as, _api_curator_user):
    """A kinetics record rests on its reaction entry; the reaction entry is rejected with the only deposit."""
    kinetics = _upload(client, KINETICS, _standalone(determination=_determination("set-A")))
    login_as(_api_curator_user)
    assert _reject(client, kinetics["submission_id"]).status_code == 200
    reaction_entry = db_session.scalars(select(KineticsDetermination)).one().reaction_entry_id

    refused = client.patch(f"/api/v1/record-reviews/kinetics/{kinetics['id']}", json={"status": "under_review"})

    assert refused.status_code == 409, refused.text
    body = refused.json()
    assert body["code"] == REOPEN_REFUSED
    named = body["context"]["identity_records"]
    assert {"record_type": "reaction_entry", "record_ref": _ref(db_session, (T.reaction_entry, reaction_entry))} in named
    assert named == sorted(named, key=lambda item: (item["record_type"], item["record_ref"]))
