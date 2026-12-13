"""Artifact validation and S3-compatible content-addressed storage.

Validates uploaded calculation artifacts (ESS output logs, input files,
checkpoints) and writes them to an S3-compatible object store: SeaweedFS
from ``docker-compose.yml`` by default, or any other S3-compatible
service ``S3_ENDPOINT_URL`` points at (AWS S3, MinIO, ...).

Security measures:
- Content signature validation: output_log artifacts must match a known
  ESS header (Gaussian, ORCA, etc.) or be rejected.
- SHA-256 integrity: declared hash must match computed hash.
- Size limits: per-artifact and per-upload caps.
- Content-addressed keys: the server constructs object keys from the
  content hash, never from user-supplied URIs.  Path traversal is impossible.
- Artifacts are stored as inert blobs, never executed.

Configuration (environment variables):
- ``S3_ENDPOINT_URL``: S3 endpoint (default: ``http://localhost:9000``)
- ``S3_ACCESS_KEY``: Access key (default: ``tckdb``)
- ``S3_SECRET_KEY``: Secret key (default: ``tckdb_secret``)
- ``S3_BUCKET``: Bucket name (default: ``tckdb-artifacts``)
- ``S3_REGION``: Region (default: ``us-east-1``)
- ``S3_SEAWEEDFS_MASTER_URL``: Optional. The SeaweedFS master
  (e.g. ``http://seaweedfs:9333``), asked for its free space after an
  ``InternalError`` write refusal and by the ``/status`` headroom warning.
  Unset (the default) means no opinion; see
  :mod:`app.services.artifact_storage_seaweedfs`.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import time
from typing import IO, NoReturn

import boto3
import zstandard
from boto3.s3.transfer import TransferConfig
from botocore.exceptions import BotoCoreError, ClientError
from tckdb_schemas.coded_error import CodedValidationError
from tckdb_schemas.fragments.artifact import MAX_ARTIFACT_BYTES, MAX_TOTAL_UPLOAD_BYTES

from app.db.models.common import (
    ArtifactIntegrityFinding,
    ArtifactKind,
    ArtifactStorageEncoding,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def _env(key: str, default: str) -> str:
    """Read from environment (populated by dotenv from .env file).

    See ``.env.example`` for all available configuration variables.
    """
    return os.environ.get(key, default)


S3_ENDPOINT_URL = _env("S3_ENDPOINT_URL", "http://localhost:9000")
S3_ACCESS_KEY = _env("S3_ACCESS_KEY", "tckdb")
S3_SECRET_KEY = _env("S3_SECRET_KEY", "tckdb_secret")
S3_BUCKET = _env("S3_BUCKET", "tckdb-artifacts")
S3_REGION = _env("S3_REGION", "us-east-1")
#: Empty means "not a SeaweedFS TCKDB should ask about capacity": no request
#: is made and ``InternalError`` stays unclassified.
S3_SEAWEEDFS_MASTER_URL = _env("S3_SEAWEEDFS_MASTER_URL", "")

#: zstd level artifacts are compressed at for storage.
ZSTD_LEVEL = 19

#: Suffix of the object key an artifact is stored under when it is held zstd-compressed.
ZSTD_KEY_SUFFIX = ".zst"

# ``MAX_ARTIFACT_BYTES`` (64 MiB raw; its base64 form fits the 100 MB upload-route body limit) and
# ``MAX_TOTAL_UPLOAD_BYTES`` (200 MiB per request) come from the wire package, which also enforces them on zstd uploads.

#: Maximum base64-encoded length for a single artifact.  Rejects oversized
#: payloads BEFORE base64 decoding so a client cannot force the server to
#: allocate cap-sized memory by claiming a small ``bytes`` value while
#: sending a much larger ``content_base64`` string. Sized at the encoded
#: ceiling for ``MAX_ARTIFACT_BYTES`` plus padding slack.
MAX_ENCODED_ARTIFACT_LEN = ((MAX_ARTIFACT_BYTES + 2) // 3) * 4 + 4

#: Aggregate encoded-length cap for one upload request — same intent as
#: above, applied before any artifact in the batch is decoded.
MAX_TOTAL_ENCODED_UPLOAD_LEN = ((MAX_TOTAL_UPLOAD_BYTES + 2) // 3) * 4 + 4

# ---------------------------------------------------------------------------
# ESS output signatures — first ~4 KB of a legitimate log must contain one.
# ---------------------------------------------------------------------------

#: Map of ESS name → byte string that must appear in the first 4 KB.
OUTPUT_LOG_SIGNATURES: dict[str, bytes] = {
    "gaussian": b"Entering Gaussian System",
    "orca": b"O   R   C   A",
    "qchem": b"Q-Chem",
    "molpro": b"MOLPRO",
    "psi4": b"Psi4",
    "nwchem": b"Northwest Computational Chemistry Package",
    "turbomole": b"TURBOMOLE",
    "cfour": b"CFOUR",
    # xtb prints ``* xtb version 6.7.1 (...)`` under a boxed ``x T B`` banner.
    "xtb": b"xtb version",
}

#: How many bytes to inspect for signature detection.
_SIGNATURE_WINDOW = 4096

#: S3/MinIO error codes that mean "the store answered, and the object is
#: not there" — as opposed to "the store did not answer".
_MISSING_OBJECT_CODES = frozenset({"404", "NoSuchKey", "NotFound"})

#: S3/MinIO error codes that mean "the store answered, and it will not
#: accept this object because it has no room for it".
#:
#: The third fact this module can learn about a write, and the one that
#: had nowhere to go: everything that was not a missing object collapsed
#: into :class:`ArtifactStorageUnavailable` with no discriminator, which
#: the API reports as ``503 ... Retry later.`` A depositor uploading into
#: a full store was therefore told to do the one thing that cannot work —
#: retrying a full disk fails until an *operator* frees space.
#:
#: Provenance of each entry, because a code set assembled from
#: documentation is a code set that has never been seen on the wire:
#:
#: * ``XMinioStorageFull`` — **measured** against MinIO
#:   ``RELEASE.2025-09-07T16-13-09Z`` on a size-capped scratch volume.
#:   MinIO answers ``507`` with "Storage backend has reached its minimum
#:   free drive threshold."
#: * ``XMinioAdminBucketQuotaExceeded`` — **measured** against the same
#:   build with ``mc quota set --size`` on the bucket. MinIO answers
#:   ``400`` here, not 507, and enforces the quota asynchronously from its
#:   data-usage scanner, so the refusal begins a minute or two after the
#:   quota is actually passed.
#:
#:   That was correct and incomplete, and the missing half matters. The
#:   scanner period was measured at **60.0 s, dead steady**, and the
#:   **overshoot in bytes is unbounded**: with a 20 MiB hard quota, 60
#:   consecutive 1 MiB writes were **all 60 accepted — 3× the quota, zero
#:   refusals** — because the writes outran the scan. A bucket quota is a
#:   periodic sweep, not a write-path gate, so it does **not** protect the
#:   host disk from a fast depositor; only the drive's own free-space
#:   threshold (``XMinioStorageFull``, above) does that, and it is checked
#:   per write. Two consequences for anyone reasoning about capacity here:
#:   a quota is a budget that will be noticed, not a limit that will be
#:   enforced in time; and the scanner's usage figure must never be
#:   thresholded on, since at the instant of a genuine refusal
#:   ``usage + incoming > quota`` evaluated to
#:   ``19,922,944 + 1,048,576 = 20,971,520 > 20,971,520`` → **false**.
#:   :mod:`app.services.artifact_storage_headroom` therefore takes usage
#:   from TCKDB's own ledger and never from the scanner.
#: * ``QuotaExceeded``, ``InsufficientStorage``, ``XMinioStorageFullError``
#:   — **not provoked here**; documented spellings from other
#:   S3-compatible implementations (Ceph RGW uses ``QuotaExceeded``) and
#:   from adjacent MinIO releases. Carried because misclassifying a full
#:   store is the defect being repaired and an unrecognised spelling
#:   reproduces it exactly, while a false positive costs only a more
#:   accurate-sounding message on a store that answered something else.
#:
#: **SeaweedFS contributes no code here, deliberately.** Measured against
#: SeaweedFS ``4.47`` (``weed mini``, the default store TCKDB ships) on size-capped tmpfs
#: volumes, every way of running out of room
#: answers the same thing, ``InternalError`` at HTTP ``500`` with "We
#: encountered an internal error, please try again.":
#:
#: * all volume slots used (256 MiB volume, auto-sized slots; refused at
#:   192 MiB written, with 63 MiB of disk still free);
#: * the disk itself full (128 MiB volume, slots raised above what the
#:   disk holds; refused at 127 MiB, the server log reading "no space left
#:   on device");
#: * a bucket over quota. Writes past a quota are accepted until 4.47's own
#:   60 s sweep (or ``s3.bucket.quota.enforce -apply``) marks the bucket
#:   read-only; from then on every write, of any size, is refused, again as
#:   ``InternalError``/500. Unlike the other two, this one is readable over
#:   signed S3 (:func:`_store_reports_quota_exceeded`).
#:
#: ``InternalError`` is also SeaweedFS's answer to any internal failure,
#: so it does not mean "full", and admitting it would turn every transient
#: fault into "an operator must free space" plus a durable refusal on
#: ``/status``. So the code alone never classifies a SeaweedFS refusal.
#: Instead, when ``S3_SEAWEEDFS_MASTER_URL`` is set, an ``InternalError``
#: write refusal asks the store how much room it has
#: (:data:`_SECOND_OPINION_CODES`, :func:`_store_reports_no_room`) and is
#: classified full only if the store reports less room than the write
#: needed. With the variable unset, or the store not answering, it stays
#: unavailable (503, retry later).
#:
#: ``EntityTooLarge`` is deliberately **not** here, against the first
#: reading of this problem. It means "this object exceeds the store's
#: per-object ceiling", which is a fact about one object rather than about
#: capacity: the store has room, and the identical request will fail on an
#: empty store too. It is also unreachable from every TCKDB write path,
#: because :data:`MAX_ARTIFACT_BYTES` is far below any
#: S3-compatible single-``PUT`` ceiling, so admitting it would add an
#: untriggerable branch whose message ("free space") would be wrong on the
#: one configuration that could trigger it — a store deliberately capped
#: below the artifact cap, which is a deployment error and not a full disk.
_STORAGE_FULL_CODES = frozenset(
    {
        "XMinioStorageFull",
        "XMinioStorageFullError",
        "XMinioAdminBucketQuotaExceeded",
        "QuotaExceeded",
        "InsufficientStorage",
    }
)

#: Codes that do not say "full" on their own, but that a store answers
#: when it is full, so the store is asked for its room before the refusal is
#: classified. Only SeaweedFS's ``InternalError`` (measured: disk full,
#: volume slots exhausted and an enforced bucket quota all answer it), and
#: only when ``S3_SEAWEEDFS_MASTER_URL`` is set. Free disk and free slots
#: cannot see a bucket quota, so that is a separate question, asked after
#: this one finds no shortage of room: :data:`_QUOTA_SECOND_OPINION_CODES`.
_SECOND_OPINION_CODES = frozenset({"InternalError"})

#: Codes after which a SeaweedFS store is asked about an enforced bucket
#: quota (:func:`_store_reports_quota_exceeded`), read over signed S3.
#: ``InternalError`` only: it is what 4.47 answers for an enforced quota
#: (measured, HTTP 500, for a 1-MiB, 1-byte and 0-byte write alike).
#:
#: **``AccessDenied`` is deliberately not here.** On SeaweedFS it is never a
#: bad-credentials answer (a wrong secret is ``SignatureDoesNotMatch``, an
#: unknown key ``InvalidAccessKeyId``); a write ``AccessDenied`` comes from a
#: bucket policy, with credentials that read the quota fine. Measured: a
#: ``Deny s3:PutObject`` policy on ``deny/*`` in a bucket with room under its
#: quota was recorded full as a quota, which is 507, a degraded ``/status`` and
#: a refusal free space can never clear. 4.47 never answers a quota with 403.
#: Upstream maps a read-only bucket to 403, so **revisit this if a pinned image
#: starts answering 403 for an enforced quota**, and then distinguish a policy
#: denial from a quota before classifying.
_QUOTA_SECOND_OPINION_CODES = frozenset({"InternalError"})

#: The code a refusal explained by an enforced SeaweedFS quota is recorded
#: under. See :data:`app.services.artifact_storage_seaweedfs.QUOTA_EXCEEDED_CODE`.
_SEAWEEDFS_QUOTA_CODE = "SeaweedFSBucketQuotaExceeded"

# ---------------------------------------------------------------------------
# Kinds that must be valid UTF-8 text (no binary allowed).
# ---------------------------------------------------------------------------

_TEXT_KINDS = {
    ArtifactKind.output_log,
    ArtifactKind.input,
    ArtifactKind.formatted_checkpoint,
    # .hess (ORCA) and .fchk (Gaussian) Hessian sidecars are both ASCII text.
    ArtifactKind.hessian,
}

# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class ArtifactValidationError(CodedValidationError):
    """An artifact failed validation; carries a catalogue code and context."""

    def __init__(self, *, code: str, detail: str, context: dict | None = None) -> None:
        super().__init__(code, detail, context=context, message_prefix=False)


class ArtifactStorageUnavailable(Exception):
    """Raised when the object store cannot serve or accept a request.

    Distinct from :class:`ArtifactValidationError` so the API layer can
    map it to a 503 Service Unavailable response while validation
    failures stay 422.

    One type, three facts. The type is deliberately not split, so every
    opportunistic ``except ArtifactStorageUnavailable`` in the codebase
    keeps catching all of them; the discriminators below are read by the
    handler in :mod:`app.api.errors`, which is the only place that has to
    tell them apart.

    :param missing: ``True`` when the store answered and said the object
        is *not there*, as opposed to not answering at all. Both were 503
        to a client until the two were split; they are opposite facts for
        custody — an
        unreachable store says nothing about the object, while a store
        that reports ``NoSuchKey`` for a digest a row still references is
        a break TCKDB should record.
    :param full: ``True`` when the store answered and refused the *write*
        for want of room — out of space, or over a bucket quota. See
        :data:`_STORAGE_FULL_CODES`. This is the fact that had no
        spelling: it landed in the residue with genuine outages and was
        reported as ``503 ... Retry later.``, which is advice no depositor
        can act on, because only an operator freeing space can clear it.
        Mutually exclusive with ``missing`` — one is a read fact, the
        other a write fact.
    :param s3_code: The store's own error code, when there was one. Kept
        as a field rather than only inside the message because
        :func:`record_storage_full_observation` reports it to operators on
        ``/status``, and re-parsing it out of an f-string is the fragility
        :class:`ArtifactIntegrityError` already exists to avoid.
    """

    def __init__(
        self,
        message: str,
        *,
        missing: bool = False,
        full: bool = False,
        s3_code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.missing = missing
        self.full = full
        self.s3_code = s3_code


class ArtifactIntegrityError(Exception):
    """Raised when stored bytes no longer match their persisted digest/size.

    Carries the comparison as *fields*, not only in the message. The
    caller's job is to write a durable record of what was expected and
    what was found (see :mod:`app.services.artifact_integrity`), and
    re-parsing that out of an f-string would be the same class of
    fragility the scientific check register exists to prevent.

    :param finding: Which of the three observations this is.
    :param sha256: The content-addressed key — what the object should
        hash to.
    :param observed_sha256: What the retrieved bytes actually hash to.
        ``None`` only when nothing was retrieved.
    :param expected_bytes: Persisted byte count, when the caller knew one.
    :param observed_bytes: Length of what was retrieved.
    :param encoding: How the object that was read is stored. When it is
        ``zstd`` and the object would not decompress, ``observed_sha256``
        is the digest of the stored bytes.
    """

    def __init__(
        self,
        message: str,
        *,
        finding: ArtifactIntegrityFinding,
        sha256: str,
        observed_sha256: str | None = None,
        expected_bytes: int | None = None,
        observed_bytes: int | None = None,
        encoding: ArtifactStorageEncoding = ArtifactStorageEncoding.identity,
    ) -> None:
        super().__init__(message)
        self.finding = finding
        self.sha256 = sha256
        self.observed_sha256 = observed_sha256
        self.expected_bytes = expected_bytes
        self.observed_bytes = observed_bytes
        self.encoding = encoding


# ---------------------------------------------------------------------------
# "The store has no room" — classification, and the observation record
# ---------------------------------------------------------------------------


def _error_code(exc: ClientError) -> str:
    """The store's own error code from a botocore ``ClientError``."""
    return str(exc.response.get("Error", {}).get("Code", ""))


