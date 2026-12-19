"""Every path that reads a stored artifact gets the original bytes, whatever the stored encoding.

Each case holds an artifact whose only object is the compressed one, so a reader that fetched the raw key, or skipped
decoding, fails. They run with no loader stubbed: the store is the in-memory fake.
"""

from __future__ import annotations

import ast
import base64
import dataclasses
import hashlib
import io
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.db.models.calculation import ArtifactIntegrityEvent, CalculationArtifact
from app.db.models.common import ArtifactIntegrityFinding, ArtifactKind, ArtifactStorageEncoding
from app.schemas.fragments.artifact import ArtifactIn
from app.services import artifact_compression as compression
from app.services import artifact_storage
from app.services.artifact_masking import mask_for_storage
from app.services.artifact_persistence import persist_artifact_batch
from app.services.artifact_storage import stored_object_key
from tests._fakes.s3 import FakeS3
from tests.api.scientific.test_api_scientific_artifacts import _make_species_owned_calc
from tests.services.test_artifact_integrity import _SessionProxy

BUCKET = artifact_storage.S3_BUCKET
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
ZSTD = ArtifactStorageEncoding.zstd
UPLOADED = (FIXTURES / "gaussian" / "freq_g09.log").read_bytes()
#: What is stored for the upload: the Gaussian log with its timing masked.
LOG = mask_for_storage(UPLOADED)[0]
SHA = hashlib.sha256(LOG).hexdigest()


@pytest.fixture
def world(db_session, monkeypatch) -> SimpleNamespace:
    store = FakeS3({BUCKET: {}})
    monkeypatch.setattr(artifact_storage, "_get_s3_client", lambda config=None: store)
    _, _, calculation = _make_species_owned_calc(db_session)
    (row,) = persist_artifact_batch(
        db_session,
        calculation_id=calculation.id,
        artifacts=[
            ArtifactIn(
                kind=ArtifactKind.output_log, filename="freq.log", content_base64=base64.b64encode(UPLOADED).decode()
            )
        ],
    )
    outcome = compression.compact_digest(
        row.sha256, session_factory=_SessionProxy(db_session), client=store, bucket=BUCKET
    )
    assert outcome is compression.CompactionOutcome.converted
    db_session.refresh(row)
    assert row.storage_encoding is ZSTD
    assert set(store.buckets[BUCKET]) == {stored_object_key(SHA, ZSTD)}
    fetched: list[str] = []
    fetch = store.get_object

    def recording_get(Bucket, Key):
        fetched.append(Key)
        return fetch(Bucket=Bucket, Key=Key)

    store.get_object = recording_get
    return SimpleNamespace(store=store, session=db_session, row=row, calculation=calculation, fetched=fetched)


def _download(client, world) -> bytes:
    response = client.get(f"/api/v1/scientific/artifacts/{SHA}/download")
    assert response.status_code == 200, response.text
    assert response.headers["x-tckdb-artifact-sha256"] == SHA
    assert response.headers["x-tckdb-served-sha256"] == SHA
    assert response.headers["etag"] == f'"{SHA}"'
    assert int(response.headers["content-length"]) == len(LOG)
    assert response.content == LOG
    return LOG


def _parameter_reader(client, world) -> bytes:
    from app.services.calculation_parameter_extraction import _artifact_bytes

    return _artifact_bytes(world.session, world.row, None)


def _parameter_backfill(client, world) -> bytes:
    from app.services import calculation_parameter_extraction as extraction

    seen: list[bytes] = []
    real = extraction._decode_text

    def spy(content):
        seen.append(content)
        return real(content)

    extraction._decode_text = spy
    try:
        world.row.kind = ArtifactKind.input
        extraction.try_extract_parameters_from_input_artifact_row(world.session, world.calculation, world.row)
    finally:
        extraction._decode_text = real
        world.row.kind = ArtifactKind.output_log
    assert seen, "the backfill never read the artifact"
    return seen[0]


def _version_fill(client, world) -> bytes:
    from app.services import software_release_version_fill as fill

    seen: list[bytes] = []

    def load(sha256, **kwargs):
        content = artifact_storage.load_artifact_bytes(sha256, **kwargs)
        seen.append(content)
        return content

    parsed, program, failure = fill._observe_banner(world.session, world.calculation, load)
    assert failure is None and parsed is not None
    return seen[0]


def _version_fill_default_loader(client, world) -> bytes:
    from app.services import software_release_version_fill as fill

    parsed, program, failure = fill._observe_banner(world.session, world.calculation, None)
    assert failure is None, failure
    assert parsed is not None
    return LOG


def _archive_export(client, world) -> bytes:
    from app.services.archive.core import write_archive

    buffer = io.BytesIO()
    manifest = write_archive(world.session, buffer)
    assert {"path": f"blobs/{SHA}", "sha256": SHA, "bytes": len(LOG)} in manifest["blobs"]
    import tarfile

    buffer.seek(0)
    with tarfile.open(fileobj=buffer) as archive:
        return archive.extractfile(f"blobs/{SHA}").read()


