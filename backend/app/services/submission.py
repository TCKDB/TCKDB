"""Service helpers for the submission moderation lifecycle.

Everything that mutates a :class:`Submission` row (status changes,
precheck recording, record linkage, supersession) funnels through this
module so that:

* a matching :class:`SubmissionAuditEvent` is appended for every change,
* append-only behaviour for audit events is enforced in code (no
  update/delete paths exist), and
* business rules — curator/admin gating, rejection reason required, no
  uploader self-approval — live in one place.

The module deliberately does not handle authentication or authorisation
itself; the caller (API route or workflow) must pass the acting user and
this layer validates their :class:`AppUserRole` (and, for supersession,
their ownership of both submissions) against the requested action.

Current moderation is entirely curator-driven. The ``mark_precheck_result``
helper and the ``SubmissionActorKind.llm`` actor kind are reserved for a
possible future automated-review feature; they are not part of the MVP, no
HTTP route invokes them, and no background process is wired up. If/when
automated review lands, the only invariant baked into the rest of this
module is that an automated/LLM actor must never be recorded as a human
approver.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Iterable, NamedTuple, Optional

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.api.errors import (
    DomainError,
    RecordReviewConflict,
    SubmissionSelfApprovalForbidden,
    not_found,
)
from app.db.models.app_user import AppUser
from app.db.models.common import (
    AppUserRole,
    EvidenceBasis,
    RecordReviewStatus,
    SubmissionActorKind,
    SubmissionAuditEventKind,
    SubmissionKind,
    SubmissionPrecheckLabel,
    SubmissionRecordType,
    SubmissionSourceKind,
    SubmissionStatus,
)
from app.db.models.record_review import RecordReview
from app.db.models.submission import (
    Submission,
    SubmissionAuditEvent,
    SubmissionRecordLink,
)
from app.services.evidence_basis import PRODUCT_RECORD_TYPES, Evidence
from app.services.evidence_basis_recheck import calculations_read_by
from app.services.identity_dependents import identity_records_in_use
from app.services.public_refs import PREFIXES
from app.services.record_refs import resolve_record_public_refs
from app.services.record_review import (
    RecordRef,
    approval_blocks,
    approval_order,
    approved_among,
    blocked_transitions,
    bulk_set_record_review_status,
    lock_review_chains,
    records_replaced_through_submissions,
    review_chains,
    split_sources_unapproved_targets,
    split_superseded_targets,
    split_unapprovable_targets,
    unapprovable_entry,
)
from app.services.review_sources import (
    dependency_depth,
    required_source_closure,
    required_source_keys,
    required_sources,
)
from app.services.scientific_read.handles import (
    handle_type_mismatch_error,
    is_ref_handle,
)
from app.services.submission_approval_sample import ApprovalSample, approval_sample, record_sample, refuse_incomplete

if TYPE_CHECKING:
    from app.services.machine_review.schemas import MachineReviewProviderResult

logger = logging.getLogger(__name__)

_CURATION_ROLES = frozenset({AppUserRole.curator, AppUserRole.admin})


def _now_naive_utc() -> datetime:
    """Return a naive UTC timestamp suitable for ``DateTime(timezone=False)``."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def resolve_actor_kind(user: AppUser) -> SubmissionActorKind:
    """Map an ``AppUser`` role onto the audit-event actor vocabulary.

    Users with the ``admin`` role record as :attr:`SubmissionActorKind.admin`,
    curators as :attr:`SubmissionActorKind.curator`, everyone else as
    :attr:`SubmissionActorKind.user`. LLM/system actor kinds are only
    produced through the dedicated precheck/system helpers below and never
    derive from an ``AppUser``.

    Public: other modules (``app.services.
    rights``, ``app.services.observation_identity_attach``) need this same
    mapping.
    """
    if user.role is AppUserRole.admin:
        return SubmissionActorKind.admin
    if user.role is AppUserRole.curator:
        return SubmissionActorKind.curator
    return SubmissionActorKind.user


def _require_submission(session: Session, submission_id: int) -> Submission:
    submission = session.get(Submission, submission_id)
    if submission is None:
        raise not_found("Submission", row_id=submission_id)
    return submission


def get_submission_by_ref(session: Session, submission_ref: str) -> Submission:
    """Return the submission whose public ref is ``submission_ref``, or 404.

    The resolver for producer-facing requests, which name a submission by
    its ``sub_`` ref rather than its row id. The 404 echoes the ref -- the
    caller supplied it -- and nothing else.
    """
    submission = session.scalars(
        select(Submission).where(Submission.public_ref == submission_ref)
    ).first()
    if submission is None:
        raise not_found("submission", ref=submission_ref)
    return submission


def get_submission(session: Session, submission_id: int) -> Submission:
    """Return a submission by id or raise :class:`NotFoundError`.

    Public read-one helper for API routes; permission checks are the
    caller's responsibility.
    """
    return _require_submission(session, submission_id)


def resolve_submission_ref(session: Session, ref: str) -> Submission:
    """Return the submission a producer path names by its ``sub_`` ref.

    Refs only: a producer write route refuses a row id. It resolves and nothing more; the caller applies
    its permission check to the returned row.

    :raises ValueError: 422 ``invalid_handle`` for a string that is not a
        ``<prefix>_<body>`` ref (an integer id included);
        :class:`~app.api.error_contract.CodedValueError`
        ``handle_type_mismatch`` for a ref carrying another resource's prefix.
    :raises NotFoundError: 404 ``handle_not_found`` when no such submission
        exists.
    """
    if not is_ref_handle(ref):
        raise ValueError(f"invalid_handle: {ref!r} is not a <prefix>_<body> public ref")
    expected = PREFIXES["Submission"]
    prefix = ref.split("_", 1)[0]
    if prefix != expected:
        raise handle_type_mismatch_error("submission", expected, prefix, noun="handle")
    submission = session.scalars(
        select(Submission).where(Submission.public_ref == ref)
    ).first()
    if submission is None:
        raise not_found("submission", ref=ref, code="handle_not_found")
    return submission


def _require_curator(user: AppUser) -> None:
    if user.role not in _CURATION_ROLES:
        raise DomainError("Curator or admin role required for this action")


class SubmissionSupersedeForbidden(DomainError):
    """The actor may not supersede this pair -- 403 on the wire.

    A class rather than a status literal so the raise site says who may do
    what and the route only translates, as
    :class:`app.services.rights.RightsAttestationForbidden` does. A
    :class:`DomainError` subclass so that a caller which forgets to
    translate it still refuses (400) rather than proceeding.
    """


def can_act_on_submission(submission: Submission, user: AppUser) -> bool:
    """The submission's creator, or a curator/admin.

    The rule every submission read on ``/api/v1/submissions`` applies
    (``_can_view`` in ``app.api.routes.submissions``), stated here so a
    service-level write can apply the same one.
    """
    return user.role in _CURATION_ROLES or submission.created_by == user.id


# ---------------------------------------------------------------------------
# Creation
# ---------------------------------------------------------------------------


