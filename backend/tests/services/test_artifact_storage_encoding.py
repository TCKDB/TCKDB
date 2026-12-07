"""Stored artifacts: the reader returns the original bytes whatever the encoding, and checks them against the digest.

The object's identity is the SHA-256 of the raw bytes. The encoding is read from the row and names the object key; nothing
here depends on what the stored bytes look like.
"""

from __future__ import annotations

import ast
import hashlib
import os
from pathlib import Path

import pytest
import zstandard

from app.db.models.common import ArtifactIntegrityFinding, ArtifactStorageEncoding
from app.services import artifact_storage
from app.services.artifact_storage import (
    ArtifactIntegrityError,
    ArtifactStorageUnavailable,
    content_addressed_key,
    load_artifact_bytes,
    store_artifact,
    stored_object_key,
)
from tests._fakes.s3 import FakeS3

BUCKET = artifact_storage.S3_BUCKET
FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
IDENTITY = ArtifactStorageEncoding.identity
ZSTD = ArtifactStorageEncoding.zstd
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _compress(data: bytes) -> bytes:
    return zstandard.ZstdCompressor(level=3, write_content_size=True).compress(data)


@pytest.fixture
def store() -> FakeS3:
    return FakeS3({BUCKET: {}})


def _put(store: FakeS3, data: bytes, encoding: ArtifactStorageEncoding) -> str:
    sha = _sha(data)
    store.buckets[BUCKET][stored_object_key(sha, encoding)] = _compress(data) if encoding is ZSTD else data
    return sha


def test_the_key_depends_on_the_encoding() -> None:
    sha = "ab" + "0" * 62
    assert stored_object_key(sha, IDENTITY) == content_addressed_key(sha) == f"ab/{sha}"
    assert stored_object_key(sha, ZSTD) == f"ab/{sha}.zst"


@pytest.mark.parametrize(
    "path",
    [FIXTURES / "gaussian" / "opt_g09.log", FIXTURES / "orca" / "opt_orca.out"],
    ids=["gaussian", "orca"],
)
def test_a_text_log_round_trips_byte_identical(store: FakeS3, path: Path) -> None:
    raw = path.read_bytes()
    sha = _put(store, raw, ZSTD)

    assert store.buckets[BUCKET][f"{sha[:2]}/{sha}.zst"] != raw
    assert load_artifact_bytes(sha, encoding=ZSTD, expected_bytes=len(raw), client=store, bucket=BUCKET) == raw


@pytest.mark.parametrize("encoding", [IDENTITY, ZSTD])
def test_binary_content_round_trips_byte_identical(store: FakeS3, encoding: ArtifactStorageEncoding) -> None:
    raw = os.urandom(70_000) + b"\x00\xff" * 1000
    sha = _put(store, raw, encoding)

    assert load_artifact_bytes(sha, encoding=encoding, expected_bytes=len(raw), client=store, bucket=BUCKET) == raw


def test_an_identity_object_that_looks_like_zstd_is_not_decoded(store: FakeS3) -> None:
    """The encoding comes from the row. A raw checkpoint may start with any bytes, including a zstd frame."""
    raw = _compress(b"inner payload " * 500)
    assert raw.startswith(ZSTD_MAGIC)
    sha = _put(store, raw, IDENTITY)

    assert load_artifact_bytes(sha, encoding=IDENTITY, expected_bytes=len(raw), client=store, bucket=BUCKET) == raw


def test_the_encoding_decides_which_object_is_tried_first(store: FakeS3) -> None:
    raw = b"gaussian\n" * 100
    sha = _put(store, raw, IDENTITY)
    fetched: list[str] = []
    fetch = store.get_object
    store.get_object = lambda Bucket, Key: (fetched.append(Key), fetch(Bucket=Bucket, Key=Key))[1]

    assert load_artifact_bytes(sha, encoding=ZSTD, client=store, bucket=BUCKET) == raw
    assert fetched == [f"{sha[:2]}/{sha}.zst", f"{sha[:2]}/{sha}"]


def test_an_artifact_stored_under_neither_key_is_missing(store: FakeS3) -> None:
    sha = "ab" * 32

    for encoding in (IDENTITY, ZSTD):
        with pytest.raises(ArtifactStorageUnavailable) as caught:
            load_artifact_bytes(sha, encoding=encoding, client=store, bucket=BUCKET)
        assert caught.value.missing


def _stored(store: FakeS3, sha: str) -> bytes:
    return store.buckets[BUCKET][f"{sha[:2]}/{sha}.zst"]


