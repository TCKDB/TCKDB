"""Curator tasks for approved records whose required source was withdrawn.

A source that becomes rejected opens one task per approved record resting on it through any number of required
edges; one that becomes deprecated, one per direct dependent (:func:`open_tasks_for_withdrawn`). A task names the
withdrawn root and the direct source the record reaches it through. It never changes a review status and stays open
until a curator resolves it with an outcome, whatever later happens to the source.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, literal_column, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.api.errors import not_found
from app.db.models.app_user import AppUser
from app.db.models.common import (
    RecordReviewStatus,
    RecordSourceTaskOutcome,
    RecordSourceTaskState,
    SubmissionRecordType,
)
from app.db.models.record_source_task import PUBLIC_REF_PREFIX, RecordSourceTask
from app.services import review_sources
from app.services.public_refs import make_opaque_ref
from app.services.record_refs import resolve_record_public_refs
from app.services.scientific_read.handles import handle_type_mismatch_error, parse_handle

_Key = tuple[SubmissionRecordType, int]

PREFIX = PUBLIC_REF_PREFIX
#: The longest resolution note a request may carry.
MAX_NOTE_LENGTH = 2000


def open_tasks_for_withdrawn(session: Session, sources: Iterable[_Key]) -> int:
    """Open one task per approved product record a withdrawn one of ``sources`` withdraws; an open task is kept.

    Two statements for the whole batch, however many records rest on the sources or how deep the chain runs: one walk
    of the required edges backwards and one insert. A source that is not rejected or deprecated, a record that is not
    approved and a record exempt from the source open nothing. A record with an open task for the source keeps it, and the
    task takes the source's current status, so that resolving it ``stands`` exempts the record at the status the source
    holds now. Returns the number of tasks opened.
    """
    found = review_sources.approved_dependents(session, sources)
    if not found:
        return 0
    rows = [
        {
            "public_ref": make_opaque_ref(PREFIX),
            "record_type": record_type,
            "record_id": record_id,
            "source_type": source_type,
            "source_id": source_id,
            "source_status": status,
            "via_type": via_type,
            "via_id": via_id,
            "state": RecordSourceTaskState.open,
        }
        for record_type, record_id, source_type, source_id, status, via_type, via_id in found
    ]
    statement = insert(RecordSourceTask)
    statement = statement.on_conflict_do_update(
        index_elements=["record_type", "record_id", "source_type", "source_id"],
        index_where=text("state = 'open'"),
        set_={"source_status": statement.excluded.source_status},
        where=RecordSourceTask.source_status != statement.excluded.source_status,
    ).returning(literal_column("xmax = 0"))
    return sum(1 for (inserted,) in session.execute(statement, rows) if inserted)


@dataclass(frozen=True)
class TaskRow:
    """A task with the public refs of the record, the withdrawn source and the direct source, and the source's status now."""

    task: RecordSourceTask
    record_ref: str | None
    source_ref: str | None
    via_ref: str | None
    source_status_now: RecordReviewStatus


def present(session: Session, tasks: list[RecordSourceTask]) -> list[TaskRow]:
    """``tasks`` with the public refs of their records and the current status of their sources."""
    keys = (
        {(t.record_type, t.record_id) for t in tasks}
        | {(t.source_type, t.source_id) for t in tasks}
        | {(t.via_type, t.via_id) for t in tasks}
    )
    refs = resolve_record_public_refs(session, sorted(keys, key=lambda key: (key[0].value, key[1])))
    now = review_sources.review_statuses(session, {(t.source_type, t.source_id) for t in tasks})
    return [
        TaskRow(
            task,
            refs.get((task.record_type, task.record_id)),
            refs.get((task.source_type, task.source_id)),
            refs.get((task.via_type, task.via_id)),
            now.get((task.source_type, task.source_id), RecordReviewStatus.not_reviewed),
        )
        for task in tasks
    ]


def list_tasks(
    session: Session, *, state: RecordSourceTaskState | None, offset: int, limit: int
) -> tuple[list[TaskRow], int]:
    """The tasks in ``state`` (every state for ``None``), oldest first, and how many there are in all."""
    filters = [] if state is None else [RecordSourceTask.state == state]
    total = session.scalar(select(func.count()).select_from(RecordSourceTask).where(*filters)) or 0
    tasks = list(
        session.scalars(
            select(RecordSourceTask).where(*filters).order_by(RecordSourceTask.id).offset(offset).limit(limit)
        )
    )
    return present(session, tasks), total


def get_task(session: Session, task_ref: str) -> RecordSourceTask:
    """The task a public ref names.

    :raises CodedValueError: ``handle_type_mismatch`` (422) for a ref of another resource.
    :raises NotFoundError: ``handle_not_found`` (404) for an unknown ref or a row id.
    """
    kind, parsed = parse_handle(task_ref)
    if kind == "ref":
        prefix = parsed.split("_", 1)[0]
        if prefix != PREFIX:
            raise handle_type_mismatch_error("record_source_task", PREFIX, prefix, noun="handle")
        task = session.scalar(select(RecordSourceTask).where(RecordSourceTask.public_ref == parsed))
        if task is not None:
            return task
    raise not_found("record_source_task", code="handle_not_found")


def resolve_task(
    session: Session, task_ref: str, *, actor: AppUser, outcome: RecordSourceTaskOutcome, note: str | None
) -> RecordSourceTask:
    """Close a task with its outcome. Resolving a resolved task returns it as it is, outcome included."""
    task = get_task(session, task_ref)
    if task.state is RecordSourceTaskState.resolved:
        return task
    actor_id = actor.id
    task.state = RecordSourceTaskState.resolved
    task.outcome = outcome
    task.resolved_at = datetime.now(UTC).replace(tzinfo=None)
    task.resolved_by = actor_id
    task.resolution_note = note or None
    session.flush()
    return task
