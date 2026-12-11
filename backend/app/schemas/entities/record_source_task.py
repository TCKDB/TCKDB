"""Curator tasks for approved records whose required source was withdrawn: reads and the resolve request."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.db.models.common import RecordReviewStatus, RecordSourceTaskState, SubmissionRecordType
from app.services.record_source_tasks import MAX_NOTE_LENGTH


class RecordSourceTaskRead(BaseModel):
    """One task. Both records are named by public ref; a record that no longer exists has a null ref."""

    model_config = ConfigDict(extra="forbid")

    task_ref: str
    record_type: SubmissionRecordType
    record_ref: str | None
    source_type: SubmissionRecordType
    source_ref: str | None
    #: The status the source moved to when the task was opened, and its status now.
    source_status_at_open: RecordReviewStatus
    source_status_now: RecordReviewStatus
    state: RecordSourceTaskState
    opened_at: datetime
    resolved_at: datetime | None
    resolution_note: str | None


class RecordSourceTaskResolve(BaseModel):
    """The optional note a curator leaves when closing a task."""

    model_config = ConfigDict(extra="forbid")

    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_NOTE_LENGTH)] | None = None
