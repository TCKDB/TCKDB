"""The statements ``identity_records_in_use`` issues read the indexes of the columns they filter.

The statements are captured as the lookup issues them, on a world with a thermo deposit and a kinetics deposit, and
each is planned with sequential scans disabled: a column without an index then shows as a ``Seq Scan`` on its table.
"""

from __future__ import annotations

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


def test_the_lookup_reads_an_index_of_every_column_it_filters_on_the_tables_it_reaches(client, db_session):
    thermo = _upload(client, THERMO, _thermo_payload())
    kinetics = _upload(client, KINETICS, _standalone(determination=_determination("set-A")))
    statements = _lookup_statements(db_session, [thermo["submission_id"], kinetics["submission_id"]])
    assert statements, "the lookup issued no statement"

    connection = db_session.connection()
    connection.execute(text("SET LOCAL enable_seqscan = off"))
    plans = []
    for statement, parameters in statements:
        plans.append("\n".join(row[0] for row in connection.exec_driver_sql("EXPLAIN " + statement, parameters)))
    everything = "\n".join(plans)

    for table, column in INDEXED:
        assert f"ix_{table}_{column}" in everything, (table, column, everything)
        assert f"Seq Scan on {table} " not in everything, (table, column, everything)
