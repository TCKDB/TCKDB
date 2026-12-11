"""An identity record other records use survives the rejection or deprecation of one submission.

Routes differ in which of the records they create they also link to the
submission, so every case here goes through a real route and then deposits a
thermo record on a species entry that route used.
"""

from __future__ import annotations

import copy

import pytest
from sqlalchemy import delete, select

from app.db.models.app_user import AppUser
from app.db.models.common import (
    DatasetReleaseStatus,
    RecordReviewStatus,
    ReleaseSelectionAction,
    SubmissionAuditEventKind,
    SubmissionKind,
    SubmissionRecordType,
    SubmissionStatus,
)
from app.db.models.dataset_release import ReleaseSelection
from app.db.models.network import Network
from app.db.models.record_review import RecordReview
from app.db.models.submission import (
    Submission,
    SubmissionAuditEvent,
    SubmissionRecordLink,
)
from app.services.record_review import ensure_record_review, set_record_review_status
from app.services.scientific_record_supersession import supersede_scientific_record
from app.services.submission import create_submission, link_record
from tests._approval_plan_world import without_act_keys
from tests.api.test_api_admin_record_deletion import _release
from tests.api.test_api_kfir_rxn import _BUNDLE as _COMPUTED_REACTION_BUNDLE
from tests.api.test_api_kinetics_bath_gas import _APPARENT
from tests.api.test_api_kinetics_declarations import HE, _standalone
from tests.api.test_api_network_reads import _pdep_payload
from tests.api.test_api_provenance_warnings import _thermo_payload
from tests.api.test_api_reaction_reversible import _network
from tests.api.test_api_record_reviews import _load_bundle
from tests.api.test_api_submission_reject_shared_records import (
    KINETICS,
    REUSED,
    THERMO,
    _approve,
    _linked,
    _ref,
    _reject,
    _skipped,
    _sorted_skipped,
    _statuses,
    _upload,
)
from tests.api.test_api_upload_computed_species import _hydrogen_bundle_payload
from tests.api.test_api_uploads import _reaction_payload, _transition_state_payload
from tests.services.scientific_read._backing import back_before_approval

T = SubmissionRecordType
S = RecordReviewStatus

H2 = {"smiles": "[H][H]", "charge": 0, "multiplicity": 1}
H = {"smiles": "[H]", "charge": 0, "multiplicity": 2}

#: Route, payload factory, and a species the deposit uses.
ROUTES = {
    "kinetics_bath_gas": (
        "/api/v1/uploads/kinetics",
        lambda: _standalone(**_APPARENT, bath_gas=[{"species_entry": HE, "mole_fraction": 1.0}]),
        HE,
    ),
    "kinetics_bundle": ("/api/v1/bundles/submit", lambda: _load_bundle("kinetics-bundle.json"), H2),
    "thermo_bundle": (
        "/api/v1/bundles/submit",
        lambda: _load_bundle("thermo-bundle.json"),
        {"smiles": "O", "charge": 0, "multiplicity": 1},
    ),
    "network": ("/api/v1/uploads/networks", _network, H),
    "computed_species": ("/api/v1/uploads/computed-species", _hydrogen_bundle_payload, H),
    "computed_reaction": (
        "/api/v1/uploads/computed-reaction",
        lambda: copy.deepcopy(_COMPUTED_REACTION_BUNDLE),
        {"smiles": "N", "charge": 0, "multiplicity": 1},
    ),
    "network_pdep": (
        "/api/v1/uploads/networks/pdep",
        _pdep_payload,
        {"smiles": "[O][O]", "charge": 0, "multiplicity": 3},
    ),
    "transition_state": (
        "/api/v1/uploads/transition-states",
        _transition_state_payload,
        {"smiles": "C", "charge": 0, "multiplicity": 1},
    ),
    "reaction": (
        "/api/v1/uploads/reactions",
        _reaction_payload,
        {"smiles": "CC=O", "charge": 0, "multiplicity": 1},
    ),
}


