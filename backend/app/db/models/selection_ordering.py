"""Stored, versioned selection orderings.

An ordering is a curation record: a name, a version, an author and an ordered list of rules from the closed vocabulary
in ``tckdb_schemas.selection_ordering``. It orders the candidates a selection already found eligible and changes,
averages, corrects and hides no value. A published version never changes; a change is a new version, enforced by a
trigger that rejects ``UPDATE``, ``DELETE`` and ``TRUNCATE`` on ``selection_ordering``.

``selection_ordering_default`` names the ordering a selection applies when its request names none. It is the one mutable
row here.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedByMixin, PublicRefMixin, TimestampMixin
from app.db.models.common import SelectionOrderingAuthorKind

#: The one scope an instance default is stored under.
DEFAULT_SCOPE_INSTANCE = "instance"


class SelectionOrdering(Base, TimestampMixin, CreatedByMixin, PublicRefMixin):
    """One published version of a named ordering. Append-only."""

    __tablename__ = "selection_ordering"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    author_kind: Mapped[SelectionOrderingAuthorKind] = mapped_column(
        SAEnum(SelectionOrderingAuthorKind, name="selection_ordering_author_kind"), nullable=False
    )
    rule_vocabulary_version: Mapped[int] = mapped_column(Integer, nullable=False)
    rules: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    rules_digest: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        UniqueConstraint("name", "version", name="uq_selection_ordering_name_version"),
        CheckConstraint("name ~ '^[a-z][a-z0-9_]{0,63}$'", name="name_token"),
        CheckConstraint("version >= 1", name="version_positive"),
        CheckConstraint("rule_vocabulary_version >= 1", name="rule_vocabulary_version_positive"),
        CheckConstraint("jsonb_typeof(rules) = 'array' AND jsonb_array_length(rules) >= 1", name="rules_nonempty_array"),
        CheckConstraint("rules_digest ~ '^[0-9a-f]{64}$'", name="rules_digest_hex"),
        CheckConstraint(
            "(author_kind = 'user') = (created_by IS NOT NULL)", name="author_kind_matches_created_by"
        ),
    )


class SelectionOrderingDefault(Base):
    """The ordering a selection applies when its request names none."""

    __tablename__ = "selection_ordering_default"

    scope: Mapped[str] = mapped_column(String(16), primary_key=True)
    ordering_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("selection_ordering.id", deferrable=True, initially="IMMEDIATE"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=False), server_default=func.now(), nullable=False
    )

    __table_args__ = (CheckConstraint(f"scope = '{DEFAULT_SCOPE_INSTANCE}'", name="scope_instance"),)


__all__ = ["DEFAULT_SCOPE_INSTANCE", "SelectionOrdering", "SelectionOrderingDefault"]
