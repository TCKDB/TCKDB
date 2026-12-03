"""The revision adds the ``basis_change`` review event kind and the calculation-link indexes; its downgrade stops while
an event of that kind exists."""

from __future__ import annotations

import subprocess

import pytest
from sqlalchemy import text

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, scratch_database

REVISION = "b3e7a1d5c9f2"
PREVIOUS = "f6b2d8e4a1c7"

_INSERT_REVIEW = (
    "INSERT INTO record_review (record_type, record_id) VALUES (CAST('thermo' AS submission_record_type), 1) RETURNING id"
)
_INSERT_EVENT = (
    "INSERT INTO record_review_event (record_review_id, event_kind, to_status) "
    "VALUES (:r, CAST(:kind AS record_review_event_kind), CAST(:status AS record_review_status))"
)

#: ``(index, table, its one column)``, by index name.
_INDEXES = [
    ("ix_kinetics_source_calculation_calculation_id", "kinetics_source_calculation", "calculation_id"),
    ("ix_network_kinetics_solve_id", "network_kinetics", "solve_id"),
    ("ix_network_solve_channel_barrier_source_calculation_id", "network_solve_channel_barrier", "source_calculation_id"),
    ("ix_network_solve_network_id", "network_solve", "network_id"),
    ("ix_network_solve_source_calculation_calculation_id", "network_solve_source_calculation", "calculation_id"),
    ("ix_network_solve_state_energy_source_calculation_id", "network_solve_state_energy", "source_calculation_id"),
    ("ix_nsse_source_calculation_id", "network_solve_state_energy_source", "calculation_id"),
    ("ix_statmech_source_calculation_calculation_id", "statmech_source_calculation", "calculation_id"),
    ("ix_thermo_source_calculation_calculation_id", "thermo_source_calculation", "calculation_id"),
    ("ix_transport_source_calculation_calculation_id", "transport_source_calculation", "calculation_id"),
]


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _labels(engine) -> list[str]:
    with engine.connect() as conn:
        return list(
            conn.execute(
                text(
                    "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid "
                    "WHERE t.typname = 'record_review_event_kind' ORDER BY e.enumsortorder"
                )
            ).scalars()
        )


def _indexes(engine) -> list[tuple[str, str, str]]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT i.relname, t.relname, a.attname FROM pg_index x "
                "JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_class t ON t.oid = x.indrelid "
                "JOIN pg_attribute a ON a.attrelid = t.oid AND a.attnum = x.indkey[0] "
                "WHERE x.indnatts = 1 AND i.relname = ANY(:names) ORDER BY i.relname"
            ),
            {"names": [name for name, _, _ in _INDEXES]},
        ).all()
    return [tuple(row) for row in rows]


def _event_kinds(engine) -> list[str]:
    with engine.connect() as conn:
        return list(conn.execute(text("SELECT event_kind::text FROM record_review_event ORDER BY id")).scalars())


def test_the_revision_sits_on_the_previous_revision():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_upgrade_adds_the_value_and_indexes_and_downgrade_removes_them_keeping_other_events(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", PREVIOUS, env)
    assert _labels(engine) == ["created", "status_change"]
    assert _indexes(engine) == []
    with engine.begin() as conn:
        review_id = conn.execute(text(_INSERT_REVIEW)).scalar_one()
        conn.execute(text(_INSERT_EVENT), {"r": review_id, "kind": "created", "status": "not_reviewed"})

    _alembic("upgrade", REVISION, env)
    assert _labels(engine) == ["created", "status_change", "basis_change"]
    assert _indexes(engine) == _INDEXES
    assert _event_kinds(engine) == ["created"]

    _alembic("downgrade", PREVIOUS, env)
    assert _labels(engine) == ["created", "status_change"]
    assert _indexes(engine) == []
    assert _event_kinds(engine) == ["created"]
    with engine.connect() as conn:
        assert conn.execute(
            text(
                "SELECT udt_name FROM information_schema.columns "
                "WHERE table_name = 'record_review_event' AND column_name = 'event_kind'"
            )
        ).scalar_one() == "record_review_event_kind"
        assert conn.execute(text("SELECT count(*) FROM pg_type WHERE typname = 'record_review_event_kind_old'")).scalar_one() == 0
        # The table is still append-only after the column was rebuilt.
        assert conn.execute(
            text("SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_append_only_record_review_event'")
        ).scalar_one() == 1
    with engine.begin() as conn, pytest.raises(Exception, match="append-only|cannot be"):
        conn.execute(text("UPDATE record_review_event SET reason = 'changed'"))

    _alembic("upgrade", REVISION, env)
    assert _labels(engine) == ["created", "status_change", "basis_change"]
    assert _indexes(engine) == _INDEXES


def test_downgrade_stops_while_a_basis_change_event_exists(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        review_id = conn.execute(text(_INSERT_REVIEW)).scalar_one()
        conn.execute(text(_INSERT_EVENT), {"r": review_id, "kind": "created", "status": "not_reviewed"})
        conn.execute(
            text(
                "INSERT INTO record_review_event (record_review_id, event_kind, details_json) VALUES "
                "(:r, 'basis_change', '{\"from_basis\": \"calculations\", \"to_basis\": \"none\"}')"
            ),
            {"r": review_id},
        )

    with pytest.raises(subprocess.CalledProcessError) as stopped:
        _alembic("downgrade", PREVIOUS, env)

    assert "1 record_review_event row(s) of kind 'basis_change' exist" in (stopped.value.stderr or "") + (
        stopped.value.stdout or ""
    )
    assert _labels(engine) == ["created", "status_change", "basis_change"]
    assert _indexes(engine) == _INDEXES
    assert _event_kinds(engine) == ["created", "basis_change"]