def create_submission(
    session: Session,
    *,
    created_by: int,
    submission_kind: SubmissionKind,
    source_kind: SubmissionSourceKind = SubmissionSourceKind.api,
    upload_job_id: str | None = None,
    title: str | None = None,
    summary: str | None = None,
    supersedes_submission_id: int | None = None,
) -> Submission:
    """Create a pending submission and log ``submission_created``.

    :param created_by: Uploader's ``AppUser.id``.
    :param submission_kind: Submission family (``conformer``, ``thermo``, …).
    :param source_kind: Where the submission came from; defaults to ``api``.
    :param upload_job_id: Async upload-job id, if routed through the queue.
    :param supersedes_submission_id: Prior submission this one replaces. The
        previous submission is not mutated here; call :func:`supersede_submission`
        to flip its status once the new one is known to have ingested.
    :raises NotFoundError: If ``supersedes_submission_id`` is given but does
        not resolve to an existing submission.
    """
    if session.get(AppUser, created_by) is None:
        raise not_found("AppUser", row_id=created_by)

    if supersedes_submission_id is not None:
        _require_submission(session, supersedes_submission_id)

    submission = Submission(
        created_by=created_by,
        submission_kind=submission_kind,
        source_kind=source_kind,
        upload_job_id=upload_job_id,
        title=title,
        summary=summary,
        supersedes_submission_id=supersedes_submission_id,
        status=SubmissionStatus.pending,
    )
    session.add(submission)
    session.flush()

    append_audit_event(
        session,
        submission=submission,
        event_kind=SubmissionAuditEventKind.submission_created,
        actor_user_id=created_by,
        actor_kind=SubmissionActorKind.user,
        to_status=SubmissionStatus.pending,
        related_submission_id=supersedes_submission_id,
    )
    return submission


# ---------------------------------------------------------------------------
# Audit log
# ---------------------------------------------------------------------------


def append_audit_event(
    session: Session,
    *,
    submission: Submission,
    event_kind: SubmissionAuditEventKind,
    actor_kind: SubmissionActorKind,
    actor_user_id: int | None = None,
    from_status: SubmissionStatus | None = None,
    to_status: SubmissionStatus | None = None,
    reason: str | None = None,
    summary: str | None = None,
    details_json: dict[str, Any] | None = None,
    related_submission_id: int | None = None,
) -> SubmissionAuditEvent:
    """Append one audit event. Never mutates prior events.

    Most callers should prefer the higher-level helpers (``approve_submission``,
    ``mark_precheck_result``, …) which use this internally; use this directly
    only for free-form events such as ``ingestion_succeeded`` from workflow
    code.
    """
    event = SubmissionAuditEvent(
        submission_id=submission.id,
        actor_user_id=actor_user_id,
        actor_kind=actor_kind,
        event_kind=event_kind,
        from_status=from_status,
        to_status=to_status,
        reason=reason,
        summary=summary,
        details_json=details_json,
        related_submission_id=related_submission_id,
    )
    session.add(event)
    session.flush()
    return event


def list_audit_events(
    session: Session, *, submission_id: int, offset: int = 0, limit: int = 50
) -> list[SubmissionAuditEvent]:
    """Return audit events for a submission, oldest first.

    :raises NotFoundError: If the submission does not exist, so callers can
        distinguish "no events yet" from "unknown submission".
    """
    _require_submission(session, submission_id)
    stmt = (
        select(SubmissionAuditEvent)
        .where(SubmissionAuditEvent.submission_id == submission_id)
        .order_by(SubmissionAuditEvent.id.asc())
        .offset(offset)
        .limit(limit)
    )
    rows = session.scalars(stmt).all()
    return list(rows)


def get_latest_llm_precheck_audit_event(
    session: Session, *, submission_id: int
) -> SubmissionAuditEvent | None:
    """Return the newest advisory LLM precheck audit event for a submission.

    Selection is deterministic: newest ``created_at`` wins, with the audit
    event primary key as a tie-breaker. Absence means only that no advisory
    review has been recorded.
    """
    _require_submission(session, submission_id)
    return session.scalars(
        select(SubmissionAuditEvent)
        .where(
            SubmissionAuditEvent.submission_id == submission_id,
            SubmissionAuditEvent.event_kind
            == SubmissionAuditEventKind.llm_precheck_recorded,
        )
        .order_by(
            SubmissionAuditEvent.created_at.desc(),
            SubmissionAuditEvent.id.desc(),
        )
        .limit(1)
    ).first()


# ---------------------------------------------------------------------------
# Ingestion outcome
# ---------------------------------------------------------------------------


def mark_ingestion_succeeded(
    session: Session,
    *,
    submission: Submission,
    summary: str | None = None,
    details_json: dict[str, Any] | None = None,
) -> SubmissionAuditEvent:
    """Log that chemistry ingestion produced the scientific records.

    The submission status is left unchanged — ingestion success does not
    imply moderation approval.
    """
    return append_audit_event(
        session,
        submission=submission,
        event_kind=SubmissionAuditEventKind.ingestion_succeeded,
        actor_kind=SubmissionActorKind.system,
        summary=summary,
        details_json=details_json,
    )


def mark_ingestion_failed(
    session: Session,
    *,
    submission: Submission,
    reason: str,
    details_json: dict[str, Any] | None = None,
) -> SubmissionAuditEvent:
    """Log that chemistry ingestion failed for this submission."""
    return append_audit_event(
        session,
        submission=submission,
        event_kind=SubmissionAuditEventKind.ingestion_failed,
        actor_kind=SubmissionActorKind.system,
        reason=reason,
        details_json=details_json,
    )


# ---------------------------------------------------------------------------
# Advisory LLM precheck audit
# ---------------------------------------------------------------------------


def record_machine_review_audit_event(
    session: Session,
    *,
    submission: Submission,
    result: "MachineReviewProviderResult",
    provider: str | None = None,
) -> SubmissionAuditEvent:
    """Record a native machine-review provider result as an audit event.

    Minimal service glue for the provider contract: the ``details_json`` carries
    ``format`` (the name ``machine_review`` beside its integer version: the marker the adapter
    dispatches on), so the persisted event is read back by the adapter. It writes only ``submission_audit_event`` —
    ``actor_kind=llm``, ``event_kind=llm_precheck_recorded`` — and never mutates
    submission status, moderation, summary columns, record-review rows, or
    scientific records.

    Its callers in ``app/`` are
    :func:`~app.services.machine_review.run.run_machine_review_for_submission`
    (the in-process runner)
    and the machine-review worker, through ``run.record_review``.
    A review is requested with ``POST /api/v1/machine-review/jobs``.
    It remains an explicit, caller-driven recorder: nothing on the upload
    path calls it, and uploading never produces one of these events.
    Commit control stays with the caller (this only flushes, via
    :func:`append_audit_event`).
    """
    from app.services.machine_review.providers.interface import (
        machine_review_result_to_details_json,
    )

    details_json = machine_review_result_to_details_json(result)
    # The v2 result already carries ``provider`` as a first-class field; only
    # add a sibling key if an explicit override is supplied and the payload
    # didn't already set it (the adapter prefers the in-payload value).
    if provider is not None and details_json.get("provider") is None:
        details_json["provider"] = provider

    return append_audit_event(
        session,
        submission=submission,
        event_kind=SubmissionAuditEventKind.llm_precheck_recorded,
        actor_kind=SubmissionActorKind.llm,
        summary=result.summary,
        details_json=details_json,
    )


