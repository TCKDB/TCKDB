"""Storing artifact objects zstd-compressed, after the upload that created them has committed.

An upload writes the raw object at ``aa/<sha256>`` and records the row as ``identity``. :func:`compact_digest` then
writes ``aa/<sha256>.zst``, reads it back and checks it decompresses to the same SHA-256, switches the rows that
point at the digest, and only then deletes the raw object. Every committed row's ``(sha256, encoding)`` key therefore
exists and decodes to its digest at every point, so an interrupted run leaves nothing to repair, only work to finish.

The object's identity is the SHA-256 of the raw bytes throughout: ``uri``, ``sha256`` and ``bytes`` on the row never
change, and deduplication stays on the raw hash.

Writers that may deduplicate against, or write, a raw object take :func:`lock_digest_for_reference` first. The raw
object is deleted under the exclusive form of the same lock, and only when no committed row still needs it.
"""

from __future__ import annotations

import hashlib
import logging
import tempfile
from dataclasses import dataclass
from enum import Enum
from typing import IO, Callable, cast

import zstandard
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import delete, exists, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.models.artifact_compression_queue import ArtifactCompressionQueue
from app.db.models.calculation import CalculationArtifact
from app.db.models.common import (
    ArtifactIntegrityDetectionContext,
    ArtifactIntegrityFinding,
    ArtifactStorageEncoding,
)
from app.db.models.external_source import ExternalSourceRecord
from app.db.models.kinetics import KineticsArtifact
from app.services import artifact_storage
from app.services.artifact_storage import (
    _MISSING_OBJECT_CODES,
    ZSTD_LEVEL,
    ArtifactStorageUnavailable,
    put_stored_object,
    stored_object_key,
)

logger = logging.getLogger(__name__)

#: Advisory-lock namespaces (first int4 of the two-int form).
_DIGEST_LOCK_NAMESPACE = 0x5A5D5D01
_CLAIM_LOCK_NAMESPACE = 0x5A5D5D02

_READ_CHUNK = 1024 * 1024
#: Compression input is spooled to memory up to this size, then to disk.
_SPOOL_BYTES = 32 * 1024 * 1024
_ERROR_LIMIT = 500
_BACKOFF_BASE_SECONDS = 30
_BACKOFF_CAP_SECONDS = 6 * 3600

SessionFactory = Callable[[], Session]


class CompactionOutcome(str, Enum):
    converted = "converted"
    nothing_to_do = "nothing_to_do"
    #: An upload that may need the raw object is in flight or committed; the digest stays queued.
    deferred = "deferred"
    source_corrupt = "source_corrupt"
    source_missing = "source_missing"


def _lock_key(sha256: str) -> tuple[int, int]:
    return _DIGEST_LOCK_NAMESPACE, int.from_bytes(bytes.fromhex(sha256[:8]), "big", signed=True)


def lock_digest_for_reference(session: Session, sha256: str) -> None:
    """Hold off deletion of the raw object for ``sha256`` until this transaction ends.

    Shared locks never block one another; only the compactor's exclusive attempt gives way.
    """
    first, second = _lock_key(sha256)
    with session.no_autoflush:
        session.execute(text("SELECT pg_advisory_xact_lock_shared(:a, :b)"), {"a": first, "b": second})


def _try_lock_digest_exclusive(session: Session, sha256: str) -> bool:
    first, second = _lock_key(sha256)
    return bool(session.scalar(text("SELECT pg_try_advisory_xact_lock(:a, :b)"), {"a": first, "b": second}))


def enqueue(session: Session, sha256: str) -> None:
    """Queue a digest for compression; a digest already queued stays as it is."""
    with session.no_autoflush:
        session.execute(pg_insert(ArtifactCompressionQueue).values(sha256=sha256).on_conflict_do_nothing())


def queued_digests(session: Session, *, limit: int | None = None, due_only: bool = False) -> list[str]:
    """Queued digests, least-attempted and oldest first; ``due_only`` leaves out those backing off after a failure."""
    statement = select(ArtifactCompressionQueue.sha256).order_by(
        ArtifactCompressionQueue.attempts, ArtifactCompressionQueue.enqueued_at, ArtifactCompressionQueue.sha256
    )
    if due_only:
        statement = statement.where(ArtifactCompressionQueue.next_attempt_at <= func.now())
    if limit is not None:
        statement = statement.limit(limit)
    return list(session.scalars(statement))


