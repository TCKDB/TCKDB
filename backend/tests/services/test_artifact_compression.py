"""Compressing stored artifacts after upload: the object keeps its identity and every row stays readable throughout.

A request never compresses. ``compact_digest`` writes ``<key>.zst``, reads it back, switches the rows, and only then
deletes the raw object; the tests interrupt it at each of those points and check that every committed row still reads
back the original bytes.
"""

from __future__ import annotations

import base64
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text

from app.db.models.artifact_compression_queue import ArtifactCompressionQueue
from app.db.models.calculation import ArtifactIntegrityEvent, CalculationArtifact
from app.db.models.common import (
    ArtifactIntegrityFinding,
    ArtifactKind,
    ArtifactStorageEncoding,
    RecordReviewStatus,
    SubmissionRecordType,
)
from app.schemas.fragments.artifact import ArtifactIn
from app.services import artifact_compression as compression
from app.services import artifact_storage
from app.services.artifact_compression import CompactionOutcome, compact_digest, compact_next_queued
from app.services.artifact_masking import mask_for_storage
from app.services.artifact_persistence import persist_artifact_batch
from app.services.artifact_storage import ArtifactStorageUnavailable, load_artifact_bytes, stored_object_key
from tests._fakes.s3 import FakeS3
from tests.api.scientific.test_api_scientific_artifacts import _make_species_owned_calc
from tests.services.test_artifact_integrity import _SessionProxy

BUCKET = artifact_storage.S3_BUCKET
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
IDENTITY = ArtifactStorageEncoding.identity
ZSTD = ArtifactStorageEncoding.zstd
#: The fixture as stored: an upload masks a Gaussian log, so the digest is that of the masked file.
GAUSSIAN_LOG = mask_for_storage((FIXTURES / "gaussian" / "freq_g09.log").read_bytes())[0]


def _key(sha: str, encoding: ArtifactStorageEncoding) -> str:
    return stored_object_key(sha, encoding)


@pytest.fixture
def world(db_session, monkeypatch) -> SimpleNamespace:
    store = FakeS3({BUCKET: {}})
    monkeypatch.setattr(artifact_storage, "_get_s3_client", lambda config=None: store)
    return SimpleNamespace(store=store, session=db_session, factory=_SessionProxy(db_session))


def _upload(world, content: bytes, *, kind: ArtifactKind = ArtifactKind.output_log, filename: str = "job.log"):
    _, _, calculation = _make_species_owned_calc(world.session)
    (row,) = persist_artifact_batch(
        world.session,
        calculation_id=calculation.id,
        artifacts=[ArtifactIn(kind=kind, filename=filename, content_base64=base64.b64encode(content).decode())],
    )
    return row


def _compact(world, sha: str) -> CompactionOutcome:
    return compact_digest(sha, session_factory=world.factory, client=world.store, bucket=BUCKET)


def _keys(world) -> set[str]:
    return set(world.store.buckets[BUCKET])


def _read(row: CalculationArtifact, world) -> bytes:
    return load_artifact_bytes(
        row.sha256,
        encoding=ArtifactStorageEncoding(row.storage_encoding),
        expected_bytes=row.bytes,
        client=world.store,
        bucket=BUCKET,
    )


def _refresh(world, *rows: CalculationArtifact) -> None:
    for row in rows:
        world.session.refresh(row)


def test_an_upload_is_stored_raw_and_queued_without_compressing(world) -> None:
    row = _upload(world, GAUSSIAN_LOG)

    assert row.storage_encoding is IDENTITY
    assert row.stored_bytes is None
    assert _keys(world) == {_key(row.sha256, IDENTITY)}
    assert [w[0] for w in world.store.writes] == ["put_object"]
    assert world.session.scalars(select(ArtifactCompressionQueue.sha256)).all() == [row.sha256]


