"""What the review queue shows beside a record: its deposit warnings and the latest results of its scientific checks.

Both are read in bulk, two statements for a page whatever its size (:func:`load_page_signals`). Which records are
flagged is decided in one place, :func:`is_flagged`; :func:`flagged_keys` finds the records that carry a warning or a
check finding across the whole filtered set, with two statements, so the queue can list them first.

A warning item is TCKDB's sentence for the stored code and context, never the stored text. The stored warning has no
severity: every current warning counts.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from sqlalchemy import and_, select, tuple_
from sqlalchemy.orm import Session

from app.db.models.common import ScientificCheckOutcome, SubmissionRecordType
from app.db.models.deposit_warning import DepositWarning
from app.db.models.record_machine_review import RecordMachineReviewRow
from app.db.models.record_review import RecordReview
from app.schemas.entities.record_review import ReviewQueueDepositWarningRead
from app.schemas.reads.scientific_check_results import ScientificCheckResultRead, check_result_read, never_run_read
from app.services.consistency.outlier_messages import render_check_message
from app.services.consistency.record_checks import CHECK_RUNNERS, RECORD_CHECKS
from app.services.deposit_warning_messages import normalise_field, render_message
from app.services.deposit_warnings import REGISTER_ENTRY, current_warnings
from app.services.machine_review.query import SCIENTIFIC_CHECK_PROVIDER, _latest_first_order_by

RecordKey = tuple[SubmissionRecordType, int]


@dataclass(frozen=True)
class RecordSignals:
    """One record's warnings and check results, and whether any check found a disagreement."""

    deposit_warnings: list[ReviewQueueDepositWarningRead] = field(default_factory=list)
    scientific_checks: list[ScientificCheckResultRead] = field(default_factory=list)

    @property
    def has_finding(self) -> bool:
        return any(check.outcome is ScientificCheckOutcome.finding for check in self.scientific_checks)


def is_flagged(has_warning: bool, has_finding: bool, evidence_gaps: Sequence[object] | None) -> bool:
    """A record is flagged when it carries a current deposit warning, a check finding or a named evidence gap."""
    return has_warning or has_finding or bool(evidence_gaps)


def _latest_check_rows(*conditions):
    """The latest stated result of each check runner per record, as a statement over the columns the queue needs."""
    return (
        select(
            RecordMachineReviewRow.record_type,
            RecordMachineReviewRow.record_id,
            RecordMachineReviewRow.model,
            RecordMachineReviewRow.check_outcome,
            RecordMachineReviewRow.check_code,
            RecordMachineReviewRow.reviewed_at,
            RecordMachineReviewRow.findings_json,
        )
        .where(
            RecordMachineReviewRow.provider == SCIENTIFIC_CHECK_PROVIDER,
            RecordMachineReviewRow.model.in_(sorted(CHECK_RUNNERS)),
            RecordMachineReviewRow.check_outcome.is_not(None),
            *conditions,
        )
        .distinct(RecordMachineReviewRow.record_type, RecordMachineReviewRow.record_id, RecordMachineReviewRow.model)
        .order_by(
            RecordMachineReviewRow.record_type,
            RecordMachineReviewRow.record_id,
            RecordMachineReviewRow.model,
            *_latest_first_order_by(),
        )
    )


def load_page_signals(session: Session, keys: Iterable[RecordKey]) -> dict[RecordKey, RecordSignals]:
    """The signals of every key, with two statements. A record with no signal has empty lists and a never-run check."""
    wanted = sorted(set(keys), key=lambda key: (key[0].value, key[1]))
    if not wanted:
        return {}
    warnings: dict[RecordKey, list[ReviewQueueDepositWarningRead]] = {key: [] for key in wanted}
    seen: dict[RecordKey, set[tuple[str, str, str]]] = {key: set() for key in wanted}
    for row in session.scalars(
        current_warnings(
            select(DepositWarning)
            .where(
                tuple_(DepositWarning.record_type, DepositWarning.record_id).in_(wanted),
                DepositWarning.code.is_not(None),
            )
            .order_by(DepositWarning.id)
        )
    ):
        key = (row.record_type, row.record_id)
        item = ReviewQueueDepositWarningRead(
            code=row.code,
            message=render_message(row.code, row.context),
            field=normalise_field(row.field),
            register_entry=row.register_entry if row.register_entry is not None else REGISTER_ENTRY.get(row.code),
        )
        identity = (item.code, item.field, item.message)
        if identity not in seen[key]:
            seen[key].add(identity)
            warnings[key].append(item)

    latest = {
        (row.record_type, row.record_id, row.model): row
        for row in session.execute(
            _latest_check_rows(tuple_(RecordMachineReviewRow.record_type, RecordMachineReviewRow.record_id).in_(wanted))
        )
    }
    signals: dict[RecordKey, RecordSignals] = {}
    for record_type, record_id in wanted:
        checks = []
        for check in RECORD_CHECKS.get(record_type, ()):
            row = latest.get((record_type, record_id, check.runner))
            checks.append(
                never_run_read(check.runner)
                if row is None
                else check_result_read(
                    check.runner,
                    row.check_outcome,
                    row.check_code,
                    row.reviewed_at,
                    render_check_message(check.runner, row.check_code, row.findings_json),
                )
            )
        signals[(record_type, record_id)] = RecordSignals(warnings[(record_type, record_id)], checks)
    return signals


def flagged_keys(session: Session, *conditions) -> tuple[set[RecordKey], set[RecordKey]]:
    """``(with a current warning, with a check finding)`` among the review rows ``conditions`` select.

    Two statements over the whole filtered set, each joined to ``record_review`` under the same conditions.
    """
    same_record = and_(
        DepositWarning.record_type == RecordReview.record_type, DepositWarning.record_id == RecordReview.record_id
    )
    warned = {
        (row.record_type, row.record_id)
        for row in session.execute(
            current_warnings(
                select(RecordReview.record_type, RecordReview.record_id)
                .join(DepositWarning, same_record)
                .where(*conditions, DepositWarning.code.is_not(None))
                .distinct()
            )
        )
    }
    latest = _latest_check_rows(
        RecordMachineReviewRow.record_type == RecordReview.record_type,
        RecordMachineReviewRow.record_id == RecordReview.record_id,
        *conditions,
    ).subquery()
    found = {
        (row.record_type, row.record_id)
        for row in session.execute(
            select(latest.c.record_type, latest.c.record_id).where(
                latest.c.check_outcome == ScientificCheckOutcome.finding
            )
        )
    }
    return warned, found


def flagged_among(session: Session, keys: Iterable[RecordKey]) -> set[RecordKey]:
    """The keys among ``keys`` that the queue shows as flagged: :func:`is_flagged` over their stored signals.

    A record with no review row carries no signal here, as in the queue.
    """
    wanted = sorted(set(keys), key=lambda key: (key[0].value, key[1]))
    if not wanted:
        return set()
    review_key = tuple_(RecordReview.record_type, RecordReview.record_id)
    warned, found = flagged_keys(session, review_key.in_(wanted))
    gapped = {
        (row.record_type, row.record_id): row.evidence_gaps
        for row in session.execute(
            select(RecordReview.record_type, RecordReview.record_id, RecordReview.evidence_gaps).where(
                review_key.in_(wanted)
            )
        )
    }
    return {key for key in wanted if is_flagged(key in warned, key in found, gapped.get(key))}


__all__ = ["RecordSignals", "flagged_among", "flagged_keys", "is_flagged", "load_page_signals"]
