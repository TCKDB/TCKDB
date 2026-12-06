"""Which records a whole-submission approval requires checked first, and the record of what it required.

A submission of fewer than :data:`FULL_REVIEW_BELOW` records is reviewed in full. A larger one needs every flagged
record checked, and a fixed sample of the rest: ``min(U, max(SAMPLE_FLOOR, ceil(sqrt(U))))`` of the ``U`` unflagged
records, the first ones by :func:`order_key`. Flagged is :func:`app.services.review_queue_signals.is_flagged`, the
queue's own rule. A record is checked by :func:`app.services.record_review.mark_record_checked`; a flagged record
counts as checked only when its latest check is not older than its newest flagging signal
(:func:`app.services.review_queue_signals.flag_times`).
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.errors import RecordReviewConflict
from app.db.models.common import ApprovalSampleReason, ApprovalSampleRule, SubmissionRecordType
from app.db.models.submission import Submission, SubmissionAuditEvent
from app.db.models.submission_approval_sample import SubmissionApprovalSample, SubmissionApprovalSampleRecord
from app.services.record_refs import resolve_record_public_refs
from app.services.record_review import latest_checks
from app.services.review_queue_signals import flag_times

#: A submission with fewer reviewable records than this is reviewed in full.
FULL_REVIEW_BELOW = 20

#: The fewest unflagged records sampled from a larger submission.
SAMPLE_FLOOR = 5

#: How the unflagged records are ordered before the first ``sample_size`` are taken.
ORDER_RULE = "sha256 of submission public ref, record type and record key, each followed by a newline; lowest first"


def sample_size(unflagged_count: int) -> int:
    """How many of ``unflagged_count`` unflagged records are sampled."""
    root = math.isqrt(unflagged_count - 1) + 1 if unflagged_count > 0 else 0
    return min(unflagged_count, max(SAMPLE_FLOOR, root))


def order_key(submission_ref: str, record_type: SubmissionRecordType, record_key: str) -> str:
    """The hex digest an unflagged record is ordered by: the same submission always orders its records the same way."""
    return hashlib.sha256(f"{submission_ref}\n{record_type.value}\n{record_key}\n".encode()).hexdigest()


@dataclass(frozen=True)
class Candidate:
    """One reviewable record of a submission, and whether the queue flags it."""

    record_type: SubmissionRecordType
    record_id: int
    record_ref: str | None
    flagged: bool

    @property
    def record_key(self) -> str:
        """The public ref, or ``#`` and the id for a record that has none."""
        return self.record_ref if self.record_ref is not None else f"#{self.record_id}"


@dataclass(frozen=True)
class RequiredRecord:
    """A record the approval requires checked, why, and who checked it when (``None`` while unchecked)."""

    record_type: SubmissionRecordType
    record_id: int
    record_ref: str | None
    reason: ApprovalSampleReason
    checked_by: int | None = None
    checked_at: datetime | None = None

    @property
    def checked(self) -> bool:
        return self.checked_by is not None


@dataclass(frozen=True)
class ApprovalSample:
    """What a submission approval requires, or (``recorded``) what it required."""

    submission_ref: str
    recorded: bool
    rule: ApprovalSampleRule
    reviewable_count: int
    flagged_count: int
    unflagged_count: int
    sample_size: int
    full_review_below: int
    sample_floor: int
    seed_basis: str
    order_rule: str
    required: list[RequiredRecord]

    @property
    def unchecked(self) -> list[RequiredRecord]:
        return [record for record in self.required if not record.checked]


def choose_required(
    submission_ref: str, candidates: list[Candidate]
) -> tuple[ApprovalSampleRule, list[tuple[Candidate, ApprovalSampleReason]]]:
    """The rule that applies to ``candidates`` and the records it requires, flagged first and then in sample order.

    Below :data:`FULL_REVIEW_BELOW` every record is required, in type and key order; a flagged one keeps the reason
    ``flagged``.
    """
    if len(candidates) < FULL_REVIEW_BELOW:
        ordered = sorted(candidates, key=lambda c: (c.record_type.value, c.record_key))
        return ApprovalSampleRule.full_review, [
            (c, ApprovalSampleReason.flagged if c.flagged else ApprovalSampleReason.full_review) for c in ordered
        ]
    flagged = sorted((c for c in candidates if c.flagged), key=lambda c: (c.record_type.value, c.record_key))
    unflagged = sorted(
        (c for c in candidates if not c.flagged),
        key=lambda c: (order_key(submission_ref, c.record_type, c.record_key), c.record_type.value, c.record_key),
    )
    chosen = [(c, ApprovalSampleReason.flagged) for c in flagged]
    chosen += [(c, ApprovalSampleReason.sampled) for c in unflagged[: sample_size(len(unflagged))]]
    return ApprovalSampleRule.flagged_and_sample, chosen