def test_compaction_keeps_the_identity_and_reads_back_the_original_bytes(world) -> None:
    row = _upload(world, GAUSSIAN_LOG)
    uri, sha, size = row.uri, row.sha256, row.bytes

    assert _compact(world, sha) is CompactionOutcome.converted
    _refresh(world, row)

    assert row.storage_encoding is ZSTD
    assert (row.uri, row.sha256, row.bytes) == (uri, sha, size)
    assert row.stored_bytes == len(world.store.buckets[BUCKET][_key(sha, ZSTD)]) < size / 3
    assert _keys(world) == {_key(sha, ZSTD)}
    assert _read(row, world) == GAUSSIAN_LOG
    assert world.session.scalars(select(ArtifactCompressionQueue)).all() == []


def test_binary_content_that_starts_like_a_zstd_frame_survives_compaction(world) -> None:
    content = b"\x28\xb5\x2f\xfd" + os.urandom(50_000)
    row = _upload(world, content, kind=ArtifactKind.checkpoint, filename="job.chk")

    assert _read(row, world) == content
    assert _compact(world, row.sha256) is CompactionOutcome.converted
    _refresh(world, row)

    assert row.storage_encoding is ZSTD
    assert _read(row, world) == content


def test_the_same_raw_bytes_uploaded_twice_stay_one_object_per_encoding(world) -> None:
    first = _upload(world, GAUSSIAN_LOG)
    second = _upload(world, GAUSSIAN_LOG)

    assert first.sha256 == second.sha256
    assert _keys(world) == {_key(first.sha256, IDENTITY)}
    assert [w for w in world.store.writes if w[0] == "put_object"] == [("put_object", _key(first.sha256, IDENTITY))]

    assert _compact(world, first.sha256) is CompactionOutcome.converted
    _refresh(world, first, second)

    assert (first.storage_encoding, second.storage_encoding) == (ZSTD, ZSTD)
    assert first.stored_bytes == second.stored_bytes
    assert _keys(world) == {_key(first.sha256, ZSTD)}


def test_an_upload_after_compaction_is_raw_again_and_reuses_the_compressed_object(world) -> None:
    first = _upload(world, GAUSSIAN_LOG)
    _compact(world, first.sha256)
    second = _upload(world, GAUSSIAN_LOG)

    assert second.storage_encoding is IDENTITY
    assert _keys(world) == {_key(first.sha256, ZSTD), _key(first.sha256, IDENTITY)}
    compressed_writes = [w for w in world.store.writes if w[1].endswith(".zst")]

    assert _compact(world, first.sha256) is CompactionOutcome.converted
    _refresh(world, first, second)

    assert second.storage_encoding is ZSTD
    assert [w for w in world.store.writes if w[1].endswith(".zst")] == compressed_writes
    assert _keys(world) == {_key(first.sha256, ZSTD)}


def test_compaction_changes_no_digest_input(world) -> None:
    from app.services.consistency.core import snapshot
    from app.services.reproducibility_rubric import _mapped_columns

    row = _upload(world, GAUSSIAN_LOG)
    before = (_mapped_columns(row), snapshot(row))
    _compact(world, row.sha256)
    _refresh(world, row)

    assert row.storage_encoding is ZSTD
    assert (_mapped_columns(row), snapshot(row)) == before
    assert "storage_encoding" not in before[0] and "stored_bytes" not in before[0]


def test_a_corrupt_raw_object_is_reported_and_never_compressed(world) -> None:
    row = _upload(world, GAUSSIAN_LOG)
    key = _key(row.sha256, IDENTITY)
    damaged = bytearray(world.store.buckets[BUCKET][key])
    damaged[100] ^= 0xFF
    world.store.buckets[BUCKET][key] = bytes(damaged)

    assert _compact(world, row.sha256) is CompactionOutcome.source_corrupt
    _refresh(world, row)

    assert row.storage_encoding is IDENTITY
    assert _keys(world) == {key}
    events = world.session.scalars(
        select(ArtifactIntegrityEvent).where(ArtifactIntegrityEvent.sha256 == row.sha256)
    ).all()
    assert [e.finding for e in events] == [ArtifactIntegrityFinding.digest_mismatch]