class _HashingReader:
    """A read-only stream that hashes and counts what passes through it."""

    def __init__(self, body) -> None:
        self._body = body
        self._digest = hashlib.sha256()
        self.bytes_read = 0

    def read(self, size: int = -1) -> bytes:
        chunk = self._body.read(size) if size is not None and size >= 0 else self._body.read()
        self._digest.update(chunk)
        self.bytes_read += len(chunk)
        return chunk

    def drain(self) -> None:
        while self.read(_READ_CHUNK):
            pass

    def hexdigest(self) -> str:
        return self._digest.hexdigest()


def _missing(exc: ClientError) -> bool:
    return str(exc.response.get("Error", {}).get("Code", "")) in _MISSING_OBJECT_CODES


def _zstd_object_digest(client, bucket: str, sha256: str) -> tuple[str, int] | None:
    """``(sha256, bytes)`` of what the ``.zst`` object decompresses to; ``None`` when absent or not a frame."""
    key = stored_object_key(sha256, ArtifactStorageEncoding.zstd)
    try:
        body = client.get_object(Bucket=bucket, Key=key)["Body"]
    except ClientError as exc:
        if _missing(exc):
            return None
        raise
    digest = hashlib.sha256()
    length = 0
    try:
        reader = zstandard.ZstdDecompressor().stream_reader(body, read_across_frames=True)
        while chunk := reader.read(_READ_CHUNK):
            digest.update(chunk)
            length += len(chunk)
            if length > artifact_storage.MAX_ARTIFACT_BYTES:
                return None
    except zstandard.ZstdError:
        return None
    return digest.hexdigest(), length


def _object_length(client, bucket: str, key: str) -> int | None:
    try:
        length = client.head_object(Bucket=bucket, Key=key).get("ContentLength")
    except ClientError as exc:
        if _missing(exc):
            return None
        raise
    return length if isinstance(length, int) else None


def _verified_zstd_length(client, bucket: str, sha256: str, raw_bytes: int) -> int | None:
    """Stored size of a ``.zst`` object that decompresses to exactly the raw content, else ``None``."""
    observed = _zstd_object_digest(client, bucket, sha256)
    if observed is None or observed != (sha256, raw_bytes):
        return None
    return _object_length(client, bucket, stored_object_key(sha256, ArtifactStorageEncoding.zstd))


def _record_source_break(
    sha256: str,
    finding,
    detail: str,
    session_factory,
    *,
    observed_sha256=None,
    observed_bytes=None,
    expected_bytes=None,
    client=None,
    bucket=None,
) -> None:
    from app.services.artifact_integrity import record_integrity_observation

    record_integrity_observation(
        sha256=sha256,
        finding=finding,
        detected_during=ArtifactIntegrityDetectionContext.verification_sweep,
        observed_sha256=observed_sha256,
        observed_bytes=observed_bytes,
        expected_bytes=expected_bytes,
        detail=detail,
        session_factory=session_factory,
        storage_client=client,
        bucket=bucket,
    )


def _write_zstd(
    sha256: str, raw_bytes: int, *, client, bucket: str, session_factory: SessionFactory
) -> int | CompactionOutcome:
    """Compress the raw object into ``aa/<sha256>.zst`` and verify it reads back; the stored size, or why not."""
    raw_key = stored_object_key(sha256, ArtifactStorageEncoding.identity)
    try:
        response = client.get_object(Bucket=bucket, Key=raw_key)
    except ClientError as exc:
        if not _missing(exc):
            raise ArtifactStorageUnavailable(
                f"Artifact storage read failed for sha={sha256}: {type(exc).__name__}: {exc}"
            ) from exc
        _record_source_break(
            sha256,
            ArtifactIntegrityFinding.object_missing,
            "raw object absent at compression",
            session_factory,
            expected_bytes=raw_bytes,
            client=client,
            bucket=bucket,
        )
        return CompactionOutcome.source_missing
    except BotoCoreError as exc:
        raise ArtifactStorageUnavailable(
            f"Artifact storage read failed for sha={sha256}: {type(exc).__name__}: {exc}"
        ) from exc

    reader = _HashingReader(response["Body"])
    compressor = zstandard.ZstdCompressor(level=ZSTD_LEVEL, write_content_size=True)
    with tempfile.SpooledTemporaryFile(max_size=_SPOOL_BYTES) as compressed:
        try:
            _, stored_bytes = compressor.copy_stream(cast(IO[bytes], reader), compressed, size=raw_bytes)
            sound = True
        except zstandard.ZstdError:
            sound = False
        if not sound or reader.bytes_read != raw_bytes or reader.hexdigest() != sha256:
            reader.drain()
            finding = (
                ArtifactIntegrityFinding.digest_mismatch
                if reader.hexdigest() != sha256
                else ArtifactIntegrityFinding.size_mismatch
            )
            _record_source_break(
                sha256,
                finding,
                "raw object does not match its digest at compression",
                session_factory,
                observed_sha256=reader.hexdigest(),
                observed_bytes=reader.bytes_read,
                expected_bytes=raw_bytes,
                client=client,
                bucket=bucket,
            )
            return CompactionOutcome.source_corrupt
        compressed.seek(0)
        put_stored_object(
            compressed,
            sha256,
            encoding=ArtifactStorageEncoding.zstd,
            size=stored_bytes,
            client=client,
            bucket=bucket,
        )

    verified = _verified_zstd_length(client, bucket, sha256, raw_bytes)
    if verified is None:
        raise ArtifactStorageUnavailable(f"compressed object for sha={sha256} did not read back as written")
    return verified


