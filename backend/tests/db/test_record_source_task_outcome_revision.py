"""The task-outcome revision adds ``outcome`` and the direct-source columns; resolved rows read ``affected``, every row names its root as its direct source."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, scratch_database

REVISION = "b7d3f1a9c5e2"
PREVIOUS = "9a4e6c2b8d13"


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _columns(engine) -> set[str]:
    with engine.connect() as conn:
        return set(
            conn.execute(
                text("SELECT column_name FROM information_schema.columns WHERE table_name = 'record_source_task'")
            ).scalars()
        )


def _seed(engine) -> None:
    with engine.begin() as conn:
        user = conn.execute(text("INSERT INTO app_user (username, role) VALUES ('u', 'curator') RETURNING id")).scalar_one()
        conn.execute(
            text(
                "INSERT INTO record_source_task (public_ref, record_type, record_id, source_type, source_id, source_status, "
                "state, resolved_at, resolved_by) VALUES "
                "('rstk_a', 'thermo', 1, 'calculation', 2, 'rejected', 'open', NULL, NULL), "
                "('rstk_b', 'thermo', 3, 'calculation', 2, 'rejected', 'resolved', now(), :u)"
            ),
            {"u": user},
        )


def test_the_revision_sits_on_the_previous_head():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_upgrade_backfills_and_downgrade_removes_the_columns(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    _seed(engine)
    assert {"outcome", "via_type", "via_id"}.isdisjoint(_columns(engine))

    _alembic("upgrade", REVISION, env)

    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT public_ref, outcome::text, via_type::text, via_id FROM record_source_task ORDER BY public_ref")
        ).all()
    assert rows == [("rstk_a", None, "calculation", 2), ("rstk_b", "affected", "calculation", 2)]

    _alembic("downgrade", PREVIOUS, env)
    assert {"outcome", "via_type", "via_id"}.isdisjoint(_columns(engine))
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM pg_type WHERE typname = 'record_source_task_outcome'")).scalar_one() == 0

    _alembic("upgrade", REVISION, env)
    assert {"outcome", "via_type", "via_id"} <= _columns(engine)


def test_an_outcome_is_required_exactly_when_resolved(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        user = conn.execute(text("INSERT INTO app_user (username, role) VALUES ('u', 'curator') RETURNING id")).scalar_one()
    insert = (
        "INSERT INTO record_source_task (public_ref, record_type, record_id, source_type, source_id, source_status, "
        "via_type, via_id, state, resolved_at, resolved_by, outcome) VALUES "
        "('rstk_x', 'thermo', 1, 'calculation', 2, 'rejected', 'calculation', 2, :state, {at}, {by}, {outcome})"
    )
    for state, at, by, outcome in (("resolved", "now()", ":u", "NULL"), ("open", "NULL", "NULL", "'stands'")):
        with pytest.raises(Exception, match="outcome_matches_state"):
            with engine.begin() as conn:
                conn.execute(text(insert.format(at=at, by=by, outcome=outcome)), {"state": state, "u": user})
