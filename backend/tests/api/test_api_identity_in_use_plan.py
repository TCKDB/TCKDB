"""The statements ``identity_records_in_use`` issues read the indexes of the columns they filter.

The statements are captured as the lookup issues them, on a world with a thermo deposit and a kinetics deposit. The
size estimate of the tables is raised to a realistic one, and the statements are planned with
``EXPLAIN (FORMAT JSON)`` and sequential scans disabled. For each (table, column) in ``INDEXED`` the test requires:

* an index on the table leads with the column (catalog);
* some plan node reads such an index on that table with the column in its ``Index Cond`` (an Index Scan, an Index Only
  Scan, or the Bitmap Index Scan under a Bitmap Heap Scan).

No index is named: which one the planner picks varies with statistics. The size estimate is written to ``pg_class``
(rolled back with the test), so the test needs a superuser connection. Companion tests show each check goes red: the
column rewritten to ``(column + 0)`` in the captured statements, and the leading index dropped.
"""

from __future__ import annotations

import json
import re

import pytest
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


def _pin_statistics(connection) -> None:
    """Plan as if the tables were large enough for an equality condition to beat a full primary-key scan."""
    tables = sorted({table for table, _ in INDEXED})
    connection.execute(
        text(
            "UPDATE pg_class SET reltuples = 1000000, relpages = 1 WHERE oid = ANY(SELECT to_regclass(t) FROM unnest(CAST(:tables AS text[])) AS t)"
        ),
        {"tables": tables},
    )


@pytest.fixture
def statements(client, db_session) -> list[tuple[str, object]]:
    thermo = _upload(client, THERMO, _thermo_payload())
    kinetics = _upload(client, KINETICS, _standalone(determination=_determination("set-A")))
    captured = _lookup_statements(db_session, [thermo["submission_id"], kinetics["submission_id"]])
    assert captured, "the lookup issued no statement"
    _pin_statistics(db_session.connection())
    return captured


def _plans(connection, statements: list[tuple[str, object]]) -> list[dict]:
    connection.execute(text("SET LOCAL enable_seqscan = off"))
    plans = []
    for statement, parameters in statements:
        (row,) = connection.exec_driver_sql("EXPLAIN (FORMAT JSON) " + statement, parameters)
        document = json.loads(row[0]) if isinstance(row[0], str) else row[0]
        plans.append(document[0]["Plan"])
    return plans


def _index_reads(node: dict, heap: str | None = None):
    """Yield (table, index, condition) for every index read in a plan tree."""
    kind = node["Node Type"]
    if kind == "Bitmap Heap Scan":
        heap = node["Relation Name"]
    if kind in ("Index Scan", "Index Only Scan"):
        yield node["Relation Name"], node["Index Name"], node.get("Index Cond", "")
    elif kind == "Bitmap Index Scan":
        yield heap, node["Index Name"], node.get("Index Cond", "")
    for child in node.get("Plans", []):
        yield from _index_reads(child, heap)


def _leading_indexes(connection, table: str, column: str) -> set[str]:
    rows = connection.execute(
        text(
            "SELECT i.relname FROM pg_index x"
            " JOIN pg_class i ON i.oid = x.indexrelid"
            " JOIN pg_attribute a ON a.attrelid = x.indrelid AND a.attnum = x.indkey[0]"
            " WHERE x.indrelid = to_regclass(:table) AND a.attname = :column"
            " AND x.indpred IS NULL AND x.indisvalid"
        ),
        {"table": table, "column": column},
    )
    return {row[0] for row in rows}


def _problems(connection, statements: list[tuple[str, object]]) -> list[tuple[str, str, str]]:
    assert INDEXED
    reads = [read for plan in _plans(connection, statements) for read in _index_reads(plan)]
    problems = []
    for table, column in INDEXED:
        leading = _leading_indexes(connection, table, column)
        if not leading:
            problems.append((table, column, "no index leads with the column"))
        if not any(
            relation == table and index in leading and re.search(rf"\b{column}\b", condition)
            for relation, index, condition in reads
        ):
            problems.append((table, column, "no plan reads an index leading with the column"))
    return problems


def _without_index_use(statements: list[tuple[str, object]], table: str, column: str):
    pattern = re.compile(rf"\b{table}(?:_\d+)?\.{column}\b")
    rewritten = [
        (pattern.sub(lambda m: f"({m.group(0)} + 0)", statement), parameters) for statement, parameters in statements
    ]
    assert any(new != old for (new, _), (old, _) in zip(rewritten, statements, strict=True)), (table, column)
    return rewritten


def test_the_lookup_reads_an_index_of_every_column_it_filters_on_the_tables_it_reaches(db_session, statements):
    assert _problems(db_session.connection(), statements) == []


@pytest.mark.parametrize(("table", "column"), INDEXED, ids=[f"{table}.{column}" for table, column in INDEXED])
def test_a_filter_that_cannot_use_the_index_is_reported_for_that_column_only(db_session, statements, table, column):
    rewritten = _without_index_use(statements, table, column)
    assert _problems(db_session.connection(), rewritten) == [
        (table, column, "no plan reads an index leading with the column")
    ]


def test_a_column_left_without_a_leading_index_is_reported(db_session, statements):
    connection = db_session.connection()
    for name in _leading_indexes(connection, "transport", "species_entry_id"):
        connection.execute(text(f'DROP INDEX "{name}"'))
    assert not _leading_indexes(connection, "transport", "species_entry_id")

    problems = _problems(connection, statements)
    assert ("transport", "species_entry_id", "no index leads with the column") in problems
