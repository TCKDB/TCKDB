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

from collections.abc import Callable, Collection, Iterable, Mapping
from contextvars import ContextVar, Token
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.api.errors import NotFoundError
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
    "select": "a selection applies the wall itself and never considers reference records; the switch does not apply to it",
    "export": "an export applies the wall itself, from each record's stored basis (and counts what it leaves out); the switch only admits a CHEMKIN or Cantera record the request names",
    "export-selected": "an export of a selection, which never holds a reference-tier record; it checks the stored basis of its solve",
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


def listing_is_reference() -> bool:
    """Whether the list being built is the reference list (the second run a list makes under the switch)."""
    return current_read_profile().listing == "reference"


def current_reference_count() -> int | None:
    """The count this read recorded, or ``None`` when it counted none."""
    holder = _HOLDER.get()
    return None if holder is None else holder.value


def include_reference() -> bool:
    """``?include_reference`` as the request stated it (``False`` outside a read request)."""
    return current_read_profile().include_reference


# ---------------------------------------------------------------------------
# SQL
# ---------------------------------------------------------------------------


def scientific_basis_clause(review: Any) -> Any:
    """SQL over a (LEFT-joined) review alias: the record's stored basis is a scientific one. A missing row is not."""
    return review.evidence_basis.in_(sorted(SCIENTIFIC_RECORD_BASES, key=lambda basis: basis.value))


def listed_basis_clause(review: Any) -> Any:
    """SQL over a (LEFT-joined) review alias: the row belongs in the list being built.

    A scientific record under the scientific listing; a reference-tier one (a missing review row included) under the
    reference listing.
    """
    scientific = scientific_basis_clause(review)
    if not listing_is_reference():
        return scientific
    return or_(review.evidence_basis.is_(None), ~scientific)


def listed_by_badge(badge: Any) -> bool:
    """:func:`listed_basis_clause` for a badge already loaded."""
    return bool(badge.reference_tier) == listing_is_reference()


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
# Entries that exist only for reference records
# ---------------------------------------------------------------------------


def _owned_product(model: Any, fk: Any, id_column: Any, record_type: SubmissionRecordType, *, scientific: bool) -> Any:
    """``EXISTS`` a product row of ``model`` owned by ``id_column`` (and, with ``scientific``, with a scientific basis)."""
    stmt = select(model.id).where(fk == id_column)
    if not scientific:
        return stmt.correlate_except(model).exists()
    review = aliased(RecordReview)
    stmt = stmt.join(review, and_(review.record_type == record_type, review.record_id == model.id)).where(
        scientific_basis_clause(review)
    )
    return stmt.correlate_except(model, review).exists()


def reference_only_species_entry(id_column: Any) -> Any:
    """SQL: the species entry owns product records, none of them is scientific, and it has no calculation of its own.

    A product record is a thermo, statmech or transport row, whatever its review status, so the answer is the same
    under both profiles. An entry that owns none is not reference-only.
    """
    from app.db.models.calculation import Calculation
    from app.db.models.statmech import Statmech
    from app.db.models.thermo import Thermo
    from app.db.models.transport import Transport

    owned = (
        (Thermo, Thermo.species_entry_id, SubmissionRecordType.thermo),
        (Statmech, Statmech.species_entry_id, SubmissionRecordType.statmech),
        (Transport, Transport.species_entry_id, SubmissionRecordType.transport),
    )
    has_product = or_(*(_owned_product(m, fk, id_column, rt, scientific=False) for m, fk, rt in owned))
    has_scientific = or_(*(_owned_product(m, fk, id_column, rt, scientific=True) for m, fk, rt in owned))
    has_calculation = select(Calculation.id).where(Calculation.species_entry_id == id_column).correlate_except(Calculation).exists()
    return and_(has_product, ~has_scientific, ~has_calculation)


