"""Backlog of the upload and machine-review job queues.

One definition of "queued" and "oldest" for ``/status`` and the metrics port.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session


@dataclass(frozen=True)
class QueueFigures:
    queued: int
    #: Seconds since the oldest queued job was created; ``None`` when nothing is queued.
    oldest_age_seconds: float | None


def _figures(session: Session, query: str) -> QueueFigures:
    row = session.execute(text(query)).one()
    oldest_age = None
    if row.oldest is not None:
        oldest = row.oldest
        if oldest.tzinfo is None:
            oldest = oldest.replace(tzinfo=timezone.utc)
        oldest_age = (datetime.now(timezone.utc) - oldest).total_seconds()
    return QueueFigures(int(row.queued or 0), oldest_age)


def upload_job_queue_figures(session: Session) -> QueueFigures:
    return _figures(
        session,
        "SELECT count(*) AS queued, min(created_at) AS oldest FROM upload_job WHERE status = 'queued'",
    )


def machine_review_queue_figures(session: Session) -> QueueFigures:
    """Jobs run by the API or worker processes; jobs handed to another executor are not this queue."""
    return _figures(
        session,
        "SELECT count(*) AS queued, min(created_at) AS oldest"
        "  FROM machine_review_job WHERE status = 'queued' AND executor = 'in_process'",
    )