# "The store has no room" was, until this change, a module global in this
# file: a ``StorageFullObservation`` dataclass behind a lock. It is now a
# row in ``artifact_storage_capacity_event``, because a restart forgot the
# global and ``/status`` reported healthy until the next upload failed.
#
# Why the observation is still the signal, rather than a probe. Measured
# against MinIO ``RELEASE.2025-09-07T16-13-09Z`` on a volume filled to its
# free-space threshold:
#
# * ``head_bucket`` -- the probe ``/status`` performs -- returns **200**.
# * ``list_objects``, ``head_object`` and ``get_object`` all succeed. A
#   full store serves reads perfectly.
# * a **1-byte** ``put_object`` also **succeeds**, on the same store that
#   refuses a 4 MiB one. MinIO's threshold check is sized against the
#   incoming object, so a cheap synthetic write probe would report healthy
#   on a store with no room for any real artifact.
#
# The last point is why the refused *size* is recorded and why "clear it
# when a write succeeds" is wrong; see
# :mod:`app.services.artifact_storage_capacity`, which owns that rule.
#
# The write path remains the **authoritative** signal: it is store-
# agnostic, it is correctly sized by construction, and it is the only
# thing that can see a bucket-quota refusal. ``/status`` additionally
# consults MinIO's admin API for free space, which detects *recovery*
# without waiting for a depositor -- see
# :mod:`app.services.artifact_storage_admin` -- but that supplements this
# and never replaces it.
#
# One limit is unchanged: **onset needs one upload attempt to fire.** A
# store that fills while TCKDB is idle reads healthy until the next
# depositor arrives. That depositor now gets a correct answer (507) *and*
# trips this, so at most one upload is spent finding out.


