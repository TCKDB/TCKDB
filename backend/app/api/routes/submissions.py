"""HTTP API for the submission moderation lifecycle.

These endpoints are the public interface to ``app/services/submission.py``.
They never create scientific records themselves — moderated contribution
ingestion still flows through ``/api/v1/bundles/submit``, which wraps the
underlying scientific workflows with submission/audit/link writes. This
module only exposes:

* read access (``GET /mine``, ``GET /for-review``, ``GET /{id}``,
  ``GET /{id}/audit-events``, ``GET /{id}/record-links``,
  ``GET /{id}/approval-plan``), and
* curator actions (``POST /{id}/approve``, ``POST /{id}/reject``,
  ``POST /{submission_ref}/supersede``).

The supersede action is the one producer-facing write here (any
authenticated caller, not only a curator), so it names both submissions
by public ref and never by row id. The caller must own both
submissions or be a curator/admin; the service enforces that.

Direct ``/uploads/*`` ingestion is intentionally NOT routed through this
module — trusted ingest stays free of moderation overhead.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy.orm import Session

from app.api.client_version import require_supported_tckdb_client
from app.api.deps import (
    get_current_user,
    get_db,
    get_write_db,
    require_curator_or_admin,
)
from app.api.routes._pagination import PaginatedResponse
from app.api.server_faults import ServerFaultRoute
from app.db.models.app_user import AppUser, AppUserRole
from app.db.models.common import MachineReviewSeverity, MachineReviewStatus, SubmissionStatus
from app.db.models.submission import Submission
from app.db.models.submission_rights import SubmissionRightsAttestation
from app.schemas.entities.submission import (
    SUBMISSION_REF_PATTERN,
    RightsAttestationActor,
    RightsAttestationCreate,
    RightsAttestationRead,
    SubmissionAIReviewFindingCounts,
    SubmissionAIReviewSummaryRead,
    SubmissionApprovalPlanRead,
    SubmissionApprovalSampleRead,
    SubmissionApprovalSampleRequiredRecordRead,
    SubmissionApproveRead,
    SubmissionApproveRequest,
    SubmissionAuditEventRead,
    SubmissionDetailRead,
    SubmissionMachineReviewLatestRunRead,
    SubmissionMachineReviewOpenJobRead,
    SubmissionMachineReviewOverviewRead,
    SubmissionMachineReviewStateRead,
    SubmissionRead,
    SubmissionRecordLinkRead,
    SubmissionRejectRead,
    SubmissionRejectRequest,
    SubmissionSummaryRead,
    SubmissionSupersedeRequest,
)
from app.services.machine_review.audit_adapter import event_is_machine_review, failure_text_withheld
from app.services.machine_review.submission_overview import (
    list_submission_machine_review_overview,
)
from app.services.record_containers import resolve_record_containers
from app.services.rights import (
    RightsAttestationError,
    RightsAttestationForbidden,
    list_attestations,
    record_attestation,
)
from app.services.submission import (
    SubmissionSupersedeForbidden,
    approve_submission,
    get_latest_llm_precheck_audit_event,
    get_submission,
    get_submission_by_ref,
    list_audit_events,
    list_my_submissions,
    list_record_links,
    list_submissions_for_review,
    plan_submission_approval,
    product_records_awaiting_approval,
    record_link_review_states,
    reject_submission,
    require_approvable_state,
    resolve_submission_ref,
    supersede_submission,
)
from app.services.submission_approval_sample import ApprovalSample, approval_sample, stored_sample

router = APIRouter(route_class=ServerFaultRoute)


_CURATION_ROLES = frozenset({AppUserRole.curator, AppUserRole.admin})
_AI_REVIEW_FINDING_SEVERITIES = ("info", "warning", "critical")


def _can_view(submission: Submission, user: AppUser) -> bool:
    return user.role in _CURATION_ROLES or submission.created_by == user.id


def _require_view_permission(submission: Submission, user: AppUser) -> None:
    if not _can_view(submission, user):
        raise HTTPException(
            status_code=403,
            detail="Not authorized to view this submission.",
        )


def _failure_text_withheld(event, viewer: AppUser) -> bool:
    """True for a machine-review event whose stored text the viewer must not read."""
    return event_is_machine_review(event) and failure_text_withheld(
        event.details_json.get("status") if isinstance(event.details_json, dict) else None, viewer
    )


def _audit_event_read(event, viewer: AppUser) -> SubmissionAuditEventRead:
    """The event as read by ``viewer``, built from a copy; the stored row is never edited."""
    read = SubmissionAuditEventRead.model_validate(event)
    if _failure_text_withheld(event, viewer):
        read.summary = None
        read.details_json = {**(read.details_json or {}), "summary": None}
    return read


def _ai_review_summary_from_event(event, viewer: AppUser) -> SubmissionAIReviewSummaryRead:
    details = event.details_json if isinstance(event.details_json, dict) else {}
    findings = details.get("findings")
    if not isinstance(findings, list):
        findings = []

    counts = dict.fromkeys(_AI_REVIEW_FINDING_SEVERITIES, 0)
    for finding in findings:
        if not isinstance(finding, dict):
            continue
        severity = finding.get("severity")
        if severity in counts:
            counts[severity] += 1

    withheld = _failure_text_withheld(event, viewer)
    return SubmissionAIReviewSummaryRead(
        # The current event carries the reviewer's verdict as ``status``;
        # ``label`` is the wire name the card uses for it.
        label=details.get("status") if isinstance(details.get("status"), str) else None,
        summary=(
            None
            if withheld
            else details.get("summary")
            if isinstance(details.get("summary"), str)
            else event.summary
        ),
        model=details.get("model") if isinstance(details.get("model"), str) else None,
        retrieval_source_count=(
            len(details["retrieval_sources"])
            if isinstance(details.get("retrieval_sources"), list)
            else None
        ),
        created_at=event.created_at,
        finding_counts=SubmissionAIReviewFindingCounts(**counts),
    )


# ---------------------------------------------------------------------------
# Listing
# ---------------------------------------------------------------------------


def _reads(session: Session, rows: list[Submission]) -> list[SubmissionSummaryRead]:
    """Read models of ``rows``, each with its count of product records awaiting approval."""
    left_out = product_records_awaiting_approval(session, [row.id for row in rows])
    return [
        SubmissionSummaryRead(
            **SubmissionRead.model_validate(row).model_dump(),
            records_awaiting_approval_count=len(left_out.get(row.id, [])),
        )
        for row in rows
    ]


@router.get("/mine", response_model=list[SubmissionSummaryRead])
def list_mine(
    statuses: list[SubmissionStatus] | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_db),
    current_user: AppUser = Depends(get_current_user),
) -> list[SubmissionSummaryRead]:
    """List submissions created by the calling user, newest first."""
    rows = list_my_submissions(
        session, user_id=current_user.id, statuses=statuses, offset=offset, limit=limit
    )
    return _reads(session, rows)


@router.get("/for-review", response_model=list[SubmissionSummaryRead])
def list_for_review(
    statuses: list[SubmissionStatus] | None = Query(default=None),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_db),
    _curator: AppUser = Depends(require_curator_or_admin),
) -> list[SubmissionSummaryRead]:
    """List submissions awaiting curator review (curator/admin only)."""
    rows = list_submissions_for_review(session, statuses=statuses, offset=offset, limit=limit)
    return _reads(session, rows)


@router.get(
    "/machine-review-overview",
    response_model=PaginatedResponse[SubmissionMachineReviewOverviewRead],
)
def machine_review_overview(
    statuses: list[SubmissionStatus] | None = Query(default=None),
    reviewed: bool | None = None,
    has_open_tasks: bool | None = None,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_db),
    _curator: AppUser = Depends(require_curator_or_admin),
) -> PaginatedResponse[SubmissionMachineReviewOverviewRead]:
    """Submissions with their machine-review state (curator/admin only).

    Newest submitted first, ``total`` exact under the filters. ``statuses``
    defaults to every status, unlike ``/for-review`` (a bare list, no total,
    pre-approval statuses only). ``reviewed`` keeps submissions that do (or do
    not) have a stored machine-review run and ``has_open_tasks`` those that do
    (or do not) have an open curator task. Declared before
    ``/{submission_id}`` so the path is not read as an id. Read-only.
    """
    rows, total = list_submission_machine_review_overview(
        session,
        statuses=statuses,
        reviewed=reviewed,
        has_open_tasks=has_open_tasks,
        offset=offset,
        limit=limit,
    )
    return PaginatedResponse(
        items=[
            SubmissionMachineReviewOverviewRead(
                id=r.submission.id,
                public_ref=r.submission.public_ref,
                status=r.submission.status,
                submission_kind=r.submission.submission_kind,
                title=r.submission.title,
                created_by=r.submission.created_by,
                created_by_username=r.created_by_username,
                submitted_at=r.submission.submitted_at,
                machine_review=SubmissionMachineReviewStateRead(
                    run_count=r.run_count,
                    latest_run=(
                        None
                        if r.latest_run is None
                        else SubmissionMachineReviewLatestRunRead(
                            audit_event_id=r.latest_run.audit_event_id,
                            reviewed_at=r.latest_run.reviewed_at,
                            parsed=r.latest_run.parsed,
                            status=(
                                None
                                if r.latest_run.status is None
                                else MachineReviewStatus(r.latest_run.status.value)
                            ),
                            highest_severity=(
                                None
                                if r.latest_run.highest_severity is None
                                else MachineReviewSeverity(r.latest_run.highest_severity.value)
                            ),
                            findings_count=r.latest_run.findings_count,
                            model=r.latest_run.model,
                            provider=r.latest_run.provider,
                        )
                    ),
                    open_job=(
                        None
                        if r.open_job is None
                        else SubmissionMachineReviewOpenJobRead(
                            id=r.open_job.id,
                            status=r.open_job.status,
                            step_count=r.open_job.step_count,
                            cancel_requested=r.open_job.cancel_requested,
                            created_at=r.open_job.created_at,
                            started_at=r.open_job.started_at,
                        )
                    ),
                    open_task_count=r.open_task_count,
                    task_count=r.task_count,
                ),
            )
            for r in rows
        ],
        total=total,
        skip=offset,
        limit=limit,
    )


# ---------------------------------------------------------------------------
# Read one
# ---------------------------------------------------------------------------


@router.get("/{submission_id}", response_model=SubmissionDetailRead)
def read_submission(
    submission_id: int,
    session: Session = Depends(get_db),
    current_user: AppUser = Depends(get_current_user),
) -> SubmissionDetailRead:
    """Read a single submission. Visible to its creator and curators/admins."""
    submission = get_submission(session, submission_id)
    _require_view_permission(submission, current_user)
    left_out = product_records_awaiting_approval(session, [submission.id]).get(submission.id, [])
    read = SubmissionRead.model_validate(submission)
    return SubmissionDetailRead(
        **read.model_dump(),
        records_awaiting_approval_count=len(left_out),
        records_awaiting_approval=left_out,
    )


@router.get(
    "/{submission_id}/audit-events",
    response_model=list[SubmissionAuditEventRead],
)
def read_audit_events(
    submission_id: int,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_db),
    current_user: AppUser = Depends(get_current_user),
) -> list[SubmissionAuditEventRead]:
    """Return the append-only audit trail for a submission, oldest first."""
    submission = get_submission(session, submission_id)
    _require_view_permission(submission, current_user)
    events = list_audit_events(session, submission_id=submission_id, offset=offset, limit=limit)
    return [_audit_event_read(e, current_user) for e in events]


@router.get(
    "/{submission_id}/ai-review-summary",
    response_model=SubmissionAIReviewSummaryRead | None,
)
def read_ai_review_summary(
    submission_id: int,
    session: Session = Depends(get_db),
    current_user: AppUser = Depends(get_current_user),
) -> SubmissionAIReviewSummaryRead | None:
    """Return the latest compact advisory AI review card for a submission."""
    submission = get_submission(session, submission_id)
    _require_view_permission(submission, current_user)
    event = get_latest_llm_precheck_audit_event(
        session, submission_id=submission_id
    )
    if event is None:
        return None
    return _ai_review_summary_from_event(event, current_user)


@router.get(
    "/{submission_id}/record-links",
    response_model=list[SubmissionRecordLinkRead],
)
def read_record_links(
    submission_id: int,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_db),
    current_user: AppUser = Depends(get_current_user),
) -> list[SubmissionRecordLinkRead]:
    """Return scientific record links produced by this submission."""
    submission = get_submission(session, submission_id)
    _require_view_permission(submission, current_user)
    links = list_record_links(session, submission_id=submission_id, offset=offset, limit=limit)
    states = record_link_review_states(session, links)
    out: list[SubmissionRecordLinkRead] = []
    for link in links:
        status, basis, gaps = states.get((link.record_type, link.record_id), (None, None, []))
        read = SubmissionRecordLinkRead.model_validate(link)
        out.append(read.model_copy(update={"review_status": status, "evidence_basis": basis, "evidence_gaps": gaps}))
    return out


def _approval_sample_read(session: Session, sample: ApprovalSample) -> SubmissionApprovalSampleRead:
    containers = resolve_record_containers(
        session, [(record.record_type, record.record_id) for record in sample.required]
    )
    return SubmissionApprovalSampleRead(
        submission_ref=sample.submission_ref,
        recorded=sample.recorded,
        rule=sample.rule,
        reviewable_count=sample.reviewable_count,
        flagged_count=sample.flagged_count,
        unflagged_count=sample.unflagged_count,
        sample_size=sample.sample_size,
        full_review_below=sample.full_review_below,
        sample_floor=sample.sample_floor,
        seed_basis=sample.seed_basis,
        order_rule=sample.order_rule,
        required_count=len(sample.required),
        unchecked_count=len(sample.unchecked),
        required_records=[
            SubmissionApprovalSampleRequiredRecordRead(
                record_type=record.record_type,
                record_id=record.record_id,
                record_ref=record.record_ref,
                container_type=container.container_type if container else None,
                container_ref=container.container_ref if container else None,
                reason=record.reason,
                checked=record.checked,
                checked_by=record.checked_by,
                checked_at=record.checked_at,
            )
            for record in sample.required
            for container in [containers.get((record.record_type, record.record_id))]
        ],
    )


@router.get(
    "/{submission_id}/approval-sample",
    response_model=SubmissionApprovalSampleRead,
)
def read_approval_sample(
    submission_id: int,
    session: Session = Depends(get_db),
    _actor: AppUser = Depends(require_curator_or_admin),
) -> SubmissionApprovalSampleRead:
    """Curator/admin: the records approving this submission requires checked, why, and which are checked.

    While no sample is stored (not yet approved, or approved before samples were stored) the records are judged as
    they stand now and ``recorded`` is false; once an approval has stored one, the stored sample is returned.
    """
    submission = get_submission(session, submission_id)
    return _approval_sample_read(session, stored_sample(session, submission) or approval_sample(session, submission))


@router.get(
    "/{submission_id}/approval-plan",
    response_model=SubmissionApprovalPlanRead,
)
def read_approval_plan(
    submission_id: int,
    session: Session = Depends(get_db),
    actor: AppUser = Depends(require_curator_or_admin),
) -> SubmissionApprovalPlanRead:
    """Curator/admin: what approving this submission would do now. Writes nothing and takes no lock.

    Records are named by public ref. The plan is the one ``POST /{submission_id}/approve`` carries out, judged on the
    records as they stand: a stored evidence basis that is out of date is derived again and not replaced, and the
    refusal ``approved_record_basis_lost`` is not predicted. Records an approved record replaces through a
    supersession edge are deprecated by the approval but are not listed in ``would_deprecate``. A submission that
    is not in a state it can be approved from is refused as the approval refuses it.

    The plan is judged for the requesting curator. A record that holds a rejected identity record
    (``identity_record_rejected``) or that this curator deposited (``record_self_approval``) is listed only in
    ``blocking_records``, with its ``refusal_code``, as ``PATCH /record-reviews/{record_type}/{record_id}`` refuses it.
    A submission this curator uploaded reads ``refusal_code`` ``submission_self_approval``, as the approval refuses it.
    """
    submission = get_submission(session, submission_id)
    require_approvable_state(submission)
    plan = plan_submission_approval(session, submission, actor=actor)
    return SubmissionApprovalPlanRead(
        submission_ref=plan.submission_ref,
        refusal_code=plan.refusal_code,
        would_approve=plan.entries(plan.would_approve),
        already_approved=plan.entries(plan.already_approved),
        would_refuse=plan.would_refuse,
        skipped_superseded_records=plan.skipped_superseded,
        would_deprecate=plan.entries(plan.would_deprecate),
        skipped_in_use_records=plan.skipped_in_use,
        superseded_records_kept=plan.kept,
        calculations_left_in_place=plan.left,
        blocking_records=plan.blocking,
    )


# ---------------------------------------------------------------------------
# Curator actions
# ---------------------------------------------------------------------------


@router.post(
    "/{submission_id}/approve",
    response_model=SubmissionApproveRead,
    dependencies=[Depends(require_supported_tckdb_client)],
)
def approve(
    submission_id: int,
    body: SubmissionApproveRequest | None = None,
    session: Session = Depends(get_write_db, scope="function"),
    actor: AppUser = Depends(require_curator_or_admin),
) -> SubmissionApproveRead:
    """Approve a submission. Curator/admin only; uploader cannot self-approve.

    When a linked record cannot move to ``approved``, holds a rejected identity
    record (``identity_record_rejected``) or was deposited by the approving
    curator (``record_self_approval``), or a record of the submission this one
    supersedes cannot move to ``deprecated``, the approval is refused: 409
    ``submission_approval_blocked``, with every blocking record in ``context``
    and each of the last two carrying its ``refusal_code``. Nothing is written.

    A linked statmech, thermo, kinetics, transport or network solve record that
    is not backed by calculations with output files for every required role is
    not approved; it is left as it is and listed in ``skipped_records``, and
    every other linked record is approved. Records are approved in dependency
    order, sources first: a record is left as it is, and listed in
    ``skipped_records`` with its ``required_sources``, when a calculation,
    statmech, transition-state entry or network solve it rests on is neither
    approved nor approved by this call. When nothing the submission links
    can be approved, the approval is refused: 409
    ``submission_has_no_approvable_record``.

    While a record the approval requires checked is unchecked (every record
    below 20, otherwise every flagged record and a fixed sample of the rest),
    the approval is refused: 409 ``submission_review_incomplete``, naming the
    unchecked records. ``GET /{submission_id}/approval-sample`` lists them.

    ``approved_record_count`` is the number of records this call moved to
    ``approved``. A submission whose approvable records were all approved
    already closes with 0: nothing new was approved.

    A submission that supersedes another deprecates a record of the earlier
    one that no record of this one replaces only when the approval skipped no
    product record. Otherwise that record stays approved and is listed in
    ``superseded_records_kept``; a curator deprecates it by hand once the
    replacement is complete. A calculation of the earlier submission that is
    under review is left as it is and listed in ``calculations_left_in_place``.
    """
    summary = body.summary if body is not None else None
    skipped: list[dict[str, str]] = []
    approved: list = []
    kept: list[dict[str, str]] = []
    left: list[dict[str, str]] = []
    submission = approve_submission(
        session,
        submission_id=submission_id,
        actor=actor,
        summary=summary,
        skipped_out=skipped,
        approved_out=approved,
        kept_out=kept,
        left_out=left,
    )
    read = SubmissionRead.model_validate(submission)
    return SubmissionApproveRead(
        **read.model_dump(),
        approved_record_count=len(approved),
        skipped_record_count=len(skipped),
        skipped_records=skipped,
        superseded_records_kept=kept,
        calculations_left_in_place=left,
    )


@router.post(
    "/{submission_id}/reject",
    response_model=SubmissionRejectRead,
    dependencies=[Depends(require_supported_tckdb_client)],
)
def reject(
    submission_id: int,
    body: SubmissionRejectRequest,
    session: Session = Depends(get_write_db, scope="function"),
    actor: AppUser = Depends(require_curator_or_admin),
) -> SubmissionRejectRead:
    """Reject a submission with a required reason. Curator/admin only.

    The linked records move to ``rejected``. An identity record (species entry,
    reaction entry, conformer group, ...) that something outside the submission
    uses is left as it is and listed in ``skipped_records``. When a record to
    reject is ``approved`` or ``deprecated`` the rejection is refused: 409
    ``submission_rejection_blocked``, with the blocking records in ``context``.
    """
    skipped: list[dict[str, str]] = []
    submission = reject_submission(
        session,
        submission_id=submission_id,
        actor=actor,
        reason=body.reason,
        summary=body.summary,
        correction_due_at=body.correction_due_at,
        skipped_out=skipped,
    )
    read = SubmissionRead.model_validate(submission)
    return SubmissionRejectRead(**read.model_dump(), skipped_records=skipped)


@router.post(
    "/{submission_ref}/supersede",
    response_model=SubmissionRead,
    dependencies=[Depends(require_supported_tckdb_client)],
)
def supersede(
    body: SubmissionSupersedeRequest,
    submission_ref: str = Path(
        pattern=SUBMISSION_REF_PATTERN,
        max_length=40,
        description="Public ref (``sub_...``) of the submission being superseded.",
    ),
    session: Session = Depends(get_write_db, scope="function"),
    actor: AppUser = Depends(get_current_user),
) -> SubmissionRead:
    """Mark a submission as superseded by another.

    Both submissions are named by public ref: the old one in the path, the
    replacing one in the body. A row id is refused by the ref pattern (422)
    in either place. The replacing submission must already declare the old
    one as the submission it supersedes -- supersession asserts the link, it
    does not create it. Returns the newly-superseded *old* submission.

    The caller must have created both submissions, or hold the curator or
    admin role -- the rule every read on this router applies, here applied
    to each of the two. Otherwise 403 ``submission_supersede_not_owner``.
    An unknown ref is 404 whoever asks.
    """
    old = get_submission_by_ref(session, submission_ref)
    new = get_submission_by_ref(session, body.new_submission_ref)
    try:
        old = supersede_submission(
            session,
            old_submission_id=old.id,
            new_submission_id=new.id,
            actor=actor,
        )
    except SubmissionSupersedeForbidden as exc:
        # The service decides who may supersede; the route only translates.
        # 403, as for every other submission on this router the caller has
        # no business with (``_require_view_permission``).
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return SubmissionRead.model_validate(old)


# ---------------------------------------------------------------------------
# Rights attestations
# ---------------------------------------------------------------------------


def _attestation_records(
    rows: list[SubmissionRightsAttestation], submission: Submission
) -> list[RightsAttestationRead]:
    """Render the chain with refs only: no user id, no row id."""
    by_id = {row.id: row for row in rows}
    replaced_by = {
        row.supersedes_attestation_id: row
        for row in rows
        if row.supersedes_attestation_id is not None
    }
    out: list[RightsAttestationRead] = []
    for row in rows:
        superseded = by_id.get(row.supersedes_attestation_id or -1)
        replacement = replaced_by.get(row.id)
        attester = row.attester
        out.append(
            RightsAttestationRead(
                attestation_ref=row.public_ref,
                submission_ref=submission.public_ref,
                license=row.license_id,
                basis=row.basis,
                actor_kind=row.actor_kind,
                attested_by=RightsAttestationActor(
                    username=attester.username,
                    full_name=attester.full_name,
                    orcid=attester.orcid,
                    affiliation=attester.affiliation,
                ),
                attested_at=row.attested_at,
                source_terms=row.source_terms,
                note=row.note,
                supersedes_attestation_ref=(
                    superseded.public_ref if superseded is not None else None
                ),
                superseded_by_attestation_ref=(
                    replacement.public_ref if replacement is not None else None
                ),
                stands=replacement is None,
            )
        )
    return out


@router.get(
    "/{submission_id}/rights-attestations",
    response_model=list[RightsAttestationRead],
)
def read_rights_attestations(
    submission_id: int,
    session: Session = Depends(get_db),
    current_user: AppUser = Depends(get_current_user),
) -> list[RightsAttestationRead]:
    """Every rights attestation ever recorded for a submission, oldest first.

    Visible to the submission's creator and to curators/admins, like the rest
    of the submission. Superseded rows stay listed with ``stands: false``.
    """
    submission = get_submission(session, submission_id)
    _require_view_permission(submission, current_user)
    rows = list_attestations(session, submission_id=submission.id)
    return _attestation_records(rows, submission)


@router.post(
    "/{submission_ref}/rights-attestations",
    response_model=RightsAttestationRead,
    status_code=201,
    dependencies=[Depends(require_supported_tckdb_client)],
)
def create_rights_attestation(
    submission_ref: Annotated[
        str,
        Path(
            description=(
                "The submission, by its ``sub_`` ref (every upload, job and "
                "bundle response returns it as ``submission_ref``). A row id "
                "is refused: 422 ``invalid_handle``."
            ),
        ),
    ],
    body: RightsAttestationCreate,
    session: Session = Depends(get_write_db, scope="function"),
    current_user: AppUser = Depends(get_current_user),
) -> RightsAttestationRead:
    """Record who agrees to license this submission, and on what basis.

    A ``depositor_agreement`` is the depositor's own statement and is accepted
    only from the submission's creator; ``operator_own_data``,
    ``historical_review`` and ``source_terms`` record a curator's judgement
    and need the curator or admin role. Appending never edits: a new row
    supersedes the one that stood before.

    :raises HTTPException: 403 when the caller may not make this attestation;
        422 for a body the caller can correct (blank license, missing
        ``source_terms``).
    """
    submission = resolve_submission_ref(session, submission_ref)
    if not _can_view(submission, current_user):
        # Same answer as every other route on this router for a submission
        # the caller has no business with: not "who may attest", just "no".
        raise HTTPException(
            status_code=403, detail="Not authorized to view this submission."
        )
    try:
        row = record_attestation(
            session,
            submission=submission,
            license_id=body.license,
            basis=body.basis,
            actor=current_user,
            note=body.note,
            source_terms=body.source_terms,
        )
    except RightsAttestationError as exc:
        # One handler, two statuses: Forbidden is a subclass, and the
        # re-raise gate can address only one except per function.
        status = 403 if isinstance(exc, RightsAttestationForbidden) else 422
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    rows = list_attestations(session, submission_id=submission.id)
    return next(
        record
        for record in _attestation_records(rows, submission)
        if record.attestation_ref == row.public_ref
    )
