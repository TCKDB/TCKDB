"""``scripts/dev/seed_dev_backend.py`` loads a local database through the API, once.

The script exists so a developer or a UI reviewer can test against the real
API and real data. Two properties decide whether that is safe and useful:

* it only ever touches a database named for tests or development, and says
  so before it opens a single connection;
* what it loads is what a producer would have created (the recorded ARC
  payloads and the pressure-dependent network, posted with a real API key and
  an Idempotency-Key), and a second run on the same database adds nothing.

The guard tests need no database. The integration test runs the script as a
subprocess against a scratch database the script itself creates, so it is the
only test here that needs Postgres and the object store.
"""

from __future__ import annotations

import importlib.util
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from tests import conftest
from tests.conftest import scratch_database_name

BACKEND_ROOT = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_ROOT.parent
SCRIPT = BACKEND_ROOT / "scripts" / "dev" / "seed_dev_backend.py"


def _load_script():
    """Import the script by path: ``scripts/dev`` is not a package."""
    spec = importlib.util.spec_from_file_location("seed_dev_backend_under_test", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def seed():
    return _load_script()


# ---------------------------------------------------------------------------
# The guard: no connection is opened for a name outside the test/dev namespace
# ---------------------------------------------------------------------------


def _forbid_connections(monkeypatch) -> list[tuple]:
    import psycopg

    calls: list[tuple] = []

    def refuse(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("the guard let a connection open")

    monkeypatch.setattr(psycopg, "connect", refuse)
    return calls


@pytest.mark.parametrize(
    "name",
    ["tckdb", "postgres", "tckdb_prod", "tckdb_testing", "TCKDB_TEST", "tckdb_test;drop", "tckdb_dev-x", ""],
)
def test_guard_refuses_names_outside_test_and_dev(seed, monkeypatch, tmp_path, capsys, name) -> None:
    calls = _forbid_connections(monkeypatch)
    monkeypatch.setenv("DB_HOST", "127.0.0.1")

    code = seed.main(["--db-name", name, "--api-key-file", str(tmp_path / "key")])

    assert code == 2
    assert calls == []
    assert not (tmp_path / "key").exists()
    assert "refus" in capsys.readouterr().err.lower()


@pytest.mark.parametrize("name", ["tckdb_test", "tckdb_test_x1", "tckdb_dev", "tckdb_dev_seed"])
def test_guard_accepts_test_and_dev_names(seed, name) -> None:
    assert seed.check_database_name(name) == name


def test_guard_refuses_a_remote_host_without_the_flag(seed, monkeypatch, tmp_path, capsys) -> None:
    calls = _forbid_connections(monkeypatch)
    monkeypatch.setenv("DB_HOST", "10.0.0.5")

    code = seed.main(["--db-name", "tckdb_dev_seed", "--api-key-file", str(tmp_path / "key")])

    assert code == 2
    assert calls == []
    assert "10.0.0.5" in capsys.readouterr().err


def test_an_unreachable_postgres_is_reported_by_the_script_not_a_traceback(seed, monkeypatch, tmp_path, capsys) -> None:
    import psycopg

    def unreachable(*args, **kwargs):
        raise psycopg.OperationalError("connection failed: Connection refused (password=hunter2)")

    monkeypatch.setattr(seed, "ensure_database", unreachable)
    monkeypatch.setenv("DB_HOST", "127.0.0.1")
    monkeypatch.setenv("DB_PASSWORD", "hunter2")

    code = seed.main(["--db-name", "tckdb_dev_seed", "--api-key-file", str(tmp_path / "key")])

    err = capsys.readouterr().err
    assert code == 1
    assert "Postgres is not reachable" in err
    assert "docker compose up -d db" in err and "ensure_test_db_port.py --apply" in err
    assert "hunter2" not in err and "Traceback" not in err


def test_the_script_never_drops_anything() -> None:
    source = SCRIPT.read_text(encoding="utf-8").upper()
    assert "DROP " not in source


# ---------------------------------------------------------------------------
# One run, then a second that is a no-op
# ---------------------------------------------------------------------------

#: Rows one run leaves in an empty database, by table. Species are shared across the payloads. Thermo comes only
#: from the four ARC payloads (14). The hydrazine network deposit adds 4 species, 1 reaction, 3 statmech and 3
#: transport rows and the network itself, with one Chebyshev and one PLOG fit.
EXPECTED_ROWS = {
    "species": 13,
    "species_entry": 13,
    "reaction_entry": 5,
    "transition_state_entry": 5,
    "thermo": 14,
    "statmech": 17,
    "kinetics": 4,
    "transport": 3,
    "network": 1,
    "network_kinetics": 2,
}


def _subprocess_env(db_name: str) -> dict[str, str]:
    """Environment pointing at ``db_name``, importing **this checkout**."""
    env = conftest._db_env(db_name)
    schemas = REPO_ROOT / "schemas" / "python" / "tckdb-schemas"
    rest = [p for p in env.get("PYTHONPATH", "").split(os.pathsep) if p]
    env["PYTHONPATH"] = os.pathsep.join([str(BACKEND_ROOT), str(schemas), *rest])
    # A password in the caller's environment must not leak into the run; a test that wants one sets it itself.
    env.pop("TCKDB_BOOTSTRAP_PASSWORD", None)
    return env


def _run(db_name: str, key_file: Path, *extra: str, env_extra: dict[str, str] | None = None):
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--db-name", db_name, "--api-key-file", str(key_file), *extra],
        cwd=BACKEND_ROOT,
        env={**_subprocess_env(db_name), **(env_extra or {})},
        capture_output=True,
        text=True,
        timeout=900,
    )


def _table_counts(db_name: str) -> dict[str, int]:
    engine = create_engine(conftest._database_url(db_name), future=True)
    try:
        with engine.connect() as connection:
            tables = connection.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY 1"
                )
            ).scalars().all()
            return {t: connection.execute(text(f'SELECT count(*) FROM "{t}"')).scalar_one() for t in tables}
    finally:
        engine.dispose()


