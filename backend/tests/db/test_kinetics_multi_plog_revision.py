"""The revision adds ``multi_plog``, ``kinetics_plog.term_index`` and the wider entry key; stored rows stay term 0."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, scratch_database

REVISION = "b9e2c5a7d314"
PREVIOUS = "e7a3c9b1d548"
CONSTRAINT = "uq_kinetics_plog_entry"


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _entry(conn) -> int:
    reaction = conn.scalar(
        text("INSERT INTO chem_reaction (stoichiometry_hash, public_ref) VALUES (:h, :r) RETURNING id"),
        {"h": uuid4().hex * 2, "r": "rxn_" + uuid4().hex[:26]},
    )
    return conn.scalar(
        text("INSERT INTO reaction_entry (reaction_id, public_ref) VALUES (:r, :p) RETURNING id"),
        {"r": reaction, "p": "rxe_" + uuid4().hex[:26]},
    )


def _kinetics(conn, entry: int, kind: str) -> int:
    return conn.scalar(
        text(
            "INSERT INTO kinetics (public_ref, reaction_entry_id, scientific_origin, model_kind) "
            "VALUES (:p, :e, CAST('computed' AS scientific_origin_kind), CAST(:k AS kinetics_model_kind)) RETURNING id"
        ),
        {"p": "kin_" + uuid4().hex[:26], "e": entry, "k": kind},
    )


def _accept(conn, kinetics_id: int) -> None:
    """Mark the record as once approved, so the accepted-science guard freezes it and its entries."""
    conn.execute(
        text(
            "INSERT INTO record_review "
            "(record_type, record_id, status, evidence_basis, evidence_gaps, first_approved_at) "
            "VALUES (CAST('kinetics' AS submission_record_type), :i, 'not_reviewed', 'calculations_with_outputs', "
            "'{}'::text[], now())"
        ),
        {"i": kinetics_id},
    )


def _plog(conn, kinetics_id: int, index: int, pressure: float, *, term: int | None = None) -> None:
    columns, values = ("term_index, ", ":t, ") if term is not None else ("", "")
    conn.execute(
        text(
            f"INSERT INTO kinetics_plog (kinetics_id, {columns}entry_index, pressure_bar, a) "
            f"VALUES (:k, {values}:i, :p, 1.0e10)"
        ),
        {"k": kinetics_id, "t": term, "i": index, "p": pressure},
    )


def _seed(engine) -> tuple[int, int]:
    """An approved PLOG record of two entries, and the reaction entry a second record can join."""
    with engine.begin() as conn:
        entry = _entry(conn)
        plain = _kinetics(conn, entry, "plog")
        _plog(conn, plain, 1, 1.0)
        _plog(conn, plain, 2, 10.0)
        _accept(conn, plain)
    return plain, entry


def _stored(engine) -> list[tuple]:
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT kinetics_id, entry_index, pressure_bar, a FROM kinetics_plog ORDER BY id")
        ).all()


def _column(engine) -> tuple | None:
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT is_nullable, data_type, column_default FROM information_schema.columns "
                "WHERE table_name = 'kinetics_plog' AND column_name = 'term_index'"
            )
        ).one_or_none()


def _unique_columns(engine) -> list[str]:
    with engine.connect() as conn:
        return list(
            conn.scalars(
                text(
                    "SELECT a.attname FROM pg_constraint c JOIN pg_attribute a "
                    "ON a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey) "
                    "WHERE c.conname = :n ORDER BY array_position(c.conkey, a.attnum)"
                ),
                {"n": CONSTRAINT},
            )
        )


def _kinds(engine) -> list[str]:
    with engine.connect() as conn:
        return list(
            conn.scalars(
                text(
                    "SELECT enumlabel FROM pg_enum WHERE enumtypid = 'kinetics_model_kind'::regtype "
                    "ORDER BY enumsortorder"
                )
            )
        )


def _default(engine) -> str:
    with engine.connect() as conn:
        return conn.scalar(
            text(
                "SELECT column_default FROM information_schema.columns "
                "WHERE table_name = 'kinetics' AND column_name = 'model_kind'"
            )
        )


def test_the_revision_sits_on_the_previous_revision():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_upgrade_keeps_stored_entries_as_term_zero_and_widens_the_key(scratch_db):
    """Kills: a column without a default (the upgrade fails on stored rows), or a key still on two columns."""
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    plain, entry = _seed(engine)
    before = _stored(engine)
    assert _column(engine) is None and _unique_columns(engine) == ["kinetics_id", "entry_index"]
    assert "multi_plog" not in _kinds(engine)

    _alembic("upgrade", REVISION, env)
    assert _column(engine) == ("NO", "integer", "0")
    assert _unique_columns(engine) == ["kinetics_id", "term_index", "entry_index"]
    assert _kinds(engine)[-2:] == ["multi_arrhenius", "multi_plog"]
    assert _stored(engine) == before
    with engine.connect() as conn:
        assert set(conn.scalars(text("SELECT term_index FROM kinetics_plog"))) == {0}

    with engine.begin() as conn:
        multi = _kinetics(conn, entry, "multi_plog")
        _plog(conn, multi, 1, 1.0, term=1)
        _plog(conn, multi, 1, 0.1, term=2)
    with pytest.raises(IntegrityError, match=CONSTRAINT), engine.begin() as conn:
        _plog(conn, multi, 1, 5.0, term=1)
    with pytest.raises(IntegrityError, match="term_index"), engine.begin() as conn:
        _plog(conn, multi, 3, 5.0, term=-1)


def test_downgrade_refuses_while_a_multi_plog_record_exists_and_otherwise_restores_the_schema(scratch_db):
    """Kills: a downgrade that deletes the records, or that leaves the enum value or the wide key behind."""
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    plain, entry = _seed(engine)
    before = _stored(engine)
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        multi = _kinetics(conn, entry, "multi_plog")
        _plog(conn, multi, 1, 1.0, term=1)
        _plog(conn, multi, 1, 0.1, term=2)

    refused = _alembic("downgrade", PREVIOUS, env, check=False)
    assert refused.returncode != 0 and "multi_plog" in refused.stderr
    assert _column(engine) is not None and "multi_plog" in _kinds(engine)

    with engine.begin() as conn:
        conn.execute(text("DELETE FROM kinetics_plog WHERE kinetics_id = :k"), {"k": multi})
        conn.execute(text("DELETE FROM kinetics WHERE id = :k"), {"k": multi})
    _alembic("downgrade", PREVIOUS, env)
    assert _column(engine) is None
    assert _unique_columns(engine) == ["kinetics_id", "entry_index"]
    assert "multi_plog" not in _kinds(engine)
    assert "modified_arrhenius" in _default(engine)
    assert _stored(engine) == before

    _alembic("upgrade", REVISION, env)
    assert _stored(engine) == before and _column(engine) is not None


def test_downgrade_refuses_a_plog_row_in_a_later_term(scratch_db):
    """Kills: a downgrade that drops term_index while a row depends on it, collapsing two terms into one."""
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        kinetics = _kinetics(conn, _entry(conn), "plog")
        _plog(conn, kinetics, 1, 1.0, term=1)
    refused = _alembic("downgrade", PREVIOUS, env, check=False)
    assert refused.returncode != 0 and "term_index" in refused.stderr
