"""Stamp every product review row and withdraw the approvals its evidence basis does not allow.

The data step of the revision that adds the two ``record_review`` checks
(a product row has a basis; an approved row has an approvable one), and the
read-only report ``scripts/check_evidence_basis.py --approval-preflight`` prints
before that revision is applied.

:func:`plan_backfill` reads; :func:`apply_backfill` writes what the plan holds:

* a review row of a product record whose stored basis is NULL or differs from
  the derived one is stamped. A first stamp leaves no event; a replaced value
  leaves a ``basis_change`` event. A row whose record no longer exists and that
  has no basis is stamped ``none``.
* an ``approved`` row whose basis is not approvable goes back to
  ``not_reviewed`` with a ``status_change`` event naming the revision and the
  basis. ``first_approved_at`` is not touched, so the product row stays frozen
  and the review history keeps the earlier approval.

No product row is written, so no accepted-science repair is declared.

A standing selection of such a record in a published dataset release stops the
plan from being applied: the release is withdrawn first.

Everything here is SQL text on the given session; no mapped class is loaded.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.models.common import EvidenceBasis, SubmissionRecordType
from app.services.evidence_basis import APPROVABLE_BASES, PRODUCT_RECORD_TYPES, derive_basis
from app.services.evidence_basis_recheck import calculations_read_by

#: ``details_json.cause`` of the status event a withdrawal writes.
WITHDRAWAL_CAUSE = "evidence_basis_not_approvable"

_TABLES: dict[SubmissionRecordType, str] = {
    SubmissionRecordType.statmech: "statmech",
    SubmissionRecordType.thermo: "thermo",
    SubmissionRecordType.kinetics: "kinetics",
    SubmissionRecordType.transport: "transport",
    SubmissionRecordType.network_solve: "network_solve",
}

_REVIEWS = """
SELECT r.id, r.record_id, r.status::text AS status, r.evidence_basis::text AS stored, p.public_ref,
       p.id IS NOT NULL AS record_exists, r.first_approved_at IS NOT NULL AS was_approved
FROM record_review r
LEFT JOIN {table} p ON p.id = r.record_id
WHERE r.record_type = CAST(:record_type AS submission_record_type) AND r.id > :after
ORDER BY r.id
LIMIT :batch
"""

_WITHOUT_REVIEW = """
SELECT count(*) FROM {table} p
WHERE NOT EXISTS (SELECT 1 FROM record_review r
                  WHERE r.record_type = CAST(:record_type AS submission_record_type) AND r.record_id = p.id)
"""

# The standing selections of the given records: not a withdrawal, and not replaced by a later selection.
_SELECTIONS = text(
    "SELECT s.record_id, s.public_ref AS selection_ref, d.tag, d.public_ref AS release_ref, d.status::text AS status "
    "FROM release_selection s JOIN dataset_release d ON d.id = s.dataset_release_id "
    "WHERE s.record_type = CAST(:record_type AS submission_record_type) AND s.record_id = ANY(:ids) "
    "AND s.action <> 'withdraw' AND d.status IN ('draft', 'published') "
    "AND NOT EXISTS (SELECT 1 FROM release_selection n WHERE n.supersedes_selection_id = s.id) "
    "ORDER BY d.tag, s.public_ref"
)

# The records the given records superseded, each with its review status.
_SUPERSEDING = """
SELECT x.superseding_record_id AS withdrawn_id, x.superseded_record_id AS superseded_id, p.public_ref,
       r.status::text AS status
