"""PostgreSQL-backed upload job worker.

Run as a standalone process:
    conda run -n tckdb_env python -m app.workers.upload_worker

Or start as an inline daemon thread from the FastAPI lifespan by setting:
    TCKDB_INLINE_WORKER=true

Multiple worker processes/threads can run safely — they compete for jobs
using ``SELECT … FOR UPDATE SKIP LOCKED``, so each job is processed exactly
once.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.api.deps import SessionLocal
from app.db.models.calculation import Calculation
from app.db.models.common import SubmissionStatus, UploadJobKind, UploadJobStatus
from app.db.models.submission import Submission
from app.db.models.upload_job import UploadJob
from app.schemas.upload_warning import UploadWarning
from app.services.deposit_warnings import reset_deposit_notes, store_deposit_warnings
from app.services.public_refs import public_refs_by_id
from app.services.record_review import ReviewPolicy
from app.services.submission import mark_ingestion_failed, mark_ingestion_succeeded
from app.services.upload_job_payload import without_artifact_content
from app.services.upload_request_warnings import (
    computed_reaction_request_warnings,
    conformer_request_warnings,
    kinetics_request_warnings,
    network_pdep_request_warnings,
    network_request_warnings,
    reaction_request_warnings,
    thermo_request_warnings,
    transition_state_request_warnings,
    transport_request_warnings,
)
from app.services.upload_submission import review_policy_for_submission

logger = logging.getLogger(__name__)

_IDLE_SLEEP = 2.0
_LEASE_DURATION = timedelta(minutes=5)
_HEARTBEAT_INTERVAL = 30.0
_CLAIM_CANDIDATE_BATCH_SIZE = 32


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------------------
# Job claim
# ---------------------------------------------------------------------------

def _claim_one_job(session: Session) -> UploadJob | None:
    """Claim one unfenced queued or lease-expired job using SKIP LOCKED.

    A recovered row is re-run only after the transaction which held the
    scientific write rolled back.  Upload workflows write their result and
    terminal job state in one transaction, so a process killed after claim
    cannot leave a partial scientific record for a later attempt to duplicate.

    The returned job owns a *session-scoped* advisory execution lock.  Its
    caller must keep this session bound to the same database connection and
    release the lock exactly once after processing it.
    """
    now = _utcnow()
    candidates = session.scalars(
        select(UploadJob)
        .where(
            (UploadJob.status == UploadJobStatus.queued)
            | (
                (UploadJob.status == UploadJobStatus.processing)
                & (UploadJob.lease_expires_at.is_not(None))
                & (UploadJob.lease_expires_at <= now)
            ),
            UploadJob.attempts < UploadJob.max_attempts,
        )
        .order_by(UploadJob.created_at)
        .limit(_CLAIM_CANDIDATE_BATCH_SIZE)
        .with_for_update(skip_locked=True)
    ).all()

    for job in candidates:
        job_id = str(job.id)
        if not _try_execution_lock(session, job_id):
            # Do not consume an attempt or disturb an active executor's
            # lease: a row lock alone is not an execution fence.
            continue
        try:
            job.status = UploadJobStatus.processing
            job.started_at = now
            job.heartbeat_at = now
            job.lease_expires_at = now + _LEASE_DURATION
            job.attempts += 1
            session.flush()
        except Exception:
            _release_execution_lock(session, job_id)
            raise
        return job
    return None


def _drop_file_content(job: UploadJob) -> None:
    """Remove the uploaded file bodies from a job that will not run again.

    The stored objects are the copies TCKDB keeps; the request would otherwise hold the unmasked originals.
    """
    job.payload = without_artifact_content(job.payload)


def _heartbeat_job(session: Session, job: UploadJob) -> None:
    """Renew a claimed job's lease before doing its transactional work."""
    now = _utcnow()
    job.heartbeat_at = now
    job.lease_expires_at = now + _LEASE_DURATION
    session.flush()


