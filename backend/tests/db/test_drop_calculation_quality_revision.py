"""The revision drops ``calculation.quality`` and its enum, refuses while a non-``raw`` value is stored, and round-trips."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from tests.db._migration_chain import script_directory

REPO_BACKEND = Path(__file__).resolve().parents[2]
REVISION = "c1f5e9a3d7b2"
PREVIOUS = "b7e4d1a9c3f6"


def _alembic(direction: str, revision: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["conda", "run", "-n", "tckdb_env", "alembic", direction, revision],
        cwd=REPO_BACKEND,
        env=env,
        capture_output=True,
        text=True,
    )


def _run(direction: str, revision: str, env: dict[str, str]) -> None:
    done = _alembic(direction, revision, env)
    assert done.returncode == 0, done.stderr


@pytest.fixture
def scratch_db():
    from conftest import _database_url, _db_env, scratch_database_name

    db_name = scratch_database_name("drop_calculation_quality")
    admin = create_engine(_database_url("postgres"), isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    engine = create_engine(_database_url(db_name), pool_pre_ping=True)
    try:
        yield engine, _db_env(db_name)
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(
                text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :n"), {"n": db_name}
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
        admin.dispose()


def _state(engine) -> dict[str, object]:
    with engine.connect() as conn:
        column = conn.execute(
            text(
                "SELECT udt_name, is_nullable, column_default FROM information_schema.columns "
                "WHERE table_name = 'calculation' AND column_name = 'quality'"
            )
        ).one_or_none()
        labels = [
            label
            for (label,) in conn.execute(
                text(
                    "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
                    "WHERE t.typname = 'calc_quality' ORDER BY e.enumsortorder"
                )
            )
        ]
    return {"column": tuple(column) if column is not None else None, "labels": labels}


def _insert_calculation(engine, quality: str) -> None:
    """One calculation row at the previous revision, owned by a fresh species entry."""
    with engine.begin() as conn:
        conn.execute(text("SET session_replication_role = replica"))
        conn.execute(text("ALTER TABLE calculation DISABLE TRIGGER ALL"))
        conn.execute(
            text(
                "INSERT INTO calculation (type, quality, species_entry_id) "
                "VALUES ('sp', CAST(:quality AS calc_quality), 1)"
            ),
            {"quality": quality},
        )
        conn.execute(text("ALTER TABLE calculation ENABLE TRIGGER ALL"))


def test_the_revision_sits_on_the_previous_head_and_is_the_only_head():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS
    assert script_directory().get_heads() == [REVISION]


def test_upgrade_drops_the_column_and_the_enum_and_round_trips(scratch_db):
    engine, env = scratch_db

    _run("upgrade", PREVIOUS, env)
    before = _state(engine)
    assert before == {"column": ("calc_quality", "NO", "'raw'::calc_quality"), "labels": ["raw", "curated", "rejected"]}
    _insert_calculation(engine, "raw")

    _run("upgrade", REVISION, env)
    assert _state(engine) == {"column": None, "labels": []}

    _run("downgrade", PREVIOUS, env)
    assert _state(engine) == before
    with engine.connect() as conn:
        assert conn.execute(text("SELECT quality::text FROM calculation")).scalars().all() == ["raw"]

    _run("upgrade", REVISION, env)
    assert _state(engine) == {"column": None, "labels": []}


def test_upgrade_refuses_while_a_value_other_than_raw_is_stored(scratch_db):
    engine, env = scratch_db

    _run("upgrade", PREVIOUS, env)
    for quality in ("raw", "curated", "curated", "rejected"):
        _insert_calculation(engine, quality)

    refused = _alembic("upgrade", REVISION, env)
    assert refused.returncode != 0
    assert "curated: 2, rejected: 1" in refused.stderr
    assert _state(engine)["column"] is not None

    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE calculation DISABLE TRIGGER ALL"))
        conn.execute(text("UPDATE calculation SET quality = 'raw'"))
        conn.execute(text("ALTER TABLE calculation ENABLE TRIGGER ALL"))
    _run("upgrade", REVISION, env)
    assert _state(engine) == {"column": None, "labels": []}