def _count_reads(world) -> list[str]:
    reads: list[str] = []
    real = world.store.get_object

    def counting(Bucket, Key):
        reads.append(Key)
        return real(Bucket=Bucket, Key=Key)

    world.store.get_object = counting
    return reads


@pytest.mark.parametrize("damage", ["corrupt", "missing"])
def test_an_unreadable_raw_object_is_reported_once_and_leaves_the_queue(world, damage) -> None:
    row = _upload(world, GAUSSIAN_LOG)
    key = _key(row.sha256, IDENTITY)
    if damage == "corrupt":
        damaged = bytearray(world.store.buckets[BUCKET][key])
        damaged[100] ^= 0xFF
        world.store.buckets[BUCKET][key] = bytes(damaged)
    else:
        del world.store.buckets[BUCKET][key]
    reads = _count_reads(world)

    first = compact_next_queued(session_factory=world.factory, client=world.store, bucket=BUCKET)
    reads_after_first = len(reads)
    second = compact_next_queued(session_factory=world.factory, client=world.store, bucket=BUCKET)

    assert first is not None and first.outcome in (CompactionOutcome.source_corrupt, CompactionOutcome.source_missing)
    assert second is None
    assert len(reads) == reads_after_first
    assert world.session.scalars(select(ArtifactCompressionQueue)).all() == []
    assert len(world.session.scalars(select(ArtifactIntegrityEvent)).all()) == 1


def test_a_failing_digest_backs_off_instead_of_retrying_every_cycle(world) -> None:
    row = _upload(world, GAUSSIAN_LOG)
    writes: list[str] = []

    def refuse(op, key):
        if op == "upload_fileobj":
            writes.append(key)
            raise ArtifactStorageUnavailable("no room", full=True)

    world.store.before_write = refuse
    reads = _count_reads(world)

    first = compact_next_queued(session_factory=world.factory, client=world.store, bucket=BUCKET)
    reads_after_first = len(reads)
    assert first is not None and first.error
    for _ in range(3):
        assert compact_next_queued(session_factory=world.factory, client=world.store, bucket=BUCKET) is None

    assert len(writes) == 1 and len(reads) == reads_after_first
    queued = world.session.get(ArtifactCompressionQueue, row.sha256)
    assert queued.attempts == 1 and queued.next_attempt_at > queued.enqueued_at

    # Once the wait is over the digest is tried again, and waits longer.
    world.session.execute(
        text("UPDATE artifact_compression_queue SET next_attempt_at = now() - interval '1 second'")
    )
    again = compact_next_queued(session_factory=world.factory, client=world.store, bucket=BUCKET)
    assert again is not None and again.error
    assert len(writes) == 2
    world.session.refresh(queued)
    assert queued.attempts == 2


def test_a_missing_raw_object_is_reported(world) -> None:
    row = _upload(world, GAUSSIAN_LOG)
    del world.store.buckets[BUCKET][_key(row.sha256, IDENTITY)]

    assert _compact(world, row.sha256) is CompactionOutcome.source_missing
    findings = world.session.scalars(
        select(ArtifactIntegrityEvent.finding).where(ArtifactIntegrityEvent.sha256 == row.sha256)
    ).all()
    assert findings == [ArtifactIntegrityFinding.object_missing]


def test_a_damaged_compressed_object_is_replaced_not_trusted(world) -> None:
    row = _upload(world, GAUSSIAN_LOG)
    world.store.buckets[BUCKET][_key(row.sha256, ZSTD)] = b"not a frame"

    assert _compact(world, row.sha256) is CompactionOutcome.converted
    _refresh(world, row)

    assert _read(row, world) == GAUSSIAN_LOG


# ---------------------------------------------------------------------------
# Interruption: every committed row's key exists and decodes at every point
# ---------------------------------------------------------------------------


class _Crash(Exception):
    pass


def _every_row_reads(world, content: bytes) -> None:
    rows = world.session.scalars(select(CalculationArtifact)).all()
    assert rows
    for row in rows:
        world.session.refresh(row)
        assert _read(row, world) == content