def _advisory_lock_key(job_id: str) -> int:
    """Derive PostgreSQL's signed int64 advisory-lock key from a job UUID."""
    return int.from_bytes(hashlib.sha256(job_id.encode("ascii")).digest()[:8], "big", signed=True)


def _try_execution_lock(session: Session, job_id: str) -> bool:
    """Acquire a session-scoped fence held for the complete job transaction."""
    return bool(session.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": _advisory_lock_key(job_id)}))


def _release_execution_lock(session: Session, job_id: str) -> None:
    session.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": _advisory_lock_key(job_id)})


def _try_execution_transaction_lock(session: Session, job_id: str) -> bool:
    """Try the execution fence for a short terminal-state transaction."""
    return bool(
        session.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": _advisory_lock_key(job_id)})
    )


class _LeaseHeartbeat:
    """Renew one in-flight lease from a short independent transaction.

    The ingestion transaction can take minutes.  Keeping heartbeats on their
    own session means its scientific writes never hold the queue-row lock that
    a lease renewal needs.
    """

    def __init__(self, job_id: str) -> None:
        self._job_id = job_id
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=_HEARTBEAT_INTERVAL + 1.0)

    def _run(self) -> None:
        while not self._stop.wait(_HEARTBEAT_INTERVAL):
            try:
                with SessionLocal() as session:
                    with session.begin():
                        job = session.get(UploadJob, self._job_id, with_for_update=True)
                        if job is None or job.status != UploadJobStatus.processing:
                            return
                        _heartbeat_job(session, job)
            except Exception:
                # A later tick may succeed; lease expiry remains the safe
                # recovery path if this worker or the database is unhealthy.
                logger.exception("Unable to renew upload-job lease %s", self._job_id)


# ---------------------------------------------------------------------------
# Handlers — one per upload kind, each returns a JSON-serialisable dict
#
# Every handler reports the warnings the direct ``POST /uploads/<kind>`` route
# would return for the same record, under ``result["warnings"]`` and in the
# same order. Each builds its own fresh list on every call, so a retry
# after a rolled-back attempt starts from nothing and cannot double a warning.
# The structural guard in tests/workers/test_upload_worker_warnings.py fails if
# a handler calls a ``persist_*`` workflow that accepts a warnings sink without
# passing one.
# ---------------------------------------------------------------------------

def _warnings_json(warnings: list[UploadWarning]) -> list[dict]:
    """Serialise warnings for the JSONB ``result`` column.

    ``UploadWarning`` objects cannot be stored as-is; ``mode="json"`` yields
    the same ``{field, code, message}`` the direct routes' responses carry.
    """
    return [w.model_dump(mode="json") for w in warnings]


def _request_warnings(job: UploadJob, derive, request) -> list[UploadWarning]:
    """The warnings the request earned, as a fresh list the handler may extend.

    Read from the job when enqueue recorded them: they were derived from the
    request as sent, and re-deriving from the stored payload loses any warning
    about a field the first parse rewrote. A job enqueued before they
    were recorded (``NULL``) falls back to deriving them from its payload.
    """
    if job.request_warnings is None:
        return derive(request)
    return [UploadWarning.from_stored(w) for w in job.request_warnings]


def _run_computed_reaction(session: Session, job: UploadJob, review_policy: ReviewPolicy) -> dict:
    from app.schemas.workflows.computed_reaction_upload import ComputedReactionUploadRequest
    from app.workflows.computed_reaction import persist_computed_reaction_upload

    request = ComputedReactionUploadRequest.model_validate(job.payload)
    result = persist_computed_reaction_upload(
        session, request, created_by=job.created_by, review_policy=review_policy
    )
    # The calc-key map, with each calculation also named by its ``calc_`` ref
    # (the sibling-ref rule): a depositor polling the job result needs the ref
    # to address the calculation in the second-phase artifact upload.
    key_to_id = result.get("calculation_keys") or {}
    # Request-derived warnings first, then the workflow's own: the order the
    # direct route merges them in.
    warnings = [
        *_request_warnings(job, computed_reaction_request_warnings, request),
        *result.get("warnings", []),
    ]
    refs = public_refs_by_id(session, Calculation, key_to_id.values())
    return {
        **result,
        # ``warnings`` arrives as ``UploadWarning`` objects, which the JSONB
        # result column cannot store, so they are serialised here.
        "warnings": [
            w.model_dump(mode="json") if hasattr(w, "model_dump") else w
            for w in warnings
        ],
        "calculation_key_refs": {
            key: refs[cid] for key, cid in key_to_id.items() if cid in refs
        },
    }


