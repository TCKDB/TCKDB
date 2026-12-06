"""The revision adds the stored outcome of a scientific check to ``record_machine_review``."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.db._migration_chain import script_directory
from tests.db._resonance_seed import _alembic, scratch_database

REVISION = "d7a1c5e9b3f4"
PREVIOUS = "c4e8a1d6b3f7"


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _insert(conn, *, provider, outcome, code):
    conn.execute(
        text(
            "INSERT INTO record_machine_review (record_type, record_id, status, findings_json, model, provider, "
            "context_hash, context_schema_version, prompt_name, prompt_version, rubric_name, rubric_version, "
            "reviewed_at, check_outcome, check_code) VALUES (CAST('thermo' AS submission_record_type), 1, "
            "CAST('machine_screened_pass' AS machine_review_status), '[]'::jsonb, 'gibbs_self_consistency', :p, "
            "repeat('0', 64), 1, 'gibbs_self_consistency', 1, 'gibbs_self_consistency', 1, now(), "
            "CAST(:o AS scientific_check_outcome), :c)"
        ),
        {"p": provider, "o": outcome, "c": code},
    )


def test_the_revision_follows_the_previous_head() -> None:
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_the_columns_accept_a_stored_outcome_and_refuse_half_of_one(scratch_db) -> None:
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        _insert(conn, provider="tckdb.scientific_checks", outcome="finding", code="wide_basin")
        _insert(conn, provider="tckdb.scientific_checks", outcome=None, code=None)
    for provider, outcome, code in (
        ("tckdb.scientific_checks", "passed", None),
        ("tckdb.scientific_checks", None, "wide_basin"),
        ("machine_review", "passed", "no_conflict_found"),
    ):
        with pytest.raises(IntegrityError), engine.begin() as conn:
            _insert(conn, provider=provider, outcome=outcome, code=code)


def test_the_revision_downgrades_and_upgrades_again(scratch_db) -> None:
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    _alembic("downgrade", PREVIOUS, env)
    with engine.connect() as conn:
        assert conn.scalar(
            text("SELECT count(*) FROM information_schema.columns WHERE table_name = 'record_machine_review' "
                 "AND column_name IN ('check_outcome', 'check_code')")
        ) == 0
        assert conn.scalar(text("SELECT count(*) FROM pg_type WHERE typname = 'scientific_check_outcome'")) == 0
    _alembic("upgrade", REVISION, env)
