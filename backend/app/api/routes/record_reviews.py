"""HTTP API for per-record review/trust state.

Read endpoints are visible to any authenticated user; the manual PATCH
endpoint is curator/admin-gated and routes through
``app/services/record_review.py`` so the transition policy and
self-approval guard apply uniformly with every other writer of this
table.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session
from tckdb_schemas.coded_error import CodedValidationError

from app.api.client_version import require_supported_tckdb_client
from app.api.deps import (
    PaginationParams,
    get_current_user,
    get_db,
    get_write_db,
    require_curator_or_admin,
)
from app.api.errors import not_found
from app.api.server_faults import ServerFaultRoute
from app.db.models.app_user import AppUser
from app.db.models.common import (
    MachineReviewSeverity,
    MachineReviewStatus,
    RecordReviewStatus,
    ReviewQueueOrder,
    SubmissionRecordType,
)
from app.db.models.record_review import RecordReview
from app.schemas.entities.record_review import (
    RecordReviewCheckRead,
    RecordReviewCheckRequest,
    RecordReviewEventRead,
    RecordReviewRead,
    RecordReviewSetStatusRequest,
    RecordReviewStatusChangeRead,
    ReviewQueueMachineFindingsRead,
    ReviewQueuePageRead,
    ReviewQueueReactionEquation,
    ReviewQueueReactionParticipantRead,
    ReviewQueueRecordRead,
    ReviewQueueReferenceTierRead,
    ReviewQueueSubjectChemistry,
    ReviewQueueSubjectRead,
)
from app.services.machine_review.record_findings_summary import (
    summarize_machine_findings_for_records,
)
from app.services.record_containers import (
    RecordContainer,
    resolve_record_container,
    resolve_record_containers,
)
from app.services.record_models import RECORD_MODELS
from app.services.record_refs import (
    resolve_record_public_ref,
    resolve_record_public_refs,
)
from app.services.record_review import (
    get_record_review,
    list_record_review_events,
    list_record_reviews,
    mark_record_checked,
    refused_self_approval,
    set_record_review_status,
)
from app.services.review_queue import ReviewQueueResult, list_review_queue
from app.services.review_queue_signals import RecordSignals, is_flagged, load_page_signals

router = APIRouter(route_class=ServerFaultRoute)

#: Statuses with no approve offer, so no ``actor_may_approve``.
_NO_APPROVE_FLAG = frozenset({RecordReviewStatus.approved, RecordReviewStatus.rejected})


def _read(
    row: RecordReview,
    record_public_ref: str | None,
    container: RecordContainer | None,
) -> RecordReviewRead:
    """Pure mapper: the ref and the container are supplied, never looked up here.

    Keeping the lookups out is what lets the list route resolve a whole page
    in a handful of grouped queries instead of a few per row. The same split
    is why ``_to_curator_task_response`` exists in ``admin.py``.

    ``container`` carries its type and its ref as one value, so this mapper
    cannot emit half a pair -- a ``container_ref`` with no ``container_type``
    is not addressable by a client, and the schema promises the two are null
    together.
    """
    return RecordReviewRead.model_validate(row).model_copy(
        update={
            "record_public_ref": record_public_ref,
            "container_type": container.container_type if container else None,
            "container_ref": container.container_ref if container else None,
        }
    )


def _machine_findings_read(found) -> ReviewQueueMachineFindingsRead:
    return ReviewQueueMachineFindingsRead(
        status=MachineReviewStatus(found.status.value),
        highest_severity=(
            None if found.highest_severity is None else MachineReviewSeverity(found.highest_severity.value)
        ),
        findings_count=found.findings_count,
        reviewed_at=found.reviewed_at,
        open_task_count=found.open_task_count,
        open_task_ids=list(found.open_task_ids),
    )


def _read_many(session: Session, rows: list[RecordReview]) -> list[RecordReviewRead]:
    """Map a page, resolving every row's ref and container in grouped passes.

    Both resolvers are bulk and neither is called inside the loop: a page of
    50 costs one query per distinct record type for the refs, plus one per
    distinct record type and one per distinct container type for the
    containers. Moving either call into the comprehension below would restore
    the per-row round trips both services exist to avoid, and every assertion
    about the *content* of this route's responses would still pass -- which
    is why ``test_a_longer_page_does_not_cost_more_queries`` counts
    statements instead. Measured: moving the container resolve into the
    comprehension below takes a ten-row page from 6 queries to 22, and that
    test is the only one that notices.
    """
    keys = [(row.record_type, row.record_id) for row in rows]
    refs = resolve_record_public_refs(session, keys)
    containers = resolve_record_containers(session, keys)
    return [
        _read(
            row,
            refs.get((row.record_type, row.record_id)),
            containers.get((row.record_type, row.record_id)),
        )
        for row in rows
    ]


def _read_one(session: Session, row: RecordReview) -> RecordReviewRead:
    """The single-row form: resolve this one record's ref and container, then map."""
    return _read(
        row,
        resolve_record_public_ref(session, record_type=row.record_type, record_id=row.record_id),
        resolve_record_container(session, record_type=row.record_type, record_id=row.record_id),
    )


