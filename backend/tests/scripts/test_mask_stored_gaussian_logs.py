"""The one-off masking of Gaussian logs stored before masking moved to upload: dry run, verified, repeatable, resumable."""

from __future__ import annotations

import hashlib
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select, text

from app.db.models.artifact_compression_queue import ArtifactCompressionQueue
from app.db.models.calculation import ArtifactIntegrityEvent, CalculationArtifact
from app.db.models.common import (
    ArtifactIntegrityDetectionContext,
    ArtifactIntegrityFinding,
    ArtifactKind,
    ArtifactStorageEncoding,
    RecordReviewStatus,
    SubmissionRecordType,
    UploadJobKind,
    UploadJobStatus,
)
from app.db.models.upload_job import UploadJob
from app.services import artifact_compression as compression
from app.services import artifact_storage
from app.services.artifact_masking import mask_for_storage
from app.services.artifact_storage import load_artifact_bytes, store_artifact, stored_object_key
from tests._fakes.s3 import FakeS3
from tests.api.scientific.test_api_scientific_artifacts import _make_species_owned_calc
from tests.services.scientific_read._factories import set_review
from tests.services.test_artifact_integrity import _SessionProxy

_TOOL = Path(__file__).parents[2] / "scripts" / "ops" / "mask_stored_gaussian_logs.py"
BUCKET = artifact_storage.S3_BUCKET
IDENTITY = ArtifactStorageEncoding.identity
ZSTD = ArtifactStorageEncoding.zstd
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
OPT = (FIXTURES / "gaussian" / "opt_g09.log").read_bytes()
FREQ = (FIXTURES / "gaussian" / "freq_g09.log").read_bytes()
ORCA = (FIXTURES / "orca" / "opt_orca.out").read_bytes()
BANNER_ONLY = (FIXTURES / "xtb" / "g98_gfn2_ethanol.out").read_bytes()


def _load_tool():
    spec = importlib.util.spec_from_file_location("mask_stored_gaussian_logs", _TOOL)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tool = _load_tool()


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


@pytest.fixture
def world(db_session, monkeypatch) -> SimpleNamespace:
    store = FakeS3({BUCKET: {}})
    monkeypatch.setattr(artifact_storage, "_get_s3_client", lambda config=None: store)
    return SimpleNamespace(store=store, session=db_session, factory=_SessionProxy(db_session))


def _legacy_row(world, content: bytes, filename: str, *, calculation=None) -> CalculationArtifact:
    """A row as it was written before masking moved to upload: the object and the row hold the original."""
    if calculation is None:
        _, _, calculation = _make_species_owned_calc(world.session)
    sha = _sha(content)
    uri = store_artifact(content, sha, client=world.store, bucket=BUCKET)
    row = CalculationArtifact(
        calculation_id=calculation.id,
        kind=ArtifactKind.output_log,
        uri=uri,
        sha256=sha,
        bytes=len(content),
        filename=filename,
    )
    world.session.add(row)
    world.session.flush()
    return row


def _legacy(world) -> dict[str, list[CalculationArtifact]]:
    opt = [_legacy_row(world, OPT, "opt.log"), _legacy_row(world, OPT, "opt-again.log")]
    freq = [_legacy_row(world, FREQ, "freq.log")]
    orca = [_legacy_row(world, ORCA, "orca.out")]
    banner = [_legacy_row(world, BANNER_ONLY, "xtb.out")]
    return {"opt": opt, "freq": freq, "orca": orca, "banner": banner}


def _run(world, **kwargs) -> tuple[int, list[str]]:
    lines: list[str] = []
    kwargs.setdefault("apply", True)
    code = tool.run(world.factory, client=world.store, bucket=BUCKET, out=lines.append, **kwargs)
    return code, lines


def _summary(lines: list[str]) -> dict[str, int]:
    (line,) = [line for line in lines if line.startswith("summary ")]
    return {key: int(value) for key, value in (pair.split("=") for pair in line.split()[1:])}


def _state(world):
    rows = world.session.execute(
        select(
            CalculationArtifact.id,
            CalculationArtifact.public_ref,
            CalculationArtifact.sha256,
            CalculationArtifact.bytes,
            CalculationArtifact.uri,
            CalculationArtifact.storage_encoding,
            CalculationArtifact.stored_bytes,
            CalculationArtifact.original_sha256,
        ).order_by(CalculationArtifact.id)
    ).all()
    queued = world.session.scalars(select(ArtifactCompressionQueue.sha256)).all()
    return dict(world.store.buckets[BUCKET]), [tuple(r) for r in rows], sorted(queued)