# ---------------------------------------------------------------------------
# Precheck (reserved for future automated review — not part of the MVP)
# ---------------------------------------------------------------------------


def mark_precheck_result(
    session: Session,
    *,
    submission_id: int,
    label: SubmissionPrecheckLabel,
    model: str | None = None,
    summary: str | None = None,
    details_json: dict[str, Any] | None = None,
) -> Submission:
    """Record an automated precheck outcome on the submission.

    Reserved for a possible future automated-review feature. No HTTP route
    exposes this helper today and no background process invokes it; current
    moderation is curator-driven. The helper is kept (and tested) so the
    placeholder columns and audit-event vocabulary stay coherent if such a
    feature is added later.

    Only submissions still in the ``pending`` state advance to
    ``precheck_passed`` or ``auto_flagged``; precheck never overrides a
    curator decision and automated/LLM actors are never recorded as
    approvers.
    """
    submission = _require_submission(session, submission_id)

    if submission.status not in {SubmissionStatus.pending}:
        raise DomainError(
            "Precheck can only be applied to pending submissions "
            f"(current status: {submission.status.value})"
        )

    from_status = submission.status
    to_status = (
        SubmissionStatus.precheck_passed
        if label is SubmissionPrecheckLabel.passed
        else SubmissionStatus.auto_flagged
    )

    submission.status = to_status
    submission.llm_precheck_label = label
    submission.llm_precheck_model = model
    submission.llm_precheck_summary = summary
    submission.llm_precheck_at = _now_naive_utc()
    session.flush()

    event_kind = (
        SubmissionAuditEventKind.llm_precheck_passed
        if label is SubmissionPrecheckLabel.passed
        else SubmissionAuditEventKind.llm_precheck_flagged
    )
    append_audit_event(
        session,
        submission=submission,
        event_kind=event_kind,
        actor_kind=SubmissionActorKind.llm,
        from_status=from_status,
        to_status=to_status,
        summary=summary,
        details_json=details_json,
    )
    return submission


# ---------------------------------------------------------------------------
# Curator actions
# ---------------------------------------------------------------------------


_APPROVABLE_FROM = frozenset(
    {
        SubmissionStatus.pending,
        SubmissionStatus.precheck_passed,
        SubmissionStatus.auto_flagged,
    }
)


def _record_links_as_targets(
    submission: Submission,
) -> list[RecordRef]:
    """Project ``submission_record_link`` rows into the ``RecordRef`` shape
    used by the record-review service.

    Artifact links are evidence lineage only. Their visibility and acceptance
    inherit from the owning calculation, so they must never acquire an
    independent ``record_review`` row during submission transitions.
    """
    return [
        RecordRef(record_type=link.record_type, record_id=link.record_id)
        for link in submission.record_links
        if link.record_type is not SubmissionRecordType.artifact
    ]


#: Why a transition that follows a submission left a linked record as it was.
SKIPPED_IN_USE_REASON = "in_use_by_other_records"

#: Why a submission approval left a linked product record as it was.
SKIPPED_UNAPPROVABLE_REASON = "evidence_basis_not_approvable"

#: Why a submission approval left a linked product record, backed as it needs, as it was.
SKIPPED_GAPS_REASON = "evidence_gaps_open"

#: Why a submission approval left a linked product record, backed as it needs, whose sources stay unapproved.
SKIPPED_SOURCES_REASON = "required_sources_not_approved"


def _skipped_reason(entry: dict) -> str:
    """The basis keeps a record from approval first; a record that is backed is left for its gaps, then its sources."""
    if "required_sources" in entry:
        return SKIPPED_SOURCES_REASON
    return (
        SKIPPED_GAPS_REASON
        if entry.get("evidence_gaps") and entry["evidence_basis"] == EvidenceBasis.calculations_with_outputs.value
        else SKIPPED_UNAPPROVABLE_REASON
    )


def _in_link_order(
    linked: list[RecordRef],
    after_basis: list[RecordRef],
    approvable: list[RecordRef],
    by_basis: list[dict],
    by_sources: list[dict],
) -> list[dict]:
    """The entries of both splits, in the order of the ``linked`` targets they name."""
    kept_by_basis = {(t.record_type, t.record_id) for t in after_basis}
    kept = {(t.record_type, t.record_id) for t in approvable}
    basis, sources = iter(by_basis), iter(by_sources)
    out: list[dict] = []
    for target in linked:
        key = (target.record_type, target.record_id)
        if key not in kept_by_basis:
            out.append(next(basis))
        elif key not in kept:
            out.append(next(sources))
    return out


def _split_in_use(
    session: Session, submission: Submission
) -> tuple[list[RecordRef], list[dict[str, str]]]:
    """Split the submission's review targets into ``(movable, skipped)``.

    ``skipped`` are the identity records something outside the submission uses
    (see :func:`app.services.identity_dependents.identity_records_in_use`), each
    as ``{record_type, record_ref, reason}`` with public refs only, sorted.
    ``movable`` keeps link order, without duplicates.
    """
    targets = list(dict.fromkeys(_record_links_as_targets(submission)))
    in_use = identity_records_in_use(session, submission_id=submission.id, targets=targets)
    movable = [t for t in targets if (t.record_type, t.record_id) not in in_use]
    refs = resolve_record_public_refs(session, list(in_use))
    skipped: list[dict[str, str]] = []
    for key in in_use:
        entry = {"record_type": key[0].value}
        if key in refs:
            entry["record_ref"] = refs[key]
        entry["reason"] = SKIPPED_IN_USE_REASON
        skipped.append(entry)
    skipped.sort(key=lambda item: (item["record_type"], item.get("record_ref", "")))
    return movable, skipped


