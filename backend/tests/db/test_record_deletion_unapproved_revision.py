"""The revision makes ``record_deletion.first_approved_at`` nullable, upgrades, and downgrades honestly."""

from __future__ import annotations

import os
import subprocess

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.db._migration_chain import current_head, script_directory
from tests.db._resonance_seed import REPO_BACKEND, _alembic, scratch_database

REVISION = "f4b9d2e6a1c8"
PREVIOUS = "c4a8e1f7d2b6"


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _nullable(engine) -> str:
    with engine.connect() as conn:
        return conn.scalar(
            text(
                "SELECT is_nullable FROM information_schema.columns "
                "WHERE table_name = 'record_deletion' AND column_name = 'first_approved_at'"
            )
        )


def _version(engine) -> str:
    with engine.connect() as conn:
        return conn.scalar(text("SELECT version_num FROM alembic_version"))


def _requires_gone_installed(engine) -> bool:
    with engine.connect() as conn:
        return bool(
            conn.scalar(text("SELECT count(*) FROM pg_trigger WHERE tgname = 'tckdb_record_deletion_requires_gone'"))
        )


def _audit(conn, network_id: int, ref: str, *, approved: bool) -> None:
    conn.execute(
        text(
            "INSERT INTO app_user (username, role) VALUES ('rd-admin', CAST('admin' AS app_user_role)) "
            "ON CONFLICT (username) DO NOTHING"
        )
    )
    conn.execute(
        text(
            "INSERT INTO record_deletion (record_type, record_id, record_public_ref, first_approved_at, reason, "
            "deleted_by, snapshot) VALUES ('network', :id, :ref, "
            + ("now()" if approved else "NULL")
            + ", 'test', (SELECT id FROM app_user WHERE username = 'rd-admin'), '{}'::jsonb)"
        ),
        {"id": network_id, "ref": ref},
    )


def _audit_and_remove(conn, network_id: int, ref: str) -> None:
    """A never-approved audit row, then the network it names: an audit row only commits once its record is gone."""
    _audit(conn, network_id, ref, approved=False)
    conn.execute(text("DELETE FROM network WHERE id = :id"), {"id": network_id})


def _network(conn) -> tuple[int, str]:
    row = conn.execute(text("INSERT INTO network (name) VALUES ('rd-net') RETURNING id, public_ref")).one()
    return row.id, row.public_ref


def test_the_revision_sits_on_the_previous_one_and_the_chain_has_one_head():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS
    assert len(script_directory().get_heads()) == 1


def test_upgrade_allows_a_null_approval_date_and_an_unapproved_audit_row(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    assert _nullable(engine) == "NO"
    with engine.begin() as conn:
        network_id, ref = _network(conn)
    with pytest.raises(DBAPIError), engine.begin() as conn:
        _audit(conn, network_id, ref, approved=False)

    _alembic("upgrade", REVISION, env)

    assert _nullable(engine) == "YES"
    assert _requires_gone_installed(engine)
    with engine.begin() as conn:
        _audit_and_remove(conn, network_id, ref)
        assert conn.scalar(text("SELECT first_approved_at FROM record_deletion")) is None
    _alembic("upgrade", "head", env)
    check = subprocess.run(
        ["conda", "run", "-n", "tckdb_env", "alembic", "check"],
        cwd=REPO_BACKEND,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
    )
    assert check.returncode == 0, check.stdout + check.stderr


def test_downgrade_refuses_while_a_never_approved_audit_row_exists_and_changes_nothing(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        network_id, ref = _network(conn)
        _audit_and_remove(conn, network_id, ref)

    result = _alembic("downgrade", PREVIOUS, env, check=False)

    assert result.returncode != 0
    output = result.stdout + result.stderr
    assert "cannot downgrade: 1 record_deletion row(s) record a record that was never approved" in output
    assert "The audit table is append-only" in output and "Restore the pre-deploy dump" in output
    assert _version(engine) == REVISION
    assert _nullable(engine) == "YES"


def test_downgrade_restores_the_column_and_the_check_and_upgrade_again_round_trips(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)

    _alembic("downgrade", PREVIOUS, env)

    assert _version(engine) == PREVIOUS
    assert _nullable(engine) == "NO"
    assert not _requires_gone_installed(engine)
    with engine.begin() as conn:
        network_id, ref = _network(conn)
    with pytest.raises(DBAPIError, match="only for approved records"), engine.begin() as conn:
        _audit(conn, network_id, ref, approved=False)

    _alembic("upgrade", "head", env)
    assert _version(engine) == current_head()
    assert _nullable(engine) == "YES"
