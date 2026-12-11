"""Only a product record backed by calculations with output logs for every required role can be approved.

Covers the single-record route, the submission route and the review queue.
"""

from __future__ import annotations

import base64

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.api.errors import RecordReviewConflict
from app.db.models.calculation import Calculation
from app.db.models.common import (
    CalculationType,
    EvidenceBasis,
    RecordReviewEventKind,
    RecordReviewStatus,
    StatmechCalculationRole,
    SubmissionAuditEventKind,
    SubmissionKind,
    SubmissionRecordType,
    SubmissionStatus,
    ThermoTargetKind,
)
from app.db.models.record_review import RecordReviewEvent
from app.db.models.submission import SubmissionAuditEvent
from app.db.models.submission_approval_sample import SubmissionApprovalSample
from app.schemas.fragments.artifact import ArtifactIn
from app.services.artifact_persistence import persist_artifact_batch
from app.services.record_review import (
    RecordRef,
    bulk_set_record_review_status,
    ensure_record_review,
    get_record_review,
)
from app.services.submission import create_submission, link_record
from tests._approval_plan_world import without_act_keys
from tests._approval_sample import check_required_as_logged_in_user
from tests.services.scientific_read._backing import approve_required_sources, back_with_outputs, stamped_basis
from tests.services.scientific_read._factories import (
    attach_artifact,
    attach_statmech_source_calculation,
    bare,
    make_calculation,
    make_chem_reaction,
    make_kinetics,
    make_network,
    make_network_solve,
    make_reaction_entry,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    make_transport,
)

make_kinetics = bare(make_kinetics)
make_network_solve = bare(make_network_solve)
make_statmech = bare(make_statmech)
make_thermo_scalar = bare(make_thermo_scalar)
make_transport = bare(make_transport)

T = SubmissionRecordType
TARGET = ThermoTargetKind.equilibrium_ensemble

DETAIL = (
    "reference_record_not_approvable: only a record backed by calculations with output files for every "
    "required role can be approved; this record can still be rejected or deprecated."
)


def _entry(session):
    return make_species_entry(session, make_species(session))


def _statmech(session, entry, *, roles=("sp", "freq"), logged: bool = False):
    """A statmech record citing one calculation per role, with or without output logs."""
    statmech = make_statmech(session, species_entry=entry)
    for role in roles:
        calc = make_calculation(session, type=CalculationType(role), species_entry_id=entry.id, energy=True)
        attach_statmech_source_calculation(
            session, statmech=statmech, calculation=calc, role=StatmechCalculationRole(role)
        )
        if logged:
            attach_artifact(session, calculation=calc)
    return statmech


def _unbacked(session, basis: str):
    """``(record type, record)`` of a record that derives to ``basis``."""
    entry = _entry(session)
    if basis == "none":
        return T.thermo, make_thermo_scalar(session, species_entry=entry, thermodynamic_target_kind=TARGET)
    if basis == "partial_calculations":
        return T.statmech, _statmech(session, entry, roles=("sp",), logged=True)
    return T.statmech, _statmech(session, entry)


def _reaction_entry(session):
    reactant, product = make_species(session), make_species(session)
    return make_reaction_entry(
        session,
        reaction=make_chem_reaction(session, reactants=[reactant], products=[product]),
        reactant_entries=[make_species_entry(session, reactant)],
        product_entries=[make_species_entry(session, product)],
    )


_BUILDERS = {
    T.statmech: lambda s: make_statmech(s, species_entry=_entry(s)),
    T.thermo: lambda s: make_thermo_scalar(s, species_entry=_entry(s)),
    T.transport: lambda s: make_transport(s, species_entry=_entry(s)),
    T.kinetics: lambda s: make_kinetics(s, reaction_entry=_reaction_entry(s)),
    T.network_solve: lambda s: make_network_solve(s, network=make_network(s, name=None)),
}


def _status(session, record_type, record_id) -> RecordReviewStatus:
    session.expire_all()
    return get_record_review(session, record_type=record_type, record_id=record_id).status


def _event_kinds(session, record_type, record_id) -> list[tuple]:
    review = get_record_review(session, record_type=record_type, record_id=record_id)
    return [
        tuple(row)
        for row in session.execute(
            text(
                "SELECT event_kind::text, from_status::text, to_status::text, details_json "
                "FROM record_review_event WHERE record_review_id = :r ORDER BY id"
            ),
            {"r": review.id},
        )
    ]


# ---------------------------------------------------------------------------
# PATCH /record-reviews/{type}/{id}
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("basis", ["none", "partial_calculations", "calculations"])
def test_patch_approval_below_the_top_basis_is_409_and_names_the_basis(
    client, db_session, login_as, _api_curator_user, basis
) -> None:
    login_as(_api_curator_user)
    record_type, record = _unbacked(db_session, basis)
    ensure_record_review(db_session, record_type=record_type, record_id=record.id)

    resp = client.patch(f"/api/v1/record-reviews/{record_type.value}/{record.id}", json={"status": "approved"})

    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["code"] == "reference_record_not_approvable"
    assert body["detail"] == DETAIL
    assert body["context"] == {
        "record_type": record_type.value,
        "record_ref": record.public_ref,
        "evidence_basis": basis,
    }
    assert _status(db_session, record_type, record.id) is RecordReviewStatus.not_reviewed
    assert _event_kinds(db_session, record_type, record.id) == [("created", None, "not_reviewed", None)]


def test_patch_approval_of_a_record_with_no_review_row_is_refused_the_same_way(
    client, db_session, login_as, _api_curator_user
) -> None:
    login_as(_api_curator_user)
    thermo = make_thermo_scalar(db_session, species_entry=_entry(db_session))

    resp = client.patch(f"/api/v1/record-reviews/thermo/{thermo.id}", json={"status": "approved"})

    assert resp.status_code == 409, resp.text
    assert resp.json()["code"] == "reference_record_not_approvable"
    assert resp.json()["context"] == {
        "record_type": "thermo",
        "record_ref": thermo.public_ref,
        "evidence_basis": "none",
    }


@pytest.mark.parametrize("record_type", sorted(_BUILDERS, key=lambda kind: kind.value), ids=lambda kind: kind.value)
def test_patch_approves_a_backed_record_of_every_product_type(
    client, db_session, login_as, _api_curator_user, record_type
) -> None:
    login_as(_api_curator_user)
    record = _BUILDERS[record_type](db_session)
    refused = client.patch(f"/api/v1/record-reviews/{record_type.value}/{record.id}", json={"status": "approved"})
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "reference_record_not_approvable"

    back_with_outputs(db_session, record_type, record.id)
    approve_required_sources(db_session, record_type, record.id)
    resp = client.patch(f"/api/v1/record-reviews/{record_type.value}/{record.id}", json={"status": "approved"})

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "approved"
    db_session.expire_all()
    review = get_record_review(db_session, record_type=record_type, record_id=record.id)
    assert review.status is RecordReviewStatus.approved
    assert review.evidence_basis is EvidenceBasis.calculations_with_outputs