def _kept_by_skipped_replacements(
    session: Session,
    submission: Submission,
    linked: list[RecordRef],
    approvable: list[RecordRef],
    unapprovable: list[dict],
    deprecable: list[RecordRef],
    *,
    skipped_superseded: bool = False,
) -> tuple[set[tuple[SubmissionRecordType, int]], list[tuple[SubmissionRecordType, int]]]:
    """The records of superseded submissions that this approval leaves as they are, and which of them stand approved.

    A record is replaced only by an approved record of the same type and
    subject. Kept are the records that only a skipped record of ``submission``
    would have replaced, and, when the approval skipped any product record
    (``unapprovable``, or ``skipped_superseded`` for one a later record already
    replaces), the product records of the superseded submission (``deprecable``)
    that no record of ``submission`` replaces at all. A record that another,
    approvable record of the submission also replaces is not kept. Each entry
    of ``unapprovable`` gains ``superseded_record_refs``: the public refs of the
    approved records it leaves in place.

    :returns: ``(kept, standing)``; ``standing`` are the kept records with no
        counterpart in ``submission`` that are approved, sorted.
    """
    approvable_keys = {(t.record_type, t.record_id) for t in approvable}
    skipped = [t for t in linked if (t.record_type, t.record_id) not in approvable_keys]

    through = records_replaced_through_submissions(
        session, [(t.record_type, t.record_id) for t in linked], submission_ids=[submission.id]
    )

    def replaced(target: RecordRef) -> set[tuple[SubmissionRecordType, int]]:
        ids = through.get((target.record_type, target.record_id), [])
        return {(target.record_type, record_id) for record_id in ids}

    taken: set[tuple[SubmissionRecordType, int]] = set()
    for target in approvable:
        taken |= replaced(target)
    own_by_entry: list[set[tuple[SubmissionRecordType, int]]] = []
    kept: set[tuple[SubmissionRecordType, int]] = set()
    for target in skipped:
        own = replaced(target) - taken
        own_by_entry.append(own)
        kept |= own
    alone: set[tuple[SubmissionRecordType, int]] = set()
    if unapprovable or skipped_superseded:
        covered = taken.union(*(replaced(target) for target in skipped)) if skipped else taken
        alone = {
            (t.record_type, t.record_id)
            for t in deprecable
            if t.record_type in PRODUCT_RECORD_TYPES and (t.record_type, t.record_id) not in covered
        }
        kept |= alone
    standing = approved_among(session, kept)
    refs = resolve_record_public_refs(session, sorted(standing, key=lambda key: (key[0].value, key[1])))
    for own, entry in zip(own_by_entry, unapprovable, strict=True):
        entry["superseded_record_refs"] = [
            refs[key] for key in sorted(own & standing, key=lambda item: item[1]) if key in refs
        ]
    return kept, sorted(alone & standing, key=lambda key: (key[0].value, key[1]))


def _split_calculations_that_stay(
    session: Session, targets: list[RecordRef]
) -> tuple[list[RecordRef], list[dict[str, str]]]:
    """``(targets, left)``: ``targets`` without the calculations that cannot move to ``deprecated``, and those listed."""
    calculations = [t for t in targets if t.record_type is SubmissionRecordType.calculation]
    stuck = blocked_transitions(session, targets=calculations, status=RecordReviewStatus.deprecated)
    if not stuck:
        return targets, []
    refs = resolve_record_public_refs(session, [(t.record_type, t.record_id) for t, _ in stuck])
    left = []
    for target, current in stuck:
        entry = {"record_type": target.record_type.value}
        if (target.record_type, target.record_id) in refs:
            entry["record_ref"] = refs[(target.record_type, target.record_id)]
        entry["review_status"] = current.value
        left.append(entry)
    gone = {t for t, _ in stuck}
    return [t for t in targets if t not in gone], left


def _without_kept(
    session: Session, targets: list[RecordRef], kept: set[tuple[SubmissionRecordType, int]]
) -> list[RecordRef]:
    """``targets`` without the kept records and without the calculations a kept record's basis reads."""
    if not kept:
        return targets
    by_type: dict[SubmissionRecordType, set[int]] = {}
    for record_type, record_id in kept:
        by_type.setdefault(record_type, set()).add(record_id)
    held = set().union(*calculations_read_by(session, by_type).values())
    return [
        target
        for target in targets
        if (target.record_type, target.record_id) not in kept
        and not (target.record_type is SubmissionRecordType.calculation and target.record_id in held)
    ]


def _blocking_records(
    session: Session, targets: list[RecordRef], status: RecordReviewStatus
) -> list[dict[str, str]]:
    """The targets whose review status cannot move to ``status``.

    Each as ``{record_type, record_ref, review_status, target_status}``, public refs only.
    """
    blocked = blocked_transitions(session, targets=targets, status=status)
    if not blocked:
        return []
    refs = resolve_record_public_refs(
        session, [(target.record_type, target.record_id) for target, _ in blocked]
    )
    blocking: list[dict[str, str]] = []
    for target, current in blocked:
        entry = {"record_type": target.record_type.value}
        key = (target.record_type, target.record_id)
        if key in refs:
            entry["record_ref"] = refs[key]
        entry["review_status"] = current.value
        entry["target_status"] = status.value
        blocking.append(entry)
    return blocking


def _refuse_blocked(submission: Submission, blocking: list[dict[str, Any]], message: str) -> None:
    """Raise the 409 that ``message`` opens with the code of, when ``blocking`` is not empty."""
    if blocking:
        raise RecordReviewConflict(
            message,
            context={
                "submission_ref": submission.public_ref,
                "blocking_records": blocking,
            },
        )


_Key = tuple[SubmissionRecordType, int]

#: The 409 message of ``submission_approval_blocked``.
_BLOCKED_MESSAGE = (
    "submission_approval_blocked: approving this submission would move records "
    "whose review status does not allow it; change the review status of each "
    "blocking record, then approve the submission."
)

#: The 409 message of ``submission_has_no_approvable_record``.
_NO_APPROVABLE_MESSAGE = (
    "submission_has_no_approvable_record: nothing this submission links can be approved: its statmech, "
    "thermo, kinetics, transport or network solve records are not backed by calculations with output "
    "files for every required role, leave a field unstated that approval needs, or rest on records that "
    "are not approved; reject the submission or leave it as it is."
)


@dataclass(frozen=True)
class SubmissionApprovalPlan:
    """What approving a submission does, as :func:`plan_submission_approval` classifies it.

    ``approve_targets`` are the records the approval hands to the bulk approval, without duplicates, in the
    order it approves them: ``would_approve`` are those whose status changes, in the order they are approved (a
    source before the record resting on it), and ``already_approved`` those that already stand approved.
    ``would_refuse`` are the product records left as they are, each with its ``reason`` and, for a source
    refusal, its ``required_sources``; ``unapprovable`` is the same list as the refusal 409 gives it.
    ``skipped_superseded`` are the records a later approved record replaces. ``would_deprecate`` are the records of
    the superseded submission the approval deprecates; ``skipped_in_use``, ``kept`` and ``left`` those it leaves
    as they are, and why. ``blocking`` are the records the approval refuses (a status that cannot move as it needs,
    a rejected identity record the record rests on, or a record the actor deposited; each of the last two carries its
    ``refusal_code``), none of them in ``approve_targets`` or ``would_approve``, and ``refusal_code`` the code the
    approval is refused with, ``None`` when it is not. ``sample`` is what the
    approval requires checked. ``refs`` holds the public ref of each record the plan names.
    """

    submission_ref: str
    approve_targets: list[RecordRef]
    would_approve: list[RecordRef]
    already_approved: list[RecordRef]
    would_refuse: list[dict[str, Any]]
    unapprovable: list[dict[str, Any]]
    skipped_superseded: list[dict[str, str]]
    would_deprecate: list[RecordRef]
    skipped_in_use: list[dict[str, str]]
    kept: list[dict[str, str]]
    left: list[dict[str, str]]
    blocking: list[dict[str, Any]]
    refusal_code: str | None
    sample: ApprovalSample
    refs: Mapping[_Key, str]

    def entries(self, targets: Iterable[RecordRef]) -> list[dict[str, str]]:
        """``{record_type[, record_ref]}`` of each target, in order; public refs only."""
        out: list[dict[str, str]] = []
        for target in targets:
            entry = {"record_type": target.record_type.value}
            ref = self.refs.get((target.record_type, target.record_id))
            if ref is not None:
                entry["record_ref"] = ref
            out.append(entry)
        return out


