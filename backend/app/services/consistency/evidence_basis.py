"""Stored evidence basis against the basis derived from the rows as they are now.

Reads every product record in batches, derives its basis and compares it with
``record_review.evidence_basis``. It writes nothing and records no machine
review: a difference is a fact about the stored stamp, not about the science.

:func:`restamp_evidence_basis` is the repair: it stamps the rows the comparison
reports as ``not_yet_stamped`` or ``stale``, through the same recheck a write
path runs.

Four outcomes besides agreement, kept apart because they call for different
work:

``no_review_row``
    The record has no ``record_review`` row, so there is nowhere to stamp.
``not_yet_stamped``
    The review row exists and its basis is NULL.
``stale``
    A basis is stored and the derived one differs.
``approved_basis_lost``
    The record is approved and the derived basis is not one a record can be
    approved on. The repair does not stamp such a row; a curator moves the
    record out of ``approved`` first.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.models.common import EvidenceBasis, SubmissionRecordType
from app.services.evidence_basis import APPROVABLE_BASES, PRODUCT_RECORD_TYPES, ApprovedBasisLoss, derive_basis
from app.services.evidence_basis_recheck import BasisTransition, recheck_records

NO_REVIEW_ROW = "no_review_row"
NOT_YET_STAMPED = "not_yet_stamped"
STALE = "stale"
APPROVED_BASIS_LOST = "approved_basis_lost"

_TABLES: dict[SubmissionRecordType, str] = {
    SubmissionRecordType.statmech: "statmech",
    SubmissionRecordType.thermo: "thermo",
    SubmissionRecordType.kinetics: "kinetics",
    SubmissionRecordType.transport: "transport",
    SubmissionRecordType.network_solve: "network_solve",
}

_BATCH_SQL = """
SELECT p.id AS id, r.id IS NOT NULL AS has_review, r.evidence_basis::text AS stored,
       COALESCE(r.status = 'approved', false) AS approved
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
            APPROVED_BASIS_LOST: len(self.of_state(APPROVED_BASIS_LOST)),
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


def _wanted(record_types: Iterable[SubmissionRecordType] | None, batch_size: int) -> list[SubmissionRecordType]:
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    wanted = sorted(PRODUCT_RECORD_TYPES if record_types is None else set(record_types), key=lambda t: t.value)
    unknown = [record_type.value for record_type in wanted if record_type not in PRODUCT_RECORD_TYPES]
    if unknown:
        raise ValueError(f"record types without an evidence basis: {', '.join(unknown)}")
    return wanted


def compare_evidence_basis(
    session: Session,
    *,
    record_types: Iterable[SubmissionRecordType] | None = None,
    batch_size: int = 1000,
) -> BasisReport:
    """Compare stored and derived basis for every record of the given product types.

    :raises ValueError: a requested type carries no evidence basis, or ``batch_size`` is below 1.
    """
    wanted = _wanted(record_types, batch_size)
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
                    if row.approved and now not in APPROVABLE_BASES:
                        state = APPROVED_BASIS_LOST
                    elif not row.has_review:
                        state = NO_REVIEW_ROW
                    elif stored is None:
                        state = NOT_YET_STAMPED
                    else:
                        state = STALE
                    report.differences.append(BasisDifference(record_type, row.id, state, stored, now))
    return report


#: How a first stamp's missing old value is written in a ``from->to`` key.
UNSTAMPED = "unstamped"


@dataclass
class RestampReport:
    """Outcome of one repair run."""

    #: Record type -> ``from->to`` -> number of review rows moved; ``from`` is ``unstamped`` for a first stamp.
    transitions: dict[str, Counter[str]] = field(default_factory=dict)
    #: Record type -> review rows derived, moved or not.
    rechecked: Counter[str] = field(default_factory=Counter)
    #: Record type -> records with no review row, left alone.
    no_review_row: Counter[str] = field(default_factory=Counter)
    #: Record type -> approved review rows whose derived basis is not approvable, left alone.
    approved_basis_lost: Counter[str] = field(default_factory=Counter)

    def add(self, transition: BasisTransition) -> None:
        stored = transition.stored.value if transition.stored is not None else UNSTAMPED
        by_type = self.transitions.setdefault(transition.record_type.value, Counter())
        by_type[f"{stored}->{transition.derived.value}"] += 1

    def as_dict(self) -> dict:
        types = sorted(
            set(self.rechecked) | set(self.no_review_row) | set(self.transitions) | set(self.approved_basis_lost)
        )
        first = f"{UNSTAMPED}->"
        return {
            "by_record_type": {
                name: {
                    "rechecked": self.rechecked[name],
                    "stamped": sum(n for key, n in self.transitions.get(name, {}).items() if key.startswith(first)),
                    "changed": sum(n for key, n in self.transitions.get(name, {}).items() if not key.startswith(first)),
                    NO_REVIEW_ROW: self.no_review_row[name],
                    APPROVED_BASIS_LOST: self.approved_basis_lost[name],
                }
                for name in types
            },
            "by_transition": {name: dict(sorted(self.transitions[name].items())) for name in sorted(self.transitions)},
        }


def restamp_evidence_basis(
    session: Session,
    *,
    record_types: Iterable[SubmissionRecordType] | None = None,
    batch_size: int = 1000,
    after_batch: Callable[[], None] | None = None,
) -> RestampReport:
    """Derive and stamp the basis of every record of the given product types that has a review row.

    One batch of at most ``batch_size`` records is locked and stamped at a
    time; ``after_batch`` runs after each (a commit, to release its locks). A
    NULL value is stamped with no event; a different stored value is replaced
    and gets its ``basis_change`` event. Review statuses are not changed. An
    approved row whose derived basis is not approvable is counted and left as
    it is.

    :raises ValueError: a requested type carries no evidence basis, or ``batch_size`` is below 1.
    """
    report = RestampReport()
    for record_type in _wanted(record_types, batch_size):
        for rows in _batches(session, record_type, batch_size):
            reviewed = [row.id for row in rows if row.has_review]
            report.rechecked[record_type.value] += len(reviewed)
            report.no_review_row[record_type.value] += len(rows) - len(reviewed)
            transitions: list[BasisTransition] = []
            losses: list[ApprovedBasisLoss] = []
            recheck_records(session, {record_type: reviewed}, transitions=transitions, losses=losses)
            report.approved_basis_lost[record_type.value] += len(losses)
            for transition in transitions:
                report.add(transition)
            if after_batch is not None:
                after_batch()
    return report
