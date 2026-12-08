"""The reference-tier wall of the read surface.

A product record (thermo, kinetics, statmech, transport, network solve; a network kinetics fit through its solve) is
**reference tier** when its stored evidence basis (``record_review.evidence_basis``) is not one of
:data:`~app.services.evidence_basis.SCIENTIFIC_RECORD_BASES`, or when it has no review row (a missing basis is not
a scientific one). The basis is read as stored; nothing here derives it.

What the wall does on a read:

* a list, search or count never includes a reference-tier record, under either profile;
* a detail read of one answers 404 ``record_is_reference_tier`` unless ``include_reference=true``, and then serves it
  under ``reference_record``, never ``record``;
* a nested pointer from a shown record to one is withheld (``ref_guard``);
* a response that names a reference-tier record as its subject fails loudly (:class:`ReferenceSubjectShown`), so a
  service that forgot the filter cannot leak.

The wall is a property of the request's resolved profile (``ResolvedReadProfile.reference_wall``): on for every
profiled read except the routes in :data:`TIER_EXEMPT_SEGMENTS` / :data:`TIER_EXEMPT_PREFIXES`, off outside a read
request (workers, scripts, curation).
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from contextvars import ContextVar, Token
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.api.errors import NotFoundError, not_found
from app.db.models.common import EvidenceBasis, RecordReviewStatus, SubmissionRecordType
from app.db.models.record_review import RecordReview
from app.services.evidence_basis import PRODUCT_RECORD_TYPES, SCIENTIFIC_RECORD_BASES
from app.services.scientific_read.profile import current_read_profile

#: The query string that lifts the wall for a detail read.
INCLUDE_WITH = "include_reference=true"

#: The code a detail read of a reference-tier record answers without the switch.
REFERENCE_TIER_CODE = "record_is_reference_tier"

#: Path segments of a route that is outside the wall, each with the reason. A route is exempt when its template has
#: the segment.
TIER_EXEMPT_SEGMENTS: Mapping[str, str] = {
    "select": "a selection reads the whole population itself; the switch does not apply to it here",
    "export": "an export reads the whole population itself; the switch does not apply to it here",
    "export-selected": "an export of a selection; the switch does not apply to it here",
}

#: Route-template prefixes outside the wall, each with the reason.
TIER_EXEMPT_PREFIXES: Mapping[str, str] = {
    "/api/v1/scientific/releases": "a release names the records its curators chose",
}


def tier_exempt(route_path: str) -> bool:
    """Whether the route template is outside the wall (:data:`TIER_EXEMPT_SEGMENTS`, :data:`TIER_EXEMPT_PREFIXES`)."""
    if any(route_path == p or route_path.startswith(p + "/") for p in TIER_EXEMPT_PREFIXES):
        return True
    return any(segment in TIER_EXEMPT_SEGMENTS for segment in route_path.split("/"))


def scientific_values() -> list[str]:
    """The stored basis values of a scientific record, sorted."""
    return sorted(basis.value for basis in SCIENTIFIC_RECORD_BASES)


def is_reference_tier(basis: EvidenceBasis | None) -> bool:
    """Whether a stored basis is reference tier. ``None`` (no review row, or no basis stored) is."""
    return basis not in SCIENTIFIC_RECORD_BASES


def wall_active(record_type: SubmissionRecordType | None = None, *, profile: Any = None) -> bool:
    """Whether the wall applies to ``record_type`` under the request's profile (any product type when ``None``)."""
    profile = profile if profile is not None else current_read_profile()
    if not profile.reference_wall:
        return False
    return record_type is None or record_type in PRODUCT_RECORD_TYPES


def include_reference() -> bool:
    """``?include_reference`` as the request stated it (``False`` outside a read request)."""
    return current_read_profile().include_reference


# ---------------------------------------------------------------------------
# SQL
# ---------------------------------------------------------------------------


def scientific_basis_clause(review: Any) -> Any:
    """SQL over a (LEFT-joined) review alias: the record's stored basis is a scientific one. A missing row is not."""
    return review.evidence_basis.in_(sorted(SCIENTIFIC_RECORD_BASES, key=lambda basis: basis.value))


