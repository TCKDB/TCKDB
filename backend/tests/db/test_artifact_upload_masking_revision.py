"""The revision records what masking replaced on each artifact, leaves existing rows unrecorded, and round-trips."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, _entry, _species, scratch_database

REVISION = "c2e8a5d7f419"
PREVIOUS = "882e5f6646ca"
NEW_COLUMNS = ("original_sha256", "masking_rule", "masking_rule_version")


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _calculation(conn) -> int:
    species = _species(conn, "CO", "OKKJLVBELUTLKV-UHFFFAOYSA-N", 1, identity_key=True)
    entry = _entry(conn, species, "CO")
    return conn.scalar(
        text("INSERT INTO calculation (type, species_entry_id) VALUES (CAST('opt' AS calc_type), :e) RETURNING id"),
        {"e": entry},
    )


def _artifact(conn, calculation: int, digest: str, *, original: str | None = None, rule: str | None = None, version=None):
    columns, values = "", ""
    if original is not None or rule is not None or version is not None:
        columns = ", original_sha256, masking_rule, masking_rule_version"
        values = ", :o, CAST(:r AS artifact_masking_rule), :v"
    return conn.scalar(
        text(
            "INSERT INTO calculation_artifact (calculation_id, kind, uri, sha256, bytes, filename" + columns + ") "
            "VALUES (:c, CAST('output_log' AS artifact_kind), :u, :h, 100, 'job.log'" + values + ") RETURNING id"
        ),
        {"c": calculation, "u": f"s3://bucket/{digest[:2]}/{digest}", "h": digest, "o": original, "r": rule, "v": version},
    )


def _guard(engine) -> str:
    with engine.connect() as conn:
        return conn.scalar(text("SELECT pg_get_triggerdef(oid) FROM pg_trigger WHERE tgname = 'trg_as_child_16'"))


def _has_column(engine, column: str) -> bool:
    with engine.connect() as conn:
        return bool(
            conn.scalar(
                text(
                    "SELECT count(*) FROM information_schema.columns "
                    "WHERE table_name = 'calculation_artifact' AND column_name = :c"
                ),
                {"c": column},
            )
        )


def test_the_revision_sits_on_the_previous_revision():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_upgrade_leaves_rows_unrecorded_guards_the_columns_and_downgrade_restores_the_guard(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    before = _guard(engine)
    with engine.begin() as conn:
        calculation = _calculation(conn)
        ids = [_artifact(conn, calculation, f"{i:064x}") for i in range(3)]

    _alembic("upgrade", REVISION, env)

    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT id, original_sha256, masking_rule, masking_rule_version FROM calculation_artifact ORDER BY id")
        ).all()
    assert rows == [(i, None, None, None) for i in ids]
    guard = _guard(engine)
    assert all(column in guard for column in NEW_COLUMNS)
    assert "storage_encoding" not in guard

    _alembic("downgrade", PREVIOUS, env)

    assert not any(_has_column(engine, column) for column in NEW_COLUMNS)
    assert _guard(engine) == before
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM pg_type WHERE typname = 'artifact_masking_rule'")) == 0

    _alembic("upgrade", REVISION, env)
    assert all(_has_column(engine, column) for column in NEW_COLUMNS)


def test_artifact_masking_shape_check(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        calculation = _calculation(conn)
        _artifact(conn, calculation, "a" * 64, original="b" * 64, rule="gaussian_timing", version=1)
        _artifact(conn, calculation, "c" * 64)

    bad = [
        {"original": "b" * 64, "rule": None, "version": None},
        {"original": None, "rule": "gaussian_timing", "version": 1},
        {"original": "b" * 64, "rule": "gaussian_timing", "version": None},
        {"original": "b" * 64, "rule": "gaussian_timing", "version": 0},
        {"original": "d" * 64, "rule": "gaussian_timing", "version": 1},
    ]
    for fields in bad:
        with engine.connect() as conn, pytest.raises(IntegrityError, match="artifact_masking"):
            _artifact(conn, calculation, "d" * 64, **fields)
    with engine.connect() as conn, pytest.raises(IntegrityError, match="original_sha256"):
        _artifact(conn, calculation, "e" * 64, original="B" * 64, rule="gaussian_timing", version=1)


def test_downgrade_refuses_while_an_original_is_recorded(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        calculation = _calculation(conn)
        _artifact(conn, calculation, "a" * 64, original="b" * 64, rule="gaussian_timing", version=1)
        _artifact(conn, calculation, "c" * 64, original="d" * 64, rule="gaussian_timing", version=1)

    refused = _alembic("downgrade", PREVIOUS, env, check=False)

    assert refused.returncode != 0
    assert "2 calculation_artifact row(s) record" in refused.stderr
    assert _has_column(engine, "original_sha256")

    with engine.begin() as conn:
        conn.execute(text("UPDATE calculation_artifact SET original_sha256 = NULL, masking_rule = NULL, masking_rule_version = NULL"))
    _alembic("downgrade", PREVIOUS, env)
    assert not _has_column(engine, "original_sha256")