def _run_conformer(session: Session, job: UploadJob, review_policy: ReviewPolicy) -> dict:
    from app.schemas.workflows.conformer_upload import ConformerUploadRequest
    from app.workflows.conformer import persist_conformer_upload

    request = ConformerUploadRequest.model_validate(job.payload)
    warnings = _request_warnings(job, conformer_request_warnings, request)
    outcome = persist_conformer_upload(
        session, request, created_by=job.created_by, review_policy=review_policy
    )
    # This workflow reports its warnings on the outcome rather than into a sink.
    warnings.extend(outcome.warnings)
    obs = outcome.observation
    calc_refs = public_refs_by_id(
        session,
        Calculation,
        [
            outcome.primary_calculation.calculation_id,
            *(ref.calculation_id for ref in outcome.additional_calculations),
        ],
    )
    return {
        "type": "conformer_observation",
        "id": obs.id,
        "species_entry_id": obs.conformer_group.species_entry_id,
        "conformer_group_id": obs.conformer_group_id,
        "primary_calculation": {
            "request_index": outcome.primary_calculation.request_index,
            "calculation_id": outcome.primary_calculation.calculation_id,
            "calculation_ref": calc_refs.get(outcome.primary_calculation.calculation_id),
            "type": outcome.primary_calculation.type.value,
            "role": outcome.primary_calculation.role,
        },
        "additional_calculations": [
            {
                "request_index": ref.request_index,
                "calculation_id": ref.calculation_id,
                "calculation_ref": calc_refs.get(ref.calculation_id),
                "type": ref.type.value,
                "role": ref.role,
            }
            for ref in outcome.additional_calculations
        ],
        "warnings": _warnings_json(warnings),
    }


def _run_reaction(session: Session, job: UploadJob, review_policy: ReviewPolicy) -> dict:
    from app.schemas.workflows.reaction_upload import ReactionUploadRequest
    from app.workflows.reaction import persist_reaction_upload

    request = ReactionUploadRequest.model_validate(job.payload)
    warnings = _request_warnings(job, reaction_request_warnings, request)
    entry = persist_reaction_upload(
        session, request, created_by=job.created_by, review_policy=review_policy, warnings=warnings
    )
    return {
        "type": "reaction_entry",
        "id": entry.id,
        "reaction_id": entry.reaction_id,
        "warnings": _warnings_json(warnings),
    }


def _run_kinetics(session: Session, job: UploadJob, review_policy: ReviewPolicy) -> dict:
    from app.schemas.workflows.kinetics_upload import KineticsUploadRequest
    from app.workflows.kinetics import persist_kinetics_upload

    request = KineticsUploadRequest.model_validate(job.payload)
    warnings = _request_warnings(job, kinetics_request_warnings, request)
    kinetics = persist_kinetics_upload(
        session, request, created_by=job.created_by, review_policy=review_policy, warnings=warnings
    )
    return {
        "type": "kinetics",
        "id": kinetics.id,
        "reaction_entry_id": kinetics.reaction_entry_id,
        "warnings": _warnings_json(warnings),
    }


def _run_network(session: Session, job: UploadJob, review_policy: ReviewPolicy) -> dict:
    from app.schemas.workflows.network_upload import NetworkUploadRequest
    from app.workflows.network import persist_network_upload

    request = NetworkUploadRequest.model_validate(job.payload)
    warnings = _request_warnings(job, network_request_warnings, request)
    network = persist_network_upload(
        session, request, created_by=job.created_by, review_policy=review_policy, warnings_out=warnings
    )
    return {"type": "network", "id": network.id, "warnings": _warnings_json(warnings)}


