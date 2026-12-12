"""The one-off conversion of already-stored artifacts: dry run by default, verified, repeatable, interruptible."""

from __future__ import annotations

import base64
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.db.models.artifact_compression_queue import ArtifactCompressionQueue
from app.db.models.calculation import ArtifactIntegrityEvent, CalculationArtifact
from app.db.models.common import ArtifactIntegrityFinding, ArtifactKind, ArtifactStorageEncoding
from app.schemas.fragments.artifact import ArtifactIn
from app.services import artifact_compression as compression
from app.services import artifact_storage
from app.services.artifact_masking import mask_for_storage
from app.services.artifact_persistence import persist_artifact_batch
from app.services.artifact_storage import load_artifact_bytes, stored_object_key
from tests._fakes.s3 import FakeS3
from tests.api.scientific.test_api_scientific_artifacts import _make_species_owned_calc
from tests.services.test_artifact_integrity import _SessionProxy

_TOOL = Path(__file__).parents[2] / "scripts" / "ops" / "compress_stored_artifacts.py"
BUCKET = artifact_storage.S3_BUCKET
IDENTITY = ArtifactStorageEncoding.identity
ZSTD = ArtifactStorageEncoding.zstd
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
LOGS = {
    # The fixture as stored: an upload masks a Gaussian log, so the digest is that of the masked file.
    "gaussian": mask_for_storage((FIXTURES / "gaussian" / "freq_g09.log").read_bytes())[0],
    "orca": (FIXTURES / "orca" / "opt_orca.out").read_bytes(),
}


def _load_tool():
    spec = importlib.util.spec_from_file_location("compress_stored_artifacts", _TOOL)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tool = _load_tool()


@pytest.fixture
def world(db_session, monkeypatch) -> SimpleNamespace:
    store = FakeS3({BUCKET: {}})
    monkeypatch.setattr(artifact_storage, "_get_s3_client", lambda config=None: store)
    return SimpleNamespace(store=store, session=db_session, factory=_SessionProxy(db_session))


def _deposit(world, name: str, *, times: int = 1) -> list[CalculationArtifact]:
    rows = []
    for _ in range(times):
        _, _, calculation = _make_species_owned_calc(world.session)
        (row,) = persist_artifact_batch(
            world.session,
            calculation_id=calculation.id,
            artifacts=[
                ArtifactIn(
                    kind=ArtifactKind.output_log,
                    filename=f"{name}.log",
                    content_base64=base64.b64encode(LOGS[name]).decode(),
                )
            ],
        )
        rows.append(row)
    return rows


def _legacy(world) -> list[CalculationArtifact]:
    """Rows as an earlier version left them: raw objects, no queue entry."""
    rows = _deposit(world, "gaussian", times=2) + _deposit(world, "orca")
    world.session.execute(ArtifactCompressionQueue.__table__.delete())
    return rows


def _run(world, **kwargs) -> tuple[int, list[str]]:
    lines: list[str] = []
    code = tool.run(world.factory, client=world.store, bucket=BUCKET, out=lines.append, **kwargs)
    return code, lines


def _snapshot(world):
    rows = world.session.execute(
        select(
            CalculationArtifact.id,
            CalculationArtifact.storage_encoding,
            CalculationArtifact.stored_bytes,
            CalculationArtifact.uri,
        ).order_by(CalculationArtifact.id)
    ).all()
    return dict(world.store.buckets[BUCKET]), [tuple(r) for r in rows]


def _every_row_reads(world, rows) -> None:
    for row in rows:
        world.session.refresh(row)
        assert (
            load_artifact_bytes(
                row.sha256,
                encoding=ArtifactStorageEncoding(row.storage_encoding),
                expected_bytes=row.bytes,
                client=world.store,
                bucket=BUCKET,
            )
            == LOGS["orca" if row.filename.startswith("orca") else "gaussian"]
        )