def _status(db_session, key) -> RecordReviewStatus | None:
    db_session.expire_all()
    return db_session.scalar(
        select(RecordReview.status).where(RecordReview.record_type == key[0], RecordReview.record_id == key[1])
    )


def _thermo_on(client, species: dict) -> dict:
    return _upload(client, THERMO, _thermo_payload(species_entry=dict(species), h298_kj_mol=12.5))


@pytest.mark.parametrize("route", list(ROUTES))
def test_a_species_entry_another_deposit_uses_survives_the_rejection_of_a_later_thermo_deposit(
    client, db_session, login_as, _api_curator_user, route
):
    path, payload, species = ROUTES[route]
    earlier = _upload(client, path, payload())
    later = _thermo_on(client, species)
    entry = (T.species_entry, later["species_entry_id"])
    before = _status(db_session, entry)
    login_as(_api_curator_user)

    resp = _reject(client, later["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == [
        {"record_type": "species_entry", "record_ref": _ref(db_session, entry), "reason": REUSED}
    ]
    assert _status(db_session, entry) is before
    assert _status(db_session, (T.thermo, later["id"])) is S.rejected
    # The earlier deposit is still approvable.
    approved = _approve(client, earlier["submission_id"])
    assert approved.status_code == 200, approved.text


@pytest.mark.parametrize("route", list(ROUTES))
def test_a_deposit_nothing_else_uses_has_every_linked_record_rejected(
    client, db_session, login_as, _api_curator_user, route
):
    path, payload, _species = ROUTES[route]
    only = _upload(client, path, payload())
    linked = _linked(db_session, only["submission_id"])
    assert linked
    login_as(_api_curator_user)

    resp = _reject(client, only["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == []
    assert _statuses(db_session, only["submission_id"]) == dict.fromkeys(linked, S.rejected)


def test_a_species_entry_used_by_a_record_no_submission_links_survives(
    client, db_session, login_as, _api_curator_user
):
    first = _upload(client, THERMO, _thermo_payload(h298_kj_mol=217.998))
    db_session.execute(
        delete(SubmissionRecordLink).where(SubmissionRecordLink.submission_id == first["submission_id"])
    )
    db_session.flush()
    later = _upload(client, THERMO, _thermo_payload(h298_kj_mol=999.0))
    entry = (T.species_entry, later["species_entry_id"])
    assert later["species_entry_id"] == first["species_entry_id"]
    login_as(_api_curator_user)

    resp = _reject(client, later["submission_id"])

    assert resp.status_code == 200, resp.text
    assert [item["record_ref"] for item in resp.json()["skipped_records"]] == [_ref(db_session, entry)]
    assert _status(db_session, entry) is S.not_reviewed


# ---------------------------------------------------------------------------
# Records kept because a kept record refers to them, and owners no submission links
# ---------------------------------------------------------------------------


def test_a_transition_state_is_kept_with_its_entry_that_another_deposit_uses(
    client, db_session, login_as, _api_curator_user
):
    """The entry is used directly; its transition state only through the kept entry."""
    payload = _transition_state_payload()
    first = _upload(client, "/api/v1/uploads/transition-states", payload)
    linked = _linked(db_session, first["submission_id"])
    (ts_entry,) = [key for key in linked if key[0] is T.transition_state_entry]
    (ts,) = [key for key in linked if key[0] is T.transition_state]
    (reaction_entry,) = [key for key in linked if key[0] is T.reaction_entry]
    second = _upload(
        client,
        KINETICS,
        _standalone(
            reaction=payload["reaction"],
            tunneling_model="wigner",
            tunneling_application={
                "model": "wigner",
                "imaginary_frequency_cm1": -1500.0,
                "transition_state_entry_ref": _ref(db_session, ts_entry),
            },
        ),
    )
    others = _linked(db_session, second["submission_id"])
    assert reaction_entry in others
    assert ts not in others and ts_entry not in others
    kept = {key for key in linked if key[0] in (T.species_entry, T.reaction_entry)} | {ts_entry, ts}
    login_as(_api_curator_user)

    resp = _reject(client, first["submission_id"])

    assert resp.status_code == 200, resp.text
    assert _sorted_skipped(resp.json()) == _skipped(db_session, kept)
    statuses = _statuses(db_session, first["submission_id"])
    assert {key: statuses[key] for key in kept} == dict.fromkeys(kept, S.not_reviewed)
    assert {statuses[key] for key in linked - kept} == {S.rejected}
    assert _approve(client, second["submission_id"]).status_code == 200


def _unlink(db_session, submission_id: int, *record_types: SubmissionRecordType) -> None:
    db_session.execute(
        delete(SubmissionRecordLink).where(
            SubmissionRecordLink.submission_id == submission_id,
            SubmissionRecordLink.record_type.in_(record_types),
        )
    )
    db_session.flush()


def test_a_reaction_entry_no_submission_links_holds_its_species_when_a_kinetics_record_uses_it(
    client, db_session, login_as, _api_curator_user
):
    earlier = _upload(client, KINETICS, _standalone())
    assert {key[0] for key in _linked(db_session, earlier["submission_id"])} == {
        T.kinetics,
        T.reaction_entry,
        T.species_entry,
    }
    _unlink(db_session, earlier["submission_id"], T.reaction_entry, T.species_entry)
    later = _thermo_on(client, H)
    entry = (T.species_entry, later["species_entry_id"])
    login_as(_api_curator_user)

    resp = _reject(client, later["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == _skipped(db_session, [entry])
    assert _status(db_session, entry) is S.not_reviewed


def test_a_reaction_entry_no_submission_links_and_nothing_uses_does_not_hold_its_species(
    client, db_session, login_as, _api_curator_user
):
    earlier = _upload(client, "/api/v1/uploads/reactions", _reaction_payload())
    _unlink(db_session, earlier["submission_id"], T.reaction_entry, T.species_entry)
    later = _thermo_on(client, {"smiles": "CC=O", "charge": 0, "multiplicity": 1})
    entry = (T.species_entry, later["species_entry_id"])
    login_as(_api_curator_user)

    resp = _reject(client, later["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == []
    assert _status(db_session, entry) is S.rejected


# ---------------------------------------------------------------------------
# A record a release selection names
# ---------------------------------------------------------------------------


def test_a_species_entry_a_release_selection_names_as_its_subject_survives(
    client, db_session, login_as, _api_curator_user
):
    only = _upload(client, THERMO, _thermo_payload())
    entry = (T.species_entry, only["species_entry_id"])
    release = _release(db_session, status=DatasetReleaseStatus.draft, tag="in-use-subject")
    db_session.add(
        ReleaseSelection(
            dataset_release_id=release.id,
            curation_policy_id=release.curation_policy_id,
            record_type=T.thermo,
            record_id=only["id"],
            subject_type=entry[0],
            subject_id=entry[1],
            action=ReleaseSelectionAction.select,
            rationale="best available",
            selected_by=_api_curator_user,
        )
    )
    db_session.flush()
    login_as(_api_curator_user)

    resp = _reject(client, only["submission_id"])

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == _skipped(db_session, [entry])
    assert _statuses(db_session, only["submission_id"]) == {
        (T.thermo, only["id"]): S.rejected,
        entry: S.not_reviewed,
    }


# ---------------------------------------------------------------------------
# Approving a correction: the deprecation of the superseded submission's records
# ---------------------------------------------------------------------------


def _correction_of(db_session, old: dict, new: dict) -> None:
    db_session.get(Submission, new["submission_id"]).supersedes_submission_id = old["submission_id"]
    db_session.flush()


def test_approving_a_correction_leaves_a_species_entry_other_records_use(
    client, db_session, login_as, _api_curator_user, _api_test_user
):
    old = _upload(client, THERMO, _thermo_payload(h298_kj_mol=217.998))
    entry = (T.species_entry, old["species_entry_id"])
    login_as(_api_curator_user)
    assert _approve(client, old["submission_id"]).status_code == 200
    login_as(_api_test_user)
    new = _upload(client, THERMO, _thermo_payload(h298_kj_mol=218.0))
    _correction_of(db_session, old, new)
    login_as(_api_curator_user)

    resp = _approve(client, new["submission_id"])

    assert resp.status_code == 200, resp.text
    assert _statuses(db_session, old["submission_id"]) == {
        (T.thermo, old["id"]): S.deprecated,
        entry: S.approved,
    }
    assert _status(db_session, (T.thermo, new["id"])) is S.approved
    event = db_session.scalars(
        select(SubmissionAuditEvent).where(
            SubmissionAuditEvent.submission_id == new["submission_id"],
            SubmissionAuditEvent.event_kind == SubmissionAuditEventKind.curator_approved,
        )
    ).one()
    assert without_act_keys(event.details_json) == {
        "skipped_in_use_records": [
            {"record_type": "species_entry", "record_ref": _ref(db_session, entry), "reason": REUSED}
        ]
    }


def test_approving_a_correction_is_refused_before_any_write_when_a_superseded_record_is_under_review(
    client, db_session, login_as, _api_curator_user, _api_test_user
):
    old = _upload(client, THERMO, _thermo_payload(h298_kj_mol=217.998))
    new = _upload(client, THERMO, _thermo_payload(h298_kj_mol=218.0))
    _correction_of(db_session, old, new)
    login_as(_api_curator_user)
    opened = client.patch(f"/api/v1/record-reviews/thermo/{old['id']}", json={"status": "under_review"})
    assert opened.status_code == 200, opened.text

    resp = _approve(client, new["submission_id"])

    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["code"] == "submission_approval_blocked"
    assert body["context"] == {
        "submission_ref": db_session.get(Submission, new["submission_id"]).public_ref,
        "blocking_records": [
            {
                "record_type": "thermo",
                "record_ref": _ref(db_session, (T.thermo, old["id"])),
                "review_status": "under_review",
                "target_status": "deprecated",
            }
        ],
    }
    db_session.expire_all()
    assert db_session.get(Submission, new["submission_id"]).status is SubmissionStatus.pending
    assert _statuses(db_session, new["submission_id"]) == {
        (T.thermo, new["id"]): S.not_reviewed,
        (T.species_entry, new["species_entry_id"]): S.not_reviewed,
    }
    assert _status(db_session, (T.thermo, old["id"])) is S.under_review


# ---------------------------------------------------------------------------
# A superseded member that is rejected does not block approval
# ---------------------------------------------------------------------------


def test_approval_ignores_a_superseded_member_that_is_rejected(
    client, db_session, login_as, _api_curator_user, _api_test_user
):
    actor = login_as(_api_curator_user)
    networks = []
    for name in ("old", "new", "fresh"):
        row = Network(name=f"in-use-{name}")
        db_session.add(row)
        db_session.flush()
        ensure_record_review(db_session, record_type=T.network, record_id=row.id)
        networks.append(row)
    old, new, fresh = networks
    for row in (old, new):
        back_before_approval(db_session, T.network, row.id, S.approved)
        set_record_review_status(
            db_session, record_type=T.network, record_id=row.id, status=S.approved, actor=actor
        )
    supersede_scientific_record(
        db_session,
        record_type=T.network,
        superseded_record_id=old.id,
        superseding_record_id=new.id,
        actor=actor,
        reason="corrected topology",
    )
    for status in (S.under_review, S.rejected):
        back_before_approval(db_session, T.network, old.id, status)
        set_record_review_status(db_session, record_type=T.network, record_id=old.id, status=status, actor=actor)
    uploader = db_session.get(AppUser, _api_test_user)
    sub = create_submission(db_session, created_by=uploader.id, submission_kind=SubmissionKind.thermo, title="mixed")
    for row in (old, fresh):
        link_record(db_session, submission=sub, record_type=T.network, record_id=row.id)
    db_session.flush()

    resp = _approve(client, sub.id)

    assert resp.status_code == 200, resp.text
    assert _status(db_session, (T.network, old.id)) is S.rejected
    assert _status(db_session, (T.network, fresh.id)) is S.approved
