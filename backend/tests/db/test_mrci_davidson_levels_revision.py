"""The MRCI levels revision merges the spellings already stored, stops listing refs, and cannot be undone once it merged."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from tckdb_schemas.fragments.refs import LevelOfTheoryRef

from app.chemistry.method_names import method_identity_key
from app.services.calculation_resolution import _level_of_theory_hash
from tests.db._migration_chain import script_directory

REPO_BACKEND = Path(__file__).resolve().parents[2]
REVISION = "b8d4f2a6c1e3"
PREVIOUS = "f1a7c3e9b5d4"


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

    db_name = scratch_database_name("mrci_davidson_levels")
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


def _legacy_hash(method: str, basis: str) -> str:
    payload = {
        "method": method.strip().lower(),
        "basis": basis,
        "aux_basis": None,
        "cabs_basis": None,
        "dispersion": None,
        "solvent": None,
        "solvent_model": None,
        "spin_treatment": "unknown",
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _key_hash(method: str, basis: str) -> str:
    return _level_of_theory_hash(LevelOfTheoryRef(method=method, basis=basis))


def _insert_level(engine, method: str, basis: str) -> int:
    """A level under the hash its spelling had; a spelling that is its own key holds the key hash."""
    own_key = method_identity_key(method) == method.strip().lower()
    lot_hash = _key_hash(method, basis) if own_key else _legacy_hash(method, basis)
    with engine.begin() as conn:
        return conn.execute(
            text("INSERT INTO level_of_theory (method, basis, lot_hash) VALUES (:m, :b, :h) RETURNING id"),
            {"m": method, "b": basis, "h": lot_hash},
        ).scalar_one()


def _insert_calculation(engine, lot_id: int) -> int:
    """One calculation row at the previous revision, owned by no species entry that exists."""
    with engine.begin() as conn:
        conn.execute(text("SET session_replication_role = replica"))
        conn.execute(text("ALTER TABLE calculation DISABLE TRIGGER ALL"))
        calc_id = conn.execute(
            text("INSERT INTO calculation (type, species_entry_id, lot_id) VALUES ('sp', 1, :l) RETURNING id"),
            {"l": lot_id},
        ).scalar_one()
        conn.execute(text("ALTER TABLE calculation ENABLE TRIGGER ALL"))
    return calc_id


def _levels(engine) -> list[tuple]:
    with engine.connect() as conn:
        return conn.execute(text("SELECT id, method, lot_hash FROM level_of_theory ORDER BY id")).all()


def _merges(engine) -> set[tuple[int, int]]:
    with engine.connect() as conn:
        return set(conn.execute(text("SELECT merged_lot_id, into_lot_id FROM level_of_theory_merge")).all())


def _version(engine) -> str:
    with engine.connect() as conn:
        return conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()


def test_the_revision_sits_on_the_previous_revision():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_upgrade_merges_the_spellings_and_moves_their_calculations(scratch_db):
    engine, env = scratch_db
    _run("upgrade", PREVIOUS, env)
    oldest = _insert_level(engine, "MRCI+Q", "cc-pvtz")
    holder = _insert_level(engine, "MRCI+Davidson", "cc-pvtz")
    third = _insert_level(engine, "MRCI(Q)", "cc-pvtz")
    alone = _insert_level(engine, "MRCI(Q)", "cc-pvqz")
    plain = _insert_level(engine, "MRCI", "cc-pvtz")
    calcs = [_insert_calculation(engine, lot) for lot in (oldest, third, holder)]

    _run("upgrade", REVISION, env)

    assert _version(engine) == REVISION
    assert _merges(engine) == {(oldest, holder), (third, holder)}
    with engine.connect() as conn:
        assert set(conn.execute(text("SELECT lot_id FROM calculation WHERE id = ANY(:c)"), {"c": calcs}).scalars()) == {holder}
    hashes = {row[0]: row[2].strip() for row in _levels(engine)}
    assert hashes[holder] == _key_hash("MRCI+Davidson", "cc-pvtz")
    assert hashes[alone] == _key_hash("MRCI(Q)", "cc-pvqz")
    assert hashes[plain] == _key_hash("MRCI", "cc-pvtz")  # alone in its group and already holds the hash
    assert hashes[oldest] == _legacy_hash("MRCI+Q", "cc-pvtz")  # a merged row keeps its own hash


def test_upgrade_stops_listing_refs_and_changes_nothing_when_a_group_cannot_be_merged(scratch_db):
    engine, env = scratch_db
    _run("upgrade", PREVIOUS, env)
    _insert_level(engine, "MRCI+Davidson", "cc-pvtz")
    spelled = _insert_level(engine, "MRCI(Q)", "cc-pvtz")
    free = _insert_level(engine, "MRCI+Q", "cc-pvqz")
    _insert_level(engine, "MRCI+Davidson", "cc-pvqz")
    with engine.begin() as conn:
        spelled_ref = conn.execute(text("SELECT public_ref FROM level_of_theory WHERE id = :i"), {"i": spelled}).scalar_one()
        conn.execute(
            text(
                "INSERT INTO composite_scheme (kind, name, definition_hash, geometry_level_of_theory_id, public_ref) "
                "VALUES ('additive', 'cites a spelling', :d, :l, 'cs_mrci_stop')"
            ),
            {"d": "0" * 64, "l": spelled},
        )
    before = _levels(engine)

    refused = _alembic("upgrade", REVISION, env)

    assert refused.returncode != 0
    assert spelled_ref in refused.stderr
    assert "composite_scheme.geometry_level_of_theory_id" in refused.stderr
    assert _version(engine) == PREVIOUS
    assert _levels(engine) == before
    assert _merges(engine) == set()
    assert free in {row[0] for row in _levels(engine)}


def test_downgrade_raises_once_a_spelling_other_than_the_canonical_one_exists(scratch_db):
    engine, env = scratch_db
    _run("upgrade", PREVIOUS, env)
    _insert_level(engine, "MRCI+Davidson", "cc-pvtz")
    _insert_level(engine, "MRCI(Q)", "cc-pvtz")
    _run("upgrade", REVISION, env)

    refused = _alembic("downgrade", PREVIOUS, env)

    assert refused.returncode != 0
    assert "cannot be downgraded" in refused.stderr and "pg_dump" in refused.stderr
    assert _version(engine) == REVISION


def test_an_empty_database_upgrades_and_downgrades(scratch_db):
    engine, env = scratch_db
    _run("upgrade", PREVIOUS, env)

    _run("upgrade", REVISION, env)
    assert _version(engine) == REVISION
    assert _levels(engine) == []

    _run("downgrade", PREVIOUS, env)
    assert _version(engine) == PREVIOUS


def test_a_database_with_only_the_canonical_spelling_downgrades(scratch_db):
    engine, env = scratch_db
    _run("upgrade", PREVIOUS, env)
    _insert_level(engine, "MRCI+Davidson", "cc-pvtz")
    _run("upgrade", REVISION, env)

    _run("downgrade", PREVIOUS, env)

    assert _version(engine) == PREVIOUS


#: Spellings that are not their own key: a level stored under one of them cannot be put back by a downgrade.
_NOT_THEIR_OWN_KEY = (
    "MRCISD",
    "MRCI+Q",
    "MRCI(Q)",
    "MRCI+Q(Davidson)",
    "MRCISD+Q",
    "MRCISD+Davidson",
    "MRCISD(Q)",
    "MRCISD+Q(Davidson)",
    "MRCI-F12+Q",
    "MRCI-F12(Q)",
    "MRCI-F12+Q(Davidson)",
    " MRCI + Q ",
    "mrci( q )",
    "MRCI - F12 + Davidson",
)


@pytest.fixture(scope="module")
def upgraded_db():
    from conftest import _database_url, _db_env, scratch_database_name

    db_name = scratch_database_name("mrci_davidson_downgrade")
    admin = create_engine(_database_url("postgres"), isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    engine = create_engine(_database_url(db_name), pool_pre_ping=True)
    env = _db_env(db_name)
    try:
        _run("upgrade", REVISION, env)
        yield engine, env
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(
                text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :n"), {"n": db_name}
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
        admin.dispose()


@pytest.mark.parametrize("spelling", _NOT_THEIR_OWN_KEY)
def test_downgrade_refuses_every_spelling_that_is_not_its_own_key(upgraded_db, spelling):
    engine, env = upgraded_db
    level = _insert_level(engine, spelling, "cc-pv-downgrade")
    try:
        refused = _alembic("downgrade", PREVIOUS, env)
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM level_of_theory WHERE id = :i"), {"i": level})

    assert refused.returncode != 0, spelling
    assert "cannot be downgraded" in refused.stderr and "pg_dump" in refused.stderr
    assert _version(engine) == REVISION


def test_the_downgrade_lists_are_the_services_copies():
    from app.services.mrci_level_merge import CANONICAL_KEYS, SPELLINGS

    module = script_directory().get_revision(REVISION).module
    assert set(module._SPELLINGS) == set(SPELLINGS)
    assert set(module._OWN_KEYS) == set(CANONICAL_KEYS)
    assert {"".join(s.lower().split()) for s in _NOT_THEIR_OWN_KEY} <= set(SPELLINGS)


def test_a_database_with_only_spellings_that_are_their_own_key_downgrades(scratch_db):
    engine, env = scratch_db
    _run("upgrade", PREVIOUS, env)
    for method in ("MRCI", "MRCI+Davidson", "MRCI-F12", "MRCI-F12+Davidson"):
        _insert_level(engine, method, "cc-pvtz")
    _run("upgrade", REVISION, env)

    _run("downgrade", PREVIOUS, env)

    assert _version(engine) == PREVIOUS