def _has_rows(session: Session, sha256: str, encoding: ArtifactStorageEncoding) -> bool:
    return bool(
        session.scalar(
            select(
                exists().where(CalculationArtifact.sha256 == sha256, CalculationArtifact.storage_encoding == encoding)
            )
        )
    )


def _finish(sha256: str, *, client, bucket: str, session_factory: SessionFactory) -> CompactionOutcome:
    """Delete the raw object once nothing needs it, and take the digest off the queue.

    Runs under the exclusive digest lock, so no upload can be deduplicating against the raw object while it goes.
    """
    with session_factory() as session:
        with session.begin():
            if not _try_lock_digest_exclusive(session, sha256):
                return CompactionOutcome.deferred
            if _has_rows(session, sha256, ArtifactStorageEncoding.identity):
                return CompactionOutcome.deferred
            referenced_elsewhere = session.scalar(
                select(
                    exists().where(ExternalSourceRecord.content_sha256 == sha256)
                    | exists().where(KineticsArtifact.sha256 == sha256)
                )
            )
            removed = False
            raw_key = stored_object_key(sha256, ArtifactStorageEncoding.identity)
            if _has_rows(session, sha256, ArtifactStorageEncoding.zstd) and not referenced_elsewhere:
                removed = _object_length(client, bucket, raw_key) is not None
                client.delete_object(Bucket=bucket, Key=raw_key)
            session.execute(delete(ArtifactCompressionQueue).where(ArtifactCompressionQueue.sha256 == sha256))
            return CompactionOutcome.converted if removed else CompactionOutcome.nothing_to_do


def compact_digest(
    sha256: str,
    *,
    session_factory: SessionFactory,
    client=None,
    bucket: str | None = None,
) -> CompactionOutcome:
    """Store one digest's object zstd-compressed and switch the rows that point at it.

    Safe to repeat and to interrupt at any point; a compressed object already present and verified is reused.

    :raises ArtifactStorageUnavailable: The store could not be read or written, including a refusal for want of room.
    """
    if client is None:
        client = artifact_storage._get_s3_client()
    bucket = bucket or artifact_storage.S3_BUCKET

    with session_factory() as session:
        raw_bytes = session.scalar(
            select(func.min(CalculationArtifact.bytes)).where(
                CalculationArtifact.sha256 == sha256,
                CalculationArtifact.storage_encoding == ArtifactStorageEncoding.identity,
            )
        )
    if raw_bytes is None:
        return _finish(sha256, client=client, bucket=bucket, session_factory=session_factory)

    stored_bytes: int | CompactionOutcome | None = _verified_zstd_length(client, bucket, sha256, raw_bytes)
    if stored_bytes is None:
        stored_bytes = _write_zstd(sha256, raw_bytes, client=client, bucket=bucket, session_factory=session_factory)
    if isinstance(stored_bytes, CompactionOutcome):
        return stored_bytes

    with session_factory() as session:
        with session.begin():
            # Only the two storage columns are named, so the accepted-science guard is not entered.
            session.execute(
                update(CalculationArtifact)
                .where(
                    CalculationArtifact.sha256 == sha256,
                    CalculationArtifact.storage_encoding == ArtifactStorageEncoding.identity,
                )
                .values(storage_encoding=ArtifactStorageEncoding.zstd, stored_bytes=stored_bytes)
                .execution_options(synchronize_session=False)
            )
    outcome = _finish(sha256, client=client, bucket=bucket, session_factory=session_factory)
    return CompactionOutcome.converted if outcome is CompactionOutcome.nothing_to_do else outcome