@router.get("", response_model=list[RecordReviewRead])
def list_reviews(
    record_type: SubmissionRecordType | None = Query(default=None),
    status: RecordReviewStatus | None = Query(default=None),
    submission_id: int | None = Query(default=None),
    pagination: PaginationParams = Depends(),
    session: Session = Depends(get_db),
    _user: AppUser = Depends(require_curator_or_admin),
) -> list[RecordReviewRead]:
    """List review rows newest-first, filterable by type/status/submission."""
    rows = list_record_reviews(
        session,
        record_type=record_type,
        status=status,
        submission_id=submission_id,
        limit=pagination.limit,
        offset=pagination.skip,
    )
    return _read_many(session, rows)


def _signal_fields(row: RecordReview, signals: RecordSignals) -> dict:
    """The queue record's warnings, check results and flag; the flag is the one definition the ordering uses."""
    return {
        "deposit_warnings": signals.deposit_warnings,
        "scientific_checks": signals.scientific_checks,
        "flagged": is_flagged(bool(signals.deposit_warnings), signals.has_finding, row.evidence_gaps),
    }


def _queue_subjects(
    session: Session, actor: AppUser, result: ReviewQueueResult, *, approvable: bool
) -> list[ReviewQueueSubjectRead]:
    """Map one listing's subjects. ``approvable`` is false for records their evidence basis keeps from approval."""
    refused = refused_self_approval(
        session,
        actor=actor,
        targets=[
            (row.record_type, row.record_id)
            for subject in result.subjects
            for row in subject.rows
            if row.status not in _NO_APPROVE_FLAG
        ],
        review_creators={
            (row.record_type, row.record_id): row.created_by
            for subject in result.subjects
            for row in subject.rows
        },
    )
    # One bulk read for the whole page, never per row: the summary projects each
    # submission's stored reviews once and a per-row call would redo that.
    machine_findings = summarize_machine_findings_for_records(
        session,
        [(row.record_type, row.record_id) for subject in result.subjects for row in subject.rows],
    )
    signals = load_page_signals(
        session, [(row.record_type, row.record_id) for subject in result.subjects for row in subject.rows]
    )
    return [
        ReviewQueueSubjectRead(
            subject_type=subject.subject_type,
            subject_ref=subject.subject_ref,
            chemistry=ReviewQueueSubjectChemistry(
                formula=subject.chemistry.formula,
                multiplicity=subject.chemistry.multiplicity,
                species_entry_kind=subject.chemistry.species_entry_kind,
                electronic_state_kind=subject.chemistry.electronic_state_kind,
                electronic_state_label=subject.chemistry.electronic_state_label,
                term_symbol=subject.chemistry.term_symbol,
                stereo_label=subject.chemistry.stereo_label,
                stereo_descriptor=subject.chemistry.stereo_descriptor,
                stereo_resolution=subject.chemistry.stereo_resolution,
                isotope_key=subject.chemistry.isotope_key,
                unmapped_smiles=subject.chemistry.unmapped_smiles,
                canonical_smiles=subject.chemistry.canonical_smiles,
            ),
            reaction=(
                ReviewQueueReactionEquation(
                    reactants=[
                        ReviewQueueReactionParticipantRead(
                            species_entry_ref=p.species_entry_ref,
                            species_entry_label=p.species_entry_label,
                            smiles=p.smiles,
                            formula=p.formula,
                            stoichiometry=p.stoichiometry,
                            participant_index=p.participant_index,
                            **p.facets,
                        )
                        for p in subject.reaction.reactants
                    ],
                    products=[
                        ReviewQueueReactionParticipantRead(
                            species_entry_ref=p.species_entry_ref,
                            species_entry_label=p.species_entry_label,
                            smiles=p.smiles,
                            formula=p.formula,
                            stoichiometry=p.stoichiometry,
                            participant_index=p.participant_index,
                            **p.facets,
                        )
                        for p in subject.reaction.products
                    ],
                )
                if subject.reaction is not None
                else None
            ),
            records=[
                ReviewQueueRecordRead.model_validate(
                    {
                        **dict(
                            _read(
                                row,
                                result.refs.get((row.record_type, row.record_id)),
                                result.containers.get((row.record_type, row.record_id)),
                            )
                        ),
                        "actor_may_approve": (
                            None
                            if row.status in _NO_APPROVE_FLAG
                            else approvable and not refused[(row.record_type, row.record_id)]
                        ),
                        "machine_findings": _machine_findings_read(
                            machine_findings[(row.record_type, row.record_id)]
                        ),
                        **_signal_fields(row, signals[(row.record_type, row.record_id)]),
                    }
                )
                for row in subject.rows
            ],
        )
        for subject in result.subjects
    ]