def _run_network_pdep(session: Session, job: UploadJob, review_policy: ReviewPolicy) -> dict:
    from app.schemas.workflows.network_pdep_upload import NetworkPDepUploadRequest
    from app.workflows.network_pdep import persist_network_pdep_upload

    request = NetworkPDepUploadRequest.model_validate(job.payload)
    warnings = _request_warnings(job, network_pdep_request_warnings, request)
    network = persist_network_pdep_upload(
        session,
        request,
        created_by=job.created_by,
        review_policy=review_policy,
        warnings=warnings,
    )
    solve_id = network.solves[0].id if network.solves else None
    return {
        "type": "network_pdep",
        "id": network.id,
        "solve_id": solve_id,
        "warnings": _warnings_json(warnings),
    }


def _run_thermo(session: Session, job: UploadJob, review_policy: ReviewPolicy) -> dict:
    from app.schemas.workflows.thermo_upload import ThermoUploadRequest
    from app.workflows.thermo import persist_thermo_upload

    request = ThermoUploadRequest.model_validate(job.payload)
    warnings = _request_warnings(job, thermo_request_warnings, request)
    thermo = persist_thermo_upload(
        session, request, created_by=job.created_by, review_policy=review_policy, warnings_out=warnings
    )
    return {
        "type": "thermo",
        "id": thermo.id,
        "species_entry_id": thermo.species_entry_id,
        "warnings": _warnings_json(warnings),
    }


def _run_transition_state(session: Session, job: UploadJob, review_policy: ReviewPolicy) -> dict:
    from app.schemas.workflows.transition_state_upload import TransitionStateUploadRequest
    from app.workflows.transition_state import persist_transition_state_upload

    request = TransitionStateUploadRequest.model_validate(job.payload)
    warnings = _request_warnings(job, transition_state_request_warnings, request)
    ts_entry = persist_transition_state_upload(
        session, request, created_by=job.created_by, review_policy=review_policy, warnings=warnings
    )
    return {
        "type": "transition_state_entry",
        "id": ts_entry.id,
        "transition_state_id": ts_entry.transition_state_id,
        "reaction_entry_id": ts_entry.transition_state.reaction_entry_id,
        "warnings": _warnings_json(warnings),
    }


def _run_transport(session: Session, job: UploadJob, review_policy: ReviewPolicy) -> dict:
    from app.schemas.workflows.transport_upload import TransportUploadRequest
    from app.workflows.transport import persist_transport_upload

    request = TransportUploadRequest.model_validate(job.payload)
    warnings = _request_warnings(job, transport_request_warnings, request)
    transport = persist_transport_upload(
        session, request, created_by=job.created_by, review_policy=review_policy, warnings_out=warnings
    )
    return {
        "type": "transport",
        "id": transport.id,
        "species_entry_id": transport.species_entry_id,
        "warnings": _warnings_json(warnings),
    }


_DISPATCH: dict[UploadJobKind, callable] = {
    UploadJobKind.computed_reaction: _run_computed_reaction,
    UploadJobKind.conformer:         _run_conformer,
    UploadJobKind.reaction:          _run_reaction,
    UploadJobKind.kinetics:          _run_kinetics,
    UploadJobKind.network:           _run_network,
    UploadJobKind.network_pdep:      _run_network_pdep,
    UploadJobKind.thermo:            _run_thermo,
    UploadJobKind.transition_state:  _run_transition_state,
    UploadJobKind.transport:         _run_transport,
}


# ---------------------------------------------------------------------------
# Job execution
# ---------------------------------------------------------------------------

def _submission_for_job(session: Session, job: UploadJob) -> Submission | None:
    """Return the submission wrapper created for this job at enqueue time.

    Returns ``None`` for legacy jobs enqueued before submissions were wired
    (those simply run without submission/review side effects).
    """
    return session.scalar(
        select(Submission).where(Submission.upload_job_id == str(job.id))
    )


