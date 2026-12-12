"""Curator tasks for approved records whose required source was rejected or deprecated.

    GET    /api/v1/record-source-tasks
    GET    /api/v1/record-source-tasks/{task_ref}
    POST   /api/v1/record-source-tasks/{task_ref}/resolve

Curators and admins only. A task is opened by the status change of a source and never changes a review status;
resolving it records an outcome: ``stands`` exempts the record from withdrawal by that source, ``affected`` does not.
Records are named by public ref. Unknown ref: 404 ``handle_not_found``; a ref of another resource: 422
``handle_type_mismatch``.
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_write_db, require_curator_or_admin
from app.api.routes._pagination import PaginatedResponse
from app.api.server_faults import ServerFaultRoute
from app.db.models.app_user import AppUser
from app.db.models.common import RecordSourceTaskState
from app.schemas.entities.record_source_task import RecordSourceTaskRead, RecordSourceTaskResolve
from app.services import record_source_tasks
from app.services.record_source_tasks import TaskRow

router = APIRouter(route_class=ServerFaultRoute)


def _read(row: TaskRow) -> RecordSourceTaskRead:
    task = row.task
    return RecordSourceTaskRead(
        task_ref=task.public_ref,
        record_type=task.record_type,
        record_ref=row.record_ref,
        source_type=task.via_type,
        source_ref=row.via_ref,
        root_source_type=task.source_type,
        root_source_ref=row.source_ref,
        source_status_at_open=task.source_status,
        source_status_now=row.source_status_now,
        state=task.state,
        outcome=task.outcome,
        opened_at=task.created_at,
        resolved_at=task.resolved_at,
        resolution_note=task.resolution_note,
    )


@router.get("", response_model=PaginatedResponse[RecordSourceTaskRead])
def list_record_source_tasks(
    state: Literal["open", "resolved", "all"] = Query("open", description="Which tasks to list."),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    _actor: AppUser = Depends(require_curator_or_admin),
    session: Session = Depends(get_db),
) -> PaginatedResponse[RecordSourceTaskRead]:
    """The tasks in a state, oldest first."""
    rows, total = record_source_tasks.list_tasks(
        session, state=None if state == "all" else RecordSourceTaskState(state), offset=offset, limit=limit
    )
    return PaginatedResponse(items=[_read(row) for row in rows], total=total, skip=offset, limit=limit)


@router.get("/{task_ref}", response_model=RecordSourceTaskRead)
def get_record_source_task(
    task_ref: str,
    _actor: AppUser = Depends(require_curator_or_admin),
    session: Session = Depends(get_db),
) -> RecordSourceTaskRead:
    """One task."""
    task = record_source_tasks.get_task(session, task_ref)
    (row,) = record_source_tasks.present(session, [task])
    return _read(row)


@router.post("/{task_ref}/resolve", response_model=RecordSourceTaskRead)
def resolve_record_source_task(
    task_ref: str,
    body: RecordSourceTaskResolve,
    actor: AppUser = Depends(require_curator_or_admin),
    session: Session = Depends(get_write_db, scope="function"),
) -> RecordSourceTaskRead:
    """Close a task with its outcome and an optional note. Resolving a resolved task returns it unchanged."""
    task = record_source_tasks.resolve_task(session, task_ref, actor=actor, outcome=body.outcome, note=body.note)
    (row,) = record_source_tasks.present(session, [task])
    return _read(row)
