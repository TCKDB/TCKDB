"""The idempotency payload hash covers each artifact as its raw file, not its transport."""

from __future__ import annotations

import base64
import copy
import hashlib

import pytest
import zstandard
from tckdb_schemas.fragments.artifact import _artifact_entries

from app.services.idempotency import (
    canonical_artifacts,
    canonical_payload_hash,
    request_payload_hash,
)

FILE = "".join(f"Entering link {i} cpu {i * i % 97}\n" for i in range(400)).encode()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _identity(data: bytes = FILE, **extra) -> dict:
    return {"kind": "output_log", "filename": "run.log", "content_base64": _b64(data), **extra}


def _zstd(data: bytes = FILE, *, level: int = 3, **override) -> dict:
    frame = zstandard.ZstdCompressor(level=level).compress(data)
    artifact = {
        "kind": "output_log",
        "filename": "run.log",
        "content_base64": _b64(frame),
        "content_encoding": "zstd",
        "sha256": _sha(data),
        "bytes": len(data),
    }
    artifact.update(override)
    return {key: value for key, value in artifact.items() if value is not None}


def _body(*artifacts: dict) -> dict:
    return {"species": [{"label": "H2", "calculations": [{"type": "opt", "artifacts": list(artifacts)}]}]}


# Digests computed by the hash function before artifacts were canonicalised.
ARTIFACT_FREE = [
    (None, "74234e98afe7498fb5daf1f36ac2d78acc339464f950703b8c019892f982b90b"),
    (
        {"b": [1, {"z": None, "a": "é"}], "a": {"k": [True, 1.5, "x"]}},
        "13605e76f32db469ea179bcfc704eb29ebc674d86d7fc00c5e14781455e34d4a",
    ),
    (
        {"species": [{"label": "H2", "calculations": [{"type": "opt", "artifacts": []}]}], "n": 3},
        "92a339eeca1cf1d92b89998bebb844bab708bf70c9d875647c5df51fec7801f2",
    ),
    ([1, 2, [3]], "01dc9285af10c708a373bec6c1e6ac200556d45f2aafb876c04958b9f782e7f9"),
]


@pytest.mark.parametrize(("payload", "digest"), ARTIFACT_FREE)
def test_a_body_without_artifacts_hashes_as_it_always_did(payload, digest):
    assert canonical_payload_hash(payload) == digest
    assert request_payload_hash(payload) == digest


@pytest.mark.parametrize(("payload", "digest"), ARTIFACT_FREE)
def test_a_body_without_artifacts_is_returned_equal(payload, digest):
    assert canonical_artifacts(payload) == payload


def test_identity_and_zstd_of_one_file_hash_alike():
    assert request_payload_hash(_body(_identity())) == request_payload_hash(_body(_zstd()))


def test_two_zstd_levels_of_one_file_hash_alike():
    low, high = _zstd(level=3), _zstd(level=19)
    assert low["content_base64"] != high["content_base64"]
    assert request_payload_hash(_body(low)) == request_payload_hash(_body(high))


def test_an_absent_and_an_explicit_identity_encoding_hash_alike():
    explicit = _identity(content_encoding="identity")
    assert request_payload_hash(_body(_identity())) == request_payload_hash(_body(explicit))


def test_a_changed_byte_changes_the_hash():
    changed = bytearray(FILE)
    changed[5] ^= 1
    base = request_payload_hash(_body(_identity()))
    assert request_payload_hash(_body(_identity(bytes(changed)))) != base
    assert request_payload_hash(_body(_zstd(bytes(changed)))) != base


@pytest.mark.parametrize("field", ["filename", "kind"])
def test_another_field_of_the_artifact_changes_the_hash(field):
    other = _identity()
    other[field] = "ancillary" if field == "kind" else "other.log"
    assert request_payload_hash(_body(other)) != request_payload_hash(_body(_identity()))


def test_a_field_outside_the_artifact_changes_the_hash():
    left, right = _body(_identity()), _body(_zstd())
    right["species"][0]["label"] = "H"
    assert request_payload_hash(left) != request_payload_hash(right)


def test_the_canonical_artifact_holds_the_raw_digest_and_size_and_keeps_the_other_fields():
    (canonical,) = _artifact_dicts(canonical_artifacts(_body(_zstd())))
    assert canonical == {"kind": "output_log", "filename": "run.log", "raw_sha256": _sha(FILE), "raw_bytes": len(FILE)}


