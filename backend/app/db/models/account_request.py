"""Requests for an account and the single-use links that answer them.

A request is an event a maintainer decides on. Its personal fields are nullable so they can be purged once the
decision is old. An invite is credential state: only the SHA-256 of its token is stored.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, PublicRefMixin, TimestampMixin
from app.db.models.common import AccountRequestGroupOutcome, AccountRequestStatus


class AccountRequest(Base, TimestampMixin, PublicRefMixin):
    """One person's request for an account, with the maintainer's decision laid over it.

    ``orcid`` is the requester's own claim and nothing here treats it as verified. A request names exactly one of an
    existing group or a proposed group name.
    """

    __tablename__ = "account_request"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    status: Mapped[AccountRequestStatus] = mapped_column(
        SAEnum(AccountRequestStatus, name="account_request_status"),
        nullable=False,
        default=AccountRequestStatus.pending,
        server_default=AccountRequestStatus.pending.value,
    )
    requested_username: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    full_name: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    email: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    orcid: Mapped[Optional[str]] = mapped_column(CHAR(19), nullable=True)
    affiliation: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    requested_group_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("contributor_group.id", deferrable=True, initially="IMMEDIATE"), nullable=True
    )
    proposed_group_name: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    submit_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    last_submitted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=False), nullable=True)
    decided_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=False), nullable=True)
    decided_by: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("app_user.id", deferrable=True, initially="IMMEDIATE"), nullable=True
    )
    decision_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    group_outcome: Mapped[Optional[AccountRequestGroupOutcome]] = mapped_column(
        SAEnum(AccountRequestGroupOutcome, name="account_request_group_outcome"), nullable=True
    )
    created_user_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("app_user.id", deferrable=True, initially="IMMEDIATE"), nullable=True
    )
    personal_data_purged_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=False), nullable=True)

    __table_args__ = (
        CheckConstraint("num_nonnulls(requested_group_id, proposed_group_name) = 1", name="one_group_choice"),
        CheckConstraint("status <> 'pending' OR email IS NOT NULL", name="pending_has_email"),
        CheckConstraint("(status = 'approved') = (created_user_id IS NOT NULL)", name="approved_iff_created_user"),
        CheckConstraint("(status = 'pending') = (decided_at IS NULL)", name="pending_iff_undecided"),
        CheckConstraint("message IS NULL OR char_length(message) <= 2000", name="message_length"),
        Index(
            "uq_account_request_pending_lower_email",
            text("lower(email)"),
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_account_request_status_created_at", "status", "created_at"),
        Index("ix_account_request_lower_email", text("lower(email)")),
        Index("ix_account_request_orcid", "orcid"),
    )


class AccountInvite(Base, TimestampMixin):
    """A single-use link that lets the holder of a created account set its password.

    Addressed through its account's username, never by id, so it carries no public ref.
    """

    __tablename__ = "account_invite"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("app_user.id", deferrable=True, initially="IMMEDIATE"), nullable=False
    )
    account_request_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("account_request.id", deferrable=True, initially="IMMEDIATE"), nullable=True
    )
    token_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    created_by: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("app_user.id", deferrable=True, initially="IMMEDIATE"), nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=False), nullable=False)
    redeemed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=False), nullable=True)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=False), nullable=True)

    __table_args__ = (
        UniqueConstraint("token_hash"),
        CheckConstraint("NOT (redeemed_at IS NOT NULL AND revoked_at IS NOT NULL)", name="not_redeemed_and_revoked"),
        Index(
            "uq_account_invite_live_user_id",
            "user_id",
            unique=True,
            postgresql_where=text("redeemed_at IS NULL AND revoked_at IS NULL"),
        ),
    )