@router.get("/queue", response_model=ReviewQueuePageRead)
def list_review_queue_page(
    status: RecordReviewStatus | None = Query(default=None),
    record_type: SubmissionRecordType | None = Query(default=None),
    submission_id: int | None = Query(default=None),
    include_reference: bool = Query(
        default=False,
        description=(
            "Also list, under ``reference_subjects``, the records the queue leaves out because "
            "they cannot be approved."
        ),
    ),
    order: ReviewQueueOrder = Query(
        default=ReviewQueueOrder.default,
        description=(
            "default: newest first. flagged_first: subjects with a flagged record first, and within a subject "
            "its flagged records first, then the default order. A record is flagged when it has a current "
            "deposit warning, a scientific check finding or a named evidence gap."
        ),
    ),
    pagination: PaginationParams = Depends(),
    session: Session = Depends(get_db),
    actor: AppUser = Depends(require_curator_or_admin),
) -> ReviewQueuePageRead:
    """The review queue grouped by subject: one block per record a curator
    judges as one unit, every review row nested under it.

    ``skip``/``limit`` (``pagination``) count SUBJECTS, not records -- a
    page never splits one subject's records across a boundary. See
    :func:`app.services.review_queue.list_review_queue` for how subjects
    are resolved and why this costs what it costs.

    A statmech, thermo, kinetics, transport or network solve record that is
    not backed by calculations with output files for every required role, or
    that carries a named evidence gap and is not approved yet, cannot be
    approved. It is not listed; ``reference_tier.not_shown`` counts
    such records, and ``include_reference=true`` lists them apart, under
    ``reference_subjects``.
    """
    filters = {"status": status, "record_type": record_type, "submission_id": submission_id, "order": order}
    result = list_review_queue(session, limit=pagination.limit, offset=pagination.skip, **filters)
    reference_subjects = None
    reference_subject_total = None
    if include_reference:
        reference = list_review_queue(
            session, limit=pagination.limit, offset=pagination.skip, reference=True, **filters
        )
        reference_subjects = _queue_subjects(session, actor, reference, approvable=False)
        reference_subject_total = reference.subject_total
    return ReviewQueuePageRead(
        subjects=_queue_subjects(session, actor, result, approvable=True),
        subject_total=result.subject_total,
        record_total=result.record_total,
        offset=pagination.skip,
        limit=pagination.limit,
        reference_tier=ReviewQueueReferenceTierRead(
            not_shown=0 if include_reference else result.reference_record_total
        ),
        reference_subjects=reference_subjects,
        reference_subject_total=reference_subject_total,
    )


@router.get(
    "/{record_type}/{record_id}",
    response_model=RecordReviewRead,
)
def read_review(
    record_type: SubmissionRecordType,
    record_id: int,
    session: Session = Depends(get_db),
    _user: AppUser = Depends(get_current_user),
) -> RecordReviewRead:
    """Return the current review row for ``(record_type, record_id)``.

    404 if no review row has ever been written for that pair (clients
    should treat that as ``not_reviewed`` if and only if they have
    independently confirmed the underlying record exists).
    """
    row = get_record_review(session, record_type=record_type, record_id=record_id)
    if row is None:
        raise HTTPException(
            status_code=404,
            detail="No review row found for this record.",
        )
    return _read_one(session, row)