def _crash_in_store(world, operation: str, suffix: str) -> None:
    def before(op, key):
        if op == operation and key.endswith(suffix) and (suffix == ".zst" or "/" in key):
            raise _Crash(op, key)

    world.store.before_write = before


def _crash_after_put(world, monkeypatch) -> None:
    real = compression.put_stored_object

    def put(*args, **kwargs):
        real(*args, **kwargs)
        raise _Crash("after put")

    monkeypatch.setattr(compression, "put_stored_object", put)


def _crash_after_verify(world, monkeypatch) -> None:
    real = compression._verified_zstd_length
    calls = []

    def verified(*args, **kwargs):
        calls.append(1)
        value = real(*args, **kwargs)
        if len(calls) > 1:
            raise _Crash("after verify")
        return value

    monkeypatch.setattr(compression, "_verified_zstd_length", verified)


def _crash_after_flip(world, monkeypatch) -> None:
    def finish(*args, **kwargs):
        raise _Crash("after flip")

    monkeypatch.setattr(compression, "_finish", finish)


def _crash_in_raw_delete(world, monkeypatch) -> None:
    def before(op, key):
        if op == "delete_object" and not key.endswith(".zst"):
            raise _Crash("delete")

    world.store.before_write = before


@pytest.mark.parametrize(
    "crash",
    [_crash_after_put, _crash_after_verify, _crash_after_flip, _crash_in_raw_delete],
    ids=["after_put", "after_verify", "after_flip", "in_raw_delete"],
)
def test_an_interrupted_compaction_leaves_every_row_readable_and_can_finish(world, monkeypatch, crash) -> None:
    first = _upload(world, GAUSSIAN_LOG)
    second = _upload(world, GAUSSIAN_LOG)
    with monkeypatch.context() as patch:
        crash(world, patch)
        with pytest.raises(_Crash):
            _compact(world, first.sha256)
    world.store.before_write = lambda operation, key: None

    _every_row_reads(world, GAUSSIAN_LOG)
    assert world.session.scalars(select(ArtifactCompressionQueue.sha256)).all() == [first.sha256]

    assert _compact(world, first.sha256) in (CompactionOutcome.converted, CompactionOutcome.nothing_to_do)
    _every_row_reads(world, GAUSSIAN_LOG)
    _refresh(world, first, second)
    assert (first.storage_encoding, second.storage_encoding) == (ZSTD, ZSTD)
    assert _keys(world) == {_key(first.sha256, ZSTD)}
    assert world.session.scalars(select(ArtifactCompressionQueue)).all() == []


def test_the_raw_object_stays_while_an_upload_may_still_use_it(world) -> None:
    """A transaction that deduplicated against the raw object holds the shared lock; the compactor gives way."""
    from app.db.models.common import ArtifactKind as _Kind  # noqa: F401

    first = _upload(world, GAUSSIAN_LOG)
    first_key = _key(first.sha256, IDENTITY)
    engine = world.session.get_bind().engine
    first_lock, second_lock = compression._lock_key(first.sha256)

    with engine.connect() as uploader:
        uploader.execute(
            text("SELECT pg_advisory_xact_lock_shared(:a, :b)"), {"a": first_lock, "b": second_lock}
        )
        assert _compact(world, first.sha256) is CompactionOutcome.deferred
        assert first_key in _keys(world)
        assert world.session.scalars(select(ArtifactCompressionQueue.sha256)).all() == [first.sha256]
        _every_row_reads(world, GAUSSIAN_LOG)
        uploader.rollback()

    assert _compact(world, first.sha256) is CompactionOutcome.converted
    assert _keys(world) == {_key(first.sha256, ZSTD)}


def test_a_row_that_appears_after_the_switch_keeps_the_raw_object(world) -> None:
    first = _upload(world, GAUSSIAN_LOG)
    assert _compact(world, first.sha256) is CompactionOutcome.converted
    late = _upload(world, GAUSSIAN_LOG)

    assert late.storage_encoding is IDENTITY
    outcome = compression._finish(first.sha256, client=world.store, bucket=BUCKET, session_factory=world.factory)

    assert outcome is CompactionOutcome.deferred
    assert _key(first.sha256, IDENTITY) in _keys(world)
    _every_row_reads(world, GAUSSIAN_LOG)


