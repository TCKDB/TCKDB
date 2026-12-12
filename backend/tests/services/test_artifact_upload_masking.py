"""A Gaussian log is masked when it is uploaded: the stored object, the digest and the row describe the masked bytes."""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.db.models.calculation import CalculationArtifact
from app.db.models.common import ArtifactKind
from app.schemas.fragments.artifact import ArtifactIn
from app.services import artifact_storage
from app.services.artifact_masking import mask_for_storage
from app.services.artifact_persistence import persist_artifact, persist_artifact_batch
from app.services.artifact_storage import ArtifactValidationError, stored_object_key
from tests._fakes.s3 import FakeS3
from tests.api.scientific.test_api_scientific_artifacts import _make_species_owned_calc

BUCKET = artifact_storage.S3_BUCKET
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
OPT = (FIXTURES / "gaussian" / "opt_g09.log").read_bytes()
ORCA = (FIXTURES / "orca" / "opt_orca.out").read_bytes()
BANNER_ONLY = (FIXTURES / "xtb" / "g98_gfn2_ethanol.out").read_bytes()


def _sha(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _artifact(content: bytes, *, kind: ArtifactKind = ArtifactKind.output_log, filename: str = "run.log", **declared):
    return ArtifactIn(
        kind=kind, filename=filename, content_base64=base64.b64encode(content).decode(), **declared
    )


@pytest.fixture
def world(db_session, monkeypatch) -> SimpleNamespace:
    store = FakeS3({BUCKET: {}})
    monkeypatch.setattr(artifact_storage, "_get_s3_client", lambda config=None: store)
    _, _, calculation = _make_species_owned_calc(db_session)
    return SimpleNamespace(store=store, session=db_session, calculation=calculation)


def _upload(world, *artifacts: ArtifactIn) -> list[CalculationArtifact]:
    return persist_artifact_batch(world.session, calculation_id=world.calculation.id, artifacts=list(artifacts))


def _objects(world) -> dict[str, bytes]:
    return world.store.buckets[BUCKET]


def _puts(world) -> list[str]:
    return [key for op, key in world.store.writes if op == "put_object"]


def test_upload_stores_masked_bytes_and_records_original(world) -> None:
    masked, applied = mask_for_storage(OPT)
    assert applied is not None and masked != OPT

    (row,) = _upload(world, _artifact(OPT))

    assert _objects(world) == {stored_object_key(_sha(masked), artifact_storage.ArtifactStorageEncoding.identity): masked}
    assert row.sha256 == _sha(masked)
    assert row.bytes == len(masked)
    assert row.uri.endswith(_sha(masked))
    assert row.original_sha256 == _sha(OPT)
    assert row.masking_rule.value == "gaussian_timing"
    assert row.masking_rule_version == 1


def test_the_single_artifact_path_masks_too(world) -> None:
    row = persist_artifact(world.session, calculation_id=world.calculation.id, artifact_in=_artifact(OPT))
    masked = mask_for_storage(OPT)[0]
    assert row.sha256 == _sha(masked) and row.original_sha256 == _sha(OPT)
    assert list(_objects(world).values()) == [masked]


def test_uploader_checksum_of_original_is_accepted_and_recorded(world) -> None:
    (row,) = _upload(world, _artifact(OPT, sha256=_sha(OPT), bytes=len(OPT)))

    assert row.original_sha256 == _sha(OPT)
    assert row.sha256 != _sha(OPT)


def test_a_declared_digest_of_the_masked_copy_is_refused_for_the_original(world) -> None:
    masked = mask_for_storage(OPT)[0]
    with pytest.raises(ArtifactValidationError) as caught:
        _upload(world, _artifact(OPT, sha256=_sha(masked)))
    assert caught.value.code == "artifact_sha256_mismatch"
    assert _objects(world) == {}


def test_a_declared_size_is_checked_against_the_original(world) -> None:
    masked = mask_for_storage(OPT)[0]
    assert len(masked) != len(OPT)
    with pytest.raises(ArtifactValidationError) as caught:
        _upload(world, _artifact(OPT, bytes=len(masked)))
    assert caught.value.code == "artifact_size_mismatch"


def test_reupload_of_same_file_dedupes(world) -> None:
    first, second = _upload(world, _artifact(OPT)), _upload(world, _artifact(OPT, filename="again.log"))

    assert len(_puts(world)) == 1
    assert len(_objects(world)) == 1
    assert first[0].id != second[0].id
    assert first[0].sha256 == second[0].sha256
    assert first[0].original_sha256 == second[0].original_sha256 == _sha(OPT)


def test_reupload_of_downloaded_copy_lands_on_same_object(world) -> None:
    masked = mask_for_storage(OPT)[0]
    (first,) = _upload(world, _artifact(OPT))
    (copy,) = _upload(world, _artifact(masked, sha256=_sha(masked)))

    assert len(_puts(world)) == 1
    assert copy.sha256 == first.sha256
    assert (copy.original_sha256, copy.masking_rule, copy.masking_rule_version) == (None, None, None)


def test_originals_that_differ_only_in_timing_share_one_object(world) -> None:
    other = OPT.replace(b" Job cpu time:", b" Job cpu time: 9", 1)
    assert other != OPT and mask_for_storage(other)[0] == mask_for_storage(OPT)[0]

    (one,), (two,) = _upload(world, _artifact(OPT)), _upload(world, _artifact(other))

    assert len(_objects(world)) == 1
    assert one.sha256 == two.sha256
    assert {one.original_sha256, two.original_sha256} == {_sha(OPT), _sha(other)}


@pytest.mark.parametrize("content", [ORCA, BANNER_ONLY], ids=["orca", "gaussian_banner_without_timing"])
def test_non_gaussian_and_timing_free_files_are_stored_unchanged(world, content) -> None:
    (row,) = _upload(world, _artifact(content))

    assert list(_objects(world).values()) == [content]
    assert row.sha256 == _sha(content) and row.bytes == len(content)
    assert (row.original_sha256, row.masking_rule, row.masking_rule_version) == (None, None, None)


def test_a_gaussian_log_uploaded_as_any_kind_is_masked(world) -> None:
    (row,) = _upload(world, _artifact(OPT, kind=ArtifactKind.ancillary, filename="opt.txt"))

    assert row.sha256 == _sha(mask_for_storage(OPT)[0])
    assert row.original_sha256 == _sha(OPT)


def test_a_batch_masks_each_file_and_keeps_the_others(world) -> None:
    gaussian, orca = _upload(world, _artifact(OPT), _artifact(ORCA, filename="o.out"))

    assert gaussian.original_sha256 == _sha(OPT)
    assert orca.original_sha256 is None
    assert len(_objects(world)) == 2


def test_same_request_reread_comes_from_memory(world, monkeypatch) -> None:
    """Bytes uploaded in this request are found again by the stored row's digest, so a re-read never goes to storage."""
    from app.services import calculation_parameter_extraction as extraction

    (row,) = _upload(world, _artifact(OPT))
    assert row.sha256 != _sha(OPT)
    extraction.remember_artifact_bytes(world.session, OPT)

    def forbidden(*_a, **_k):
        raise AssertionError("went to storage")

    monkeypatch.setattr(extraction, "load_artifact_bytes", forbidden)
    assert extraction._artifact_bytes(world.session, row, []) == OPT
