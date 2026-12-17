"""Pydantic schemas for the machine-review job routes.

The curator and poll reads carry codes and timings only: never a transcript, a
failure detail, a budget, a context hash, token counts or lease state. Only the
admin job read carries the per-event detail that full-context storage kept;
even it leaves out the failure detail, budget, context hash, token counts and
lease state.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.db.models.common import (
    MachineReviewAvailability,
    MachineReviewExecutor,
    MachineReviewJobEventKind,
    MachineReviewJobFailure,
    MachineReviewJobStatus,
    MachineReviewProviderKey,
)


class MachineReviewJobCreateRequest(BaseModel):
    """Ask for a machine review of one submission."""

    model_config = ConfigDict(extra="forbid")

    submission_id: int = Field(ge=1, le=2**63 - 1)
    provider_key: MachineReviewProviderKey


class MachineReviewJobEventRead(BaseModel):
    """One numbered progress entry."""

    model_config = ConfigDict(from_attributes=True)

    seq: int
    kind: MachineReviewJobEventKind
    tool_name: str | None
    status_code: str | None
    started_at: datetime | None
    duration_ms: int | None


class MachineReviewJobRead(BaseModel):
    """The lifecycle of one machine-review attempt."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    submission_id: int
    requested_by: int
    requested_by_username: str | None = None
    provider_key: MachineReviewProviderKey
    executor: MachineReviewExecutor
    status: MachineReviewJobStatus
    cancel_requested: bool
    failure_code: MachineReviewJobFailure | None
    step_count: int
    model: str | None
    prompt_name: str | None
    prompt_version: int | None
    audit_event_id: int | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class MachineReviewJobDetailRead(MachineReviewJobRead):
    """A job with its progress entries after the requested ``seq``."""

    events: list[MachineReviewJobEventRead]


class MachineReviewJobEventAdminRead(MachineReviewJobEventRead):
    """A progress entry with the payload full-context storage kept for it (admin only).

    ``detail_stored`` is false when no payload was kept: the entry never carries one,
    or the instance does not store review details.
    """

    detail_stored: bool
    detail: dict[str, Any] | None


class MachineReviewRecordLocationRead(BaseModel):
    """The species entry a thermo record is shown on."""

    container_type: Literal["species_entry"]
    container_ref: str


class MachineReviewJobAdminDetailRead(MachineReviewJobRead):
    """A job with its progress entries and their stored payloads after the requested ``seq`` (admin only).

    ``details_stored`` is true when any entry of the whole job kept a payload, whatever ``after_seq`` cut away.
    ``record_locations`` maps each thermo ``public_ref`` a ``reference_enthalpy`` result names to the species entry
    it is shown on, so a client can link it.
    """

    events: list[MachineReviewJobEventAdminRead]
    details_stored: bool
    record_locations: dict[str, MachineReviewRecordLocationRead]


class MachineReviewProviderRead(BaseModel):
    """One reviewer backend and whether the caller may use it now."""

    provider_key: MachineReviewProviderKey
    availability: MachineReviewAvailability


class MachineReviewProvidersRead(BaseModel):
    """Every reviewer backend with the caller's availability."""

    providers: list[MachineReviewProviderRead]


class MachineReviewSettingsRead(BaseModel):
    """The two stored switches and what they allow with the deployment mode."""

    machine_review_enabled: bool
    curator_requests_enabled: bool
    assistant_mode: str
    review_allowed: bool
    curator_allowed: bool


class MachineReviewSettingsUpdate(BaseModel):
    """Switches to change; an omitted field stays as it is."""

    model_config = ConfigDict(extra="forbid")

    machine_review_enabled: bool | None = None
    curator_requests_enabled: bool | None = None

    @model_validator(mode="after")
    def _needs_a_field(self) -> "MachineReviewSettingsUpdate":
        if self.machine_review_enabled is None and self.curator_requests_enabled is None:
            raise ValueError("Send at least one of machine_review_enabled and curator_requests_enabled.")
        return self
