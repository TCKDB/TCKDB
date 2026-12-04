"""The one place that locks ``record_review`` rows.

Every transaction that locks review rows does it through
:func:`lock_review_rows`, which takes them in one statement ordered by record
type name and then review row id. Two transactions that lock overlapping rows
therefore wait for each other instead of deadlocking. A caller locks every row
it will judge or change in one call, before it reads them; a caller that also
locks record roots takes those first.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import cast, select, text
from sqlalchemy import String as SAString
from sqlalchemy.orm import Session

from app.db.models.common import SubmissionRecordType
from app.db.models.record_review import RecordReview

ReviewKey = tuple[SubmissionRecordType, int]

_LOCK = text(
    "SELECT r.id, r.record_type::text AS record_type, r.record_id, r.status::text AS status "
    "FROM record_review r "
    "JOIN unnest(CAST(:types AS text[]), CAST(:ids AS bigint[])) AS k(record_type, record_id) "
    "ON r.record_type = CAST(k.record_type AS submission_record_type) AND r.record_id = k.record_id "
    "ORDER BY r.record_type::text, r.id FOR UPDATE OF r"
)


def lock_review_rows(session: Session, keys: Iterable[tuple[Any, int]]) -> list[Any]:
    """Lock the review rows of ``keys`` and return them as ``(id, record_type, record_id, status)`` rows.

    ``keys`` are ``(record type or its value, record id)``. A record with no
    review row is skipped. The rows come back in the order they were locked.
    """
    pairs = sorted({(getattr(record_type, "value", record_type), int(record_id)) for record_type, record_id in keys})
    if not pairs:
        return []
    return list(
        session.execute(_LOCK, {"types": [pair[0] for pair in pairs], "ids": [pair[1] for pair in pairs]}).all()
    )


def lock_reviews(session: Session, keys: Iterable[ReviewKey]) -> list[RecordReview]:
    """:func:`lock_review_rows`, returning the rows as review objects read again after the lock, in lock order."""
    session.flush()
    ids = [row.id for row in lock_review_rows(session, keys)]
    if not ids:
        return []
    return list(
        session.scalars(
            select(RecordReview)
            .where(RecordReview.id.in_(ids))
            .order_by(cast(RecordReview.record_type, SAString), RecordReview.id)
            .execution_options(populate_existing=True)
        )
    )


__all__ = ["ReviewKey", "lock_review_rows", "lock_reviews"]
