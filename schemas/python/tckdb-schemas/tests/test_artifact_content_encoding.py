"""``ArtifactIn.content_encoding``: a zstd frame on the wire, the raw file everywhere after."""

from __future__ import annotations

import base64
import hashlib

import pytest
import zstandard
from pydantic import ValidationError

from tckdb_schemas.common import SchemaBase
from tckdb_schemas.fragments.artifact import (
    MAX_ARTIFACT_BYTES,
    MAX_TOTAL_UPLOAD_BYTES,
    ArtifactCarryingRequest,
    ArtifactIn,
)

RAW = (b"Entering Gaussian System, Link 0=g16\n" + b"0123456789abcdef\n" * 400)
MIB = 1024 * 1024


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _frame(data: bytes = RAW, *, sized: bool = True, level: int = 3) -> bytes:
    return zstandard.ZstdCompressor(level=level, write_content_size=sized).compress(data)


def _zstd(frame: bytes, raw: bytes = RAW, **overrides) -> dict:
    payload = {
        "kind": "ancillary",
        "filename": "note.txt",
        "content_base64": _b64(frame),
        "content_encoding": "zstd",
        "sha256": _sha(raw),
        "bytes": len(raw),
    }
    payload.update(overrides)
    return {key: value for key, value in payload.items() if value is not None}


def _code(exc: ValidationError) -> str:
    return exc.errors()[0]["ctx"]["error"].code


def _refused(payload: dict) -> str:
    with pytest.raises(ValidationError) as caught:
        ArtifactIn.model_validate(payload)
    return _code(caught.value)


@pytest.mark.parametrize("sized", [True, False])
def test_a_zstd_artifact_validates_to_the_raw_file(sized):
    artifact = ArtifactIn.model_validate(_zstd(_frame(sized=sized)))

    assert artifact.content_encoding == "identity"
    assert base64.b64decode(artifact.content_base64, validate=True) == RAW
    assert (artifact.sha256, artifact.bytes) == (_sha(RAW), len(RAW))


def test_identity_is_the_default_and_is_left_alone():
    payload = {"kind": "ancillary", "filename": "note.txt", "content_base64": _b64(RAW)}

    artifact = ArtifactIn.model_validate(payload)
    explicit = ArtifactIn.model_validate({**payload, "content_encoding": "identity"})

    assert artifact == explicit
    assert artifact.content_encoding == "identity"
    assert artifact.content_base64 == _b64(RAW)
    assert artifact.model_dump(mode="json")["content_base64"] == _b64(RAW)


def test_an_unknown_encoding_is_refused():
    with pytest.raises(ValidationError):
        ArtifactIn.model_validate(_zstd(_frame(), content_encoding="gzip"))


@pytest.mark.parametrize(
    "frame",
    [
        pytest.param(b"this is not a zstd frame", id="garbage"),
        pytest.param(_frame()[:-6], id="truncated-sized"),
        pytest.param(_frame(sized=False)[:-6], id="truncated-unsized"),
        pytest.param(_frame() + _frame(), id="two-frames-sized"),
        pytest.param(_frame(sized=False) + _frame(sized=False), id="two-frames-unsized"),
        pytest.param(_frame() + b"trailing junk", id="junk-tail-sized"),
        pytest.param(_frame(sized=False) + b"trailing junk", id="junk-tail-unsized"),
    ],
)
def test_a_bad_frame_is_refused_and_never_kept(frame):
    assert _refused(_zstd(frame)) == "artifact_decompression_failed"


def test_a_frame_that_claims_a_size_past_the_declared_bytes_is_refused_without_decompressing(monkeypatch):
    zeros = bytes(70 * MIB)
    frame = _frame(zeros)
    assert len(frame) < 10_000

    def boom(*args, **kwargs):
        raise AssertionError("decompressor reached")

    monkeypatch.setattr(zstandard, "ZstdDecompressor", boom)

    assert _refused(_zstd(frame, raw=b"x" * 1000)) == "artifact_decompressed_too_large"


def test_a_frame_with_no_size_header_cannot_expand_past_the_declared_bytes():
    frame = _frame(bytes(70 * MIB), sized=False)
    assert zstandard.frame_content_size(frame) == -1

    assert _refused(_zstd(frame, raw=b"x" * 1000)) == "artifact_decompressed_too_large"


