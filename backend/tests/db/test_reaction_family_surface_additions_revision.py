"""``b6d1f3a8c2e5`` seeds the nine surface families RMG lists and the table did not, and drops them only when unused."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from tckdb_schemas.reaction_family import CANONICAL_REACTION_FAMILIES, TCKDB_REACTION_FAMILIES

from tests.db._resonance_seed import _alembic, scratch_database

REVISION = "b6d1f3a8c2e5"
PREVIOUS = "e8c4a2f6d1b7"
#: The list as of this revision: the names later revisions add are not in it.
LISTED = CANONICAL_REACTION_FAMILIES - TCKDB_REACTION_FAMILIES

ADDED = {
    "Surface_Abstraction_Charge_Separation",
    "Surface_Abstraction_Charge_Single",
    "Surface_Abstraction_vdWBidentate_Beta",
    "Surface_Dissociation_Charge_Separation",
    "Surface_Dissociation_Charge_Single",
    "Surface_Dissociation_vdWBidentate",
    "Surface_Dissociation_vdWBidentate_Beta",
    "Surface_Dissociation_vdW_to_vdWBidentate",
    "Surface_Monodentate_to_vdWBidentate",
}


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        engine, env = value
        _alembic("upgrade", PREVIOUS, env)
        yield value


def _names(engine) -> set[str]:
    with engine.connect() as conn:
        return {row[0] for row in conn.execute(text("SELECT name FROM reaction_family"))}


def test_the_table_before_the_revision_lacks_exactly_the_added_names(scratch_db):
    engine, _ = scratch_db
    assert _names(engine) == LISTED - ADDED


def test_upgrade_adds_the_nine_and_the_table_then_equals_the_canonical_list(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    assert _names(engine) == LISTED
    assert len(LISTED) == 134


def test_upgrade_keeps_a_row_that_is_already_there_and_adds_each_name_once(scratch_db):
    engine, env = scratch_db
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO reaction_family (name) VALUES ('Surface_Dissociation_vdWBidentate')"))
        before = conn.scalar(text("SELECT id FROM reaction_family WHERE name = 'Surface_Dissociation_vdWBidentate'"))
    _alembic("upgrade", REVISION, env)
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT id, name FROM reaction_family WHERE name = ANY(:n)"), {"n": sorted(ADDED)}).all()
    assert len(rows) == 9
    assert {row.id for row in rows if row.name == "Surface_Dissociation_vdWBidentate"} == {before}


def test_downgrade_removes_the_nine_and_nothing_else(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    _alembic("downgrade", PREVIOUS, env)
    assert _names(engine) == LISTED - ADDED


def test_downgrade_stops_and_changes_nothing_while_a_reaction_entry_uses_an_added_family(scratch_db):
    engine, env = scratch_db
    _alembic("upgrade", REVISION, env)
    with engine.begin() as conn:
        reaction = conn.scalar(text("INSERT INTO chem_reaction (stoichiometry_hash) VALUES (repeat('a', 64)) RETURNING id"))
        conn.execute(
            text(
                "INSERT INTO reaction_entry (reaction_id, reaction_family_id) VALUES "
                "(:r, (SELECT id FROM reaction_family WHERE name = 'Surface_Dissociation_Charge_Single'))"
            ),
            {"r": reaction},
        )
    done = _alembic("downgrade", PREVIOUS, env, check=False)
    assert done.returncode != 0
    assert "Nothing was changed" in done.stderr
    assert _names(engine) == LISTED