#: The whole extra latency a refusal may pay for the SeaweedFS second
#: opinions, room and quota together. They run one after the other under this
#: one budget (each is handed what is left), so a refusal waits at most this
#: long, not the sum of two separate ones.
_PROBE_BUDGET_SECONDS = 4.0


def _probe_budget_left(ends_at: float) -> float:
    return ends_at - time.monotonic()


def _store_reports_no_room(
    attempted_bytes: int | None, bucket: str, ends_at: float
) -> str | None:
    """Ask a SeaweedFS store whether it is out of room; a sentence if so.

    ``None`` means the refusal stays unclassified: the variable is unset,
    the store did not answer, or it reports enough room for this write (a
    fault, then, not a full store). Never raises -- a probe that failed
    must leave the upload's own failure exactly as it was.
    """
    if not S3_SEAWEEDFS_MASTER_URL:
        return None
    try:
        from app.services import artifact_storage_seaweedfs as seaweedfs

        left = _probe_budget_left(ends_at)
        if left <= 0:
            return None
        capacity = seaweedfs.report_capacity(
            master_url=S3_SEAWEEDFS_MASTER_URL, bucket=bucket, deadline=left
        )
        if not seaweedfs.refusal_is_full(capacity, attempted_bytes):
            return None
        assert capacity is not None  # refusal_is_full is False on None
        return (
            f"SeaweedFS reports {capacity.room_bytes} bytes of room, limited "
            f"by {capacity.limiting_arm} (disk free {capacity.disk_free_bytes}, "
            f"{capacity.disk_room_bytes} usable above the 1% minimum"
            f"{', BELOW the minimum: every volume is read-only' if capacity.below_min_free else ''}; "
            f"volume slots {capacity.free_slots}/{capacity.max_slots} free with "
            f"{capacity.slot_room_bytes} bytes of room at a "
            f"{capacity.volume_size_limit_bytes}-byte volume size limit)"
        )
    except Exception as exc:
        logger.warning(
            "SeaweedFS capacity check after a refused write failed (%r); "
            "the refusal stays unclassified",
            exc,
        )
        return None


