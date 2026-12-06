"""The revision drops the enthalpy-reference guard on ``thermo`` and changes no data.

Each world is built with SQL on a scratch database at the previous revision, then migrated.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, _entry, _species, scratch_database

REVISION = "88017c6f1bfb"
PREVIOUS = "d7a1c5e9b3f4"

_INSERT = (
    "INSERT INTO thermo (species_entry_id, scientific_origin, h298_kj_mol, enthalpy_reference_kind) "
    "VALUES (:e, CAST('computed' AS scientific_origin_kind), :h, CAST(:r AS enthalpy_reference_kind)) RETURNING id"
)


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _entry_id(engine) -> int:
    with engine.begin() as conn:
        species = _species(conn, "CO", "OKKJLVBELUTLKV-UHFFFAOYSA-N", 1, identity_key=True)
        return _entry(conn, species, "CO")


def _guard_objects(engine) -> tuple[int, int]:
    with engine.connect() as conn:
        return (
            conn.scalar(text("SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_guard_thermo_enthalpy_reference'")),
            conn.scalar(text("SELECT count(*) FROM pg_proc WHERE proname = 'tckdb_guard_thermo_enthalpy_reference'")),
        )


def _insert(engine, entry: int, *, h298: float | None, reference: str | None = None) -> int:
    with engine.begin() as conn:
        return conn.scalar(text(_INSERT), {"e": entry, "h": h298, "r": reference})


def test_the_revision_follows_the_previous_head() -> None:
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS
    assert script_directory().get_current_head() == REVISION


def test_an_enthalpy_with_no_reference_is_refused_before_the_revision_and_stored_after_it(scratch_db) -> None:
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    entry = _entry_id(engine)
    assert _guard_objects(engine) == (1, 1)
    with pytest.raises(DBAPIError, match="requires enthalpy_reference_kind"):
        _insert(engine, entry, h298=-74.5)

    _alembic("upgrade", REVISION, env)

    assert _guard_objects(engine) == (0, 0)
    thermo = _insert(engine, entry, h298=-74.5)
    with engine.connect() as conn:
        assert tuple(
            conn.execute(
                text("SELECT h298_kj_mol, enthalpy_reference_kind FROM thermo WHERE id = :i"), {"i": thermo}
            ).one()
        ) == (-74.5, None)


def test_no_row_changes(scratch_db) -> None:
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    entry = _entry_id(engine)
    declared = _insert(engine, entry, h298=-74.5, reference="formation_298k")
    entropy_only = _insert(engine, entry, h298=None)
    with engine.connect() as conn:
        before = conn.execute(text("SELECT * FROM thermo ORDER BY id")).all()

    _alembic("upgrade", REVISION, env)

    with engine.connect() as conn:
        assert conn.execute(text("SELECT * FROM thermo ORDER BY id")).all() == before
        assert [r.id for r in before] == [declared, entropy_only]


def test_the_revision_goes_down_and_up_again(scratch_db) -> None:
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    entry = _entry_id(engine)
    undeclared = _insert(engine, entry, h298=-74.5)

    _alembic("downgrade", PREVIOUS, env)

    assert _guard_objects(engine) == (1, 1)
    with pytest.raises(DBAPIError, match="requires enthalpy_reference_kind"):
        _insert(engine, entry, h298=-1.0)
    # A row stored while the guard was gone stays writable on every other column.
    with engine.begin() as conn:
        conn.execute(text("UPDATE thermo SET note = 'kept' WHERE id = :i"), {"i": undeclared})
    # The guard is back as it was: a declaration may still be added to an undeclared row.
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE thermo SET enthalpy_reference_kind = 'formation_298k' WHERE id = :i"), {"i": undeclared}
        )

    _alembic("upgrade", REVISION, env)

    assert _guard_objects(engine) == (0, 0)
