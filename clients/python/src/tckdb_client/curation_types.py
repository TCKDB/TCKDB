"""Typed payloads of the curator routes: the approval plan and the record-source tasks.

The client keeps wire values as dictionaries; these ``TypedDict`` models add static guidance only.

A record-source task is opened for an approved record whose required source was withdrawn. A rejected source
withdraws through the chain of required sources; a deprecated one withdraws only its direct dependents.
"""

from __future__ import annotations

from typing import Literal, NotRequired, TypedDict

from tckdb_client.scientific_types import JSONDict

RecordType = str
ReviewStatus = Literal["not_reviewed", "under_review", "approved", "rejected", "deprecated"]
SourceTaskOutcome = Literal["stands", "affected"]
SourceTaskState = Literal["open", "resolved"]
ApprovalRefusalCode = Literal[
    "submission_approval_blocked",
    "submission_has_no_approvable_record",
    "submission_review_incomplete",
    "submission_self_approval",
]
BlockingRefusalCode = Literal["identity_record_rejected", "record_self_approval"]


class RecordSourceTask(TypedDict):
    """One task. Records are named by public ref; a record that no longer exists has a ``None`` ref.

    ``source_*`` is the direct source the record rests on; ``root_source_*`` is the withdrawn record the task was
    opened for, the same record for a direct dependent. Both statuses are the root's. ``outcome`` is the curator's
    answer once ``state`` is ``resolved``: ``stands`` stops the withdrawal at this record, ``affected`` leaves it
    withdrawn. It is ``None`` while the task is open.
    """

    task_ref: str
    record_type: RecordType
    record_ref: str | None
    source_type: RecordType
    source_ref: str | None
    root_source_type: RecordType
    root_source_ref: str | None
    source_status_at_open: ReviewStatus
    source_status_now: ReviewStatus
    state: SourceTaskState
    outcome: SourceTaskOutcome | None
    opened_at: str
    resolved_at: str | None
    resolution_note: str | None


class RecordSourceTaskPage(TypedDict):
    """One page of tasks, offset-paged: ``skip`` is the offset the server read."""

    items: list[RecordSourceTask]
    total: int
    skip: int
    limit: int


class PlannedRecord(TypedDict):
    record_type: RecordType
    record_ref: str | None


class RequiredSource(TypedDict):
    """A record another record rests on that is not approved."""

    record_type: RecordType
    record_ref: NotRequired[str | None]
    role: str
    review_status: ReviewStatus


class UnapprovedRecord(TypedDict):
    """A record the approval would refuse; ``reason`` is the refusal code."""

    record_type: RecordType
    record_ref: NotRequired[str | None]
    evidence_basis: Literal["none", "partial_calculations", "calculations", "calculations_with_outputs"]
    evidence_gaps: NotRequired[list[JSONDict]]
    reason: str
    required_sources: NotRequired[list[RequiredSource]]
    superseded_record_refs: NotRequired[list[str]]


class BlockingRecord(TypedDict):
    """A record the approval refuses. ``refusal_code`` is ``None`` for a review status that cannot move to
    ``target_status``; ``identity_records`` are the rejected identity records of ``identity_record_rejected``."""

    record_type: RecordType
    record_ref: NotRequired[str | None]
    review_status: ReviewStatus
    target_status: ReviewStatus
    refusal_code: NotRequired[BlockingRefusalCode | None]
    identity_records: NotRequired[list[PlannedRecord]]


class LeftCalculation(TypedDict):
    record_type: RecordType
    record_ref: NotRequired[str | None]
    review_status: ReviewStatus


class SkippedRecord(TypedDict):
    record_type: RecordType
    record_ref: NotRequired[str | None]
    reason: str


class SupersededRecord(TypedDict):
    record_type: RecordType
    record_ref: NotRequired[str | None]
    superseded_by_ref: NotRequired[str | None]


class KeptRecord(TypedDict):
    record_type: RecordType
    record_ref: NotRequired[str | None]


class SubmissionApprovalPlan(TypedDict):
    """What approving a submission would do, named by public ref. ``refusal_code`` is set when it would be refused."""

    submission_ref: str
    refusal_code: NotRequired[ApprovalRefusalCode | None]
    would_approve: NotRequired[list[PlannedRecord]]
    would_deprecate: NotRequired[list[PlannedRecord]]
    would_refuse: NotRequired[list[UnapprovedRecord]]
    already_approved: NotRequired[list[PlannedRecord]]
    blocking_records: NotRequired[list[BlockingRecord]]
    calculations_left_in_place: NotRequired[list[LeftCalculation]]
    skipped_in_use_records: NotRequired[list[SkippedRecord]]
    skipped_superseded_records: NotRequired[list[SupersededRecord]]
    superseded_records_kept: NotRequired[list[KeptRecord]]


__all__ = [
    "ApprovalRefusalCode",
    "BlockingRecord",
    "BlockingRefusalCode",
    "KeptRecord",
    "LeftCalculation",
    "PlannedRecord",
    "RecordSourceTask",
    "RecordSourceTaskPage",
    "RequiredSource",
    "SkippedRecord",
    "SourceTaskOutcome",
    "SourceTaskState",
    "SubmissionApprovalPlan",
    "SupersededRecord",
    "UnapprovedRecord",
]