def test_a_dry_run_writes_nothing(world) -> None:
    rows = _legacy(world)
    before = _snapshot(world)
    writes = list(world.store.writes)

    code, lines = _run(world, apply=False, to_raw=False)

    assert code == 0
    assert _snapshot(world) == before
    assert world.store.writes == writes
    assert any("to_convert=2" in line for line in lines)
    assert any("dry run" in line for line in lines)
    _every_row_reads(world, rows)


def test_apply_converts_every_object_and_each_reads_back_the_original(world) -> None:
    rows = _legacy(world)

    code, lines = _run(world, apply=True, to_raw=False)

    assert code == 0, lines
    for row in rows:
        world.session.refresh(row)
        assert row.storage_encoding is ZSTD and row.stored_bytes
    assert all(key.endswith(".zst") for key in world.store.buckets[BUCKET])
    assert len(world.store.buckets[BUCKET]) == 2
    _every_row_reads(world, rows)
    assert world.session.scalars(select(ArtifactCompressionQueue)).all() == []


def test_a_second_run_finds_nothing_and_writes_nothing(world) -> None:
    _legacy(world)
    _run(world, apply=True, to_raw=False)
    before, writes = _snapshot(world), list(world.store.writes)

    code, lines = _run(world, apply=True, to_raw=False)

    assert code == 0
    assert any("to_convert=0" in line for line in lines)
    assert world.store.writes == writes
    assert _snapshot(world) == before


def test_limit_and_digest_select_what_is_converted(world) -> None:
    rows = _legacy(world)

    _run(world, apply=True, to_raw=False, limit=1)
    encodings = {world.session.refresh(r) or r.storage_encoding for r in rows[:2]}
    assert encodings == {ZSTD}
    world.session.refresh(rows[2])
    assert rows[2].storage_encoding is IDENTITY

    _run(world, apply=True, to_raw=False, sha256=rows[2].sha256)
    world.session.refresh(rows[2])
    assert rows[2].storage_encoding is ZSTD


class _Interrupt(Exception):
    pass


def _after_put(world, patch) -> None:
    real = compression.put_stored_object

    def put(*args, **kwargs):
        real(*args, **kwargs)
        raise _Interrupt

    patch.setattr(compression, "put_stored_object", put)


def _after_flip(world, patch) -> None:
    def finish(*args, **kwargs):
        raise _Interrupt

    patch.setattr(compression, "_finish", finish)


def _in_raw_delete(world, patch) -> None:
    def before(operation, key):
        if operation == "delete_object" and not key.endswith(".zst"):
            raise _Interrupt

    world.store.before_write = before


@pytest.mark.parametrize(
    "interrupt", [_after_put, _after_flip, _in_raw_delete], ids=["after_put", "after_flip", "in_delete"]
)
def test_an_interrupted_run_leaves_every_row_readable_and_a_rerun_finishes(world, monkeypatch, interrupt) -> None:
    rows = _legacy(world)
    with monkeypatch.context() as patch:
        interrupt(world, patch)
        code, lines = _run(world, apply=True, to_raw=False)
    world.store.before_write = lambda operation, key: None

    assert code == 1
    assert any("FAILED" in line for line in lines)
    _every_row_reads(world, rows)

    code, _ = _run(world, apply=True, to_raw=False)

    assert code == 0
    _every_row_reads(world, rows)
    assert all(key.endswith(".zst") for key in world.store.buckets[BUCKET])
    assert world.session.scalars(select(ArtifactCompressionQueue)).all() == []


def test_a_corrupt_object_fails_the_run_and_is_left_alone(world) -> None:
    rows = _legacy(world)
    key = stored_object_key(rows[2].sha256, IDENTITY)
    damaged = bytearray(world.store.buckets[BUCKET][key])
    damaged[50] ^= 0xFF
    world.store.buckets[BUCKET][key] = bytes(damaged)

    code, lines = _run(world, apply=True, to_raw=False)

    assert code == 1
    world.session.refresh(rows[2])
    assert rows[2].storage_encoding is IDENTITY
    assert key in world.store.buckets[BUCKET]
    assert any("source_corrupt" in line for line in lines)
    for row in rows[:2]:
        world.session.refresh(row)
        assert row.storage_encoding is ZSTD


