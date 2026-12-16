"""The revision adds the output-log statement to a calculation: stored rows read as not stated, and it round-trips."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, _entry, _species, scratch_database

REVISION = "a1919d31158d"
PREVIOUS = "153b3e08e506"


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _calculation(conn) -> int:
    species = _species(conn, "CO", "OKKJLVBELUTLKV-UHFFFAOYSA-N", 1, identity_key=True)
    entry = _entry(conn, species, "CO")
    return conn.scalar(
        text("INSERT INTO calculation (type, species_entry_id) VALUES (CAST('opt' AS calc_type), :e) RETURNING id"),
        {"e": entry},
    )


def _column(engine) -> tuple[str, str] | None:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT is_nullable, udt_name FROM information_schema.columns "
                "WHERE table_name = 'calculation' AND column_name = 'output_log_absence'"
            )
        ).one_or_none()
    return None if row is None else (row[0], row[1])


def _type_values(engine) -> list[str]:
    with engine.connect() as conn:
        return list(
            conn.scalars(
                text(
                    "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
                    "WHERE t.typname = 'output_log_absence' ORDER BY e.enumsortorder"
                )
            )
        )


def test_the_revision_sits_on_the_previous_revision():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_upgrade_reads_every_stored_calculation_as_not_stated_and_downgrade_removes_the_column_and_type(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    assert _column(engine) is None and _type_values(engine) == []
    with engine.begin() as conn:
        calculation = _calculation(conn)

    _alembic("upgrade", REVISION, env)

    assert _column(engine) == ("YES", "output_log_absence")
    assert _type_values(engine) == ["not_produced"]
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT output_log_absence FROM calculation WHERE id = :c"), {"c": calculation}) is None

    _alembic("downgrade", PREVIOUS, env)

    assert _column(engine) is None and _type_values(engine) == []
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM calculation WHERE id = :c"), {"c": calculation}) == 1


def test_a_value_outside_the_vocabulary_is_refused(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        calculation = _calculation(conn)
    with pytest.raises(DBAPIError):
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE calculation SET output_log_absence = CAST('withheld' AS output_log_absence) WHERE id = :c"),
                {"c": calculation},
            )