def test_patch_approval_derives_the_basis_again_and_records_the_change(
    client, db_session, login_as, _api_curator_user
) -> None:
    login_as(_api_curator_user)
    entry = _entry(db_session)
    statmech = _statmech(db_session, entry)
    review = ensure_record_review(db_session, record_type=T.statmech, record_id=statmech.id)
    assert review.evidence_basis is EvidenceBasis.calculations
    # Logs written without a recheck: the stored value is now behind.
    db_session.execute(
        text(
            "INSERT INTO calculation_artifact (calculation_id, kind, uri, sha256, bytes, filename) "
            "SELECT l.calculation_id, 'output_log', 's3://bucket/job.log', repeat('a', 64), 1, 'job.log' "
            "FROM statmech_source_calculation l WHERE l.statmech_id = :id"
        ),
        {"id": statmech.id},
    )

    approve_required_sources(db_session, T.statmech, statmech.id)
    resp = client.patch(f"/api/v1/record-reviews/statmech/{statmech.id}", json={"status": "approved"})

    assert resp.status_code == 200, resp.text
    assert _event_kinds(db_session, T.statmech, statmech.id) == [
        ("created", None, "not_reviewed", None),
        ("basis_change", None, None, {"from_basis": "calculations", "to_basis": "calculations_with_outputs"}),
        ("status_change", "not_reviewed", "approved", None),
    ]


def test_patch_approval_is_refused_when_the_stored_basis_is_ahead_of_the_rows(
    client, db_session, login_as, _api_curator_user
) -> None:
    login_as(_api_curator_user)
    entry = _entry(db_session)
    statmech = _statmech(db_session, entry, logged=True)
    review = ensure_record_review(db_session, record_type=T.statmech, record_id=statmech.id)
    assert review.evidence_basis is EvidenceBasis.calculations_with_outputs
    db_session.execute(
        text(
            "DELETE FROM calculation_artifact WHERE calculation_id IN "
            "(SELECT calculation_id FROM statmech_source_calculation WHERE statmech_id = :id)"
        ),
        {"id": statmech.id},
    )

    resp = client.patch(f"/api/v1/record-reviews/statmech/{statmech.id}", json={"status": "approved"})

    assert resp.status_code == 409, resp.text
    assert resp.json()["context"] == {
        "record_type": "statmech",
        "record_ref": statmech.public_ref,
        "evidence_basis": "calculations",
    }
    assert _status(db_session, T.statmech, statmech.id) is RecordReviewStatus.not_reviewed


@pytest.mark.parametrize("status", ["under_review", "rejected", "deprecated"])
def test_patch_every_other_status_stays_open_to_an_unbacked_record(
    client, db_session, login_as, _api_curator_user, status
) -> None:
    login_as(_api_curator_user)
    thermo = make_thermo_scalar(db_session, species_entry=_entry(db_session))
    ensure_record_review(db_session, record_type=T.thermo, record_id=thermo.id)

    resp = client.patch(f"/api/v1/record-reviews/thermo/{thermo.id}", json={"status": status})

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == status


