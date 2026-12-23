"""Figures read at the moment of a scrape: connection pools, job queues, the build and the process."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator
from importlib.metadata import PackageNotFoundError, version

from prometheus_client import CollectorRegistry, GCCollector, Info, PlatformCollector, ProcessCollector
from prometheus_client.core import GaugeMetricFamily, Metric
from prometheus_client.registry import Collector
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool, QueuePool

from app.api import deps
from app.services import job_queue_figures
from app.services.job_queue_figures import QueueFigures

logger = logging.getLogger(__name__)

#: A scrape waits this long for the queue figures and then answers without them.
QUEUE_READ_DEADLINE_SECONDS = 2.0
QUEUE_STATEMENT_TIMEOUT_MS = 1500


class PoolCollector(Collector):
    def collect(self) -> Iterator[Metric]:
        size = GaugeMetricFamily("tckdb_db_pool_size", "Connections the pool keeps open at most.", labels=["pool"])
        out = GaugeMetricFamily("tckdb_db_pool_checked_out", "Connections in use right now.", labels=["pool"])
        over = GaugeMetricFamily(
            "tckdb_db_pool_overflow", "Connections open beyond the pool size right now.", labels=["pool"]
        )
        # Read from the module each time: the engines can be re-pointed after the app is built.
        for name, engine in (("requests", deps.engine), ("api_key_stamps", deps.stamp_engine)):
            pool = engine.pool
            if not isinstance(pool, QueuePool):
                continue
            size.add_metric([name], pool.size())
            out.add_metric([name], pool.checkedout())
            # Negative while the pool has not yet filled.
            over.add_metric([name], max(0, pool.overflow()))
        yield size
        yield out
        yield over


class _QueueRead:
    def __init__(self) -> None:
        self.started = time.monotonic()
        self.done = threading.Event()
        self.figures: dict[str, QueueFigures] | None = None


class QueueCollector(Collector):
    """Queue backlog over a connection of its own, never one from the request pool.

    The read runs on a daemon thread with a deadline. While one is stuck no second one is started, so an
    unreachable database costs at most one thread.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._current: _QueueRead | None = None
        self._engines: tuple[Engine, Engine] | None = None

    def _engine(self) -> Engine:
        source = deps.engine
        if self._engines is None or self._engines[0] is not source:
            own = create_engine(source.url, creator=source.pool._creator, poolclass=NullPool)  # type: ignore[attr-defined]
            self._engines = (source, own)
        return self._engines[1]

    def _query(self, read: _QueueRead) -> None:
        try:
            with Session(self._engine()) as session:
                session.execute(text(f"SET LOCAL statement_timeout = {QUEUE_STATEMENT_TIMEOUT_MS}"))
                read.figures = {
                    "upload": job_queue_figures.upload_job_queue_figures(session),
                    "machine_review": job_queue_figures.machine_review_queue_figures(session),
                }
        except (SQLAlchemyError, OSError) as exc:
            logger.warning("metrics: job queue read failed: %s", type(exc).__name__)
        finally:
            read.done.set()

    def _read(self) -> dict[str, QueueFigures] | None:
        with self._lock:
            read = self._current
            if read is None or read.done.is_set():
                read = self._current = _QueueRead()
                threading.Thread(
                    target=self._query, args=(read,), name="tckdb-metrics-queue-read", daemon=True
                ).start()
        read.done.wait(max(0.0, read.started + QUEUE_READ_DEADLINE_SECONDS - time.monotonic()))
        return read.figures if read.done.is_set() else None

    def collect(self) -> Iterator[Metric]:
        figures = self._read()
        yield GaugeMetricFamily(
            "tckdb_job_queue_read_success",
            "1 when the job queues were read for this scrape, 0 when the database did not answer.",
            value=0 if figures is None else 1,
        )
        if figures is None:
            return
        queued = GaugeMetricFamily("tckdb_job_queue_jobs", "Jobs waiting to be picked up.", labels=["queue"])
        age = GaugeMetricFamily(
            "tckdb_job_queue_oldest_age_seconds",
            "Seconds the oldest waiting job has waited; 0 when none is waiting.",
            labels=["queue"],
        )
        for name, queue in figures.items():
            queued.add_metric([name], queue.queued)
            age.add_metric([name], queue.oldest_age_seconds or 0.0)
        yield queued
        yield age


def _package_version() -> str:
    try:
        return version("tckdb-backend")
    except PackageNotFoundError:
        return "unknown"


def register_process_collectors(registry: CollectorRegistry) -> None:
    """Everything that is read at scrape time, on *registry*."""
    ProcessCollector(registry=registry)
    PlatformCollector(registry=registry)
    GCCollector(registry=registry)
    registry.register(PoolCollector())
    registry.register(QueueCollector())
    Info("tckdb_build", "The installed TCKDB backend version.", registry=registry).info(
        {"version": _package_version()}
    )