def submission_self_approval_refused(submission: Submission, actor: AppUser) -> bool:
    """Whether ``actor`` uploaded ``submission``, so cannot approve it."""
    return submission.created_by == actor.id


def require_approvable_state(submission: Submission) -> None:
    """Raise the 400 an approval answers with when the submission is not in a state it can be approved from."""
    if submission.status not in _APPROVABLE_FROM:
        raise DomainError(
            "Submission is not in an approvable state "
            f"(current status: {submission.status.value})"
        )


class _ApprovalInputs(NamedTuple):
    """What a plan and its approval read from the submission before judging it."""

    targets: list[RecordRef]
    superseded: Submission | None
    deprecable: list[RecordRef]
    skipped_in_use: list[dict[str, str]]
    sources: dict[_Key, set[tuple[SubmissionRecordType, int, str]]]


def _approval_inputs(session: Session, submission: Submission) -> _ApprovalInputs:
    """The targets, the superseded submission, its movable records, the in-use ones left and the required sources."""
    targets = list(dict.fromkeys(_record_links_as_targets(submission)))
    deprecable: list[RecordRef] = []
    skipped_in_use: list[dict[str, str]] = []
    old: Submission | None = None
    if submission.supersedes_submission_id is not None:
        old = _require_submission(session, submission.supersedes_submission_id)
        deprecable, skipped_in_use = _split_in_use(session, old)
    product_keys = [
        (t.record_type, t.record_id) for t in targets if t.record_type in PRODUCT_RECORD_TYPES
    ]
    return _ApprovalInputs(targets, old, deprecable, skipped_in_use, required_sources(session, product_keys))


def plan_submission_approval(
    session: Session,
    submission: Submission,
    *,
    actor: AppUser | None = None,
    stamp_basis: bool = False,
    inputs: _ApprovalInputs | None = None,
) -> SubmissionApprovalPlan:
    """Classify every record an approval of ``submission`` touches, and what it would refuse with.

    Without ``stamp_basis`` this reads and nothing more: no lock is taken, no review row or event is written
    and no stored basis is replaced; the evidence of each product record is derived and judged as it stands.
    With it, the stored basis of each product record is derived again and stamped first, as the approval does.
    The plan does not judge the submission's status. It judges ``actor`` as the approval does: a record ``actor``
    deposited, or one that rests on a rejected identity record, is listed in ``blocking`` with its ``refusal_code``
    and left out of ``would_approve``, as the single-record review refuses it; the submission ``actor`` uploaded has
    ``refusal_code`` ``submission_self_approval``. Without ``actor`` neither self-approval is judged. ``inputs`` is
    the :func:`_approval_inputs` result the caller has already read and locked; it is read again when not given.
    """
    read = inputs if inputs is not None else _approval_inputs(session, submission)
    targets, old, deprecable, skipped_in_use, found = read
    # A member that a correction has already replaced stays deprecated: the single-record path refuses to
    # approve it again, and refusing the whole submission would leave it pending forever (the edge cannot be undone).
    approvable, skipped = split_superseded_targets(session, targets)
    linked = approvable
    evidence: dict[_Key, Evidence] = {}
    approvable, unapprovable = split_unapprovable_targets(
        session, approvable, recheck=stamp_basis, evidence_out=evidence
    )
    basis_approvable = approvable
    approvable, source_refused = split_sources_unapproved_targets(
        session, approvable, sources=found, evidence=evidence
    )
    unapprovable = _in_link_order(linked, basis_approvable, approvable, unapprovable, source_refused)
    self_refused = actor is not None and submission_self_approval_refused(submission, actor)
    # Judged on the set the approval hands to the bulk approval, so a record it leaves out is not asked.
    blocks = approval_blocks(session, approvable, actor=None if self_refused else actor)
    blocking = list(blocks.values())
    sample = approval_sample(session, submission)

    keys = [(t.record_type, t.record_id) for t in approvable]
    held = approved_among(session, keys)
    depth, _blocked = dependency_depth(session, keys, found)
    # The submission's own records replace the earlier ones as they will once it is approved.
    order = approval_order(keys, depth, review_chains(session, keys, through_submissions=[submission.id]))
    # A blocked record is named under ``blocking``, not as one the approval would approve.
    ordered = [approvable[index] for index in order if keys[index] not in blocks]
    would_approve = [t for t in ordered if (t.record_type, t.record_id) not in held]
    already_approved = [t for t in approvable if (t.record_type, t.record_id) in held]

    kept_standing: list[_Key] = []
    calculations_left: list[dict[str, str]] = []
    if old is not None:
        kept, kept_standing = _kept_by_skipped_replacements(
            session, submission, linked, approvable, unapprovable, deprecable, skipped_superseded=bool(skipped)
        )
        # An approved record of this submission, newly or already, rests on its sources, so the superseded records
        # among them stay as they are.
        resting = required_source_closure(
            session, [(t.record_type, t.record_id) for t in (*would_approve, *already_approved)]
        )
        stays = resting & {(t.record_type, t.record_id) for t in deprecable}
        kept_standing = sorted({*kept_standing, *approved_among(session, stays)}, key=lambda key: (key[0].value, key[1]))
        deprecable = _without_kept(session, deprecable, kept | stays)
        deprecable, calculations_left = _split_calculations_that_stay(session, deprecable)
        blocking += _blocking_records(session, deprecable, RecordReviewStatus.deprecated)

    skipped_unapprovable = [
        {"superseded_record_refs": [], **entry, "reason": _skipped_reason(entry)} for entry in unapprovable
    ]
    kept_refs = resolve_record_public_refs(session, kept_standing)
    superseded_kept = [
        {"record_type": key[0].value, **({"record_ref": kept_refs[key]} if key in kept_refs else {})}
        for key in kept_standing
    ]
    refusal_code = None
    if self_refused:
        refusal_code = "submission_self_approval"
    elif blocking:
        refusal_code = "submission_approval_blocked"
    elif unapprovable and not approvable:
        refusal_code = "submission_has_no_approvable_record"
    elif sample.unchecked:
        refusal_code = "submission_review_incomplete"
    named = [*would_approve, *already_approved, *deprecable]
    return SubmissionApprovalPlan(
        submission_ref=submission.public_ref,
        approve_targets=ordered,
        would_approve=would_approve,
        already_approved=already_approved,
        would_refuse=skipped_unapprovable,
        unapprovable=unapprovable,
        skipped_superseded=skipped,
        would_deprecate=deprecable,
        skipped_in_use=skipped_in_use,
        kept=superseded_kept,
        left=calculations_left,
        blocking=blocking,
        refusal_code=refusal_code,
        sample=sample,
        refs=resolve_record_public_refs(session, [(t.record_type, t.record_id) for t in named]),
    )