def test_a_frame_whose_header_understates_its_size_is_refused():
    frame = bytearray(_frame(bytes(70 * MIB)))
    # Content size sits in the four bytes after magic, frame descriptor and window descriptor.
    frame[6:10] = (1000).to_bytes(4, "little")

    assert _refused(_zstd(bytes(frame), raw=b"x" * 1000)) in {
        "artifact_decompressed_too_large",
        "artifact_decompression_failed",
    }


def test_declared_bytes_over_the_per_file_cap_are_refused_before_any_decode(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("decompressor reached")

    monkeypatch.setattr(zstandard, "ZstdDecompressor", boom)

    assert _refused(_zstd(_frame(), bytes=MAX_ARTIFACT_BYTES + 1)) == "artifact_too_large"


def test_a_file_exactly_at_the_cap_is_not_over_it():
    raw = bytes(MAX_ARTIFACT_BYTES)

    artifact = ArtifactIn.model_validate(_zstd(_frame(raw), raw))

    assert artifact.bytes == MAX_ARTIFACT_BYTES


def test_a_wrong_raw_sha256_is_refused():
    assert _refused(_zstd(_frame(), sha256=_sha(b"other"))) == "artifact_sha256_mismatch"


def test_a_wrong_raw_size_is_refused():
    assert _refused(_zstd(_frame(), bytes=len(RAW) + 1)) == "artifact_size_mismatch"
    assert _refused(_zstd(_frame(), bytes=len(RAW) - 1)) == "artifact_decompressed_too_large"


@pytest.mark.parametrize("missing", ["sha256", "bytes"])
def test_a_zstd_artifact_must_declare_the_raw_sha256_and_size(missing):
    with pytest.raises(ValidationError) as caught:
        ArtifactIn.model_validate(_zstd(_frame(), **{missing: None}))
    error = caught.value.errors()[0]["ctx"]["error"]

    assert error.code == "artifact_zstd_declaration_missing"
    assert error.context == {"missing": [missing]}


def test_a_frame_that_is_not_base64_is_refused():
    assert _refused(_zstd(b"", content_base64="not base64 !!")) == "artifact_invalid_base64"
    assert _refused(_zstd(b"", content_base64="é" * 8)) == "artifact_invalid_base64"


class _Request(ArtifactCarryingRequest):
    artifacts: list[ArtifactIn]


class _Outer(SchemaBase):
    requests: list[_Request]


def _many(count: int, declared: int) -> list[dict]:
    frame = _frame()
    return [
        _zstd(frame, filename=f"n{i}.txt", bytes=declared, sha256=_sha(RAW)) for i in range(count)
    ]


def test_the_per_request_raw_total_is_refused_before_any_artifact_is_decoded(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("decompressor reached")

    monkeypatch.setattr(zstandard, "ZstdDecompressor", boom)
    each = MAX_ARTIFACT_BYTES
    count = MAX_TOTAL_UPLOAD_BYTES // each + 1

    with pytest.raises(ValidationError) as caught:
        _Request.model_validate({"artifacts": _many(count, each)})

    assert _code(caught.value) == "artifact_total_size_too_large"


@pytest.mark.parametrize(
    "declared",
    [pytest.param(str(MAX_ARTIFACT_BYTES), id="string"), pytest.param(float(MAX_ARTIFACT_BYTES), id="float")],
)
def test_a_declared_size_the_field_will_coerce_still_counts_toward_the_total(monkeypatch, declared):
    def boom(*args, **kwargs):
        raise AssertionError("decompressor reached")

    monkeypatch.setattr(zstandard, "ZstdDecompressor", boom)
    count = MAX_TOTAL_UPLOAD_BYTES // MAX_ARTIFACT_BYTES + 1

    with pytest.raises(ValidationError) as caught:
        _Request.model_validate({"artifacts": _many(count, declared)})

    assert _code(caught.value) == "artifact_total_size_too_large"


def test_a_coerced_oversized_declared_size_is_refused_per_file(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("decompressor reached")

    monkeypatch.setattr(zstandard, "ZstdDecompressor", boom)

    with pytest.raises(ValidationError) as caught:
        _Request.model_validate({"artifacts": _many(1, str(MAX_ARTIFACT_BYTES + 1))})

    assert _code(caught.value) == "artifact_too_large"


def test_decoded_bytes_are_held_to_the_total_even_when_the_declarations_were_not(monkeypatch):
    monkeypatch.setattr("tckdb_schemas.fragments.artifact.MAX_TOTAL_UPLOAD_BYTES", 2 * len(RAW) + 1)
    monkeypatch.setattr("tckdb_schemas.fragments.artifact.check_declared_artifact_totals", lambda data: None)

    with pytest.raises(ValidationError) as caught:
        _Request.model_validate({"artifacts": _many(3, len(RAW))})

    assert _code(caught.value) == "artifact_total_size_too_large"


def test_a_frame_is_decompressed_once(monkeypatch):
    calls = []
    real = zstandard.ZstdDecompressor

    def counting(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(zstandard, "ZstdDecompressor", counting)

    ArtifactIn.model_validate(_zstd(_frame()))

    assert len(calls) == 1


def test_the_total_counts_identity_artifacts_beside_zstd_ones(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("decompressor reached")

    monkeypatch.setattr(zstandard, "ZstdDecompressor", boom)
    big_identity = {
        "kind": "ancillary",
        "filename": "big.txt",
        "content_base64": _b64(bytes(MAX_ARTIFACT_BYTES)),
    }
    zstd_entry = _zstd(_frame(), bytes=MAX_ARTIFACT_BYTES)
    artifacts = [big_identity, big_identity, big_identity, zstd_entry]
    assert 3 * MAX_ARTIFACT_BYTES + MAX_ARTIFACT_BYTES > MAX_TOTAL_UPLOAD_BYTES

    with pytest.raises(ValidationError) as caught:
        _Request.model_validate({"artifacts": artifacts})

    assert _code(caught.value) == "artifact_total_size_too_large"


def test_the_total_is_found_in_a_nested_body(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("decompressor reached")

    monkeypatch.setattr(zstandard, "ZstdDecompressor", boom)
    count = MAX_TOTAL_UPLOAD_BYTES // MAX_ARTIFACT_BYTES + 1

    class _Nested(ArtifactCarryingRequest):
        groups: list[_Request]

    with pytest.raises(ValidationError) as caught:
        _Nested.model_validate({"groups": [{"artifacts": _many(count, MAX_ARTIFACT_BYTES)}]})

    assert _code(caught.value) == "artifact_total_size_too_large"


def test_a_request_with_no_zstd_artifact_is_not_pre_checked_for_size():
    """An identity-only request keeps today's behaviour: the size rules run at persistence."""
    artifacts = [{"kind": "ancillary", "filename": "a.txt", "content_base64": _b64(b"abc")}]

    assert _Request.model_validate({"artifacts": artifacts}).artifacts[0].bytes is None


def test_a_request_within_the_total_decodes_every_artifact():
    request = _Request.model_validate({"artifacts": _many(3, len(RAW))})

    assert [a.content_encoding for a in request.artifacts] == ["identity"] * 3
    assert all(base64.b64decode(a.content_base64) == RAW for a in request.artifacts)


def test_the_wire_form_is_re_emitted_only_when_asked():
    frame = _frame()
    request = _Request.model_validate({"artifacts": [_zstd(frame)]})

    plain = request.model_dump(mode="json")["artifacts"][0]
    assert (plain["content_encoding"], plain["content_base64"]) == ("identity", _b64(RAW))

    wire = request.model_dump(mode="json", context={"artifact_wire_form": True})["artifacts"][0]
    assert (wire["content_encoding"], wire["content_base64"]) == ("zstd", _b64(frame))
    assert (wire["sha256"], wire["bytes"]) == (_sha(RAW), len(RAW))


def test_the_wire_form_validates_again_to_the_same_raw_file():
    request = _Request.model_validate({"artifacts": [_zstd(_frame())]})
    dumped = request.model_dump(mode="json", context={"artifact_wire_form": True})

    again = _Request.model_validate(dumped)

    assert again == request


def test_the_wire_form_of_an_identity_artifact_is_identity():
    payload = {"kind": "ancillary", "filename": "a.txt", "content_base64": _b64(RAW)}
    request = _Request.model_validate({"artifacts": [payload]})

    wire = request.model_dump(mode="json", context={"artifact_wire_form": True})["artifacts"][0]

    assert (wire["content_encoding"], wire["content_base64"]) == ("identity", _b64(RAW))