@pytest.fixture
def scratch_name():
    """A reclaimable name; the script creates the database, this fixture drops it."""
    db_name = scratch_database_name("seed_dev_backend")
    try:
        yield db_name
    finally:
        conftest._drop_test_database(db_name)


def test_a_run_loads_the_curated_set_and_a_second_run_adds_nothing(scratch_name, tmp_path) -> None:
    key_file = tmp_path / "seed.key"

    first = _run(scratch_name, key_file)
    assert first.returncode == 0, f"--- stdout ---\n{first.stdout}\n--- stderr ---\n{first.stderr}"
    assert scratch_name in first.stdout

    # The key went to the file the caller named, readable by the owner only, and nowhere else.
    key = key_file.read_text(encoding="utf-8").strip()
    assert key
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    assert key not in first.stdout and key not in first.stderr
    assert "TCKDB_BOOTSTRAP_PASSWORD" not in first.stdout
    # RDKit's per-molecule warnings are silenced, so the summary is not buried.
    assert first.stderr.strip() == "", first.stderr[-500:]

    before = _table_counts(scratch_name)
    assert sum(before.values()) > 0, "the snapshot is empty, so equality below would prove nothing"
    assert {k: before[k] for k in EXPECTED_ROWS} == EXPECTED_ROWS

    engine = create_engine(conftest._database_url(scratch_name), future=True)
    try:
        with engine.connect() as connection:
            thermo_by_entry = connection.execute(
                text(
                    "SELECT s.smiles, count(t.id), count(DISTINCT t.h298_kj_mol), count(DISTINCT t.s298_j_mol_k) "
                    "FROM species s JOIN species_entry e ON e.species_id = s.id "
                    "JOIN thermo t ON t.species_entry_id = e.id "
                    "GROUP BY s.smiles, e.id"
                )
            ).all()
            by_smiles = {}
            for smiles, n, distinct_h, distinct_s in thermo_by_entry:
                by_smiles.setdefault(smiles, []).append((n, distinct_h, distinct_s))
            network_models = set(
                connection.execute(text("SELECT model_kind::text FROM network_kinetics")).scalars().all()
            )
    finally:
        engine.dispose()

    # C[CH]C: two different thermo records on one entry (one per deposit).
    assert any(n >= 2 and h >= 2 for n, h, _s in by_smiles["C[CH]C"]), by_smiles["C[CH]C"]
    # [O] and [OH]: two identical records (enthalpy and entropy), from the same project deposited twice.
    for smiles in ("[O]", "[OH]"):
        assert any(n >= 2 and h == 1 and s == 1 for n, h, s in by_smiles[smiles]), (smiles, by_smiles[smiles])
    # The network carries both pressure-dependent forms.
    assert network_models == {"chebyshev", "plog"}, network_models

    # TCKDB_BOOTSTRAP_PASSWORD only matters on the run that creates the admin; here it is ignored, and the
    # script says so without printing it.
    password = "seed-test-password-1190"
    second = _run(scratch_name, key_file, env_extra={"TCKDB_BOOTSTRAP_PASSWORD": password})
    assert second.returncode == 0, f"--- stdout ---\n{second.stdout}\n--- stderr ---\n{second.stderr}"
    # Every upload (four ARC payloads and the network) is reported as already loaded, none as created.
    assert second.stdout.count("already loaded") == 5, second.stdout
    assert ": created" not in second.stdout
    assert "TCKDB_BOOTSTRAP_PASSWORD was ignored" in second.stdout
    assert key not in second.stdout and key not in second.stderr
    assert password not in second.stdout and password not in second.stderr
    assert _table_counts(scratch_name) == before

    # A third run reuses the key in the file, never prints it, and mints no other.
    third = _run(scratch_name, key_file)
    assert third.returncode == 0, f"--- stdout ---\n{third.stdout}\n--- stderr ---\n{third.stderr}"
    assert key not in third.stdout and key not in third.stderr
    assert key_file.read_text(encoding="utf-8").strip() == key
    assert _table_counts(scratch_name) == before

    # A receipt past its retention window no longer replays, so the keys alone would load everything again.
    engine = create_engine(conftest._database_url(scratch_name), future=True)
    try:
        with engine.begin() as connection:
            expired = connection.execute(
                text("UPDATE idempotency_record SET expires_at = now() - interval '1 day'")
            ).rowcount
    finally:
        engine.dispose()
    assert expired == 5
    fourth = _run(scratch_name, key_file)
    assert fourth.returncode == 0, f"--- stdout ---\n{fourth.stdout}\n--- stderr ---\n{fourth.stderr}"
    assert _table_counts(scratch_name) == before
