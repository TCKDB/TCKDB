"""The ``scf.level_shift`` revision's downgrade works on a database that holds approved calculations."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from uuid import uuid4

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

from app.db.models.app_user import AppUser
from app.db.models.common import AppUserRole, RecordReviewStatus, SubmissionRecordType
from app.services.record_review import ensure_record_review, set_record_review_status
from tests.db._migration_chain import script_directory
from tests.services.scientific_read._factories import (
    make_calculation,
    make_species,
    make_species_entry,
    next_inchi_key,
)

REVISION = "b5c9e3a7d1f6"
PREVIOUS = "9a4e6c2b8d13"

_INSERT_PARAMETER = (
    "INSERT INTO calculation_parameter (calculation_id, raw_key, canonical_key, raw_value, canonical_value, "
    "source, artifact_kind, statement_kind) "
    "VALUES (:calc, 'Level shifts', 'scf.level_shift', 'closed=-0.6', 'closed=-0.6', "
    "'parser', 'output_log', 'reported')"
)


def _revision_module():
    path = Path(script_directory().get_revision(REVISION).path)
    spec = importlib.util.spec_from_file_location("scf_level_shift_revision", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _calculation_with_row(session, tag: str, *, approved: bool) -> int:
    species = make_species(session, inchi_key=next_inchi_key(f"LVL{tag}"))
    entry = make_species_entry(session, species)
    calculation = make_calculation(session, species_entry_id=entry.id)
    session.execute(text(_INSERT_PARAMETER), {"calc": calculation.id})
    if approved:
        actor = AppUser(username=f"level-shift-{uuid4().hex[:8]}", role=AppUserRole.curator)
        session.add(actor)
        session.flush()
        ensure_record_review(session, record_type=SubmissionRecordType.calculation, record_id=calculation.id)
        review = set_record_review_status(
            session,
            record_type=SubmissionRecordType.calculation,
            record_id=calculation.id,
            status=RecordReviewStatus.approved,
            actor=actor,
        )
        assert review.first_approved_at is not None
    return calculation.id


def test_the_revision_sits_on_the_previous_revision():
    assert script_directory().get_revision(REVISION).down_revision == PREVIOUS


def test_downgrade_clears_an_approved_calculations_row_and_deletes_an_unapproved_one(db_session):
    approved = _calculation_with_row(db_session, "APR", approved=True)
    unapproved = _calculation_with_row(db_session, "UNA", approved=False)

    with Operations.context(MigrationContext.configure(db_session.connection())):
        _revision_module().downgrade()

    rows = db_session.execute(
        text(
            "SELECT calculation_id, raw_key, raw_value, canonical_key, canonical_value FROM calculation_parameter "
            "WHERE calculation_id IN (:a, :u) ORDER BY calculation_id"
        ),
        {"a": approved, "u": unapproved},
    ).all()
    assert [tuple(row) for row in rows] == [(approved, "Level shifts", "closed=-0.6", None, None)]
    vocabulary = text("SELECT count(*) FROM calculation_parameter_vocab WHERE canonical_key = 'scf.level_shift'")
    assert db_session.scalar(vocabulary) == 0
    recorded = db_session.execute(
        text(
            "SELECT record_id, target_table, changed_columns FROM accepted_science_repair_change "
            "WHERE target_table = 'calculation_parameter'"
        )
    ).all()
    assert [(row[0], row[1], sorted(row[2])) for row in recorded] == [
        (approved, "calculation_parameter", ["canonical_key", "canonical_value"])
    ]
