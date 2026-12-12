"""Curator tasks for approved records whose required source was withdrawn: reads and the resolve request."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.db.models.common import (
    RecordReviewStatus,
    RecordSourceTaskOutcome,
    RecordSourceTaskState,
    SubmissionRecordType,
)
from app.services.record_source_tasks import MAX_NOTE_LENGTH


class RecordSourceTaskRead(BaseModel):
    """One task. Records are named by public ref; a record that no longer exists has a null ref.

    ``source`` is the direct source the record rests on; ``root_source`` is the withdrawn record the task was opened for,
    the same record for a direct dependent. The two statuses are the root's. ``outcome`` is null while the task is open.
    """

    model_config = ConfigDict(extra="forbid")

    task_ref: str
    record_type: SubmissionRecordType
    record_ref: str | None
    source_type: SubmissionRecordType
    source_ref: str | None
    root_source_type: SubmissionRecordType
    root_source_ref: str | None
    #: The status the root moved to when the task was opened, and its status now.
    source_status_at_open: RecordReviewStatus
    source_status_now: RecordReviewStatus
    state: RecordSourceTaskState
    outcome: RecordSourceTaskOutcome | None
    opened_at: datetime
    resolved_at: datetime | None
    resolution_note: str | None


class RecordSourceTaskResolve(BaseModel):
    """How a curator closes a task: the outcome, and an optional note.

    ``stands``: the record is sound despite the withdrawn source, so it is no longer withdrawn by it and nothing resting
    on it is withdrawn through it. ``affected``: the source hits the record, which stays withdrawn.
    """

    model_config = ConfigDict(extra="forbid")

    outcome: RecordSourceTaskOutcome

    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NOTE_LENGTH)] | None = None