def _fail_expired_exhausted_jobs(session: Session) -> int:
    """Make lease-expired final attempts terminal and audit their submission.

    This closes the only recovery edge where a worker dies after claiming its
    final permitted attempt: it must not remain ``processing`` forever merely
    because no further claim is allowed.
    """
    now = _utcnow()
    rows = session.scalars(
        select(UploadJob)
        .where(
            UploadJob.attempts >= UploadJob.max_attempts,
            (
                (UploadJob.status == UploadJobStatus.queued)
                | (
                    (UploadJob.status == UploadJobStatus.processing)
                    & (UploadJob.lease_expires_at.is_not(None))
                    & (UploadJob.lease_expires_at <= now)
                )
            ),
        )
        .with_for_update(skip_locked=True)
    ).all()
    reaped = 0
    for job in rows:
        if not _try_execution_transaction_lock(session, str(job.id)):
            # A live worker owns the session lock.  Leave both the job and
            # its submission untouched; its own success/failure transaction
            # will determine the terminal state.
            continue
        job.status = UploadJobStatus.failed
        job.completed_at = now
        job.lease_expires_at = None
        job.heartbeat_at = now
        job.error = job.error or "Worker lease expired after final permitted attempt."
        _drop_file_content(job)
        submission = _submission_for_job(session, job)
        if submission is not None:
            mark_ingestion_failed(
                session,
                submission=submission,
                reason=job.error,
                details_json={"upload_job_id": str(job.id), "failure_policy": "lease_expired"},
            )
            submission.status = SubmissionStatus.failed
        reaped += 1
    return reaped


def _append_ingestion_audit(
    session: Session, job: UploadJob, submission: Submission
) -> bool:
    """Append ``ingestion_succeeded`` for a finished job, isolated from the science.

    The event is a description of the ingestion; the ingestion is the fact.
    Confined to a ``SAVEPOINT`` after an explicit flush so a ``Text``/``JSONB``
    failure here costs one line of audit history rather than the scientific
    records the job just persisted. Returns whether the event was written.
    """
    session.flush()
    savepoint = session.begin_nested()
    try:
        mark_ingestion_succeeded(
            session,
            submission=submission,
            summary=f"Ingested async {job.kind.value} job.",
        )
    except Exception as exc:
        savepoint.rollback()
        logger.error(
            "ingestion_succeeded audit event could not be written for job %s "
            "(submission_id=%s): %s. The job's scientific records are intact; "
            "only this line of the submission's audit history is missing.",
            job.id,
            submission.id,
            type(exc).__name__,
            exc_info=exc,
        )
        return False
    savepoint.commit()
    return True


def _store_job_result(session: Session, job: UploadJob, result) -> None:
    """Write ``job.result``, isolated so it cannot cost the job its science.

    ``result`` is presentational: it is what the polling client renders. It is
    also arbitrary handler output going into a ``JSONB`` column, so a value
    PostgreSQL will not store — a NUL character, an unserialisable object —
    fails **deterministically**. Sharing the persistence transaction, that
    meant every retry failed identically on the same value until
    ``max_attempts`` was exhausted, and a presentational field permanently
    prevented the science from ever being stored.

    So the terminal job state — ``status``, ``completed_at``, the cleared
    lease — is flushed *before* the savepoint opens, and only the ``result``
    assignment goes inside it. That ordering is deliberate and is the reason
    this is not simply wrapped wholesale: the terminal state is **not**
    bookkeeping. It is the exactly-once fence. If the science committed while
    the job stayed claimable, the reaper would re-lease it and a second run
    would duplicate the records. The fence belongs in the primary unit; only
    the rendering of the outcome does not.

    On failure the job still completes, carrying a stand-in that says what
    happened instead of the value that could not be stored.
    """
    savepoint = session.begin_nested()
    try:
        job.result = result
        session.flush()
    except Exception as exc:
        savepoint.rollback()
        logger.error(
            "job %s finished successfully but its result could not be stored "
            "(%s). The scientific records are committed and the job is marked "
            "complete; the polling client sees a placeholder instead of the "
            "result body.",
            job.id,
            type(exc).__name__,
            exc_info=exc,
        )
        fallback = session.begin_nested()
        try:
            job.result = {
                "result_unavailable": True,
                "reason": type(exc).__name__,
            }
            session.flush()
        except Exception:  # pragma: no cover - the stand-in is trivially storable
            fallback.rollback()
            logger.exception(
                "job %s could not store even the placeholder result", job.id
            )
            return
        fallback.commit()
        return
    savepoint.commit()


