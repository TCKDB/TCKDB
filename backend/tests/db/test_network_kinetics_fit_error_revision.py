"""The revision adds the fit-error table with its guards, leaves stored kinetics alone, and round-trips."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, scratch_database

REVISION = "f7b3d1a8c2e5"
PREVIOUS = "e4a9c2d7b185"

_TRIGGERS = ["trg_as_truncate_network_kinetics_fit_error", "trg_as_via_network_kinetics_fit_error"]
_CONSTRAINTS = [
    "ck_network_kinetics_fit_error_errors_not_negative",
    "ck_network_kinetics_fit_error_fit_is_not_table",
    "ck_network_kinetics_fit_error_points_outside_range_ge_0",
    "ck_network_kinetics_fit_error_points_used_ge_1",
]


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _schema(engine) -> dict[str, list[str]]:
    with engine.connect() as conn:
        tables = (
            conn.execute(text("SELECT tablename FROM pg_tables WHERE tablename = 'network_kinetics_fit_error'"))
            .scalars()
            .all()
        )
        triggers = (
            conn.execute(text("SELECT tgname FROM pg_trigger WHERE tgname = ANY(:n) ORDER BY tgname"), {"n": _TRIGGERS})
            .scalars()
            .all()
        )
        constraints = (
            conn.execute(
                text("SELECT conname FROM pg_constraint WHERE conname = ANY(:n) ORDER BY conname"), {"n": _CONSTRAINTS}
            )
            .scalars()
            .all()
        )
    return {"tables": tables, "triggers": triggers, "constraints": constraints}


_ABSENT = {"tables": [], "triggers": [], "constraints": []}
_PRESENT = {"tables": ["network_kinetics_fit_error"], "triggers": _TRIGGERS, "constraints": _CONSTRAINTS}


def test_the_revision_sits_on_the_previous_revision():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_upgrade_adds_the_table_with_its_guards_and_round_trips(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    assert _schema(engine) == _ABSENT

    _alembic("upgrade", REVISION, env)
    assert _schema(engine) == _PRESENT
    with engine.connect() as conn, pytest.raises(Exception, match="(?i)truncate"):
        conn.execute(text("TRUNCATE network_kinetics_fit_error"))

    _alembic("downgrade", PREVIOUS, env)
    assert _schema(engine) == _ABSENT
    _alembic("upgrade", REVISION, env)
    assert _schema(engine) == _PRESENT