def _store_reports_quota_exceeded(
    attempted_bytes: int | None, bucket: str, ends_at: float
) -> str | None:
    """Ask a SeaweedFS store whether an enforced bucket quota explains a refusal.

    A sentence if so, ``None`` otherwise (unset variable, no quota, room left
    under it, no answer, or a shape not measured). Two signed ``GET``s with
    the credentials TCKDB writes with, so nothing is mutated and no new
    access is opened. Never raises, for the same reason
    :func:`_store_reports_no_room` does not.

    **This is an approximation, and the sentence says so.** ``Available`` is
    the quota less the *gross* volume size, while the enforcer compares the
    *logical* size. Deleted objects keep their bytes until the volume is
    vacuumed, and ``weed mini`` never vacuums a volume under 30 % garbage, so a
    bucket near its quota can read ``Available 0`` for as long as that lasts
    (measured over five minutes, with 1 MiB writes succeeding throughout), and
    an unrelated ``InternalError`` in that band is then recorded as a quota.
    Nothing cheap over S3 separates the two numbers (see
    :mod:`app.services.artifact_storage_seaweedfs`), so the row carries the
    numbers and the caveat instead.
    """
    if not S3_SEAWEEDFS_MASTER_URL:
        return None
    try:
        from app.services import artifact_storage_seaweedfs as seaweedfs

        left = _probe_budget_left(ends_at)
        if left <= 0:
            return None
        quota = seaweedfs.report_quota(
            endpoint_url=S3_ENDPOINT_URL,
            access_key=S3_ACCESS_KEY,
            secret_key=S3_SECRET_KEY,
            region=S3_REGION,
            bucket=bucket,
            deadline=left,
        )
        if not seaweedfs.refusal_is_over_quota(quota, attempted_bytes):
            return None
        assert quota is not None  # refusal_is_over_quota is False on None
        return (
            f"SeaweedFS reports a {quota.quota_bytes}-byte bucket quota with "
            f"{quota.available_bytes} bytes available ({quota.used_bytes} used, "
            f"by gross volume size). Approximation: the store enforces on "
            f"logical size, so deletions that have not been vacuumed can make "
            f"a bucket near its quota read as full; if writes of this size "
            f"succeed elsewhere, vacuum the volume or compare "
            f"`s3.bucket.list` before raising the quota"
        )
    except Exception as exc:
        logger.warning(
            "SeaweedFS quota check after a refused write failed (%r); "
            "the refusal stays unclassified",
            exc,
        )
        return None


def _raise_write_refusal(
    exc: ClientError,
    *,
    what: str,
    sha256: str,
    attempted_bytes: int | None = None,
    bucket: str | None = None,
    session_factory=None,
) -> NoReturn:
    """Turn a refused *write* into the one typed exception, classified.

    Shared by every arm that attempts to put bytes into the store — the
    upload ``put_object`` and the reclaim/restore ``copy_object`` — so a
    full store is recognised wherever it is met rather than at whichever
    site happened to be edited. Always raises.

    ``session_factory`` is threaded through to the capacity log so a test
    can bind the observation to its own transaction; in production it is
    ``None`` and the log opens a session of its own.
    """
    code = _error_code(exc)
    full = code in _STORAGE_FULL_CODES
    detail = f"{what} for sha={sha256}: {exc}"
    # The bucket that refused, which is the one whose room and quota matter;
    # the configured one only when the caller did not say.
    bucket = bucket or S3_BUCKET
    ends_at = time.monotonic() + _PROBE_BUDGET_SECONDS
    if not full and code in _SECOND_OPINION_CODES:
        room = _store_reports_no_room(attempted_bytes, bucket, ends_at)
        if room is not None:
            full = True
            detail = f"{detail}; {room}"
    if not full and code in _QUOTA_SECOND_OPINION_CODES:
        quota = _store_reports_quota_exceeded(attempted_bytes, bucket, ends_at)
        if quota is not None:
            full = True
            detail = f"{detail}; {quota}"
            # Recorded under TCKDB's own quota code, not the store's vague
            # one: a quota refusal is answerable only by a write or an
            # operator, never by a free-space report (see
            # ``artifact_storage_capacity._QUOTA_CODES``). The store's code
            # stays in ``detail``.
            code = _SEAWEEDFS_QUOTA_CODE
    if full:
        # Lazy import: the capacity log reaches for the app's session
        # factory, and this module must stay importable without it.
        from app.services.artifact_storage_capacity import record_refusal

        record_refusal(
            s3_code=code,
            attempted_bytes=attempted_bytes,
            detail=detail,
            session_factory=session_factory,
        )
    raise ArtifactStorageUnavailable(
        f"{what} for sha={sha256}: {code or type(exc).__name__}",
        full=full,
        s3_code=code or None,
    ) from exc


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def validate_artifact(
    content: bytes,
    kind: ArtifactKind,
    *,
    declared_sha256: str | None = None,
    declared_bytes: int | None = None,
) -> str:
    """Validate artifact content and return its SHA-256 hash.

    :param content: Raw file content.
    :param kind: Declared artifact kind.
    :param declared_sha256: Optional SHA-256 declared by the uploader.
    :param declared_bytes: Optional file size declared by the uploader.
    :returns: Computed SHA-256 hex digest.
    :raises ArtifactValidationError: On any validation failure.
    """
    # -- Size check --
    if len(content) > MAX_ARTIFACT_BYTES:
        raise ArtifactValidationError(
            code="artifact_too_large",
            detail=(
                f"Artifact exceeds maximum size: {len(content):,} bytes "
                f"(limit: {MAX_ARTIFACT_BYTES:,} bytes)."
            ),
            context={"size_bytes": len(content), "limit_bytes": MAX_ARTIFACT_BYTES},
        )

    if len(content) == 0:
        raise ArtifactValidationError(code="artifact_empty", detail="Artifact is empty (0 bytes).")

    # -- Integrity check --
    computed_sha = hashlib.sha256(content).hexdigest()

    if declared_sha256 is not None and computed_sha != declared_sha256:
        raise ArtifactValidationError(
            code="artifact_sha256_mismatch",
            detail=f"SHA-256 mismatch: declared {declared_sha256}, computed {computed_sha}.",
            context={"declared_sha256": declared_sha256, "computed_sha256": computed_sha},
        )

    if declared_bytes is not None and len(content) != declared_bytes:
        raise ArtifactValidationError(
            code="artifact_size_mismatch",
            detail=f"Size mismatch: declared {declared_bytes:,} bytes, actual {len(content):,} bytes.",
            context={"declared_bytes": declared_bytes, "actual_bytes": len(content)},
        )

    # -- Text check for text-expected kinds --
    if kind in _TEXT_KINDS:
        try:
            content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ArtifactValidationError(
                code="artifact_not_utf8_text",
                detail=(
                    f"Artifact kind '{kind.value}' must be valid UTF-8 text, "
                    f"but the content contains invalid byte sequences."
                ),
                context={"artifact_kind": kind.value},
            ) from exc

    # -- Output log signature check --
    if kind == ArtifactKind.output_log:
        _validate_output_log_signature(content)

    return computed_sha


