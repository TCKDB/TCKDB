"""An idempotency key covers the artifact's raw file, not the encoding it travelled in."""

from __future__ import annotations

from collections.abc import Callable

import pytest
import zstandard
from sqlalchemy import func, select

from app.db.models.calculation import Calculation, CalculationArtifact
from app.db.models.idempotency import IdempotencyRecord
from app.db.models.upload_job import UploadJob
from app.services import artifact_storage
from tests._fakes.s3 import FakeS3
from tests.api.artifact_urls import artifacts_url
from tests.api.test_api_artifact_zstd_uploads import (
    BODY_ROUTES,
    FREQ_LOG,
    NOTE,
    _sha,
    identity_artifact,
    zstd_artifact,
)
from tests.api.test_api_calculation_artifacts import _create_calc_via_conformer_upload

BUCKET = artifact_storage.S3_BUCKET
REPLAYED = "Idempotency-Replayed"
KEY = "artifact-transport-key-0001"

CASES = ["calculation-artifacts", "computed-species", "jobs-computed-reaction"]


@pytest.fixture(autouse=True)
def store(monkeypatch) -> FakeS3:
    fake = FakeS3({BUCKET: {}})
    monkeypatch.setattr(artifact_storage, "_get_s3_client", lambda config=None: fake)
    return fake


def _sender(client, case: str) -> Callable[..., object]:
    """``send(artifacts, key)`` posting to ``case``'s one route, always at the same URL."""
    if case == "calculation-artifacts":
        url = artifacts_url(client, _create_calc_via_conformer_upload(client))
        return lambda artifacts, key=KEY: client.post(
            url, json={"artifacts": artifacts}, headers={"Idempotency-Key": key} if key else {}
        )
    route = case.removeprefix("jobs-")
    build, direct_url, job_url = BODY_ROUTES[route]
    url = job_url if case.startswith("jobs-") else direct_url
    return lambda artifacts, key=KEY: client.post(
        url, json=build(artifacts), headers={"Idempotency-Key": key} if key else {}
    )


def _counts(db_session, store: FakeS3) -> tuple[int, int, int, int]:
    db_session.expire_all()
    return (
        db_session.scalar(select(func.count()).select_from(CalculationArtifact)),
        db_session.scalar(select(func.count()).select_from(Calculation)),
        db_session.scalar(select(func.count()).select_from(UploadJob)),
        len(store.buckets[BUCKET]),
    )


def _records(db_session) -> int:
    db_session.expire_all()
    return db_session.scalar(select(func.count()).select_from(IdempotencyRecord))


def _frame(data: bytes, level: int) -> bytes:
    return zstandard.ZstdCompressor(level=level).compress(data)


def _assert_replay(first, again, db_session, store, before) -> None:
    assert first.status_code in (201, 202), first.text[:400]
    assert again.status_code == first.status_code, again.text[:400]
    assert again.json() == first.json()
    assert again.headers.get(REPLAYED) == "true"
    assert _counts(db_session, store) == before


@pytest.mark.parametrize("case", CASES)
def test_the_same_file_resent_in_the_other_encoding_replays(client, db_session, store, case):
    send = _sender(client, case)

    first = send([identity_artifact(FREQ_LOG, filename="freq.log")])
    before = _counts(db_session, store)
    again = send([zstd_artifact(FREQ_LOG, filename="freq.log")])

    _assert_replay(first, again, db_session, store, before)


@pytest.mark.parametrize("case", CASES)
def test_the_same_file_resent_as_identity_after_zstd_replays(client, db_session, store, case):
    send = _sender(client, case)

    first = send([zstd_artifact(FREQ_LOG, filename="freq.log")])
    before = _counts(db_session, store)
    again = send([identity_artifact(FREQ_LOG, filename="freq.log")])

    _assert_replay(first, again, db_session, store, before)


@pytest.mark.parametrize("case", CASES)
def test_the_same_file_at_another_zstd_level_replays(client, db_session, store, case):
    send = _sender(client, case)
    low = zstd_artifact(FREQ_LOG, filename="freq.log", frame=_frame(FREQ_LOG, 3))
    high = zstd_artifact(FREQ_LOG, filename="freq.log", frame=_frame(FREQ_LOG, 19))
    assert low["content_base64"] != high["content_base64"], "the two levels must differ on the wire"

    first = send([low])
    before = _counts(db_session, store)
    again = send([high])

    _assert_replay(first, again, db_session, store, before)