def test_to_raw_reverses_a_converted_store_and_dry_run_writes_nothing(world) -> None:
    rows = _legacy(world)
    _run(world, apply=True, to_raw=False)
    before = _snapshot(world)

    code, lines = _run(world, apply=False, to_raw=True)
    assert code == 0 and _snapshot(world) == before
    assert any("to_convert=2" in line for line in lines)

    code, lines = _run(world, apply=True, to_raw=True)

    assert code == 0, lines
    for row in rows:
        world.session.refresh(row)
        assert row.storage_encoding is IDENTITY and row.stored_bytes is None
    assert not any(key.endswith(".zst") for key in world.store.buckets[BUCKET])
    _every_row_reads(world, rows)


def _events(world, sha256: str) -> list[ArtifactIntegrityEvent]:
    return list(world.session.scalars(select(ArtifactIntegrityEvent).where(ArtifactIntegrityEvent.sha256 == sha256)))


def test_to_raw_records_a_damaged_compressed_object(world) -> None:
    rows = _legacy(world)
    _run(world, apply=True, to_raw=False)
    key = stored_object_key(rows[2].sha256, ZSTD)
    damaged = bytearray(world.store.buckets[BUCKET][key])
    damaged[len(damaged) // 2] ^= 0xFF
    world.store.buckets[BUCKET][key] = bytes(damaged)

    code, lines = _run(world, apply=True, to_raw=True)

    assert code == 1
    assert any(f"source_corrupt {rows[2].sha256}" in line for line in lines)
    (event,) = _events(world, rows[2].sha256)
    assert event.finding in (ArtifactIntegrityFinding.digest_mismatch, ArtifactIntegrityFinding.size_mismatch)
    assert event.observed_sha256 is not None and event.observed_sha256 != rows[2].sha256
    world.session.refresh(rows[2])
    assert rows[2].storage_encoding is ZSTD


def test_to_raw_records_a_missing_compressed_object_as_missing(world) -> None:
    rows = _legacy(world)
    _run(world, apply=True, to_raw=False)
    del world.store.buckets[BUCKET][stored_object_key(rows[2].sha256, ZSTD)]

    code, lines = _run(world, apply=True, to_raw=True)

    assert code == 1
    assert any(f"source_missing {rows[2].sha256}" in line for line in lines)
    (event,) = _events(world, rows[2].sha256)
    assert event.finding is ArtifactIntegrityFinding.object_missing
    assert event.observed_sha256 is None


def test_a_digest_a_worker_has_claimed_is_left_to_the_worker(world, monkeypatch) -> None:
    rows = _legacy(world)
    before = _snapshot(world)
    monkeypatch.setattr(compression, "_try_claim", lambda session, sha256: False)

    code, lines = _run(world, apply=True, to_raw=False)

    assert code == 0
    assert sum("deferred" in line for line in lines) == 2
    assert _snapshot(world)[1] == before[1]
    _every_row_reads(world, rows)


@pytest.mark.parametrize(
    ("apply", "db_name", "acknowledged", "refused"),
    [
        (True, "tckdb_dev", False, True),
        (True, "tckdb_dev", True, False),
        (True, "tckdb_test", False, False),
        (True, "tckdb_test_zstd", False, False),
        (True, "tckdb_testing", False, True),
        (False, "tckdb_dev", False, False),
    ],
)
def test_apply_on_a_deployed_database_needs_the_acknowledgement(apply, db_name, acknowledged, refused) -> None:
    reason = tool.refusal(apply=apply, db_name=db_name, acknowledged=acknowledged)

    assert (reason is not None) is refused


def test_main_refuses_apply_on_a_deployed_database_before_touching_anything(monkeypatch, capsys) -> None:
    from app.api.config import settings

    monkeypatch.setattr(settings, "db_name", "tckdb_dev")
    monkeypatch.setattr(artifact_storage, "_get_s3_client", lambda config=None: pytest.fail("touched the store"))

    assert tool.main(["--apply"]) == tool.EXIT_REFUSED
    assert "--i-know-this-is-deployed" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        tool.main(["--apply", "--bogus"])