def _validate_output_log_signature(content: bytes) -> None:
    """Verify that an output_log artifact contains a recognized ESS header."""
    head = content[:_SIGNATURE_WINDOW]
    for _ess_name, signature in OUTPUT_LOG_SIGNATURES.items():
        if signature in head:
            return

    known = ", ".join(sorted(OUTPUT_LOG_SIGNATURES))
    raise ArtifactValidationError(
        code="output_log_signature_unrecognized",
        detail=(
            f"Output log does not match any known ESS signature in the "
            f"first {_SIGNATURE_WINDOW} bytes. Supported: {known}. "
            f"If this is a valid output file from a supported ESS, the "
            f"signature detection may need updating."
        ),
        context={"supported": sorted(OUTPUT_LOG_SIGNATURES), "window_bytes": _SIGNATURE_WINDOW},
    )


def validate_total_upload_size(artifacts_bytes: list[int]) -> None:
    """Check that the total size of all artifacts in one request is within limits.

    :param artifacts_bytes: List of individual artifact sizes.
    :raises ArtifactValidationError: If total exceeds MAX_TOTAL_UPLOAD_BYTES.
    """
    total = sum(artifacts_bytes)
    if total > MAX_TOTAL_UPLOAD_BYTES:
        raise ArtifactValidationError(
            code="artifact_total_size_too_large",
            detail=f"Total artifact upload size {total:,} bytes exceeds limit of {MAX_TOTAL_UPLOAD_BYTES:,} bytes.",
            context={"total_bytes": total, "limit_bytes": MAX_TOTAL_UPLOAD_BYTES},
        )


def validate_encoded_lengths(encoded_lengths: list[int]) -> None:
    """Reject oversized base64 payloads BEFORE any decode allocation.

    Takes the encoded ``len(content_base64)`` for each artifact in the
    batch and enforces both per-artifact and aggregate caps. This runs
    against client-provided strings only, so it is cheap and safe to call
    before allocating decoded buffers — the ``bytes`` field on the
    upload schema is *not* trusted at this stage.
    """
    for i, encoded_len in enumerate(encoded_lengths):
        if encoded_len > MAX_ENCODED_ARTIFACT_LEN:
            raise ArtifactValidationError(
                code="artifact_encoded_payload_too_large",
                detail=(
                    f"Artifact {i} encoded payload is {encoded_len:,} chars; "
                    f"limit is {MAX_ENCODED_ARTIFACT_LEN:,} chars."
                ),
                context={"artifact_index": i, "encoded_chars": encoded_len, "limit_chars": MAX_ENCODED_ARTIFACT_LEN},
            )
    total = sum(encoded_lengths)
    if total > MAX_TOTAL_ENCODED_UPLOAD_LEN:
        raise ArtifactValidationError(
            code="artifact_total_encoded_payload_too_large",
            detail=(
                f"Total encoded artifact payload is {total:,} chars; "
                f"limit is {MAX_TOTAL_ENCODED_UPLOAD_LEN:,} chars."
            ),
            context={"total_chars": total, "limit_chars": MAX_TOTAL_ENCODED_UPLOAD_LEN},
        )


# ---------------------------------------------------------------------------
# S3 client
# ---------------------------------------------------------------------------


def _get_s3_client(config=None):
    """Create a boto3 S3 client configured for MinIO or AWS S3.

    :param config: Optional :class:`botocore.config.Config`. Callers that
        must not block on a dead endpoint -- the ``/status`` storage probe
        in :mod:`app.api.routes.health` -- pass a short-timeout config here
        instead of building a second client of their own. Endpoint,
        credentials, and region stay owned by this module, so the probe can
        never disagree with the write path about *which* object store it is
        talking to. A health check that reaches a different endpoint than
        the uploads do is worse than no health check at all.
    """
    return build_s3_client(
        endpoint_url=S3_ENDPOINT_URL,
        access_key=S3_ACCESS_KEY,
        secret_key=S3_SECRET_KEY,
        region=S3_REGION,
        config=config,
    )


def build_s3_client(
    *,
    endpoint_url: str,
    access_key: str,
    secret_key: str,
    region: str,
    config=None,
):
    """A boto3 S3 client for an explicitly named store.

    :func:`_get_s3_client` is this with the app's own ``S3_*`` settings.
    The one caller that needs a *different* store is the MinIO-to-SeaweedFS
    copy (``backend/scripts/ops/migrate_object_store.py``), which talks to
    the configured store and a destination at once; it builds the second
    client here so both are constructed the same way.
    """
    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name=region,
        config=config,
    )


def _ensure_bucket(client) -> None:
    """Create the artifacts bucket if it doesn't exist."""
    try:
        client.head_bucket(Bucket=S3_BUCKET)
    except ClientError:
        client.create_bucket(Bucket=S3_BUCKET)


# ---------------------------------------------------------------------------
# Content-addressed S3 storage
# ---------------------------------------------------------------------------


def content_addressed_key(sha256: str) -> str:
    """Compute the S3 object key for an artifact by its SHA-256 hash.

    Layout: ``{sha256[:2]}/{sha256}``

    The two-character prefix prevents hot-partition issues on S3.
    """
    return f"{sha256[:2]}/{sha256}"


def stored_object_key(sha256: str, encoding: ArtifactStorageEncoding) -> str:
    """The object key an artifact is held under for a given encoding.

    ``identity`` is :func:`content_addressed_key`; ``zstd`` adds :data:`ZSTD_KEY_SUFFIX`, so both can exist at once
    while an object is being converted.
    """
    key = content_addressed_key(sha256)
    return key + ZSTD_KEY_SUFFIX if encoding is ArtifactStorageEncoding.zstd else key


