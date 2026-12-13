"""Service helpers for the per-record review/trust state.

``record_review`` carries the consumer-facing trust state of one
scientific record. It is orthogonal to:

* ``submission.status`` — moderation lifecycle of a contribution event,
* ``submission_record_link`` — index from a submission to its records,
* ``species_entry_review`` — per-species attribution of who reviewed in
  what role.

All mutations funnel through this module so the transition policy and
self-approval guard live in one place.

Transition policy (set in :data:`_ALLOWED_TRANSITIONS`):

* ``not_reviewed`` → ``under_review``, ``approved``, ``rejected``, ``deprecated``
* ``under_review`` → ``approved``, ``rejected``, ``not_reviewed``
* ``approved``    → ``under_review``, ``deprecated``
* ``rejected``    → ``under_review``, ``deprecated``
* ``deprecated``  → ``under_review``, ``approved``

Disallowed by default — these intentionally route through
``under_review`` so a re-review is recorded:

* ``approved`` → ``rejected``, ``rejected`` → ``approved``,
  ``deprecated`` → ``rejected``.

Self-approval guard: an actor who deposited a record cannot transition it to
``approved``. Shared identities (species, reaction, species entry, conformer
group) are refused only to their sole depositor, judged on the review row's
``created_by``, the record's own ``created_by`` and linked-submission
uploaders. Every other record is refused to its depositor, judged on its own
``created_by`` and the review row's (linked uploaders only when both are NULL).
Other transitions a creator can perform if they have the curator/admin role.

Rejected-identity guard: a record moves to ``under_review`` or ``approved``, from any status, only while no
identity record it holds is rejected (``identity_record_rejected``, 409); ``deprecated`` stays open.

The transition table, the rejected-identity guard and the self-approval guard are judged for a whole batch by
:func:`approval_blocks`, which the submission approval plan and its act use; the single-record path judges the
same rules one record at a time, so a plan lists as blocked what a ``PATCH`` refuses.

Evidence basis guard: a statmech, thermo, kinetics, transport or network solve
record moves to ``approved`` only when its evidence basis, derived again inside
the transaction, is ``calculations_with_outputs``
(``reference_record_not_approvable``, 409). Every other status stays open to it.

Evidence gap guard: such a record also moves to ``approved`` only while it has no named gap
(``evidence_gaps_open``, 409); an approved record that has one is neither revoked nor refused a re-stamp.

Required-source guard: such a record is refused a move to ``approved`` unless every source it rests on is approved
at that moment (``required_sources_not_approved``, 409; the sources are those of :mod:`app.services.review_sources`,
identities never gate). A source reopened later does not change a record that is approved already, and that record is
not asked again. A bulk approval approves a source before the
record resting on it and, given ``refused_out``, leaves a record whose sources stay open as it is and reports it.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from sqlalchemy import and_, func, or_, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.api.errors import DomainError, RecordReviewConflict, RecordSelfApprovalForbidden, RecordSelfCheckForbidden
from app.db.models.app_user import AppUser
from app.db.models.calculation import CalculationArtifact
from app.db.models.common import (
    AppUserRole,
    EvidenceBasis,
    EvidenceGap,
    RecordReviewEventKind,
    RecordReviewStatus,
    SubmissionRecordType,
    SubmissionStatus,
)
from app.db.models.record_review import RecordReview, RecordReviewEvent
from app.db.models.scientific_record_supersession import ScientificRecordSupersession
from app.db.models.submission import Submission, SubmissionRecordLink
from app.services.accepted_science import scientific_root_tables, supersession_subject
from app.services.deposit_warnings import note_deposit_targets
from app.services.evidence_basis import (
    APPROVABLE_BASES,
    PRODUCT_RECORD_TYPES,
    Evidence,
    derive_evidence,
    stamp_evidence_basis,
)
from app.services.evidence_basis_recheck import (
    calculations_read_by,
    dependents_of_calculations,
    recheck_records,
)
from app.services.record_models import RECORD_MODELS
from app.services.record_refs import resolve_record_public_refs
from app.services.record_source_tasks import open_tasks_for_withdrawn
from app.services.review_row_locks import lock_record_roots, lock_reviews
from app.services.review_sources import (
    WITHDRAWN_STATUSES,
    dependency_depth,
    describe_sources,
    required_source_closure,
    required_source_keys,
    required_sources,
    review_statuses,
    unapproved_required,
)

_CURATION_ROLES = frozenset({AppUserRole.curator, AppUserRole.admin})

#: Role recorded on ``submission_record_link`` rows for artifact evidence.
_ARTIFACT_LINK_ROLE = "artifact"

#: Uniqueness scope that makes "one review row per record" true.
_RECORD_REVIEW_UNIQUE_CONSTRAINT = "uq_record_review_record"

#: Uniqueness scope for ``(submission, record, role)`` attachment.
_RECORD_LINK_UNIQUE_CONSTRAINT = "uq_submission_record_link_identity"

_TERMINAL_STATUSES = frozenset(
    {
        RecordReviewStatus.approved,
        RecordReviewStatus.rejected,
        RecordReviewStatus.deprecated,
    }
)

_ACTIVE_STATUSES = frozenset({RecordReviewStatus.under_review, RecordReviewStatus.approved})

_ALLOWED_TRANSITIONS: dict[RecordReviewStatus, frozenset[RecordReviewStatus]] = {
    RecordReviewStatus.not_reviewed: frozenset(
        {
            RecordReviewStatus.under_review,
            RecordReviewStatus.approved,
            RecordReviewStatus.rejected,
            RecordReviewStatus.deprecated,
        }
    ),
    RecordReviewStatus.under_review: frozenset(
        {
            RecordReviewStatus.approved,
            RecordReviewStatus.rejected,
            RecordReviewStatus.not_reviewed,
        }
    ),
    RecordReviewStatus.approved: frozenset(
        {
            RecordReviewStatus.under_review,
            RecordReviewStatus.deprecated,
        }
    ),
    RecordReviewStatus.rejected: frozenset(
        {
            RecordReviewStatus.under_review,
            RecordReviewStatus.deprecated,
        }
    ),
    RecordReviewStatus.deprecated: frozenset(
        {
            RecordReviewStatus.under_review,
            RecordReviewStatus.approved,
        }
    ),
}


@dataclass(frozen=True)
class RecordRef:
    """``(record_type, record_id)`` pair, the natural key for review rows."""

    record_type: SubmissionRecordType
    record_id: int


def _now_naive_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _require_curator(actor: AppUser) -> None:
    if actor.role not in _CURATION_ROLES:
        raise DomainError("Curator or admin role required for this action")


def _check_transition_allowed(
    *,
    from_status: RecordReviewStatus,
    to_status: RecordReviewStatus,
) -> None:
    """Raise :class:`DomainError` if the requested transition is disallowed.

    Same-status transitions (``X → X``) are silently allowed: they are
    no-ops and the caller may rely on idempotent behaviour.
    """
    if from_status == to_status:
        return
    allowed = _ALLOWED_TRANSITIONS.get(from_status, frozenset())
    if to_status not in allowed:
        raise DomainError(
            f"Disallowed record-review transition: {from_status.value} -> "
            f"{to_status.value} (route through 'under_review' instead)."
        )


def _emit_review_event(
    session: Session,
    *,
    review: RecordReview,
    event_kind: RecordReviewEventKind,
    from_status: Optional[RecordReviewStatus],
    to_status: Optional[RecordReviewStatus],
    actor_user_id: Optional[int] = None,
    reason: Optional[str] = None,
    submission_audit_event_id: Optional[int] = None,
) -> RecordReviewEvent:
    """Append one immutable history event to a review row.

    Events are append-only and nothing ever updates or deletes them. Status
    events are written here; ``basis_change`` events by
    :func:`app.services.evidence_basis.stamp_evidence_basis`, which are not part of
    a submission approval and carry no ``submission_audit_event_id``.
    """
    event = RecordReviewEvent(
        record_review_id=review.id,
        event_kind=event_kind,
        from_status=from_status,
        to_status=to_status,
        actor_user_id=actor_user_id,
        reason=reason,
        submission_audit_event_id=submission_audit_event_id,
    )
    session.add(event)
    session.flush()
    return event


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------


def get_record_review(
    session: Session,
    *,
    record_type: SubmissionRecordType,
    record_id: int,
) -> Optional[RecordReview]:
    """Return the current review row for ``(record_type, record_id)`` or ``None``.

    Callers that want to treat "no row" as ``not_reviewed`` should do so
    explicitly at the call site.
    """
    return session.scalar(
        select(RecordReview).where(
            RecordReview.record_type == record_type,
            RecordReview.record_id == record_id,
        )
    )


def list_record_reviews(
    session: Session,
    *,
    record_type: Optional[SubmissionRecordType] = None,
    status: Optional[RecordReviewStatus] = None,
    submission_id: Optional[int] = None,
    limit: int = 50,
    offset: int = 0,
) -> list[RecordReview]:
    """Return review rows newest-first, optionally filtered."""
    stmt = select(RecordReview)
    if record_type is not None:
        stmt = stmt.where(RecordReview.record_type == record_type)
    if status is not None:
        stmt = stmt.where(RecordReview.status == status)
    if submission_id is not None:
        stmt = stmt.where(RecordReview.submission_id == submission_id)
    stmt = (
        stmt.order_by(RecordReview.created_at.desc(), RecordReview.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return list(session.scalars(stmt).all())


def list_record_review_events(
    session: Session,
    *,
    record_type: SubmissionRecordType,
    record_id: int,
    limit: Optional[int] = None,
    offset: int = 0,
) -> list[RecordReviewEvent]:
    """Return the append-only history for ``(record_type, record_id)``.

    Events are ordered chronologically (by ``id`` ascending). Returns an
    empty list when no ``record_review`` row exists for the record.
    ``limit`` and ``offset`` page the list; with no ``limit`` it is all of it.
    """
    stmt = (
        select(RecordReviewEvent)
        .join(
            RecordReview,
            RecordReviewEvent.record_review_id == RecordReview.id,
        )
        .where(
            RecordReview.record_type == record_type,
            RecordReview.record_id == record_id,
        )
        .order_by(RecordReviewEvent.id.asc())
        .offset(offset)
        .limit(limit)
    )
    return list(session.scalars(stmt).all())


# ---------------------------------------------------------------------------
# Writes
# ---------------------------------------------------------------------------


def _insert_or_adopt_review(
    session: Session,
    *,
    record_type: SubmissionRecordType,
    record_id: int,
    status: RecordReviewStatus,
    submission_id: Optional[int],
    created_by: Optional[int],
    note: Optional[str],
    evidence_basis: Optional[EvidenceBasis] = None,
    evidence_gaps: Optional[Iterable[EvidenceGap]] = None,
) -> tuple[RecordReview, bool]:
    """Create the review row for one record, or adopt a concurrent one.

    A product record's row is inserted with its evidence basis and gaps:
    ``evidence_basis`` and ``evidence_gaps`` when the caller derived them,
    otherwise derived here (``none`` and no gaps when the record does not exist).

    Returns ``(review, created)``. ``created`` is ``False`` when another
    transaction got there first — the caller must then *not* append a
    ``created`` event, because the row was only ever created once.

    **Why this is not a plain check-then-insert.** The review row's targets
    include reused identity rows — ``species_entry``, ``reaction_entry``,
    ``conformer_group`` — that resolution deliberately dedupes *across*
    uploads. Two contributors depositing against the same molecule at the
    same time therefore aim at the same ``(record_type, record_id)``. Before
    this, both read ``None``, both INSERTed, and the loser took a
    ``uq_record_review_record`` violation as the **last statement of its
    upload workflow** — poisoning a transaction that already held every
    scientific row it had just persisted, so ``get_write_db`` rolled the
    whole upload back. No exotic content was required: two people working on
    one shared species is the normal case for a shared database, and the
    window is not the instant between the SELECT and the INSERT but the
    *entire duration* of the winner's transaction, during which it holds the
    uncommitted unique-index entry.

    **Adopt rather than fail.** Losing the race is not a conflict; it is the
    documented outcome arriving by a different route. This helper already
    returns the existing row unchanged when it finds one, and the review row
    describes the *identity*, which both uploads legitimately share. Adopting
    therefore reaches exactly the state a sequential pair of uploads reaches,
    and nothing is lost: per-submission traceability lives in
    ``submission_record_link``, which is written per submission, so the
    loser's contribution is still fully attributed even though it did not
    author the review row. Failing instead would destroy a correct upload to
    protect a row that already says what the loser wanted it to say.

    **Why ``ON CONFLICT`` rather than a ``SAVEPOINT``.** The neighbouring
    identity resolvers (``resolve_species``, ``resolve_reaction``) use
    ``begin_nested()`` + ``IntegrityError``, but they insert *one* row per
    upload while this runs once per target — tens to hundreds of times for a
    single network upload. That many subtransactions push a transaction past
    PostgreSQL's 64-entry ``pg_subtrans`` cache and degrade concurrent
    readers. ``ON CONFLICT DO NOTHING`` needs no subtransaction, blocks on a
    concurrent uncommitted insert and then resolves cleanly rather than by
    raising, and — the part that matters most — leaves the database to
    discriminate the expected collision from a genuine integrity failure. An
    FK violation on ``submission_id`` still raises normally instead of being
    swallowed by a blanket ``except IntegrityError``.
    """
    values = {
        "record_type": record_type,
        "record_id": record_id,
        "status": status,
        "submission_id": submission_id,
        "created_by": created_by,
        "note": note,
    }
    if record_type in PRODUCT_RECORD_TYPES:
        if evidence_basis is None or evidence_gaps is None:
            derived = derive_evidence(session, record_type, [record_id]).get(record_id, Evidence(EvidenceBasis.none))
            evidence_basis = derived.basis if evidence_basis is None else evidence_basis
            evidence_gaps = derived.gaps if evidence_gaps is None else evidence_gaps
        values["evidence_basis"] = evidence_basis
        values["evidence_gaps"] = [gap.value for gap in evidence_gaps]
        values["basis_checked_at"] = _now_naive_utc()
        if values["evidence_gaps"]:
            values["gaps_changed_at"] = values["basis_checked_at"]
    # ``session.execute`` autoflushes, so anything the caller has pending —
    # the upload's scientific rows — is INSERTed before this statement and is
    # never entangled with it.
    inserted_id = session.execute(
        pg_insert(RecordReview)
        .values(**values)
        .on_conflict_do_nothing(constraint=_RECORD_REVIEW_UNIQUE_CONSTRAINT)
        .returning(RecordReview.id)
    ).scalar_one_or_none()

    if inserted_id is not None:
        review = session.get(RecordReview, inserted_id)
        assert review is not None  # just inserted in this transaction
        return review, True

    # Lost the race. Under READ COMMITTED the winner's row is visible now:
    # ``ON CONFLICT`` blocked until that transaction resolved.
    adopted = get_record_review(
        session, record_type=record_type, record_id=record_id
    )
    if adopted is None:  # pragma: no cover - would mean the conflict vanished
        raise DomainError(
            "Review row for this record conflicted on insert but could not be "
            "read back; the record's review state is indeterminate."
        )
    return adopted, False


def ensure_record_review(
    session: Session,
    *,
    record_type: SubmissionRecordType,
    record_id: int,
    status: RecordReviewStatus = RecordReviewStatus.not_reviewed,
    submission_id: Optional[int] = None,
    created_by: Optional[int] = None,
    note: Optional[str] = None,
    evidence_basis: Optional[EvidenceBasis] = None,
    evidence_gaps: Optional[Iterable[EvidenceGap]] = None,
) -> RecordReview:
    """Idempotently ensure a review row exists for ``(record_type, record_id)``.

    A row created here for a product record carries its evidence basis and
    gaps from the insert on; ``evidence_basis`` and ``evidence_gaps`` are for
    a caller that derived its whole batch itself.

    First call inserts. Subsequent calls return the existing row unchanged
    — this helper does not mutate ``status`` once written. Use
    :func:`set_record_review_status` (or ``bulk_*``) for status changes.

    Idempotent across transactions as well as within one: a concurrent
    upload that creates the row first is adopted rather than collided with.
    See :func:`_insert_or_adopt_review` for why that is the correct outcome.

    ``status=not_reviewed`` is the default, for internal/nested callers that
    create records outside a contribution event. It is also what both
    ingestion pathways — direct ``/uploads/*`` and hosted ``/bundles/submit``
    — now pass, explicitly, alongside a ``submission_id`` (see
    :class:`ReviewPolicy`). That agreement is a coincidence of *value*, not
    of meaning: callers must never rely on this helper inferring moderation
    context, and a pathway that stops passing the status explicitly has
    stopped recording one.
    """
    if status in _TERMINAL_STATUSES:
        # Terminal statuses require an explicit reviewer, so they can't be
        # ensured-on-create through this helper.
        raise DomainError(
            "ensure_record_review cannot create rows in a terminal status; "
            "use set_record_review_status for approved/rejected/deprecated."
        )

    existing = get_record_review(
        session, record_type=record_type, record_id=record_id
    )
    if existing is not None:
        return existing

    review, created = _insert_or_adopt_review(
        session,
        record_type=record_type,
        record_id=record_id,
        status=status,
        submission_id=submission_id,
        created_by=created_by,
        note=note,
        evidence_basis=evidence_basis,
        evidence_gaps=evidence_gaps,
    )
    if not created:
        # Someone else created it; ``record_review_event`` is append-only
        # history and must not claim this identity entered review twice.
        return review

    _emit_review_event(
        session,
        review=review,
        event_kind=RecordReviewEventKind.created,
        from_status=None,
        to_status=status,
        actor_user_id=created_by,
        reason=note,
    )
    return review


def approved_successors(
    session: Session, record_type: SubmissionRecordType, record_ids: Iterable[int]
) -> dict[int, int]:
    """Each given record that a currently approved record supersedes -> that record.

    The supersession chain is followed to its end; the nearest approved record
    on it is the one returned. A record with no approved record after it is absent.
    """
    edge = ScientificRecordSupersession
    chain: dict[int, int] = {}
    frontier = set(record_ids)
    while frontier:
        found = dict(
            session.execute(
                select(edge.superseded_record_id, edge.superseding_record_id).where(
                    edge.record_type == record_type, edge.superseded_record_id.in_(sorted(frontier))
                )
            ).all()
        )
        chain.update(found)
        frontier = set(found.values()) - set(chain)
    if not chain:
        return {}
    approved = set(
        session.scalars(
            select(RecordReview.record_id).where(
                RecordReview.record_type == record_type,
                RecordReview.record_id.in_(sorted(set(chain.values()))),
                RecordReview.status == RecordReviewStatus.approved,
            )
        )
    )
    out: dict[int, int] = {}
    for record_id in record_ids:
        cursor, seen = chain.get(record_id), {record_id}
        while cursor is not None and cursor not in seen:
            if cursor in approved:
                out[record_id] = cursor
                break
            seen.add(cursor)
            cursor = chain.get(cursor)
    return out


def records_replaced_through_submissions(
    session: Session,
    keys: Iterable[_RecordKey],
    *,
    submission_ids: Iterable[int] | None = None,
) -> dict[_RecordKey, list[int]]:
    """Per product record, the records it replaces because a submission linking it supersedes theirs.

    They are the records of the same type and subject linked to a submission
    that one of the record's submissions supersedes, directly or through a
    chain. A record's submissions are ``submission_ids`` when given, else the
    approved submissions linking it. A record that replaces none, or whose
    type carries no evidence basis, is absent. Ids are sorted. The number of
    statements does not grow with the number of records.
    """
    products = _by_type(key for key in keys if key[0] in PRODUCT_RECORD_TYPES)
    if not products:
        return {}
    link = SubmissionRecordLink
    starts: dict[_RecordKey, set[int]] = {}
    if submission_ids is None:
        for record_type, record_id, submission_id in session.execute(
            select(link.record_type, link.record_id, link.submission_id)
            .join(Submission, Submission.id == link.submission_id)
            .where(
                Submission.status == SubmissionStatus.approved,
                or_(*(and_(link.record_type == t, link.record_id.in_(sorted(ids))) for t, ids in products.items())),
            )
        ):
            starts.setdefault((record_type, record_id), set()).add(submission_id)
    else:
        given = set(submission_ids)
        starts = {(t, i): set(given) for t, ids in products.items() for i in ids}
    parent: dict[int, int | None] = {}
    frontier = set().union(*starts.values()) if starts else set()
    while frontier:
        found = dict(
            session.execute(
                select(Submission.id, Submission.supersedes_submission_id).where(Submission.id.in_(sorted(frontier)))
            ).all()
        )
        parent.update(found)
        frontier = {old for old in found.values() if old is not None and old not in parent}

    def superseded(submission_id: int) -> set[int]:
        out: set[int] = set()
        cursor = parent.get(submission_id)
        while cursor is not None and cursor not in out:
            out.add(cursor)
            cursor = parent.get(cursor)
        return out

    earlier = {key: set().union(*(superseded(i) for i in ids)) for key, ids in starts.items()}
    every = set().union(*earlier.values()) if earlier else set()
    if not every:
        return {}
    linked: dict[SubmissionRecordType, dict[int, set[int]]] = {}
    for submission_id, record_type, record_id in session.execute(
        select(link.submission_id, link.record_type, link.record_id).where(
            link.submission_id.in_(sorted(every)), link.record_type.in_(sorted(products, key=lambda t: t.value))
        )
    ):
        linked.setdefault(record_type, {}).setdefault(record_id, set()).add(submission_id)
    out: dict[_RecordKey, list[int]] = {}
    for record_type, candidates in linked.items():
        model = RECORD_MODELS[record_type]
        rows = session.scalars(select(model).where(model.id.in_(sorted(set(candidates) | products[record_type])))).all()
        subjects = {row.id: supersession_subject(row, record_type) for row in rows}
        for record_id in products[record_type]:
            key = (record_type, record_id)
            replaced = sorted(
                other
                for other, submissions in candidates.items()
                if other != record_id
                and submissions & earlier.get(key, set())
                and other in subjects
                and subjects[other] == subjects.get(record_id)
            )
            if replaced:
                out[key] = replaced
    return out


def records_replacing_through_submissions(
    session: Session, keys: Iterable[_RecordKey]
) -> dict[_RecordKey, list[int]]:
    """Per product record, the records that replace it because an approved submission supersedes one linking it.

    They are the records of the same type and subject linked to an approved
    submission that supersedes, directly or through a chain, a submission
    linking the record, whatever the status of either. A record that nothing
    replaces, or whose type carries no evidence basis, is absent. Ids are
    sorted. The number of statements does not grow with the number of records.
    """
    products = _by_type(key for key in keys if key[0] in PRODUCT_RECORD_TYPES)
    if not products:
        return {}
    link = SubmissionRecordLink
    starts: dict[_RecordKey, set[int]] = {}
    for record_type, record_id, submission_id in session.execute(
        select(link.record_type, link.record_id, link.submission_id).where(
            or_(*(and_(link.record_type == t, link.record_id.in_(sorted(ids))) for t, ids in products.items()))
        )
    ):
        starts.setdefault((record_type, record_id), set()).add(submission_id)
    if not starts:
        return {}
    children: dict[int, set[int]] = {}
    approved: set[int] = set()
    seen = set().union(*starts.values())
    frontier = set(seen)
    while frontier:
        found = session.execute(
            select(Submission.id, Submission.supersedes_submission_id, Submission.status).where(
                Submission.supersedes_submission_id.in_(sorted(frontier))
            )
        ).all()
        frontier = set()
        for submission_id, parent_id, status in found:
            children.setdefault(parent_id, set()).add(submission_id)
            if status is SubmissionStatus.approved:
                approved.add(submission_id)
            if submission_id not in seen:
                seen.add(submission_id)
                frontier.add(submission_id)

    def later(submission_id: int) -> set[int]:
        out: set[int] = set()
        pending = [submission_id]
        while pending:
            for child in children.get(pending.pop(), ()):
                if child not in out:
                    out.add(child)
                    pending.append(child)
        return out

    eligible = {key: set().union(*(later(i) for i in ids)) & approved for key, ids in starts.items()}
    every = set().union(*eligible.values())
    if not every:
        return {}
    linked: dict[SubmissionRecordType, dict[int, set[int]]] = {}
    for submission_id, record_type, record_id in session.execute(
        select(link.submission_id, link.record_type, link.record_id).where(
            link.submission_id.in_(sorted(every)), link.record_type.in_(sorted(products, key=lambda t: t.value))
        )
    ):
        linked.setdefault(record_type, {}).setdefault(record_id, set()).add(submission_id)
    out: dict[_RecordKey, list[int]] = {}
    for record_type, candidates in linked.items():
        model = RECORD_MODELS[record_type]
        rows = session.scalars(select(model).where(model.id.in_(sorted(set(candidates) | products[record_type])))).all()
        subjects = {row.id: supersession_subject(row, record_type) for row in rows}
        for record_id in products[record_type]:
            key = (record_type, record_id)
            replacing = sorted(
                other
                for other, submissions in candidates.items()
                if other != record_id
                and submissions & eligible.get(key, set())
                and other in subjects
                and subjects[other] == subjects.get(record_id)
            )
            if replacing:
                out[key] = replacing
    return out


def calculations_carried_by(session: Session, keys: Iterable[_RecordKey]) -> dict[_RecordKey, set[int]]:
    """Per product record, the calculations its basis reads that a submission linking the record also links.

    A record that carries none is absent. The number of statements does not
    grow with the number of records.
    """
    products = _by_type(key for key in keys if key[0] in PRODUCT_RECORD_TYPES)
    if not products:
        return {}
    read = calculations_read_by(session, products)
    every = set().union(*read.values())
    if not every:
        return {}
    link = SubmissionRecordLink
    submissions: dict[_RecordKey, set[int]] = {}
    for record_type, record_id, submission_id in session.execute(
        select(link.record_type, link.record_id, link.submission_id).where(
            or_(*(and_(link.record_type == t, link.record_id.in_(sorted(ids))) for t, ids in products.items()))
        )
    ):
        submissions.setdefault((record_type, record_id), set()).add(submission_id)
    linked: dict[int, set[int]] = {}
    for calculation_id, submission_id in session.execute(
        select(link.record_id, link.submission_id).where(
            link.record_type == SubmissionRecordType.calculation, link.record_id.in_(sorted(every))
        )
    ):
        linked.setdefault(calculation_id, set()).add(submission_id)
    out = {
        key: {c for c in calculations if linked.get(c, set()) & submissions.get(key, set())}
        for key, calculations in read.items()
    }
    return {key: calculations for key, calculations in out.items() if calculations}


@dataclass(frozen=True)
class ReviewChains:
    """What a set of records stands next to: supersession edges and the records each replaces through submissions.

    ``replacing`` holds, per record, the records of the same type and subject that an approved superseding
    submission links. ``carried`` holds, per record a record replaces through submissions, the calculations of
    its earlier submissions that its basis reads.
    """

    predecessor: dict[_RecordKey, _RecordKey]
    replaced: dict[_RecordKey, list[int]]
    replacing: dict[_RecordKey, list[int]] = field(default_factory=dict)
    carried: dict[_RecordKey, set[int]] = field(default_factory=dict)

    @property
    def superseded(self) -> set[_RecordKey]:
        """The records with a supersession edge to a later record."""
        return set(self.predecessor.values())

    def predecessors(self, key: _RecordKey) -> list[_RecordKey]:
        """Every record before ``key`` on its supersession chain, nearest first."""
        out: list[_RecordKey] = []
        cursor = self.predecessor.get(key)
        while cursor is not None and cursor not in out and cursor != key:
            out.append(cursor)
            cursor = self.predecessor.get(cursor)
        return out

    def replaced_by(self, key: _RecordKey) -> set[_RecordKey]:
        """The records an approval of ``key`` replaces."""
        return set(self.predecessors(key)) | {(key[0], record_id) for record_id in self.replaced.get(key, [])}


def review_chains(
    session: Session,
    keys: Iterable[_RecordKey],
    *,
    through_submissions: Iterable[int] | None = None,
) -> ReviewChains:
    """What the records ``keys`` stand next to, read without locking or writing anything.

    ``through_submissions`` names the submissions whose records replace others although they are not yet approved.
    """
    return _read_chains(session, list(dict.fromkeys(keys)), through_submissions)[0]


def _read_chains(
    session: Session, keys: list[_RecordKey], through_submissions: Iterable[int] | None
) -> tuple[ReviewChains, set[_RecordKey]]:
    """The chains of ``keys``, and every record on them: the ones a lock covers."""
    edge = ScientificRecordSupersession
    predecessor: dict[_RecordKey, _RecordKey] = {}
    seen: set[_RecordKey] = set(keys)
    frontier = set(keys)
    while frontier:
        rows = session.execute(
            select(edge.record_type, edge.superseded_record_id, edge.superseding_record_id).where(
                or_(
                    *(
                        and_(
                            edge.record_type == record_type,
                            or_(
                                edge.superseded_record_id.in_(sorted(ids)),
                                edge.superseding_record_id.in_(sorted(ids)),
                            ),
                        )
                        for record_type, ids in _by_type(frontier).items()
                    )
                )
            )
        ).all()
        found: set[_RecordKey] = set()
        for record_type, old_id, new_id in rows:
            predecessor[(record_type, new_id)] = (record_type, old_id)
            found |= {(record_type, old_id), (record_type, new_id)}
        frontier = found - seen
        seen |= frontier
    replaced = records_replaced_through_submissions(session, keys, submission_ids=through_submissions)
    replacing = records_replacing_through_submissions(session, keys)
    for found_ids in (replaced, replacing):
        for key, ids in found_ids.items():
            seen |= {(key[0], record_id) for record_id in ids}
    carried = calculations_carried_by(
        session, {(key[0], record_id) for key, ids in replaced.items() for record_id in ids}
    )
    for calculations in carried.values():
        seen |= {(SubmissionRecordType.calculation, calculation_id) for calculation_id in calculations}
    return ReviewChains(predecessor=predecessor, replaced=replaced, replacing=replacing, carried=carried), seen


def lock_review_chains(
    session: Session,
    keys: Iterable[_RecordKey],
    *,
    through_submissions: Iterable[int] | None = None,
    also: Iterable[_RecordKey] = (),
) -> ReviewChains:
    """Lock the review rows an approval of ``keys`` judges or changes, before it reads them.

    Those of the records themselves, of every record on their supersession
    chains, of the records they replace through submissions, of the records
    that replace them that way, and of the calculations the replaced records
    carry. Two approvals on one chain therefore run one after the other. The
    rows are locked by one statement, ordered by record type and id, after the
    roots of all of them. ``through_submissions`` names the submissions whose
    records replace others although they are not yet approved, and ``also``
    the records the caller will change next, which are locked with the rest.

    :raises DomainError: when a record of ``keys`` does not exist.
    """
    keys = list(dict.fromkeys(keys))
    chains, seen = _read_chains(session, keys, through_submissions)
    seen |= set(also)
    found = lock_record_roots(session, seen)
    for key in keys:
        if key[0].value in scientific_root_tables() and key not in found:
            raise DomainError(f"the requested {key[0].value} record does not exist")
    lock_reviews(session, seen, roots=False)
    return chains


def _deprecate_replaced(
    session: Session,
    approved: Iterable[_RecordKey],
    chains: ReviewChains,
    actor: AppUser,
    *,
    submission_audit_event_id: Optional[int] = None,
    rests_from: Iterable[_RecordKey] | None = None,
) -> list[_RecordKey]:
    """Deprecate every approved record that one of the newly ``approved`` records replaces.

    ``submission_audit_event_id`` is set on each event the deprecations write. A replaced record that a record of
    ``rests_from`` (default ``approved``) requires as a source, directly or through other sources, is kept
    approved; those are returned, with the approved calculations of a replaced record's basis that such a
    record also requires.

    A record replaced through a submission takes with it the calculations of that submission that its basis
    reads, unless another record that is not deprecated reads them too, as a submission approval does.
    """
    approved = list(approved)
    # An approved record of the call rests on its sources, so they are not deprecated here.
    resting = required_source_closure(session, approved if rests_from is None else rests_from)
    candidates: set[_RecordKey] = set()
    through: set[_RecordKey] = set()
    for key in approved:
        candidates |= chains.replaced_by(key)
        through |= {(key[0], record_id) for record_id in chains.replaced.get(key, [])}
    grouped = _by_type(candidates)
    if not grouped:
        return []
    standing = session.execute(
        select(RecordReview.record_type, RecordReview.record_id)
        .where(
            RecordReview.status == RecordReviewStatus.approved,
            or_(
                *(
                    and_(RecordReview.record_type == record_type, RecordReview.record_id.in_(sorted(ids)))
                    for record_type, ids in grouped.items()
                )
            ),
        )
        .order_by(RecordReview.record_type, RecordReview.record_id)
    ).all()
    kept = [(record_type, record_id) for record_type, record_id in standing if (record_type, record_id) in resting]
    standing = [key for key in standing if tuple(key) not in resting]
    leaving = {(record_type, record_id) for record_type, record_id in standing} & through
    calculations = set().union(*(chains.carried.get(key, set()) for key in leaving)) if leaving else set()
    movable: set[int] = set()
    left: dict[int, RecordReviewStatus] = {}
    if calculations:
        readers = dependents_of_calculations(session, calculations)
        live = {
            key
            for key in approved_or_open(
                session, ((record_type, record_id) for record_type, ids in readers.items() for record_id in ids)
            )
            if key not in leaving
        }
        held = set().union(*calculations_read_by(session, _by_type(live)).values()) if live else set()
        statuses = dict(
            session.execute(
                select(RecordReview.record_id, RecordReview.status).where(
                    RecordReview.record_type == SubmissionRecordType.calculation,
                    RecordReview.record_id.in_(sorted(calculations - held)),
                )
            ).all()
        )
        for calculation_id, current in statuses.items():
            if (SubmissionRecordType.calculation, calculation_id) in resting:
                if current is RecordReviewStatus.approved:
                    kept.append((SubmissionRecordType.calculation, calculation_id))
                continue
            if RecordReviewStatus.deprecated in _ALLOWED_TRANSITIONS.get(current, frozenset()):
                movable.add(calculation_id)
            elif current is not RecordReviewStatus.deprecated:
                left[calculation_id] = current
    left_refs = resolve_record_public_refs(
        session, [(SubmissionRecordType.calculation, calculation_id) for calculation_id in sorted(left)]
    )
    for record_type, record_id in standing:
        stays = sorted(
            left_refs[(SubmissionRecordType.calculation, calculation_id)]
            for calculation_id in chains.carried.get((record_type, record_id), set()) & set(left)
            if (SubmissionRecordType.calculation, calculation_id) in left_refs
        )
        set_record_review_status(
            session,
            record_type=record_type,
            record_id=record_id,
            status=RecordReviewStatus.deprecated,
            actor=actor,
            note="Deprecated by the approval of the record that supersedes it."
            + (f" Calculations left as they are, under review: {', '.join(stays)}." if stays else ""),
            reviews_locked=True,
            submission_audit_event_id=submission_audit_event_id,
            tasks_deferred=True,
        )
    for calculation_id in sorted(movable):
        set_record_review_status(
            session,
            record_type=SubmissionRecordType.calculation,
            record_id=calculation_id,
            status=RecordReviewStatus.deprecated,
            actor=actor,
            note="Deprecated by the approval of the record that supersedes the record it backs.",
            reviews_locked=True,
            submission_audit_event_id=submission_audit_event_id,
            tasks_deferred=True,
        )
    open_tasks_for_withdrawn(
        session,
        [*standing, *((SubmissionRecordType.calculation, calculation_id) for calculation_id in sorted(movable))],
    )
    return kept


def _kept_entries(session: Session, kept: Iterable[_RecordKey]) -> list[dict[str, str]]:
    """``{record_type, record_ref}`` of each kept record, by public ref."""
    kept = sorted(kept, key=lambda key: (key[0].value, key[1]))
    refs = resolve_record_public_refs(session, kept)
    return [{"record_type": key[0].value, **({"record_ref": refs[key]} if key in refs else {})} for key in kept]


def approved_or_open(session: Session, keys: Iterable[_RecordKey]) -> set[_RecordKey]:
    """The keys whose review status is neither ``deprecated`` nor ``rejected``, a record with no row among them."""
    keys = set(keys)
    grouped = _by_type(keys)
    if not grouped:
        return set()
    closed = {
        (record_type, record_id)
        for record_type, record_id in session.execute(
            select(RecordReview.record_type, RecordReview.record_id).where(
                RecordReview.status.in_((RecordReviewStatus.deprecated, RecordReviewStatus.rejected)),
                or_(
                    *(
                        and_(RecordReview.record_type == record_type, RecordReview.record_id.in_(sorted(ids)))
                        for record_type, ids in grouped.items()
                    )
                ),
            )
        )
    }
    return keys - closed


def approved_replacements(session: Session, keys: Iterable[_RecordKey]) -> dict[_RecordKey, int]:
    """Each given product record that a currently approved record replaces through submissions -> the newest such record."""
    replacing = records_replacing_through_submissions(session, keys)
    if not replacing:
        return {}
    standing = approved_among(session, ((key[0], record_id) for key, ids in replacing.items() for record_id in ids))
    return {
        key: max(record_id for record_id in ids if (key[0], record_id) in standing)
        for key, ids in replacing.items()
        if any((key[0], record_id) in standing for record_id in ids)
    }


def split_superseded_targets(
    session: Session, targets: Iterable[RecordRef]
) -> tuple[list[RecordRef], list[dict[str, str]]]:
    """Split ``targets`` into ``(approvable, skipped)`` for a bulk approval.

    ``skipped`` are the targets a currently approved record supersedes, by an
    edge or because a submission replaces their submission, each as
    ``{record_type, record_ref, superseded_by_ref}`` (public refs only; a ref is
    omitted for a type that has none). Submission approval leaves them as they
    are (deprecated) rather than re-approving them, which the single-record
    path refuses. Order is preserved.
    """
    targets = list(targets)
    successors: dict[tuple[SubmissionRecordType, int], int] = {}
    for record_type in sorted({t.record_type for t in targets}, key=lambda kind: kind.value):
        ids = [t.record_id for t in targets if t.record_type is record_type]
        for old_id, new_id in approved_successors(session, record_type, ids).items():
            successors[(record_type, old_id)] = new_id
    for key, new_id in approved_replacements(session, [(t.record_type, t.record_id) for t in targets]).items():
        successors.setdefault(key, new_id)
    approvable: list[RecordRef] = []
    skipped: list[dict[str, str]] = []
    if not successors:
        return targets, skipped
    refs = resolve_record_public_refs(
        session,
        [(rt, rid) for (rt, rid) in successors] + [(rt, nid) for (rt, _), nid in successors.items()],
    )
    for target in targets:
        key = (target.record_type, target.record_id)
        if key not in successors:
            approvable.append(target)
            continue
        entry = {"record_type": target.record_type.value}
        if key in refs:
            entry["record_ref"] = refs[key]
        successor = (target.record_type, successors[key])
        if successor in refs:
            entry["superseded_by_ref"] = refs[successor]
        skipped.append(entry)
    return approvable, skipped


def _refuse_superseded_approval(
    session: Session, record_type: SubmissionRecordType, record_id: int, chains: ReviewChains
) -> None:
    """Refuse approving a record that a currently approved record replaces.

    A record replaces another by a supersession edge, or because a submission
    that supersedes the other's submission links it for the same subject.
    Supersession is the correction path: the replaced record is deprecated and
    the replacement stands. While no such record is approved, the record can
    be approved again; an edge stays.
    Only the ``approved`` target is guarded; ``under_review``, ``rejected`` and
    ``deprecated`` stay open, so a curator can still re-review or reject it.
    """
    key = (record_type, record_id)
    successor_id = None
    if key in chains.superseded:
        successor_id = approved_successors(session, record_type, [record_id]).get(record_id)
    if successor_id is None and chains.replacing.get(key):
        standing = approved_among(session, [(record_type, other) for other in chains.replacing[key]])
        successor_id = max((other for other in chains.replacing[key] if (record_type, other) in standing), default=None)
    if successor_id is None:
        return
    refs = resolve_record_public_refs(
        session, [(record_type, record_id), (record_type, successor_id)]
    )
    context: dict[str, str] = {"record_type": record_type.value}
    if (record_type, record_id) in refs:
        context["record_ref"] = refs[(record_type, record_id)]
    if (record_type, successor_id) in refs:
        context["superseded_by_ref"] = refs[(record_type, successor_id)]
    raise RecordReviewConflict(
        "superseded_record_not_approvable: this record has been replaced by an "
        "approved correction and cannot be approved again while that record is "
        "approved.",
        context=context,
    )


def rejected_identities_held(
    session: Session, keys: Iterable[tuple[SubmissionRecordType, int]]
) -> dict[tuple[SubmissionRecordType, int], list[tuple[SubmissionRecordType, int]]]:
    """For each of ``keys`` that references a rejected identity record, those identity records, sorted.

    The one rule behind ``identity_record_rejected``: a record that is active on a rejected identity record would
    stand on a record that does not. A key that holds no rejected identity record is absent. One query per
    referencing column of the key types, and one for the review rows.
    """
    from app.services.identity_dependents import identity_records_held_by_many

    held = identity_records_held_by_many(session, keys)
    wanted = set().union(*held.values()) if held else set()
    if not wanted:
        return {}
    rejected = {
        (row.record_type, row.record_id)
        for row in session.execute(
            select(RecordReview.record_type, RecordReview.record_id).where(
                RecordReview.status == RecordReviewStatus.rejected,
                or_(*(and_(RecordReview.record_type == t, RecordReview.record_id == i) for t, i in wanted)),
            )
        )
    }
    return {
        key: sorted(identities & rejected, key=lambda item: (item[0].value, item[1]))
        for key, identities in held.items()
        if identities & rejected
    }


def _identity_entries(
    session: Session, rejected: Iterable[tuple[SubmissionRecordType, int]]
) -> list[dict[str, str]]:
    """``{record_type[, record_ref]}`` of each identity record, public refs only, sorted by type then ref."""
    rejected = list(rejected)
    refs = resolve_record_public_refs(session, rejected)
    return sorted(
        (
            {"record_type": t.value, **({"record_ref": refs[(t, i)]} if (t, i) in refs else {})}
            for t, i in rejected
        ),
        key=lambda item: (item["record_type"], item.get("record_ref", "")),
    )


def _refuse_activating_on_rejected_identity(
    session: Session, record_type: SubmissionRecordType, record_id: int
) -> None:
    """Refuse moving a record to ``under_review`` or ``approved`` while an identity record it holds is rejected.

    The previous status does not matter, so ``deprecated`` is no way round it. A record that is active on a
    rejected identity record would stand on a record that does not. The identity records are reopened first,
    each on its own; neither this transition nor an approval reaches them.
    """
    key = (record_type, record_id)
    rejected = rejected_identities_held(session, [key]).get(key)
    if not rejected:
        return
    refs = resolve_record_public_refs(session, [key])
    identities = _identity_entries(session, rejected)
    context: dict = {"record_type": record_type.value}
    if key in refs:
        context["record_ref"] = refs[key]
    context["identity_records"] = identities
    names = ", ".join(f"{item['record_type']} {item.get('record_ref', '')}".strip() for item in identities)
    raise RecordReviewConflict(
        "identity_record_rejected: this record cannot be reopened or approved while the identity records it "
        f"rests on are rejected; reopen them first: {names}.",
        context=context,
    )


def unapprovable_entry(
    record_type: SubmissionRecordType,
    record_ref: Optional[str],
    basis: Optional[EvidenceBasis],
    gaps: Optional[Iterable[EvidenceGap | str]] = None,
) -> dict[str, Any]:
    """``{record_type, record_ref, evidence_basis[, evidence_gaps]}`` of a record that cannot be approved; public ref only.

    ``evidence_gaps`` holds the gap codes (empty when the record has none) and is left out when ``gaps`` is not given.
    """
    entry: dict[str, Any] = {"record_type": record_type.value}
    if record_ref is not None:
        entry["record_ref"] = record_ref
    entry["evidence_basis"] = (basis or EvidenceBasis.none).value
    if gaps is not None:
        entry["evidence_gaps"] = [EvidenceGap(gap).value for gap in gaps]
    return entry


def _refuse_unapprovable_basis(session: Session, review: RecordReview, *, rechecked: bool) -> None:
    """Refuse approving a product record whose evidence basis is not approvable.

    The basis is derived again first, and a stored value that differs is
    replaced with its ``basis_change`` event, unless the caller did so for its
    whole batch (``rechecked``). The stored value is judged either way.
    """
    if review.record_type not in PRODUCT_RECORD_TYPES:
        return
    if not rechecked:
        recheck_records(session, {review.record_type: [review.record_id]})
    if review.evidence_basis in APPROVABLE_BASES:
        return
    key = (review.record_type, review.record_id)
    raise RecordReviewConflict(
        "reference_record_not_approvable: only a record backed by calculations with output files for every "
        "required role can be approved; this record can still be rejected or deprecated.",
        context=unapprovable_entry(
            review.record_type, resolve_record_public_refs(session, [key]).get(key), review.evidence_basis
        ),
    )


def _refuse_open_gaps(session: Session, review: RecordReview) -> None:
    """Refuse approving a product record that has a named gap.

    Judged on the gap list the derivation just stamped. A record that already holds the approval is not asked
    again: only a status change into ``approved`` goes through here.
    """
    if review.record_type not in PRODUCT_RECORD_TYPES or not review.evidence_gaps:
        return
    key = (review.record_type, review.record_id)
    context: dict[str, Any] = {"record_type": review.record_type.value}
    ref = resolve_record_public_refs(session, [key]).get(key)
    if ref is not None:
        context["record_ref"] = ref
    context["evidence_gaps"] = list(review.evidence_gaps)
    raise RecordReviewConflict(
        "evidence_gaps_open: this record states less than approval needs: "
        f"{', '.join(review.evidence_gaps)}; fill the fields named, then approve it.",
        context=context,
    )


def _sources_conflict(
    record_type: SubmissionRecordType, record_ref: Optional[str], sources: list[dict[str, str]]
) -> RecordReviewConflict:
    """The refusal of approving a record whose required ``sources`` are not approved; public refs only."""
    context: dict[str, Any] = {"record_type": record_type.value}
    if record_ref is not None:
        context["record_ref"] = record_ref
    context["required_sources"] = sources
    named = ", ".join(f"{s['record_type']} ({s['role']}, {s['review_status']})" for s in sources)
    return RecordReviewConflict(
        f"required_sources_not_approved: this record rests on records that are not approved: {named}; "
        "approve them first, or leave this record unapproved if a source cannot be approved.",
        context=context,
    )


def _refuse_unapproved_sources(session: Session, review: RecordReview) -> None:
    """Refuse approving a product record unless every source it rests on is approved at this moment.

    Only a status change into ``approved`` goes through here: a record that holds the approval is not asked again.
    """
    if review.record_type not in PRODUCT_RECORD_TYPES:
        return
    key = (review.record_type, review.record_id)
    sources = unapproved_required(session, [key]).get(key)
    if sources:
        raise _sources_conflict(review.record_type, resolve_record_public_refs(session, [key]).get(key), sources)


def split_sources_unapproved_targets(
    session: Session,
    targets: Iterable[RecordRef],
    *,
    sources: Optional[dict[_RecordKey, set[tuple[SubmissionRecordType, int, str]]]] = None,
    evidence: Optional[Mapping[_RecordKey, Evidence]] = None,
) -> tuple[list[RecordRef], list[dict[str, Any]]]:
    """Split ``targets`` into ``(approvable, refused)`` by the sources each product target rests on.

    A product target passes when every required source is approved or is a target that passes; sources are judged
    before the records resting on them, so the order of ``targets`` does not matter. A target that is approved
    already passes, as does any other record type. A product target whose evidence basis is not approvable, or that
    has a named gap, is left to the approval to refuse for that. ``refused`` are the targets left, each as
    ``{record_type, record_ref, evidence_basis, required_sources}`` (public refs only), the sources being those
    still open: a source that is a refused target is named with its current status. Order is preserved.
    Targets that rest on each other in a cycle, and those resting on one, are all refused here, whatever the order
    of ``targets`` and whether or not one of them has a gap. ``sources`` is :func:`required_sources` of the
    product targets, when the caller holds it. ``evidence`` is the derived evidence of the product targets, when the
    caller holds it and the stored basis may be out of date: it is judged in place of the stored basis and gaps.
    """
    targets = list(targets)
    keys = list(dict.fromkeys((t.record_type, t.record_id) for t in targets))
    products = [key for key in keys if key[0] in PRODUCT_RECORD_TYPES]
    if sources is None:
        sources = required_sources(session, products)
    if not sources:
        return targets, []
    held = approved_among(session, products)
    source_keys = {(source_type, source_id) for found in sources.values() for source_type, source_id, _ in found}
    approved = approved_among(session, source_keys)
    reviews = get_reviews_for_records(session, targets=[RecordRef(t, i) for t, i in products])
    passed: set[_RecordKey] = set()
    open_sources: dict[_RecordKey, set[tuple[SubmissionRecordType, int, str]]] = {}
    depth, blocked = dependency_depth(session, keys, sources)
    for key in sorted(keys, key=lambda key: depth[key]):
        review = reviews.get(key)
        known = evidence.get(key) if evidence is not None and review is not None else None
        if known is not None:
            left_to_approval = known.basis not in APPROVABLE_BASES or bool(known.gaps)
        else:
            left_to_approval = review is not None and (
                review.evidence_basis not in APPROVABLE_BASES or bool(review.evidence_gaps)
            )
        if key[0] not in PRODUCT_RECORD_TYPES or key in held or (left_to_approval and key not in blocked):
            passed.add(key)
            continue
        # A record in a cycle, or resting on one, is judged without counting its blocked sources as passed.
        found_open = {
            source
            for source in sources.get(key, ())
            if (source[0], source[1]) not in approved
            and ((source[0], source[1]) not in passed or (source[0], source[1]) in blocked)
        }
        if found_open:
            open_sources[key] = found_open
        else:
            passed.add(key)
    if not open_sources:
        return targets, []
    described = describe_sources(session, open_sources)
    refs = resolve_record_public_refs(session, list(open_sources))
    derived: dict[_RecordKey, Evidence] = {}
    for record_type in {key[0] for key in open_sources if key not in reviews}:
        ids = {key[1] for key in open_sources if key[0] is record_type and key not in reviews}
        for record_id, found_evidence in derive_evidence(session, record_type, ids).items():
            derived[(record_type, record_id)] = found_evidence
    refused: dict[_RecordKey, dict[str, Any]] = {}
    for key in open_sources:
        review = reviews.get(key)
        if evidence is not None and key in evidence:
            basis = evidence[key].basis
        else:
            basis = review.evidence_basis if review else derived.get(key, Evidence(EvidenceBasis.none)).basis
        entry = unapprovable_entry(key[0], refs.get(key), basis, ())
        entry["required_sources"] = described[key]
        refused[key] = entry
    approvable = [t for t in targets if (t.record_type, t.record_id) not in refused]
    return approvable, [dict(refused[(t.record_type, t.record_id)]) for t in targets if (t.record_type, t.record_id) in refused]


def split_unapprovable_targets(
    session: Session,
    targets: Iterable[RecordRef],
    *,
    recheck: bool = True,
    evidence_out: Optional[dict[_RecordKey, Evidence]] = None,
) -> tuple[list[RecordRef], list[dict[str, Any]]]:
    """Split ``targets`` into ``(approvable, skipped)`` by evidence basis and gaps, for a submission approval.

    The basis and gaps of every product target are derived again; with ``recheck`` a review row whose stored
    value differs is stamped, a changed basis with its ``basis_change`` event. Without it nothing is written and
    the derived value alone is judged. ``skipped`` are the product targets whose basis is
    not approvable or that have a gap and are not approved already, each as
    ``{record_type, record_ref, evidence_basis, evidence_gaps}`` (public refs only). A target of any other record
    type is approvable. Order is preserved. ``evidence_out`` receives the derived evidence of every product target.
    """
    targets = list(targets)
    products: dict[SubmissionRecordType, set[int]] = {}
    for target in targets:
        if target.record_type in PRODUCT_RECORD_TYPES:
            products.setdefault(target.record_type, set()).add(target.record_id)
    if not products:
        return targets, []
    if recheck:
        recheck_records(session, products)
    evidence: dict[_RecordKey, Evidence] = {}
    for record_type, ids in products.items():
        for record_id, derived in derive_evidence(session, record_type, ids).items():
            evidence[(record_type, record_id)] = derived
    if evidence_out is not None:
        evidence_out.update(evidence)
    # An approved record keeps its approval whatever it lacks; the approval only leaves it as it is.
    held = approved_among(
        session, [(t.record_type, t.record_id) for t in targets if t.record_type in PRODUCT_RECORD_TYPES]
    )
    refused = [
        key
        for key in dict.fromkeys((t.record_type, t.record_id) for t in targets)
        if key[0] in PRODUCT_RECORD_TYPES
        and (
            evidence.get(key, Evidence(EvidenceBasis.none)).basis not in APPROVABLE_BASES
            or (evidence[key].gaps and key not in held)
        )
    ]
    refs = resolve_record_public_refs(session, refused)
    approvable: list[RecordRef] = []
    skipped: list[dict[str, Any]] = []
    for target in targets:
        key = (target.record_type, target.record_id)
        if key in refused:
            found = evidence.get(key)
            skipped.append(
                unapprovable_entry(key[0], refs.get(key), found.basis if found else None, found.gaps if found else ())
            )
        else:
            approvable.append(target)
    return approvable, skipped


#: Identities several accounts deposit against: refused to their sole depositor only.
#: Every other record type is refused to any of its depositors.
_SHARED_IDENTITIES = frozenset(
    {
        SubmissionRecordType.species,
        SubmissionRecordType.reaction,
        SubmissionRecordType.species_entry,
        SubmissionRecordType.conformer_group,
    }
)

#: Identity parents with no ``created_by`` or submission link, mapped to their entry type and join column.
_ENTRY_OF_IDENTITY: dict[SubmissionRecordType, tuple[SubmissionRecordType, str]] = {
    SubmissionRecordType.species: (SubmissionRecordType.species_entry, "species_id"),
    SubmissionRecordType.reaction: (SubmissionRecordType.reaction_entry, "reaction_id"),
}

_RecordKey = tuple[SubmissionRecordType, int]


def _by_type(keys: Iterable[_RecordKey]) -> dict[SubmissionRecordType, set[int]]:
    grouped: dict[SubmissionRecordType, set[int]] = {}
    for record_type, record_id in keys:
        grouped.setdefault(record_type, set()).add(record_id)
    return grouped


def _depositors_of(
    record_type: SubmissionRecordType, own: set[int], linked: set[int]
) -> set[int]:
    """Shared identities take every signal; owned records use links only when no creator is known."""
    if record_type in _SHARED_IDENTITIES:
        return own | linked
    return own or linked


def refused_self_approval(
    session: Session,
    *,
    actor: AppUser,
    targets: Iterable[_RecordKey],
    review_creators: Optional[dict[_RecordKey, Optional[int]]] = None,
) -> dict[_RecordKey, bool]:
    """Map each target to whether the self-approval rule refuses ``actor`` approving it.

    One query per record type for each signal (review creator, record creator,
    linked uploaders), plus one per identity type for its entries.
    ``review_creators`` supplies review rows already loaded.
    """
    targets = list(dict.fromkeys(targets))
    entries_of: dict[_RecordKey, list[_RecordKey]] = {}
    keys: set[_RecordKey] = set(targets)
    for record_type, ids in _by_type(targets).items():
        if record_type not in _ENTRY_OF_IDENTITY:
            continue
        entry_type, fk = _ENTRY_OF_IDENTITY[record_type]
        model = RECORD_MODELS[entry_type]
        for entry_id, parent_id in session.execute(
            select(model.id, getattr(model, fk)).where(getattr(model, fk).in_(ids))
        ):
            entries_of.setdefault((record_type, parent_id), []).append((entry_type, entry_id))
            keys.add((entry_type, entry_id))

    own: dict[_RecordKey, set[int]] = {key: set() for key in keys}
    linked: dict[_RecordKey, set[int]] = {key: set() for key in keys}
    known = review_creators or {}
    for key, creator in known.items():
        if key in own and creator is not None:
            own[key].add(creator)
    for record_type, ids in _by_type(keys).items():
        unknown = {i for i in ids if (record_type, i) not in known}
        if unknown:
            for record_id, creator in session.execute(
                select(RecordReview.record_id, RecordReview.created_by).where(
                    RecordReview.record_type == record_type,
                    RecordReview.record_id.in_(unknown),
                    RecordReview.created_by.is_not(None),
                )
            ):
                own[(record_type, record_id)].add(creator)
        model = RECORD_MODELS.get(record_type)
        if model is not None and hasattr(model, "created_by"):
            for record_id, creator in session.execute(
                select(model.id, model.created_by).where(
                    model.id.in_(ids), model.created_by.is_not(None)
                )
            ):
                own[(record_type, record_id)].add(creator)
        for record_id, uploader in session.execute(
            select(SubmissionRecordLink.record_id, Submission.created_by)
            .join(Submission, SubmissionRecordLink.submission_id == Submission.id)
            .where(
                SubmissionRecordLink.record_type == record_type,
                SubmissionRecordLink.record_id.in_(ids),
            )
        ):
            linked[(record_type, record_id)].add(uploader)

    def depositors(key: _RecordKey) -> set[int]:
        if key in entries_of or key[0] in _ENTRY_OF_IDENTITY:
            found = set(own[key])
            for entry in entries_of.get(key, []):
                found |= _depositors_of(entry[0], own[entry], linked[entry])
            return found
        return _depositors_of(key[0], own[key], linked[key])

    out: dict[_RecordKey, bool] = {}
    for key in targets:
        found = depositors(key)
        refused = actor.id in found
        if refused and key[0] in _SHARED_IDENTITIES and found != {actor.id}:
            refused = False
        out[key] = refused
    return out


def _refuse_self_approval(
    session: Session,
    *,
    record_type: SubmissionRecordType,
    record_id: int,
    actor: AppUser,
) -> None:
    """Raise ``record_self_approval`` (403) when ``actor`` deposited the record."""
    key = (record_type, record_id)
    if not refused_self_approval(session, actor=actor, targets=[key])[key]:
        return
    context: dict[str, str] = {"record_type": record_type.value}
    refs = resolve_record_public_refs(session, [key])
    if key in refs:
        context["record_ref"] = refs[key]
    raise RecordSelfApprovalForbidden(
        "record_self_approval: You deposited this record, so you cannot approve it; "
        "another curator or admin must.",
        context=context,
    )


def set_record_review_status(
    session: Session,
    *,
    record_type: SubmissionRecordType,
    record_id: int,
    status: RecordReviewStatus,
    actor: AppUser,
    submission_id: Optional[int] = None,
    note: Optional[str] = None,
    restamp_exempt: bool = False,
    basis_rechecked: bool = False,
    chains: Optional[ReviewChains] = None,
    reviews_locked: bool = False,
    sources_checked: bool = False,
    submission_audit_event_id: Optional[int] = None,
    tasks_deferred: bool = False,
    kept_out: Optional[list[dict[str, str]]] = None,
) -> RecordReview:
    """Curator/admin-gated transition of one record's review status.

    Creates the row on first touch (via :func:`ensure_record_review`
    semantics for non-terminal targets, or directly here for terminal
    targets) so that an initial direct-to-approved/rejected/deprecated
    write is supported when the actor has the authority.

    Self-approval guard (``record_self_approval``, 403) on a transition to
    :attr:`RecordReviewStatus.approved`: the actor is refused when they are a
    depositor of the record. Shared identities (``species``, ``reaction``,
    ``species_entry``, ``conformer_group``) are judged on every deposit signal
    (review row ``created_by``, record ``created_by``, linked-submission
    uploaders) and refused only to their sole depositor. Every other record
    type is judged on its own ``created_by`` and the review row's, falling
    back to linked uploaders only when both are NULL, and refused to any
    depositor. ``restamp_exempt`` (the bulk submission path) returns an
    already-approved record untouched. A product record is approved only on an
    approvable evidence basis (``reference_record_not_approvable``, 409);
    ``basis_rechecked`` says the caller derived the basis of its whole batch
    again in this transaction, and ``reviews_locked`` that it holds the roots and review rows of its whole batch. An approval locks the review rows of the
    record's supersession chain and of the sources it rests on before it judges them, and deprecates the
    approved records it replaces; ``chains`` says the caller holds those locks
    for its whole batch and deprecates afterwards. A product record is refused approval unless every
    source it rests on is approved at that moment (``required_sources_not_approved``, 409); ``sources_checked`` says the caller judged
    that for its whole batch. ``submission_audit_event_id`` names the submission approval
    that makes the change; it is set on the ``created`` and ``status_change`` events written here. A change into
    ``rejected`` or ``deprecated`` opens a curator task for each approved record resting on this one
    (:func:`~app.services.record_source_tasks.open_tasks_for_withdrawn`); ``tasks_deferred`` says the caller opens them
    once for its whole batch. An approval keeps a replaced record that the approved record rests on; it is
    appended to ``kept_out`` as ``{record_type, record_ref}``. Other
    transitions are allowed for the creator if they meet the role check --
    self-deprecation and self-reopening are different trust problems than
    self-approval and are not blocked here.
    """
    _require_curator(actor)

    existing = get_record_review(
        session, record_type=record_type, record_id=record_id
    )
    if existing is None:
        # Bootstrap row at not_reviewed and then transition, so the
        # transition policy and reviewer-stamp logic below run uniformly.
        # Same check-then-insert race as ``ensure_record_review`` — two
        # curators acting on one record at once — and the same resolution:
        # adopt the row the other transaction created and transition that.
        existing, created = _insert_or_adopt_review(
            session,
            record_type=record_type,
            record_id=record_id,
            status=RecordReviewStatus.not_reviewed,
            submission_id=submission_id,
            created_by=None,
            note=None,
        )
        if created:
            _emit_review_event(
                session,
                review=existing,
                event_kind=RecordReviewEventKind.created,
                from_status=None,
                to_status=RecordReviewStatus.not_reviewed,
                actor_user_id=None,
                submission_audit_event_id=submission_audit_event_id,
            )

    own_chains: Optional[ReviewChains] = None
    if status is RecordReviewStatus.approved and chains is None:
        own_chains = lock_review_chains(
            session,
            [(record_type, record_id)],
            also=required_source_keys(session, [(record_type, record_id)]),
        )
    elif chains is None and not reviews_locked:
        # Whatever the target status: the database takes the record's root when its review row is updated, so the
        # root and the row are locked here, in the one order, before the row is touched.
        lock_reviews(session, [(record_type, record_id)])

    if (
        restamp_exempt
        and status is RecordReviewStatus.approved
        and existing.status is RecordReviewStatus.approved
    ):
        # Bulk re-stamp of an approved record: leave reviewer, time and history as they are.
        return existing

    previous_status = existing.status
    previous_reviewed_by = existing.reviewed_by

    _check_transition_allowed(
        from_status=existing.status,
        to_status=status,
    )

    if previous_status is not status and status in _ACTIVE_STATUSES:
        _refuse_activating_on_rejected_identity(session, record_type, record_id)

    if status is RecordReviewStatus.approved:
        _refuse_self_approval(
            session,
            record_type=record_type,
            record_id=record_id,
            actor=actor,
        )
        _refuse_superseded_approval(session, record_type, record_id, chains or own_chains)
        _refuse_unapprovable_basis(session, existing, rechecked=basis_rechecked)
        if previous_status is not RecordReviewStatus.approved:
            _refuse_open_gaps(session, existing)
            if not sources_checked:
                _refuse_unapproved_sources(session, existing)

    existing.status = status
    if submission_id is not None:
        existing.submission_id = submission_id
    if note is not None:
        existing.note = note

    if status in _TERMINAL_STATUSES:
        existing.reviewed_by = actor.id
        reviewed_at = _now_naive_utc()
        existing.reviewed_at = reviewed_at
        if (
            status is RecordReviewStatus.approved
            and existing.first_approved_at is None
        ):
            existing.first_approved_at = reviewed_at
    else:
        # not_reviewed / under_review: reviewer metadata is meaningless;
        # null it for clear semantics.
        existing.reviewed_by = None
        existing.reviewed_at = None

    session.flush()

    # Emit on a real status change, and also on a same-status terminal
    # re-stamp that reassigns the reviewer (e.g. curator B re-approving a
    # record approved by curator A): reviewed_by changed with no status
    # change, and that reassignment is exactly the who/when this history
    # exists to capture. A true idempotent no-op (nothing changed) emits
    # nothing.
    reviewer_reassigned = existing.reviewed_by != previous_reviewed_by
    if previous_status != status or reviewer_reassigned:
        _emit_review_event(
            session,
            review=existing,
            event_kind=RecordReviewEventKind.status_change,
            from_status=previous_status,
            to_status=status,
            actor_user_id=actor.id,
            reason=note,
            submission_audit_event_id=submission_audit_event_id,
        )
    if status in WITHDRAWN_STATUSES and previous_status is not status and not tasks_deferred:
        open_tasks_for_withdrawn(session, [(record_type, record_id)])
    if own_chains is not None and previous_status is not RecordReviewStatus.approved:
        kept = _deprecate_replaced(session, [(record_type, record_id)], own_chains, actor)
        if kept_out is not None:
            kept_out.extend(_kept_entries(session, kept))

    return existing


def mark_record_checked(
    session: Session,
    *,
    record_type: SubmissionRecordType,
    record_id: int,
    actor: AppUser,
    note: Optional[str] = None,
) -> RecordReviewEvent:
    """Curator/admin: append a ``checked`` event to one record's review history, and leave its status as it is.

    Creates the review row on first touch. A check belongs to the record alone: it approves nothing and counts for
    no other record. An actor the self-approval rule marks as a depositor is refused (``record_self_check``, 403).
    """
    _require_curator(actor)
    if record_type is SubmissionRecordType.artifact:
        raise DomainError("An artifact has no review row to mark checked.")
    key = (record_type, record_id)
    if refused_self_approval(session, actor=actor, targets=[key])[key]:
        context: dict[str, str] = {"record_type": record_type.value}
        refs = resolve_record_public_refs(session, [key])
        if key in refs:
            context["record_ref"] = refs[key]
        raise RecordSelfCheckForbidden(
            "record_self_check: You deposited this record, so you cannot mark it checked; "
            "another curator or admin must.",
            context=context,
        )
    review = get_record_review(session, record_type=record_type, record_id=record_id)
    if review is None:
        review, created = _insert_or_adopt_review(
            session,
            record_type=record_type,
            record_id=record_id,
            status=RecordReviewStatus.not_reviewed,
            submission_id=None,
            created_by=None,
            note=None,
        )
        if created:
            _emit_review_event(
                session,
                review=review,
                event_kind=RecordReviewEventKind.created,
                from_status=None,
                to_status=RecordReviewStatus.not_reviewed,
                actor_user_id=None,
            )
    # Wall-clock time, not transaction start: a check must order after any flag stamped earlier in the same transaction.
    event = RecordReviewEvent(
        record_review_id=review.id,
        event_kind=RecordReviewEventKind.checked,
        actor_user_id=actor.id,
        reason=note,
        created_at=func.clock_timestamp(),
    )
    session.add(event)
    session.flush()
    session.refresh(event, ["created_at"])
    return event


def latest_checks(session: Session, keys: Iterable[_RecordKey]) -> dict[_RecordKey, tuple[int, datetime]]:
    """``(actor id, time)`` of the latest ``checked`` event of each record among ``keys`` that has one."""
    wanted = sorted(set(keys), key=lambda key: (key[0].value, key[1]))
    if not wanted:
        return {}
    rows = session.execute(
        select(
            RecordReview.record_type,
            RecordReview.record_id,
            RecordReviewEvent.actor_user_id,
            RecordReviewEvent.created_at,
        )
        .join(RecordReview, RecordReviewEvent.record_review_id == RecordReview.id)
        .where(
            RecordReviewEvent.event_kind == RecordReviewEventKind.checked,
            RecordReviewEvent.actor_user_id.is_not(None),
            tuple_(RecordReview.record_type, RecordReview.record_id).in_(wanted),
        )
        .distinct(RecordReview.record_type, RecordReview.record_id)
        .order_by(RecordReview.record_type, RecordReview.record_id, RecordReviewEvent.id.desc())
    )
    return {(row.record_type, row.record_id): (row.actor_user_id, row.created_at) for row in rows}


def approval_order(
    keys: Sequence[_RecordKey],
    depth: Mapping[_RecordKey, int],
    chains: ReviewChains,
    judged_alone: Collection[_RecordKey] = frozenset(),
) -> list[int]:
    """The indexes of ``keys`` in the order a bulk approval approves them.

    A key judged alone goes first, so its refusal is raised before anything is written. A source is approved before
    the record resting on it (``depth``); a record before another on one chain is approved first, so the later one
    replaces it. Keys that tie keep their order.
    """
    return sorted(
        range(len(keys)),
        key=lambda index: (
            keys[index] not in judged_alone,
            depth[keys[index]],
            len(chains.predecessors(keys[index])),
            len(chains.replaced.get(keys[index], [])),
        ),
    )


def _require_sources_first(
    keys: Sequence[_RecordKey], found: Mapping[_RecordKey, set[tuple[SubmissionRecordType, int, str]]]
) -> None:
    """Raise ``RuntimeError`` unless every source among ``keys`` comes before the record resting on it."""
    position: dict[_RecordKey, int] = {}
    for index, key in enumerate(keys):
        position.setdefault(key, index)
    for key, index in position.items():
        for source_type, source_id, _role in found.get(key, ()):
            source_index = position.get((source_type, source_id))
            if source_index is not None and source_index >= index and (source_type, source_id) != key:
                raise RuntimeError(
                    f"the order given with keep_order puts {key[0].value} {key[1]} before "
                    f"{source_type.value} {source_id}, which it rests on"
                )


def bulk_set_record_review_status(
    session: Session,
    *,
    targets: Iterable[RecordRef],
    status: RecordReviewStatus,
    actor: AppUser,
    submission_id: Optional[int] = None,
    note: Optional[str] = None,
    refused_out: Optional[list[dict[str, Any]]] = None,
    submission_audit_event_id: Optional[int] = None,
    keep_order: bool = False,
    kept_out: Optional[list[dict[str, str]]] = None,
) -> list[RecordReview]:
    """Apply :func:`set_record_review_status` across many records.

    Used by the submission lifecycle to flip every linked record to
    ``approved`` / ``rejected`` / ``deprecated`` in one go. The whole
    batch shares the same actor and timestamp; if any single transition
    is disallowed, the call raises before mutating later targets and
    the caller's outer transaction rolls back. A product target whose
    evidence basis is not approvable refuses an approval the same way.

    An approval approves the sources of a record before the record, whatever the order of ``targets``. A
    product target whose required sources are neither approved nor approved in the call is left as it is: it is
    appended to ``refused_out`` (see :func:`split_sources_unapproved_targets`), and the call raises
    ``required_sources_not_approved`` instead, when ``refused_out`` is not given.
    The rows returned are those of the targets that were not refused, in the order of ``targets``.
    ``submission_audit_event_id`` names the submission approval that makes the change; it is set on every
    ``created`` and ``status_change`` event the call writes, deprecations of replaced records included.
    ``keep_order`` approves the targets in the order given instead of sorting them. Every source that is itself a
    target must come before the record resting on it; otherwise ``RuntimeError`` is raised before anything is
    written. An approval keeps a replaced record that an approved target, or a target already approved, rests on,
    directly or through other sources; it is appended to ``kept_out`` as ``{record_type, record_ref}``.
    """
    targets = list(targets)
    keys = [(target.record_type, target.record_id) for target in targets]
    chains: Optional[ReviewChains] = None
    already_approved: set[_RecordKey] = set()
    if status is RecordReviewStatus.approved:
        # Approval activates database immutability. The roots and then the review rows of every record on
        # the chains and of every source are locked in one stable order, so concurrent bulk approvals cannot
        # deadlock by receiving targets in opposite orders.
        products = [key for key in keys if key[0] in PRODUCT_RECORD_TYPES]
        found = required_sources(session, products)
        chains = lock_review_chains(session, keys, also=required_source_keys(session, products, found))
        by_type: dict[SubmissionRecordType, set[int]] = {}
        for record_type, record_id in products:
            by_type.setdefault(record_type, set()).add(record_id)
        # One derivation per record type for the batch; a record without a review row is derived when its row is made.
        recheck_records(session, by_type)
        approvable, refused = split_sources_unapproved_targets(session, targets, sources=found)
        if refused_out is None:
            # The approval of each refused target judges it, so its other refusals come first.
            judged_alone = {(target.record_type, target.record_id) for target in targets} - {
                (target.record_type, target.record_id) for target in approvable
            }
        else:
            judged_alone = set()
            targets = approvable
            refused_out.extend(refused)
        keys = [(target.record_type, target.record_id) for target in targets]
        depth, _blocked = dependency_depth(session, keys, found)
        already_approved = approved_among(session, keys)
        if keep_order:
            _require_sources_first(keys, found)
            order = list(range(len(keys)))
        else:
            order = approval_order(keys, depth, chains, judged_alone)
    else:
        lock_reviews(session, keys)
        order = list(range(len(targets)))
        judged_alone = set()
    withdrawing = status in WITHDRAWN_STATUSES
    before = review_statuses(session, keys) if withdrawing else {}

    out: dict[int, RecordReview] = {}
    for index in order:
        target = targets[index]
        out[index] = set_record_review_status(
            session,
            record_type=target.record_type,
            record_id=target.record_id,
            status=status,
            actor=actor,
            submission_id=submission_id,
            note=note,
            restamp_exempt=True,
            basis_rechecked=status is RecordReviewStatus.approved,
            chains=chains,
            reviews_locked=True,
            sources_checked=(target.record_type, target.record_id) not in judged_alone,
            submission_audit_event_id=submission_audit_event_id,
            tasks_deferred=True,
        )
    if withdrawing:
        # Once every target has changed, so a record withdrawn in this call has no task of its own.
        open_tasks_for_withdrawn(session, [key for key in keys if before.get(key) is not status])
    if chains is not None:
        kept = _deprecate_replaced(
            session,
            [key for key in keys if key not in already_approved],
            chains,
            actor,
            submission_audit_event_id=submission_audit_event_id,
            rests_from=keys,
        )
        if kept_out is not None:
            kept_out.extend(_kept_entries(session, kept))
    return [out[index] for index in range(len(targets))]


def approved_among(session: Session, keys: Iterable[_RecordKey]) -> set[_RecordKey]:
    """The keys whose review row is approved."""
    grouped = _by_type(keys)
    if not grouped:
        return set()
    return {
        (record_type, record_id)
        for record_type, record_id in session.execute(
            select(RecordReview.record_type, RecordReview.record_id).where(
                RecordReview.status == RecordReviewStatus.approved,
                or_(
                    *(
                        and_(RecordReview.record_type == record_type, RecordReview.record_id.in_(sorted(ids)))
                        for record_type, ids in grouped.items()
                    )
                ),
            )
        )
    }


def _move_blocked(current: RecordReviewStatus, status: RecordReviewStatus) -> bool:
    """Whether the transition table refuses moving a record from ``current`` to ``status``; staying put is allowed."""
    return current != status and status not in _ALLOWED_TRANSITIONS.get(current, frozenset())


def blocked_transitions(
    session: Session,
    *,
    targets: Iterable[RecordRef],
    status: RecordReviewStatus,
) -> list[tuple[RecordRef, RecordReviewStatus]]:
    """Targets whose current review status may not move to ``status``, with that status.

    A target with no review row is treated as ``not_reviewed``. Order is preserved.
    """
    targets = list(dict.fromkeys(targets))
    reviews = get_reviews_for_records(session, targets=targets)
    blocked: list[tuple[RecordRef, RecordReviewStatus]] = []
    for target in targets:
        review = reviews.get((target.record_type, target.record_id))
        current = review.status if review is not None else RecordReviewStatus.not_reviewed
        if _move_blocked(current, status):
            blocked.append((target, current))
    return blocked


def approval_blocks(
    session: Session, targets: Iterable[RecordRef], *, actor: AppUser | None
) -> dict[_RecordKey, dict[str, Any]]:
    """The targets an approval refuses by their status, their identity records or their depositor, each with its entry.

    The rules are the ones :func:`set_record_review_status` applies to a move to ``approved``, in its order. A target
    that is approved already is not asked again. A status that cannot move to ``approved`` is judged by
    :func:`blocked_transitions`. Of the rest, a record that holds a rejected identity record is
    ``identity_record_rejected`` (its ``identity_records`` named), and one that ``actor`` deposited is
    ``record_self_approval``; ``actor`` ``None`` leaves self-approval unjudged.

    Each entry is ``{record_type, record_ref, review_status, target_status}``, public refs only, with ``refusal_code``
    (and ``identity_records`` for a rejected identity) added to the two that are not a status; the keys are in the
    order of ``targets``.
    """
    targets = list(dict.fromkeys(targets))
    reviews = get_reviews_for_records(session, targets=targets)
    statuses: dict[_RecordKey, RecordReviewStatus] = {}
    for target in targets:
        review = reviews.get((target.record_type, target.record_id))
        statuses[(target.record_type, target.record_id)] = (
            review.status if review is not None else RecordReviewStatus.not_reviewed
        )
    approved = RecordReviewStatus.approved
    stuck = {key for key, current in statuses.items() if _move_blocked(current, approved)}
    open_keys = [key for key, current in statuses.items() if key not in stuck and current is not approved]
    rejected = rejected_identities_held(session, open_keys)
    own = [key for key in open_keys if key not in rejected]
    self_approved = refused_self_approval(session, actor=actor, targets=own) if actor is not None and own else {}
    code: dict[_RecordKey, str] = dict.fromkeys(rejected, "identity_record_rejected")
    code.update({key: "record_self_approval" for key, refused in self_approved.items() if refused})
    blocked = [key for key in statuses if key in stuck or key in code]
    refs = resolve_record_public_refs(session, blocked)
    out: dict[_RecordKey, dict[str, Any]] = {}
    for key in blocked:
        entry: dict[str, Any] = {"record_type": key[0].value}
        if key in refs:
            entry["record_ref"] = refs[key]
        entry["review_status"] = statuses[key].value
        entry["target_status"] = approved.value
        if key in code:
            entry["refusal_code"] = code[key]
        if key in rejected:
            entry["identity_records"] = _identity_entries(session, rejected[key])
        out[key] = entry
    return out


def _ensure_reviews(
    session: Session,
    *,
    targets: Iterable[RecordRef],
    status: RecordReviewStatus,
    submission_id: Optional[int],
    created_by: Optional[int],
    note: Optional[str],
) -> tuple[list[RecordReview], set[int]]:
    """Ensure a review row per target; returns the rows and the ids of those this call created.

    The basis of the product targets without a row is derived first, one statement per record type.
    """
    if status in _TERMINAL_STATUSES:
        raise DomainError(
            "ensure_record_review cannot create rows in a terminal status; "
            "use set_record_review_status for approved/rejected/deprecated."
        )
    targets = list(targets)
    existing = get_reviews_for_records(session, targets=targets)
    missing: dict[SubmissionRecordType, set[int]] = {}
    for target in targets:
        if target.record_type in PRODUCT_RECORD_TYPES and (target.record_type, target.record_id) not in existing:
            missing.setdefault(target.record_type, set()).add(target.record_id)
    bases: dict[_RecordKey, Evidence] = {}
    for record_type, ids in missing.items():
        derived = derive_evidence(session, record_type, ids)
        for record_id in ids:
            bases[(record_type, record_id)] = derived.get(record_id, Evidence(EvidenceBasis.none))
    out: list[RecordReview] = []
    created: set[int] = set()
    for target in targets:
        key = (target.record_type, target.record_id)
        review = existing.get(key)
        if review is None:
            review = ensure_record_review(
                session,
                record_type=target.record_type,
                record_id=target.record_id,
                status=status,
                submission_id=submission_id,
                created_by=created_by,
                note=note,
                evidence_basis=bases[key].basis if key in bases else None,
                evidence_gaps=bases[key].gaps if key in bases else None,
            )
            existing[key] = review
            if key in bases:
                created.add(review.id)
        out.append(review)
    return out, created


def bulk_ensure_record_reviews(
    session: Session,
    *,
    targets: Iterable[RecordRef],
    status: RecordReviewStatus = RecordReviewStatus.not_reviewed,
    submission_id: Optional[int] = None,
    created_by: Optional[int] = None,
    note: Optional[str] = None,
) -> list[RecordReview]:
    """Idempotently ensure review rows exist for many records.

    A row created for a product record carries its evidence basis.
    """
    reviews, _ = _ensure_reviews(
        session, targets=targets, status=status, submission_id=submission_id, created_by=created_by, note=note
    )
    return reviews


def get_reviews_for_records(
    session: Session,
    *,
    targets: Iterable[RecordRef],
) -> dict[tuple[SubmissionRecordType, int], RecordReview]:
    """Bulk fetch existing review rows keyed by ``(record_type, record_id)``."""
    pairs = list(targets)
    if not pairs:
        return {}
    stmt = select(RecordReview).where(
        or_(
            *(
                and_(
                    RecordReview.record_type == p.record_type,
                    RecordReview.record_id == p.record_id,
                )
                for p in pairs
            )
        )
    )
    return {
        (row.record_type, row.record_id): row
        for row in session.scalars(stmt).all()
    }


@dataclass(frozen=True)
class ReviewPolicy:
    """How a workflow should record review rows for the entities it creates.

    Workflows accept a ``ReviewPolicy`` rather than inferring moderation
    context from their environment; the route or higher-level orchestrator
    sets it explicitly:

    * legacy direct ingest → ``ReviewPolicy()`` (default, ``not_reviewed``,
      no submission link) — kept for nested/internal callers and tests,
    * direct ``/uploads/*`` ingest → ``ReviewPolicy(status=not_reviewed,
      submission_id=submission.id, link_records=True)``: every produced
      record is initialised as awaiting review *and* linked to the submission,
    * hosted bundle submission → ``ReviewPolicy(status=not_reviewed,
      submission_id=submission.id)``: the bundle workflow creates its own
      curated ``submission_record_link`` rows, so it leaves
      ``link_records`` False to avoid linking the full target set twice.

    **No ingestion pathway deposits at ``under_review``**, and none should.
    That status is a claim that a human has the record open; it is entered by
    a curator through :func:`set_record_review_status`, never by an upload.

    ``link_records`` only takes effect when ``submission_id`` is set.
    """

    status: RecordReviewStatus = RecordReviewStatus.not_reviewed
    submission_id: Optional[int] = None
    link_records: bool = False


_DEFAULT_REVIEW_POLICY = ReviewPolicy()


def _ensure_record_link(
    session: Session,
    *,
    submission_id: int,
    record_type: SubmissionRecordType,
    record_id: int,
    role: Optional[str] = None,
) -> None:
    """Idempotently attach ``(record_type, record_id, role)`` to a submission.

    Mirrors :func:`app.services.submission.link_record` but writes the model
    row directly so this module stays free of a service-level import cycle
    (``app.services.submission`` imports from here). Review-target links use
    ``role=None``; artifact evidence links use ``role="artifact"``. The
    curated links the bundle workflow makes remain its own responsibility.

    ``ON CONFLICT DO NOTHING`` for the same reasons as
    :func:`_insert_or_adopt_review`, with which this shares a loop: it makes
    the idempotency one atomic statement instead of a check-then-insert, and
    costs no subtransaction per target. ``uq_submission_record_link_identity``
    is declared ``NULLS NOT DISTINCT``, so a ``role=None`` link collides with
    an existing ``role=None`` link exactly as intended.

    A collision here is currently only reachable within one transaction (a
    submission id is not visible to another session until its creating
    upload commits), so this is hardening rather than a live-race fix — but
    it also removes a per-target ``SELECT``.
    """
    session.execute(
        pg_insert(SubmissionRecordLink)
        .values(
            submission_id=submission_id,
            record_type=record_type,
            record_id=record_id,
            role=role,
        )
        .on_conflict_do_nothing(constraint=_RECORD_LINK_UNIQUE_CONSTRAINT)
    )


def _artifact_ids_for_calculations(
    session: Session, calculation_ids: Iterable[int]
) -> list[int]:
    """Return ids of every ``calculation_artifact`` under the given calcs."""
    ids = set(calculation_ids)
    if not ids:
        return []
    return list(
        session.scalars(
            select(CalculationArtifact.id)
            .where(CalculationArtifact.calculation_id.in_(ids))
            .order_by(CalculationArtifact.id)
        ).all()
    )


def apply_review_policy(
    session: Session,
    *,
    targets: Iterable[RecordRef],
    policy: Optional[ReviewPolicy],
    created_by: Optional[int],
) -> list[RecordReview]:
    """Workflow-side entry point for ensuring review rows post-persist.

    Idempotent — existing review rows are returned unchanged, including one
    created by a *concurrent* upload against the same deduped identity (see
    :func:`_insert_or_adopt_review`). This is the last statement of every
    upload workflow, so it runs holding a transaction that already contains
    the whole payload; it must not be able to collide with a row that says
    what it was about to say.

    It is deliberately not otherwise isolated from that payload. Unlike the
    idempotency receipt or the ``ingestion_succeeded`` audit event, a
    ``record_review`` row is not a description of the science — it is the
    record's admission ticket into the review pipeline. A record deposited
    without one reads as ``not_reviewed`` (``_NO_REVIEW_ROW_RANK`` in
    ``app.services.scientific_read.sql_review``), indistinguishable from a
    legacy internal record, and without its ``submission_record_link`` no
    curator can ever approve it. Swallowing a failure here would store
    stranded science and return ``201``. And because this runs before the
    response is determined, failing yields an honest ``5xx`` to a client that
    can retry the same payload — a recoverable outcome, unlike the incident's.

    Pass ``policy=None`` to opt out (used by callers that only want to recurse
    into nested workflows without double-writing).

    When the policy carries a ``submission_id`` and ``link_records`` is set,
    each target is also idempotently linked to that submission, so the upload
    event's full record set is traceable through ``submission_record_link``.
    Uploaded artifacts attached to any linked ``calculation`` target are
    additionally linked as evidence (``role="artifact"``) — they are *not*
    given ``record_review`` rows, since an artifact is contribution evidence,
    not a reviewable scientific result.

    Product records among the targets get their evidence basis on the review
    row: at the insert for a new row, by
    :func:`app.services.evidence_basis.stamp_evidence_basis` for one that exists.
    """
    if policy is None:
        return []
    targets = list(targets)
    if policy.submission_id is not None:
        # The deposit's warnings are stored against these records by the route or worker that finishes the request.
        note_deposit_targets(session, policy.submission_id, targets)
    # A derivation failure fails the deposit, like a failed review row.
    reviews, created = _ensure_reviews(
        session,
        targets=targets,
        status=policy.status,
        submission_id=policy.submission_id,
        created_by=created_by,
        note=None,
    )
    # A row that was already there is derived again: this deposit may have added to what it rests on.
    # Updating the row takes the record's root inside the database, so both are locked first, in the one order.
    existing = [review for review in reviews if review.id not in created]
    stamped = [review for review in existing if review.record_type in PRODUCT_RECORD_TYPES]
    if stamped:
        locked = lock_reviews(session, [(review.record_type, review.record_id) for review in stamped])
        stamp_evidence_basis(session, locked)
    if policy.submission_id is not None and policy.link_records:
        for target in targets:
            _ensure_record_link(
                session,
                submission_id=policy.submission_id,
                record_type=target.record_type,
                record_id=target.record_id,
            )
        calc_ids = [
            t.record_id
            for t in targets
            if t.record_type is SubmissionRecordType.calculation
        ]
        for artifact_id in _artifact_ids_for_calculations(session, calc_ids):
            _ensure_record_link(
                session,
                submission_id=policy.submission_id,
                record_type=SubmissionRecordType.artifact,
                record_id=artifact_id,
                role=_ARTIFACT_LINK_ROLE,
            )
    return reviews


__all__ = [
    "RecordRef",
    "ReviewPolicy",
    "apply_review_policy",
    "blocked_transitions",
    "bulk_ensure_record_reviews",
    "bulk_set_record_review_status",
    "ensure_record_review",
    "get_record_review",
    "get_reviews_for_records",
    "latest_checks",
    "list_record_review_events",
    "list_record_reviews",
    "mark_record_checked",
    "set_record_review_status",
    "split_unapprovable_targets",
    "unapprovable_entry",
]