def reference_only_species_entry_sql(id_sql: str) -> str:
    """:func:`reference_only_species_entry` as SQL text over the entry-id expression ``id_sql``, for hand-written statements.

    The values are code constants, never request input, so they are rendered into the text.
    """
    from sqlalchemy import literal_column
    from sqlalchemy.dialects import postgresql

    predicate = reference_only_species_entry(literal_column(id_sql))
    return str(predicate.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def reference_only_reaction_entry(id_column: Any) -> Any:
    """SQL: the reaction entry owns kinetics, none of it is scientific, and it has no transition state.

    Known limit: a barrierless channel of a computed network has no transition state, so an entry that is one and also
    holds an unlinked kinetics row counts as reference-only although scientific network kinetics exist for it.
    """
    from app.db.models.kinetics import Kinetics
    from app.db.models.transition_state import TransitionState

    has_kinetics = _owned_product(Kinetics, Kinetics.reaction_entry_id, id_column, SubmissionRecordType.kinetics, scientific=False)
    has_scientific = _owned_product(Kinetics, Kinetics.reaction_entry_id, id_column, SubmissionRecordType.kinetics, scientific=True)
    has_ts = select(TransitionState.id).where(TransitionState.reaction_entry_id == id_column).correlate_except(TransitionState).exists()
    return and_(has_kinetics, ~has_scientific, ~has_ts)


def entry_listed_predicate(only_reference: Any) -> Any:
    """The entry belongs in the list being built: not reference-only in the scientific list, reference-only in the other."""
    return only_reference if listing_is_reference() else ~only_reference


def reference_only_entry_ids(session: Session, kind: SubmissionRecordType, ids: Iterable[int]) -> set[int]:
    """Which of the species entries (``kind`` ``species_entry``) or reaction entries (``reaction_entry``) are reference-only."""
    from app.db.models.reaction import ReactionEntry
    from app.db.models.species import SpeciesEntry

    found = set(ids)
    if not found:
        return set()
    if kind is SubmissionRecordType.species_entry:
        model, predicate = SpeciesEntry, reference_only_species_entry(SpeciesEntry.id)
    else:
        model, predicate = ReactionEntry, reference_only_reaction_entry(ReactionEntry.id)
    return set(session.scalars(select(model.id).where(model.id.in_(found), predicate)))


def apply_entry_wall(session: Session, kind: SubmissionRecordType, entries: list[Any]) -> tuple[list[Any], list[Any]]:
    """Split ``entries`` (ORM entry rows) by the entry wall: ``(the entries this listing keeps, the reference-only ones)``.

    The scientific listing keeps the entries that are not reference-only, the reference listing the ones that are. The
    caller narrows the reference-only entries by its own later filters and passes them to `count_reference_entries`.
    """
    if not entries or not wall_active():
        return entries, []
    only = reference_only_entry_ids(session, kind, (e.id for e in entries))
    return [e for e in entries if (e.id in only) == listing_is_reference()], [e for e in entries if e.id in only]


def count_reference_entries(
    session: Session,
    kind: SubmissionRecordType,
    reference_only: list[Any],
    *,
    include_rejected: bool,
    include_deprecated: bool,
    min_review_status: RecordReviewStatus | None = None,
) -> None:
    """Count the reference-only entries with a status the request's own filters allow, under either listing and profile.

    ``reference_only`` must already be narrowed by every other filter the request applies, so the count equals what the
    reference listing returns.
    """
    if not wall_active():
        return
    statuses = count_statuses(
        include_rejected=include_rejected, include_deprecated=include_deprecated, min_review_status=min_review_status
    )
    ids = [e.id for e in reference_only]
    reviewed = (
        dict(
            session.execute(
                select(RecordReview.record_id, RecordReview.status).where(
                    RecordReview.record_type == kind, RecordReview.record_id.in_(ids)
                )
            ).all()
        )
        if ids
        else {}
    )
    counted = sum(1 for i in ids if reviewed.get(i, RecordReviewStatus.not_reviewed) in statuses)
    record_reference_entry_count(counted, scope=kind.value)


# ---------------------------------------------------------------------------
# The count the response reports
# ---------------------------------------------------------------------------


class ReferenceCountHolder:
    """One count per scope; a repeated scope replaces its earlier count, different scopes are summed."""

    def __init__(self) -> None:
        self.counts: dict[object, int] = {}
        #: The scopes whose count is of entries (species or reaction entries), not of product records.
        self.entry_scopes: set[object] = set()

    @property
    def value(self) -> int | None:
        return sum(self.counts.values()) if self.counts else None

    @property
    def counted(self) -> str:
        """``entries`` when every count is of entries, else ``records``."""
        return "entries" if self.counts and set(self.counts) <= self.entry_scopes else "records"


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


def record_reference_entry_count(n: int, *, scope: object) -> None:
    """Remember how many reference-only species or reaction entries this read left out. A no-op outside a read request."""
    holder = _HOLDER.get()
    if holder is not None:
        key = ("entries", scope)
        holder.counts[key] = int(n)
        holder.entry_scopes.add(key)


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
    echo.reference_tier = None if n is None else ReferenceTierEcho(not_shown=n, counted=holder.counted)


# ---------------------------------------------------------------------------
# Selections
# ---------------------------------------------------------------------------


def split_reference(badges: Mapping[int, Any], ids: Iterable[int]) -> tuple[list[int], list[int]]:
    """``(the ids whose stored basis is scientific, the ids that are reference tier)``, in the given order.

    A selection never considers a reference-tier record, on any route and under either profile.
    """
    scientific: list[int] = []
    reference: list[int] = []
    for i in ids:
        (reference if badges[i].reference_tier else scientific).append(i)
    return scientific, reference


def selection_reference_count(
    badges: Mapping[int, Any],
    reference: list[int],
    *,
    keep: Callable[[list[int]], list[int]],
    include_rejected: bool,
    include_deprecated: bool,
    min_review_status: RecordReviewStatus | None = None,
) -> int:
    """How many reference-tier records the selection left out: those the caller's filters (``keep``) and review options admit.

    The read profile's record floor is not applied, as for every other count of the wall.
    """
    statuses = count_statuses(
        include_rejected=include_rejected, include_deprecated=include_deprecated, min_review_status=min_review_status
    )
    return sum(1 for i in keep(reference) if badges[i].status in statuses)


def selection_reference_block(not_shown: int) -> dict[str, Any]:
    """The ``reference_tier`` block of a selection response and manifest."""
    return {"not_shown": int(not_shown), "counted": "records", "include_reference": "not_applicable"}


# ---------------------------------------------------------------------------
# The detail answer
# ---------------------------------------------------------------------------


def reference_tier_not_found(kind_label: str, *, ref: str | None, record_type: SubmissionRecordType) -> NotFoundError:
    """The 404 a detail read of a reference-tier record answers without the switch.

    The text says the record exists; it is built from the code and the request's own values only. Echoes the ref, never a row id.
    """
    detail = f"{kind_label} exists but is reference tier; read it with {INCLUDE_WITH}"
    if ref is not None:
        detail += f" ({kind_label}_ref={ref!r})"
    return NotFoundError(
        detail,
        code=REFERENCE_TIER_CODE,
        context={"record_type": record_type.value, "include_with": INCLUDE_WITH},
    )


__all__ = [
    "INCLUDE_WITH",
    "REFERENCE_TIER_CODE",
    "TIER_EXEMPT_PREFIXES",
    "TIER_EXEMPT_SEGMENTS",
    "ReferenceCountHolder",
    "apply_entry_wall",
    "count_reference_entries",
    "count_reference_from_badges",
    "count_reference_sql",
    "count_statuses",
    "current_reference_count",
    "ensure_reference_count",
    "entry_listed_predicate",
    "include_reference",
    "is_reference_tier",
    "listed_basis_clause",
    "listed_by_badge",
    "listing_is_reference",
    "record_reference_count",
    "record_reference_entry_count",
    "reference_count_sql",
    "reference_ids",
    "reference_only_entry_ids",
    "reference_only_reaction_entry",
    "reference_only_species_entry",
    "reference_only_species_entry_sql",
    "reference_predicate",
    "reference_tier_not_found",
    "reset_count_holder",
    "scientific_basis_clause",
    "scientific_exists",
    "scientific_predicate",
    "scientific_values",
    "selection_reference_block",
    "selection_reference_count",
    "set_count_holder",
    "split_reference",
    "stamp_reference_tier",
    "tier_exempt",
    "wall_active",
]