def store_artifact(
    content: bytes,
    sha256: str,
    *,
    client=None,
    bucket: str | None = None,
    session_factory=None,
) -> str:
    """Upload artifact content to S3/MinIO.

    If an object with the same SHA-256 key already exists, this is a no-op
    (content-addressed dedup).

    :param content: Validated file content.
    :param sha256: Pre-computed SHA-256 hex digest (from validate_artifact).
    :param client: Optional pre-created boto3 S3 client (for testing).
    :param bucket: Optional bucket name override (for testing).
    :param session_factory: Optional session factory for the capacity log,
        which records what this write was told. Production passes nothing
        and the log opens its own transaction — the refusal has to survive
        the rollback of the request that discovered it.
    :returns: The S3 URI (``s3://bucket/key``).
    """
    if client is None:
        client = _get_s3_client()
    bucket = bucket or S3_BUCKET

    # Every arm below turns a botocore failure into the one typed exception
    # the rest of the code contracts on. ``BotoCoreError`` matters as much as
    # ``ClientError`` and is a separate hierarchy: ``EndpointConnectionError``
    # -- a dead object store, the most ordinary outage there is -- descends
    # only from the former. Most callers reach this through
    # ``_store_and_record``, whose broad ``except`` hid the gap; a *direct*
    # caller such as archive restore saw the raw botocore exception instead,
    # which is the shape that produced an undiagnosable 503 once already.
    try:
        _ensure_bucket(client)
    except BotoCoreError as exc:
        raise ArtifactStorageUnavailable(
            f"Artifact storage is unreachable: {type(exc).__name__}: {exc}"
        ) from exc
    except ClientError as exc:
        # ``_ensure_bucket`` swallows a ``ClientError`` from ``head_bucket``
        # and then calls ``create_bucket``, whose own ``ClientError`` has
        # nothing catching it. Without this arm a raw botocore exception
        # escapes ``store_artifact`` — the same shape the ``BotoCoreError``
        # arm above was added for, and invisible for the same reason: most
        # callers arrive through ``_store_and_record``, whose broad
        # ``except`` relabels anything, while a direct caller such as
        # archive restore sees the raw exception sail past every
        # ``except ArtifactStorageUnavailable`` downstream.
        _raise_write_refusal(
            exc,
            what="Artifact storage bucket check failed",
            sha256=sha256,
            bucket=bucket,
            attempted_bytes=len(content),
            session_factory=session_factory,
        )

    key = content_addressed_key(sha256)

    # A HEAD hit is not enough evidence that the stored bytes are sound:
    # verify an existing content-addressed object before attaching another
    # database row to the shared key.
    try:
        client.head_object(Bucket=bucket, Key=key)
        load_artifact_bytes(
            sha256,
            encoding=ArtifactStorageEncoding.identity,
            expected_bytes=len(content),
            client=client,
            bucket=bucket,
        )
        return f"s3://{bucket}/{key}"
    except ClientError as exc:
        code = str(exc.response.get("Error", {}).get("Code", ""))
        if code not in _MISSING_OBJECT_CODES:
            raise ArtifactStorageUnavailable(
                f"Artifact storage HEAD failed for sha={sha256}: "
                f"{code or type(exc).__name__}"
            ) from exc
    except BotoCoreError as exc:
        raise ArtifactStorageUnavailable(
            f"Artifact storage HEAD failed for sha={sha256}: "
            f"{type(exc).__name__}: {exc}"
        ) from exc

    try:
        client.put_object(
            Bucket=bucket,
            Key=key,
            Body=content,
            ContentType="application/octet-stream",
        )
    except ClientError as exc:
        # The one arm a full store reaches. "The store has no room" and
        # "the store is down" must not carry the same retry advice.
        _raise_write_refusal(
            exc,
            what="Artifact storage write failed",
            sha256=sha256,
            bucket=bucket,
            attempted_bytes=len(content),
            session_factory=session_factory,
        )
    except BotoCoreError as exc:
        raise ArtifactStorageUnavailable(
            f"Artifact storage write failed for sha={sha256}: "
            f"{type(exc).__name__}: {exc}"
        ) from exc

    # A write landed. Whether that *answers* an outstanding refusal is not
    # this module's call to make: a 1-byte write succeeds on a store that
    # refuses 8 MiB, so the size is reported and the capacity log decides.
    # Only here -- the dedup return above is a read, and proves nothing
    # whatever about the store's capacity to accept bytes.
    from app.services.artifact_storage_capacity import note_successful_write

    note_successful_write(
        accepted_bytes=len(content), session_factory=session_factory
    )
    return f"s3://{bucket}/{key}"


def _decoded_body(
    stored: bytes,
    *,
    sha256: str,
    encoding: ArtifactStorageEncoding,
    expected_bytes: int | None,
) -> bytes:
    """The raw content held by a stored object; the only place stored bytes are decoded.

    A zstd object that will not decompress, or that decompresses past the size it may have, is reported as a digest
    mismatch carrying the digest of what was stored and no byte count, since nothing was decoded to count.
    """
    if encoding is ArtifactStorageEncoding.identity:
        return stored
    limit = (expected_bytes if expected_bytes is not None else MAX_ARTIFACT_BYTES) + 1
    try:
        # ``max_output_size`` is ignored for a frame that declares its size, so the declared size is checked first.
        declared = zstandard.frame_content_size(stored)
        if declared > limit:
            raise zstandard.ZstdError(f"the frame declares {declared} bytes, more than the {limit - 1} allowed")
        return zstandard.ZstdDecompressor().decompress(stored, max_output_size=limit)
    except zstandard.ZstdError as exc:
        raise ArtifactIntegrityError(
            f"Artifact digest verification failed for sha={sha256}: "
            f"the stored object does not decompress ({exc}).",
            finding=ArtifactIntegrityFinding.digest_mismatch,
            sha256=sha256,
            observed_sha256=hashlib.sha256(stored).hexdigest(),
            expected_bytes=expected_bytes,
            observed_bytes=None,
            encoding=encoding,
        ) from exc


