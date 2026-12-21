"""Tests for artifact validation and S3 content-addressed storage."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

from app.db.models.common import ArtifactKind, ArtifactStorageEncoding
from app.services.artifact_storage import (
    MAX_ARTIFACT_BYTES,
    MAX_TOTAL_UPLOAD_BYTES,
    ArtifactIntegrityError,
    ArtifactStorageUnavailable,
    ArtifactValidationError,
    _ensure_bucket,
    _get_s3_client,
    content_addressed_key,
    load_artifact_bytes,
    store_artifact,
    validate_artifact,
    validate_total_upload_size,
)
from tests.services._live_object_store import (
    store_description,
    store_server_header,
    unavailable,
)

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
GAUSSIAN_OPT_LOG = FIXTURES / "gaussian" / "opt_g09.log"
GAUSSIAN_FREQ_LOG = FIXTURES / "gaussian" / "freq_g09.log"
ORCA_OPT_LOG = FIXTURES / "orca" / "opt_orca.out"

# Dedicated test bucket so tests don't pollute the dev bucket — and one bucket
# per xdist worker, because the ``s3_test_bucket`` fixture below is
# function-scoped and *deletes the bucket* at teardown. Sharing one name across
# workers means one worker's teardown drops the bucket, and its objects, out
# from under another worker's test. Unlike the database, the object store is
# a single shared service, so the isolation has to be in the name.
#
# S3 bucket names allow only lowercase alphanumerics, hyphens and dots, so the
# worker id is normalised rather than interpolated raw.
_XDIST_WORKER = re.sub(
    r"[^a-z0-9-]+", "-", os.environ.get("PYTEST_XDIST_WORKER", "").lower()
).strip("-")
TEST_BUCKET = (
    f"tckdb-artifacts-test-{_XDIST_WORKER}" if _XDIST_WORKER else "tckdb-artifacts-test"
)


class _BytesBody:
    def __init__(self, content: bytes) -> None:
        self.content = content

    def read(self) -> bytes:
        return self.content


class _ReadClient:
    def __init__(self, content: bytes) -> None:
        self.content = content

    def get_object(self, **_kwargs):
        return {"Body": _BytesBody(self.content)}


# ---------------------------------------------------------------------------
# Signature validation
# ---------------------------------------------------------------------------


XTB_LOG = Path(__file__).resolve().parents[1] / "fixtures" / "xtb" / "opt_freq_gfn2_ethanol.out"


class TestOutputLogSignatureValidation:
    """output_log artifacts must match a known ESS header."""

    def test_gaussian_log_accepted(self):
        content = GAUSSIAN_OPT_LOG.read_bytes()
        sha = validate_artifact(content, ArtifactKind.output_log)
        assert len(sha) == 64

    def test_gaussian_freq_log_accepted(self):
        content = GAUSSIAN_FREQ_LOG.read_bytes()
        sha = validate_artifact(content, ArtifactKind.output_log)
        assert len(sha) == 64

    def test_orca_log_accepted(self):
        content = ORCA_OPT_LOG.read_bytes()
        sha = validate_artifact(content, ArtifactKind.output_log)
        assert len(sha) == 64

    def test_xtb_log_accepted(self):
        content = XTB_LOG.read_bytes()
        sha = validate_artifact(content, ArtifactKind.output_log)
        assert len(sha) == 64

    def test_cap_admits_largest_real_deposit_log(self):
        """A 56.4 MB Gaussian log (an H-abstraction deposit) is under the per-artifact cap."""
        content = b"Entering Gaussian System\n" + b" " * (56_383_482 - len(b"Entering Gaussian System\n"))
        assert len(content) == 56_383_482
        assert len(validate_artifact(content, ArtifactKind.output_log)) == 64

    def test_non_xtb_dot_out_still_rejected(self):
        content = b"  some program\n  total energy -1.0 Eh\n" * 20
        with pytest.raises(ArtifactValidationError, match="does not match any known ESS"):
            validate_artifact(content, ArtifactKind.output_log)

    def test_unknown_ess_rejected(self):
        content = b"This is not a real ESS output log file.\n" * 10
        with pytest.raises(ArtifactValidationError, match="does not match any known ESS"):
            validate_artifact(content, ArtifactKind.output_log)

    def test_python_script_rejected(self):
        content = b"#!/usr/bin/env python3\nimport os\nos.system('rm -rf /')\n"
        with pytest.raises(ArtifactValidationError, match="does not match any known ESS"):
            validate_artifact(content, ArtifactKind.output_log)


# ---------------------------------------------------------------------------
# Integrity checks
# ---------------------------------------------------------------------------


class TestIntegrityValidation:
    """SHA-256 and size declarations must match content."""

    def test_correct_sha256_accepted(self):
        content = GAUSSIAN_OPT_LOG.read_bytes()
        expected_sha = hashlib.sha256(content).hexdigest()
        sha = validate_artifact(
            content, ArtifactKind.output_log, declared_sha256=expected_sha
        )
        assert sha == expected_sha

    def test_wrong_sha256_rejected(self):
        content = GAUSSIAN_OPT_LOG.read_bytes()
        with pytest.raises(ArtifactValidationError, match="SHA-256 mismatch"):
            validate_artifact(
                content, ArtifactKind.output_log, declared_sha256="a" * 64
            )

    def test_correct_size_accepted(self):
        content = GAUSSIAN_OPT_LOG.read_bytes()
        validate_artifact(
            content, ArtifactKind.output_log, declared_bytes=len(content)
        )

    def test_wrong_size_rejected(self):
        content = GAUSSIAN_OPT_LOG.read_bytes()
        with pytest.raises(ArtifactValidationError, match="Size mismatch"):
            validate_artifact(
                content, ArtifactKind.output_log, declared_bytes=len(content) + 1
            )


def test_load_artifact_bytes_verifies_digest_and_size() -> None:
    content = b"preserved artifact bytes"
    sha256 = hashlib.sha256(content).hexdigest()

    loaded = load_artifact_bytes(
        sha256,
        encoding=ArtifactStorageEncoding.identity,
        expected_bytes=len(content),
        client=_ReadClient(content),
        bucket=TEST_BUCKET,
    )

    assert loaded == content


def test_load_artifact_bytes_rejects_digest_mismatch() -> None:
    with pytest.raises(ArtifactIntegrityError, match="digest verification failed"):
        load_artifact_bytes(
            "a" * 64,
            encoding=ArtifactStorageEncoding.identity,
            client=_ReadClient(b"corrupted bytes"),
            bucket=TEST_BUCKET,
        )


def test_load_artifact_bytes_rejects_size_mismatch() -> None:
    content = b"preserved artifact bytes"
    sha256 = hashlib.sha256(content).hexdigest()
    with pytest.raises(ArtifactIntegrityError, match="size verification failed"):
        load_artifact_bytes(
            sha256,
            encoding=ArtifactStorageEncoding.identity,
            expected_bytes=len(content) + 1,
            client=_ReadClient(content),
            bucket=TEST_BUCKET,
        )


# ---------------------------------------------------------------------------
# Size limits
# ---------------------------------------------------------------------------


class TestSizeLimits:
    def test_empty_file_rejected(self):
        with pytest.raises(ArtifactValidationError, match="empty"):
            validate_artifact(b"", ArtifactKind.output_log)

    def test_oversized_file_rejected(self):
        content = b"Entering Gaussian System\n" + b"x" * (MAX_ARTIFACT_BYTES + 1 - 25)
        with pytest.raises(ArtifactValidationError, match="exceeds maximum size"):
            validate_artifact(content, ArtifactKind.output_log)

    def test_total_upload_size_accepted(self):
        validate_total_upload_size([1000, 2000, 3000])

    def test_total_upload_size_rejected(self):
        with pytest.raises(ArtifactValidationError, match="Total artifact upload size"):
            validate_total_upload_size([MAX_TOTAL_UPLOAD_BYTES, 1])


# ---------------------------------------------------------------------------
# Text validation
# ---------------------------------------------------------------------------


class TestTextValidation:
    """Text artifact kinds must be valid UTF-8."""

    def test_valid_utf8_accepted(self):
        content = b"Entering Gaussian System\nSCF Done\n"
        validate_artifact(content, ArtifactKind.output_log)

    def test_binary_in_text_kind_rejected(self):
        content = b"Entering Gaussian System\n\xff\xfe\x00\x01"
        with pytest.raises(ArtifactValidationError, match="valid UTF-8"):
            validate_artifact(content, ArtifactKind.output_log)

    def test_binary_checkpoint_accepted(self):
        """checkpoint kind allows binary content (no text check)."""
        content = b"\x00\x01\x02\x03\xff\xfe binary checkpoint data"
        validate_artifact(content, ArtifactKind.checkpoint)


# ---------------------------------------------------------------------------
# Non-log kinds (no signature required)
# ---------------------------------------------------------------------------


class TestNonLogKinds:
    def test_input_file_no_signature_required(self):
        content = b"%mem=32GB\n%nproc=8\n#p wb97xd/def2tzvp opt\n\ntitle\n\n0 1\n"
        sha = validate_artifact(content, ArtifactKind.input)
        assert len(sha) == 64

    def test_ancillary_no_signature_required(self):
        content = b"some ancillary data\n"
        sha = validate_artifact(content, ArtifactKind.ancillary)
        assert len(sha) == 64


# ---------------------------------------------------------------------------
# S3 content-addressed storage (requires a running S3-compatible store)
# ---------------------------------------------------------------------------


@pytest.fixture()
def _requires_live_store():
    """Skip without a store locally; fail without one on CI.

    This was a ``skipif`` on "object store not running", evaluated on CI too, so
    an object store the suite could not reach made this whole class skip
    and the gate pass. See :mod:`tests.services._live_object_store`.
    """
    if store_server_header() is None:
        unavailable(f"{store_description()} did not answer ListBuckets")


@pytest.fixture()
def s3_test_bucket():
    """Create a dedicated test bucket and clean up after."""
    client = _get_s3_client()
    _ensure_bucket(client)
    # Ensure test bucket exists
    try:
        client.head_bucket(Bucket=TEST_BUCKET)
    except Exception:
        client.create_bucket(Bucket=TEST_BUCKET)

    yield client, TEST_BUCKET

    # Cleanup: delete all objects in test bucket
    try:
        response = client.list_objects_v2(Bucket=TEST_BUCKET)
        for obj in response.get("Contents", []):
            client.delete_object(Bucket=TEST_BUCKET, Key=obj["Key"])
        client.delete_bucket(Bucket=TEST_BUCKET)
    except Exception:
        pass


@pytest.mark.usefixtures("_requires_live_store")
class TestS3Storage:
    def test_key_layout(self):
        sha = "a577811dc7167bfc1234567890abcdef1234567890abcdef1234567890abcdef"
        key = content_addressed_key(sha)
        assert key == f"a5/{sha}"

    def test_store_returns_s3_uri(self, s3_test_bucket):
        client, bucket = s3_test_bucket
        content = GAUSSIAN_OPT_LOG.read_bytes()
        sha = hashlib.sha256(content).hexdigest()

        uri = store_artifact(content, sha, client=client, bucket=bucket)
        assert uri.startswith(f"s3://{bucket}/")
        assert sha in uri

    def test_stored_content_matches(self, s3_test_bucket):
        client, bucket = s3_test_bucket
        content = GAUSSIAN_OPT_LOG.read_bytes()
        sha = hashlib.sha256(content).hexdigest()

        store_artifact(content, sha, client=client, bucket=bucket)

        # Retrieve and verify
        key = content_addressed_key(sha)
        response = client.get_object(Bucket=bucket, Key=key)
        stored = response["Body"].read()
        assert stored == content

    def test_dedup_same_content(self, s3_test_bucket):
        client, bucket = s3_test_bucket
        content = GAUSSIAN_OPT_LOG.read_bytes()
        sha = hashlib.sha256(content).hexdigest()

        uri1 = store_artifact(content, sha, client=client, bucket=bucket)
        uri2 = store_artifact(content, sha, client=client, bucket=bucket)
        assert uri1 == uri2

    def test_dedup_rejects_corrupt_existing_object(self, s3_test_bucket):
        client, bucket = s3_test_bucket
        expected = GAUSSIAN_OPT_LOG.read_bytes()
        sha = hashlib.sha256(expected).hexdigest()
        key = content_addressed_key(sha)
        client.put_object(Bucket=bucket, Key=key, Body=b"corrupt")

        with pytest.raises(ArtifactIntegrityError, match="digest verification"):
            store_artifact(expected, sha, client=client, bucket=bucket)

    def test_different_files_different_keys(self, s3_test_bucket):
        client, bucket = s3_test_bucket

        content1 = GAUSSIAN_OPT_LOG.read_bytes()
        sha1 = hashlib.sha256(content1).hexdigest()
        uri1 = store_artifact(content1, sha1, client=client, bucket=bucket)

        content2 = GAUSSIAN_FREQ_LOG.read_bytes()
        sha2 = hashlib.sha256(content2).hexdigest()
        uri2 = store_artifact(content2, sha2, client=client, bucket=bucket)

        assert uri1 != uri2


def test_store_artifact_wraps_a_dead_endpoint_on_every_arm() -> None:
    """A direct caller must never see a raw botocore exception.

    ``load_artifact_bytes`` grew this arm; ``store_artifact`` did not, and
    the difference was invisible because most callers reach it through
    ``_store_and_record``, whose broad ``except`` relabels anything.
    Archive restore calls it directly, and a direct caller got
    ``EndpointConnectionError`` -- which is not a ``ClientError`` and so
    sails past every ``except ArtifactStorageUnavailable`` downstream.
    """
    from botocore.exceptions import EndpointConnectionError

    content = b"Entering Gaussian System, storable\n"
    sha = hashlib.sha256(content).hexdigest()

    class _DeadOnHead:
        def head_bucket(self, **_kwargs):
            return {}

        def head_object(self, **_kwargs):
            raise EndpointConnectionError(endpoint_url="http://127.0.0.1:9000")

    class _DeadOnPut:
        def head_bucket(self, **_kwargs):
            return {}

        def head_object(self, **_kwargs):
            raise ClientError(
                {"Error": {"Code": "404", "Message": "nope"}}, "HeadObject"
            )

        def put_object(self, **_kwargs):
            raise EndpointConnectionError(endpoint_url="http://127.0.0.1:9000")

    class _DeadOnBucket:
        def head_bucket(self, **_kwargs):
            raise EndpointConnectionError(endpoint_url="http://127.0.0.1:9000")

    for client in (_DeadOnBucket(), _DeadOnHead(), _DeadOnPut()):
        with pytest.raises(ArtifactStorageUnavailable, match="127.0.0.1:9000"):
            store_artifact(content, sha, client=client, bucket="b")


def test_store_artifact_wraps_a_refusing_put() -> None:
    """A ``ClientError`` on the write is a storage failure, not a 500."""
    content = b"Entering Gaussian System, storable\n"
    sha = hashlib.sha256(content).hexdigest()

    class _RefusingPut:
        def head_bucket(self, **_kwargs):
            return {}

        def head_object(self, **_kwargs):
            raise ClientError(
                {"Error": {"Code": "NoSuchKey", "Message": "nope"}}, "HeadObject"
            )

        def put_object(self, **_kwargs):
            raise ClientError(
                {"Error": {"Code": "AccessDenied", "Message": "no"}}, "PutObject"
            )

    with pytest.raises(ArtifactStorageUnavailable, match="AccessDenied"):
        store_artifact(content, sha, client=_RefusingPut(), bucket="b")
