"""Stored evidence basis against the basis derived from the rows as they are now.

Reads every product record in batches, derives its basis and compares it with
``record_review.evidence_basis``. It writes nothing and records no machine
review: a difference is a fact about the stored stamp, not about the science.

Three outcomes besides agreement, kept apart because they call for different
work:

``no_review_row``
    The record has no ``record_review`` row, so there is nowhere to stamp.
``not_yet_stamped``
    The review row exists and its basis is NULL.
``stale``
    A basis is stored and the derived one differs.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.models.common import EvidenceBasis, SubmissionRecordType
from app.services.evidence_basis import PRODUCT_RECORD_TYPES, derive_basis

NO_REVIEW_ROW = "no_review_row"
NOT_YET_STAMPED = "not_yet_stamped"
STALE = "stale"

_TABLES: dict[SubmissionRecordType, str] = {
    SubmissionRecordType.statmech: "statmech",
    SubmissionRecordType.thermo: "thermo",
    SubmissionRecordType.kinetics: "kinetics",
    SubmissionRecordType.transport: "transport",
    SubmissionRecordType.network_solve: "network_solve",
}

_BATCH_SQL = """
SELECT p.id AS id, r.id IS NOT NULL AS has_review, r.evidence_basis::text AS stored
FROM {table} p
LEFT JOIN record_review r
  ON r.record_type = CAST(:record_type AS submission_record_type) AND r.record_id = p.id
WHERE p.id > :after
ORDER BY p.id
LIMIT :batch
"""


@dataclass(frozen=True)
class BasisDifference:
    """One record whose stored basis is absent or differs from the derived one."""

    record_type: SubmissionRecordType
    record_id: int
    state: str
    stored: EvidenceBasis | None
    derived: EvidenceBasis


@dataclass
class BasisReport:
    """Outcome of one comparison run."""

    checked: int = 0
    agreeing: int = 0
    differences: list[BasisDifference] = field(default_factory=list)

    def of_state(self, state: str) -> list[BasisDifference]:
        return [difference for difference in self.differences if difference.state == state]

    def counts(self) -> dict[str, int]:
        return {
            "checked": self.checked,
            "agreeing": self.agreeing,
            NO_REVIEW_ROW: len(self.of_state(NO_REVIEW_ROW)),
            NOT_YET_STAMPED: len(self.of_state(NOT_YET_STAMPED)),
            STALE: len(self.of_state(STALE)),
        }


def _batches(session: Session, record_type: SubmissionRecordType, batch_size: int) -> Iterator[list]:
    statement = text(_BATCH_SQL.format(table=_TABLES[record_type]))
    after = 0
    while True:
        rows = session.execute(
            statement, {"record_type": record_type.value, "after": after, "batch": batch_size}
        ).all()
        if not rows:
            return
        yield list(rows)
        after = rows[-1].id


def compare_evidence_basis(
    session: Session,
    *,
    record_types: Iterable[SubmissionRecordType] | None = None,
    batch_size: int = 1000,
) -> BasisReport:
    """Compare stored and derived basis for every record of the given product types.

    :raises ValueError: a requested type carries no evidence basis, or ``batch_size`` is below 1.
    """
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    wanted = sorted(PRODUCT_RECORD_TYPES if record_types is None else set(record_types), key=lambda t: t.value)
    unknown = [record_type.value for record_type in wanted if record_type not in PRODUCT_RECORD_TYPES]
    if unknown:
        raise ValueError(f"record types without an evidence basis: {', '.join(unknown)}")
    report = BasisReport()
    with session.no_autoflush:
        for record_type in wanted:
            for rows in _batches(session, record_type, batch_size):
                derived = derive_basis(session, record_type, [row.id for row in rows])
                for row in rows:
                    report.checked += 1
                    stored = EvidenceBasis(row.stored) if row.stored is not None else None
                    now = derived[row.id]
                    if stored is now:
                        report.agreeing += 1
                        continue
                    if not row.has_review:
                        state = NO_REVIEW_ROW
                    elif stored is None:
                        state = NOT_YET_STAMPED
                    else:
                        state = STALE
                    report.differences.append(BasisDifference(record_type, row.id, state, stored, now))
    return report