FROM scientific_record_supersession x
LEFT JOIN {table} p ON p.id = x.superseded_record_id
LEFT JOIN record_review r ON r.record_type = x.record_type AND r.record_id = x.superseded_record_id
WHERE x.record_type = CAST(:record_type AS submission_record_type) AND x.superseding_record_id = ANY(:ids)
ORDER BY x.id
"""

_STAMP = text(
    "UPDATE record_review r SET evidence_basis = CAST(v.basis AS evidence_basis_kind), basis_checked_at = :now "
    "FROM unnest(CAST(:ids AS bigint[]), CAST(:bases AS text[])) AS v(id, basis) WHERE r.id = v.id"
)

_BASIS_EVENT = text(
    "INSERT INTO record_review_event (record_review_id, event_kind, details_json) "
    "SELECT v.id, CAST('basis_change' AS record_review_event_kind), CAST(v.details AS jsonb) "
    "FROM unnest(CAST(:ids AS bigint[]), CAST(:details AS text[])) AS v(id, details) ORDER BY v.id"
)

_WITHDRAW = text(
    "UPDATE record_review SET status = CAST('not_reviewed' AS record_review_status), reviewed_by = NULL, "
    "reviewed_at = NULL WHERE id = ANY(:ids) AND status = 'approved'"
)

_STATUS_EVENT = text(
    "INSERT INTO record_review_event (record_review_id, event_kind, from_status, to_status, reason, details_json) "
    "SELECT v.id, CAST('status_change' AS record_review_event_kind), CAST('approved' AS record_review_status), "
    "CAST('not_reviewed' AS record_review_status), :reason, CAST(v.details AS jsonb) "
    "FROM unnest(CAST(:ids AS bigint[]), CAST(:details AS text[])) AS v(id, details) ORDER BY v.id"
)

_REASON = (
    "The record is not backed by calculations with output files for every required role, so its approval is withdrawn."
)


@dataclass(frozen=True)
class Stamp:
    """One review row whose stored basis is absent or differs from the derived one."""

    review_id: int
    record_type: SubmissionRecordType
    stored: EvidenceBasis | None
    derived: EvidenceBasis


#: What an operator can do about a selection that stops the plan.
BLOCKER_REMEDIES = (
    "withdraw each release; or, for a record whose evidence basis is 'calculations' and whose cited calculations "
    "are not approved, attach the missing output files to those calculations so its approval is kept. Output "
    "files cannot be attached to an approved calculation, and a record at 'none' or 'partial_calculations' cannot "
    "gain calculations while approved: for those, withdrawing the release is the only way"
)


@dataclass(frozen=True)
class Withdrawal:
    """One approved review row whose basis is not approvable. ``record_ref`` is None when the record is gone."""

    review_id: int
    record_type: SubmissionRecordType
    record_id: int
    record_ref: str | None
    basis: EvidenceBasis


@dataclass(frozen=True)
class ReleaseSelectionOfWithdrawn:
    """A standing selection, in a draft or published release, of a record whose approval is withdrawn."""

    release_tag: str
    release_ref: str
    release_status: str
    selection_ref: str
    record_type: SubmissionRecordType
    record_ref: str | None
    basis: EvidenceBasis
    #: The calculations the record's basis reads, and how many of them are approved.
    cited_calculations: int = 0
    approved_calculations: int = 0

    @property
    def calculations_note(self) -> str:
        """Whether the cited calculations are approved: output files can be attached only to calculations that are not."""
        if not self.cited_calculations:
            return "cites no calculation"
        return f"{self.approved_calculations} of {self.cited_calculations} cited calculations approved"


@dataclass(frozen=True)
class SupersedingPair:
    """A record whose approval is withdrawn and the record it superseded, which no approved record then replaces."""

    record_type: SubmissionRecordType
    withdrawn_ref: str | None
    superseded_ref: str | None
    superseded_status: str | None
    superseded_basis: EvidenceBasis | None


@dataclass
class BackfillPlan:
    """What :func:`apply_backfill` would write, and what stops it."""

    stamps: list[Stamp] = field(default_factory=list)
    withdrawals: list[Withdrawal] = field(default_factory=list)
    selections: list[ReleaseSelectionOfWithdrawn] = field(default_factory=list)
    #: Record type -> review rows read.
    review_rows: Counter[str] = field(default_factory=Counter)
    #: Record type -> review rows whose record no longer exists.
    record_missing: Counter[str] = field(default_factory=Counter)
    #: Record type -> records with no review row; they are not given one.
    without_review_row: Counter[str] = field(default_factory=Counter)
    #: Withdrawals of a record that superseded another, with the record superseded.
    superseding: list[SupersedingPair] = field(default_factory=list)
    #: Record type -> rows approved once, under review now, whose basis is not approvable. They are not changed.
    lapsed: Counter[str] = field(default_factory=Counter)

    @property
    def blockers(self) -> list[ReleaseSelectionOfWithdrawn]:
        """The selections that stop the plan: those of a published release."""
        return [selection for selection in self.selections if selection.release_status == "published"]

    def blocker_lines(self) -> list[str]:
        return [
            f"release {blocker.release_tag} ({blocker.release_ref}) selects {blocker.record_type.value} "
            f"{blocker.record_ref} (evidence basis {blocker.basis.value}; {blocker.calculations_note}) "
            f"in {blocker.selection_ref}"
            for blocker in self.blockers
        ]

    def summary(self, *, listed: bool = False) -> dict:
        """Counts by record type; with ``listed`` every withdrawal and selection by public ref."""
        by_type: dict[str, dict] = {}
        for record_type in sorted(PRODUCT_RECORD_TYPES, key=lambda kind: kind.value):
            name = record_type.value
            stamps = [stamp for stamp in self.stamps if stamp.record_type is record_type]
            withdrawals = [row for row in self.withdrawals if row.record_type is record_type]
            by_type[name] = {
                "review_rows": self.review_rows[name],
                "first_stamps": sum(1 for stamp in stamps if stamp.stored is None),
                "changed_stamps": sum(1 for stamp in stamps if stamp.stored is not None),
                "approvals_withdrawn": len(withdrawals),
                "approvals_withdrawn_by_basis": dict(sorted(Counter(row.basis.value for row in withdrawals).items())),
                "withdrawn_records_that_supersede_another": sum(
                    1 for pair in self.superseding if pair.record_type is record_type
                ),
                "under_review_after_an_approval_and_not_approvable": self.lapsed[name],
                "review_rows_without_a_record": self.record_missing[name],
                "records_without_a_review_row": self.without_review_row[name],
            }
        out: dict = {
            "by_record_type": by_type,
            "approvals_withdrawn": len(self.withdrawals),
            "published_release_selections": len(self.blockers),
            "draft_release_selections": len(self.selections) - len(self.blockers),
            "can_apply": not self.blockers,
        }
        if self.blockers:
            out["published_release_selection_remedies"] = BLOCKER_REMEDIES
        if listed:
            out["withdrawals"] = [
                {"record_type": row.record_type.value, "record_ref": row.record_ref, "evidence_basis": row.basis.value}
                for row in self.withdrawals
            ]
            out["superseding_pairs"] = [
                {
                    "record_type": pair.record_type.value,
                    "withdrawn_record_ref": pair.withdrawn_ref,
                    "superseded_record_ref": pair.superseded_ref,
                    "superseded_review_status": pair.superseded_status,
                    "superseded_evidence_basis": pair.superseded_basis.value if pair.superseded_basis else None,
                }
                for pair in self.superseding
            ]
            out["release_selections"] = [
                {
                    "release_tag": selection.release_tag,
                    "release_ref": selection.release_ref,
                    "release_status": selection.release_status,
                    "selection_ref": selection.selection_ref,
                    "record_type": selection.record_type.value,
                    "record_ref": selection.record_ref,
                    "evidence_basis": selection.basis.value,
                    "cited_calculations": selection.cited_calculations,
                    "approved_calculations": selection.approved_calculations,
                }
                for selection in self.selections
            ]
        return out


def _batches(session: Session, record_type: SubmissionRecordType, batch_size: int) -> Iterator[list]:
    statement = text(_REVIEWS.format(table=_TABLES[record_type]))
    after = 0
    while True:
        rows = session.execute(statement, {"record_type": record_type.value, "after": after, "batch": batch_size}).all()
        if not rows:
            return
        yield rows
        after = rows[-1].id


def plan_backfill(session: Session, *, batch_size: int = 1000) -> BackfillPlan:
    """Derive the basis of every product record that has a review row and compare it with what is stored.

    Writes nothing. One derivation per batch of review rows.

    :raises ValueError: ``batch_size`` is below 1.
    """
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")
    plan = BackfillPlan()
    for record_type in sorted(PRODUCT_RECORD_TYPES, key=lambda kind: kind.value):
        name = record_type.value
        table = _TABLES[record_type]
        plan.without_review_row[name] = session.execute(
            text(_WITHOUT_REVIEW.format(table=table)), {"record_type": name}
        ).scalar_one()
        withdrawn: dict[int, Withdrawal] = {}
        for rows in _batches(session, record_type, batch_size):
            derived = derive_basis(session, record_type, [row.record_id for row in rows if row.record_exists])
            for row in rows:
                plan.review_rows[name] += 1
                stored = EvidenceBasis(row.stored) if row.stored is not None else None
                if row.record_exists:
                    basis = derived[row.record_id]
                else:
                    plan.record_missing[name] += 1
                    basis = stored if stored is not None else EvidenceBasis.none
                if stored is not basis:
                    plan.stamps.append(Stamp(row.id, record_type, stored, basis))
                if row.status == "approved" and basis not in APPROVABLE_BASES:
                    withdrawn[row.record_id] = Withdrawal(row.id, record_type, row.record_id, row.public_ref, basis)
                elif row.status == "under_review" and row.was_approved and basis not in APPROVABLE_BASES:
                    plan.lapsed[name] += 1
        plan.withdrawals.extend(withdrawn.values())
        ids = sorted(withdrawn)
        if not ids:
            continue
        superseded = session.execute(
            text(_SUPERSEDING.format(table=table)), {"record_type": name, "ids": ids}
        ).all()
        superseded_bases = derive_basis(
            session, record_type, sorted({row.superseded_id for row in superseded if row.public_ref is not None})
        )
        plan.superseding.extend(
            SupersedingPair(
                record_type,
                withdrawn[row.withdrawn_id].record_ref,
                row.public_ref,
                row.status,
                superseded_bases.get(row.superseded_id),
            )
            for row in superseded
        )
        selected = list(session.execute(_SELECTIONS, {"record_type": name, "ids": ids}))
        cited = _cited_calculations(session, record_type, {row.record_id for row in selected})
        for row in selected:
            record = withdrawn[row.record_id]
            plan.selections.append(
                ReleaseSelectionOfWithdrawn(
                    release_tag=row.tag,
                    release_ref=row.release_ref,
                    release_status=row.status,
                    selection_ref=row.selection_ref,
                    record_type=record_type,
                    record_ref=record.record_ref,
                    basis=record.basis,
                    cited_calculations=cited[row.record_id][0],
                    approved_calculations=cited[row.record_id][1],
                )
            )
    return plan


_CALCULATION_STATUSES = text(
    "SELECT record_id FROM record_review "
    "WHERE record_type = CAST('calculation' AS submission_record_type) AND record_id = ANY(:ids) "
    "AND status = 'approved'"
)


def _cited_calculations(
    session: Session, record_type: SubmissionRecordType, record_ids: set[int]
) -> dict[int, tuple[int, int]]:
    """Per record, ``(calculations its basis reads, how many of them are approved)``; two statements besides the walk."""
    if not record_ids:
        return {}
    read = calculations_read_by(session, {record_type: record_ids})
    every = sorted({calculation_id for ids in read.values() for calculation_id in ids})
    approved = (
        {row.record_id for row in session.execute(_CALCULATION_STATUSES, {"ids": every})} if every else set()
    )
    return {
        record_id: (len(read.get((record_type, record_id), set())), len(read.get((record_type, record_id), set()) & approved))
        for record_id in record_ids
    }


def _chunks(items: list, size: int = 5000) -> Iterator[list]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def apply_backfill(session: Session, plan: BackfillPlan, *, revision: str) -> None:
    """Write the stamps, then the withdrawals, each with its event.

    The caller holds a lock on ``record_review`` taken before the plan was made.

    :raises RuntimeError: the plan holds a selection in a published release.
    """
    if plan.blockers:
        raise RuntimeError("the plan holds selections in published releases:\n  " + "\n  ".join(plan.blocker_lines()))
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for chunk in _chunks(plan.stamps):
        session.execute(
            _STAMP,
            {"ids": [stamp.review_id for stamp in chunk], "bases": [stamp.derived.value for stamp in chunk], "now": now},
        )
        changed = [stamp for stamp in chunk if stamp.stored is not None]
        if changed:
            session.execute(
                _BASIS_EVENT,
                {
                    "ids": [stamp.review_id for stamp in changed],
                    "details": [
                        json.dumps({"from_basis": stamp.stored.value, "to_basis": stamp.derived.value})
                        for stamp in changed
                    ],
                },
            )
    for chunk in _chunks(plan.withdrawals):
        ids = [row.review_id for row in chunk]
        session.execute(_WITHDRAW, {"ids": ids})
        session.execute(
            _STATUS_EVENT,
            {
                "ids": ids,
                "reason": _REASON,
                "details": [
                    json.dumps({"revision": revision, "cause": WITHDRAWAL_CAUSE, "evidence_basis": row.basis.value})
                    for row in chunk
                ],
            },
        )


__all__ = [
    "WITHDRAWAL_CAUSE",
    "BackfillPlan",
    "ReleaseSelectionOfWithdrawn",
    "Stamp",
    "Withdrawal",
    "apply_backfill",
    "plan_backfill",
]
