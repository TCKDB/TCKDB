"""The approval-sources trigger: what is deployed, what generated it and how a refusal reaches a route.

Its behaviour at commit is in ``test_approval_sources_trigger_committed``; the rolled-back test transaction never
commits, so these tests force the deferred checks early where they need the trigger to fire.
"""

from __future__ import annotations

import re

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.api.errors import public_integrity_error
from app.db.models.app_user import AppUser
from app.db.models.common import AppUserRole, RecordReviewStatus, SubmissionRecordType
from app.services.review_sources import (
    APPROVAL_SOURCES_FUNCTION,
    APPROVAL_SOURCES_INSERT_TRIGGER,
    APPROVAL_SOURCES_UPDATE_TRIGGER,
    PRODUCT_TYPES,
    SOURCE_EDGES,
    approval_sources_ddl,
    approval_sources_function_body,
)
from tests._approval_sources_world import entry, linked_calculations
from tests.services.scientific_read._factories import make_thermo_scalar, set_review

T = SubmissionRecordType


def test_deployed_function_body_equals_generator(db_session) -> None:
    deployed = db_session.scalar(
        text("SELECT prosrc FROM pg_proc WHERE proname = :name AND pronamespace = 'public'::regnamespace"),
        {"name": APPROVAL_SOURCES_FUNCTION},
    )

    assert deployed == approval_sources_function_body()


def test_triggers_are_deferred_constraint_triggers_on_insert_and_status_update(db_session) -> None:
    rows = {
        row.tgname: row
        for row in db_session.execute(
            text(
                "SELECT t.tgname, t.tgconstraint <> 0 AS is_constraint, t.tgdeferrable, t.tginitdeferred, "
                "pg_get_triggerdef(t.oid) AS definition, p.proname "
                "FROM pg_trigger t JOIN pg_proc p ON p.oid = t.tgfoid "
                "WHERE t.tgrelid = 'public.record_review'::regclass AND NOT t.tgisinternal "
                "AND p.proname = :name"
            ),
            {"name": APPROVAL_SOURCES_FUNCTION},
        )
    }

    assert set(rows) == {APPROVAL_SOURCES_INSERT_TRIGGER, APPROVAL_SOURCES_UPDATE_TRIGGER}
    for row in rows.values():
        assert (row.is_constraint, row.tgdeferrable, row.tginitdeferred) == (True, True, True)
        assert "FOR EACH ROW" in row.definition
        assert "NEW.status = 'approved'" in row.definition or "new.status = 'approved'" in row.definition.lower()
    insert, update = rows[APPROVAL_SOURCES_INSERT_TRIGGER].definition, rows[APPROVAL_SOURCES_UPDATE_TRIGGER].definition
    assert "AFTER INSERT ON" in insert and "AFTER UPDATE OF status ON" in update
    assert "tckdb.record_review_restoring" in insert
    assert "tckdb.record_review_restoring" not in update
    assert "old.status IS DISTINCT FROM" in update.lower()
    assert "OLD" not in insert


def test_generator_reads_required_edges_only() -> None:
    body = approval_sources_function_body()
    ddl = approval_sources_ddl()
    required = [edge for edge in SOURCE_EDGES if edge.kind == "required"]
    required_columns = {edge.source_col for edge in required}

    for edge in required:
        assert edge.from_sql in body, edge.name
    identities = [edge for edge in SOURCE_EDGES if edge.kind == "identity" and edge.source_col not in required_columns]
    assert identities
    for edge in identities:
        assert edge.source_col not in body, edge.name
    assert "network_solve_transport" not in body
    assert body in ddl
    assert ddl.count("CREATE CONSTRAINT TRIGGER") == 2


def test_the_body_is_built_from_the_required_edges_of_every_product_type() -> None:
    body = approval_sources_function_body()

    for record_type in sorted(PRODUCT_TYPES, key=lambda t: t.value):
        assert f"'{record_type.value}'" in body
    assert body == approval_sources_function_body()
    assert "FOR UPDATE" not in body and "FOR SHARE" not in body


def _reviewer(session) -> AppUser:
    user = AppUser(username="approval-sources-trigger-curator", role=AppUserRole.curator)
    session.add(user)
    session.flush()
    return user


def test_refusal_maps_to_required_sources_not_approved(db_session) -> None:
    user = _reviewer(db_session)
    thermo = make_thermo_scalar(db_session, species_entry=entry(db_session))
    for calculation_id, role in linked_calculations(db_session, T.thermo, thermo.id):
        status = RecordReviewStatus.under_review if role == "freq" else RecordReviewStatus.approved
        set_review(db_session, record_type=T.calculation, record_id=calculation_id, status=status, reviewed_by=user.id)
    db_session.execute(
        text(f"SET CONSTRAINTS {APPROVAL_SOURCES_INSERT_TRIGGER}, {APPROVAL_SOURCES_UPDATE_TRIGGER} IMMEDIATE")
    )

    with pytest.raises(IntegrityError) as raised, db_session.begin_nested():
        db_session.execute(
            text(
                "UPDATE record_review SET status = 'approved', reviewed_by = :user, reviewed_at = now() "
                "WHERE record_type = 'thermo' AND record_id = :id"
            ),
            {"user": user.id, "id": thermo.id},
        )

    code, message, context, specific = public_integrity_error(raised.value)
    assert code == "required_sources_not_approved"
    assert specific is False
    assert context == {"record_type": "thermo", "record_ref": thermo.public_ref}
    assert APPROVAL_SOURCES_FUNCTION not in message
    for value in (message, *context.values()):
        assert not re.search(r"\b\d+\b", value)
