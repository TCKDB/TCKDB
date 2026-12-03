"""The revision turns ``network_solve.me_method`` into an enum, respells what is a spelling, stops on the rest and round-trips.

The preflight command reports the same list the revision stops on, and changes nothing.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest
from sqlalchemy import text

from app.services.network_solve_requirements import METHOD_TOKENS, method_token
from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import REPO_BACKEND, _alembic, _entry, _species, scratch_database

REVISION = "e8c4a2f6d1b7"
PREVIOUS = "c4a8e1f7d2b6"
SCRIPT = REPO_BACKEND / "scripts" / "ops" / "network_solve_requirements_preflight.py"

_TOKENS = [
    "modified_strong_collision",
    "reservoir_state",
    "chemically_significant_eigenvalues",
    "simulation_least_squares",
    "other",
]


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _world(conn) -> dict[str, int]:
    """One network, a bath species entry, a versioned and an unversioned software release, and a publication."""
    argon = _entry(conn, _species(conn, "[Ar]", "XKRFYHLGVUSROY-UHFFFAOYSA-N", 1, identity_key=True), "[Ar]")
    # The solves below are bare rows; the deferred evidence trigger of a computed solve is not what is under test.
    conn.execute(text("SET LOCAL session_replication_role = replica"))
    network = conn.scalar(text("INSERT INTO network (name) VALUES ('hydrazine') RETURNING id"))
    software = conn.scalar(text("INSERT INTO software (name) VALUES ('Arkane') RETURNING id"))
    versioned = conn.scalar(
        text("INSERT INTO software_release (software_id, version) VALUES (:s, '3.2.0') RETURNING id"), {"s": software}
    )
    unversioned = conn.scalar(
        text("INSERT INTO software_release (software_id) VALUES (:s) RETURNING id"), {"s": software}
    )
    literature = conn.scalar(
        text("INSERT INTO literature (kind, title) VALUES (CAST('article' AS literature_kind), 'A paper') RETURNING id")
    )
    return {
        "network": network,
        "argon": argon,
        "versioned": versioned,
        "unversioned": unversioned,
        "literature": literature,
    }


def _solve(
    conn,
    world: dict[str, int],
    method: str | None,
    *,
    kind: str = "computed",
    release: str | None = "versioned",
    bath_gas: bool = True,
    note: str | None = None,
) -> str:
    """Insert a solve as the previous revision stored it, with its method as text; returns its public ref."""
    solve_id, public_ref = conn.execute(
        text(
            "INSERT INTO network_solve (network_id, kind, literature_id, software_release_id, me_method, note) "
            "VALUES (:n, CAST(:k AS network_solve_kind), :l, :r, :m, :note) RETURNING id, public_ref"
        ),
        {
            "n": world["network"],
            "k": kind,
            "l": world["literature"] if kind == "reported" else None,
            "r": world[release] if release else None,
            "m": method,
            "note": note,
        },
    ).one()
    if bath_gas:
        conn.execute(
            text("INSERT INTO network_solve_bath_gas (solve_id, species_entry_id, mole_fraction) VALUES (:s, :e, 1.0)"),
            {"s": solve_id, "e": world["argon"]},
        )
    return public_ref


def _column(engine) -> tuple[str, str, list[str]]:
    with engine.connect() as conn:
        data_type, udt_name, nullable = conn.execute(
            text(
                "SELECT data_type, udt_name, is_nullable FROM information_schema.columns "
                "WHERE table_name = 'network_solve' AND column_name = 'me_method'"
            )
        ).one()
        labels = conn.execute(
            text(
                "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
                "WHERE t.typname = 'network_solve_method' ORDER BY e.enumsortorder"
            )
        ).scalars().all()
    assert nullable == "YES"
    return data_type, udt_name, labels


def _approve(conn, *public_refs: str) -> None:
    """Mark solves as once approved, which is what the accepted-science guard reads."""
    conn.execute(
        text(
            "INSERT INTO record_review (record_type, record_id, first_approved_at) "
            "SELECT CAST('network_solve' AS submission_record_type), id, now() FROM network_solve "
            "WHERE public_ref = ANY(:refs)"
        ),
        {"refs": list(public_refs)},
    )


def _repairs(engine) -> list[tuple]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT target_table, declared_columns, alembic_revision FROM accepted_science_repair ORDER BY id")
        ).all()
    return [tuple(row) for row in rows]


def _changes(engine) -> list[tuple]:
    """``(solve public ref, changed columns, before, after)`` of every change row, in solve order."""
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT s.public_ref, c.changed_columns, c.before_json, c.after_json "
                "FROM accepted_science_repair_change c JOIN network_solve s ON s.id = c.record_id "
                "WHERE c.record_type = 'network_solve' AND c.target_table = 'network_solve' ORDER BY s.id"
            )
        ).all()
    return [
        (ref, columns, {k: before[k] for k in columns}, {k: after[k] for k in columns})
        for ref, columns, before, after in rows
    ]


_TEXT = ("text", "text", [])
_ENUM = ("USER-DEFINED", "network_solve_method", _TOKENS)


def _methods(engine) -> dict[str, str | None]:
    with engine.connect() as conn:
        return dict(conn.execute(text("SELECT public_ref, me_method::text FROM network_solve")).all())


def _preflight(env: dict[str, str], *args: str):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=REPO_BACKEND,
        env={**os.environ, **env},
        capture_output=True,
        text=True,
    )


def test_the_revision_sits_on_the_previous_revision():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_the_mapping_table():
    assert list(METHOD_TOKENS) == _TOKENS
    mapped = {
        "modified strong collision": "modified_strong_collision",
        "Modified Strong Collision": "modified_strong_collision",
        "modified-strong-collision": "modified_strong_collision",
        "  reservoir   state\n": "reservoir_state",
        "RESERVOIR_STATE": "reservoir_state",
        "chemically-significant eigenvalues": "chemically_significant_eigenvalues",
        "simulation least squares": "simulation_least_squares",
        "Other": "other",
        **{token: token for token in _TOKENS},
    }
    assert {stored: method_token(stored) for stored in mapped} == mapped
    for stored in ("RRKM/ME", "CSE", "MSC", "RS", "SLS", "chemrate", "alt", "curated", "strong collision", "", "  ",
                   "reservoir", "modified_strong_collision.", "reservoir state (Arkane)"):
        assert method_token(stored) is None, stored
    assert method_token(None) is None


def test_upgrade_respells_each_spelling_keeps_nulls_and_round_trips(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        world = _world(conn)
        refs = {
            "spaced": _solve(conn, world, "modified strong collision"),
            "cased": _solve(conn, world, "Reservoir-State", kind="reported", release=None, bath_gas=False),
            "token": _solve(conn, world, "chemically_significant_eigenvalues"),
            "least_squares": _solve(conn, world, " simulation least squares "),
            "other": _solve(conn, world, "other", note="A stochastic solver."),
            "reported_bare": _solve(conn, world, None, kind="reported", release=None, bath_gas=False),
            "reported_stated": _solve(conn, world, "Reservoir state", kind="reported", release=None, bath_gas=False),
        }
        _approve(conn, refs["cased"], refs["token"], refs["reported_bare"])
    with engine.connect() as conn, pytest.raises(Exception, match="accepted"):
        conn.execute(
            text("UPDATE network_solve SET me_method = 'reservoir_state' WHERE public_ref = :r"), {"r": refs["cased"]}
        )
    expected = {
        refs["spaced"]: "modified_strong_collision",
        refs["cased"]: "reservoir_state",
        refs["token"]: "chemically_significant_eigenvalues",
        refs["least_squares"]: "simulation_least_squares",
        refs["other"]: "other",
        refs["reported_bare"]: None,
        refs["reported_stated"]: "reservoir_state",
    }

    assert _column(engine) == _TEXT
    report = _preflight(env, "--json")
    assert report.returncode == 1, report.stderr
    body = json.loads(report.stdout)
    assert body["solves_examined"] == 7 and body["stops"] == []
    assert body["respelled_approved"] == [refs["cased"]]
    assert {(row["network_solve_ref"], row["stored"], row["token"]) for row in body["respelled"]} == {
        (refs["spaced"], "modified strong collision", "modified_strong_collision"),
        (refs["cased"], "Reservoir-State", "reservoir_state"),
        (refs["least_squares"], " simulation least squares ", "simulation_least_squares"),
        (refs["reported_stated"], "Reservoir state", "reservoir_state"),
    }
    assert _column(engine) == _TEXT

    upgraded = _alembic("upgrade", REVISION, env)
    assert (
        "7 solve(s) read, 6 distinct value(s), 4 solve(s) respelled, "
        "1 approved solve(s) respelled under a declared repair"
    ) in upgraded.stdout
    assert _column(engine) == _ENUM
    assert _methods(engine) == expected
    # The approved respelling is a declared repair with one change row; the unapproved ones write none.
    assert _repairs(engine) == [("network_solve", ["me_method"], REVISION)]
    assert _changes(engine) == [
        (refs["cased"], ["me_method"], {"me_method": "Reservoir-State"}, {"me_method": "reservoir_state"})
    ]
    after = _preflight(env, "--json")
    assert after.returncode == 0, after.stderr
    assert json.loads(after.stdout) == {
        "solves_examined": 7, "respelled": [], "respelled_approved": [], "stops": []
    }

    with engine.connect() as conn, pytest.raises(Exception, match="network_solve_method"):
        conn.execute(text("INSERT INTO network_solve (network_id, kind, me_method) VALUES (:n, 'reported', 'RRKM/ME')"),
                     {"n": 1})

    _alembic("downgrade", PREVIOUS, env)
    assert _column(engine) == _TEXT
    assert _methods(engine) == expected
    again = _alembic("upgrade", REVISION, env)
    assert "0 solve(s) respelled, 0 approved solve(s) respelled under a declared repair" in again.stdout
    assert _column(engine) == _ENUM
    assert _methods(engine) == expected
    assert len(_repairs(engine)) == 1 and len(_changes(engine)) == 1


def test_approved_solves_already_spelled_as_tokens_declare_no_repair(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        world = _world(conn)
        token = _solve(conn, world, "reservoir_state")
        bare = _solve(conn, world, None, kind="reported", release=None, bath_gas=False)
        unapproved = _solve(conn, world, "Modified Strong Collision")
        _approve(conn, token, bare)
    body = json.loads(_preflight(env, "--json").stdout)
    assert body["respelled_approved"] == []
    assert [row["network_solve_ref"] for row in body["respelled"]] == [unapproved]

    upgraded = _alembic("upgrade", REVISION, env)
    assert "1 solve(s) respelled, 0 approved solve(s) respelled under a declared repair" in upgraded.stdout
    assert _methods(engine) == {token: "reservoir_state", bare: None, unapproved: "modified_strong_collision"}
    assert _repairs(engine) == [] and _changes(engine) == []


def test_every_approved_respelling_gets_its_own_change_row_under_one_declaration(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        world = _world(conn)
        # Reported: a bare computed row has none of the evidence its deferred trigger asks for once it is updated.
        first = _solve(conn, world, "Reservoir State", kind="reported", release=None, bath_gas=False)
        second = _solve(conn, world, "Reservoir State", kind="reported", release=None, bath_gas=False)
        third = _solve(conn, world, "OTHER", kind="reported", release=None, bath_gas=False, note="A stochastic solver.")
        _approve(conn, first, second, third)
    assert json.loads(_preflight(env, "--json").stdout)["respelled_approved"] == [first, second, third]

    upgraded = _alembic("upgrade", REVISION, env)
    assert "3 solve(s) respelled, 3 approved solve(s) respelled under a declared repair" in upgraded.stdout
    assert _repairs(engine) == [("network_solve", ["me_method"], REVISION)]
    assert _changes(engine) == [
        (first, ["me_method"], {"me_method": "Reservoir State"}, {"me_method": "reservoir_state"}),
        (second, ["me_method"], {"me_method": "Reservoir State"}, {"me_method": "reservoir_state"}),
        (third, ["me_method"], {"me_method": "OTHER"}, {"me_method": "other"}),
    ]


def test_upgrade_on_a_database_with_no_solves(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    assert _preflight(env).returncode == 0
    upgraded = _alembic("upgrade", REVISION, env)
    assert "0 solve(s) read, 0 distinct value(s), 0 solve(s) respelled" in upgraded.stdout
    assert _column(engine) == _ENUM


def test_upgrade_stops_with_the_public_refs_of_solves_it_cannot_convert(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        world = _world(conn)
        fine = _solve(conn, world, "reservoir state")
        reported = _solve(conn, world, None, kind="reported", release=None, bath_gas=False)
        unmapped = _solve(conn, world, "RRKM/ME")
        abbreviated = _solve(conn, world, "CSE", kind="reported", release=None, bath_gas=False)
        quoted = _solve(conn, world, "it's 100% :new")
        no_release = _solve(conn, world, "reservoir_state", release=None)
        no_version = _solve(conn, world, "reservoir_state", release="unversioned")
        no_method = _solve(conn, world, None)
        no_bath = _solve(conn, world, "reservoir_state", bath_gas=False)
        nothing = _solve(conn, world, None, release=None, bath_gas=False)
        other = _solve(conn, world, "Other", note="  ")
    before = _methods(engine)
    lines = [
        f"{unmapped} (computed): method text 'RRKM/ME' is a spelling of no token",
        f"{abbreviated} (reported): method text 'CSE' is a spelling of no token",
        f"{quoted} (computed): method text \"it's 100% :new\" is a spelling of no token",
        f"{no_release} (computed): no software release",
        f"{no_version} (computed): software release has no version",
        f"{no_method} (computed): no method",
        f"{no_bath} (computed): no bath gas",
        f"{nothing} (computed): no software release; no method; no bath gas",
        f"{other} (computed): method 'other' has no note",
    ]

    refused = _alembic("upgrade", REVISION, env, check=False)
    assert refused.returncode != 0
    assert "9 network solve(s)" in refused.stderr
    for line in lines:
        assert line in refused.stderr
    for ref in (fine, reported):
        assert ref not in refused.stderr
    assert _column(engine) == _TEXT
    assert _methods(engine) == before

    report = _preflight(env, "--json")
    assert report.returncode == 2, report.stderr
    body = json.loads(report.stdout)
    assert body["stops"] == lines
    assert body["respelled"] == [
        {"network_solve_ref": fine, "stored": "reservoir state", "token": "reservoir_state"},
        {"network_solve_ref": other, "stored": "Other", "token": "other"},
    ]
    plain = _preflight(env)
    assert plain.returncode == 2
    assert "stops: 9" in plain.stdout and lines[0] in plain.stdout
    assert _column(engine) == _TEXT
    assert _methods(engine) == before

    # Correcting the listed solves lets the upgrade through.
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        doomed = [unmapped, abbreviated, quoted, no_release, no_version, no_method, no_bath, nothing]
        conn.execute(
            text("DELETE FROM network_solve_bath_gas WHERE solve_id IN (SELECT id FROM network_solve WHERE public_ref = ANY(:r))"),
            {"r": doomed},
        )
        conn.execute(text("DELETE FROM network_solve WHERE public_ref = ANY(:r)"), {"r": doomed})
        conn.execute(text("UPDATE network_solve SET note = 'A stochastic solver.' WHERE public_ref = :r"), {"r": other})
    _alembic("upgrade", REVISION, env)
    assert _methods(engine) == {fine: "reservoir_state", reported: None, other: "other"}


def test_a_solve_snapshot_holds_the_token_as_the_string_the_text_column_held():
    from app.db.models.common import NetworkSolveMethod
    from app.db.models.network_pdep import NetworkSolve
    from app.services.reproducibility_rubric import _mapped_columns

    snapshot = _mapped_columns(NetworkSolve(network_id=1, me_method=NetworkSolveMethod.reservoir_state))
    assert snapshot["me_method"] == "reservoir_state"
    assert type(snapshot["me_method"]) is str
    assert _mapped_columns(NetworkSolve(network_id=1))["me_method"] is None
