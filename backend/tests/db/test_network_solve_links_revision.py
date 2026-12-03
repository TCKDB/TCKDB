"""The revision adds the two solve child tables with their guards, leaves stored transport rows alone, and round-trips."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, _entry, _merge, _species, scratch_database

REVISION = "d2a6f8c4e1b9"
PREVIOUS = "b3e7a1d5c9f2"

_TABLES = ["network_solve_channel_treatment", "network_solve_transport"]
_TRIGGERS = [
    "trg_as_child_network_solve_channel_treatment",
    "trg_as_child_network_solve_transport",
    "trg_as_truncate_network_solve_channel_treatment",
    "trg_as_truncate_network_solve_transport",
    "trg_mt_network_solve_transport_species_entry_id",
]
_CONSTRAINTS = [
    "ck_network_solve_channel_treatment_ilt_cites_kinetics",
    "fk_network_solve_transport_species_scope",
    "uq_transport_scope_species",
]
_TREATMENTS = ["rrkm", "variational_tst", "phase_space_theory", "inverse_laplace_transform"]


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _schema(engine) -> dict[str, list[str]]:
    with engine.connect() as conn:
        tables = conn.execute(
            text("SELECT tablename FROM pg_tables WHERE tablename = ANY(:names) ORDER BY tablename"),
            {"names": _TABLES},
        ).scalars().all()
        triggers = conn.execute(
            text("SELECT tgname FROM pg_trigger WHERE tgname = ANY(:names) ORDER BY tgname"), {"names": _TRIGGERS}
        ).scalars().all()
        constraints = conn.execute(
            text("SELECT conname FROM pg_constraint WHERE conname = ANY(:names) ORDER BY conname"),
            {"names": _CONSTRAINTS},
        ).scalars().all()
        treatments = conn.execute(
            text(
                "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
                "WHERE t.typname = 'network_channel_rate_treatment' ORDER BY e.enumsortorder"
            )
        ).scalars().all()
    return {"tables": tables, "triggers": triggers, "constraints": constraints, "treatments": treatments}


_ABSENT = {"tables": [], "triggers": [], "constraints": [], "treatments": []}
_PRESENT = {"tables": _TABLES, "triggers": _TRIGGERS, "constraints": _CONSTRAINTS, "treatments": _TREATMENTS}


def _transport_rows(engine) -> list[tuple]:
    with engine.connect() as conn:
        return [
            tuple(row)
            for row in conn.execute(
                text("SELECT id, species_entry_id, sigma_angstrom, epsilon_over_k_k, public_ref FROM transport ORDER BY id")
            )
        ]


def test_the_revision_sits_on_the_previous_revision():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_upgrade_adds_both_tables_with_their_guards_and_round_trips(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    with engine.begin() as conn:
        argon = _entry(conn, _species(conn, "[Ar]", "XKRFYHLGVUSROY-UHFFFAOYSA-N", 1, identity_key=True), "[Ar]")
        conn.execute(
            text(
                "INSERT INTO transport (species_entry_id, scientific_origin, sigma_angstrom, epsilon_over_k_k) "
                "VALUES (:e, CAST('computed' AS scientific_origin_kind), 3.33, 136.5)"
            ),
            {"e": argon},
        )
    stored = _transport_rows(engine)
    assert len(stored) == 1 and stored[0][2:4] == (3.33, 136.5)
    assert _schema(engine) == _ABSENT

    _alembic("upgrade", REVISION, env)
    assert _schema(engine) == _PRESENT
    assert _transport_rows(engine) == stored
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM network_solve_transport")) == 0
        assert conn.scalar(text("SELECT count(*) FROM network_solve_channel_treatment")) == 0
    with engine.connect() as conn, pytest.raises(Exception, match="(?i)truncate"):
        conn.execute(text("TRUNCATE network_solve_transport"))

    _alembic("downgrade", PREVIOUS, env)
    assert _schema(engine) == _ABSENT
    assert _transport_rows(engine) == stored
    _alembic("upgrade", REVISION, env)
    assert _schema(engine) == _PRESENT
    assert _transport_rows(engine) == stored


def test_a_link_to_a_merged_species_entry_is_refused(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    transport = text(
        "INSERT INTO transport (species_entry_id, scientific_origin, sigma_angstrom, epsilon_over_k_k) "
        "VALUES (:e, CAST('computed' AS scientific_origin_kind), 3.33, 136.5) RETURNING id"
    )
    link = text("INSERT INTO network_solve_transport (solve_id, species_entry_id, transport_id) VALUES (:s, :e, :t)")
    # One transaction, rolled back: a computed solve with no state energy is refused at commit.
    with engine.connect() as conn:
        transaction = conn.begin()
        argon = _species(conn, "[Ar]", "XKRFYHLGVUSROY-UHFFFAOYSA-N", 1, identity_key=True)
        survivor, loser = _entry(conn, argon, "[Ar]"), _entry(conn, argon, "[Ar]", isotope_key="40Ar")
        of_survivor = conn.scalar(transport, {"e": survivor})
        of_loser = conn.scalar(transport, {"e": loser})
        network = conn.scalar(text("INSERT INTO network DEFAULT VALUES RETURNING id"))
        solve = conn.scalar(text("INSERT INTO network_solve (network_id) VALUES (:n) RETURNING id"), {"n": network})
        _merge(conn, "species_entry", loser, survivor)

        with pytest.raises(Exception, match="names a merged-away species_entry row"), conn.begin_nested():
            conn.execute(link, {"s": solve, "e": loser, "t": of_loser})
        conn.execute(link, {"s": solve, "e": survivor, "t": of_survivor})
        assert conn.scalar(text("SELECT count(*) FROM network_solve_transport")) == 1
        transaction.rollback()