def _refresh(world, rows) -> None:
    for row in rows:
        world.session.refresh(row)


def test_a_dry_run_reports_counts_and_touches_nothing(world) -> None:
    _legacy(world)
    before = _state(world)
    writes = list(world.store.writes)

    code, lines = _run(world, apply=False)

    assert code == 0
    assert _summary(lines) == {"would_mask": 2, "rows": 3, "unchanged": 2, "failed": 0, "accepted_calculations": 0}
    assert _state(world) == before
    assert world.store.writes == writes


def test_apply_repoints_rows_and_keeps_old_blob(world) -> None:
    legacy = _legacy(world)
    freq_sha = legacy["freq"][0].sha256
    compression.compact_digest(freq_sha, session_factory=world.factory, client=world.store, bucket=BUCKET)
    world.session.refresh(legacy["freq"][0])
    assert legacy["freq"][0].storage_encoding is ZSTD
    identities = [(r.id, r.public_ref, r.filename, r.calculation_id, r.created_at) for rows in legacy.values() for r in rows]
    old_keys = set(world.store.buckets[BUCKET])
    writes_before = len(world.store.writes)

    code, lines = _run(world)

    assert code == 0
    assert _summary(lines) == {"masked": 2, "rows": 3, "unchanged": 2, "failed": 0, "accepted_calculations": 0}
    _refresh(world, [r for rows in legacy.values() for r in rows])
    for name, original in (("opt", OPT), ("freq", FREQ)):
        masked = mask_for_storage(original)[0]
        for row in legacy[name]:
            assert (row.sha256, row.bytes) == (_sha(masked), len(masked))
            assert row.uri.endswith(_sha(masked))
            assert row.storage_encoding is IDENTITY and row.stored_bytes is None
            assert row.original_sha256 == _sha(original)
            assert (row.masking_rule.value, row.masking_rule_version) == ("gaussian_timing", 1)
            assert load_artifact_bytes(
                row.sha256, encoding=row.storage_encoding, expected_bytes=row.bytes, client=world.store, bucket=BUCKET
            ) == masked
    for name, original in (("orca", ORCA), ("banner", BANNER_ONLY)):
        (row,) = legacy[name]
        assert row.sha256 == _sha(original) and row.original_sha256 is None and row.masking_rule is None
    assert [(r.id, r.public_ref, r.filename, r.calculation_id, r.created_at) for rows in legacy.values() for r in rows] == identities
    assert old_keys <= set(world.store.buckets[BUCKET]), "an old object was deleted"
    assert not [w for w in world.store.writes[writes_before:] if w[0] == "delete_object"]
    assert set(world.session.scalars(select(ArtifactCompressionQueue.sha256))) >= {
        _sha(mask_for_storage(OPT)[0]),
        _sha(mask_for_storage(FREQ)[0]),
    }


def test_the_masked_objects_hold_no_timing_value(world) -> None:
    legacy = _legacy(world)
    _run(world)
    _refresh(world, legacy["opt"] + legacy["freq"])
    for row in legacy["opt"] + legacy["freq"]:
        stored = world.store.buckets[BUCKET][stored_object_key(row.sha256, IDENTITY)]
        assert b"Job cpu time: <masked>" in stored and mask_for_storage(stored) == (stored, None)


def test_a_second_run_changes_nothing(world) -> None:
    _legacy(world)
    _run(world)
    before = _state(world)
    writes = list(world.store.writes)

    code, lines = _run(world)

    assert code == 0
    assert _summary(lines)["masked"] == 0 and _summary(lines)["rows"] == 0
    assert _state(world) == before
    assert world.store.writes == writes


def test_limit_bounds_the_run_and_a_rerun_finishes(world) -> None:
    legacy = _legacy(world)

    _, lines = _run(world, limit=1)
    assert _summary(lines)["masked"] == 1
    _refresh(world, legacy["opt"] + legacy["freq"])
    assert sum(r.original_sha256 is not None for r in legacy["opt"] + legacy["freq"]) == 2

    _, lines = _run(world)
    assert _summary(lines)["masked"] == 1
    _refresh(world, legacy["opt"] + legacy["freq"])
    assert all(r.original_sha256 is not None for r in legacy["opt"] + legacy["freq"])