def approval_sample(session: Session, submission: Submission) -> ApprovalSample:
    """What approving ``submission`` now requires: its distinct non-artifact linked records, judged as they stand."""
    keys = list(
        dict.fromkeys(
            (link.record_type, link.record_id)
            for link in submission.record_links
            if link.record_type is not SubmissionRecordType.artifact
        )
    )
    refs = resolve_record_public_refs(session, keys)
    flagged = flag_times(session, keys)
    candidates = [Candidate(key[0], key[1], refs.get(key), key in flagged) for key in keys]
    rule, chosen = choose_required(submission.public_ref, candidates)
    checks = latest_checks(session, [(c.record_type, c.record_id) for c, _ in chosen])
    required = []
    for c, reason in chosen:
        key = (c.record_type, c.record_id)
        checked_by, checked_at = checks.get(key, (None, None))
        if checked_at is not None and key in flagged and checked_at < flagged[key]:
            checked_by = checked_at = None
        required.append(RequiredRecord(c.record_type, c.record_id, c.record_ref, reason, checked_by, checked_at))
    return ApprovalSample(
        submission_ref=submission.public_ref,
        recorded=False,
        rule=rule,
        reviewable_count=len(candidates),
        flagged_count=len(flagged),
        unflagged_count=len(candidates) - len(flagged),
        sample_size=sample_size(len(candidates) - len(flagged)) if rule is ApprovalSampleRule.flagged_and_sample else 0,
        full_review_below=FULL_REVIEW_BELOW,
        sample_floor=SAMPLE_FLOOR,
        seed_basis=submission.public_ref,
        order_rule=ORDER_RULE,
        required=required,
    )


def refuse_incomplete(submission: Submission, sample: ApprovalSample) -> None:
    """Raise ``submission_review_incomplete`` (409) while any required record is unchecked. Public refs only."""
    unchecked = sample.unchecked
    if not unchecked:
        return
    raise RecordReviewConflict(
        "submission_review_incomplete: approving this submission needs every required record checked first: "
        "every record below 20 records, otherwise every flagged record and a fixed sample of the rest; "
        "check each record named, then approve.",
        context={
            "submission_ref": submission.public_ref,
            "rule": sample.rule.value,
            "required_count": len(sample.required),
            "unchecked_count": len(unchecked),
            "unchecked_records": [
                {
                    "record_type": record.record_type.value,
                    **({"record_ref": record.record_ref} if record.record_ref is not None else {}),
                    "reason": record.reason.value,
                }
                for record in unchecked
            ],
        },
    )


def record_sample(
    session: Session,
    *,
    submission: Submission,
    audit_event: SubmissionAuditEvent,
    sample: ApprovalSample,
    approved_by: int,
) -> SubmissionApprovalSample:
    """Store ``sample`` against the approval's audit event: the rule and its inputs, and each required record."""
    row = SubmissionApprovalSample(
        submission_id=submission.id,
        audit_event_id=audit_event.id,
        rule=sample.rule,
        reviewable_count=sample.reviewable_count,
        flagged_count=sample.flagged_count,
        unflagged_count=sample.unflagged_count,
        sample_size=sample.sample_size,
        full_review_below=sample.full_review_below,
        sample_floor=sample.sample_floor,
        seed_basis=sample.seed_basis,
        order_rule=sample.order_rule,
        approved_by=approved_by,
    )
    session.add(row)
    session.flush()
    for record in sample.required:
        assert record.checked_by is not None and record.checked_at is not None
        session.add(
            SubmissionApprovalSampleRecord(
                sample_id=row.id,
                record_type=record.record_type,
                record_id=record.record_id,
                record_ref=record.record_ref,
                reason=record.reason,
                checked_by=record.checked_by,
                checked_at=record.checked_at,
            )
        )
    session.flush()
    return row


def stored_sample(session: Session, submission: Submission) -> ApprovalSample | None:
    """The latest sample an approval of ``submission`` recorded, or ``None`` when none did."""
    row = session.scalar(
        select(SubmissionApprovalSample)
        .where(SubmissionApprovalSample.submission_id == submission.id)
        .order_by(SubmissionApprovalSample.id.desc())
        .limit(1)
    )
    if row is None:
        return None
    records = session.scalars(
        select(SubmissionApprovalSampleRecord)
        .where(SubmissionApprovalSampleRecord.sample_id == row.id)
        .order_by(SubmissionApprovalSampleRecord.id)
    )
    return ApprovalSample(
        submission_ref=submission.public_ref,
        recorded=True,
        rule=row.rule,
        reviewable_count=row.reviewable_count,
        flagged_count=row.flagged_count,
        unflagged_count=row.unflagged_count,
        sample_size=row.sample_size,
        full_review_below=row.full_review_below,
        sample_floor=row.sample_floor,
        seed_basis=row.seed_basis,
        order_rule=row.order_rule,
        required=[
            RequiredRecord(r.record_type, r.record_id, r.record_ref, r.reason, r.checked_by, r.checked_at)
            for r in records
        ],
    )