def test_a_thermoml_snapshot_keeps_the_raw_object(world) -> None:
    from datetime import datetime

    from app.db.models.common import ExternalSourceRecordKind
    from app.db.models.external_source import ExternalSource, ExternalSourceRecord

    row = _upload(world, GAUSSIAN_LOG)
    source = ExternalSource(source_name="ThermoML", source_release="compression-test")
    world.session.add(source)
    world.session.flush()
    world.session.add(
        ExternalSourceRecord(
            external_source_id=source.id,
            record_kind=ExternalSourceRecordKind.thermoml_article,
            source_uri="https://example.org/a",
            source_record_key="10.0/a",
            retrieved_at=datetime(2026, 1, 1),
            content_sha256=row.sha256,
            content_length=row.bytes,
            raw_uri=row.uri,
            parser_name="thermoml",
            parser_version="1",
            mapping_name="thermoml",
            mapping_version="1",
        )
    )
    world.session.flush()

    assert _compact(world, row.sha256) is CompactionOutcome.converted

    assert _keys(world) == {_key(row.sha256, IDENTITY), _key(row.sha256, ZSTD)}
    assert world.session.scalars(select(ArtifactCompressionQueue)).all() == []


def test_a_kinetics_file_keeps_the_raw_object(world) -> None:
    from app.db.models.common import KineticsArtifactKind
    from app.db.models.kinetics import KineticsArtifact
    from tests.services.test_evidence_basis import _Reaction

    row = _upload(world, GAUSSIAN_LOG)
    kinetics = _Reaction(world.session).kinetics([])
    world.session.add(
        KineticsArtifact(
            kinetics_id=kinetics.id,
            kind=KineticsArtifactKind.mess_input,
            uri=row.uri,
            sha256=row.sha256,
            bytes=row.bytes,
            filename="mess.inp",
        )
    )
    world.session.flush()

    assert _compact(world, row.sha256) is CompactionOutcome.converted

    assert _keys(world) == {_key(row.sha256, IDENTITY), _key(row.sha256, ZSTD)}


# ---------------------------------------------------------------------------
# The accepted-science guard
# ---------------------------------------------------------------------------


def _accepted_calculation(world):
    from app.db.models.app_user import AppUser
    from app.db.models.common import AppUserRole
    from app.services.record_review import ensure_record_review, set_record_review_status
    from tests.services.scientific_read._backing import back_if_product

    actor = AppUser(username="artifact-compression-curator", role=AppUserRole.curator)
    world.session.add(actor)
    world.session.flush()
    _, _, calculation = _make_species_owned_calc(world.session)
    (row,) = persist_artifact_batch(
        world.session,
        calculation_id=calculation.id,
        artifacts=[
            ArtifactIn(
                kind=ArtifactKind.output_log,
                filename="job.log",
                content_base64=base64.b64encode(GAUSSIAN_LOG).decode(),
            )
        ],
    )
    back_if_product(world.session, SubmissionRecordType.calculation, calculation.id)
    ensure_record_review(world.session, record_type=SubmissionRecordType.calculation, record_id=calculation.id)
    set_record_review_status(
        world.session,
        record_type=SubmissionRecordType.calculation,
        record_id=calculation.id,
        status=RecordReviewStatus.approved,
        actor=actor,
    )
    return row


def test_compaction_may_write_the_storage_columns_of_an_accepted_calculation(world) -> None:
    row = _accepted_calculation(world)

    assert _compact(world, row.sha256) is CompactionOutcome.converted
    _refresh(world, row)

    assert row.storage_encoding is ZSTD


