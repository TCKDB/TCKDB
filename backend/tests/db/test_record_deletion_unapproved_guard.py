"""The database lets a record that was never approved be deleted through the audited path, and nothing else.

The audit row's ``first_approved_at`` is set exactly when the record was approved. A never-approved record's own rows
are not guarded; what the audit row and the permit free is the append-only review row, and only for that record.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.models.common import SubmissionRecordType
from app.services.record_review import ensure_record_review
from tests.db.test_record_deletion_guard import _IMMUTABLE, _admin, _kinetics, _name, _refused, _sqlstate


def _audit(session, kinetics, actor, *, approved_at: str | None) -> None:
    session.execute(
        text(
            "INSERT INTO record_deletion (record_type, record_id, record_public_ref, first_approved_at, reason, "
            "deleted_by, snapshot) VALUES ('kinetics', :id, :ref, "
            + ("now()" if approved_at else "NULL")
            + ", 'test', :by, '{}'::jsonb)"
        ),
        {"id": kinetics.id, "ref": kinetics.public_ref, "by": actor.id},
    )


def _never_approved(session):
    kinetics = _kinetics(session, approve=False)
    ensure_record_review(session, record_type=SubmissionRecordType.kinetics, record_id=kinetics.id)
    return kinetics


_DELETE_EVENTS = (
    "DELETE FROM record_review_event WHERE record_review_id IN "
    "(SELECT id FROM record_review WHERE record_type = 'kinetics' AND record_id = :id)"
)


def _review_rows(session, kinetics) -> int:
    return session.execute(
        text("SELECT count(*) FROM record_review WHERE record_type = 'kinetics' AND record_id = :id"),
        {"id": kinetics.id},
    ).scalar_one()


def test_a_never_approved_record_takes_an_audit_row_with_no_approval_date_and_the_permit_follows(db_session) -> None:
    kinetics = _never_approved(db_session)
    _audit(db_session, kinetics, _admin(db_session), approved_at=None)
    assert db_session.execute(
        text("SELECT xact_id IS NOT NULL FROM record_deletion WHERE record_public_ref = :r"), {"r": kinetics.public_ref}
    ).scalar_one()
    _name(db_session, kinetics)

    db_session.execute(text(_DELETE_EVENTS), {"id": kinetics.id})
    db_session.execute(text("DELETE FROM record_review WHERE record_type = 'kinetics' AND record_id = :id"), {"id": kinetics.id})
    db_session.execute(text("DELETE FROM kinetics WHERE id = :id"), {"id": kinetics.id})

    assert _review_rows(db_session, kinetics) == 0


def test_an_audit_row_for_a_never_approved_record_may_not_state_an_approval_date(db_session) -> None:
    kinetics = _never_approved(db_session)
    with pytest.raises(DBAPIError) as raised, db_session.begin_nested():
        _audit(db_session, kinetics, _admin(db_session), approved_at="now")
    assert _sqlstate(raised.value) == "23514"


def test_an_audit_row_for_an_approved_record_may_not_leave_the_approval_date_out(db_session) -> None:
    kinetics = _kinetics(db_session)
    with pytest.raises(DBAPIError) as raised, db_session.begin_nested():
        _audit(db_session, kinetics, _admin(db_session), approved_at=None)
    assert _sqlstate(raised.value) == "23514"
    assert db_session.execute(text("SELECT count(*) FROM record_deletion")).scalar_one() == 0


def test_an_audit_row_for_an_approved_record_may_not_state_another_date(db_session) -> None:
    kinetics = _kinetics(db_session)
    actor = _admin(db_session)
    for claimed in ("first_approved_at + interval '1 second'", "first_approved_at - interval '1 day'"):
        with pytest.raises(DBAPIError, match="must equal the first approval date") as raised, db_session.begin_nested():
            db_session.execute(
                text(
                    "INSERT INTO record_deletion (record_type, record_id, record_public_ref, first_approved_at, reason, "
                    f"deleted_by, snapshot) SELECT 'kinetics', :id, :ref, {claimed}, 'test', :by, '{{}}'::jsonb "
                    "FROM record_review WHERE record_type = 'kinetics' AND record_id = :id"
                ),
                {"id": kinetics.id, "ref": kinetics.public_ref, "by": actor.id},
            )
        assert _sqlstate(raised.value) == "23514"
    assert db_session.execute(text("SELECT count(*) FROM record_deletion")).scalar_one() == 0
    _audit_with_review_date(db_session, kinetics, actor)
    assert db_session.execute(text("SELECT count(*) FROM record_deletion")).scalar_one() == 1


def _audit_with_review_date(session, kinetics, actor) -> None:
    session.execute(
        text(
            "INSERT INTO record_deletion (record_type, record_id, record_public_ref, first_approved_at, reason, "
            "deleted_by, snapshot) SELECT 'kinetics', :id, :ref, first_approved_at, 'test', :by, '{}'::jsonb "
            "FROM record_review WHERE record_type = 'kinetics' AND record_id = :id"
        ),
        {"id": kinetics.id, "ref": kinetics.public_ref, "by": actor.id},
    )


def test_an_audit_row_names_a_record_that_exists_under_that_public_reference(db_session) -> None:
    kinetics = _never_approved(db_session)
    actor = _admin(db_session)
    for record_id, ref in ((kinetics.id, "kin_not_its_reference"), (-7, kinetics.public_ref)):
        with pytest.raises(DBAPIError, match="names no record under that public reference") as raised:
            with db_session.begin_nested():
                db_session.execute(
                    text(
                        "INSERT INTO record_deletion (record_type, record_id, record_public_ref, first_approved_at, "
                        "reason, deleted_by, snapshot) VALUES ('kinetics', :id, :ref, NULL, 'test', :by, '{}'::jsonb)"
                    ),
                    {"id": record_id, "ref": ref, "by": actor.id},
                )
        assert _sqlstate(raised.value) == "23514"
    assert db_session.execute(text("SELECT count(*) FROM record_deletion")).scalar_one() == 0


def test_the_review_row_of_a_never_approved_record_is_freed_by_its_own_permit_only(db_session) -> None:
    kinetics = _never_approved(db_session)
    other = _never_approved(db_session)
    delete_review = "DELETE FROM record_review WHERE record_type = 'kinetics' AND record_id = :id"

    assert _refused(db_session, delete_review, id=kinetics.id) == _IMMUTABLE
    _audit(db_session, kinetics, _admin(db_session), approved_at=None)
    assert _refused(db_session, delete_review, id=kinetics.id) == _IMMUTABLE  # the setting is still missing
    _name(db_session, kinetics)
    assert _refused(db_session, delete_review, id=other.id) == _IMMUTABLE
    assert _refused(db_session, _DELETE_EVENTS, id=other.id) == _IMMUTABLE
    db_session.execute(text(_DELETE_EVENTS), {"id": kinetics.id})
    db_session.execute(text(delete_review), {"id": kinetics.id})
    assert _review_rows(db_session, kinetics) == 0
    assert _review_rows(db_session, other) == 1


def test_a_permit_for_a_never_approved_record_frees_nothing_of_an_approved_one(db_session) -> None:
    never = _never_approved(db_session)
    approved = _kinetics(db_session)
    _audit(db_session, never, _admin(db_session), approved_at=None)
    _name(db_session, never)

    assert _refused(db_session, "DELETE FROM kinetics WHERE id = :id", id=approved.id) == _IMMUTABLE
    assert (
        _refused(
            db_session, "DELETE FROM record_review WHERE record_type = 'kinetics' AND record_id = :id", id=approved.id
        )
        == _IMMUTABLE
    )


def test_the_rows_of_a_never_approved_record_are_not_guarded_without_a_permit(db_session) -> None:
    """The accepted-science guards stand aside for a record never approved, so the migration adds no exemption to them."""
    kinetics = _never_approved(db_session)
    db_session.execute(text("UPDATE kinetics SET note = 'edited' WHERE id = :id"), {"id": kinetics.id})
    db_session.execute(text("DELETE FROM kinetics WHERE id = :id"), {"id": kinetics.id})
    assert db_session.execute(text("SELECT count(*) FROM kinetics WHERE id = :id"), {"id": kinetics.id}).scalar_one() == 0
    # The review row is append-only whatever the record's state.
    assert _review_rows(db_session, kinetics) == 1
    assert _refused(
        db_session, "DELETE FROM record_review WHERE record_type = 'kinetics' AND record_id = :id", id=kinetics.id
    ) == _IMMUTABLE
