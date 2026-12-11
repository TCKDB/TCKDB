"""Per-record review state ORM model.

``record_review`` carries the *consumer-facing* trust state of one
scientific record. It is intentionally orthogonal to:

* :class:`Submission` — moderation lifecycle of a contribution event,
* :class:`SubmissionRecordLink` — which submission produced which record,
* :class:`SpeciesEntryReview` — per-species attribution of who reviewed
  a species entry in what role (curator/reviewer/validator/linker).

There is exactly one current-state row per ``(record_type, record_id)``;
the append-only :class:`RecordReviewEvent` log preserves the history of
who changed the status when (mirroring
:class:`app.db.models.submission.SubmissionAuditEvent`). The
``SubmissionRecordType`` enum is reused as the record-type vocabulary so
the link table and review table share one shape.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, CreatedByMixin, TimestampMixin
from app.db.models.common import (
    EvidenceBasis,
    EvidenceGap,
    RecordReviewEventKind,
    RecordReviewStatus,
    SubmissionRecordType,
)

if TYPE_CHECKING:
    from app.db.models.app_user import AppUser
    from app.db.models.submission import Submission


class RecordReview(Base, TimestampMixin, CreatedByMixin):
    """Current review/trust state for one scientific record."""

    __tablename__ = "record_review"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    record_type: Mapped[SubmissionRecordType] = mapped_column(
        SAEnum(SubmissionRecordType, name="submission_record_type"),
        nullable=False,
    )
    record_id: Mapped[int] = mapped_column(BigInteger, nullable=False)

    status: Mapped[RecordReviewStatus] = mapped_column(
        SAEnum(RecordReviewStatus, name="record_review_status"),
        nullable=False,
        default=RecordReviewStatus.not_reviewed,
        server_default=RecordReviewStatus.not_reviewed.value,
    )

    submission_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("submission.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
    )

    reviewed_by: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("app_user.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
    )
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=False),
        nullable=True,
    )
    first_approved_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=False),
        nullable=True,
        doc="Permanent timestamp of this record's first approval.",
    )

    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    evidence_basis: Mapped[Optional[EvidenceBasis]] = mapped_column(
        SAEnum(EvidenceBasis, name="evidence_basis_kind"),
        nullable=True,
        doc="Server-derived calculation backing of a product record; NULL for every other record type.",
    )
    evidence_gaps: Mapped[Optional[list[str]]] = mapped_column(
        ARRAY(Text),
        nullable=True,
        doc="Server-derived named gaps of a product record, as ``EvidenceGap`` values; NULL for every other record type.",
    )
    basis_checked_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=False),
        nullable=True,
        doc="When the stored evidence basis was derived.",
    )
    gaps_changed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=False),
        nullable=True,
        doc="When the stored gap list last changed; NULL for a record that has never had a gap.",
    )

    submission: Mapped[Optional["Submission"]] = relationship(
        foreign_keys=[submission_id],
    )
    reviewer: Mapped[Optional["AppUser"]] = relationship(
        foreign_keys=[reviewed_by],
    )

    events: Mapped[list["RecordReviewEvent"]] = relationship(
        back_populates="record_review",
        order_by="RecordReviewEvent.id",
        # Append-only history: no delete-orphan. Mirrors SubmissionAuditEvent,
        # which deliberately keeps the ORM from ever deleting audit rows.
        cascade="save-update, merge",
    )

    __table_args__ = (
        UniqueConstraint(
            "record_type",
            "record_id",
            name="uq_record_review_record",
        ),
        Index(
            "ix_record_review_status_record_type",
            "status",
            "record_type",
        ),
        # Every scientific read joins on (record_type, record_id) and then
        # reads ``status``. The unique constraint above indexes the key but
        # not the payload, so the join visited the heap once per candidate;
        # including ``status`` makes it index-only.
        Index(
            "ix_record_review_record_lookup",
            "record_type",
            "record_id",
            postgresql_include=["status"],
        ),
        Index("ix_record_review_submission_id", "submission_id"),
        CheckConstraint(
            "(status NOT IN ('approved', 'rejected', 'deprecated')) "
            "OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)",
            name="record_review_terminal_requires_reviewer",
        ),
        CheckConstraint(
            "status <> 'approved' OR first_approved_at IS NOT NULL",
            name="record_review_approved_has_first_approval",
        ),
        CheckConstraint(
            "record_type NOT IN ('statmech', 'thermo', 'kinetics', 'transport', 'network_solve') "
            "OR evidence_basis IS NOT NULL",
            name="product_has_evidence_basis",
        ),
        CheckConstraint(
            "status <> 'approved' OR evidence_basis IS NULL OR evidence_basis = 'calculations_with_outputs'",
            name="approved_has_approvable_basis",
        ),
        CheckConstraint(
            "(record_type IN ('statmech', 'thermo', 'kinetics', 'transport', 'network_solve')) "
            "= (evidence_gaps IS NOT NULL)",
            name="product_has_evidence_gaps",
        ),
        CheckConstraint(
            "evidence_gaps <@ ARRAY[" + ", ".join(f"'{gap.value}'" for gap in EvidenceGap) + "]::text[]",
            name="evidence_gaps_known",
        ),
    )


class RecordReviewEvent(Base):
    """Append-only history event for one :class:`RecordReview` row.

    Preserves who-changed-what-when for consumer-facing review state.
    Rows are written via :mod:`app.services.record_review` and must never be
    updated or deleted through application code — mirrors the append-only
    contract of :class:`app.db.models.submission.SubmissionAuditEvent`.
    """

    __tablename__ = "record_review_event"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    record_review_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("record_review.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )

    event_kind: Mapped[RecordReviewEventKind] = mapped_column(
        SAEnum(RecordReviewEventKind, name="record_review_event_kind"),
        nullable=False,
    )

    from_status: Mapped[Optional[RecordReviewStatus]] = mapped_column(
        SAEnum(RecordReviewStatus, name="record_review_status"),
        nullable=True,
    )
    to_status: Mapped[Optional[RecordReviewStatus]] = mapped_column(
        SAEnum(RecordReviewStatus, name="record_review_status"),
        nullable=True,
    )

    actor_user_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("app_user.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
    )

    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    details_json: Mapped[Optional[dict[str, Any]]] = mapped_column(
        JSONB, nullable=True
    )

    # The submission approval that made this change; NULL for any other writer.
    submission_audit_event_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey(
            "submission_audit_event.id",
            name="fk_record_review_event_submission_audit_event_id",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        nullable=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False),
        server_default=func.now(),
        nullable=False,
    )

    record_review: Mapped["RecordReview"] = relationship(
        back_populates="events",
        foreign_keys=[record_review_id],
    )
    actor: Mapped[Optional["AppUser"]] = relationship(
        foreign_keys=[actor_user_id],
    )

    __table_args__ = (
        Index("ix_record_review_event_record_review_id", "record_review_id"),
        Index("ix_record_review_event_submission_audit_event_id", "submission_audit_event_id"),
    )
