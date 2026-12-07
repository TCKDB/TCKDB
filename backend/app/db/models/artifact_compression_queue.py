"""Artifact objects waiting to be stored compressed.

Operational state of one deployment, not science: a row names a content digest whose object is still held uncompressed,
and is deleted once the compressed object is verified and the rows pointing at it are switched. A failed attempt
pushes ``next_attempt_at`` out; a digest whose raw object is corrupt or missing leaves the queue. Excluded from
``tckdb.archive``.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import CHAR, CheckConstraint, DateTime, Integer, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ArtifactCompressionQueue(Base):
    """One content digest awaiting compression."""

    __tablename__ = "artifact_compression_queue"

    sha256: Mapped[str] = mapped_column(CHAR(64), primary_key=True)
    enqueued_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now())
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name="sha256_lower_hex"),
        CheckConstraint("attempts >= 0", name="attempts_not_negative"),
    )
