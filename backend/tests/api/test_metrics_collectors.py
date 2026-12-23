"""Figures read at scrape time: connection pools, job queues and the build."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine

from app.api import deps as api_deps
from app.api.app import create_app
from app.api.config import settings
from app.api.routes import health
from app.db.models.common import SubmissionKind, UploadJobKind, UploadJobStatus
from app.db.models.machine_review_job import MachineReviewJob
from app.db.models.upload_job import UploadJob
from app.services.job_queue_figures import machine_review_queue_figures, upload_job_queue_figures
from app.services.submission import create_submission
from tests.api._metrics_support import registry_samples, switch_metrics_on
from tests.api.test_api_status import _Borrowed

#: A scrape must come back well inside a scraper's usual ten seconds.
SCRAPE_CEILING_SECONDS = 3.5


@pytest.fixture
def app(monkeypatch):
    switch_metrics_on(monkeypatch)
    return create_app()


def _by_label(app, name: str, label: str) -> dict[str, float]:
    return {s.labels[label]: s.value for s in registry_samples(app, name)}


def _queue_read(app) -> tuple[float, dict[str, float], dict[str, float]]:
    """One collection: ``(read_success, jobs by queue, oldest age by queue)``."""
    samples = [s for family in app.state.metrics.registry.collect() for s in family.samples]
    (success,) = [s.value for s in samples if s.name == "tckdb_job_queue_read_success"]
    jobs = {s.labels["queue"]: s.value for s in samples if s.name == "tckdb_job_queue_jobs"}
    ages = {s.labels["queue"]: s.value for s in samples if s.name == "tckdb_job_queue_oldest_age_seconds"}
    return success, jobs, ages


def _source_engine(url, **kwargs):
    return create_engine(url, **kwargs)


def test_an_empty_queue_reads_as_zero(monkeypatch, app, db_engine) -> None:
    monkeypatch.setattr(api_deps, "engine", db_engine)
    success, jobs, ages = _queue_read(app)
    assert success == 1.0
    assert jobs == {"upload": 0.0, "machine_review": 0.0}
    assert ages == {"upload": 0.0, "machine_review": 0.0}


def test_queue_figures_match_status(monkeypatch, db_session, _api_admin_user) -> None:
    submission = create_submission(
        db_session, created_by=_api_admin_user, submission_kind=SubmissionKind.thermo, title="t", summary="s"
    )
    db_session.flush()
    old = datetime.utcnow() - timedelta(seconds=5_000)
    for status in (UploadJobStatus.queued, UploadJobStatus.queued, UploadJobStatus.failed):
        db_session.add(UploadJob(kind=UploadJobKind.conformer, status=status, payload={}, created_at=old))
    for executor in ("in_process", "remote_runner"):
        db_session.add(
            MachineReviewJob(
                submission_id=submission.id,
                requested_by=_api_admin_user,
                provider_key="fake",
                executor=executor,
                created_at=old,
            )
        )
        db_session.flush()
        submission = create_submission(
            db_session, created_by=_api_admin_user, submission_kind=SubmissionKind.thermo, title="t2", summary="s"
        )
        db_session.flush()
    monkeypatch.setattr(health, "SessionLocal", lambda: _Borrowed(db_session))

    uploads = upload_job_queue_figures(db_session)
    reviews = machine_review_queue_figures(db_session)
    upload_block = health._worker_status()
    review_block = health._machine_review_worker_status()

    assert (uploads.queued, reviews.queued) == (2, 1)
    assert (upload_block["queued"], review_block["queued"]) == (uploads.queued, reviews.queued)
    for figures, block in ((uploads, upload_block), (reviews, review_block)):
        assert figures.oldest_age_seconds == pytest.approx(block["oldest_queued_age_seconds"], abs=5)
        assert 4_900 < figures.oldest_age_seconds < 5_600


def test_queue_metrics_publish_what_the_shared_figures_say(monkeypatch, app, db_engine) -> None:
    from app.services import job_queue_figures

    monkeypatch.setattr(api_deps, "engine", db_engine)
    monkeypatch.setattr(
        job_queue_figures, "upload_job_queue_figures", lambda session: job_queue_figures.QueueFigures(3, 42.5)
    )
    success, jobs, ages = _queue_read(app)
    assert success == 1.0
    assert jobs == {"upload": 3.0, "machine_review": 0.0}
    assert ages["upload"] == 42.5


def test_a_refused_database_still_answers(monkeypatch, app) -> None:
    refused = _source_engine("postgresql+psycopg://nobody:nothing@127.0.0.1:1/none")
    monkeypatch.setattr(api_deps, "engine", refused)
    started = time.monotonic()
    success, jobs, ages = _queue_read(app)
    assert time.monotonic() - started < SCRAPE_CEILING_SECONDS
    assert (success, jobs, ages) == (0.0, {}, {})
    assert registry_samples(app, "http_requests_in_progress")


def test_a_silent_database_is_abandoned_and_not_asked_twice(monkeypatch, app) -> None:
    release = threading.Event()
    calls: list[int] = []

    def _never_connects():
        calls.append(1)
        release.wait(timeout=30)
        raise OSError("gave up")

    monkeypatch.setattr(api_deps, "engine", _source_engine("postgresql+psycopg://", creator=_never_connects))
    try:
        started = time.monotonic()
        assert _queue_read(app) == (0.0, {}, {})
        assert time.monotonic() - started < SCRAPE_CEILING_SECONDS
        started = time.monotonic()
        assert _queue_read(app) == (0.0, {}, {})
        assert time.monotonic() - started < 0.5
        assert len(calls) == 1
        assert registry_samples(app, "process_resident_memory_bytes")
    finally:
        release.set()


def test_an_exhausted_request_pool_does_not_stop_the_queue_read(monkeypatch, app, db_engine) -> None:
    small = _source_engine(db_engine.url, pool_size=1, max_overflow=0, pool_timeout=30)
    monkeypatch.setattr(api_deps, "engine", small)
    held = small.connect()
    try:
        started = time.monotonic()
        success, jobs, _ = _queue_read(app)
        assert time.monotonic() - started < SCRAPE_CEILING_SECONDS
        assert success == 1.0
        assert set(jobs) == {"upload", "machine_review"}
    finally:
        held.close()
        small.dispose()


def test_pool_figures_follow_a_held_connection_and_a_rebound_engine(monkeypatch, app, db_engine) -> None:
    previous = api_deps.engine
    bound = _source_engine(db_engine.url, pool_size=2, max_overflow=1)
    api_deps.bind_ambient_session_factory(bound)
    try:
        assert _by_label(app, "tckdb_db_pool_size", "pool") == {"requests": 2.0, "api_key_stamps": 2.0}
        assert _by_label(app, "tckdb_db_pool_checked_out", "pool")["requests"] == 0.0
        assert _by_label(app, "tckdb_db_pool_overflow", "pool")["requests"] == 0.0
        held = [bound.connect() for _ in range(3)]
        try:
            assert _by_label(app, "tckdb_db_pool_checked_out", "pool")["requests"] == 3.0
            assert _by_label(app, "tckdb_db_pool_overflow", "pool")["requests"] == 1.0
        finally:
            for conn in held:
                conn.close()
        assert _by_label(app, "tckdb_db_pool_checked_out", "pool")["requests"] == 0.0
    finally:
        api_deps.bind_ambient_session_factory(previous)
        bound.dispose()


def test_build_info_names_the_installed_version(app) -> None:
    from importlib.metadata import version

    (sample,) = registry_samples(app, "tckdb_build_info")
    assert sample.value == 1.0
    assert sample.labels == {"version": version("tckdb-backend")}


def test_the_port_is_off_in_the_suite() -> None:
    assert settings.tckdb_metrics_port is None
