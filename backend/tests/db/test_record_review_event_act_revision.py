"""The revision adds ``record_review_event.submission_audit_event_id``: nullable, a foreign key, indexed, and no row changes."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, _entry, _species, scratch_database

REVISION = "c3d9a5e1f7b4"
PREVIOUS = "b8e4a2c6d1f7"
FK = "fk_record_review_event_submission_audit_event_id"
INDEX = "ix_record_review_event_submission_audit_event_id"


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _column(engine):
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT is_nullable, data_type FROM information_schema.columns "
                "WHERE table_name = 'record_review_event' AND column_name = 'submission_audit_event_id'"
            )
        ).first()


def _foreign_key(engine):
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT confrelid::regclass::text, confdeltype::text, condeferrable, condeferred "
                "FROM pg_constraint WHERE conname = :n"
            ),
            {"n": FK},
        ).first()


def _index(engine) -> int:
    with engine.connect() as conn:
        return conn.scalar(text("SELECT count(*) FROM pg_indexes WHERE indexname = :n"), {"n": INDEX})


def test_the_revision_sits_on_the_previous_head() -> None:
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_the_column_is_nullable_and_references_the_audit_event(scratch_db) -> None:
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)

    assert tuple(_column(engine)) == ("YES", "bigint")
    assert tuple(_foreign_key(engine)) == ("submission_audit_event", "a", True, False)
    assert _index(engine) == 1


def test_upgrade_downgrade_upgrade(scratch_db) -> None:
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    assert _column(engine) is None
    with engine.begin() as conn:
        species = _species(conn, "CO", "OKKJLVBELUTLKV-UHFFFAOYSA-N", 1, identity_key=True)
        entry = _entry(conn, species, "CO")
        review = conn.scalar(
            text(
                "INSERT INTO record_review (record_type, record_id, status) "
                "VALUES ('species_entry', :i, 'not_reviewed') RETURNING id"
            ),
            {"i": entry},
        )
        conn.execute(
            text(
                "INSERT INTO record_review_event (record_review_id, event_kind, to_status) "
                "VALUES (:r, 'created', 'not_reviewed')"
            ),
            {"r": review},
        )

    _alembic("upgrade", REVISION, env)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT submission_audit_event_id FROM record_review_event")) is None
        assert conn.scalar(text("SELECT count(*) FROM record_review_event")) == 1
    assert _column(engine) is not None

    _alembic("downgrade", PREVIOUS, env)
    assert _column(engine) is None
    assert _foreign_key(engine) is None
    assert _index(engine) == 0
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM record_review_event")) == 1

    _alembic("upgrade", REVISION, env)
    assert tuple(_column(engine)) == ("YES", "bigint")
    assert _foreign_key(engine) is not None
    assert _index(engine) == 1