def test_a_record_type_without_a_basis_is_approved_as_before(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    entry = _entry(db_session)
    calculation = make_calculation(db_session, species_entry_id=entry.id)

    resp = client.patch(f"/api/v1/record-reviews/calculation/{calculation.id}", json={"status": "approved"})

    assert resp.status_code == 200, resp.text
    review = get_record_review(db_session, record_type=T.calculation, record_id=calculation.id)
    assert review.evidence_basis is None


# ---------------------------------------------------------------------------
# approval of a list, and the database check behind every path
# ---------------------------------------------------------------------------


def test_bulk_approval_of_a_list_with_one_unbacked_record_refuses_the_list(db_session, login_as, _api_curator_user):
    actor = login_as(_api_curator_user)
    entry = _entry(db_session)
    backed = _statmech(db_session, entry, logged=True)
    bare = make_thermo_scalar(db_session, species_entry=entry, thermodynamic_target_kind=TARGET)
    for record_type, record in ((T.statmech, backed), (T.thermo, bare)):
        ensure_record_review(db_session, record_type=record_type, record_id=record.id)
    approve_required_sources(db_session, T.statmech, backed.id)

    with pytest.raises(RecordReviewConflict) as refused:
        bulk_set_record_review_status(
            db_session,
            targets=[RecordRef(T.statmech, backed.id), RecordRef(T.thermo, bare.id)],
            status=RecordReviewStatus.approved,
            actor=actor,
        )

    assert str(refused.value) == DETAIL
    assert refused.value.context == {
        "record_type": "thermo",
        "record_ref": bare.public_ref,
        "evidence_basis": "none",
    }


def test_the_database_refuses_an_approval_written_past_the_services(db_session, login_as, _api_curator_user) -> None:
    actor = login_as(_api_curator_user)
    thermo = make_thermo_scalar(db_session, species_entry=_entry(db_session))
    review = ensure_record_review(db_session, record_type=T.thermo, record_id=thermo.id)

    with pytest.raises(IntegrityError, match="ck_record_review_approved_has_approvable_basis"):
        with db_session.begin_nested():
            db_session.execute(
                text(
                    "UPDATE record_review SET status = 'approved', reviewed_by = :by, reviewed_at = now() "
                    "WHERE id = :id"
                ),
                {"by": actor.id, "id": review.id},
            )
    with pytest.raises(IntegrityError, match="ck_record_review_product_has_evidence_basis"):
        with db_session.begin_nested():
            db_session.execute(text("UPDATE record_review SET evidence_basis = NULL WHERE id = :id"), {"id": review.id})


# ---------------------------------------------------------------------------
# POST /submissions/{id}/approve
# ---------------------------------------------------------------------------


def _approve_outside_sources(session, records) -> None:
    """Approve the sources of every backed record the submission does not link, as another submission's are."""
    linked = frozenset((record_type, record.id) for record_type, record in records)
    for record_type, record in records:
        if stamped_basis(session, record_type, record.id) is EvidenceBasis.calculations_with_outputs:
            approve_required_sources(session, record_type, record.id, skip=linked)


def _submission(session, uploader_id, records):
    submission = create_submission(
        session, created_by=uploader_id, submission_kind=SubmissionKind.thermo, title="mixed"
    )
    session.flush()
    for record_type, record in records:
        ensure_record_review(session, record_type=record_type, record_id=record.id, submission_id=submission.id)
        link_record(session, submission=submission, record_type=record_type, record_id=record.id)
    session.flush()
    _approve_outside_sources(session, records)
    return submission


def test_submission_approval_skips_unbacked_records_and_reports_them(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    entry = _entry(db_session)
    backed = _statmech(db_session, entry, logged=True)
    no_output = _statmech(db_session, entry)
    no_calculation = make_thermo_scalar(db_session, species_entry=entry, thermodynamic_target_kind=TARGET)
    submission = _submission(
        db_session,
        _api_test_user,
        [(T.species_entry, entry), (T.statmech, backed), (T.statmech, no_output), (T.thermo, no_calculation)],
    )
    skipped = [
        {
            "record_type": "statmech",
            "record_ref": no_output.public_ref,
            "evidence_basis": "calculations",
            "evidence_gaps": [],
            "reason": "evidence_basis_not_approvable",
            "superseded_record_refs": [],
        },
        {
            "record_type": "thermo",
            "record_ref": no_calculation.public_ref,
            "evidence_basis": "none",
            "evidence_gaps": [],
            "reason": "evidence_basis_not_approvable",
            "superseded_record_refs": [],
        },
    ]

    check_required_as_logged_in_user(client, client._db_session, submission.id)

    resp = client.post(f"/api/v1/submissions/{submission.id}/approve")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "approved"
    assert body["skipped_records"] == [{**entry, "required_sources": []} for entry in skipped]
    assert _status(db_session, T.species_entry, entry.id) is RecordReviewStatus.approved
    assert _status(db_session, T.statmech, backed.id) is RecordReviewStatus.approved
    assert _status(db_session, T.statmech, no_output.id) is RecordReviewStatus.not_reviewed
    assert _status(db_session, T.thermo, no_calculation.id) is RecordReviewStatus.not_reviewed
    assert _event_kinds(db_session, T.thermo, no_calculation.id) == [
        ("created", None, "not_reviewed", None),
        ("checked", None, None, None),
    ]
    event = db_session.scalar(
        select(SubmissionAuditEvent).where(
            SubmissionAuditEvent.submission_id == submission.id,
            SubmissionAuditEvent.event_kind == SubmissionAuditEventKind.curator_approved,
        )
    )
    assert without_act_keys(event.details_json) == {"skipped_unapprovable_records": skipped}
    assert event.to_status is SubmissionStatus.approved


def test_submission_approval_with_every_record_backed_skips_nothing(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    entry = _entry(db_session)
    backed = _statmech(db_session, entry, logged=True)
    submission = _submission(db_session, _api_test_user, [(T.statmech, backed)])

    check_required_as_logged_in_user(client, client._db_session, submission.id)

    resp = client.post(f"/api/v1/submissions/{submission.id}/approve")

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == []
    event = db_session.scalar(
        select(SubmissionAuditEvent).where(
            SubmissionAuditEvent.submission_id == submission.id,
            SubmissionAuditEvent.event_kind == SubmissionAuditEventKind.curator_approved,
        )
    )
    assert without_act_keys(event.details_json) is None


NOTHING_APPROVABLE = (
    "submission_has_no_approvable_record: nothing this submission links can be approved: its statmech, thermo, "
    "kinetics, transport or network solve records are not backed by calculations with output files for every "
    "required role, leave a field unstated that approval needs, or rest on records that are not approved; reject the "
    "submission or leave it as it is."
)


def test_submission_approval_is_409_when_nothing_it_links_is_approvable_and_writes_nothing(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    entry = _entry(db_session)
    no_output = _statmech(db_session, entry)
    no_calculation = make_thermo_scalar(db_session, species_entry=entry, thermodynamic_target_kind=TARGET)
    submission = _submission(db_session, _api_test_user, [(T.statmech, no_output), (T.thermo, no_calculation)])
    status_before = submission.status

    resp = client.post(f"/api/v1/submissions/{submission.id}/approve")

    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["code"] == "submission_has_no_approvable_record"
    assert body["detail"] == NOTHING_APPROVABLE
    assert body["context"] == {
        "submission_ref": submission.public_ref,
        "blocking_records": [
            {
                "record_type": "statmech",
                "record_ref": no_output.public_ref,
                "evidence_basis": "calculations",
                "evidence_gaps": [],
            },
            {
                "record_type": "thermo",
                "record_ref": no_calculation.public_ref,
                "evidence_basis": "none",
                "evidence_gaps": [],
            },
        ],
    }
    db_session.expire_all()
    assert submission.status is status_before
    assert status_before is not SubmissionStatus.approved
    assert (
        db_session.scalar(
            select(SubmissionAuditEvent.id).where(
                SubmissionAuditEvent.submission_id == submission.id,
                SubmissionAuditEvent.event_kind == SubmissionAuditEventKind.curator_approved,
            )
        )
        is None
    )
    assert db_session.scalar(select(SubmissionApprovalSample.id)) is None
    assert db_session.scalar(select(RecordReviewEvent.id).where(RecordReviewEvent.event_kind == RecordReviewEventKind.checked)) is None


def test_a_submission_with_an_identity_record_closes_and_every_read_shows_what_was_left_out(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    entry = _entry(db_session)
    no_output = _statmech(db_session, entry)
    no_calculation = make_thermo_scalar(db_session, species_entry=entry, thermodynamic_target_kind=TARGET)
    submission = _submission(
        db_session, _api_test_user, [(T.species_entry, entry), (T.statmech, no_output), (T.thermo, no_calculation)]
    )
    untouched = _submission(
        db_session, _api_test_user, [(T.thermo, make_thermo_scalar(db_session, species_entry=entry, thermodynamic_target_kind=TARGET))]
    )
    left_out = [
        {
            "record_type": "statmech",
            "record_ref": no_output.public_ref,
            "evidence_basis": "calculations",
            "evidence_gaps": [],
            "review_status": "not_reviewed",
        },
        {
            "record_type": "thermo",
            "record_ref": no_calculation.public_ref,
            "evidence_basis": "none",
            "evidence_gaps": [],
            "review_status": "not_reviewed",
        },
    ]

    check_required_as_logged_in_user(client, client._db_session, submission.id)

    resp = client.post(f"/api/v1/submissions/{submission.id}/approve")

    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "approved"
    assert (resp.json()["approved_record_count"], resp.json()["skipped_record_count"]) == (1, 2)
    assert [entry_["record_ref"] for entry_ in resp.json()["skipped_records"]] == [
        no_output.public_ref,
        no_calculation.public_ref,
    ]
    assert _status(db_session, T.species_entry, entry.id) is RecordReviewStatus.approved
    assert _status(db_session, T.statmech, no_output.id) is RecordReviewStatus.not_reviewed
    assert _status(db_session, T.thermo, no_calculation.id) is RecordReviewStatus.not_reviewed

    detail = client.get(f"/api/v1/submissions/{submission.id}").json()
    assert detail["status"] == "approved"
    assert detail["records_awaiting_approval_count"] == 2
    assert detail["records_awaiting_approval"] == left_out
    # A pending submission has had nothing left out.
    pending = client.get(f"/api/v1/submissions/{untouched.id}").json()
    assert (pending["records_awaiting_approval_count"], pending["records_awaiting_approval"]) == (0, [])

    for_review = client.get("/api/v1/submissions/for-review", params={"statuses": ["approved", "pending"]}).json()
    assert {
        row["id"]: row["records_awaiting_approval_count"]
        for row in for_review
        if row["id"] in (submission.id, untouched.id)
    } == {
        submission.id: 2,
        untouched.id: 0,
    }
    links = client.get(f"/api/v1/submissions/{submission.id}/record-links").json()
    assert [(link["record_type"], link["review_status"], link["evidence_basis"]) for link in links] == [
        ("species_entry", "approved", None),
        ("statmech", "not_reviewed", "calculations"),
        ("thermo", "not_reviewed", "none"),
    ]
    login_as(_api_test_user)
    mine = client.get("/api/v1/submissions/mine").json()
    assert {row["id"]: row["records_awaiting_approval_count"] for row in mine if row["id"] == submission.id} == {
        submission.id: 2
    }

    # Once its calculations have output files, a record left out is approved on its own.
    login_as(_api_curator_user)
    for calculation_id in db_session.scalars(
        text("SELECT calculation_id FROM statmech_source_calculation WHERE statmech_id = :id"), {"id": no_output.id}
    ):
        attach_artifact(db_session, calculation=db_session.get(Calculation, calculation_id))
    approve_required_sources(db_session, T.statmech, no_output.id)
    patched = client.patch(f"/api/v1/record-reviews/statmech/{no_output.id}", json={"status": "approved"})
    assert patched.status_code == 200, patched.text
    assert _status(db_session, T.statmech, no_output.id) is RecordReviewStatus.approved
    detail = client.get(f"/api/v1/submissions/{submission.id}").json()
    assert detail["records_awaiting_approval_count"] == 1
    assert detail["records_awaiting_approval"] == left_out[1:]

    # A record approved and then reopened awaits approval again, at its approvable basis.
    reopened = client.patch(f"/api/v1/record-reviews/statmech/{no_output.id}", json={"status": "under_review"})
    assert reopened.status_code == 200, reopened.text
    detail = client.get(f"/api/v1/submissions/{submission.id}").json()
    assert detail["records_awaiting_approval"] == [
        {
            "record_type": "statmech",
            "record_ref": no_output.public_ref,
            "evidence_basis": "calculations_with_outputs",
            "evidence_gaps": [],
            "review_status": "under_review",
        },
        left_out[1],
    ]


def test_a_submission_whose_approvable_records_are_all_approved_closes_and_says_nothing_new_was_approved(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    actor = login_as(_api_curator_user)
    entry = _entry(db_session)
    thermo = make_thermo_scalar(db_session, species_entry=entry, thermodynamic_target_kind=TARGET)
    submission = _submission(db_session, _api_test_user, [(T.species_entry, entry), (T.thermo, thermo)])
    bulk_set_record_review_status(
        db_session, targets=[RecordRef(T.species_entry, entry.id)], status=RecordReviewStatus.approved, actor=actor
    )

    check_required_as_logged_in_user(client, client._db_session, submission.id)

    body = client.post(f"/api/v1/submissions/{submission.id}/approve")

    assert body.status_code == 200, body.text
    assert (body.json()["status"], body.json()["approved_record_count"], body.json()["skipped_record_count"]) == (
        "approved",
        0,
        1,
    )
    assert _status(db_session, T.thermo, thermo.id) is RecordReviewStatus.not_reviewed


# ---------------------------------------------------------------------------
# GET /record-reviews/queue
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _stub_store(monkeypatch):
    monkeypatch.setattr(
        "app.services.artifact_persistence.store_artifact",
        lambda content, sha256: f"s3://test-bucket/{sha256[:2]}/{sha256}",
    )


def _log() -> ArtifactIn:
    content = b" Entering Gaussian System, Link 0=g16\n Gaussian 16:  ES64L-G16RevC.01 3-Jul-2019\n # hf/sto-3g\n"
    return ArtifactIn(kind="output_log", filename="late.log", content_base64=base64.b64encode(content).decode())


def _queue(client, **params):
    resp = client.get("/api/v1/record-reviews/queue", params={"limit": 200, **params})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _listed(subjects) -> set[tuple[str, str]]:
    return {
        (record["record_type"], record["record_public_ref"]) for subject in subjects for record in subject["records"]
    }


def test_the_queue_leaves_unbacked_product_records_out_counts_them_and_lists_them_apart(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    entry = _entry(db_session)
    backed = _statmech(db_session, entry, logged=True)
    no_output = _statmech(db_session, entry)
    no_calculation = make_thermo_scalar(db_session, species_entry=entry, thermodynamic_target_kind=TARGET)
    submission = _submission(
        db_session,
        _api_test_user,
        [(T.species_entry, entry), (T.statmech, backed), (T.statmech, no_output), (T.thermo, no_calculation)],
    )
    approvable = {("species_entry", entry.public_ref), ("statmech", backed.public_ref)}
    reference = {("statmech", no_output.public_ref), ("thermo", no_calculation.public_ref)}

    default = _queue(client, submission_id=submission.id)

    assert _listed(default["subjects"]) == approvable
    assert default["record_total"] == 2
    assert default["reference_tier"] == {"not_shown": 2, "include_with": "include_reference=true", "counted": "records"}
    assert default["reference_subjects"] is None
    assert default["reference_subject_total"] is None

    both = _queue(client, submission_id=submission.id, include_reference="true")

    assert _listed(both["subjects"]) == approvable
    assert both["record_total"] == 2
    assert _listed(both["reference_subjects"]) == reference
    assert both["reference_subject_total"] == 1
    assert both["reference_tier"] == {"not_shown": 0, "include_with": "include_reference=true", "counted": "records"}
    flags = {
        record["record_public_ref"]: record["actor_may_approve"]
        for subject in both["reference_subjects"] + both["subjects"]
        for record in subject["records"]
    }
    assert flags == {
        no_output.public_ref: False,
        no_calculation.public_ref: False,
        backed.public_ref: True,
        entry.public_ref: True,
    }

    # The count follows the filter.
    assert _queue(client, submission_id=submission.id, record_type="thermo")["reference_tier"]["not_shown"] == 1
    assert _queue(client, submission_id=submission.id, record_type="species_entry")["reference_tier"]["not_shown"] == 0
    assert _queue(client, submission_id=submission.id, status="approved")["reference_tier"]["not_shown"] == 0


def test_a_record_enters_the_queue_once_its_outputs_are_attached(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    entry = _entry(db_session)
    statmech = _statmech(db_session, entry)
    submission = _submission(db_session, _api_test_user, [(T.statmech, statmech)])
    assert _listed(_queue(client, submission_id=submission.id)["subjects"]) == set()

    for calculation_id in db_session.scalars(
        text("SELECT calculation_id FROM statmech_source_calculation WHERE statmech_id = :id"), {"id": statmech.id}
    ).all():
        persist_artifact_batch(db_session, calculation_id=calculation_id, artifacts=[_log()])

    after = _queue(client, submission_id=submission.id)
    assert _listed(after["subjects"]) == {("statmech", statmech.public_ref)}
    assert after["reference_tier"]["not_shown"] == 0


# ---------------------------------------------------------------------------
# Stored values that no longer match the rows
# ---------------------------------------------------------------------------


def _stale_pair(session):
    """``(stored top but logs gone, stored low but logs present)``: two statmech records with review rows."""
    entry = _entry(session)
    lost = _statmech(session, entry, logged=True)
    gained = _statmech(session, entry)
    for statmech in (lost, gained):
        ensure_record_review(session, record_type=T.statmech, record_id=statmech.id)
    session.execute(
        text(
            "DELETE FROM calculation_artifact WHERE calculation_id IN "
            "(SELECT calculation_id FROM statmech_source_calculation WHERE statmech_id = :id)"
        ),
        {"id": lost.id},
    )
    # Output logs written past the services, so nothing derived the basis again.
    session.execute(
        text(
            "INSERT INTO calculation_artifact (calculation_id, kind, uri, sha256, bytes, filename) "
            "SELECT calculation_id, CAST('output_log' AS artifact_kind), 's3://bucket/' || calculation_id, "
            "lpad(to_hex(calculation_id), 64, 'a'), 10, 'job.log' "
            "FROM statmech_source_calculation WHERE statmech_id = :id"
        ),
        {"id": gained.id},
    )
    session.expire_all()
    stored = {
        statmech.id: get_record_review(session, record_type=T.statmech, record_id=statmech.id).evidence_basis
        for statmech in (lost, gained)
    }
    assert stored == {lost.id: EvidenceBasis.calculations_with_outputs, gained.id: EvidenceBasis.calculations}
    return lost, gained


def test_submission_approval_splits_on_the_derived_basis_not_the_stored_one(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    lost, gained = _stale_pair(db_session)
    submission = _submission(db_session, _api_test_user, [(T.statmech, lost), (T.statmech, gained)])

    check_required_as_logged_in_user(client, client._db_session, submission.id)

    resp = client.post(f"/api/v1/submissions/{submission.id}/approve")

    assert resp.status_code == 200, resp.text
    assert resp.json()["skipped_records"] == [
        {
            "record_type": "statmech",
            "record_ref": lost.public_ref,
            "evidence_basis": "calculations",
            "evidence_gaps": [],
            "reason": "evidence_basis_not_approvable",
            "superseded_record_refs": [],
            "required_sources": [],
        }
    ]
    assert _status(db_session, T.statmech, lost.id) is RecordReviewStatus.not_reviewed
    assert _status(db_session, T.statmech, gained.id) is RecordReviewStatus.approved


def test_bulk_approval_derives_the_basis_again_before_judging_it(db_session, login_as, _api_curator_user) -> None:
    actor = login_as(_api_curator_user)
    lost, gained = _stale_pair(db_session)

    with pytest.raises(RecordReviewConflict, match="reference_record_not_approvable") as refused:
        with db_session.begin_nested():
            bulk_set_record_review_status(
                db_session, targets=[RecordRef(T.statmech, lost.id)], status=RecordReviewStatus.approved, actor=actor
            )
    assert refused.value.context["evidence_basis"] == "calculations"
    assert _status(db_session, T.statmech, lost.id) is RecordReviewStatus.not_reviewed

    approve_required_sources(db_session, T.statmech, gained.id)
    bulk_set_record_review_status(
        db_session, targets=[RecordRef(T.statmech, gained.id)], status=RecordReviewStatus.approved, actor=actor
    )
    assert _status(db_session, T.statmech, gained.id) is RecordReviewStatus.approved
    assert get_record_review(db_session, record_type=T.statmech, record_id=gained.id).evidence_basis is (
        EvidenceBasis.calculations_with_outputs
    )


def test_the_database_refuses_an_approved_product_row_without_a_basis(db_session, login_as, _api_curator_user) -> None:
    actor = login_as(_api_curator_user)
    entry = _entry(db_session)
    statmech = _statmech(db_session, entry, logged=True)
    review = ensure_record_review(db_session, record_type=T.statmech, record_id=statmech.id)
    approve_required_sources(db_session, T.statmech, statmech.id)
    bulk_set_record_review_status(
        db_session, targets=[RecordRef(T.statmech, statmech.id)], status=RecordReviewStatus.approved, actor=actor
    )
    assert _status(db_session, T.statmech, statmech.id) is RecordReviewStatus.approved

    with pytest.raises(IntegrityError, match="ck_record_review_product_has_evidence_basis"):
        with db_session.begin_nested():
            db_session.execute(text("UPDATE record_review SET evidence_basis = NULL WHERE id = :id"), {"id": review.id})
    other = _statmech(db_session, entry, logged=True)
    with pytest.raises(IntegrityError, match="ck_record_review_product_has_evidence_basis"):
        with db_session.begin_nested():
            db_session.execute(
                text(
                    "INSERT INTO record_review (record_type, record_id, status, reviewed_by, reviewed_at) "
                    "VALUES ('statmech', :id, 'approved', :by, now())"
                ),
                {"id": other.id, "by": actor.id},
            )


# ---------------------------------------------------------------------------
# A replacement that is not approved replaces nothing
# ---------------------------------------------------------------------------


def _superseding(session, uploader_id, old, records):
    submission = create_submission(
        session,
        created_by=uploader_id,
        submission_kind=SubmissionKind.thermo,
        title="correction",
        supersedes_submission_id=old.id,
    )
    session.flush()
    for record_type, record in records:
        ensure_record_review(session, record_type=record_type, record_id=record.id, submission_id=submission.id)
        link_record(session, submission=submission, record_type=record_type, record_id=record.id)
    session.flush()
    _approve_outside_sources(session, records)
    return submission


def _source_calculations(session, statmech) -> list[Calculation]:
    return list(
        session.scalars(
            select(Calculation)
            .where(
                Calculation.id.in_(
                    select(text("calculation_id"))
                    .select_from(text("statmech_source_calculation"))
                    .where(text("statmech_id = :id"))
                )
            )
            .params(id=statmech.id)
            .order_by(Calculation.id)
        )
    )


def _with_calculations(session, statmech):
    return [(T.statmech, statmech), *((T.calculation, calc) for calc in _source_calculations(session, statmech))]


def _approve(client, submission) -> dict:
    check_required_as_logged_in_user(client, client._db_session, submission.id)
    resp = client.post(f"/api/v1/submissions/{submission.id}/approve")
    assert resp.status_code == 200, resp.text
    return resp.json()


def _statuses(session, *statmechs) -> list[str]:
    return [_status(session, T.statmech, statmech.id).value for statmech in statmechs]


def _replaced_world(client, session, uploader):
    """An approved submission of two backed statmech records, and its approved correction.

    The correction replaces the first with an bare record and the second with a backed one.
    """
    kept_entry, replaced_entry = _entry(session), _entry(session)
    kept = _statmech(session, kept_entry, logged=True)
    replaced = _statmech(session, replaced_entry, logged=True)
    old = _submission(session, uploader, [*_with_calculations(session, kept), *_with_calculations(session, replaced)])
    assert _approve(client, old)["skipped_records"] == []
    bare = _statmech(session, kept_entry)
    backed = _statmech(session, replaced_entry, logged=True)
    new = _superseding(session, uploader, old, [(T.statmech, bare), (T.statmech, backed)])
    return kept, replaced, bare, backed, new


def test_a_skipped_replacement_leaves_the_record_it_would_replace_approved(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    kept, replaced, bare, backed, new = _replaced_world(client, db_session, _api_test_user)

    body = _approve(client, new)

    skipped = [
        {
            "record_type": "statmech",
            "record_ref": bare.public_ref,
            "evidence_basis": "calculations",
            "evidence_gaps": [],
            "reason": "evidence_basis_not_approvable",
            "superseded_record_refs": [kept.public_ref],
        }
    ]
    assert body["skipped_records"] == [{**entry, "required_sources": []} for entry in skipped]
    assert _statuses(db_session, kept, replaced, bare, backed) == [
        "approved",
        "deprecated",
        "not_reviewed",
        "approved",
    ]
    # The calculations a kept record rests on are kept with it.
    assert {_status(db_session, T.calculation, c.id).value for c in _source_calculations(db_session, kept)} == {
        "approved"
    }
    assert {_status(db_session, T.calculation, c.id).value for c in _source_calculations(db_session, replaced)} == {
        "deprecated"
    }
    event = db_session.scalar(
        select(SubmissionAuditEvent).where(
            SubmissionAuditEvent.submission_id == new.id,
            SubmissionAuditEvent.event_kind == SubmissionAuditEventKind.curator_approved,
        )
    )
    assert without_act_keys(event.details_json) == {"skipped_unapprovable_records": skipped}


def test_a_replacement_approved_later_by_patch_deprecates_the_record_it_replaces(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    kept, _, bare, _, new = _replaced_world(client, db_session, _api_test_user)
    _approve(client, new)

    refused = client.patch(f"/api/v1/record-reviews/statmech/{bare.id}", json={"status": "approved"})
    assert refused.status_code == 409, refused.text
    assert _statuses(db_session, kept, bare) == ["approved", "not_reviewed"]

    for calc in _source_calculations(db_session, bare):
        attach_artifact(db_session, calculation=calc)
    db_session.flush()
    approve_required_sources(db_session, T.statmech, bare.id)
    approved = client.patch(f"/api/v1/record-reviews/statmech/{bare.id}", json={"status": "approved"})

    assert approved.status_code == 200, approved.text
    assert _statuses(db_session, kept, bare) == ["deprecated", "approved"]


def test_a_replacement_approved_later_in_bulk_deprecates_the_record_it_replaces(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    actor = login_as(_api_curator_user)
    kept, _, bare, _, new = _replaced_world(client, db_session, _api_test_user)
    _approve(client, new)

    with pytest.raises(RecordReviewConflict, match="reference_record_not_approvable"):
        with db_session.begin_nested():
            bulk_set_record_review_status(
                db_session,
                targets=[RecordRef(T.statmech, bare.id)],
                status=RecordReviewStatus.approved,
                actor=actor,
            )
    assert _statuses(db_session, kept, bare) == ["approved", "not_reviewed"]

    for calc in _source_calculations(db_session, bare):
        attach_artifact(db_session, calculation=calc)
    db_session.flush()
    approve_required_sources(db_session, T.statmech, bare.id)
    bulk_set_record_review_status(
        db_session, targets=[RecordRef(T.statmech, bare.id)], status=RecordReviewStatus.approved, actor=actor
    )

    assert _statuses(db_session, kept, bare) == ["deprecated", "approved"]


def _chain(client, session, uploader, *, last_backed: bool):
    """Three submissions, each superseding the one before, on one subject: backed, bare, then ``last_backed``."""
    entry = _entry(session)
    first = _statmech(session, entry, logged=True)
    one = _submission(session, uploader, [(T.statmech, first)])
    _approve(client, one)
    second = _statmech(session, entry)
    two = _superseding(
        session, uploader, one, [(T.statmech, second), (T.statmech, _statmech(session, _entry(session), logged=True))]
    )
    assert [r["superseded_record_refs"] for r in _approve(client, two)["skipped_records"]] == [[first.public_ref]]
    third = _statmech(session, entry, logged=last_backed)
    three = _superseding(
        session, uploader, two, [(T.statmech, third), (T.statmech, _statmech(session, _entry(session), logged=True))]
    )
    return first, second, third, three


def test_an_approved_third_in_a_chain_deprecates_the_first_through_a_skipped_second(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    first, second, third, three = _chain(client, db_session, _api_test_user, last_backed=True)
    assert _statuses(db_session, first, second) == ["approved", "not_reviewed"]

    assert _approve(client, three)["skipped_records"] == []

    assert _statuses(db_session, first, second, third) == ["deprecated", "deprecated", "approved"]


def test_a_skipped_third_in_a_chain_leaves_the_first_approved_and_names_it(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    first, second, third, three = _chain(client, db_session, _api_test_user, last_backed=False)

    body = _approve(client, three)

    assert [(r["record_ref"], r["superseded_record_refs"]) for r in body["skipped_records"]] == [
        (third.public_ref, [first.public_ref])
    ]
    assert _statuses(db_session, first, second, third) == ["approved", "not_reviewed", "not_reviewed"]

    for calc in _source_calculations(db_session, third):
        attach_artifact(db_session, calculation=calc)
    db_session.flush()
    approve_required_sources(db_session, T.statmech, third.id)
    approved = client.patch(f"/api/v1/record-reviews/statmech/{third.id}", json={"status": "approved"})

    assert approved.status_code == 200, approved.text
    assert _statuses(db_session, first, second, third) == ["deprecated", "not_reviewed", "approved"]


def _chain_statements(db_session, call) -> list[str]:
    """The statements ``call`` runs that walk supersession edges, approved submissions or what they supersede."""
    from sqlalchemy import event

    seen: list[str] = []

    def hook(conn, cursor, statement, *args):
        seen.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", hook)
    try:
        call()
    finally:
        event.remove(bind, "before_cursor_execute", hook)
    return [
        statement
        for statement in seen
        if "scientific_record_supersession" in statement
        or "supersedes_submission_id" in statement
        or ("submission_record_link" in statement and "submission.status" in statement)
    ]


@pytest.mark.parametrize("count", [2, 12])
def test_the_walk_for_replaced_records_is_one_per_batch_not_one_per_record(
    client, db_session, login_as, _api_curator_user, _api_test_user, count
) -> None:
    actor = login_as(_api_curator_user)
    records = [_statmech(db_session, _entry(db_session), logged=True) for _ in range(count)]
    _approve(client, _submission(db_session, _api_test_user, [(T.statmech, record) for record in records]))
    for record in records:
        bulk_set_record_review_status(
            db_session,
            targets=[RecordRef(T.statmech, record.id)],
            status=RecordReviewStatus.under_review,
            actor=actor,
        )
    db_session.flush()

    walked = _chain_statements(
        db_session,
        lambda: bulk_set_record_review_status(
            db_session,
            targets=[RecordRef(T.statmech, record.id) for record in records],
            status=RecordReviewStatus.approved,
            actor=actor,
        ),
    )

    # One for the edges, one for the approved submissions linking the records, one for what those supersede,
    # one for the submissions that supersede the records' own.
    assert len(walked) == 4
    assert _statuses(db_session, *records) == ["approved"] * count


# ---------------------------------------------------------------------------
# A record replaced through a submission cannot be approved beside its replacement
# ---------------------------------------------------------------------------


def test_a_record_replaced_through_a_submission_cannot_be_approved_again_while_its_replacement_is(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    actor = login_as(_api_curator_user)
    _, replaced, _, backed, new = _replaced_world(client, db_session, _api_test_user)
    _approve(client, new)
    assert _statuses(db_session, replaced, backed) == ["deprecated", "approved"]

    refused = client.patch(f"/api/v1/record-reviews/statmech/{replaced.id}", json={"status": "approved"})

    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "superseded_record_not_approvable"
    assert refused.json()["context"] == {
        "record_type": "statmech",
        "record_ref": replaced.public_ref,
        "superseded_by_ref": backed.public_ref,
    }
    with pytest.raises(RecordReviewConflict, match="superseded_record_not_approvable"):
        with db_session.begin_nested():
            bulk_set_record_review_status(
                db_session,
                targets=[RecordRef(T.statmech, replaced.id)],
                status=RecordReviewStatus.approved,
                actor=actor,
            )
    assert _statuses(db_session, replaced, backed) == ["deprecated", "approved"]

    # With the replacement out of approved, the earlier record can stand again.
    reopened = client.patch(f"/api/v1/record-reviews/statmech/{backed.id}", json={"status": "under_review"})
    assert reopened.status_code == 200, reopened.text
    approve_required_sources(db_session, T.statmech, replaced.id)
    again = client.patch(f"/api/v1/record-reviews/statmech/{replaced.id}", json={"status": "approved"})
    assert again.status_code == 200, again.text
    assert _statuses(db_session, replaced, backed) == ["approved", "under_review"]


def test_approving_the_superseded_submission_after_its_replacement_leaves_the_replacement_standing(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    entry = _entry(db_session)
    first = _statmech(db_session, entry, logged=True)
    old = _submission(db_session, _api_test_user, [(T.statmech, first)])
    second = _statmech(db_session, entry, logged=True)
    new = _superseding(db_session, _api_test_user, old, [(T.statmech, second)])
    assert _approve(client, new)["approved_record_count"] == 1

    body = _approve(client, old)

    assert (body["status"], body["approved_record_count"], body["skipped_records"]) == ("approved", 0, [])
    assert _statuses(db_session, first, second) == ["deprecated", "approved"]
    event = db_session.scalar(
        select(SubmissionAuditEvent).where(
            SubmissionAuditEvent.submission_id == old.id,
            SubmissionAuditEvent.event_kind == SubmissionAuditEventKind.curator_approved,
        )
    )
    assert without_act_keys(event.details_json) == {
        "skipped_superseded_records": [
            {"record_type": "statmech", "record_ref": first.public_ref, "superseded_by_ref": second.public_ref}
        ]
    }


# ---------------------------------------------------------------------------
# An earlier record with no counterpart in a partly approved replacement
# ---------------------------------------------------------------------------


def _backed(session, record_type, record):
    back_with_outputs(session, record_type, record.id)
    return record


def _old_and_partial_new(client, session, uploader, old_record, new_records):
    """An approved submission of ``old_record``, and a correction of it holding ``new_records``."""
    old = _submission(session, uploader, [old_record])
    assert _approve(client, old)["skipped_records"] == []
    return _superseding(session, uploader, old, new_records)


def test_a_thermo_on_another_entry_of_the_species_is_no_counterpart_and_the_earlier_one_is_kept(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    species = make_species(db_session)
    ground = make_species_entry(db_session, species)
    excited = make_species_entry(db_session, species, electronic_state_label="A")
    assert ground.id != excited.id
    earlier = _backed(db_session, T.thermo, make_thermo_scalar(db_session, species_entry=ground, thermodynamic_target_kind=TARGET))
    bare = make_thermo_scalar(db_session, species_entry=excited, thermodynamic_target_kind=TARGET)
    new = _old_and_partial_new(
        client, db_session, _api_test_user, (T.thermo, earlier), [(T.species_entry, excited), (T.thermo, bare)]
    )

    body = _approve(client, new)

    assert [(r["record_ref"], r["superseded_record_refs"]) for r in body["skipped_records"]] == [
        (bare.public_ref, [])
    ]
    assert body["superseded_records_kept"] == [{"record_type": "thermo", "record_ref": earlier.public_ref}]
    assert _status(db_session, T.thermo, earlier.id) is RecordReviewStatus.approved
    event = db_session.scalar(
        select(SubmissionAuditEvent).where(
            SubmissionAuditEvent.submission_id == new.id,
            SubmissionAuditEvent.event_kind == SubmissionAuditEventKind.curator_approved,
        )
    )
    assert event.details_json["superseded_records_kept"] == [
        {"record_type": "thermo", "record_ref": earlier.public_ref}
    ]


def test_a_rate_in_the_other_direction_is_no_counterpart_and_the_earlier_one_is_kept(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    from app.db.models.common import KineticsDirection

    login_as(_api_curator_user)
    reaction_entry = _reaction_entry(db_session)
    earlier = _backed(
        db_session,
        T.kinetics,
        make_kinetics(db_session, reaction_entry=reaction_entry, direction=KineticsDirection.forward),
    )
    bare = make_kinetics(db_session, reaction_entry=reaction_entry, direction=KineticsDirection.reverse)
    new = _old_and_partial_new(
        client,
        db_session,
        _api_test_user,
        (T.kinetics, earlier),
        [(T.reaction_entry, reaction_entry), (T.kinetics, bare)],
    )

    body = _approve(client, new)

    assert [(r["record_ref"], r["superseded_record_refs"]) for r in body["skipped_records"]] == [
        (bare.public_ref, [])
    ]
    assert body["superseded_records_kept"] == [{"record_type": "kinetics", "record_ref": earlier.public_ref}]
    assert _status(db_session, T.kinetics, earlier.id) is RecordReviewStatus.approved


def test_a_transport_with_no_counterpart_is_kept_when_the_replacement_holds_only_an_unbacked_thermo(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    entry = _entry(db_session)
    earlier = _backed(db_session, T.transport, make_transport(db_session, species_entry=entry))
    bare = make_thermo_scalar(db_session, species_entry=entry, thermodynamic_target_kind=TARGET)
    new = _old_and_partial_new(
        client, db_session, _api_test_user, (T.transport, earlier), [(T.species_entry, entry), (T.thermo, bare)]
    )

    body = _approve(client, new)

    assert body["superseded_records_kept"] == [{"record_type": "transport", "record_ref": earlier.public_ref}]
    assert _status(db_session, T.transport, earlier.id) is RecordReviewStatus.approved
    assert _status(db_session, T.thermo, bare.id) is RecordReviewStatus.not_reviewed


def test_a_record_with_no_counterpart_is_deprecated_when_the_replacement_skipped_nothing(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    entry = _entry(db_session)
    earlier = _backed(db_session, T.transport, make_transport(db_session, species_entry=entry))
    replacement = _statmech(db_session, entry, logged=True)
    new = _old_and_partial_new(client, db_session, _api_test_user, (T.transport, earlier), [(T.statmech, replacement)])

    body = _approve(client, new)

    assert (body["skipped_records"], body["superseded_records_kept"]) == ([], [])
    assert _status(db_session, T.transport, earlier.id) is RecordReviewStatus.deprecated


# ---------------------------------------------------------------------------
# The calculations of a kept record follow it when its replacement is approved later
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["patch", "bulk"])
def test_the_end_state_of_a_kept_records_calculations_does_not_depend_on_when_its_replacement_is_approved(
    client, db_session, login_as, _api_curator_user, _api_test_user, path
) -> None:
    actor = login_as(_api_curator_user)
    kept, replaced, bare, _, new = _replaced_world(client, db_session, _api_test_user)
    _approve(client, new)

    def calculation_statuses(statmech) -> set[str]:
        return {_status(db_session, T.calculation, c.id).value for c in _source_calculations(db_session, statmech)}

    assert (calculation_statuses(kept), calculation_statuses(replaced)) == ({"approved"}, {"deprecated"})
    for calc in _source_calculations(db_session, bare):
        attach_artifact(db_session, calculation=calc)
    db_session.flush()
    approve_required_sources(db_session, T.statmech, bare.id)

    if path == "patch":
        approved = client.patch(f"/api/v1/record-reviews/statmech/{bare.id}", json={"status": "approved"})
        assert approved.status_code == 200, approved.text
    else:
        bulk_set_record_review_status(
            db_session, targets=[RecordRef(T.statmech, bare.id)], status=RecordReviewStatus.approved, actor=actor
        )

    assert _statuses(db_session, kept, bare) == ["deprecated", "approved"]
    # What the direct path leaves: the earlier record's calculations deprecated with it.
    assert calculation_statuses(kept) == {"deprecated"}


def _under_review(session, record_type, record_id, actor) -> None:
    bulk_set_record_review_status(
        session, targets=[RecordRef(record_type, record_id)], status=RecordReviewStatus.under_review, actor=actor
    )


def test_a_calculation_another_live_record_reads_stays_when_its_record_is_replaced_later(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    actor = login_as(_api_curator_user)
    kept, _, bare, _, new = _replaced_world(client, db_session, _api_test_user)
    _approve(client, new)
    shared, *rest = _source_calculations(db_session, kept)
    other = _statmech(db_session, _entry(db_session), logged=True)
    attach_statmech_source_calculation(
        db_session, statmech=other, calculation=shared, role=StatmechCalculationRole.imported
    )
    ensure_record_review(db_session, record_type=T.statmech, record_id=other.id)
    approve_required_sources(db_session, T.statmech, other.id)
    bulk_set_record_review_status(
        db_session, targets=[RecordRef(T.statmech, other.id)], status=RecordReviewStatus.approved, actor=actor
    )
    for calc in _source_calculations(db_session, bare):
        attach_artifact(db_session, calculation=calc)
    db_session.flush()
    approve_required_sources(db_session, T.statmech, bare.id)

    bulk_set_record_review_status(
        db_session, targets=[RecordRef(T.statmech, bare.id)], status=RecordReviewStatus.approved, actor=actor
    )

    assert _statuses(db_session, kept, bare, other) == ["deprecated", "approved", "approved"]
    assert _status(db_session, T.calculation, shared.id) is RecordReviewStatus.approved
    assert {_status(db_session, T.calculation, c.id).value for c in rest} == {"deprecated"}


def test_a_replacement_in_a_bulk_with_a_record_that_replaces_nothing_still_deprecates_what_it_replaces(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    actor = login_as(_api_curator_user)
    kept, _, bare, _, new = _replaced_world(client, db_session, _api_test_user)
    _approve(client, new)
    free = _statmech(db_session, _entry(db_session), logged=True)
    approve_required_sources(db_session, T.statmech, free.id)
    for calc in _source_calculations(db_session, bare):
        attach_artifact(db_session, calculation=calc)
    db_session.flush()
    approve_required_sources(db_session, T.statmech, bare.id)

    bulk_set_record_review_status(
        db_session,
        targets=[RecordRef(T.statmech, free.id), RecordRef(T.statmech, bare.id)],
        status=RecordReviewStatus.approved,
        actor=actor,
    )

    assert _statuses(db_session, kept, bare, free) == ["deprecated", "approved", "approved"]


@pytest.mark.parametrize("reverse", [False, True])
def test_a_bulk_approves_a_record_before_the_one_that_supersedes_it_by_an_edge_whatever_it_replaces(
    client, db_session, login_as, _api_curator_user, _api_test_user, reverse
) -> None:
    from app.services.scientific_record_supersession import supersede_scientific_record

    actor = login_as(_api_curator_user)
    entry = _entry(db_session)
    first, second = (_statmech(db_session, entry, logged=True) for _ in range(2))
    old = _submission(
        db_session, _api_test_user, [*_with_calculations(db_session, first), *_with_calculations(db_session, second)]
    )
    _approve(client, old)
    # A replaces both records through its submission; B replaces A by an edge.
    a = _statmech(db_session, entry, logged=True)
    _approve(client, _superseding(db_session, _api_test_user, old, [(T.statmech, a)]))
    b = _statmech(db_session, entry, logged=True)
    ensure_record_review(db_session, record_type=T.statmech, record_id=b.id)
    approve_required_sources(db_session, T.statmech, b.id)
    bulk_set_record_review_status(
        db_session, targets=[RecordRef(T.statmech, b.id)], status=RecordReviewStatus.approved, actor=actor
    )
    supersede_scientific_record(
        db_session,
        record_type=T.statmech,
        superseded_record_id=a.id,
        superseding_record_id=b.id,
        actor=actor,
        reason="corrected",
    )
    _under_review(db_session, T.statmech, b.id, actor)
    assert _statuses(db_session, a, b) == ["deprecated", "under_review"]

    targets = [RecordRef(T.statmech, a.id), RecordRef(T.statmech, b.id)]
    bulk_set_record_review_status(
        db_session,
        targets=targets[::-1] if reverse else targets,
        status=RecordReviewStatus.approved,
        actor=actor,
    )

    assert _statuses(db_session, a, b) == ["deprecated", "approved"]


# ---------------------------------------------------------------------------
# A calculation that cannot be deprecated is left as it is, and named
# ---------------------------------------------------------------------------


def test_a_calculation_under_review_is_left_and_named_when_the_replacement_is_approved_directly(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    actor = login_as(_api_curator_user)
    _, replaced, _, _, new = _replaced_world(client, db_session, _api_test_user)
    held = _source_calculations(db_session, replaced)[0]
    _under_review(db_session, T.calculation, held.id, actor)

    body = _approve(client, new)

    assert _status(db_session, T.statmech, replaced.id) is RecordReviewStatus.deprecated
    assert _status(db_session, T.calculation, held.id) is RecordReviewStatus.under_review
    assert body["calculations_left_in_place"] == [
        {"record_type": "calculation", "record_ref": held.public_ref, "review_status": "under_review"}
    ]
    event = db_session.scalar(
        select(SubmissionAuditEvent).where(
            SubmissionAuditEvent.submission_id == new.id,
            SubmissionAuditEvent.event_kind == SubmissionAuditEventKind.curator_approved,
        )
    )
    assert event.details_json["calculations_left_in_place"] == body["calculations_left_in_place"]


def test_a_calculation_under_review_is_left_and_named_when_the_replacement_is_approved_later(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    actor = login_as(_api_curator_user)
    kept, _, bare, _, new = _replaced_world(client, db_session, _api_test_user)
    _approve(client, new)
    held = _source_calculations(db_session, kept)[0]
    _under_review(db_session, T.calculation, held.id, actor)
    for calc in _source_calculations(db_session, bare):
        attach_artifact(db_session, calculation=calc)
    db_session.flush()
    approve_required_sources(db_session, T.statmech, bare.id)

    approved = client.patch(f"/api/v1/record-reviews/statmech/{bare.id}", json={"status": "approved"})

    assert approved.status_code == 200, approved.text
    assert _statuses(db_session, kept, bare) == ["deprecated", "approved"]
    assert _status(db_session, T.calculation, held.id) is RecordReviewStatus.under_review
    note = db_session.scalar(
        text("SELECT note FROM record_review WHERE record_type = 'statmech' AND record_id = :id"), {"id": kept.id}
    )
    assert held.public_ref in note


# ---------------------------------------------------------------------------
# The cost of keeping records does not grow with their number
# ---------------------------------------------------------------------------


def _all_statements(db_session, call) -> int:
    from sqlalchemy import event

    seen: list[str] = []

    def hook(conn, cursor, statement, *args):
        seen.append(statement)

    bind = db_session.get_bind()
    event.listen(bind, "before_cursor_execute", hook)
    try:
        call()
    finally:
        event.remove(bind, "before_cursor_execute", hook)
    return len(seen)


def _kept_world(client, session, uploader, count: int, *, subjects: int):
    """``count`` approved statmech records over ``subjects`` entries, and a correction with one bare record each."""
    entries = [_entry(session) for _ in range(subjects)]
    earlier = [_statmech(session, entries[index % subjects], logged=True) for index in range(count)]
    links = [link for record in earlier for link in _with_calculations(session, record)]
    old = _submission(session, uploader, links)
    assert _approve(client, old)["skipped_records"] == []
    bare = [_statmech(session, entry) for entry in entries]
    extra = _statmech(session, _entry(session), logged=True)
    new = _superseding(session, uploader, old, [*((T.statmech, record) for record in bare), (T.statmech, extra)])
    return earlier, bare, old, new


@pytest.mark.parametrize("subjects", [1, 2])
def test_keeping_records_costs_the_same_number_of_statements_for_two_and_for_twelve(
    client, db_session, login_as, _api_curator_user, _api_test_user, subjects
) -> None:
    from app.services.record_review import split_unapprovable_targets
    from app.services.submission import (
        _kept_by_skipped_replacements,
        _record_links_as_targets,
        _split_in_use,
        _without_kept,
    )

    login_as(_api_curator_user)
    counts = []
    for count in (2, 12):
        earlier, bare, old, new = _kept_world(client, db_session, _api_test_user, count, subjects=subjects)
        linked = _record_links_as_targets(new)
        approvable, unapprovable = split_unapprovable_targets(db_session, linked)
        deprecable, _ = _split_in_use(db_session, old)
        db_session.flush()
        kept: dict = {}

        def keep(
            new=new, linked=linked, approvable=approvable, unapprovable=unapprovable, deprecable=deprecable, kept=kept
        ):
            kept["set"], kept["alone"] = _kept_by_skipped_replacements(
                db_session, new, linked, approvable, unapprovable, deprecable
            )
            kept["rest"] = _without_kept(db_session, deprecable, kept["set"])

        counts.append(_all_statements(db_session, keep))
        assert kept["set"] == {(T.statmech, record.id) for record in earlier}
        assert (kept["rest"], kept["alone"]) == ([], [])
        assert sorted(ref for entry in unapprovable for ref in entry["superseded_record_refs"]) == sorted(
            record.public_ref for record in earlier
        )

        body = _approve(client, new)
        assert _statuses(db_session, *earlier) == ["approved"] * count
        assert len(body["skipped_records"]) == subjects

    assert counts[0] == counts[1]
    assert counts[0] <= 14
