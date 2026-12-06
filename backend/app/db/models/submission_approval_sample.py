"""The records a submission approval required checked, stored with the rule and the seed that chose them.

``submission_approval_sample`` is one row per approval (the ``curator_approved`` audit event it belongs to), holding the
rule and its inputs. ``submission_approval_sample_record`` has one row per required record, with who checked it and
when. Both tables are append-only.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Integer, Text, UniqueConstraint, func
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models.common import ApprovalSampleReason, ApprovalSampleRule, SubmissionRecordType


class SubmissionApprovalSample(Base):
    """The review rule one submission approval was held to, and the counts it was applied to."""

    __tablename__ = "submission_approval_sample"
    __table_args__ = (
        UniqueConstraint("audit_event_id", name="uq_submission_approval_sample_audit_event_id"),
        CheckConstraint(
            "reviewable_count >= 0 AND flagged_count >= 0 AND unflagged_count >= 0 AND sample_size >= 0 "
            "AND full_review_below >= 0 AND sample_floor >= 0",
            name="counts_not_negative",
        ),
        CheckConstraint("reviewable_count = flagged_count + unflagged_count", name="counts_add_up"),
        CheckConstraint("sample_size <= unflagged_count", name="sample_within_unflagged"),
        CheckConstraint("rule <> 'full_review' OR sample_size = 0", name="full_review_draws_no_sample"),
        CheckConstraint("(rule = 'full_review') = (reviewable_count < full_review_below)", name="rule_matches_threshold"),
        Index("ix_submission_approval_sample_submission_id", "submission_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    submission_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("submission.id", deferrable=True, initially="IMMEDIATE"), nullable=False
    )
    audit_event_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "submission_audit_event.id",
            deferrable=True,
            initially="IMMEDIATE",
            name="fk_submission_approval_sample_audit_event_id",
        ),
        nullable=False,
    )
    rule: Mapped[ApprovalSampleRule] = mapped_column(SAEnum(ApprovalSampleRule, name="approval_sample_rule"), nullable=False)
    reviewable_count: Mapped[int] = mapped_column(Integer, nullable=False)
    flagged_count: Mapped[int] = mapped_column(Integer, nullable=False)
    unflagged_count: Mapped[int] = mapped_column(Integer, nullable=False)
    sample_size: Mapped[int] = mapped_column(Integer, nullable=False)
    full_review_below: Mapped[int] = mapped_column(Integer, nullable=False)
    sample_floor: Mapped[int] = mapped_column(Integer, nullable=False)
    seed_basis: Mapped[str] = mapped_column(Text, nullable=False)
    order_rule: Mapped[str] = mapped_column(Text, nullable=False)
    approved_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("app_user.id", deferrable=True, initially="IMMEDIATE"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), server_default=func.now(), nullable=False)


class SubmissionApprovalSampleRecord(Base):
    """One record the approval required checked, why, and who checked it when."""

    __tablename__ = "submission_approval_sample_record"
    __table_args__ = (
        UniqueConstraint("sample_id", "record_type", "record_id", name="uq_submission_approval_sample_record_sample_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    sample_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "submission_approval_sample.id",
            deferrable=True,
            initially="IMMEDIATE",
            name="fk_submission_approval_sample_record_sample_id",
        ),
        nullable=False,
    )
    record_type: Mapped[SubmissionRecordType] = mapped_column(
        SAEnum(SubmissionRecordType, name="submission_record_type"), nullable=False
    )
    record_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    record_ref: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reason: Mapped[ApprovalSampleReason] = mapped_column(
        SAEnum(ApprovalSampleReason, name="approval_sample_reason"), nullable=False
    )
    checked_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("app_user.id", deferrable=True, initially="IMMEDIATE"), nullable=False
    )
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), nullable=False)