def approve_submission(
    session: Session,
    *,
    submission_id: int,
    actor: AppUser,
    summary: str | None = None,
    skipped_out: list[dict[str, str]] | None = None,
    approved_out: list[RecordRef] | None = None,
    kept_out: list[dict[str, str]] | None = None,
    left_out: list[dict[str, str]] | None = None,
) -> Submission:
    """Approve a submission and flip its linked records' review state.

    On approval, every ``submission_record_link`` target is moved to
    ``RecordReviewStatus.approved``. If the submission supersedes a
    prior one, the prior submission's linked records are *also* moved to
    ``RecordReviewStatus.deprecated`` here — superseding by itself does
    not deprecate (so a rejected correction never silently demotes the
    record it was meant to replace); approval of the replacement is
    when retirement takes effect. An identity record of the prior submission
    that something outside it uses is not deprecated; it is listed in the
    event's ``details_json.skipped_in_use_records``.

    A record of the prior submission (or of one before it) is replaced only by
    an approved record of the same type and subject. While its replacement is
    left out as unbacked, it and the calculations its basis reads keep their
    review status, and the replacement's skipped entry names the approved
    records left in place in ``superseded_record_refs``. Approving the
    replacement later deprecates them, and the calculations their basis reads
    with them.

    A record of the prior submission that no record of this one replaces (no
    record of its type and subject) is deprecated only when the approval
    skipped no product record. Otherwise it stays approved and is listed in
    ``kept_out`` and in the event's ``details_json.superseded_records_kept``
    as ``{record_type, record_ref}``; a curator deprecates it by hand once the
    replacement is complete.

    A record of the prior submission that a record this call approves requires as a source, directly or through
    the sources of those sources, stays as it is too, even when a record of this submission replaces it, and is
    listed in ``kept_out`` when approved, so the approval commits. A record that an earlier submission of the
    chain linked is kept the same way, though the plan does not name it.

    A calculation of the prior submission whose review status cannot move to
    ``deprecated`` (it is under review) is left as it is, as the later approval
    of a replacement leaves it; it is listed in ``left_out`` and in the event's
    ``details_json.calculations_left_in_place`` as ``{record_type, record_ref,
    review_status}``.

    A linked record that a correction has already replaced (it has an outgoing
    supersession edge) is left as it is rather than re-approved, and is listed
    by public ref in the ``curator_approved`` event's ``details_json``.

    A linked statmech, thermo, kinetics, transport or network solve record
    whose evidence basis is not approvable is left as it is too, as is one
    resting on a source (a calculation, statmech, transition-state entry or
    network solve) that is neither approved nor approved by this call; records
    are approved in dependency order, sources first. The submission
    still becomes ``approved``; each such record is listed, as ``{record_type,
    record_ref, evidence_basis, reason}`` (public refs only, and the
    ``required_sources`` for the second reason), in the event's
    ``details_json.skipped_unapprovable_records`` and in ``skipped_out``. When
    the submission links nothing that can be approved, the approval is
    refused. A linked record that is already approved counts as one that can
    be: a submission whose only such link is an approved identity record
    closes having approved nothing new. ``approved_out`` receives the records
    this call moved to ``approved``.

    :raises DomainError: If the actor lacks curator/admin role, if the
        actor is also the uploader (self-approval is disallowed), or if
        the submission is not in an approvable state.
    :raises RecordReviewConflict: ``submission_approval_blocked`` when a linked
        record cannot move to ``approved``, holds a rejected identity record or was
        deposited by the actor, or a record of the superseded
        submission cannot move to ``deprecated``;
        ``submission_has_no_approvable_record`` when no linked product record
        has an approvable evidence basis; ``submission_review_incomplete``
        while a record the approval requires checked is unchecked (every record
        below 20, otherwise every flagged record and a fixed sample of the
        rest). Nothing is written.

    A successful approval stores the rule and the records it required in
    ``submission_approval_sample``. It carries out exactly the plan
    :func:`plan_submission_approval` gives under its locks. Its ``curator_approved`` event names the scope, the
    records approved and the records refused with their reasons, and every ``created`` and ``status_change``
    review event the approval writes points at it by ``submission_audit_event_id``.
    """
    _require_curator(actor)
    submission = _require_submission(session, submission_id)

    if submission_self_approval_refused(submission, actor):
        raise SubmissionSelfApprovalForbidden(
            "submission_self_approval: You uploaded this submission, so you cannot "
            "approve it; another curator or admin must.",
            context=(
                {"submission_ref": submission.public_ref}
                if getattr(submission, "public_ref", None)
                else {}
            ),
        )

    require_approvable_state(submission)

    # The roots and review rows of every chain and of every record the approval will deprecate, locked together
    # before anything is judged: a second locking step later would take rows out of order.
    inputs = _approval_inputs(session, submission)
    targets, _old, deprecable, _in_use, found = inputs
    target_keys = [(t.record_type, t.record_id) for t in targets]
    lock_review_chains(
        session,
        target_keys,
        through_submissions=[submission.id],
        also=[
            *((t.record_type, t.record_id) for t in deprecable),
            *required_source_keys(session, [key for key in target_keys if key[0] in PRODUCT_RECORD_TYPES], found),
        ],
    )
    plan = plan_submission_approval(session, submission, actor=actor, stamp_basis=True, inputs=inputs)
    _refuse_blocked(submission, plan.blocking, _BLOCKED_MESSAGE)
    if plan.refusal_code == "submission_has_no_approvable_record":
        raise RecordReviewConflict(
            _NO_APPROVABLE_MESSAGE,
            context={"submission_ref": submission.public_ref, "blocking_records": plan.unapprovable},
        )
    refuse_incomplete(submission, plan.sample)
    if skipped_out is not None:
        skipped_out.extend(plan.would_refuse)
    if left_out is not None:
        left_out.extend(plan.left)
    if approved_out is not None:
        approved_out.extend(plan.would_approve)

    from_status = submission.status
    submission.status = SubmissionStatus.approved
    submission.approved_by = actor.id
    submission.approved_at = _now_naive_utc()
    session.flush()

    # The event comes first: every review event of the act names it.
    approval_event = append_audit_event(
        session,
        submission=submission,
        event_kind=SubmissionAuditEventKind.curator_approved,
        actor_user_id=actor.id,
        actor_kind=resolve_actor_kind(actor),
        from_status=from_status,
        to_status=SubmissionStatus.approved,
        summary=summary,
        details_json={
            "scope": {"kind": "submission", "submission_ref": submission.public_ref},
            "approved_records": plan.entries(plan.would_approve),
            "refused_records": [
                {key: entry[key] for key in ("record_type", "record_ref", "reason") if key in entry}
                for entry in plan.would_refuse
            ],
            **{
                key: value
                for key, value in (
                    ("skipped_superseded_records", plan.skipped_superseded),
                    ("skipped_in_use_records", plan.skipped_in_use),
                    ("skipped_unapprovable_records", plan.would_refuse),
                    ("superseded_records_kept", plan.kept),
                    ("calculations_left_in_place", plan.left),
                )
                if value
            },
        },
    )

    kept_by_chains: list[dict[str, str]] = []
    bulk_set_record_review_status(
        session,
        targets=plan.approve_targets,
        status=RecordReviewStatus.approved,
        actor=actor,
        submission_id=submission.id,
        submission_audit_event_id=approval_event.id,
        keep_order=True,
        kept_out=kept_by_chains,
    )
    listed = {(entry["record_type"], entry.get("record_ref")) for entry in plan.kept}
    kept = [
        *plan.kept,
        *(entry for entry in kept_by_chains if (entry["record_type"], entry.get("record_ref")) not in listed),
    ]
    if len(kept) > len(plan.kept):
        approval_event.details_json = {**approval_event.details_json, "superseded_records_kept": kept}
        session.flush()
    if kept_out is not None:
        kept_out.extend(kept)

    if plan.would_deprecate:
        bulk_set_record_review_status(
            session,
            targets=plan.would_deprecate,
            status=RecordReviewStatus.deprecated,
            actor=actor,
            submission_id=submission.id,
            note=(
                f"Deprecated by approval of superseding submission "
                f"#{submission.id}."
            ),
            submission_audit_event_id=approval_event.id,
        )

    record_sample(session, submission=submission, audit_event=approval_event, sample=plan.sample, approved_by=actor.id)
    return submission


