"""The columns the identity-in-use lookup filters are indexed, in the model and in the migrated database."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

import app.db.models  # noqa: F401  (populates Base.metadata)
from app.db.base import Base
from tests.db._migration_chain import script_directory

REPO_BACKEND = Path(__file__).resolve().parents[2]
REVISION = "f1a7c3e9b5d4"
PREVIOUS = "c9f3b7a1e5d2"

INDEXED = (
    ("thermo", "species_entry_id"),
    ("statmech", "species_entry_id"),
    ("transport", "species_entry_id"),
    ("kinetics", "reaction_entry_id"),
    ("reaction_entry_structure_participant", "species_entry_id"),
)
NAMES = {f"ix_{table}_{column}" for table, column in INDEXED}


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

    db_name = scratch_database_name("identity_in_use_indexes")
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


def _present(engine) -> set[str]:
    with engine.connect() as conn:
        return set(
            conn.execute(
                text("SELECT indexname FROM pg_indexes WHERE schemaname = 'public' AND indexname = ANY(:names)"),
                {"names": sorted(NAMES)},
            ).scalars()
        )


def test_the_revision_sits_on_the_previous_revision():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_upgrade_creates_the_indexes_and_downgrade_drops_them(scratch_db):
    engine, env = scratch_db

    _run("upgrade", PREVIOUS, env)
    assert _present(engine) == set()

    _run("upgrade", REVISION, env)
    assert _present(engine) == NAMES

    _run("downgrade", PREVIOUS, env)
    assert _present(engine) == set()

    _run("upgrade", REVISION, env)
    assert _present(engine) == NAMES


@pytest.mark.parametrize(("table", "column"), INDEXED)
def test_the_model_declares_the_index(table, column):
    indexes = Base.metadata.tables[table].indexes
    assert [(index.name, [c.name for c in index.columns]) for index in indexes if index.name == f"ix_{table}_{column}"] == [
        (f"ix_{table}_{column}", [column])
    ]


@pytest.mark.parametrize(("table", "column"), INDEXED)
def test_the_lookup_filter_on_the_column_reads_its_index(db_conn, table, column):
    """With sequential scans disabled the planner can only use an index, so a missing one shows as a Seq Scan."""
    db_conn.execute(text("SET LOCAL enable_seqscan = off"))
    plan = "\n".join(
        db_conn.execute(text(f"EXPLAIN SELECT {column} FROM {table} WHERE {column} IN (1, 2, 3)")).scalars()
    )
    assert f"ix_{table}_{column}" in plan, plan
