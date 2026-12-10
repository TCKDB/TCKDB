"""The statements ``identity_records_in_use`` issues read the indexes of the columns they filter.

The statements are captured as the lookup issues them, on a world with a thermo deposit and a kinetics deposit, and
each is planned with sequential scans disabled. A filtered column passes when an index leads with that column, the plans
reach its table through an index, and none scans the table sequentially. Which index the planner picks depends on table
statistics, so no index is named.
"""

from __future__ import annotations

import re

from sqlalchemy import event, select, text

from app.db.models.common import SubmissionRecordType
from app.db.models.submission import SubmissionRecordLink
from app.services.identity_dependents import identity_records_in_use
from app.services.record_review import RecordRef
from tests.api.test_api_kinetics_declarations import _determination, _standalone
from tests.api.test_api_provenance_warnings import _thermo_payload
from tests.api.test_api_submission_reject_shared_records import KINETICS, THERMO, _upload

INDEXED = (
    ("thermo", "species_entry_id"),
    ("statmech", "species_entry_id"),
    ("transport", "species_entry_id"),
    ("kinetics", "reaction_entry_id"),
    ("reaction_entry_structure_participant", "species_entry_id"),
)


def _lookup_statements(db_session, submission_ids: list[int]) -> list[tuple[str, object]]:
    captured: list[tuple[str, object]] = []

    def capture(_conn, _cursor, statement, parameters, _context, _executemany):
        if statement.lstrip().upper().startswith("SELECT"):
            captured.append((statement, parameters))

    connection = db_session.connection()
    for submission_id in submission_ids:
        links = db_session.scalars(
            select(SubmissionRecordLink).where(
                SubmissionRecordLink.submission_id == submission_id,
                SubmissionRecordLink.record_type != SubmissionRecordType.artifact,
            )
        ).all()
        targets = [RecordRef(record_type=link.record_type, record_id=link.record_id) for link in links]
        event.listen(connection, "before_cursor_execute", capture)
        try:
            identity_records_in_use(db_session, submission_id=submission_id, targets=targets)
        finally:
            event.remove(connection, "before_cursor_execute", capture)
    return captured


def _plans(client, db_session) -> str:
    thermo = _upload(client, THERMO, _thermo_payload())
    kinetics = _upload(client, KINETICS, _standalone(determination=_determination("set-A")))
    statements = _lookup_statements(db_session, [thermo["submission_id"], kinetics["submission_id"]])
    assert statements, "the lookup issued no statement"

    connection = db_session.connection()
    connection.execute(text("SET LOCAL enable_seqscan = off"))
    plans = []
    for statement, parameters in statements:
        plans.append("\n".join(row[0] for row in connection.exec_driver_sql("EXPLAIN " + statement, parameters)))
    return "\n".join(plans)


def _leading_indexes(connection, table: str, column: str) -> set[str]:
    rows = connection.execute(
        text(
            "SELECT i.relname FROM pg_index x"
            " JOIN pg_class i ON i.oid = x.indexrelid"
            " JOIN pg_attribute a ON a.attrelid = x.indrelid AND a.attnum = x.indkey[0]"
            " WHERE x.indrelid = to_regclass(:table) AND a.attname = :column AND x.indpred IS NULL"
        ),
        {"table": table, "column": column},
    )
    return {row[0] for row in rows}


def _problems(connection, plans: str) -> list[tuple[str, str, str]]:
    problems = []
    for table, column in INDEXED:
        if not _leading_indexes(connection, table, column):
            problems.append((table, column, "no index leads with the column"))
        if not re.search(rf"(Index Scan|Index Only Scan|Bitmap Heap Scan)( using \S+)? on {table} ", plans):
            problems.append((table, column, "no plan reaches the table through an index"))
        if f"Seq Scan on {table} " in plans:
            problems.append((table, column, "a plan scans the table sequentially"))
    return problems


def test_the_lookup_reads_an_index_of_every_column_it_filters_on_the_tables_it_reaches(client, db_session):
    plans = _plans(client, db_session)
    assert _problems(db_session.connection(), plans) == [], plans


def test_a_column_left_without_a_leading_index_is_reported(client, db_session):
    connection = db_session.connection()
    for name in _leading_indexes(connection, "transport", "species_entry_id"):
        owner = connection.execute(
            text(
                "SELECT conname FROM pg_constraint WHERE conindid = to_regclass(:name) AND conrelid = 'transport'::regclass"
            ),
            {"name": name},
        ).scalar()
        if owner is None:
            connection.execute(text(f'DROP INDEX "{name}"'))
        else:
            connection.execute(text(f'ALTER TABLE transport DROP CONSTRAINT "{owner}"'))
    assert not _leading_indexes(connection, "transport", "species_entry_id")

    problems = _problems(connection, _plans(client, db_session))
    assert ("transport", "species_entry_id", "no index leads with the column") in problems