def _raw_digest(client, bucket: str, sha256: str) -> tuple[str, int] | None:
    """``(sha256, bytes)`` of the raw object; ``None`` when absent."""
    key = stored_object_key(sha256, ArtifactStorageEncoding.identity)
    try:
        body = client.get_object(Bucket=bucket, Key=key)["Body"]
    except ClientError as exc:
        if _missing(exc):
            return None
        raise
    reader = _HashingReader(body)
    reader.drain()
    return reader.hexdigest(), reader.bytes_read


@dataclass(frozen=True)
class _SourceBreak:
    finding: ArtifactIntegrityFinding
    observed_sha256: str | None = None
    observed_bytes: int | None = None


def _stored_object_digest(client, bucket: str, key: str) -> tuple[str, int]:
    reader = _HashingReader(client.get_object(Bucket=bucket, Key=key)["Body"])
    reader.drain()
    return reader.hexdigest(), reader.bytes_read


def _write_raw(sha256: str, raw_bytes: int, *, client, bucket: str) -> _SourceBreak | None:
    """Decompress the ``.zst`` object into the raw key and verify it reads back; why it failed, else ``None``."""
    key = stored_object_key(sha256, ArtifactStorageEncoding.zstd)
    try:
        body = client.get_object(Bucket=bucket, Key=key)["Body"]
    except ClientError as exc:
        if _missing(exc):
            return _SourceBreak(ArtifactIntegrityFinding.object_missing)
        raise
    digest = hashlib.sha256()
    length = 0
    with tempfile.SpooledTemporaryFile(max_size=_SPOOL_BYTES) as raw:
        try:
            reader = zstandard.ZstdDecompressor().stream_reader(body, read_across_frames=True)
            while chunk := reader.read(_READ_CHUNK):
                digest.update(chunk)
                length += len(chunk)
                raw.write(chunk)
                if length > artifact_storage.MAX_ARTIFACT_BYTES:
                    break
        except zstandard.ZstdError:
            observed, size = _stored_object_digest(client, bucket, key)
            return _SourceBreak(ArtifactIntegrityFinding.digest_mismatch, observed, size)
        if digest.hexdigest() != sha256:
            return _SourceBreak(ArtifactIntegrityFinding.digest_mismatch, digest.hexdigest(), length)
        if length != raw_bytes:
            return _SourceBreak(ArtifactIntegrityFinding.size_mismatch, digest.hexdigest(), length)
        raw.seek(0)
        put_stored_object(
            raw, sha256, encoding=ArtifactStorageEncoding.identity, size=length, client=client, bucket=bucket
        )
    written = _raw_digest(client, bucket, sha256)
    if written is None:
        return _SourceBreak(ArtifactIntegrityFinding.object_missing)
    if written != (sha256, raw_bytes):
        return _SourceBreak(ArtifactIntegrityFinding.digest_mismatch, written[0], written[1])
    return None


def expand_digest(
    sha256: str, *, session_factory: SessionFactory, client=None, bucket: str | None = None
) -> CompactionOutcome:
    """The reverse of :func:`compact_digest`: hold the digest's object uncompressed again.

    Writes and verifies the raw object, switches the rows back, and deletes the ``.zst`` object once no row needs it.
    """
    if client is None:
        client = artifact_storage._get_s3_client()
    bucket = bucket or artifact_storage.S3_BUCKET
    with session_factory() as session:
        raw_bytes = session.scalar(
            select(func.min(CalculationArtifact.bytes)).where(
                CalculationArtifact.sha256 == sha256,
                CalculationArtifact.storage_encoding == ArtifactStorageEncoding.zstd,
            )
        )
    if raw_bytes is None:
        return CompactionOutcome.nothing_to_do
    if _raw_digest(client, bucket, sha256) != (sha256, raw_bytes):
        broken = _write_raw(sha256, raw_bytes, client=client, bucket=bucket)
        if broken is not None:
            _record_source_break(
                sha256,
                broken.finding,
                "compressed object unsound at expansion",
                session_factory,
                observed_sha256=broken.observed_sha256,
                observed_bytes=broken.observed_bytes,
                expected_bytes=raw_bytes,
                client=client,
                bucket=bucket,
            )
            missing = broken.finding is ArtifactIntegrityFinding.object_missing
            return CompactionOutcome.source_missing if missing else CompactionOutcome.source_corrupt
    with session_factory() as session:
        with session.begin():
            session.execute(
                update(CalculationArtifact)
                .where(
                    CalculationArtifact.sha256 == sha256,
                    CalculationArtifact.storage_encoding == ArtifactStorageEncoding.zstd,
                )
                .values(storage_encoding=ArtifactStorageEncoding.identity, stored_bytes=None)
                .execution_options(synchronize_session=False)
            )
            session.execute(delete(ArtifactCompressionQueue).where(ArtifactCompressionQueue.sha256 == sha256))
    with session_factory() as session:
        with session.begin():
            if not _try_lock_digest_exclusive(session, sha256):
                return CompactionOutcome.deferred
            if not _has_rows(session, sha256, ArtifactStorageEncoding.zstd):
                client.delete_object(Bucket=bucket, Key=stored_object_key(sha256, ArtifactStorageEncoding.zstd))
    return CompactionOutcome.converted