def _changed(data: bytes) -> bytes:
    flipped = bytearray(data)
    flipped[10] ^= 1
    return bytes(flipped)


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize(
    ("first_encoding", "second_encoding"), [("identity", "identity"), ("identity", "zstd"), ("zstd", "zstd")]
)
def test_one_changed_byte_under_the_same_key_conflicts(client, db_session, store, case, first_encoding, second_encoding):
    send = _sender(client, case)
    make = {"identity": identity_artifact, "zstd": zstd_artifact}

    first = send([make[first_encoding](FREQ_LOG, filename="freq.log")])
    before = _counts(db_session, store)
    other = send([make[second_encoding](_changed(FREQ_LOG), filename="freq.log")])

    assert first.status_code in (201, 202)
    assert (other.status_code, other.json()["code"]) == (409, "idempotency_conflict")
    assert _counts(db_session, store) == before


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("encoding", ["identity", "zstd"])
def test_the_same_file_under_another_filename_conflicts(client, db_session, store, case, encoding):
    send = _sender(client, case)
    make = {"identity": identity_artifact, "zstd": zstd_artifact}[encoding]

    send([identity_artifact(FREQ_LOG, filename="freq.log")])
    other = send([make(FREQ_LOG, filename="renamed.log")])

    assert (other.status_code, other.json()["code"]) == (409, "idempotency_conflict")


@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("encoding", ["identity", "zstd"])
def test_the_same_file_under_another_kind_conflicts(client, db_session, store, case, encoding):
    send = _sender(client, case)
    make = {"identity": identity_artifact, "zstd": zstd_artifact}[encoding]

    send([identity_artifact(NOTE, kind="ancillary", filename="note.txt")])
    other = send([make(NOTE, kind="ancillary", filename="note.dat")])
    kind_changed = send([make(NOTE, kind="input", filename="note.in")])

    assert (other.status_code, other.json()["code"]) == (409, "idempotency_conflict")
    assert (kind_changed.status_code, kind_changed.json()["code"]) == (409, "idempotency_conflict")


def test_a_zstd_artifact_missing_a_declaration_is_refused_and_no_receipt_is_written(client, db_session, store):
    send = _sender(client, "calculation-artifacts")

    for missing in ("sha256", "bytes"):
        refused = send([zstd_artifact(FREQ_LOG, **{missing: None})])
        assert (refused.status_code, refused.json()["code"]) == (422, "artifact_zstd_declaration_missing")
        assert _records(db_session) == 0

    fresh = send([zstd_artifact(FREQ_LOG)])
    assert fresh.status_code == 201
    assert REPLAYED not in fresh.headers
    assert _records(db_session) == 1


@pytest.mark.parametrize("case", ["computed-species", "jobs-computed-reaction"])
def test_a_zstd_artifact_missing_a_declaration_is_refused_on_a_bundle_and_a_job_route(client, db_session, store, case):
    send = _sender(client, case)

    refused = send([zstd_artifact(FREQ_LOG, sha256=None)])

    assert (refused.status_code, refused.json()["code"]) == (422, "artifact_zstd_declaration_missing")
    assert _records(db_session) == 0


def test_a_corrupt_frame_with_the_right_declarations_is_refused_not_replayed(client, db_session, store):
    send = _sender(client, "calculation-artifacts")
    assert send([identity_artifact(FREQ_LOG)]).status_code == 201

    refused = send([zstd_artifact(FREQ_LOG, frame=b"not a frame")])

    assert (refused.status_code, refused.json()["code"]) == (422, "artifact_decompression_failed")
    assert _counts(db_session, store)[0] == 1


def test_invalid_base64_is_refused_and_no_receipt_is_written(client, db_session, store):
    send = _sender(client, "calculation-artifacts")
    bad = {"kind": "output_log", "filename": "run.log", "content_base64": "not base64!"}

    refused = send([bad])

    assert (refused.status_code, refused.json()["code"]) == (422, "artifact_invalid_base64")
    assert _records(db_session) == 0
    assert send([identity_artifact(FREQ_LOG)]).status_code == 201


def test_an_identity_artifact_with_a_wrong_declaration_does_not_replay_a_stored_success(client, db_session, store):
    send = _sender(client, "calculation-artifacts")
    assert send([identity_artifact(FREQ_LOG)]).status_code == 201
    wrong = identity_artifact(FREQ_LOG) | {"sha256": _sha(NOTE), "bytes": len(NOTE)}

    other = send([wrong])

    assert other.status_code != 201
    assert REPLAYED not in other.headers
    assert _counts(db_session, store)[0] == 1


def test_a_request_without_a_key_is_unaffected(client, db_session, store):
    send = _sender(client, "calculation-artifacts")

    assert send([identity_artifact(FREQ_LOG)], None).status_code == 201
    assert send([zstd_artifact(FREQ_LOG)], None).status_code == 201
    assert _records(db_session) == 0