def test_any_other_write_to_an_accepted_artifact_is_still_refused(world) -> None:
    from sqlalchemy.exc import DBAPIError

    row = _accepted_calculation(world)

    with pytest.raises(DBAPIError, match="accepted|immutable|cannot"), world.session.begin_nested():
        world.session.execute(
            text("UPDATE calculation_artifact SET filename = 'renamed.log' WHERE id = :id"), {"id": row.id}
        )
    with pytest.raises(DBAPIError), world.session.begin_nested():
        world.session.execute(
            text("UPDATE calculation_artifact SET storage_encoding = 'zstd', stored_bytes = 5, note = 'x' WHERE id = :id"),
            {"id": row.id},
        )


def test_the_guard_covers_every_column_but_the_storage_ones(db_session) -> None:
    """A column added to the table is guarded unless it is named here as storage bookkeeping."""
    from app.db.base import Base

    definition = db_session.scalar(
        text(
            "SELECT pg_get_triggerdef(t.oid) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            "WHERE c.relname = 'calculation_artifact' AND t.tgname = 'trg_as_child_16'"
        )
    )
    listed = set(definition.split(" UPDATE OF ")[1].split(" ON ")[0].replace(" ", "").split(","))
    columns = set(Base.metadata.tables["calculation_artifact"].c.keys())
    assert columns - listed == {"storage_encoding", "stored_bytes"}
    assert listed <= columns


# ---------------------------------------------------------------------------
# The queue and the worker
# ---------------------------------------------------------------------------


def test_the_next_queued_digest_is_compacted(world) -> None:
    first = _upload(world, GAUSSIAN_LOG)

    result = compact_next_queued(session_factory=world.factory, client=world.store, bucket=BUCKET)

    assert result is not None and result.sha256 == first.sha256
    assert result.outcome is CompactionOutcome.converted
    assert compact_next_queued(session_factory=world.factory, client=world.store, bucket=BUCKET) is None


def test_a_failed_compaction_counts_an_attempt_and_does_not_raise(world) -> None:
    row = _upload(world, GAUSSIAN_LOG)

    def refuse(op, key):
        if op == "upload_fileobj":
            raise ArtifactStorageUnavailable("no room", full=True)

    world.store.before_write = refuse

    result = compact_next_queued(session_factory=world.factory, client=world.store, bucket=BUCKET)

    assert result is not None and result.outcome is None and "no room" in (result.error or "")
    queued = world.session.get(ArtifactCompressionQueue, row.sha256)
    assert queued.attempts == 1 and "no room" in queued.last_error
    _every_row_reads(world, GAUSSIAN_LOG)


def test_a_refused_compressed_write_is_recorded_at_the_compressed_size(world, monkeypatch) -> None:
    from botocore.exceptions import ClientError

    from app.db.models.artifact_storage_capacity import ArtifactStorageCapacityEvent

    row = _upload(world, GAUSSIAN_LOG)

    def refuse(op, key):
        if op == "upload_fileobj":
            raise ClientError({"Error": {"Code": "InsufficientStorage", "Message": "full"}}, "PutObject")

    world.store.before_write = refuse
    monkeypatch.setattr(
        "app.services.artifact_storage_capacity._session_factory", lambda factory=None: world.factory
    )
    with pytest.raises(ArtifactStorageUnavailable) as caught:
        _compact(world, row.sha256)

    assert caught.value.full
    attempted = world.session.scalars(select(ArtifactStorageCapacityEvent.observed_bytes)).all()
    assert len(attempted) == 1 and 0 < attempted[0] < row.bytes / 3


def test_an_idle_worker_cycle_compacts_and_a_job_takes_priority(world, monkeypatch) -> None:
    from app.workers import upload_worker

    first = _upload(world, GAUSSIAN_LOG)
    monkeypatch.setattr(upload_worker, "SessionLocal", world.factory)
    monkeypatch.setattr(upload_worker, "_process_one_cycle", lambda: True)
    assert upload_worker._run_cycle() is True
    assert _key(first.sha256, IDENTITY) in _keys(world)

    monkeypatch.setattr(upload_worker, "_process_one_cycle", lambda: False)
    assert upload_worker._run_cycle() is True
    assert _keys(world) == {_key(first.sha256, ZSTD)}
    assert upload_worker._run_cycle() is False
