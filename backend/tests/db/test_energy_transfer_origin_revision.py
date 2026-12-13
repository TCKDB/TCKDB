"""The revision adds ``scientific_origin`` and ``literature_id`` to the energy-transfer table, leaves stored rows NULL, and round-trips."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, scratch_database
from tests.db.test_network_solve_computed_evidence_trigger import (
    _insert_energy_transfer,
    _insert_literature,
    _insert_solve,
    _new_network,
)

REVISION = "e7a3c9b1d548"
PREVIOUS = "e4a7c1d9b358"

_NEW_COLUMNS = ("scientific_origin", "literature_id")


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _seed_approved_solve(engine) -> int:
    """A reported solve with one energy-transfer row, once approved so the accepted-science guard freezes it."""
    with engine.begin() as conn:
        ids = _new_network(conn, "et")
        solve_id = _insert_solve(conn, ids["network_id"], "et", kind="reported", literature_id=_insert_literature(conn, "et"))
        _insert_energy_transfer(conn, solve_id, ids["well_id"], ids["collider_id"])
        conn.execute(
            text(
                "INSERT INTO record_review (record_type, record_id, status, evidence_basis, evidence_gaps, first_approved_at) "
                "VALUES (CAST('network_solve' AS submission_record_type), :i, 'not_reviewed', 'calculations_with_outputs', "
                "'{}'::text[], now())"
            ),
            {"i": solve_id},
        )
    return solve_id


def _columns(engine) -> dict[str, tuple[str, str]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT column_name, is_nullable, udt_name FROM information_schema.columns "
                "WHERE table_name = 'network_solve_energy_transfer' AND column_name = ANY(:names)"
            ),
            {"names": list(_NEW_COLUMNS)},
        ).all()
    return {name: (nullable, udt) for name, nullable, udt in rows}


def _stored(engine) -> list[tuple]:
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT model, alpha0_cm_inv, note FROM network_solve_energy_transfer ORDER BY id")
        ).all()


def _constraint_names(engine) -> set[str]:
    with engine.connect() as conn:
        foreign = conn.execute(
            text("SELECT conname FROM pg_constraint WHERE conrelid = 'network_solve_energy_transfer'::regclass AND contype = 'f'")
        ).scalars().all()
        indexes = conn.execute(
            text("SELECT indexname FROM pg_indexes WHERE tablename = 'network_solve_energy_transfer'")
        ).scalars().all()
    return set(foreign) | set(indexes)


def test_the_revision_sits_on_the_previous_revision():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_upgrade_adds_nullable_columns_leaves_stored_rows_null_and_round_trips(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    solve_id = _seed_approved_solve(engine)
    before = _stored(engine)
    with engine.connect() as conn, pytest.raises(Exception, match="accepted"):
        conn.execute(text("UPDATE network_solve_energy_transfer SET alpha0_cm_inv = 1.0 WHERE solve_id = :i"), {"i": solve_id})
    assert _columns(engine) == {}

    _alembic("upgrade", REVISION, env)
    assert _columns(engine) == {
        "scientific_origin": ("YES", "scientific_origin_kind"),
        "literature_id": ("YES", "int8"),
    }
    assert _stored(engine) == before
    with engine.connect() as conn:
        assert conn.execute(
            text("SELECT scientific_origin, literature_id FROM network_solve_energy_transfer WHERE solve_id = :i"),
            {"i": solve_id},
        ).one() == (None, None)

    _alembic("downgrade", PREVIOUS, env)
    assert _columns(engine) == {}
    assert _stored(engine) == before
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM pg_type WHERE typname = 'scientific_origin_kind'")) == 1
    _alembic("upgrade", REVISION, env)
    assert _stored(engine) == before


def test_the_foreign_key_and_index_carry_the_conventional_names(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    names = _constraint_names(engine)
    assert "fk_network_solve_energy_transfer_literature_id_literature" in names
    assert "ix_network_solve_energy_transfer_literature_id" in names
    _alembic("downgrade", PREVIOUS, env)
    names = _constraint_names(engine)
    assert "fk_network_solve_energy_transfer_literature_id_literature" not in names
    assert "ix_network_solve_energy_transfer_literature_id" not in names