def product_records_awaiting_approval(
    session: Session, submission_ids: Iterable[int]
) -> dict[int, list[dict[str, str]]]:
    """The product records each approved submission links that are not reviewed or under review.

    Those its approval left out, and any reopened since. Each is ``{record_type, record_ref,
    evidence_basis, review_status}`` (public refs only), in link order. A
    submission that is not approved, or has none, is absent.
    """
    ids = sorted(set(submission_ids))
    if not ids:
        return {}
    rows = session.execute(
        select(
            SubmissionRecordLink.submission_id,
            SubmissionRecordLink.record_type,
            SubmissionRecordLink.record_id,
            RecordReview.status,
            RecordReview.evidence_basis,
            RecordReview.evidence_gaps,
        )
        .join(Submission, Submission.id == SubmissionRecordLink.submission_id)
        .outerjoin(
            RecordReview,
            and_(
                RecordReview.record_type == SubmissionRecordLink.record_type,
                RecordReview.record_id == SubmissionRecordLink.record_id,
            ),
        )
        .where(
            SubmissionRecordLink.submission_id.in_(ids),
            Submission.status == SubmissionStatus.approved,
            SubmissionRecordLink.record_type.in_(PRODUCT_RECORD_TYPES),
            or_(
                RecordReview.id.is_(None),
                RecordReview.status.in_((RecordReviewStatus.not_reviewed, RecordReviewStatus.under_review)),
            ),
        )
        .order_by(SubmissionRecordLink.id)
    ).all()
    refs = resolve_record_public_refs(session, [(row.record_type, row.record_id) for row in rows])
    out: dict[int, list[dict[str, str]]] = {}
    for row in rows:
        entry = unapprovable_entry(
            row.record_type, refs.get((row.record_type, row.record_id)), row.evidence_basis, row.evidence_gaps or ()
        )
        entry["review_status"] = (row.status or RecordReviewStatus.not_reviewed).value
        out.setdefault(row.submission_id, []).append(entry)
    return out


def record_link_review_states(
    session: Session, links: Iterable[SubmissionRecordLink]
) -> dict[tuple[SubmissionRecordType, int], tuple[RecordReviewStatus, EvidenceBasis | None, list[str]]]:
    """``(review status, evidence basis, evidence gaps)`` of each linked record that has a review row."""
    by_type: dict[SubmissionRecordType, set[int]] = {}
    for link in links:
        by_type.setdefault(link.record_type, set()).add(link.record_id)
    out: dict[tuple[SubmissionRecordType, int], tuple[RecordReviewStatus, EvidenceBasis | None, list[str]]] = {}
    for record_type, record_ids in by_type.items():
        for row in session.execute(
            select(
                RecordReview.record_id, RecordReview.status, RecordReview.evidence_basis, RecordReview.evidence_gaps
            ).where(
                RecordReview.record_type == record_type, RecordReview.record_id.in_(sorted(record_ids))
            )
        ):
            out[(record_type, row.record_id)] = (row.status, row.evidence_basis, list(row.evidence_gaps or ()))
    return out


def reject_submission(
    session: Session,
    *,
    submission_id: int,
    actor: AppUser,
    reason: str,
    correction_due_at: datetime | None = None,
    summary: str | None = None,
    skipped_out: list[dict[str, str]] | None = None,
) -> Submission:
    """Reject a submission. ``reason`` is required and recorded on the row.

    The linked records move to ``rejected``, except an identity record that
    something outside the submission uses: that one is left as it is and listed,
    as ``{record_type, record_ref, reason}`` (public refs only), in the
    ``curator_rejected`` event's ``details_json`` and in ``skipped_out``.

    If ``correction_due_at`` is supplied, a ``correction_window_opened``
    event is appended alongside the rejection so the uploader's correction
    deadline is part of the audit trail.

    :raises RecordReviewConflict: ``submission_rejection_blocked`` when a record
        to reject is in a status that cannot move to ``rejected``. Nothing is
        written.
    """
    _require_curator(actor)
    if not reason or not reason.strip():
        raise DomainError("Rejection reason is required")

    submission = _require_submission(session, submission_id)

    if submission.created_by == actor.id:
        raise DomainError("Uploader cannot reject their own submission")

    if submission.status in {SubmissionStatus.rejected, SubmissionStatus.superseded}:
        raise DomainError(
            "Submission is already in a terminal state "
            f"(current status: {submission.status.value})"
        )

    rejectable, skipped = _split_in_use(session, submission)
    _refuse_blocked(
        submission,
        _blocking_records(session, rejectable, RecordReviewStatus.rejected),
        "submission_rejection_blocked: rejecting this submission would move records "
        "whose review status does not allow it; move each blocking record to "
        "under_review first, then reject the submission.",
    )
    if skipped_out is not None:
        skipped_out.extend(skipped)

    from_status = submission.status
    submission.status = SubmissionStatus.rejected
    submission.rejected_by = actor.id
    submission.rejected_at = _now_naive_utc()
    submission.rejection_reason = reason.strip()
    submission.correction_due_at = correction_due_at
    session.flush()

    bulk_set_record_review_status(
        session,
        targets=rejectable,
        status=RecordReviewStatus.rejected,
        actor=actor,
        submission_id=submission.id,
        note=reason.strip(),
    )

    append_audit_event(
        session,
        submission=submission,
        event_kind=SubmissionAuditEventKind.curator_rejected,
        actor_user_id=actor.id,
        actor_kind=resolve_actor_kind(actor),
        from_status=from_status,
        to_status=SubmissionStatus.rejected,
        reason=reason.strip(),
        summary=summary,
        details_json=({"skipped_in_use_records": skipped} if skipped else None),
    )
    if correction_due_at is not None:
        append_audit_event(
            session,
            submission=submission,
            event_kind=SubmissionAuditEventKind.correction_window_opened,
            actor_user_id=actor.id,
            actor_kind=resolve_actor_kind(actor),
            details_json={"correction_due_at": correction_due_at.isoformat()},
        )
    return submission