def _integrity_sweep(client, world) -> bytes:
    import importlib.util
    import sys

    path = Path(__file__).parents[2] / "scripts" / "ops" / "verify_artifact_integrity.py"
    spec = importlib.util.spec_from_file_location("verify_artifact_integrity_decode", path)
    sweep = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = sweep
    spec.loader.exec_module(sweep)
    target = sweep._VerificationTarget.from_artifact(world.row)
    assert target.encoding is ZSTD
    finding = sweep._verify_one(
        _SessionProxy(world.session),
        target,
        client=world.store,
        bucket=BUCKET,
        context=sweep.ArtifactIntegrityDetectionContext.verification_sweep,
        previously_broken=frozenset(),
    )
    assert finding is None, finding
    return LOG


def _copy_tool_check(client, world) -> bytes:
    import importlib.util
    import sys

    path = Path(__file__).parents[2] / "scripts" / "ops" / "migrate_object_store.py"
    spec = importlib.util.spec_from_file_location("migrate_object_store_decode", path)
    tool = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = tool
    spec.loader.exec_module(tool)
    digest, length = tool.stream_digest(world.store, BUCKET, stored_object_key(SHA, ZSTD))
    assert (digest, length) == (SHA, len(LOG))
    return LOG


def _input_geometry_backfill(client, world) -> bytes:
    from app.services import input_geometry_extraction as extraction

    seen: list[bytes] = []
    real = extraction.load_artifact_bytes

    def load(sha256, **kwargs):
        content = real(sha256, **kwargs)
        seen.append(content)
        return content

    extraction.load_artifact_bytes = load
    try:
        extraction.extract_and_link_input_geometry_from_stored_artifacts(world.session, world.calculation)
    finally:
        extraction.load_artifact_bytes = real
    assert seen, "the backfill never read the artifact"
    return seen[0]


def _reproducibility_rubric(client, world) -> bytes:
    from app.services import reproducibility_rubric as rubric

    seen: list[bytes] = []

    def load(sha256, **kwargs):
        content = rubric.load_artifact_bytes(sha256, **kwargs)
        seen.append(content)
        return content

    snapshot, warning = rubric._verify_artifact(
        world.row, artifact_loader=load, verify_output=True, custody=rubric._Custody(latest={})
    )
    assert warning is None, warning
    assert snapshot["verification"] == rubric.ArtifactVerificationStatus.verified.value
    return seen[0]


PATHS = {
    "input_geometry_backfill": _input_geometry_backfill,
    "reproducibility_rubric": _reproducibility_rubric,
    "download": _download,
    "parameter_reader": _parameter_reader,
    "parameter_backfill": _parameter_backfill,
    "version_fill": _version_fill,
    "version_fill_default_loader": _version_fill_default_loader,
    "archive_export": _archive_export,
    "integrity_sweep": _integrity_sweep,
    "copy_tool": _copy_tool_check,
}


@pytest.mark.parametrize("path", sorted(PATHS))
def test_a_reader_gets_the_original_bytes_of_a_compressed_artifact(client, world, path) -> None:
    assert PATHS[path](client, world) == LOG
    assert stored_object_key(SHA, ArtifactStorageEncoding.identity) not in world.fetched, "read the row's wrong key"


def test_a_reader_holding_a_stale_encoding_still_gets_the_bytes_and_records_nothing(client, world) -> None:
    """The row was read as identity, then compaction switched it and deleted the raw object."""
    stale = artifact_storage.load_artifact_bytes(
        SHA, encoding=ArtifactStorageEncoding.identity, expected_bytes=len(LOG), client=world.store, bucket=BUCKET
    )
    assert stale == LOG
    assert world.session.scalars(select(ArtifactIntegrityEvent)).all() == []


def test_a_stale_identity_row_does_not_break_a_sweep_target(client, world) -> None:
    import importlib.util
    import sys

    path = Path(__file__).parents[2] / "scripts" / "ops" / "verify_artifact_integrity.py"
    spec = importlib.util.spec_from_file_location("verify_artifact_integrity_stale", path)
    sweep = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = sweep
    spec.loader.exec_module(sweep)
    target = sweep._VerificationTarget.from_artifact(world.row)
    stale = dataclasses.replace(target, encoding=ArtifactStorageEncoding.identity)

    finding = sweep._verify_one(
        _SessionProxy(world.session),
        stale,
        client=world.store,
        bucket=BUCKET,
        context=sweep.ArtifactIntegrityDetectionContext.verification_sweep,
        previously_broken=frozenset(),
    )

    assert finding is None, finding
    assert world.session.scalars(select(ArtifactIntegrityEvent)).all() == []


