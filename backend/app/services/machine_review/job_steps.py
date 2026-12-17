"""The admin read of a machine-review job: its steps with the payloads full-context storage kept.

The poll read (:func:`app.services.machine_review.jobs.list_events`) never carries a payload. This module is the one
place that does, for administrators, and it adds only what a client needs to show a step: whether a payload was kept,
and where each thermo record a ``reference_enthalpy`` result names is shown.

Whether a payload was kept is decided on the loaded value, not in SQL: ``append_event`` passes ``detail_json=None``
explicitly when storage is off, and the JSON column writes that as the JSON value ``null``, which a SQL ``IS NOT NULL``
test would count as stored.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from app.db.models.common import MachineReviewJobEventKind
from app.db.models.machine_review_job import MachineReviewJob, MachineReviewJobEvent
from app.db.models.species import SpeciesEntry
from app.db.models.thermo import Thermo
from app.schemas.entities.machine_review_job import (
    MachineReviewJobAdminDetailRead,
    MachineReviewJobEventAdminRead,
    MachineReviewJobRead,
    MachineReviewRecordLocationRead,
)
from app.services.machine_review import jobs

REFERENCE_ENTHALPY_TOOL = "reference_enthalpy"


@dataclass(frozen=True)
class JobStepsRead:
    """The events after a ``seq`` with their payloads, and the job-wide facts a client needs beside them."""

    events: list[MachineReviewJobEvent]
    details_stored: bool
    record_locations: dict[str, MachineReviewRecordLocationRead]


def _any_detail_stored(session: Session, job_id: int) -> bool:
    return bool(
        session.scalar(
            select(
                exists().where(
                    MachineReviewJobEvent.job_id == job_id,
                    func.jsonb_typeof(MachineReviewJobEvent.detail_json) == "object",
                )
            )
        )
    )


def _cited_thermo_refs(events: list[MachineReviewJobEvent]) -> set[str]:
    """The ``public_ref`` of every record line in a stored ``reference_enthalpy`` result."""
    refs: set[str] = set()
    for event in events:
        detail = event.detail_json
        if event.kind is not MachineReviewJobEventKind.tool_result or not isinstance(detail, dict):
            continue
        if detail.get("name") != REFERENCE_ENTHALPY_TOOL or not isinstance(detail.get("output"), str):
            continue
        try:
            output: Any = json.loads(detail["output"])
        except ValueError:
            continue
        records = output.get("records") if isinstance(output, dict) else None
        if not isinstance(records, list):
            continue
        for line in records:
            ref = line.get("public_ref") if isinstance(line, dict) else None
            if isinstance(ref, str):
                refs.add(ref)
    return refs


def _record_locations(session: Session, refs: set[str]) -> dict[str, MachineReviewRecordLocationRead]:
    if not refs:
        return {}
    rows = session.execute(
        select(Thermo.public_ref, SpeciesEntry.public_ref)
        .join(SpeciesEntry, SpeciesEntry.id == Thermo.species_entry_id)
        .where(Thermo.public_ref.in_(refs))
    ).all()
    return {
        thermo_ref: MachineReviewRecordLocationRead(container_type="species_entry", container_ref=entry_ref)
        for thermo_ref, entry_ref in rows
    }


def read_job_steps(session: Session, job: MachineReviewJob, *, after_seq: int = 0) -> JobStepsRead:
    """The job's events after ``after_seq`` with their payloads, whether any event kept one, and the record locations."""
    events = jobs.list_events(session, job.id, after_seq=after_seq)
    return JobStepsRead(
        events=events,
        details_stored=_any_detail_stored(session, job.id),
        record_locations=_record_locations(session, _cited_thermo_refs(events)),
    )


def admin_job_detail(
    session: Session, job: MachineReviewJob, base: MachineReviewJobRead, *, after_seq: int = 0
) -> MachineReviewJobAdminDetailRead:
    """The admin read: ``base`` plus the events with their stored payloads."""
    steps = read_job_steps(session, job, after_seq=after_seq)
    events = [
        MachineReviewJobEventAdminRead(
            seq=e.seq,
            kind=e.kind,
            tool_name=e.tool_name,
            status_code=e.status_code,
            started_at=e.started_at,
            duration_ms=e.duration_ms,
            detail_stored=e.detail_json is not None,
            detail=e.detail_json,
        )
        for e in steps.events
    ]
    return MachineReviewJobAdminDetailRead(
        **base.model_dump(),
        events=events,
        details_stored=steps.details_stored,
        record_locations=steps.record_locations,
    )