def test_a_flipped_byte_in_a_compressed_object_is_an_integrity_failure(store: FakeS3) -> None:
    raw = b"SCF Done:  E(RB3LYP) =  -76.4\n" * 400
    sha = _put(store, raw, ZSTD)
    damaged = bytearray(_stored(store, sha))
    damaged[len(damaged) // 2] ^= 0xFF
    store.buckets[BUCKET][f"{sha[:2]}/{sha}.zst"] = bytes(damaged)

    with pytest.raises(ArtifactIntegrityError) as caught:
        load_artifact_bytes(sha, encoding=ZSTD, expected_bytes=len(raw), client=store, bucket=BUCKET)

    error = caught.value
    assert error.finding is ArtifactIntegrityFinding.digest_mismatch
    assert error.sha256 == sha
    assert error.encoding is ZSTD
    assert error.observed_sha256 is not None and error.observed_sha256 != sha


def test_a_truncated_compressed_object_is_an_integrity_failure(store: FakeS3) -> None:
    raw = b"Normal termination of Gaussian\n" * 400
    sha = _put(store, raw, ZSTD)
    store.buckets[BUCKET][f"{sha[:2]}/{sha}.zst"] = _stored(store, sha)[:-9]

    with pytest.raises(ArtifactIntegrityError) as caught:
        load_artifact_bytes(sha, encoding=ZSTD, client=store, bucket=BUCKET)

    assert caught.value.finding is ArtifactIntegrityFinding.digest_mismatch
    assert caught.value.observed_sha256 == _sha(_stored(store, sha))


def test_a_valid_frame_of_other_content_is_an_integrity_failure(store: FakeS3) -> None:
    raw = b"the content the key names\n" * 50
    sha = _sha(raw)
    store.buckets[BUCKET][f"{sha[:2]}/{sha}.zst"] = _compress(b"some other content\n" * 50)

    with pytest.raises(ArtifactIntegrityError) as caught:
        load_artifact_bytes(sha, encoding=ZSTD, client=store, bucket=BUCKET)

    assert caught.value.finding is ArtifactIntegrityFinding.digest_mismatch
    assert caught.value.observed_sha256 == _sha(b"some other content\n" * 50)


def test_a_wrong_recorded_size_is_reported_as_a_size_mismatch(store: FakeS3) -> None:
    raw = b"orca\n" * 3000
    sha = _put(store, raw, ZSTD)

    with pytest.raises(ArtifactIntegrityError) as caught:
        load_artifact_bytes(sha, encoding=ZSTD, expected_bytes=len(raw) + 5, client=store, bucket=BUCKET)

    assert caught.value.finding is ArtifactIntegrityFinding.size_mismatch


def test_a_compressed_object_cannot_expand_past_the_recorded_size(store: FakeS3) -> None:
    raw = b"\x00" * 5_000_000
    sha = _put(store, raw, ZSTD)

    with pytest.raises(ArtifactIntegrityError) as caught:
        load_artifact_bytes(sha, encoding=ZSTD, expected_bytes=1000, client=store, bucket=BUCKET)

    assert caught.value.finding is ArtifactIntegrityFinding.digest_mismatch


def test_a_reader_that_skips_decoding_is_caught(store: FakeS3, monkeypatch: pytest.MonkeyPatch) -> None:
    raw = b"opt converged\n" * 300
    sha = _put(store, raw, ZSTD)
    monkeypatch.setattr(artifact_storage, "_decoded_body", lambda stored, **_kw: stored)

    with pytest.raises(ArtifactIntegrityError):
        load_artifact_bytes(sha, encoding=ZSTD, expected_bytes=len(raw), client=store, bucket=BUCKET)


def test_an_uploaded_object_is_written_raw_and_read_back(store: FakeS3, db_session) -> None:
    raw = b"Entering Gaussian System\n" * 40
    sha = _sha(raw)

    uri = store_artifact(raw, sha, client=store, bucket=BUCKET)

    assert uri == f"s3://{BUCKET}/{sha[:2]}/{sha}"
    assert store.buckets[BUCKET] == {f"{sha[:2]}/{sha}": raw}
    assert load_artifact_bytes(sha, encoding=IDENTITY, expected_bytes=len(raw), client=store, bucket=BUCKET) == raw


def test_the_same_raw_bytes_uploaded_twice_are_one_object(store: FakeS3, db_session) -> None:
    raw = b"Entering Gaussian System\n" * 40
    sha = _sha(raw)

    first = store_artifact(raw, sha, client=store, bucket=BUCKET)
    second = store_artifact(raw, sha, client=store, bucket=BUCKET)

    assert first == second
    assert len(store.buckets[BUCKET]) == 1
    assert [w for w in store.writes if w[0] == "put_object"] == [("put_object", f"{sha[:2]}/{sha}")]


def _client_calls(tree: ast.AST) -> list[int]:
    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get_object"
    ]


def test_stored_bytes_are_fetched_only_where_they_are_decoded() -> None:
    """One reader decodes; the other fetches are the operator copy tool's, which decodes before it hashes."""
    backend = Path(__file__).resolve().parents[2]
    allowed = {
        backend / "app" / "services" / "artifact_storage.py",
        backend / "app" / "services" / "artifact_compression.py",
        backend / "scripts" / "ops" / "migrate_object_store.py",
    }
    found = {}
    for root in ("app", "scripts"):
        for path in (backend / root).rglob("*.py"):
            lines = _client_calls(ast.parse(path.read_text()))
            if lines:
                found[path] = lines
    assert set(found) <= allowed, sorted(str(p) for p in set(found) - allowed)
    assert backend / "app" / "services" / "artifact_storage.py" in found
