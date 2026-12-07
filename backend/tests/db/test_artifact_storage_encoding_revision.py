"""The revision adds how an artifact's object is stored, reads every stored row as uncompressed, and round-trips."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, _entry, _species, scratch_database

REVISION = "a3f7c1e9b5d2"
PREVIOUS = "e4a9c2d7b185"


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _artifact(conn, calculation: int, digest: str, *, encoding: str | None = None, stored: int | None = None) -> int:
    columns, values = "", ""
    if encoding is not None:
        columns, values = ", storage_encoding, stored_bytes", ", CAST(:e AS artifact_storage_encoding), :s"
    return conn.scalar(
        text(
            "INSERT INTO calculation_artifact (calculation_id, kind, uri, sha256, bytes, filename" + columns + ") "
            "VALUES (:c, CAST('output_log' AS artifact_kind), :u, :h, 100, 'job.log'" + values + ") RETURNING id"
        ),
        {"c": calculation, "u": f"s3://bucket/{digest[:2]}/{digest}", "h": digest, "e": encoding, "s": stored},
    )


def _calculation(conn) -> int:
    species = _species(conn, "CO", "OKKJLVBELUTLKV-UHFFFAOYSA-N", 1, identity_key=True)
    entry = _entry(conn, species, "CO")
    return conn.scalar(
        text("INSERT INTO calculation (type, species_entry_id) VALUES (CAST('opt' AS calc_type), :e) RETURNING id"),
        {"e": entry},
    )


def _guard(engine) -> str:
    with engine.connect() as conn:
        return conn.scalar(
            text("SELECT pg_get_triggerdef(oid) FROM pg_trigger WHERE tgname = 'trg_as_child_16'")
        )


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


def test_upgrade_reads_every_stored_row_as_uncompressed_and_downgrade_restores_the_guard(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    before = _guard(engine)
    with engine.begin() as conn:
        calculation = _calculation(conn)
        ids = [_artifact(conn, calculation, f"{i:064x}") for i in range(3)]

    _alembic("upgrade", REVISION, env)

    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT id, storage_encoding::text, stored_bytes FROM calculation_artifact ORDER BY id")
        ).all()
        assert conn.scalar(text("SELECT count(*) FROM artifact_compression_queue")) == 0
    assert rows == [(i, "identity", None) for i in ids]
    assert " UPDATE OF " in _guard(engine) and "storage_encoding" not in _guard(engine)

    _alembic("downgrade", PREVIOUS, env)

    assert not _has_column(engine, "storage_encoding") and not _has_column(engine, "stored_bytes")
    assert _guard(engine) == before
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT to_regclass('artifact_compression_queue')")) is None
        assert conn.scalar(text("SELECT count(*) FROM pg_type WHERE typname = 'artifact_storage_encoding'")) == 0

    _alembic("upgrade", REVISION, env)
    assert _has_column(engine, "storage_encoding")


def test_the_check_ties_the_encoding_to_the_stored_size(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        calculation = _calculation(conn)
        _artifact(conn, calculation, "a" * 64, encoding="zstd", stored=40)
        _artifact(conn, calculation, "b" * 64, encoding="identity", stored=None)

    for encoding, stored in (("zstd", None), ("zstd", 0), ("identity", 40)):
        with engine.connect() as conn, pytest.raises(IntegrityError, match="storage_encoding_shape"):
            _artifact(conn, calculation, "c" * 64, encoding=encoding, stored=stored)


def test_downgrade_refuses_while_a_row_is_stored_compressed(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        calculation = _calculation(conn)
        _artifact(conn, calculation, "d" * 64, encoding="zstd", stored=40)
        _artifact(conn, calculation, "e" * 64, encoding="zstd", stored=41)

    refused = _alembic("downgrade", PREVIOUS, env, check=False)

    assert refused.returncode != 0
    assert "2 calculation_artifact row(s) are stored zstd-compressed" in refused.stderr
    assert _has_column(engine, "storage_encoding")

    with engine.begin() as conn:
        conn.execute(text("UPDATE calculation_artifact SET storage_encoding = 'identity', stored_bytes = NULL"))
    _alembic("downgrade", PREVIOUS, env)
    assert not _has_column(engine, "storage_encoding")