def run_one_job(session: Session, job: UploadJob) -> None:
    """Execute a claimed job and write the result/error back to the row.

    Runs the ingestion under the job's submission: records are persisted
    under review and linked to the submission, and an ``ingestion_succeeded``
    audit event is appended. The submission status stays ``pending`` —
    successful ingestion is not scientific approval.

    Everything after the handler returns is about *describing* what the
    handler did, with one exception: the terminal job state is the fence that
    makes processing exactly-once. See :func:`_store_job_result`.
    """
    handler = _DISPATCH.get(job.kind)
    if handler is None:
        raise NotImplementedError(f"No handler registered for job kind {job.kind!r}")

    submission = _submission_for_job(session, job)
    policy = (
        review_policy_for_submission(submission)
        if submission is not None
        else ReviewPolicy()
    )

    reset_deposit_notes(session)
    result = handler(session, job, policy)

    if submission is not None:
        _append_ingestion_audit(session, job, submission)
        # The same rows the direct route writes for the same record: the handler's final warning list,
        # stored beside the records its workflow noted for this submission.
        store_deposit_warnings(
            session,
            submission.id,
            [
                UploadWarning.from_stored(w)
                for w in (result.get("warnings", []) if isinstance(result, dict) else [])
            ],
        )
        if isinstance(result, dict):
            result = {
                **result,
                "submission_id": submission.id,
                "submission_ref": submission.public_ref,
            }

    # The exactly-once fence, flushed outside any savepoint.
    _drop_file_content(job)
    job.status = UploadJobStatus.complete
    job.completed_at = _utcnow()
    job.lease_expires_at = None
    job.heartbeat_at = _utcnow()
    job.error = None
    session.flush()

    _store_job_result(session, job, result)


# ---------------------------------------------------------------------------
# Worker loop
# ---------------------------------------------------------------------------

def _public_job_error(exc: BaseException, job_id: str) -> tuple[str, bool]:
    """``(message, terminal)`` for a failed attempt; the message is what the client reads.

    ``JobStatusResponse.error`` is returned to the depositor, so it never carries a raw exception string:
    ``str(IntegrityError)`` includes column values and row ids. A database refusal the error contract maps is
    reported as its code and public sentence; a coded validation refusal keeps its own (public) code and detail.
    Both are deterministic, so they are *terminal*: retrying the same request cannot change the answer. Anything
    else is a generic sentence naming only the exception class; the detail goes to the server log.
    """
    from sqlalchemy.exc import IntegrityError

    from app.api.errors import public_integrity_error

    if isinstance(exc, IntegrityError):
        code, message, _context, specific = public_integrity_error(exc)
        return f"{code}: {message}", specific
    code = getattr(exc, "code", None)
    if isinstance(code, str) and isinstance(exc, ValueError):
        return f"{code}: {getattr(exc, 'detail', None) or exc}", True
    logger.error("job %s failed with %s (detail withheld from the client)", job_id, type(exc).__name__)
    return (
        f"{type(exc).__name__}: the upload could not be processed. The detail is in the server log "
        f"(quote job {job_id}).",
        False,
    )


