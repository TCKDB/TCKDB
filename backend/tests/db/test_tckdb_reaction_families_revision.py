"""``d8f2b6c1a9e4`` seeds the three families TCKDB defines and records their data digest, and drops them only unused."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, scratch_database

REVISION = "d8f2b6c1a9e4"
PREVIOUS = "c4e8a2d6f9b1"
ADDED = {"TCKDB_1,1_H2_elimination", "TCKDB_1,2_H2_elimination", "TCKDB_1,2_H_shift"}
ONE = "TCKDB_1,2_H2_elimination"


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        engine, env = value
        _alembic("upgrade", PREVIOUS, env)
        yield value


def _names(engine) -> set[str]:
    with engine.connect() as conn:
        return set(conn.scalars(text("SELECT name FROM reaction_family")))


def _has_column(engine) -> bool:
    with engine.connect() as conn:
        return bool(
            conn.scalar(
                text(
                    "SELECT count(*) FROM information_schema.columns WHERE table_name = "
                    "'reaction_entry_family_derivation' AND column_name = 'tckdb_family_data_digest'"
                )
            )
        )


def _reaction_entry(conn, family: str | None = None) -> int:
    reaction = conn.scalar(text("INSERT INTO chem_reaction (stoichiometry_hash) VALUES (repeat('a', 64)) RETURNING id"))
    return conn.scalar(
        text(
            "INSERT INTO reaction_entry (reaction_id, reaction_family_id) VALUES "
            "(:r, (SELECT id FROM reaction_family WHERE name = :n)) RETURNING id"
        ),
        {"r": reaction, "n": family},
    )


def test_the_revision_sits_on_the_previous_revision():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_upgrade_adds_the_three_names_and_the_column_and_keeps_a_row_already_there(scratch_db):
    engine, env = scratch_db
    before = _names(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO reaction_family (name) VALUES (:n)"), {"n": ONE})
        kept = conn.scalar(text("SELECT id FROM reaction_family WHERE name = :n"), {"n": ONE})
    _alembic("upgrade", REVISION, env)
    assert _names(engine) == before | ADDED
    assert _has_column(engine)
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT id FROM reaction_family WHERE name = :n"), {"n": ONE}) == kept


def test_downgrade_removes_the_three_names_and_the_column(scratch_db):
    engine, env = scratch_db
    before = _names(engine)
    _alembic("upgrade", REVISION, env)
    _alembic("downgrade", PREVIOUS, env)
    assert _names(engine) == before
    assert not _has_column(engine)


@pytest.mark.parametrize("use", ["declared", "derived"])
def test_downgrade_refuses_and_changes_nothing_while_a_name_is_used(scratch_db, use):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        entry = _reaction_entry(conn, ONE if use == "declared" else None)
        if use == "derived":
            conn.execute(
                text(
                    "INSERT INTO reaction_entry_derived_family (reaction_entry_id, reaction_family_id, route, "
                    "direction) VALUES (:e, (SELECT id FROM reaction_family WHERE name = :n), 'product_match', "
                    "'as_written')"
                ),
                {"e": entry, "n": ONE},
            )
    done = _alembic("downgrade", PREVIOUS, env, check=False)
    assert done.returncode != 0
    assert "Nothing was changed" in done.stderr
    assert ADDED <= _names(engine)
    assert _has_column(engine)
