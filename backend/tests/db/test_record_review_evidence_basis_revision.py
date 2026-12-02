"""The revision adds the evidence basis type and two nullable ``record_review`` columns, leaves rows NULL, and round-trips."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, scratch_database

REVISION = "a9d4e6b2c8f1"
PREVIOUS = "e5a1c7d3b9f4"


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _schema(engine) -> dict[str, object]:
    with engine.connect() as conn:
        columns = conn.execute(
            text(
                "SELECT column_name, is_nullable, udt_name FROM information_schema.columns "
                "WHERE table_name = 'record_review' AND column_name IN ('evidence_basis', 'basis_checked_at') "
                "ORDER BY column_name"
            )
        ).all()
        labels = conn.execute(
            text(
                "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
                "WHERE t.typname = 'evidence_basis_kind' ORDER BY e.enumsortorder"
            )
        ).scalars().all()
    return {"columns": [tuple(row) for row in columns], "labels": labels}


_ABSENT = {"columns": [], "labels": []}
_PRESENT = {
    "columns": [("basis_checked_at", "YES", "timestamp"), ("evidence_basis", "YES", "evidence_basis_kind")],
    "labels": ["none", "partial_calculations", "calculations", "calculations_with_outputs"],
}


def test_the_revision_sits_on_the_previous_revision():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_upgrade_leaves_existing_rows_unstamped_and_round_trips(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO record_review (record_type, record_id) "
                "VALUES (CAST('thermo' AS submission_record_type), 1)"
            )
        )
    assert _schema(engine) == _ABSENT

    _alembic("upgrade", REVISION, env)
    assert _schema(engine) == _PRESENT
    with engine.begin() as conn:
        assert conn.execute(text("SELECT evidence_basis, basis_checked_at FROM record_review")).all() == [(None, None)]
        conn.execute(text("UPDATE record_review SET evidence_basis = 'calculations', basis_checked_at = now()"))
        assert conn.scalar(text("SELECT evidence_basis FROM record_review")) == "calculations"

    _alembic("downgrade", PREVIOUS, env)
    assert _schema(engine) == _ABSENT
    _alembic("upgrade", REVISION, env)
    assert _schema(engine) == _PRESENT
    with engine.connect() as conn:
        assert conn.execute(text("SELECT evidence_basis, basis_checked_at FROM record_review")).all() == [(None, None)]