def scientific_exists(id_column: Any, record_type: SubmissionRecordType) -> Any:
    """A SQL condition true for the rows of ``record_type`` whose stored basis is a scientific one."""
    # An alias, so the subquery never auto-correlates to a ``RecordReview`` the enclosing statement joins.
    review = aliased(RecordReview)
    return (
        select(review.id)
        .where(review.record_type == record_type, review.record_id == id_column, scientific_basis_clause(review))
        .exists()
    )


def scientific_predicate(id_column: Any, record_type: SubmissionRecordType, *, profile: Any = None) -> Any:
    """:func:`scientific_exists` when the wall applies to ``record_type``, else ``None`` (no condition to add)."""
    if not wall_active(record_type, profile=profile):
        return None
    return scientific_exists(id_column, record_type)


def reference_predicate(id_column: Any, record_type: SubmissionRecordType, *, profile: Any = None) -> Any:
    """The positive form: true for the reference-tier rows. ``None`` when the wall does not apply."""
    scientific = scientific_predicate(id_column, record_type, profile=profile)
    return None if scientific is None else ~scientific


def reference_ids(
    session: Session,
    *,
    record_type: SubmissionRecordType,
    record_ids: Iterable[int],
    profile: Any = None,
) -> set[int]:
    """Which of ``record_ids`` are reference tier. One statement; none when the wall does not apply."""
    ids = set(record_ids)
    if not ids or not wall_active(record_type, profile=profile):
        return set()
    found = dict(
        session.execute(
            select(RecordReview.record_id, RecordReview.evidence_basis).where(
                RecordReview.record_type == record_type, RecordReview.record_id.in_(ids)
            )
        ).all()
    )
    return {rid for rid in ids if is_reference_tier(found.get(rid))}


def count_statuses(
    *, include_rejected: bool, include_deprecated: bool, min_review_status: RecordReviewStatus | None = None
) -> set[RecordReviewStatus]:
    """The review statuses a request's own options keep, without the profile's record floor.

    What the reference count is counted over: a reference-tier record the request's own filters would have listed.
    """
    from app.schemas.reads.scientific_common import default_visible_statuses, status_at_or_above

    base = default_visible_statuses(include_rejected=include_rejected, include_deprecated=include_deprecated)
    return base & status_at_or_above(min_review_status) if min_review_status is not None else set(base)


def reference_count_sql(
    session: Session,
    *,
    record_type: SubmissionRecordType,
    ids: Any,
    statuses: Collection[RecordReviewStatus],
) -> int:
    """How many of the matched records are reference tier and have a status in ``statuses``. One statement.

    ``ids`` is a ``select`` of one id column, or a list of ids. A record with no review row is reference tier and
    ``not_reviewed``.
    """
    if isinstance(ids, (list, tuple, set, frozenset)):
        ids = list(ids)
        if not ids:
            return 0
        condition: Any = RecordReview.record_id.in_(ids)
        id_source = None
    else:
        id_source = ids.subquery() if hasattr(ids, "subquery") else ids
        condition = None
    status_list = sorted(statuses, key=lambda s: s.value)
    if not status_list:
        return 0
    if id_source is None:
        reviewed = session.execute(
            select(RecordReview.record_id, RecordReview.status, RecordReview.evidence_basis).where(
                RecordReview.record_type == record_type, condition
            )
        ).all()
        known = {rid: (status, basis) for rid, status, basis in reviewed}
        total = 0
        for rid in ids:
            status, basis = known.get(rid, (RecordReviewStatus.not_reviewed, None))
            if is_reference_tier(basis) and status in statuses:
                total += 1
        return total
    id_col = next(iter(id_source.c))
    review = RecordReview.__table__.alias()
    not_reviewed = RecordReviewStatus.not_reviewed
    return int(
        session.scalar(
            select(func.count())
            .select_from(id_source)
            .outerjoin(review, and_(review.c.record_type == record_type, review.c.record_id == id_col))
            .where(
                or_(review.c.evidence_basis.is_(None), ~review.c.evidence_basis.in_(scientific_values())),
                or_(
                    review.c.status.in_(status_list),
                    and_(review.c.status.is_(None), not_reviewed in statuses),
                ),
            )
        )
        or 0
    )


# ---------------------------------------------------------------------------
# The count the response reports
# ---------------------------------------------------------------------------


