"""The one place that locks ``record_review`` rows.

Every transaction that locks review rows does it through
:func:`lock_review_rows`, which first locks the roots of the records, then takes
the review rows in one statement ordered by record type name and then review
row id. Updating the review row of an approved record locks that record's root
inside the database, so the roots come first for every caller: two transactions
that lock overlapping rows wait for each other instead of deadlocking. A caller
locks every row it will judge or change in one call, before it reads them.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from sqlalchemy import String as SAString
from sqlalchemy import cast, select, text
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


def _pairs(keys: Iterable[tuple[Any, int]]) -> list[tuple[str, int]]:
    return sorted({(getattr(record_type, "value", record_type), int(record_id)) for record_type, record_id in keys})


def lock_record_roots(session: Session, keys: Iterable[tuple[Any, int]]) -> set[ReviewKey]:
    """Lock the roots of the accepted-science records among ``keys`` by type name and id; return those found.

    One statement per record type. A key of a type with no root, or whose root
    is gone, is not returned.
    """
    from app.services.accepted_science import scientific_root_tables  # imported late: it reaches the API errors

    tables = scientific_root_tables()
    by_type: dict[str, list[int]] = {}
    for record_type, record_id in _pairs(keys):
        if record_type in tables:
            by_type.setdefault(record_type, []).append(record_id)
    found: set[ReviewKey] = set()
    for record_type, ids in by_type.items():
        rows = session.execute(
            text(f"SELECT id FROM {tables[record_type]} WHERE id = ANY(:ids) ORDER BY id FOR UPDATE"),
            {"ids": ids},
        )
        found |= {(SubmissionRecordType(record_type), row.id) for row in rows}
    return found


def lock_review_rows(session: Session, keys: Iterable[tuple[Any, int]], *, roots: bool = True) -> list[Any]:
    """Lock the review rows of ``keys`` and return them as ``(id, record_type, record_id, status)`` rows.

    ``keys`` are ``(record type or its value, record id)``. A record with no
    review row is skipped. The rows come back in the order they were locked.
    The roots are locked first unless the caller did so for these keys
    (``roots=False``).
    """
    keys = list(keys)
    pairs = _pairs(keys)
    if not pairs:
        return []
    if roots:
        lock_record_roots(session, keys)
    return list(
        session.execute(_LOCK, {"types": [pair[0] for pair in pairs], "ids": [pair[1] for pair in pairs]}).all()
    )


def lock_reviews(session: Session, keys: Iterable[ReviewKey], *, roots: bool = True) -> list[RecordReview]:
    """:func:`lock_review_rows`, returning the rows as review objects read again after the lock, in lock order."""
    session.flush()
    ids = [row.id for row in lock_review_rows(session, keys, roots=roots)]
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


__all__ = ["ReviewKey", "lock_record_roots", "lock_review_rows", "lock_reviews"]