@router.get(
    "/{record_type}/{record_id}/events",
    response_model=list[RecordReviewEventRead],
)
def list_events(
    record_type: SubmissionRecordType,
    record_id: int,
    pagination: PaginationParams = Depends(),
    session: Session = Depends(get_db),
    _actor: AppUser = Depends(require_curator_or_admin),
) -> list[RecordReviewEventRead]:
    """Curator/admin: one record's review history, oldest first.

    Lists every event written for the record: its first status, each status change, each change of evidence basis
    and each check. A record with no review row has no events (an empty list). An artifact has no review state
    (``record_type_not_reviewable``, 422) and a record that does not exist is a 404 (``record_not_found``).
    """
    if record_type is SubmissionRecordType.artifact:
        raise CodedValidationError(
            "record_type_not_reviewable",
            "artifact records have no review state: an artifact is contribution "
            "evidence, reviewed through the calculation it belongs to.",
            context={"record_type": record_type.value},
        )
    model = RECORD_MODELS[record_type]
    if session.scalar(select(model.id).where(model.id == record_id)) is None:
        raise not_found(
            "record",
            row_id=record_id,
            code="record_not_found",
            context={"record_type": record_type.value},
        )
    events = list_record_review_events(
        session, record_type=record_type, record_id=record_id, limit=pagination.limit, offset=pagination.skip
    )
    return [
        RecordReviewEventRead(
            event_kind=event.event_kind,
            from_status=event.from_status,
            to_status=event.to_status,
            actor_user_id=event.actor_user_id,
            note=event.reason,
            created_at=event.created_at,
        )
        for event in events
    ]


@router.patch(
    "/{record_type}/{record_id}",
    response_model=RecordReviewStatusChangeRead,
    dependencies=[Depends(require_supported_tckdb_client)],
)
def set_status(
    record_type: SubmissionRecordType,
    record_id: int,
    body: RecordReviewSetStatusRequest,
    session: Session = Depends(get_write_db, scope="function"),
    actor: AppUser = Depends(require_curator_or_admin),
) -> RecordReviewStatusChangeRead:
    """Curator/admin: manually transition a record's review status.

    The transition policy and self-approval guard live in the service
    layer; route-side authorisation is the curator/admin role check
    only. An approval keeps a record it replaces when the approved record
    rests on it, and lists it in ``superseded_records_kept`` by public ref.

    An artifact never has a review row (``record_type_not_reviewable``, 422),
    and a record that does not exist is a 404 (``record_not_found``) rather
    than a review row for nothing.
    """
    if record_type is SubmissionRecordType.artifact:
        raise CodedValidationError(
            "record_type_not_reviewable",
            "artifact records have no review state: an artifact is contribution "
            "evidence, reviewed through the calculation it belongs to.",
            context={"record_type": record_type.value},
        )
    model = RECORD_MODELS[record_type]
    if session.scalar(select(model.id).where(model.id == record_id)) is None:
        raise not_found(
            "record",
            row_id=record_id,
            code="record_not_found",
            context={"record_type": record_type.value},
        )
    kept: list[dict[str, str]] = []
    row = set_record_review_status(
        session,
        record_type=record_type,
        record_id=record_id,
        status=body.status,
        actor=actor,
        submission_id=body.submission_id,
        note=body.note,
        kept_out=kept,
    )
    return RecordReviewStatusChangeRead.model_validate(
        {**_read_one(session, row).model_dump(), "superseded_records_kept": kept}
    )


@router.post(
    "/{record_type}/{record_id}/check",
    response_model=RecordReviewCheckRead,
    dependencies=[Depends(require_supported_tckdb_client)],
)
def mark_checked(
    record_type: SubmissionRecordType,
    record_id: int,
    body: RecordReviewCheckRequest | None = None,
    session: Session = Depends(get_write_db, scope="function"),
    actor: AppUser = Depends(require_curator_or_admin),
) -> RecordReviewCheckRead:
    """Curator/admin: mark one record checked, for the whole-submission approval that requires it.

    Appends a ``checked`` event and changes no status; it approves nothing and counts for no other record. A
    curator who deposited the record is refused (``record_self_check``, 403). An artifact takes no check
    (``record_type_not_reviewable``, 422) and a record that does not exist is a 404 (``record_not_found``).
    """
    if record_type is SubmissionRecordType.artifact:
        raise CodedValidationError(
            "record_type_not_reviewable",
            "artifact records have no review state: an artifact is contribution "
            "evidence, reviewed through the calculation it belongs to.",
            context={"record_type": record_type.value},
        )
    model = RECORD_MODELS[record_type]
    if session.scalar(select(model.id).where(model.id == record_id)) is None:
        raise not_found(
            "record",
            row_id=record_id,
            code="record_not_found",
            context={"record_type": record_type.value},
        )
    event = mark_record_checked(
        session,
        record_type=record_type,
        record_id=record_id,
        actor=actor,
        note=body.note if body is not None else None,
    )
    assert event.actor_user_id is not None
    return RecordReviewCheckRead(
        record_type=record_type,
        record_id=record_id,
        record_ref=resolve_record_public_ref(session, record_type=record_type, record_id=record_id),
        checked_by=event.actor_user_id,
        checked_at=event.created_at,
    )
