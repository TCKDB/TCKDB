"""A finished upload job keeps no uploaded file content in its stored request."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Iterator

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

import app.workers.upload_worker as upload_worker
from app.db.models.common import UploadJobKind, UploadJobStatus
from app.db.models.upload_job import UploadJob
from app.services.upload_job_payload import without_artifact_content

GAUSSIAN = (Path(__file__).resolve().parent.parent / "fixtures" / "gaussian" / "opt_g09.log").read_bytes()
ENCODED = base64.b64encode(GAUSSIAN).decode()


def _payload() -> dict:
    return {
        "species": {"smiles": "[H][H]"},
        "calculations": [
            {
                "key": "opt",
                "artifacts": [{"kind": "output_log", "filename": "opt.log", "content_base64": ENCODED}],
            },
            {"key": "sp", "artifacts": []},
        ],
    }


def test_the_scrub_drops_content_and_keeps_the_rest() -> None:
    original = _payload()
    scrubbed = without_artifact_content(original)

    assert "content_base64" not in str(scrubbed)
    assert scrubbed["calculations"][0]["artifacts"][0] == {"kind": "output_log", "filename": "opt.log"}
    assert scrubbed["species"] == original["species"]
    assert ENCODED in str(original), "the input is not mutated"


@pytest.fixture
def worker_db(db_engine, monkeypatch) -> Iterator[Session]:
    monkeypatch.setattr(upload_worker, "SessionLocal", sessionmaker(bind=db_engine, expire_on_commit=False))
    session = Session(bind=db_engine, expire_on_commit=False)
    try:
        yield session
    finally:
        session.close()
        with Session(db_engine) as cleanup:
            with cleanup.begin():
                cleanup.execute(
                    text(
                        "DELETE FROM upload_job WHERE NOT EXISTS ("
                        "SELECT 1 FROM submission WHERE submission.upload_job_id = upload_job.id)"
                    )
                )


def _insert(session: Session, *, attempts: int = 0, max_attempts: int = 3) -> str:
    with session.begin():
        job = UploadJob(
            kind=UploadJobKind.thermo,
            status=UploadJobStatus.queued,
            payload=_payload(),
            attempts=attempts,
            max_attempts=max_attempts,
        )
        session.add(job)
        session.flush()
        return job.id


def _reload(session: Session, job_id: str) -> UploadJob:
    with session.begin():
        session.expire_all()
        return session.get(UploadJob, job_id)


def test_a_completed_job_holds_no_file_content(worker_db, monkeypatch) -> None:
    monkeypatch.setitem(upload_worker._DISPATCH, UploadJobKind.thermo, lambda session, job, policy=None: {"ok": 1})
    job_id = _insert(worker_db)

    assert upload_worker._process_one_cycle() is True

    job = _reload(worker_db, job_id)
    assert job.status == UploadJobStatus.complete
    assert "content_base64" not in str(job.payload)
    assert job.payload["calculations"][0]["artifacts"][0]["filename"] == "opt.log"


def test_a_job_that_will_be_retried_keeps_its_request(worker_db, monkeypatch) -> None:
    def failing(session, job, review_policy=None):
        raise ValueError("boom")

    monkeypatch.setitem(upload_worker._DISPATCH, UploadJobKind.thermo, failing)
    job_id = _insert(worker_db, attempts=0, max_attempts=3)

    assert upload_worker._process_one_cycle() is True

    job = _reload(worker_db, job_id)
    assert job.status == UploadJobStatus.queued
    assert ENCODED in str(job.payload)


def test_a_job_that_failed_for_good_holds_no_file_content(worker_db, monkeypatch) -> None:
    def failing(session, job, review_policy=None):
        raise RuntimeError("kaboom")

    monkeypatch.setitem(upload_worker._DISPATCH, UploadJobKind.thermo, failing)
    job_id = _insert(worker_db, attempts=2, max_attempts=3)

    assert upload_worker._process_one_cycle() is True

    job = _reload(worker_db, job_id)
    assert job.status == UploadJobStatus.failed
    assert "content_base64" not in str(job.payload)


def test_a_job_reaped_after_its_last_attempt_holds_no_file_content(worker_db) -> None:
    job_id = _insert(worker_db, attempts=3, max_attempts=3)

    assert upload_worker._process_one_cycle() is True

    job = _reload(worker_db, job_id)
    assert job.status == UploadJobStatus.failed
    assert "content_base64" not in str(job.payload)


def test_a_real_job_ends_with_no_timing_value_in_its_stored_request(client, monkeypatch) -> None:
    from tests.api.test_api_scheme_frequency_level import _payload_with_aec_carriers
    from tests.api.test_no_stored_gaussian_timing import timing_values

    monkeypatch.setattr(
        "app.services.artifact_persistence.store_artifact", lambda content, sha256: f"s3://test-bucket/{sha256}"
    )
    request = _payload_with_aec_carriers()
    request["species"][0]["calculations"][0]["artifacts"] = [
        {"kind": "output_log", "filename": "opt.log", "content_base64": ENCODED}
    ]

    resp = client.post("/api/v1/jobs/computed-reaction", json=request)
    assert resp.status_code == 202, resp.text[:600]
    job = client._db_session.get(UploadJob, resp.json()["job_id"])
    assert timing_values(GAUSSIAN), "the fixture must carry timing"
    assert ENCODED in str(job.payload), "the queued request still holds the file"

    upload_worker.run_one_job(client._db_session, job)

    assert job.status == UploadJobStatus.complete
    assert "content_base64" not in str(job.payload)
    assert not any(timing_values(base64.b64decode(chunk)) for chunk in _base64_strings(job.payload))


def _base64_strings(value):
    if isinstance(value, dict):
        for item in value.values():
            yield from _base64_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _base64_strings(item)
    elif isinstance(value, str) and len(value) > 200:
        yield value