def test_a_download_after_a_concurrent_conversion_is_not_a_custody_break(client, db_session, monkeypatch) -> None:
    """The download route read the row as identity; the compactor converted it before the fetch."""
    store = FakeS3({BUCKET: {}})
    monkeypatch.setattr(artifact_storage, "_get_s3_client", lambda config=None: store)
    _, _, calculation = _make_species_owned_calc(db_session)
    (row,) = persist_artifact_batch(
        db_session,
        calculation_id=calculation.id,
        artifacts=[
            ArtifactIn(kind=ArtifactKind.output_log, filename="a.log", content_base64=base64.b64encode(UPLOADED).decode())
        ],
    )
    real_get = store.get_object
    converted = []

    def convert_then_get(Bucket, Key):
        if not converted:
            converted.append(None)
            converted[0] = compression.compact_digest(
                row.sha256, session_factory=_SessionProxy(db_session), client=store, bucket=BUCKET
            )
        return real_get(Bucket=Bucket, Key=Key)

    store.get_object = convert_then_get
    # The compactor itself reads through ``store.get_object``; only the first call converts.
    response = client.get(f"/api/v1/scientific/artifacts/{SHA}/download")

    assert converted == [compression.CompactionOutcome.converted], "the conversion never ran"
    assert response.status_code == 200, response.text
    assert response.content == LOG
    assert db_session.scalars(select(ArtifactIntegrityEvent)).all() == []


@pytest.mark.parametrize("path", sorted(set(PATHS) - {"copy_tool"}))
def test_a_reader_that_skips_decoding_is_caught_on_every_path(client, world, monkeypatch, path) -> None:
    """Mutation check: with decoding turned off, no path may still return the original bytes.

    The copy tool decodes with its own reader, so it is not subject to this one.

    The integrity observation a path records for the failed decode goes into the test's own session, as in the
    download test below; recorded through its own connection it would wait on a lock the test holds until the
    statement timeout.
    """
    from tests.api.scientific.test_api_scientific_artifact_download import _record_into

    _record_into(monkeypatch, world.session)
    monkeypatch.setattr(artifact_storage, "_decoded_body", lambda stored, **_kw: stored)

    try:
        result = PATHS[path](client, world)
    except Exception:
        return
    assert result != LOG


def test_a_corrupt_compressed_object_downloads_as_a_recorded_integrity_failure(client, world, monkeypatch) -> None:
    from tests.api.scientific.test_api_scientific_artifact_download import _record_into

    _record_into(monkeypatch, world.session)
    key = stored_object_key(SHA, ZSTD)
    damaged = bytearray(world.store.buckets[BUCKET][key])
    damaged[len(damaged) // 2] ^= 0xFF
    world.store.buckets[BUCKET][key] = bytes(damaged)

    response = client.get(f"/api/v1/scientific/artifacts/{SHA}/download")

    assert response.status_code == 502, response.text
    assert response.json()["code"] == "artifact_integrity_failed"
    events = world.session.scalars(select(ArtifactIntegrityEvent).where(ArtifactIntegrityEvent.sha256 == SHA)).all()
    assert [e.finding for e in events] == [ArtifactIntegrityFinding.digest_mismatch]


def test_old_uncompressed_rows_still_read_and_download(client, db_session, monkeypatch) -> None:
    store = FakeS3({BUCKET: {}})
    monkeypatch.setattr(artifact_storage, "_get_s3_client", lambda config=None: store)
    _, _, calculation = _make_species_owned_calc(db_session)
    store.buckets[BUCKET][stored_object_key(SHA, ArtifactStorageEncoding.identity)] = LOG
    row = CalculationArtifact(
        calculation_id=calculation.id,
        kind=ArtifactKind.output_log,
        uri=f"s3://{BUCKET}/{SHA[:2]}/{SHA}",
        sha256=SHA,
        bytes=len(LOG),
        filename="old.log",
    )
    db_session.add(row)
    db_session.flush()
    db_session.refresh(row)
    assert row.storage_encoding is ArtifactStorageEncoding.identity and row.stored_bytes is None

    response = client.get(f"/api/v1/scientific/artifacts/{SHA}/download")

    assert response.status_code == 200 and response.content == LOG


# ---------------------------------------------------------------------------
# Static: no caller names a key without saying how it is stored
# ---------------------------------------------------------------------------

_READERS = {"load_artifact_bytes", "artifact_loader", "load_bytes", "load"}


def test_every_call_to_the_reader_passes_the_encoding() -> None:
    backend = Path(__file__).resolve().parents[2]
    offenders = []
    for root in ("app", "scripts"):
        for path in (backend / root).rglob("*.py"):
            tree = ast.parse(path.read_text())
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
                if name == "load_artifact_bytes" or (
                    name in {"artifact_loader", "load_bytes"}
                ):
                    if "encoding" not in {k.arg for k in node.keywords}:
                        offenders.append(f"{path.relative_to(backend)}:{node.lineno}")
    assert not offenders, offenders
