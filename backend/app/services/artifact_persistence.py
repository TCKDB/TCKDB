"""Shared artifact persistence helpers for inline-workflow uploads and the
calculation-targeted artifact upload endpoint.

Two paths are exposed:

- :func:`persist_artifact` — single-artifact decode → validate → store →
  row creation. Used by inline-artifact workflows
  (``computed_reaction``, ``network_pdep``) where the workflow's outer
  transaction already covers atomicity.

- :func:`persist_artifact_batch` — two-pass batch helper for the
  ``POST /calculations/{id}/artifacts`` endpoint. Pass 1 decodes and
  validates every artifact in memory before any storage write. Pass 2
  attempts S3 writes one by one and raises
  :class:`ArtifactStorageUnavailable` on failure so the caller can return
  503. Content-addressed objects written before a failure are retained:
  a key may already be shared by committed rows or concurrent transactions,
  so eager deletion is unsafe. Reference-aware garbage collection is a
  separate maintenance concern.

The two-pass design exists because object-store writes are not part of
the SQL transaction. Looping the single-artifact helper means artifact
#1 lands in S3 even when artifact #3 later fails ESS-signature
validation; the DB rows roll back but the S3 bytes leak.

Trust boundary notes:

- ``ArtifactIn.bytes`` is a *declared* size and is not trusted for
  any allocation decision. The route enforces an encoded-length cap
  against the raw base64 string before pass-1 decode, and the aggregate
  decoded-size cap is computed from real decoded bytes inside pass-1.
- ``ArtifactIn.sha256``, when supplied, is verified against the
  computed hash of the file as uploaded inside :func:`validate_artifact`,
  before any masking.

Masking:

A Gaussian output log is masked once, in :func:`_decode_one`, after it is
validated. The masked bytes are what is stored: the object, ``sha256``,
``bytes`` and ``uri`` of the row describe them, and the row records the digest
of the file as uploaded with the rule and its version. The extraction hooks
that run after the upload parse the uploaded bytes; no reader uses a masked
line. The size limits apply to the uploaded file.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import logging
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session
from tckdb_schemas.fragments.kinetics_barrierless import KineticsArtifactIn

from app.db.models.app_user import AppUser, AppUserRole
from app.db.models.calculation import CalculationArtifact
from app.db.models.common import (
    ArtifactIntegrityDetectionContext,
    ArtifactKind,
    SubmissionRecordType,
)
from app.db.models.kinetics import KineticsArtifact
from app.db.models.submission import Submission, SubmissionRecordLink
from app.schemas.fragments.artifact import ArtifactIn
from app.services.artifact_compression import enqueue as enqueue_for_compression
from app.services.artifact_compression import lock_digest_for_reference
from app.services.artifact_integrity import record_from_error
from app.services.artifact_masking import MaskingApplied, mask_for_storage
from app.services.artifact_storage import (
    ArtifactIntegrityError,
    ArtifactStorageUnavailable,
    ArtifactValidationError,
    store_artifact,
    validate_artifact,
    validate_encoded_lengths,
    validate_total_upload_size,
)
from app.services.deposit_ownership import ARTIFACT_AUTHORIZING_SUBMISSION_STATUSES
from app.services.evidence_basis import BASIS_ARTIFACT_KINDS
from app.services.evidence_basis_recheck import recheck_dependents_of_calculations
from app.services.submission import link_record

logger = logging.getLogger(__name__)

#: Role on the ``submission_record_link`` rows for artifact evidence; the same
#: token ``apply_review_policy`` writes for artifacts linked at upload time.
_ARTIFACT_LINK_ROLE = "artifact"

_CURATION_ROLES = frozenset({AppUserRole.curator, AppUserRole.admin})


@dataclass(frozen=True)
class _DecodedArtifact:
    """Pass-1 output: decoded + fully validated, not yet stored."""

    artifact_in: ArtifactIn
    #: The file as uploaded; the size limits and the declared checksum apply to it.
    uploaded: bytes
    #: What is stored: the masked bytes, or ``uploaded`` itself when nothing was masked.
    content: bytes
    #: SHA-256 of ``content``: the object's key and the row's ``sha256``.
    computed_sha256: str
    #: SHA-256 of ``uploaded`` when masking changed it, else ``None``.
    original_sha256: str | None
    masking: MaskingApplied | None


def _strict_b64decode(filename: str, content_base64: str) -> bytes:
    try:
        return base64.b64decode(content_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ArtifactValidationError(
            code="artifact_invalid_base64",
            detail="Artifact content is not valid base64.",
            context={"depositor_supplied": {"filename": filename}},
        ) from exc


def _decode_one(artifact_in: ArtifactIn) -> _DecodedArtifact:
    # A zstd artifact is decoded while the request is validated; a reader here only ever sees the raw file.
    assert artifact_in.content_encoding == "identity", "artifact reached persistence still encoded"
    uploaded = _strict_b64decode(artifact_in.filename, artifact_in.content_base64)
    uploaded_sha = validate_artifact(
        uploaded,
        artifact_in.kind,
        declared_sha256=artifact_in.sha256,
        declared_bytes=artifact_in.bytes,
    )
    content, masking = mask_for_storage(uploaded)
    if masking is None:
        return _DecodedArtifact(
            artifact_in=artifact_in,
            uploaded=uploaded,
            content=uploaded,
            computed_sha256=uploaded_sha,
            original_sha256=None,
            masking=None,
        )
    return _DecodedArtifact(
        artifact_in=artifact_in,
        uploaded=uploaded,
        content=content,
        computed_sha256=hashlib.sha256(content).hexdigest(),
        original_sha256=uploaded_sha,
        masking=masking,
    )


def validate_and_decode_all_artifacts(
    artifacts: list[ArtifactIn],
) -> list[_DecodedArtifact]:
    """Pass 1: decode and validate every artifact in memory, no I/O.

    Raises :class:`ArtifactValidationError` on the first failure with no
    partial decoding state retained — callers must map this to 422. No
    object-store writes happen here.

    Aggregate decoded-size enforcement is included in this pass so the
    cap is computed from the real decoded bytes, not from the
    client-declared ``bytes`` value (which is only used for integrity
    cross-checking inside :func:`validate_artifact`).
    """
    # Encoded-length cap first — protects against a client sending a huge
    # base64 string with a tiny declared `bytes` value.
    validate_encoded_lengths([len(a.content_base64) for a in artifacts])

    decoded = [_decode_one(a) for a in artifacts]

    # Aggregate cap from real decoded sizes, not declared values.
    validate_total_upload_size([len(d.uploaded) for d in decoded])
    return decoded


def persist_artifact(
    session: Session,
    *,
    calculation_id: int,
    artifact_in: ArtifactIn,
    created_by: int | None = None,
) -> CalculationArtifact:
    """Decode, validate, store, and record one artifact.

    Single-artifact path — used by inline-artifact workflows whose outer
    transaction already covers atomicity. New batch endpoints must use
    :func:`persist_artifact_batch` instead so that storage writes are
    only attempted for batches that have passed every per-artifact gate.

    ``created_by`` is the uploading user id, recorded on the row for
    audit. Inline workflow callers may pass ``None`` when no user is in
    scope (e.g. system-driven backfills).
    """
    decoded = _decode_one(artifact_in)
    row = _store_and_record(session, calculation_id, decoded, created_by)
    _recheck_evidence_basis(session, calculation_id, [row])
    return row


def persist_artifact_batch(
    session: Session,
    *,
    calculation_id: int,
    artifacts: list[ArtifactIn],
    created_by: int | None = None,
) -> list[CalculationArtifact]:
    """Two-pass: validate-all-then-store-all with safe SQL rollback.

    1. :func:`validate_and_decode_all_artifacts` — any per-artifact
       validation failure or an aggregate-size overflow raises
       :class:`ArtifactValidationError` before any S3 write. The DB is
       untouched.
    2. For each decoded artifact: write content to the content-addressed
       object store, then create a ``CalculationArtifact`` row. After
       all rows are added, ``session.flush()`` is called inside this
       service so SQL-level errors (constraint violations, schema drift,
       FK problems) trigger the same rollback path as storage errors.
       On failure, pending rows are detached while content-addressed
       objects are retained. Eager deletion is unsafe because a digest
       key can be shared by committed rows or a concurrent upload. The
       route maps storage failures to 503; SQL rollback is handled by
       the outer session.

    **Service contract**: if this function returns successfully, the
    rows have been flushed and are present in the session's view of the
    DB (subject only to the outer transaction's commit). Callers do not
    need to call ``session.flush()`` themselves.

    Caveat: if flush succeeds but the outer transaction later rolls
    back, the stored objects become content-addressed orphans. They are
    not reachable through any DB row and the keys are not
    user-discoverable. A future GC pass can sweep them; not handled
    here.

    The caller still owns transaction commit boundaries — this function
    flushes but does not commit.
    """
    decoded_all = validate_and_decode_all_artifacts(artifacts)

    stored_shas: list[str] = []
    rows: list[CalculationArtifact] = []
    try:
        for decoded in decoded_all:
            row = _store_and_record(session, calculation_id, decoded, created_by)
            stored_shas.append(decoded.computed_sha256)
            rows.append(row)
        # Flush inside the service so SQL-layer errors (constraint
        # violations, missing columns from schema drift, FK problems)
        # trigger the same rollback block as storage errors.
        session.flush()
        _recheck_evidence_basis(session, calculation_id, rows)
    except ArtifactStorageUnavailable:
        # Real storage outage — keep the explicit type so the route maps
        # it to 503 with `artifact_storage_unavailable`.
        _undo_partial_batch(session, rows, stored_shas)
        raise
    except Exception:
        # Anything else (IntegrityError, ProgrammingError, etc.) is not
        # "storage unavailable" — that label would mislead operators.
        # Detach pending rows, then re-raise the original so the default
        # exception handler maps the HTTP status appropriately (e.g.
        # 500 for DB schema drift, FK violations, constraint conflicts).
        _undo_partial_batch(session, rows, stored_shas)
        raise

    return rows


def persist_kinetics_artifacts(
    session: Session,
    *,
    kinetics_id: int,
    artifacts: list[KineticsArtifactIn],
    created_by: int | None = None,
) -> list[KineticsArtifact]:
    """Validate and store the files of a barrierless kinetics record, and record each.

    Every file is decoded and validated before the first object-store write. A file must be UTF-8 text; it is
    stored as it came, never masked and never compressed, and is not parsed. The caller's transaction commits
    the rows and the caller owns it.
    """
    validate_encoded_lengths([len(a.content_base64) for a in artifacts])
    decoded: list[tuple[KineticsArtifactIn, bytes, str]] = []
    for artifact_in in artifacts:
        assert artifact_in.content_encoding == "identity", "artifact reached persistence still encoded"
        content = _strict_b64decode(artifact_in.filename, artifact_in.content_base64)
        sha256 = validate_artifact(
            content, ArtifactKind.ancillary, declared_sha256=artifact_in.sha256, declared_bytes=artifact_in.bytes
        )
        try:
            content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ArtifactValidationError(
                code="artifact_not_utf8_text",
                detail=(
                    f"Artifact kind '{artifact_in.kind.value}' must be valid UTF-8 text, "
                    "but the content contains invalid byte sequences."
                ),
                context={"artifact_kind": artifact_in.kind.value},
            ) from exc
        decoded.append((artifact_in, content, sha256))
    validate_total_upload_size([len(content) for _, content, _ in decoded])

    rows: list[KineticsArtifact] = []
    for artifact_in, content, sha256 in decoded:
        # Held to the end of the transaction, so the compactor keeps the raw object this row points at.
        lock_digest_for_reference(session, sha256)
        try:
            uri = store_artifact(content, sha256)
        except (ArtifactValidationError, ArtifactStorageUnavailable):
            raise
        except ArtifactIntegrityError as exc:
            record_from_error(exc, detected_during=ArtifactIntegrityDetectionContext.store_dedup_verification)
            raise
        except Exception as exc:
            raise ArtifactStorageUnavailable(
                f"Artifact storage write failed: {type(exc).__name__}: {exc}"
            ) from exc
        row = KineticsArtifact(
            kinetics_id=kinetics_id,
            kind=artifact_in.kind,
            uri=uri,
            sha256=sha256,
            bytes=len(content),
            filename=artifact_in.filename,
            mess_barrier_label=artifact_in.mess_barrier_label,
            created_by=created_by,
        )
        session.add(row)
        rows.append(row)
    session.flush()
    return rows


_BASIS_KINDS = frozenset(kind.value for kind in BASIS_ARTIFACT_KINDS)


def _recheck_evidence_basis(session: Session, calculation_id: int, rows: list[CalculationArtifact]) -> None:
    """Stamp again the product records that rest on the calculation, when a new row is of a kind their basis reads.

    Runs in the caller's transaction and is not caught: a failure fails the upload.
    """
    if any(getattr(row.kind, "value", row.kind) in _BASIS_KINDS for row in rows):
        recheck_dependents_of_calculations(session, [calculation_id])


def _store_and_record(
    session: Session,
    calculation_id: int,
    decoded: _DecodedArtifact,
    created_by: int | None,
) -> CalculationArtifact:
    # Held to the end of the transaction: the compactor deletes a raw object only when it can take the exclusive lock.
    lock_digest_for_reference(session, decoded.computed_sha256)
    try:
        uri = store_artifact(decoded.content, decoded.computed_sha256)
    except ArtifactValidationError:
        raise
    except ArtifactStorageUnavailable:
        # Re-raised as itself, and this arm is load-bearing rather than
        # tidy. ``store_artifact`` now classifies what the store said —
        # ``full`` when it refused the write for want of room, ``missing``
        # when it answered "no such key" while verifying an existing
        # content-addressed object — and the handler in
        # :mod:`app.api.errors` reads those to choose between 507, 502 and
        # 503. Without this arm the broad ``except`` below caught the
        # already-typed exception and raised a *new* one with both flags at
        # their defaults, so every classification made upstream was
        # discarded here and every storage failure on this path reported
        # itself as a transient outage. Catching an exception that must
        # keep its meaning and re-raising a fresh one is the same defect
        # the download route had, repaired by "Re-raise a caught coded
        # exception, not a bare 404/502".
        raise
    except ArtifactIntegrityError as exc:
        # ``store_artifact`` verifies an existing content-addressed object
        # before attaching another row to the shared key, so this means the
        # object already in the store is corrupt — and the rows that already
        # point at it are affected, not just this upload. Relabelling it
        # ``ArtifactStorageUnavailable`` told the uploader to retry a
        # condition retrying cannot fix, and discarded the one moment TCKDB
        # had noticed. Record it, then let it out as itself.
        record_from_error(
            exc,
            detected_during=(
                ArtifactIntegrityDetectionContext.store_dedup_verification
            ),
        )
        raise
    except Exception as exc:
        raise ArtifactStorageUnavailable(
            f"Artifact storage write failed: {type(exc).__name__}: {exc}"
        ) from exc
    artifact = CalculationArtifact(
        calculation_id=calculation_id,
        kind=decoded.artifact_in.kind,
        uri=uri,
        sha256=decoded.computed_sha256,
        bytes=len(decoded.content),
        filename=decoded.artifact_in.filename,
        note=None,
        created_by=created_by,
        original_sha256=decoded.original_sha256,
        masking_rule=decoded.masking.rule if decoded.masking else None,
        masking_rule_version=decoded.masking.version if decoded.masking else None,
    )
    session.add(artifact)
    enqueue_for_compression(session, decoded.computed_sha256)
    return artifact


def _compensate_stored_objects(stored_shas: list[str]) -> None:
    """Retain possible orphans rather than risk deleting shared CAS keys.

    A digest in this list does not prove the current transaction created
    the object; ``store_artifact`` may have deduplicated against committed
    or concurrently written content, so deleting here could take away
    bytes another row is pointing at.

    What reclaims them is the sweep, out of band and on an age floor no
    in-flight upload can be under:
    ``backend/scripts/ops/verify_artifact_integrity.py --reclaim-orphans``
    moves month-old unreferenced objects to a hold they can be restored
    from, and only a separate ``--purge-hold-days`` run deletes anything.
    """
    if stored_shas:
        logger.warning(
            "retaining %d content-addressed object(s) after failed upload; "
            "reference-aware garbage collection may reclaim true orphans",
            len(set(stored_shas)),
        )


def _undo_partial_batch(
    session: Session,
    rows: list[CalculationArtifact],
    stored_shas: list[str],
) -> None:
    """Roll back a half-finished pass-2 and retain content-addressed bytes.

    The session-level rollback is the route's job; here we additionally
    expunge the rows we already added so the session does not hand a
    caller stale objects between the failure point and the eventual
    rollback. Object-store keys are deliberately not deleted here because
    they may be shared with committed or concurrent rows.
    """
    for row in rows:
        try:
            session.expunge(row)
        except Exception:
            pass
    _compensate_stored_objects(stored_shas)


def link_artifacts_to_deposit_submission(
    session: Session,
    *,
    calculation_id: int,
    artifacts: list[CalculationArtifact],
    user: AppUser,
) -> Submission | None:
    """Link artifacts attached after the fact to the submission that owns the calculation.

    ``POST /calculations/{id}/artifacts`` is a second-phase deposit onto a
    calculation an earlier upload created. The ingestion spec ("Artifact
    links") says uploaded artifacts are linked to the submission as evidence
    (``submission_record_link``, ``record_type=artifact``, ``role="artifact"``),
    but that link was only ever written by ``apply_review_policy`` at the end
    of an upload workflow, so an artifact added later had no submission trail.

    The artifacts join the calculation's **existing** submission rather than
    opening one of their own:

    * An artifact is evidence for a calculation, and the submission is the
      unit a curator reviews and approves. A separate submission would hold
      evidence with no calculation link and no review rows, and would split
      one deposit across two review units.
    * ``SubmissionKind`` has no artifact value, so a submission of their own
      would be ``other``, which describes nothing; adding a value needs a
      migration, which this does not warrant.

    Which submission: among the live submissions (the same statuses that
    authorize the upload) that link this calculation, the caller's own, latest
    first, since that is the deposit they are adding to. Failing that, and only
    for a curator or admin attaching to someone else's deposit, the
    calculation's originating submission, the earliest. An ordinary caller
    (for example the calculation's creator whose own submission failed) with
    no live submission of their own gets no link: falling back for them would
    put their bytes into a third user's review unit and rights. Attaching to
    every submission that links the calculation would claim that all of them
    produced the artifact; a calculation is append-only and never merged with
    another, but a later upload that cites it can link it from another
    submission.

    Returns the submission linked to, or ``None`` when there is none to link
    to. Nothing is invented. The links are idempotent, so a retry cannot
    duplicate them.
    """
    if not artifacts:
        return None

    live = (
        select(Submission)
        .join(
            SubmissionRecordLink,
            SubmissionRecordLink.submission_id == Submission.id,
        )
        .where(
            SubmissionRecordLink.record_type == SubmissionRecordType.calculation,
            SubmissionRecordLink.record_id == calculation_id,
            Submission.status.in_(ARTIFACT_AUTHORIZING_SUBMISSION_STATUSES),
        )
    )
    submission = session.scalars(
        live.where(Submission.created_by == user.id)
        .order_by(Submission.id.desc())
        .limit(1)
    ).first()
    if submission is None and user.role in _CURATION_ROLES:
        submission = session.scalars(
            live.order_by(Submission.id.asc()).limit(1)
        ).first()
    if submission is None:
        return None

    for artifact in artifacts:
        link_record(
            session,
            submission=submission,
            record_type=SubmissionRecordType.artifact,
            record_id=artifact.id,
            role=_ARTIFACT_LINK_ROLE,
        )
    return submission
