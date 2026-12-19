"""The species identity preflight reports what the data revision would do, and changes nothing."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest
from sqlalchemy import text

from tests.db._resonance_seed import (
    PREVIOUS,
    REPO_BACKEND,
    _alembic,
    _entry,
    _entry_with_stereo,
    _merge,
    _reaction,
    _seed,
    _species,
    scratch_database,
)


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value

SCRIPT = REPO_BACKEND / "scripts" / "ops" / "species_identity_preflight.py"
DUMP = (
    "SELECT (SELECT json_agg(to_jsonb(s) ORDER BY id) FROM species s), "
    "(SELECT json_agg(to_jsonb(e) - 'mol' ORDER BY id) FROM species_entry e), "
    "(SELECT json_agg(to_jsonb(r) ORDER BY id) FROM chem_reaction r), "
    "(SELECT json_agg(to_jsonb(a)) FROM alembic_version a)"
)


def _run(env: dict[str, str], *args: str):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=REPO_BACKEND,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
    )


def _seeded(engine, env):
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        ids = _seed(conn)
        hexenyl = _species(conn, "CCC=C[CH]C", "YYYYYYYYYYYYYY-UHFFFAOYSA-N", 2)
        ids["hexenyl_entry"] = _entry_with_stereo(conn, hexenyl, "CC/C=C/[CH]C", "E")
        ids["hexenyl"] = hexenyl
        ids["extra_entry"] = _entry(conn, ids["alkyl"], "C[C](C)C=O")
        ids["tolylethyl"] = _species(conn, "C[CH]c1ccccc1C", "XXXXXXXXXXXXXX-UHFFFAOYSA-N", 2)
    return ids


def test_report_names_renames_groups_and_stereo_changes(scratch_db):
    engine, env = scratch_db
    ids = _seeded(engine, env)
    done = _run(env, "--json")
    assert done.returncode == 1, done.stderr[-3000:]
    report = json.loads(done.stdout)
    renames = {(r["old"], r["new"]) for r in report["renames"]}
    assert ("CCC=C[CH]C", "CC=C[CH]CC") in renames
    group = next(g for g in report["groups"] if ids["acetonyl"] in g["species_ids"])
    assert set(group["species_ids"]) == {ids["enoxy"], ids["acetonyl"]}
    assert group["calculations"] == 1
    assert group["reactions"] == 2
    assert group["survivor"] == ids["acetonyl"]
    assert "capped" not in report
    assert any(e["entry_id"] == ids["hexenyl_entry"] and e["descriptor"] == "?,E" for e in report["entry_stereo"])
    kinds = {(k["old_kind"], k["kind"]) for k in report["union_stereo"]["kind_changes"]}
    assert ("achiral", "ez_isomer") in kinds, report["union_stereo"]


def test_preflight_changes_nothing(scratch_db):
    engine, env = scratch_db
    _seeded(engine, env)
    with engine.connect() as conn:
        before = conn.execute(text(DUMP)).one()
    assert _run(env).returncode == 1
    with engine.connect() as conn:
        after = conn.execute(text(DUMP)).one()
    assert before == after


def test_a_write_inside_the_preflight_session_fails(scratch_db):
    from sqlalchemy.exc import DBAPIError
    from sqlalchemy.orm import Session

    spec = __import__("importlib.util").util.spec_from_file_location("species_identity_preflight", SCRIPT)
    module = __import__("importlib.util").util.module_from_spec(spec)
    spec.loader.exec_module(module)
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with Session(engine) as session:
        module.begin_read_only(session)
        with pytest.raises(DBAPIError):
            session.execute(text("UPDATE species SET smiles = smiles"))
            session.execute(text("INSERT INTO species_entry (species_id) VALUES (1)"))
        session.rollback()


def test_nothing_to_change_exits_zero(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        _species(conn, "[CH2]C(C)=O", "HNUKTDKISXPDPA-UHFFFAOYSA-N", 2)
    done = _run(env)
    assert done.returncode == 0, done.stdout + done.stderr


def test_groups_are_keyed_on_the_identity_key_with_counts_and_a_to_a_blocks_are_listed(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        a = _species(conn, "C[C+](C)O", "AAAAAAAAAAAAAA-UHFFFAOYSA-N", 1, charge=1)
        b = _species(conn, "CC(C)=[OH+]", "BBBBBBBBBBBBBB-UHFFFAOYSA-N", 1, charge=1)
        _reaction(conn, {a: 1}, {b: 1})
    done = _run(env, "--json")
    assert done.returncode == 2
    report = json.loads(done.stdout)
    group = next(g for g in report["groups"] if a in g["species_ids"])
    assert set(group["species_ids"]) == {a, b}
    assert group["key"].startswith("InChI=1/")
    assert group["reactions"] == 1
    assert any("both sides" in finding for finding in report["blocks"])
    assert "renames" in report and "entry_stereo" in report


def test_an_entry_whose_letter_cannot_be_carried_is_listed_as_blocked(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        closed = _species(conn, "C=CC=CC", "PMJHHCWVYXUKFD-UHFFFAOYSA-N", 1)
        diradical = _species(conn, "[CH2]C=C[CH]C", "XXXXXXXXXXXXXX-UHFFFAOYSA-N", 1)
        _entry_with_stereo(conn, closed, "C/C=C/C=C", "E")
        moved = _entry_with_stereo(conn, diradical, "C[CH]/C=C/[CH2]", "E")
    done = _run(env, "--json")
    assert done.returncode == 2, done.stdout + done.stderr
    report = json.loads(done.stdout)
    listed = [e for e in report["entry_stereo"] if e["entry_id"] == moved]
    assert listed and listed[0]["blocked"]


def test_preflight_and_migration_call_the_same_plan_function(monkeypatch):
    from unittest.mock import MagicMock

    import app.services.identity_merge as identity_merge

    spec = __import__("importlib.util").util.spec_from_file_location("species_identity_preflight_c", SCRIPT)
    module = __import__("importlib.util").util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.plan_species_identity_key is identity_merge.plan_species_identity_key

    # The migration's entry point must reach the planner, with its own session, before it merges anything.
    class _Reached(Exception):
        pass

    calls = []

    def recorder(session):
        calls.append(session)
        raise _Reached

    monkeypatch.setattr(identity_merge, "_Catalogue", lambda session: MagicMock())
    monkeypatch.setattr(identity_merge, "_Repairs", lambda *args: MagicMock())
    monkeypatch.setattr(identity_merge, "_plan_repairs", lambda catalogue, repairs: None)
    monkeypatch.setattr(identity_merge, "plan_species_identity_key", recorder)
    session = MagicMock()
    with pytest.raises(_Reached):
        identity_merge.merge_species_identity(session, revision="x")
    assert calls == [session]


def test_rows_merged_before_the_revision_are_reported_as_a_block(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        survivor = _species(conn, "[CH2]C(C)=O", "HNUKTDKISXPDPA-UHFFFAOYSA-N", 2)
        _merge(conn, "species", _species(conn, "O=C(C)[CH2]", "HNUKTDKISXPDPA-UHFFFAOYSA-N", 2), survivor)
    done = _run(env, "--json")
    assert done.returncode == 2, done.stdout + done.stderr
    report = json.loads(done.stdout)
    assert report["merged_rows"] == {"species": 1, "species_entry": 0}
    assert any("1 merged species and 0 merged species_entry rows" in block for block in report["blocks"])


def test_a_database_past_the_revisions_the_preflight_reads_is_refused_in_one_sentence(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", "head", env)
    with engine.connect() as conn:
        head = conn.scalar(text("SELECT version_num FROM alembic_version"))
        before = conn.execute(text(DUMP)).one()
    for args in ((), ("--json",)):
        done = _run(env, *args)
        assert done.returncode == 3, done.stdout + done.stderr
        assert done.stdout == ""
        assert done.stderr == (
            f"This database is at revision {head}, where reaction_participant has no role column: the species "
            "identity revision this preflight reports on was applied before it, so there is nothing to preflight.\n"
        )
    with engine.connect() as conn:
        assert conn.execute(text(DUMP)).one() == before