def _process_one_cycle() -> bool:
    """Claim and process one job. Returns True if a job was processed."""
    # A session-scoped advisory lock must stay on one physical PostgreSQL
    # connection across the claim commit and the later scientific transaction.
    # Binding this worker Session to an explicitly checked-out connection
    # prevents Session.commit() from returning that lock-owning connection to
    # the pool in between.
    with SessionLocal() as factory_session:
        bind = factory_session.get_bind()
    with bind.connect() as connection:
        with Session(bind=connection, expire_on_commit=False) as session:
            job = None
            execution_lock = False
            heartbeat = None
            try:
                with session.begin():
                    reaped = _fail_expired_exhausted_jobs(session)
                    job = _claim_one_job(session)
                    if job is not None:
                        execution_lock = True
                        job_id = str(job.id)
                        job_kind = job.kind
                if job is None:
                    return bool(reaped)

                heartbeat = _LeaseHeartbeat(job_id)
                heartbeat.start()
                try:
                    with session.begin():
                        # _claim_one_job already owns this exact session's
                        # execution fence; reacquiring would hide a lost
                        # connection or release-counting bug.
                        job = session.get(UploadJob, job_id)
                        run_one_job(session, job)
                        logger.info("job %s (%s) complete", job_id, job_kind)

                except Exception as exc:
                    logger.exception("job %s (%s) failed: %s", job_id, job_kind, exc)
                    # This block runs in a *fresh* transaction after the persistence
                    # transaction above rolled back — so no partial scientific records
                    # survive. The submission was committed at enqueue, so on terminal
                    # failure we durably record the failed attempt against it.
                    with session.begin():
                        job = session.get(UploadJob, job_id)
                        job.error, terminal = _public_job_error(exc, job_id)
                        job.lease_expires_at = None
                        job.heartbeat_at = _utcnow()
                        if terminal or job.attempts >= job.max_attempts:
                            job.status = UploadJobStatus.failed
                            job.completed_at = _utcnow()
                            _drop_file_content(job)
                            submission = _submission_for_job(session, job)
                            if submission is not None:
                                mark_ingestion_failed(
                                    session,
                                    submission=submission,
                                    reason=job.error,
                                    details_json={"upload_job_id": job_id},
                                )
                                submission.status = SubmissionStatus.failed
                            logger.warning(
                                "job %s exhausted %d attempts -- marked failed",
                                job_id, job.max_attempts,
                            )
                        else:
                            job.status = UploadJobStatus.queued
            finally:
                if heartbeat is not None:
                    heartbeat.stop()
                if execution_lock:
                    _release_execution_lock(session, job_id)
                    session.commit()

    return True


def _compact_one_cycle() -> bool:
    """Store one queued artifact object compressed. Returns True if one was finished."""
    from app.services.artifact_compression import CompactionOutcome, compact_next_queued

    result = compact_next_queued(session_factory=SessionLocal)
    return result is not None and result.outcome in (CompactionOutcome.converted, CompactionOutcome.nothing_to_do)


def _run_cycle() -> bool:
    """One upload job if there is one, else one object to compress. Returns True if any work was done."""
    return _process_one_cycle() or _compact_one_cycle()


def worker_loop(poll_interval: float = _IDLE_SLEEP) -> None:
    """Run the worker loop forever. Blocks the calling thread."""
    logger.info("Upload worker started (poll_interval=%.1fs)", poll_interval)
    while True:
        try:
            did_work = _run_cycle()
        except Exception:
            logger.exception("Unexpected error in worker cycle -- sleeping before retry")
            did_work = False

        if not did_work:
            time.sleep(poll_interval)


def run_worker_thread(poll_interval: float = _IDLE_SLEEP) -> threading.Thread:
    """Start the worker loop in a daemon thread and return it."""
    thread = threading.Thread(
        target=worker_loop,
        kwargs={"poll_interval": poll_interval},
        name="upload-worker",
        daemon=True,
    )
    thread.start()
    logger.info("Upload worker thread started (daemon)")
    return thread


# ---------------------------------------------------------------------------
# Standalone entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import os
    import sys

    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
    )
    worker_loop()
