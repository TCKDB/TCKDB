"""The revision adds the two derived-family tables: shape, constraints, no data written, and a clean round trip."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, scratch_database

REVISION = "c4e8a2d6f9b1"
PREVIOUS = "a1919d31158d"
TABLES = ("reaction_entry_family_derivation", "reaction_entry_derived_family")
ENUMS = ("reaction_family_derivation_state", "derived_family_route", "derived_family_direction")


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _tables(engine) -> set[str]:
    with engine.connect() as conn:
        return set(
            conn.scalars(
                text("SELECT table_name FROM information_schema.tables WHERE table_name = ANY(:names)"),
                {"names": list(TABLES)},
            )
        )


def _enum_types(engine) -> set[str]:
    with engine.connect() as conn:
        return set(conn.scalars(text("SELECT typname FROM pg_type WHERE typname = ANY(:names)"), {"names": list(ENUMS)}))


def _reaction_entry(conn) -> int:
    reaction = conn.scalar(text("INSERT INTO chem_reaction (stoichiometry_hash) VALUES (repeat('a', 64)) RETURNING id"))
    return conn.scalar(text("INSERT INTO reaction_entry (reaction_id) VALUES (:r) RETURNING id"), {"r": reaction})


def test_the_revision_sits_on_the_previous_revision():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_upgrade_creates_both_tables_with_no_rows_and_downgrade_removes_them_and_the_enums(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    assert _tables(engine) == set() and _enum_types(engine) == set()

    _alembic("upgrade", REVISION, env)

    assert _tables(engine) == set(TABLES)
    assert _enum_types(engine) == set(ENUMS)
    with engine.connect() as conn:
        for table in TABLES:
            assert conn.scalar(text(f"SELECT count(*) FROM {table}")) == 0

    _alembic("downgrade", PREVIOUS, env)

    assert _tables(engine) == set() and _enum_types(engine) == set()
    _alembic("upgrade", REVISION, env)
    assert _tables(engine) == set(TABLES)


def _insert_match(conn, entry: int, route: str, ts: str, *, direction: str = "as_written") -> None:
    conn.execute(
        text(
            "INSERT INTO reaction_entry_derived_family "
            "(reaction_entry_id, reaction_family_id, route, direction, transition_state_entry_id) "
            "VALUES (:e, (SELECT id FROM reaction_family WHERE name = 'H_Abstraction'), "
            f"CAST(:route AS derived_family_route), CAST(:direction AS derived_family_direction), {ts})"
        ),
        {"e": entry, "route": route, "direction": direction},
    )


def test_a_transition_state_entry_is_named_exactly_when_the_route_is_an_atom_map(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        entry = _reaction_entry(conn)
    with pytest.raises(DBAPIError, match="ts_entry_iff_atom_map"):
        with engine.begin() as conn:
            _insert_match(conn, entry, "atom_map", "NULL")
    with pytest.raises(DBAPIError, match="ts_entry_iff_atom_map"):
        with engine.begin() as conn:
            _insert_match(conn, entry, "product_match", "1")


def test_a_product_match_of_one_family_and_direction_is_kept_once(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        entry = _reaction_entry(conn)
        _insert_match(conn, entry, "product_match", "NULL")
        _insert_match(conn, entry, "product_match", "NULL", direction="reverse")
    with pytest.raises(DBAPIError, match="uq_reaction_entry_derived_family_product_match"):
        with engine.begin() as conn:
            _insert_match(conn, entry, "product_match", "NULL")


def test_a_header_states_a_reason_exactly_when_the_structures_could_not_be_read(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        entry = _reaction_entry(conn)
    insert = (
        "INSERT INTO reaction_entry_family_derivation (reaction_entry_id, status, reason, method_version, "
        "family_data_release, family_data_commit, inputs_digest) "
        "VALUES (:e, CAST(:status AS reaction_family_derivation_state), :reason, 'm', 'r', 'c', repeat('0', 64))"
    )
    with pytest.raises(DBAPIError, match="reason_iff_not_derived"):
        with engine.begin() as conn:
            conn.execute(text(insert), {"e": entry, "status": "derived", "reason": "x"})
    with pytest.raises(DBAPIError, match="reason_iff_not_derived"):
        with engine.begin() as conn:
            conn.execute(text(insert), {"e": entry, "status": "structures_missing", "reason": None})
    with engine.begin() as conn:
        conn.execute(text(insert), {"e": entry, "status": "structures_missing", "reason": "participant_has_no_structure"})
        conn.execute(
            text("DELETE FROM reaction_entry WHERE id = :e"), {"e": entry}
        )
        assert conn.scalar(text("SELECT count(*) FROM reaction_entry_family_derivation")) == 0
