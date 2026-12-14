"""Job queue endpoints — enqueue any upload type, poll for status.

POST /api/v1/jobs/computed-reaction
POST /api/v1/jobs/conformer
POST /api/v1/jobs/reaction
POST /api/v1/jobs/kinetics
POST /api/v1/jobs/network
POST /api/v1/jobs/network/pdep
POST /api/v1/jobs/thermo
POST /api/v1/jobs/transition-state
POST /api/v1/jobs/transport

GET  /api/v1/jobs/{job_id}
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from tckdb_schemas.fragments.artifact import WIRE_FORM_CONTEXT_KEY

from app.api.client_version import require_supported_tckdb_client
from app.api.deps import get_current_user, get_db, get_write_db
from app.api.idempotency import IdempotencyContext, idempotency_dependency
from app.api.server_faults import ServerFaultRoute
from app.db.models.app_user import AppUser
from app.db.models.common import AppUserRole, UploadJobKind, UploadJobStatus
from app.db.models.upload_job import UploadJob
from app.schemas.jobs import JobEnqueueResponse, JobStatusResponse
from app.schemas.workflows.computed_reaction_upload import ComputedReactionUploadRequest
from app.schemas.workflows.conformer_upload import ConformerUploadRequest
from app.schemas.workflows.kinetics_upload import KineticsUploadRequest
from app.schemas.workflows.network_pdep_upload import NetworkPDepUploadRequest
from app.schemas.workflows.network_upload import NetworkUploadRequest
from app.schemas.workflows.reaction_upload import ReactionUploadRequest
from app.schemas.workflows.thermo_upload import ThermoUploadRequest
from app.schemas.workflows.transition_state_upload import TransitionStateUploadRequest
from app.schemas.workflows.transport_upload import TransportUploadRequest
from app.services.upload_request_warnings import request_warnings_for_job_kind
from app.services.upload_submission import open_job_submission
from app.workflows.kinetics import refuse_lone_additive_component

router = APIRouter(route_class=ServerFaultRoute)

# Per-route dependency wired onto every enqueue (POST) endpoint. The
# status GET is left open so a client running an old version can still
# poll an already-enqueued job.
_enqueue_deps = [Depends(require_supported_tckdb_client)]
_CURATION_ROLES = frozenset({AppUserRole.curator, AppUserRole.admin})


def _enqueue(session: Session, kind: UploadJobKind, request, user_id: int) -> JobEnqueueResponse:
    """Insert a job row and its submission wrapper, return the enqueue response.

    The submission is created at enqueue time so the contribution event is
    auditable from acceptance. The worker links records and flips audit/review
    state against it later; a worker failure leaves the submission durable
    (marked ``failed``) rather than losing the attempt.
    """
    job = UploadJob(
        kind=kind,
        status=UploadJobStatus.queued,
        # A zstd artifact is queued as the frame it arrived as, and decoded again when the job runs.
        payload=request.model_dump(mode="json", context={WIRE_FORM_CONTEXT_KEY: True}),
        # Derived here, from the request as sent: the stored payload has had
        # any rewritten field normalised, so the worker cannot re-derive these.
        request_warnings=[
            w.model_dump(mode="json") for w in request_warnings_for_job_kind(kind, request)
        ],
        created_by=user_id,
    )
    session.add(job)
    session.flush()
    submission = open_job_submission(
        session,
        created_by=user_id,
        job_kind=kind,
        upload_job_id=str(job.id),
        # Attested at enqueue, with the submission: the agreement was made
        # when the deposit was accepted, whether or not a worker ever runs.
        rights=request.rights,
    )
    return JobEnqueueResponse(
        job_id=str(job.id),
        status=job.status,
        kind=job.kind,
        submission_id=submission.id,
        submission_ref=submission.public_ref,
    )


def _enqueue_idempotent(
    session: Session,
    kind: UploadJobKind,
    request,
    user_id: int,
    idem: IdempotencyContext,
) -> JobEnqueueResponse | JSONResponse:
    """Create or replay a queue submission under the shared HTTP contract."""
    if (replay := idem.maybe_replay()) is not None:
        return replay
    result = _enqueue(session, kind, request, user_id)
    idem.record(session, status_code=202, body=result.model_dump(mode="json"))
    return result


# ---------------------------------------------------------------------------
# Enqueue endpoints
# ---------------------------------------------------------------------------

@router.post("/computed-reaction", response_model=JobEnqueueResponse, status_code=202, dependencies=_enqueue_deps)
def enqueue_computed_reaction(
    request: ComputedReactionUploadRequest,
    session: Session = Depends(get_write_db, scope="function"),
    current_user: AppUser = Depends(get_current_user),
    idem: IdempotencyContext = Depends(idempotency_dependency),
):
    return _enqueue_idempotent(session, UploadJobKind.computed_reaction, request, current_user.id, idem)


@router.post("/conformer", response_model=JobEnqueueResponse, status_code=202, dependencies=_enqueue_deps)
def enqueue_conformer(
    request: ConformerUploadRequest,
    session: Session = Depends(get_write_db, scope="function"),
    current_user: AppUser = Depends(get_current_user),
    idem: IdempotencyContext = Depends(idempotency_dependency),
):
    return _enqueue_idempotent(session, UploadJobKind.conformer, request, current_user.id, idem)


@router.post("/reaction", response_model=JobEnqueueResponse, status_code=202, dependencies=_enqueue_deps)
def enqueue_reaction(
    request: ReactionUploadRequest,
    session: Session = Depends(get_write_db, scope="function"),
    current_user: AppUser = Depends(get_current_user),
    idem: IdempotencyContext = Depends(idempotency_dependency),
):
    return _enqueue_idempotent(session, UploadJobKind.reaction, request, current_user.id, idem)


@router.post("/kinetics", response_model=JobEnqueueResponse, status_code=202, dependencies=_enqueue_deps)
def enqueue_kinetics(
    request: KineticsUploadRequest,
    session: Session = Depends(get_write_db, scope="function"),
    current_user: AppUser = Depends(get_current_user),
    idem: IdempotencyContext = Depends(idempotency_dependency),
):
    refuse_lone_additive_component(request)
    return _enqueue_idempotent(session, UploadJobKind.kinetics, request, current_user.id, idem)


@router.post("/network", response_model=JobEnqueueResponse, status_code=202, dependencies=_enqueue_deps)
def enqueue_network(
    request: NetworkUploadRequest,
    session: Session = Depends(get_write_db, scope="function"),
    current_user: AppUser = Depends(get_current_user),
    idem: IdempotencyContext = Depends(idempotency_dependency),
):
    return _enqueue_idempotent(session, UploadJobKind.network, request, current_user.id, idem)


@router.post("/network/pdep", response_model=JobEnqueueResponse, status_code=202, dependencies=_enqueue_deps)
def enqueue_network_pdep(
    request: NetworkPDepUploadRequest,
    session: Session = Depends(get_write_db, scope="function"),
    current_user: AppUser = Depends(get_current_user),
    idem: IdempotencyContext = Depends(idempotency_dependency),
):
    return _enqueue_idempotent(session, UploadJobKind.network_pdep, request, current_user.id, idem)


@router.post("/thermo", response_model=JobEnqueueResponse, status_code=202, dependencies=_enqueue_deps)
def enqueue_thermo(
    request: ThermoUploadRequest,
    session: Session = Depends(get_write_db, scope="function"),
    current_user: AppUser = Depends(get_current_user),
    idem: IdempotencyContext = Depends(idempotency_dependency),
):
    return _enqueue_idempotent(session, UploadJobKind.thermo, request, current_user.id, idem)


@router.post("/transition-state", response_model=JobEnqueueResponse, status_code=202, dependencies=_enqueue_deps)
def enqueue_transition_state(
    request: TransitionStateUploadRequest,
    session: Session = Depends(get_write_db, scope="function"),
    current_user: AppUser = Depends(get_current_user),
    idem: IdempotencyContext = Depends(idempotency_dependency),
):
    return _enqueue_idempotent(session, UploadJobKind.transition_state, request, current_user.id, idem)


@router.post("/transport", response_model=JobEnqueueResponse, status_code=202, dependencies=_enqueue_deps)
def enqueue_transport(
    request: TransportUploadRequest,
    session: Session = Depends(get_write_db, scope="function"),
    current_user: AppUser = Depends(get_current_user),
    idem: IdempotencyContext = Depends(idempotency_dependency),
):
    return _enqueue_idempotent(session, UploadJobKind.transport, request, current_user.id, idem)


# ---------------------------------------------------------------------------
# Status endpoint
# ---------------------------------------------------------------------------

@router.get("/{job_id}", response_model=JobStatusResponse)
def get_job_status(
    job_id: str,
    session: Session = Depends(get_db),
    current_user: AppUser = Depends(get_current_user),
):
    job = session.get(UploadJob, job_id)
    if job is None or (job.created_by != current_user.id and current_user.role not in _CURATION_ROLES):
        raise HTTPException(status_code=404, detail="Job not found")
    return JobStatusResponse.from_orm_row(job)