def _artifact_dicts(canonical: object) -> list[dict]:
    found: list[dict] = []
    stack = [canonical]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if "raw_sha256" in node:
                found.append(node)
            else:
                stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return found


def test_artifacts_nested_in_lists_are_all_canonicalised():
    other = b"second file\n"
    body = {
        "species": [
            {"calculations": [{"artifacts": [_identity(), _zstd(other, filename="b.log")]}]},
            {"conformers": [{"calculation": {"artifacts": [_zstd()]}}]},
        ],
        "reactions": [{"ts": {"artifacts": [_identity(other, filename="b.log")]}}],
    }
    mirrored = {
        "species": [
            {"calculations": [{"artifacts": [_zstd(), _identity(other, filename="b.log")]}]},
            {"conformers": [{"calculation": {"artifacts": [_identity()]}}]},
        ],
        "reactions": [{"ts": {"artifacts": [_zstd(other, filename="b.log")]}}],
    }
    assert len(_artifact_dicts(canonical_artifacts(body))) == 4
    assert request_payload_hash(body) == request_payload_hash(mirrored)


def test_a_thermoml_shaped_body_counts_as_its_raw_file():
    xml = b"<?xml version='1.0'?><DataReport/>"
    body = {"filename": "paper.xml", "doi": "10.1000/xyz", "rights": "cc-by", "content_base64": _b64(xml)}
    assert canonical_artifacts(body) == {
        "filename": "paper.xml",
        "doi": "10.1000/xyz",
        "rights": "cc-by",
        "raw_sha256": _sha(xml),
        "raw_bytes": len(xml),
    }


def test_the_input_is_not_mutated():
    body = _body(_zstd(), _identity())
    before = copy.deepcopy(body)
    canonical_artifacts(body)
    assert body == before


def test_a_zstd_artifact_is_never_decompressed(monkeypatch):
    def _boom(*_a, **_k):
        raise AssertionError("must not decompress")

    monkeypatch.setattr(zstandard, "ZstdDecompressor", _boom)
    assert _artifact_dicts(canonical_artifacts(_body(_zstd())))


def test_zstd_bytes_spelled_as_text_count_like_the_field_reads_them():
    assert request_payload_hash(_body(_zstd(bytes=str(len(FILE))))) == request_payload_hash(_body(_identity()))


@pytest.mark.parametrize(
    "artifact",
    [
        _identity(content_base64="not base64!"),
        _identity(content_base64="é"),
        _identity(content_base64=""),
        _identity(content_base64=7),
        _identity(content_base64=None),
        _identity(sha256="0" * 64),
        _identity(sha256=_sha(FILE).upper()),
        _identity(bytes=len(FILE) + 1),
        _identity(bytes="x"),
        _identity(content_encoding="gzip"),
        _identity(content_encoding=None),
        _zstd(sha256=None),
        _zstd(bytes=None),
        _zstd(sha256=_sha(FILE).upper()),
        _zstd(sha256="abc"),
        _zstd(sha256=12),
        _zstd(bytes=0),
        _zstd(bytes="x"),
        _zstd(bytes=-3),
    ],
    ids=lambda a: str(sorted(a.items()))[:60],
)
def test_content_that_cannot_be_canonicalised_is_left_as_sent(artifact):
    body = _body(artifact)
    assert canonical_artifacts(body) == body
    assert request_payload_hash(body) == canonical_payload_hash(body)


def test_an_identity_artifact_with_matching_declarations_is_canonicalised():
    declared = _identity(sha256=_sha(FILE), bytes=len(FILE))
    assert request_payload_hash(_body(declared)) == request_payload_hash(_body(_identity()))


def test_null_identity_declarations_count_as_absent():
    nulls = _identity(sha256=None, bytes=None, content_encoding="identity")
    assert request_payload_hash(_body(nulls)) == request_payload_hash(_body(_zstd()))


def test_the_walk_finds_the_dicts_the_schema_walk_finds():
    body = {
        "a": [_identity(), {"b": {"c": [_zstd(), {"d": 1}]}}],
        "e": {"content_base64": "x", "nested": {"content_base64": "not an artifact"}},
        "f": [[_identity(b"y")]],
        "g": "content_base64",
    }
    expected = len(_artifact_entries(body))
    assert expected == 4
    canonical = canonical_artifacts(body)
    untouched = _artifact_entries(canonical)
    # The undecodable dict stays an artifact as sent; every canonicalised one moves to raw_*.
    assert len(_artifact_dicts(canonical)) + len(untouched) == expected