class ReferenceCountHolder:
    """One count per scope; a repeated scope replaces its earlier count, different scopes are summed."""

    def __init__(self) -> None:
        self.counts: dict[object, int] = {}

    @property
    def value(self) -> int | None:
        return sum(self.counts.values()) if self.counts else None


_HOLDER: ContextVar[ReferenceCountHolder | None] = ContextVar("tckdb_reference_tier_count", default=None)


def set_count_holder() -> Token:
    return _HOLDER.set(ReferenceCountHolder())


def reset_count_holder(token: Token) -> None:
    _HOLDER.reset(token)


def record_reference_count(n: int, *, scope: object = None) -> None:
    """Remember how many reference-tier records this read left out. A no-op outside a read request."""
    holder = _HOLDER.get()
    if holder is not None:
        holder.counts[scope] = int(n)


def ensure_reference_count(record_type: SubmissionRecordType) -> None:
    """Make the count known (zero) for a read that found nothing to count, without replacing a count already made."""
    holder = _HOLDER.get()
    if holder is not None and wall_active(record_type):
        holder.counts.setdefault(("none_found", record_type), 0)


def count_reference_from_badges(
    badges: Mapping[int, Any],
    ids: Iterable[int],
    *,
    record_type: SubmissionRecordType,
    include_rejected: bool,
    include_deprecated: bool,
    min_review_status: RecordReviewStatus | None = None,
    scope: object = None,
) -> None:
    """Record how many of ``ids`` are reference tier, counted from badges the read already loaded (no statement)."""
    if not wall_active(record_type):
        return
    statuses = count_statuses(
        include_rejected=include_rejected, include_deprecated=include_deprecated, min_review_status=min_review_status
    )
    record_reference_count(
        sum(1 for i in ids if badges[i].reference_tier and badges[i].status in statuses), scope=scope
    )


def count_reference_sql(
    session: Session,
    *,
    record_type: SubmissionRecordType,
    ids: Any,
    include_rejected: bool,
    include_deprecated: bool,
    min_review_status: RecordReviewStatus | None = None,
    scope: object = None,
) -> None:
    """Record how many of the matched ``ids`` are reference tier, in one statement."""
    if not wall_active(record_type):
        return
    statuses = count_statuses(
        include_rejected=include_rejected, include_deprecated=include_deprecated, min_review_status=min_review_status
    )
    record_reference_count(reference_count_sql(session, record_type=record_type, ids=ids, statuses=statuses), scope=scope)


def stamp_reference_tier(payload: object) -> None:
    """Write the recorded count into a response envelope's ``request`` echo (when that echo has the field)."""
    from app.schemas.reads.scientific_common import ReferenceTierEcho

    holder = _HOLDER.get()
    echo = getattr(payload, "request", None)
    if holder is None or echo is None or not hasattr(echo, "reference_tier"):
        return
    n = holder.value
    echo.reference_tier = None if n is None else ReferenceTierEcho(not_shown=n)


# ---------------------------------------------------------------------------
# The detail answer
# ---------------------------------------------------------------------------


def reference_tier_not_found(kind_label: str, *, ref: str | None, record_type: SubmissionRecordType) -> NotFoundError:
    """The 404 a detail read of a reference-tier record answers without the switch. Echoes the ref, never a row id."""
    return not_found(
        kind_label,
        ref=ref,
        code=REFERENCE_TIER_CODE,
        context={"record_type": record_type.value, "include_with": INCLUDE_WITH},
    )


__all__ = [
    "INCLUDE_WITH",
    "REFERENCE_TIER_CODE",
    "TIER_EXEMPT_PREFIXES",
    "TIER_EXEMPT_SEGMENTS",
    "ReferenceCountHolder",
    "count_reference_from_badges",
    "count_reference_sql",
    "count_statuses",
    "ensure_reference_count",
    "include_reference",
    "is_reference_tier",
    "record_reference_count",
    "reference_count_sql",
    "reference_ids",
    "reference_predicate",
    "reference_tier_not_found",
    "reset_count_holder",
    "scientific_basis_clause",
    "scientific_exists",
    "scientific_predicate",
    "scientific_values",
    "set_count_holder",
    "stamp_reference_tier",
    "tier_exempt",
    "wall_active",
]