def load_artifact_bytes(
    sha256: str,
    *,
    encoding: ArtifactStorageEncoding,
    expected_bytes: int | None = None,
    client=None,
    bucket: str | None = None,
) -> bytes:
    """Read and verify previously stored artifact bytes by SHA-256.

    Used by paths that need the file content after it has already left
    the upload pipeline — notably the calculation-parameter backfill and
    approved scientific download. The upload hook never calls this; it works
    from the decoded bytes already in memory to avoid a round-trip.

    Always returns the raw content, whatever the stored encoding, verified
    against the digest and, when given, the byte count.

    :param encoding: The artifact row's ``storage_encoding``; it names the
        object key tried first, and nothing is inferred from the bytes. When
        that key is absent the other encoding's key is tried, since the row may
        have been switched after the caller read it.
    :param expected_bytes: Optional persisted byte count to verify on read.
    :raises ArtifactStorageUnavailable: When the object cannot be read
        (missing key, network error, etc.). Callers in opportunistic
        contexts should catch this.
    :raises ArtifactIntegrityError: When retrieved content does not match the
        content-addressed digest or persisted byte count.
    """
    if client is None:
        client = _get_s3_client()
    bucket = bucket or S3_BUCKET
    other = (
        ArtifactStorageEncoding.zstd
        if encoding is ArtifactStorageEncoding.identity
        else ArtifactStorageEncoding.identity
    )
    # A conversion may switch the row and delete the old object between the caller's read of the row and this
    # fetch, so a missing key is retried under the other encoding's key; the digest check below still decides.
    for attempt, candidate in enumerate((encoding, other)):
        try:
            response = client.get_object(Bucket=bucket, Key=stored_object_key(sha256, candidate))
            stored = response["Body"].read()
            encoding = candidate
            break
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            missing = code in _MISSING_OBJECT_CODES
            if missing and attempt == 0:
                continue
            raise ArtifactStorageUnavailable(
                f"Artifact storage read failed for sha={sha256}: "
                f"{type(exc).__name__}: {exc}",
                missing=missing,
            ) from exc
        except BotoCoreError as exc:
            # Not a ``ClientError``: ``EndpointConnectionError`` and friends
            # descend from ``BotoCoreError`` only. Without this arm a real
            # storage outage escaped this function raw, sailed past every
            # ``except ArtifactStorageUnavailable`` handler downstream, and
            # surfaced as an unexplained 500 on the download route — the
            # opposite of the 503 that route documents.
            raise ArtifactStorageUnavailable(
                f"Artifact storage read failed for sha={sha256}: "
                f"{type(exc).__name__}: {exc}"
            ) from exc

    content = _decoded_body(
        stored, sha256=sha256, encoding=encoding, expected_bytes=expected_bytes
    )
    computed_sha256 = hashlib.sha256(content).hexdigest()
    if not hmac.compare_digest(computed_sha256, sha256):
        raise ArtifactIntegrityError(
            f"Artifact digest verification failed for sha={sha256}: "
            f"retrieved sha={computed_sha256}.",
            finding=ArtifactIntegrityFinding.digest_mismatch,
            sha256=sha256,
            observed_sha256=computed_sha256,
            expected_bytes=expected_bytes,
            observed_bytes=len(content),
            encoding=encoding,
        )
    if expected_bytes is not None and len(content) != expected_bytes:
        raise ArtifactIntegrityError(
            f"Artifact size verification failed for sha={sha256}: "
            f"expected {expected_bytes} bytes, retrieved {len(content)}.",
            finding=ArtifactIntegrityFinding.size_mismatch,
            sha256=sha256,
            observed_sha256=computed_sha256,
            expected_bytes=expected_bytes,
            observed_bytes=len(content),
            encoding=encoding,
        )
    # Every reader's bytes leave here, verified and decoded.
    return content


def put_stored_object(
    fileobj: IO[bytes],
    sha256: str,
    *,
    encoding: ArtifactStorageEncoding,
    size: int,
    client=None,
    bucket: str | None = None,
    session_factory=None,
) -> str:
    """Stream an object into the store under its ``(sha256, encoding)`` key.

    For writers that hold the content in a file rather than in memory. A refusal is classified like any other write
    refusal, with ``size`` as the attempted bytes. Returns the key.
    """
    if client is None:
        client = _get_s3_client()
    bucket = bucket or S3_BUCKET
    key = stored_object_key(sha256, encoding)
    try:
        client.upload_fileobj(
            fileobj,
            bucket,
            key,
            ExtraArgs={"ContentType": "application/octet-stream"},
            Config=_STREAM_TRANSFER,
        )
    except ClientError as exc:
        _raise_write_refusal(
            exc,
            what="Artifact storage write failed",
            sha256=sha256,
            bucket=bucket,
            attempted_bytes=size,
            session_factory=session_factory,
        )
    except BotoCoreError as exc:
        raise ArtifactStorageUnavailable(
            f"Artifact storage write failed for sha={sha256}: "
            f"{type(exc).__name__}: {exc}"
        ) from exc
    from app.services.artifact_storage_capacity import note_successful_write

    note_successful_write(accepted_bytes=size, session_factory=session_factory)
    return key


_STREAM_CHUNK_BYTES = 8 * 1024 * 1024

#: Multipart above one chunk, at most four chunks buffered while streaming.
_STREAM_TRANSFER = TransferConfig(
    multipart_threshold=_STREAM_CHUNK_BYTES,
    multipart_chunksize=_STREAM_CHUNK_BYTES,
    max_concurrency=2,
)
_STREAM_TRANSFER.max_in_memory_upload_chunks = 4


def head_artifact_object(
    sha256: str,
    *,
    encoding: ArtifactStorageEncoding,
    client=None,
    bucket: str | None = None,
) -> dict[str, object] | None:
    """Return the store's own metadata for an object, or ``None``.

    A metadata-only probe (``HEAD``), used by the integrity recorder to
    capture what the store says about an object *at the moment a break
    was observed*. Cheap by design: it must not re-download a body on a
    path that has already failed once.

    The three keys that matter are ``LastModified``, ``ETag`` and
    ``ContentLength``, and they are what separates "the object was
    overwritten after we wrote it" from "we never stored what we said we
    did" from "the store handed back the wrong bytes on this read". See
    :class:`~app.db.models.calculation.ArtifactIntegrityEvent`.

    Returns ``None`` rather than raising: the recorder must still write
    its row when the store cannot even be asked for metadata. A missing
    discriminator is a gap in the record; a raised exception here would
    be a missing record.
    """
    if client is None:
        client = _get_s3_client()
    bucket = bucket or S3_BUCKET
    try:
        return client.head_object(Bucket=bucket, Key=stored_object_key(sha256, encoding))
    except ClientError:
        return None
    except Exception:  # pragma: no cover - defensive; probe must never raise
        return None


def delete_artifact_object(
    sha256: str,
    *,
    encoding: ArtifactStorageEncoding,
    client=None,
    bucket: str | None = None,
) -> None:
    """Delete an object previously written by :func:`store_artifact`.

    The second half of :func:`hold_artifact_object`, and nothing else may
    call it. Upload failure paths in particular must not: a
    content-addressed key can already be shared by committed rows or by a
    concurrent transaction, so "the upload I was doing failed" is not
    evidence that the object is unreferenced.
    """
    if client is None:
        client = _get_s3_client()
    bucket = bucket or S3_BUCKET
    key = stored_object_key(sha256, encoding)
    try:
        client.delete_object(Bucket=bucket, Key=key)
    except ClientError:
        pass


