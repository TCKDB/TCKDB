"""The revision adds ``network.surface_key``, fills it from stored states, stops on a network with no single key, and round-trips."""

from __future__ import annotations

import hashlib

import pytest
from sqlalchemy import text

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, _entry, _species, scratch_database

REVISION = "e5a1c7d3b9f4"
PREVIOUS = "c1f5e9a3d7b2"


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _network(conn, name: str, states: list[tuple[str, dict[int, int]]]) -> tuple[int, str]:
    """A network whose states are ``(kind, {species entry id: stoichiometry})``."""
    network_id, public_ref = conn.execute(
        text("INSERT INTO network (name) VALUES (:n) RETURNING id, public_ref"), {"n": name}
    ).one()
    for index, (kind, participants) in enumerate(states):
        state_id = conn.scalar(
            text(
                "INSERT INTO network_state (network_id, kind, composition_hash) "
                "VALUES (:n, CAST(:k AS network_state_kind), :h) RETURNING id"
            ),
            {"n": network_id, "k": kind, "h": hashlib.sha256(f"{name}-{index}".encode()).hexdigest()},
        )
        for entry, stoichiometry in participants.items():
            conn.execute(
                text(
                    "INSERT INTO network_state_participant (state_id, species_entry_id, stoichiometry) "
                    "VALUES (:s, :e, :n)"
                ),
                {"s": state_id, "e": entry, "n": stoichiometry},
            )
    return network_id, public_ref


def _accept(conn, network_id: int) -> None:
    """Mark the network as once approved, so ``trg_as_root_network`` freezes it."""
    conn.execute(text("SET LOCAL session_replication_role = replica"))
    conn.execute(
        text(
            "INSERT INTO record_review (record_type, record_id, first_approved_at) "
            "VALUES (CAST('network' AS submission_record_type), :i, now())"
        ),
        {"i": network_id},
    )
    conn.execute(text("SET LOCAL session_replication_role = origin"))


def _entries(conn) -> dict[str, int]:
    hydrazine = _species(conn, "NN", "OAKJQQAXSVQMHS-UHFFFAOYSA-N", 1, identity_key=True)
    amino = _species(conn, "[NH2]", "MDFFNEOEWAXZRQ-UHFFFAOYSA-N", 2, identity_key=True)
    diazene = _species(conn, "N=N", "RAABOESOVLLHRU-UHFFFAOYSA-N", 1, identity_key=True)
    lump = conn.scalar(
        text(
            "INSERT INTO species (kind, smiles, inchi_key, charge, multiplicity, stereo_kind, identity_inchi_fixedh) "
            "VALUES (CAST('pseudo' AS molecule_kind), 'LUMP', 'PSEUDOPSEUDOPS-UHFFFAOYSA-N', 0, 2, "
            "CAST('achiral' AS stereo_kind), 'LUMP') RETURNING id"
        )
    )
    return {
        "hydrazine": _entry(conn, hydrazine, "NN"),
        "amino": _entry(conn, amino, "[NH2]"),
        "diazene": _entry(conn, diazene, "N=N"),
        "lump": conn.scalar(text("INSERT INTO species_entry (species_id) VALUES (:s) RETURNING id"), {"s": lump}),
    }


def _schema(engine) -> dict[str, object]:
    with engine.connect() as conn:
        column = conn.scalar(
            text(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'network' AND column_name = 'surface_key'"
            )
        )
        indexes = conn.execute(
            text(
                "SELECT indexname FROM pg_indexes WHERE indexname IN "
                "('ix_network_surface_key', 'ix_network_state_participant_species_entry_id') ORDER BY indexname"
            )
        ).scalars().all()
        check = conn.scalar(text("SELECT count(*) FROM pg_constraint WHERE conname = 'ck_network_surface_key_format'"))
    return {"column": column, "indexes": indexes, "check": check}


_ABSENT = {"column": 0, "indexes": [], "check": 0}
_PRESENT = {
    "column": 1,
    "indexes": ["ix_network_state_participant_species_entry_id", "ix_network_surface_key"],
    "check": 1,
}


def _keys(engine) -> dict[str, str | None]:
    with engine.connect() as conn:
        return dict(conn.execute(text("SELECT name, surface_key FROM network")).all())


def test_the_revision_sits_on_the_previous_revision():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_upgrade_fills_the_key_of_an_accepted_network_and_round_trips(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        entries = _entries(conn)
        accepted, _ = _network(
            conn,
            "hydrazine",
            [("well", {entries["hydrazine"]: 1}), ("bimolecular", {entries["amino"]: 2})],
        )
        _network(conn, "bare", [])
        _accept(conn, accepted)
    with engine.connect() as conn, pytest.raises(Exception, match="accepted"):
        conn.execute(text("UPDATE network SET name = 'renamed' WHERE id = :i"), {"i": accepted})

    assert _schema(engine) == _ABSENT
    _alembic("upgrade", REVISION, env)
    assert _schema(engine) == _PRESENT
    assert _keys(engine) == {"hydrazine": "H4N2.q0", "bare": None}
    with engine.connect() as conn:
        declared = conn.execute(
            text("SELECT target_table, declared_columns, alembic_revision FROM accepted_science_repair")
        ).all()
    assert declared == [("network", ["surface_key"], REVISION)]

    _alembic("downgrade", PREVIOUS, env)
    assert _schema(engine) == _ABSENT
    _alembic("upgrade", REVISION, env)
    assert _schema(engine) == _PRESENT
    assert _keys(engine) == {"hydrazine": "H4N2.q0", "bare": None}

    with engine.connect() as conn, pytest.raises(Exception, match="ck_network_surface_key_format"):
        conn.execute(text("INSERT INTO network (name, surface_key) VALUES ('bad', 'h4n2')"))


def test_upgrade_stops_with_the_public_refs_of_networks_that_have_no_single_key(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        entries = _entries(conn)
        _network(conn, "fine", [("well", {entries["hydrazine"]: 1}), ("bimolecular", {entries["amino"]: 2})])
        _, disagreeing = _network(
            conn, "disagreeing", [("well", {entries["hydrazine"]: 1}), ("well", {entries["diazene"]: 1})]
        )
        _, pseudo = _network(conn, "pseudo", [("well", {entries["lump"]: 1})])
        conn.execute(text("UPDATE species SET smiles = 'not a smiles' WHERE smiles = 'N=N'"))
        _, unreadable = _network(conn, "unreadable", [("well", {entries["diazene"]: 1})])

    refused = _alembic("upgrade", REVISION, env, check=False)
    assert refused.returncode != 0
    assert f"{pseudo}: a state holds a pseudo species" in refused.stderr
    assert f"{unreadable}: a stored SMILES cannot be read" in refused.stderr
    assert f"{disagreeing}: a stored SMILES cannot be read" in refused.stderr
    assert "3 network(s)" in refused.stderr
    assert _schema(engine) == _ABSENT

    with engine.begin() as conn:
        conn.execute(text("UPDATE species SET smiles = 'N=N' WHERE smiles = 'not a smiles'"))
    refused = _alembic("upgrade", REVISION, env, check=False)
    assert refused.returncode != 0
    assert f"{disagreeing}: states disagree (H2N2.q0, H4N2.q0)" in refused.stderr
    assert unreadable not in refused.stderr
    assert "2 network(s)" in refused.stderr
    assert _schema(engine) == _ABSENT