def test_resume_after_interruption(world) -> None:
    legacy = _legacy(world)
    puts = {"n": 0}

    def crash_on_second_write(operation, key):
        if operation == "put_object":
            puts["n"] += 1
            if puts["n"] == 2:
                raise RuntimeError("store went away")

    world.store.before_write = crash_on_second_write
    code, lines = _run(world)
    world.store.before_write = lambda operation, key: None

    assert code == 1
    assert any("FAILED" in line for line in lines)
    _refresh(world, legacy["opt"] + legacy["freq"])
    done = [r for r in legacy["opt"] + legacy["freq"] if r.original_sha256 is not None]
    undone = [r for r in legacy["opt"] + legacy["freq"] if r.original_sha256 is None]
    assert done and undone
    for row in done + undone:
        assert load_artifact_bytes(
            row.sha256, encoding=row.storage_encoding, expected_bytes=row.bytes, client=world.store, bucket=BUCKET
        )

    code, _ = _run(world)

    assert code == 0
    _refresh(world, legacy["opt"] + legacy["freq"])
    assert all(r.original_sha256 is not None for r in legacy["opt"] + legacy["freq"])


def test_an_orphan_left_by_a_crash_is_reused(world) -> None:
    legacy = _legacy(world)
    masked = mask_for_storage(OPT)[0]
    store_artifact(masked, _sha(masked), client=world.store, bucket=BUCKET)
    writes = len(world.store.writes)

    code, _ = _run(world)

    assert code == 0
    assert not [w for w in world.store.writes[writes:] if w == ("put_object", stored_object_key(_sha(masked), IDENTITY))]
    _refresh(world, legacy["opt"])
    assert legacy["opt"][0].sha256 == _sha(masked)


def test_approved_calculation_handling(world) -> None:
    _, _, calculation = _make_species_owned_calc(world.session)
    row = _legacy_row(world, OPT, "opt.log", calculation=calculation)
    set_review(
        world.session,
        record_type=SubmissionRecordType.calculation,
        record_id=calculation.id,
        status=RecordReviewStatus.approved,
        log_approved_calculation=False,
        store_energy=False,
    )
    world.session.flush()
    assert world.session.scalar(text("SELECT public.tckdb_record_is_accepted('calculation', :i)"), {"i": calculation.id})

    _, dry = _run(world, apply=False)
    assert _summary(dry)["accepted_calculations"] == 1

    code, lines = _run(world)

    assert code == 0, lines
    assert _summary(lines)["accepted_calculations"] == 1
    world.session.refresh(row)
    assert row.original_sha256 == _sha(OPT)
    declared = world.session.execute(
        text(
            "SELECT declared_columns, alembic_revision FROM accepted_science_repair "
            "WHERE target_table = 'calculation_artifact'"
        )
    ).all()
    assert len(declared) == 1
    assert {"sha256", "bytes", "uri", "original_sha256"} <= set(declared[0][0])
    changes = world.session.scalar(
        text("SELECT count(*) FROM accepted_science_repair_change WHERE target_table = 'calculation_artifact'")
    )
    assert changes == 1


def test_a_calculation_that_was_never_approved_needs_no_declaration(world) -> None:
    _legacy(world)
    _run(world)
    assert world.session.scalar(text("SELECT count(*) FROM accepted_science_repair")) == 0


def test_digest_with_recorded_break_is_skipped(world) -> None:
    legacy = _legacy(world)
    from app.services.artifact_integrity import record_integrity_observation

    record_integrity_observation(
        sha256=legacy["freq"][0].sha256,
        finding=ArtifactIntegrityFinding.digest_mismatch,
        detected_during=ArtifactIntegrityDetectionContext.download,
        expected_bytes=len(FREQ),
        observed_sha256="1" * 64,
        observed_bytes=len(FREQ),
        session_factory=world.factory,
        storage_client=world.store,
        bucket=BUCKET,
    )
    assert world.session.scalar(select(func.count()).select_from(ArtifactIntegrityEvent)) == 1

    code, lines = _run(world)

    assert code == 1
    assert _summary(lines)["failed"] == 1 and _summary(lines)["masked"] == 1
    _refresh(world, legacy["freq"] + legacy["opt"])
    assert legacy["freq"][0].original_sha256 is None
    assert legacy["opt"][0].original_sha256 == _sha(OPT)


