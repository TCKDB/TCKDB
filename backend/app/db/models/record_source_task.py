"""A curator task: an approved product record rests on a source that was rejected or deprecated.

``source`` is the withdrawn root; ``via`` is the direct source the record rests on to reach it (the root itself for a
direct dependent). One row per (record, root) while the task is open. A task never changes a review status: it records that a
curator should look at the record, and stays open until a curator resolves it, even when the source is approved again.
``record_id`` and ``source_id`` are internal ids of the record types named beside them; reads address both by public ref.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin
from app.db.models.common import (
    RecordReviewStatus,
    RecordSourceTaskOutcome,
    RecordSourceTaskState,
    SubmissionRecordType,
)

#: Prefix of a task's ref. Opaque: a task is an event, so its ref is minted by the service that opens it.
PUBLIC_REF_PREFIX = "rstk"


class RecordSourceTask(Base, TimestampMixin):
    """A curator task for one approved record whose required source was withdrawn."""

    __tablename__ = "record_source_task"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    public_ref: Mapped[str] = mapped_column(String(40), unique=True, nullable=False, index=True)
    record_type: Mapped[SubmissionRecordType] = mapped_column(
        SAEnum(SubmissionRecordType, name="submission_record_type", create_type=False), nullable=False
    )
    record_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    source_type: Mapped[SubmissionRecordType] = mapped_column(
        SAEnum(SubmissionRecordType, name="submission_record_type", create_type=False), nullable=False
    )
    source_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    #: The direct source the record rests on to reach ``source``: ``source`` itself for a direct dependent.
    via_type: Mapped[SubmissionRecordType] = mapped_column(
        SAEnum(SubmissionRecordType, name="submission_record_type", create_type=False), nullable=False
    )
    via_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    #: The root's withdrawn status, kept current while the task is open and still withdraws the record.
    source_status: Mapped[RecordReviewStatus] = mapped_column(
        SAEnum(RecordReviewStatus, name="record_review_status", create_type=False), nullable=False
    )
    state: Mapped[RecordSourceTaskState] = mapped_column(
        SAEnum(RecordSourceTaskState, name="record_source_task_state"),
        nullable=False,
        default=RecordSourceTaskState.open,
        server_default=RecordSourceTaskState.open.value,
    )
    #: Set when resolved: ``stands`` exempts the record from withdrawal by ``source``.
    outcome: Mapped[Optional[RecordSourceTaskOutcome]] = mapped_column(
        SAEnum(RecordSourceTaskOutcome, name="record_source_task_outcome"), nullable=True
    )
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=False), nullable=True)
    resolved_by: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("app_user.id", name="fk_record_source_task_resolved_by", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
    )
    resolution_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint("source_status IN ('rejected', 'deprecated')", name="source_withdrawn"),
        CheckConstraint(
            "(state = 'resolved') = (resolved_at IS NOT NULL AND resolved_by IS NOT NULL)",
            name="resolution_matches_state",
        ),
        CheckConstraint("(state = 'resolved') = (outcome IS NOT NULL)", name="outcome_matches_state"),
        Index(
            "ix_record_source_task_stands",
            "record_type",
            "record_id",
            "source_type",
            "source_id",
            postgresql_where=text("state = 'resolved' AND outcome = 'stands'"),
        ),
        Index(
            "uq_record_source_task_open",
            "record_type",
            "record_id",
            "source_type",
            "source_id",
            unique=True,
            postgresql_where=text("state = 'open'"),
        ),
        Index("ix_record_source_task_state_id", "state", "id"),
    )
