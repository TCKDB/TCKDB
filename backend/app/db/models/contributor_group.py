"""Contributor groups and who belongs to them.

A group is a maintainer-kept list entry naming a lab or team that accounts belong to. A membership is a row with an
end date, never deleted, so the group an account belonged to at a given time stays answerable.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Text, text
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedByMixin, PublicRefMixin, TimestampMixin
from app.db.models.common import ContributorGroupStatus, GroupMembershipEnd


class ContributorGroup(Base, TimestampMixin, CreatedByMixin, PublicRefMixin):
    """A named group of accounts; identity kept by a maintainer.

    A merged group forwards to the group it was merged into, one hop, the way a merged species does. Names are unique
    ignoring case across every status, so a merged or retired name is never reused.
    """

    __tablename__ = "contributor_group"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[ContributorGroupStatus] = mapped_column(
        SAEnum(ContributorGroupStatus, name="contributor_group_status"),
        nullable=False,
        default=ContributorGroupStatus.active,
        server_default=ContributorGroupStatus.active.value,
    )
    merged_into_group_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("contributor_group.id", deferrable=True, initially="IMMEDIATE"), nullable=True
    )

    __table_args__ = (
        CheckConstraint("(status = 'merged') = (merged_into_group_id IS NOT NULL)", name="merged_iff_target"),
        CheckConstraint(
            "merged_into_group_id IS NULL OR merged_into_group_id <> id", name="not_merged_into_itself"
        ),
        CheckConstraint("btrim(name) <> ''", name="name_not_blank"),
        Index("uq_contributor_group_lower_name", text("lower(name)"), unique=True),
        Index("ix_contributor_group_merged_into_group_id", "merged_into_group_id"),
    )


class ContributorGroupMembership(Base, TimestampMixin):
    """One account's membership of one group over an interval; provenance, appended and ended, never deleted.

    ``created_at`` is when the account joined. A live membership has no ``ended_at``.
    """

    __tablename__ = "contributor_group_membership"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("app_user.id", deferrable=True, initially="IMMEDIATE"), nullable=False
    )
    group_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("contributor_group.id", deferrable=True, initially="IMMEDIATE"), nullable=False
    )
    added_by: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("app_user.id", deferrable=True, initially="IMMEDIATE"), nullable=True
    )
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=False), nullable=True)
    ended_by: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("app_user.id", deferrable=True, initially="IMMEDIATE"), nullable=True
    )
    end_reason: Mapped[Optional[GroupMembershipEnd]] = mapped_column(
        SAEnum(GroupMembershipEnd, name="group_membership_end"), nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            "(ended_at IS NULL) = (end_reason IS NULL) AND (ended_at IS NULL) = (ended_by IS NULL)",
            name="ended_together",
        ),
        Index(
            "uq_contributor_group_membership_live",
            "user_id",
            "group_id",
            unique=True,
            postgresql_where=text("ended_at IS NULL"),
        ),
        Index(
            "ix_contributor_group_membership_live_user_id",
            "user_id",
            postgresql_where=text("ended_at IS NULL"),
        ),
        Index(
            "ix_contributor_group_membership_live_group_id",
            "group_id",
            postgresql_where=text("ended_at IS NULL"),
        ),
    )