def test_an_object_that_cannot_be_read_is_skipped_and_reported(world) -> None:
    legacy = _legacy(world)
    world.store.unreadable.add(stored_object_key(legacy["opt"][0].sha256, IDENTITY))

    code, lines = _run(world)

    assert code == 1
    assert _summary(lines)["failed"] == 1
    _refresh(world, legacy["opt"] + legacy["freq"])
    assert legacy["opt"][0].original_sha256 is None
    assert legacy["freq"][0].original_sha256 == _sha(FREQ)


@pytest.mark.parametrize(
    ("apply", "db_name", "acknowledged", "refused"),
    [
        (True, "tckdb_dev", False, True),
        (True, "tckdb_dev", True, False),
        (True, "tckdb_test", False, False),
        (True, "tckdb_test_gstrip", False, False),
        (True, "tckdb_testing", False, True),
        (False, "tckdb_dev", False, False),
    ],
)
def test_apply_on_a_deployed_database_needs_the_acknowledgement(apply, db_name, acknowledged, refused) -> None:
    assert (tool.refusal(apply=apply, db_name=db_name, acknowledged=acknowledged) is not None) is refused


def test_refuses_apply_on_non_test_db_without_flag(monkeypatch, capsys) -> None:
    from app.api.config import settings

    monkeypatch.setattr(settings, "db_name", "tckdb_dev")
    monkeypatch.setattr(artifact_storage, "_get_s3_client", lambda config=None: pytest.fail("touched the store"))

    assert tool.main(["--apply"]) == tool.EXIT_REFUSED
    assert "--i-know-this-is-deployed" in capsys.readouterr().err


def test_a_run_must_say_whether_it_writes(capsys) -> None:
    with pytest.raises(SystemExit):
        tool.main([])
    with pytest.raises(SystemExit):
        tool.main(["--dry-run", "--apply"])


def _job(world, status: UploadJobStatus, *, with_content: bool = True) -> UploadJob:
    artifact = {"kind": "output_log", "filename": "opt.log"}
    if with_content:
        artifact["content_base64"] = "QUJD" * 100
    job = UploadJob(
        kind=UploadJobKind.thermo, status=status, payload={"calculations": [{"artifacts": [artifact]}]}
    )
    world.session.add(job)
    world.session.flush()
    return job


def _payload_line(lines: list[str]) -> dict[str, int]:
    (line,) = [line for line in lines if line.startswith("job_payloads ")]
    return {key: int(value) for key, value in (pair.split("=") for pair in line.split()[1:])}


def _jobs(world) -> dict[UploadJobStatus, UploadJob]:
    return {
        UploadJobStatus.complete: _job(world, UploadJobStatus.complete),
        UploadJobStatus.failed: _job(world, UploadJobStatus.failed),
        UploadJobStatus.queued: _job(world, UploadJobStatus.queued),
        UploadJobStatus.processing: _job(world, UploadJobStatus.processing),
    }


def test_a_dry_run_counts_finished_job_payloads_and_changes_none(world) -> None:
    jobs = _jobs(world)

    _, lines = _run(world, apply=False)

    assert _payload_line(lines) == {"would_scrub": 2}
    for job in jobs.values():
        world.session.refresh(job)
        assert "content_base64" in str(job.payload)


def test_apply_scrubs_finished_job_payloads_only_and_a_second_run_changes_nothing(world) -> None:
    jobs = _jobs(world)
    kept = _job(world, UploadJobStatus.complete, with_content=False)
    kept_payload = dict(kept.payload)

    code, lines = _run(world)

    assert code == 0
    assert _payload_line(lines) == {"scrubbed": 2}
    for job in jobs.values():
        world.session.refresh(job)
    for status in (UploadJobStatus.complete, UploadJobStatus.failed):
        assert "content_base64" not in str(jobs[status].payload)
        assert jobs[status].payload["calculations"][0]["artifacts"][0]["filename"] == "opt.log"
    for status in (UploadJobStatus.queued, UploadJobStatus.processing):
        assert "content_base64" in str(jobs[status].payload), "a job that can still run keeps its request"
    world.session.refresh(kept)
    assert kept.payload == kept_payload

    _, again = _run(world)
    assert _payload_line(again) == {"scrubbed": 0}


def test_a_run_for_one_digest_leaves_job_payloads_alone(world) -> None:
    jobs = _jobs(world)

    _, lines = _run(world, sha256="0" * 64)

    assert not [line for line in lines if line.startswith("job_payloads ")]
    world.session.refresh(jobs[UploadJobStatus.complete])
    assert "content_base64" in str(jobs[UploadJobStatus.complete].payload)