#: Where reclaimed objects wait. Deliberately outside the two-hex-character
#: content-addressed layout, so a held object can never be found by
#: :func:`content_addressed_key` and therefore can never be deduplicated
#: against or served.
RECLAIM_HOLD_PREFIX = "reclaimed/"


def reclaim_hold_key(sha256: str, encoding: ArtifactStorageEncoding) -> str:
    """The key an unreferenced object is moved to, never deleted from."""
    suffix = ZSTD_KEY_SUFFIX if encoding is ArtifactStorageEncoding.zstd else ""
    return f"{RECLAIM_HOLD_PREFIX}{sha256}{suffix}"


def _object_bytes(client, bucket: str, key: str) -> int | None:
    """The size of the object a refused server-side copy was copying.

    Asked only after the copy was refused, so a healthy sweep pays nothing.
    A copy writes as many bytes as its source holds, and without that size a
    refusal on a store with *some* room left (a full disk, measured) could
    not be told apart from a fault. ``None`` on any failure: the refusal is
    then classified exactly as before.
    """
    try:
        length = client.head_object(Bucket=bucket, Key=key).get("ContentLength")
    except Exception:
        return None
    return length if isinstance(length, int) and not isinstance(length, bool) else None


def hold_artifact_object(
    sha256: str,
    *,
    encoding: ArtifactStorageEncoding,
    client=None,
    bucket: str | None = None,
) -> bool:
    """Move an unreferenced object out of the content-addressed namespace.

    Copy first, delete second, and never the other way round. The point is
    that reclaiming an orphan must not be able to destroy bytes: if the
    caller's "nothing references this" turns out to have been wrong -- a
    row committed a moment later, an upload that deduplicated against the
    key between the check and the move -- the object is still there, under
    a name an operator can put back. What the move *does* accomplish is
    that the digest stops being deduplicable, so a later upload of the same
    bytes repopulates the content-addressed key rather than pointing at
    this copy. It does not make the move atomic with respect to an upload
    already in flight: one that deduplicated against the object seconds
    ago can still commit its row afterwards, which is what
    :func:`restore_held_object` exists to undo.

    Returns ``False`` when the object was not there to move, which is the
    normal outcome of two sweeps racing each other.
    """
    if client is None:
        client = _get_s3_client()
    bucket = bucket or S3_BUCKET
    source = stored_object_key(sha256, encoding)
    try:
        client.copy_object(
            Bucket=bucket,
            Key=reclaim_hold_key(sha256, encoding),
            CopySource={"Bucket": bucket, "Key": source},
        )
    except ClientError as exc:
        code = _error_code(exc)
        if code in _MISSING_OBJECT_CODES:
            return False
        # A server-side copy is a write, and a full store refuses it —
        # measured, ``XMinioStorageFull`` at 507 on ``copy_object`` as much
        # as on ``put_object``. The reclaim sweep is exactly the tool an
        # operator reaches for when the store is full, so it is the worst
        # place to report "unavailable, retry".
        _raise_write_refusal(
            exc,
            what="Artifact storage copy failed",
            sha256=sha256,
            bucket=bucket,
            attempted_bytes=_object_bytes(client, bucket, source),
        )
    except BotoCoreError as exc:
        raise ArtifactStorageUnavailable(
            f"Artifact storage copy failed for sha={sha256}: "
            f"{type(exc).__name__}: {exc}"
        ) from exc
    delete_artifact_object(sha256, encoding=encoding, client=client, bucket=bucket)
    return True


def restore_held_object(
    sha256: str,
    *,
    encoding: ArtifactStorageEncoding,
    client=None,
    bucket: str | None = None,
) -> bool:
    """Put a held object back at its content-addressed key.

    The inverse of :func:`hold_artifact_object`, and the reason that one
    is a move rather than a delete. The reclaim sweep cannot see an
    upload that deduplicated against an object seconds before it was
    held, so a committed row can end up pointing at a digest whose object
    is in the hold; this is how that is undone, and it is why the cost of
    that race is a manual step rather than lost bytes.

    Callers must check that the content-addressed key is free first --
    an occupied key means somebody re-uploaded the same bytes, and that
    copy is the one every row is reading.

    Returns ``False`` when nothing is held under the digest.
    """
    if client is None:
        client = _get_s3_client()
    bucket = bucket or S3_BUCKET
    try:
        client.copy_object(
            Bucket=bucket,
            Key=stored_object_key(sha256, encoding),
            CopySource={"Bucket": bucket, "Key": reclaim_hold_key(sha256, encoding)},
        )
    except ClientError as exc:
        code = _error_code(exc)
        if code in _MISSING_OBJECT_CODES:
            return False
        _raise_write_refusal(
            exc,
            what="Artifact storage restore failed",
            sha256=sha256,
            bucket=bucket,
            attempted_bytes=_object_bytes(client, bucket, reclaim_hold_key(sha256, encoding)),
        )
    except BotoCoreError as exc:
        raise ArtifactStorageUnavailable(
            f"Artifact storage restore failed for sha={sha256}: "
            f"{type(exc).__name__}: {exc}"
        ) from exc
    purge_held_object(sha256, encoding=encoding, client=client, bucket=bucket)
    return True


def purge_held_object(
    sha256: str,
    *,
    encoding: ArtifactStorageEncoding,
    client=None,
    bucket: str | None = None,
) -> None:
    """Delete an object from the reclaim hold. This is irreversible.

    Safer than deleting a content-addressed object, but not unconditionally
    safe, and the caller carries the rest. A held object is not at its
    content-addressed key, so no upload can deduplicate against it *now*.
    What that does not rule out is an upload that deduplicated against it
    shortly before it was held and committed its row afterwards. The
    caller must therefore re-read the references and never delete a
    digest a row points at -- see ``_purge_hold`` in
    ``backend/scripts/ops/verify_artifact_integrity.py``, the only caller,
    where that check is load-bearing rather than defensive.

    Refusing to delete is where that caller's obligation begins, not
    where it ends: a referenced held digest is a legitimate record
    reading as corrupt, so the sweep restores it and records the restore
    (``_restore_referenced_holds``). This function is the
    unconditional deleter; the judgement lives in the caller.
    """
    if client is None:
        client = _get_s3_client()
    bucket = bucket or S3_BUCKET
    try:
        client.delete_object(Bucket=bucket, Key=reclaim_hold_key(sha256, encoding))
    except ClientError:
        pass
