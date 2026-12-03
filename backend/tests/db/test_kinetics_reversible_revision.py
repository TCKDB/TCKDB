"""The revision adds ``kinetics.reversible``, leaves every stored record NULL, and round-trips."""

from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import text

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, _species, scratch_database

REVISION = "f6b2d8e4a1c7"
PREVIOUS = "a9d4e6b2c8f1"

#: ``(reaction reversible, record direction)``: every shape of row. The upgrade writes none of them.
SHAPES: dict[tuple[bool, str | None], None] = {
    (reversible, direction): None for reversible in (True, False) for direction in ("forward", "reverse", "net", None)
}


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _entry(conn, species: int, reversible: bool) -> int:
    reaction = conn.scalar(
        text("INSERT INTO chem_reaction (reversible, stoichiometry_hash) VALUES (:rev, :h) RETURNING id"),
        {"rev": reversible, "h": hashlib.sha256(f"reversible-{reversible}".encode()).hexdigest()},
    )
    for role in ("reactant", "product"):
        conn.execute(
            text(
                "INSERT INTO reaction_participant (reaction_id, species_id, role, stoichiometry) "
                "VALUES (:r, :s, CAST(:role AS reaction_role), 1)"
            ),
            {"r": reaction, "s": species, "role": role},
        )
    return conn.scalar(text("INSERT INTO reaction_entry (reaction_id) VALUES (:r) RETURNING id"), {"r": reaction})


def _kinetics(conn, entry: int, direction: str | None) -> int:
    return conn.scalar(
        text(
            "INSERT INTO kinetics (reaction_entry_id, scientific_origin, direction) "
            "VALUES (:e, CAST('computed' AS scientific_origin_kind), CAST(:d AS kinetics_direction)) RETURNING id"
        ),
        {"e": entry, "d": direction},
    )


def _accept(conn, kinetics_id: int) -> None:
    """Mark the record as once approved, so the accepted-science guard freezes it."""
    conn.execute(text("SET LOCAL session_replication_role = replica"))
    conn.execute(
        text(
            "INSERT INTO record_review (record_type, record_id, first_approved_at) "
            "VALUES (CAST('kinetics' AS submission_record_type), :i, now())"
        ),
        {"i": kinetics_id},
    )
    conn.execute(text("SET LOCAL session_replication_role = origin"))


def _seed(engine) -> dict[tuple[bool, str | None], int]:
    with engine.begin() as conn:
        species = _species(conn, "[H]", "YZCKVEUIGOORGS-UHFFFAOYSA-N", 2, identity_key=True)
        entries = {reversible: _entry(conn, species, reversible) for reversible in (True, False)}
        rows = {shape: _kinetics(conn, entries[shape[0]], shape[1]) for shape in SHAPES}
        for kinetics_id in rows.values():
            _accept(conn, kinetics_id)
    return rows


def _column(engine) -> int:
    with engine.connect() as conn:
        return conn.scalar(
            text(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'kinetics' AND column_name = 'reversible'"
            )
        )


def _values(engine, rows: dict[tuple[bool, str | None], int]) -> dict[tuple[bool, str | None], bool | None]:
    with engine.connect() as conn:
        stored = dict(conn.execute(text("SELECT id, reversible FROM kinetics")).all())
    return {shape: stored[kinetics_id] for shape, kinetics_id in rows.items()}


def test_the_revision_sits_on_the_previous_revision():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_upgrade_adds_the_column_changes_no_stored_record_and_round_trips(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    rows = _seed(engine)
    with engine.connect() as conn, pytest.raises(Exception, match="accepted"):
        conn.execute(text("UPDATE kinetics SET a = 1.0 WHERE id = :i"), {"i": rows[(True, "forward")]})

    assert _column(engine) == 0
    _alembic("upgrade", REVISION, env)
    assert _column(engine) == 1
    assert _values(engine, rows) == SHAPES
    with engine.connect() as conn:
        declared = conn.execute(
            text("SELECT target_table, declared_columns, alembic_revision FROM accepted_science_repair")
        ).all()
        reaction_flags = conn.execute(text("SELECT reversible FROM chem_reaction ORDER BY reversible")).scalars().all()
    assert declared == []
    assert reaction_flags == [False, True]

    _alembic("downgrade", PREVIOUS, env)
    assert _column(engine) == 0
    _alembic("upgrade", REVISION, env)
    assert _values(engine, rows) == SHAPES
