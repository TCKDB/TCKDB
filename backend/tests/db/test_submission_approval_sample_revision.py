"""The approval-sample revision adds the ``checked`` review event kind and two append-only tables; its downgrade stops while a ``checked`` event exists."""

from __future__ import annotations

import subprocess

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.models.common import ApprovalSampleReason, ApprovalSampleRule, RecordReviewEventKind
from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, scratch_database

REVISION = "e4a9c2d7b185"
PREVIOUS = "88017c6f1bfb"
TABLES = ("submission_approval_sample", "submission_approval_sample_record")


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _labels(engine, enum: str) -> list[str]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                text(
                    "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
                    "WHERE t.typname = :t ORDER BY e.enumsortorder"
                ),
                {"t": enum},
            ).scalars()
        )


def _tables(engine) -> set[str]:
    with engine.connect() as conn:
        return set(
            conn.execute(
                text("SELECT table_name FROM information_schema.tables WHERE table_name = ANY(:n)"), {"n": list(TABLES)}
            ).scalars()
        )


def test_the_revision_sits_on_the_previous_head():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_upgrade_adds_the_tables_and_labels_and_downgrade_removes_them(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    assert _tables(engine) == set()
    assert _labels(engine, "record_review_event_kind") == ["created", "status_change", "basis_change"]

    _alembic("upgrade", REVISION, env)
    assert _tables(engine) == set(TABLES)
    assert _labels(engine, "record_review_event_kind") == [kind.value for kind in RecordReviewEventKind]
    assert _labels(engine, "approval_sample_rule") == [rule.value for rule in ApprovalSampleRule]
    assert _labels(engine, "approval_sample_reason") == [reason.value for reason in ApprovalSampleReason]

    _alembic("downgrade", PREVIOUS, env)
    assert _tables(engine) == set()
    assert _labels(engine, "record_review_event_kind") == ["created", "status_change", "basis_change"]
    assert _labels(engine, "approval_sample_rule") == []

    _alembic("upgrade", REVISION, env)
    assert _tables(engine) == set(TABLES)


def test_update_delete_and_truncate_are_refused_on_both_tables(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        user = conn.execute(text("INSERT INTO app_user (username, role) VALUES ('u', 'curator') RETURNING id")).scalar_one()
        submission = conn.execute(
            text(
                "INSERT INTO submission (submission_kind, status, created_by, title) "
                "VALUES ('thermo', 'pending', :u, 't') RETURNING id"
            ),
            {"u": user},
        ).scalar_one()
        event = conn.execute(
            text(
                "INSERT INTO submission_audit_event (submission_id, event_kind, actor_kind) "
                "VALUES (:s, 'curator_approved', 'curator') RETURNING id"
            ),
            {"s": submission},
        ).scalar_one()
        sample = conn.execute(
            text(
                "INSERT INTO submission_approval_sample (submission_id, audit_event_id, rule, reviewable_count, "
                "flagged_count, unflagged_count, sample_size, full_review_below, sample_floor, seed_basis, order_rule, "
                "approved_by) VALUES (:s, :e, 'full_review', 1, 0, 1, 0, 20, 5, 'x', 'y', :u) RETURNING id"
            ),
            {"s": submission, "e": event, "u": user},
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO submission_approval_sample_record (sample_id, record_type, record_id, record_ref, reason, "
                "checked_by, checked_at) VALUES (:p, 'species', 1, 'sp_x', 'full_review', :u, now())"
            ),
            {"p": sample, "u": user},
        )
    for table in TABLES:
        for statement in (f"UPDATE {table} SET id = id", f"DELETE FROM {table}", f"TRUNCATE {table} CASCADE"):
            with pytest.raises(DBAPIError), engine.begin() as conn:
                conn.execute(text(statement))


def test_a_sample_whose_counts_disagree_is_refused(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        user = conn.execute(text("INSERT INTO app_user (username, role) VALUES ('u', 'curator') RETURNING id")).scalar_one()
        submission = conn.execute(
            text(
                "INSERT INTO submission (submission_kind, status, created_by, title) "
                "VALUES ('thermo', 'pending', :u, 't') RETURNING id"
            ),
            {"u": user},
        ).scalar_one()
        event = conn.execute(
            text(
                "INSERT INTO submission_audit_event (submission_id, event_kind, actor_kind) "
                "VALUES (:s, 'curator_approved', 'curator') RETURNING id"
            ),
            {"s": submission},
        ).scalar_one()
    with pytest.raises(DBAPIError), engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO submission_approval_sample (submission_id, audit_event_id, rule, reviewable_count, "
                "flagged_count, unflagged_count, sample_size, full_review_below, sample_floor, seed_basis, order_rule, "
                "approved_by) VALUES (:s, :e, 'full_review', 5, 0, 1, 0, 20, 5, 'x', 'y', :u)"
            ),
            {"s": submission, "e": event, "u": user},
        )


def test_the_revision_dates_an_existing_gap_from_its_last_derivation(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO record_review (record_type, record_id, evidence_basis, evidence_gaps, basis_checked_at) "
                "VALUES ('thermo', 1, 'none', ARRAY['thermo_target_not_stated'], '2026-03-04 05:06:07'), "
                "('thermo', 2, 'none', ARRAY[]::text[], '2026-03-04 05:06:07'), ('species', 3, NULL, NULL, NULL)"
            )
        )

    _alembic("upgrade", REVISION, env)

    with engine.connect() as conn:
        dated = dict(conn.execute(text("SELECT record_id, gaps_changed_at FROM record_review")).all())
    assert str(dated[1]) == "2026-03-04 05:06:07"
    assert dated[2] is None and dated[3] is None
    _alembic("downgrade", PREVIOUS, env)
    with engine.connect() as conn:
        assert not conn.execute(
            text("SELECT 1 FROM information_schema.columns WHERE table_name = 'record_review' AND column_name = 'gaps_changed_at'")
        ).all()


def test_a_full_review_sample_that_states_a_sample_size_is_refused(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        user = conn.execute(text("INSERT INTO app_user (username, role) VALUES ('u', 'curator') RETURNING id")).scalar_one()
        submission = conn.execute(
            text(
                "INSERT INTO submission (submission_kind, status, created_by, title) "
                "VALUES ('thermo', 'pending', :u, 't') RETURNING id"
            ),
            {"u": user},
        ).scalar_one()
        events = [
            conn.execute(
                text(
                    "INSERT INTO submission_audit_event (submission_id, event_kind, actor_kind) "
                    "VALUES (:s, 'curator_approved', 'curator') RETURNING id"
                ),
                {"s": submission},
            ).scalar_one()
            for _ in range(2)
        ]
    insert = (
        "INSERT INTO submission_approval_sample (submission_id, audit_event_id, rule, reviewable_count, "
        "flagged_count, unflagged_count, sample_size, full_review_below, sample_floor, seed_basis, order_rule, "
        "approved_by) VALUES (:s, :e, 'full_review', 5, 0, 5, :n, 20, 5, 'x', 'y', :u)"
    )
    with pytest.raises(DBAPIError, match="full_review_draws_no_sample"), engine.begin() as conn:
        conn.execute(text(insert), {"s": submission, "e": events[0], "u": user, "n": 5})
    with engine.begin() as conn:
        conn.execute(text(insert), {"s": submission, "e": events[1], "u": user, "n": 0})


def test_downgrade_stops_while_a_checked_event_exists(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        review = conn.execute(
            text("INSERT INTO record_review (record_type, record_id) VALUES ('species', 1) RETURNING id")
        ).scalar_one()
        conn.execute(
            text("INSERT INTO record_review_event (record_review_id, event_kind) VALUES (:r, 'checked')"), {"r": review}
        )

    with pytest.raises(subprocess.CalledProcessError) as stopped:
        _alembic("downgrade", PREVIOUS, env)

    assert "1 record_review_event row(s) of kind 'checked' exist" in (stopped.value.stderr or "") + (
        stopped.value.stdout or ""
    )
    assert _tables(engine) == set(TABLES)