def _try_claim(session: Session, sha256: str) -> bool:
    """Take the claim on a digest for the rest of this transaction, so two workers do not compress it twice."""
    second = int.from_bytes(bytes.fromhex(sha256[:8]), "big", signed=True)
    return bool(
        session.scalar(text("SELECT pg_try_advisory_xact_lock(:a, :b)"), {"a": _CLAIM_LOCK_NAMESPACE, "b": second})
    )


def compact_claimed(
    sha256: str, *, session_factory: SessionFactory, client=None, bucket: str | None = None
) -> CompactionOutcome:
    """:func:`compact_digest` under the worker's claim; ``deferred`` while a worker holds the digest."""
    with session_factory() as claim:
        with claim.begin():
            if not _try_claim(claim, sha256):
                return CompactionOutcome.deferred
            return compact_digest(sha256, session_factory=session_factory, client=client, bucket=bucket)


@dataclass(frozen=True)
class QueuedResult:
    sha256: str
    outcome: CompactionOutcome | None
    error: str | None = None


def _note_attempt(session_factory: SessionFactory, sha256: str, message: str) -> None:
    """Count a failed attempt and hold the digest back for ``_BACKOFF_BASE_SECONDS * 2**attempts``, capped."""
    delay = func.least(_BACKOFF_BASE_SECONDS * func.power(2, ArtifactCompressionQueue.attempts), _BACKOFF_CAP_SECONDS)
    with session_factory() as session:
        with session.begin():
            session.execute(
                update(ArtifactCompressionQueue)
                .where(ArtifactCompressionQueue.sha256 == sha256)
                .values(
                    attempts=ArtifactCompressionQueue.attempts + 1,
                    last_error=message[:_ERROR_LIMIT],
                    next_attempt_at=func.now() + func.make_interval(0, 0, 0, 0, 0, 0, delay),
                )
            )


def _take_off_queue(session_factory: SessionFactory, sha256: str, message: str) -> None:
    """Stop retrying a digest whose raw object cannot be compressed; ``compress_stored_artifacts.py`` still finds it."""
    logger.warning("artifact compression parked for sha=%s: %s", sha256, message)
    with session_factory() as session:
        with session.begin():
            session.execute(delete(ArtifactCompressionQueue).where(ArtifactCompressionQueue.sha256 == sha256))


def compact_next_queued(
    *, session_factory: SessionFactory, client=None, bucket: str | None = None, candidates: int = 16
) -> QueuedResult | None:
    """Compress the oldest queued digest no other worker has claimed; ``None`` when there is nothing to claim.

    A failure counts an attempt, records its message and backs the digest off; it does not raise. A digest whose raw
    object is corrupt or missing is recorded once as an integrity finding and taken off the queue.
    """
    with session_factory() as claim:
        with claim.begin():
            for sha256 in queued_digests(claim, limit=candidates, due_only=True):
                if not _try_claim(claim, sha256):
                    continue
                try:
                    outcome = compact_digest(sha256, session_factory=session_factory, client=client, bucket=bucket)
                except Exception as exc:
                    message = f"{type(exc).__name__}: {exc}"
                    logger.warning("artifact compression failed for sha=%s: %s", sha256, message)
                    _note_attempt(session_factory, sha256, message)
                    return QueuedResult(sha256, None, message)
                if outcome in (CompactionOutcome.source_corrupt, CompactionOutcome.source_missing):
                    _take_off_queue(session_factory, sha256, outcome.value)
                return QueuedResult(sha256, outcome)
    return None