def supersede_submission(
    session: Session,
    *,
    old_submission_id: int,
    new_submission_id: int,
    actor: AppUser,
) -> Submission:
    """Mark ``old`` as superseded by ``new`` and log the link.

    ``actor`` must be allowed to act on *both* submissions: the creator of
    each, or a curator/admin (:func:`can_act_on_submission`). The check runs
    before any other state is read, so a refused caller learns nothing about
    the pair -- not whether it is linked, and not whether it is already
    superseded. ``actor`` is required: there is no system path that skips
    the check.

    Superseding preserves the prior submission intact (no hard-delete) and
    records a ``submission_superseded`` event on both the old submission
    (as the primary target) and the new submission (via
    ``correction_uploaded``) so either end of the lineage exposes the
    relationship in its audit stream.

    Record-review state is *not* changed by supersede alone — the prior
    submission's ``approved`` records keep their ``approved`` review
    status until the replacing submission is itself approved, at which
    point :func:`approve_submission` deprecates them. This avoids
    silently hiding good data when a correction is uploaded but later
    rejected.

    ``old.supersedes_submission_id`` is not touched; the replacing
    submission's ``supersedes_submission_id`` is (and should already be) set
    to ``old_submission_id`` — we verify that here rather than mutate it.

    :raises SubmissionSupersedeForbidden: ``actor`` is neither curator/admin
        nor the creator of both submissions.
    """
    old = _require_submission(session, old_submission_id)
    new = _require_submission(session, new_submission_id)

    if not (
        can_act_on_submission(old, actor) and can_act_on_submission(new, actor)
    ):
        # Row ids go to the log, never to the caller.
        logger.info(
            "supersede refused: actor=%s old=%s new=%s",
            actor.id,
            old.id,
            new.id,
        )
        raise SubmissionSupersedeForbidden(
            "submission_supersede_not_owner: only the account that created "
            "both submissions, or a curator or admin, may supersede one with "
            "the other."
        )

    if old_submission_id == new_submission_id:
        raise DomainError("A submission cannot supersede itself")

    if new.supersedes_submission_id != old_submission_id:
        raise DomainError(
            "Replacing submission must link back via supersedes_submission_id"
        )

    if old.status is SubmissionStatus.superseded:
        return old  # idempotent

    from_status = old.status
    old.status = SubmissionStatus.superseded
    session.flush()

    actor_user_id = actor.id
    actor_kind = resolve_actor_kind(actor)

    append_audit_event(
        session,
        submission=old,
        event_kind=SubmissionAuditEventKind.submission_superseded,
        actor_user_id=actor_user_id,
        actor_kind=actor_kind,
        from_status=from_status,
        to_status=SubmissionStatus.superseded,
        related_submission_id=new_submission_id,
    )
    append_audit_event(
        session,
        submission=new,
        event_kind=SubmissionAuditEventKind.correction_uploaded,
        actor_user_id=actor_user_id,
        actor_kind=actor_kind,
        related_submission_id=old_submission_id,
    )
    return old


# ---------------------------------------------------------------------------
# Record linkage
# ---------------------------------------------------------------------------


def link_record(
    session: Session,
    *,
    submission: Submission,
    record_type: SubmissionRecordType,
    record_id: int,
    role: str | None = None,
) -> SubmissionRecordLink:
    """Attach one scientific record to the submission for traceability.

    Idempotent: if the exact ``(submission, record_type, record_id, role)``
    tuple already exists, the existing row is returned.
    """
    existing = session.scalar(
        select(SubmissionRecordLink).where(
            SubmissionRecordLink.submission_id == submission.id,
            SubmissionRecordLink.record_type == record_type,
            SubmissionRecordLink.record_id == record_id,
            SubmissionRecordLink.role.is_(role) if role is None else SubmissionRecordLink.role == role,
        )
    )
    if existing is not None:
        return existing

    link = SubmissionRecordLink(
        submission_id=submission.id,
        record_type=record_type,
        record_id=record_id,
        role=role,
    )
    session.add(link)
    session.flush()
    return link


def link_records(
    session: Session,
    *,
    submission: Submission,
    records: Iterable[tuple[SubmissionRecordType, int, Optional[str]]],
) -> list[SubmissionRecordLink]:
    """Bulk helper that calls :func:`link_record` for each ``(type, id, role)``.

    Duplicates within ``records`` are collapsed by the per-row idempotency.
    """
    return [
        link_record(
            session,
            submission=submission,
            record_type=record_type,
            record_id=record_id,
            role=role,
        )
        for record_type, record_id, role in records
    ]


def list_record_links(
    session: Session, *, submission_id: int, offset: int = 0, limit: int = 50
) -> list[SubmissionRecordLink]:
    """Return all record links for a submission, oldest first."""
    _require_submission(session, submission_id)
    stmt = (
        select(SubmissionRecordLink)
        .where(SubmissionRecordLink.submission_id == submission_id)
        .order_by(SubmissionRecordLink.id.asc())
        .offset(offset)
        .limit(limit)
    )
    rows = session.scalars(stmt).all()
    return list(rows)


# ---------------------------------------------------------------------------
# Listing
# ---------------------------------------------------------------------------


def list_my_submissions(
    session: Session,
    *,
    user_id: int,
    statuses: Iterable[SubmissionStatus] | None = None,
    offset: int = 0,
    limit: int = 50,
) -> list[Submission]:
    """Return submissions created by ``user_id``, newest first."""
    stmt = select(Submission).where(Submission.created_by == user_id)
    if statuses is not None:
        stmt = stmt.where(Submission.status.in_(list(statuses)))
    stmt = stmt.order_by(Submission.created_at.desc(), Submission.id.desc())
    return list(session.scalars(stmt.offset(offset).limit(limit)).all())


def list_submissions_for_review(
    session: Session,
    *,
    statuses: Iterable[SubmissionStatus] | None = None,
    offset: int = 0,
    limit: int = 50,
) -> list[Submission]:
    """Return submissions awaiting curator review, oldest first.

    Default scope is ``pending`` / ``precheck_passed`` / ``auto_flagged`` —
    the three pre-approval states a curator acts on.
    """
    scoped = list(statuses) if statuses is not None else [
        SubmissionStatus.pending,
        SubmissionStatus.precheck_passed,
        SubmissionStatus.auto_flagged,
    ]
    stmt = (
        select(Submission)
        .where(Submission.status.in_(scoped))
        .order_by(Submission.created_at.asc(), Submission.id.asc())
    )
    return list(session.scalars(stmt.offset(offset).limit(limit)).all())
