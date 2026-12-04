"""The columns the identity-in-use lookup filters are indexed, in the model and in the migrated database."""

from __future__ import annotations

import subprocess
import time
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


def _invalid(engine) -> set[str]:
    with engine.connect() as conn:
        return set(
            conn.execute(
                text(
                    "SELECT c.relname FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                    "WHERE c.relname = ANY(:names) AND NOT i.indisvalid"
                ),
                {"names": sorted(NAMES)},
            ).scalars()
        )


def test_one_run_from_an_empty_database_passes_the_revision_in_one_command(scratch_db):
    """The revision commits on its own inside a run that applies every earlier revision in one transaction."""
    engine, env = scratch_db

    _run("upgrade", REVISION, env)

    assert _present(engine) == NAMES
    assert _invalid(engine) == set()
    with engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == REVISION


def test_a_rerun_rebuilds_an_index_an_earlier_failed_build_left_invalid(scratch_db):
    engine, env = scratch_db
    _run("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        conn.execute(text("CREATE INDEX ix_thermo_species_entry_id ON thermo (species_entry_id)"))
        conn.execute(text("CREATE INDEX ix_statmech_species_entry_id ON statmech (species_entry_id)"))
        conn.execute(
            text("UPDATE pg_index SET indisvalid = false WHERE indexrelid = 'ix_thermo_species_entry_id'::regclass")
        )
    assert _invalid(engine) == {"ix_thermo_species_entry_id"}

    _run("upgrade", REVISION, env)

    assert _present(engine) == NAMES
    assert _invalid(engine) == set()


def test_a_rerun_over_indexes_that_all_exist_is_a_no_op(scratch_db):
    engine, env = scratch_db
    _run("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        for table, column in INDEXED:
            conn.execute(text(f"CREATE INDEX ix_{table}_{column} ON {table} ({column})"))

    _run("upgrade", REVISION, env)

    assert _present(engine) == NAMES


def _building(engine, marker: str) -> bool:
    with engine.connect() as conn:
        return bool(
            conn.execute(
                text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid() AND query ILIKE :m"),
                {"m": f"%{marker}%"},
            ).scalar_one()
        )


@pytest.mark.parametrize("direction", ["upgrade", "downgrade"])
def test_the_migration_does_not_hold_a_lock_that_blocks_writers(scratch_db, direction):
    """A writer is in progress on every table. The migration has to wait for it, and while it waits a second writer is
    not queued behind the migration, which a plain index build or drop would do."""
    engine, env = scratch_db
    _run("upgrade", PREVIOUS if direction == "upgrade" else REVISION, env)
    holder = engine.connect()
    second = engine.connect()
    for table, _ in INDEXED:
        holder.execute(text(f"LOCK TABLE {table} IN ROW EXCLUSIVE MODE"))
    target = REVISION if direction == "upgrade" else PREVIOUS
    migration = subprocess.Popen(
        ["conda", "run", "-n", "tckdb_env", "alembic", direction, target],
        cwd=REPO_BACKEND,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        marker = "CREATE INDEX" if direction == "upgrade" else "DROP INDEX"
        deadline = time.monotonic() + 90
        while not _building(engine, marker):
            assert migration.poll() is None, "the migration ended before it reached the index statement"
            assert time.monotonic() < deadline, "the migration never reached the index statement"
            time.sleep(0.2)
        second.execute(text("SET LOCAL lock_timeout = '2s'"))
        for table, _ in INDEXED:
            second.execute(text(f"LOCK TABLE {table} IN ROW EXCLUSIVE MODE"))
        second.rollback()
    finally:
        holder.rollback()
        holder.close()
        second.close()
        out, err = migration.communicate(timeout=180)
    assert migration.returncode == 0, err
    assert _present(engine) == (NAMES if direction == "upgrade" else set())
