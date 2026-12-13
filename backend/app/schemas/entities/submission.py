"""Pydantic schemas for submission moderation records.

Read/write shapes for the curator-driven moderation flow exposed by
``app/api/routes/submissions.py``. The active moderation actions are
human curator decisions: approve, reject, supersede.

``SubmissionPrecheckRequest`` is included for completeness but is
reserved for a possible future automated-review feature — no HTTP route
currently accepts it.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.db.models.common import (
    ApprovalSampleReason,
    ApprovalSampleRule,
    EvidenceBasis,
    EvidenceGap,
    MachineReviewJobStatus,
    MachineReviewSeverity,
    MachineReviewStatus,
    RecordReviewStatus,
    RightsBasisKind,
    SubmissionActorKind,
    SubmissionAuditEventKind,
    SubmissionKind,
    SubmissionPrecheckLabel,
    SubmissionRecordType,
    SubmissionSourceKind,
    SubmissionStatus,
)
from app.schemas.common import SchemaBase, TimestampedReadSchema

# ---------------------------------------------------------------------------
# Submission
# ---------------------------------------------------------------------------


class SubmissionCreate(SchemaBase):
    """Fields a service layer caller provides to open a new submission.

    ``created_by`` is resolved from the authenticated user on the API side
    and is not accepted in the body.
    """

    submission_kind: SubmissionKind
    source_kind: SubmissionSourceKind = SubmissionSourceKind.api
    upload_job_id: str | None = None
    title: str | None = Field(default=None, max_length=200)
    summary: str | None = None
    supersedes_submission_id: int | None = None


class SubmissionRead(TimestampedReadSchema):
    """Read schema for a persisted :class:`Submission`."""

    #: The handle a producer uses to name this submission in a request
    #: (for example ``POST /submissions/{submission_ref}/supersede``).
    public_ref: str
    created_by: int
    submission_kind: SubmissionKind
    source_kind: SubmissionSourceKind
    upload_job_id: str | None = None
    status: SubmissionStatus
    title: str | None = None
    summary: str | None = None
    submitted_at: datetime
    approved_at: datetime | None = None
    approved_by: int | None = None
    rejected_at: datetime | None = None
    rejected_by: int | None = None
    rejection_reason: str | None = None
    correction_due_at: datetime | None = None
    supersedes_submission_id: int | None = None
    # llm_precheck_* are reserved for future optional automated review.
    # No current route or background process populates them; current
    # moderation is curator-driven.
    llm_precheck_label: SubmissionPrecheckLabel | None = None
    llm_precheck_summary: str | None = None
    llm_precheck_model: str | None = None
    llm_precheck_at: datetime | None = None
    is_public: bool


class SubmissionSkippedRecordRead(BaseModel):
    """A linked record a rejection left as it was, named by public ref."""

    record_type: SubmissionRecordType
    record_ref: str | None = None
    reason: Literal["in_use_by_other_records"]


class SubmissionRequiredSourceRead(BaseModel):
    """A record that another record rests on and that is not approved, named by public ref."""

    record_type: SubmissionRecordType
    record_ref: str | None = None
    role: str
    review_status: RecordReviewStatus


class SubmissionUnapprovedRecordRead(BaseModel):
    """A linked record an approval left as it was, named by public ref.

    ``evidence_basis`` says how far deposited calculations back the record;
    only ``calculations_with_outputs`` can be approved. ``evidence_gaps`` names
    the fields the record leaves unstated that approval needs; ``reason`` is
    ``evidence_gaps_open`` when the record is backed and has one, and
    ``required_sources_not_approved`` when a source it rests on is neither
    approved nor approved by this approval: ``required_sources`` names each.
    ``superseded_record_refs`` names the approved records of a superseded
    submission this record would have replaced. They stay approved until it is.
    """

    record_type: SubmissionRecordType
    record_ref: str | None = None
    evidence_basis: EvidenceBasis
    evidence_gaps: list[EvidenceGap] = Field(default_factory=list)
    reason: Literal["evidence_basis_not_approvable", "evidence_gaps_open", "required_sources_not_approved"]
    superseded_record_refs: list[str] = Field(default_factory=list)
    required_sources: list[SubmissionRequiredSourceRead] = Field(default_factory=list)


class SubmissionKeptRecordRead(BaseModel):
    """An approved record of a superseded submission that an approval left in place, named by public ref."""

    record_type: SubmissionRecordType
    record_ref: str | None = None


class SubmissionLeftCalculationRead(BaseModel):
    """A calculation of a superseded submission that an approval left as it was, named by public ref."""

    record_type: SubmissionRecordType
    record_ref: str | None = None
    review_status: RecordReviewStatus


class SubmissionRecordAwaitingApprovalRead(BaseModel):
    """A linked record of an approved submission that is not reviewed or under review, named by public ref."""

    record_type: SubmissionRecordType
    record_ref: str | None = None
    evidence_basis: EvidenceBasis
    evidence_gaps: list[EvidenceGap] = Field(default_factory=list)
    review_status: RecordReviewStatus


class SubmissionSummaryRead(SubmissionRead):
    """A submission as the list and detail reads give it.

    ``records_awaiting_approval_count`` is the number of linked statmech,
    thermo, kinetics, transport and network solve records of an approved
    submission whose review status is ``not_reviewed`` or ``under_review``:
    those its approval left out, and any reopened since.
    """

    records_awaiting_approval_count: int = 0


class SubmissionDetailRead(SubmissionSummaryRead):
    """One submission, with its linked records that await approval.

    ``records_awaiting_approval`` lists each linked statmech, thermo, kinetics,
    transport or network solve record of an approved submission whose review
    status is ``not_reviewed`` or ``under_review``, with its evidence basis.
    One at ``calculations_with_outputs`` can be approved on its own; any other
    must first be backed by calculations with output files for every required
    role.
    """

    records_awaiting_approval: list[SubmissionRecordAwaitingApprovalRead] = Field(default_factory=list)


class SubmissionApproveRead(SubmissionRead):
    """An approved submission, with the linked records the approval did not approve.

    ``skipped_records`` lists each linked statmech, thermo, kinetics, transport
    or network solve record that is not backed by calculations with output
    files for every required role, or that rests on a record neither approved
    nor approved by this approval; its review status is unchanged.
    ``approved_record_count`` is the number of linked records this approval
    moved to ``approved``. It is 0 when every record that could be approved
    already was, such as a submission of one approved species entry and an
    unbacked thermo record: the submission closes and nothing new is approved.
    ``superseded_records_kept`` lists the approved records of a superseded
    submission that no record of this one replaces, when the approval skipped
    a product record: they stay approved until a curator deprecates them.
    ``calculations_left_in_place`` lists the calculations of a superseded
    submission whose review status does not allow ``deprecated`` (under
    review); they keep it.
    """

    approved_record_count: int = 0
    skipped_record_count: int = 0
    skipped_records: list[SubmissionUnapprovedRecordRead] = Field(default_factory=list)
    superseded_records_kept: list[SubmissionKeptRecordRead] = Field(default_factory=list)
    calculations_left_in_place: list[SubmissionLeftCalculationRead] = Field(default_factory=list)


class SubmissionPlannedRecordRead(BaseModel):
    """A linked record named by public ref and type."""

    record_type: SubmissionRecordType
    record_ref: str | None = None


class SubmissionSupersededRecordRead(SubmissionPlannedRecordRead):
    """A linked record that a later approved record replaces, and that approval leaves as it is."""

    superseded_by_ref: str | None = None


class SubmissionBlockingRecordRead(SubmissionPlannedRecordRead):
    """A record the approval refuses: its review status cannot move to ``target_status``, or ``refusal_code`` says why.

    ``refusal_code`` is ``None`` for a status that cannot move. ``identity_records`` are the rejected identity records of
    ``identity_record_rejected``.
    """

    review_status: RecordReviewStatus
    target_status: RecordReviewStatus
    refusal_code: Literal["identity_record_rejected", "record_self_approval"] | None = None
    identity_records: list[SubmissionPlannedRecordRead] = Field(default_factory=list)


class SubmissionApprovalPlanRead(BaseModel):
    """What approving a submission would do now, read without changing anything.

    ``would_approve`` are the records whose status would change to ``approved``, in the order they are approved
    (a source before the record resting on it); ``already_approved`` are linked records that already are.
    ``would_refuse`` are the product records the approval leaves as they are, each with its ``reason``;
    ``skipped_superseded_records`` those a later approved record replaces. ``would_deprecate`` are the records of a
    superseded submission the approval deprecates; ``skipped_in_use_records``, ``superseded_records_kept`` and
    ``calculations_left_in_place`` those it leaves as they are. ``blocking_records`` are the records the approval
    refuses, none of them in ``would_approve``. ``refusal_code`` is the code the approval would be refused with, or ``None``.
    Records are named by public ref only.
    """

    submission_ref: str
    refusal_code: Literal[
        "submission_approval_blocked",
        "submission_has_no_approvable_record",
        "submission_review_incomplete",
        "submission_self_approval",
    ] | None = None
    would_approve: list[SubmissionPlannedRecordRead] = Field(default_factory=list)
    already_approved: list[SubmissionPlannedRecordRead] = Field(default_factory=list)
    would_refuse: list[SubmissionUnapprovedRecordRead] = Field(default_factory=list)
    skipped_superseded_records: list[SubmissionSupersededRecordRead] = Field(default_factory=list)
    would_deprecate: list[SubmissionPlannedRecordRead] = Field(default_factory=list)
    skipped_in_use_records: list[SubmissionSkippedRecordRead] = Field(default_factory=list)
    superseded_records_kept: list[SubmissionKeptRecordRead] = Field(default_factory=list)
    calculations_left_in_place: list[SubmissionLeftCalculationRead] = Field(default_factory=list)
    blocking_records: list[SubmissionBlockingRecordRead] = Field(default_factory=list)


class SubmissionRejectRead(SubmissionRead):
    """A rejected submission, with the linked records the rejection did not touch.

    ``skipped_records`` lists each linked identity record that something outside
    the submission uses; its review status is unchanged.
    """

    skipped_records: list[SubmissionSkippedRecordRead] = Field(default_factory=list)


class SubmissionMachineReviewLatestRunRead(BaseModel):
    """The newest machine-review run of a submission, in brief.

    ``parsed`` is false when the stored payload could not be read; ``status`` is
    then ``null``. ``highest_severity`` is taken over every finding in the run.
    """

    audit_event_id: int
    reviewed_at: datetime | None = None
    parsed: bool
    status: MachineReviewStatus | None = None
    highest_severity: MachineReviewSeverity | None = None
    findings_count: int = 0
    model: str | None = None
    provider: str | None = None


class SubmissionMachineReviewOpenJobRead(BaseModel):
    """The queued or running machine-review job of a submission."""

    id: int
    status: MachineReviewJobStatus
    step_count: int
    cancel_requested: bool
    created_at: datetime
    started_at: datetime | None = None


class SubmissionMachineReviewStateRead(BaseModel):
    """Machine-review state of one submission: runs, latest run, open job and curator tasks."""

    run_count: int
    latest_run: SubmissionMachineReviewLatestRunRead | None = None
    open_job: SubmissionMachineReviewOpenJobRead | None = None
    open_task_count: int
    task_count: int


class SubmissionMachineReviewOverviewRead(BaseModel):
    """One row of the curator submissions list with its machine-review state.

    ``title`` is supplied by the depositor: show it only as "as deposited",
    never as the archive's own wording.
    """

    id: int
    public_ref: str
    status: SubmissionStatus
    submission_kind: SubmissionKind
    title: str | None = None
    created_by: int
    created_by_username: str | None = None
    submitted_at: datetime
    machine_review: SubmissionMachineReviewStateRead


# ---------------------------------------------------------------------------
# Audit events
# ---------------------------------------------------------------------------


class SubmissionAuditEventRead(BaseModel):
    """Read schema for one append-only audit event."""

    model_config = {"from_attributes": True}

    id: int
    submission_id: int
    created_at: datetime
    actor_user_id: int | None = None
    actor_kind: SubmissionActorKind
    event_kind: SubmissionAuditEventKind
    from_status: SubmissionStatus | None = None
    to_status: SubmissionStatus | None = None
    reason: str | None = None
    summary: str | None = None
    details_json: dict[str, Any] | None = None
    related_submission_id: int | None = None


class SubmissionAIReviewFindingCounts(BaseModel):
    """Compact counts for AI Review Assistant finding severities."""

    info: int = 0
    warning: int = 0
    critical: int = 0


class SubmissionAIReviewSummaryRead(BaseModel):
    """Latest compact AI Review Assistant card for one submission."""

    label: str | None = None
    summary: str | None = None
    model: str | None = None
    retrieval_source_count: int | None = None
    created_at: datetime
    finding_counts: SubmissionAIReviewFindingCounts


# ---------------------------------------------------------------------------
# Record links
# ---------------------------------------------------------------------------


class SubmissionRecordLinkRead(TimestampedReadSchema):
    """Read schema for a submission-to-record link row."""

    submission_id: int
    record_type: SubmissionRecordType
    record_id: int
    role: str | None = None
    review_status: RecordReviewStatus | None = None
    evidence_basis: EvidenceBasis | None = None
    evidence_gaps: list[EvidenceGap] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Moderation action payloads (service-facing; reused when API lands)
# ---------------------------------------------------------------------------


class SubmissionRejectRequest(SchemaBase):
    """Payload for a curator rejecting a submission."""

    reason: str = Field(min_length=1)
    summary: str | None = None
    correction_due_at: datetime | None = None


class SubmissionApprovalSampleRequiredRecordRead(SchemaBase):
    """One record a whole-submission approval requires checked: why, and whether and by whom it is checked."""

    record_type: SubmissionRecordType
    record_id: int
    record_ref: str | None = Field(
        default=None,
        description="The record's public ref; null for a record type that has none.",
    )
    container_type: SubmissionRecordType | None = Field(
        default=None,
        description=(
            "The type of the record that has the page this record is read on, when the record has none of its own "
            "(a thermo record's species entry). Null together with container_ref."
        ),
    )
    container_ref: str | None = Field(
        default=None, description="The container's public ref. Null together with container_type."
    )
    reason: ApprovalSampleReason
    checked: bool
    checked_by: int | None = None
    checked_at: datetime | None = None


class SubmissionApprovalSampleRead(SchemaBase):
    """The records a whole-submission approval requires checked, and the rule and seed that chose them.

    ``recorded`` is false whenever no sample is stored: the submission is not yet approved, or it was approved before
    samples were stored. The sample is then computed from the records as they stand. Once an approval has stored its
    sample, the stored rows are read back and ``recorded`` is true. ``sample_size`` is how many unflagged records were
    sampled; it is 0 under ``full_review``, where no sample is drawn and every record is required.
    """

    submission_ref: str
    recorded: bool
    rule: ApprovalSampleRule
    reviewable_count: int
    flagged_count: int
    unflagged_count: int
    sample_size: int
    full_review_below: int
    sample_floor: int
    seed_basis: str
    order_rule: str
    required_count: int
    unchecked_count: int
    required_records: list[SubmissionApprovalSampleRequiredRecordRead]


class SubmissionApproveRequest(SchemaBase):
    """Payload for a curator approving a submission."""

    summary: str | None = None


class SubmissionPrecheckRequest(SchemaBase):
    """Payload shape for recording an automated precheck result.

    Reserved for a possible future automated-review feature. No HTTP
    route currently accepts this payload — current moderation is
    curator-driven (see ``SubmissionApproveRequest`` /
    ``SubmissionRejectRequest``).
    """

    label: SubmissionPrecheckLabel
    model: str | None = Field(default=None, max_length=128)
    summary: str | None = None
    details_json: dict[str, Any] | None = None


#: A submission's public ref: ``sub_`` and an opaque body. Deliberately
#: rejects an all-digit string, so a row id cannot be passed where a ref goes.
SUBMISSION_REF_PATTERN = r"^sub_[A-Za-z0-9]+$"


class SubmissionSupersedeRequest(SchemaBase):
    """Payload for marking a submission as superseded by a newer one.

    Names the replacing submission by its public ref (``public_ref`` on
    :class:`SubmissionRead`), never by row id; the server resolves it. The
    replacing submission must have been created declaring the old one as
    the submission it supersedes; the service enforces that link rather
    than creating it here.
    """

    # A minimal valid payload. Published as the JSON Schema's ``examples``, in
    # the OpenAPI document, and in the producer contract, which validates it
    # against this model on every generation (generate_producer_contract.py).
    model_config = ConfigDict(
        json_schema_extra={
            "x-tckdb-example-requires": (
                "two submissions of the caller's own: the one whose public ref is in the "
                "path, and a newer one created declaring that it supersedes it, whose "
                "public ref (public_ref on a submission read) replaces this one"
            ),
            "examples": [
                {
                    "new_submission_ref": "sub_01j9x8k3y2rm4f0x8k3y2rm4f0"
                }
            ]
        },
    )

    new_submission_ref: str = Field(pattern=SUBMISSION_REF_PATTERN, max_length=40)


# ---------------------------------------------------------------------------
# Rights attestations
# ---------------------------------------------------------------------------


class RightsAttestationCreate(SchemaBase):
    """Payload for recording who agreed to license a submission, and how.

    ``depositor_agreement`` may only be recorded by the submission's creator;
    every other basis needs the curator or admin role. ``source_terms`` is
    required exactly when ``basis`` is ``source_terms``.
    """

    # A minimal valid payload. Published as the JSON Schema's ``examples``, in
    # the OpenAPI document, and in the producer contract, which validates it
    # against this model on every generation (generate_producer_contract.py).
    model_config = ConfigDict(
        json_schema_extra={
            "x-tckdb-example-requires": (
                "a submission the caller created, named by the submission_id in the path; "
                "every upload response returns one"
            ),
            "examples": [
                {
                    "license": "CC-BY-4.0",
                    "basis": "depositor_agreement"
                }
            ]
        },
    )

    license: str = Field(min_length=1, max_length=64)
    basis: RightsBasisKind
    source_terms: str | None = None
    note: str | None = None


class RightsAttestationActor(BaseModel):
    """Who made an attestation -- by name and ORCID, never by row id."""

    username: str
    full_name: str | None = None
    orcid: str | None = None
    affiliation: str | None = None


class RightsAttestationRead(BaseModel):
    """One attestation, addressed by public refs only.

    ``stands`` is derived from the append-only chain: true for the row nothing
    supersedes. A superseded row is still listed -- the earlier statement
    stays readable forever -- and says which row replaced it.
    """

    attestation_ref: str
    submission_ref: str
    license: str
    basis: RightsBasisKind
    actor_kind: SubmissionActorKind
    attested_by: RightsAttestationActor
    attested_at: datetime
    source_terms: str | None = None
    note: str | None = None
    supersedes_attestation_ref: str | None = None
    superseded_by_attestation_ref: str | None = None
    stands: bool
