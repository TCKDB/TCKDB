"""Schemas for contributor groups, their memberships and the lists that serve them."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.db.models.common import ContributorGroupStatus
from app.services.contributor_groups import NAME_MAX_LENGTH, normalise_group_name

_DESCRIPTION_MAX_LENGTH = 1000


def _clean_name(value: str) -> str:
    return normalise_group_name(value)


def _clean_description(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


class GroupCreateRequest(BaseModel):
    """A new group: a name, unique ignoring case, and an optional description."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(max_length=NAME_MAX_LENGTH * 2)
    description: str | None = Field(default=None, max_length=_DESCRIPTION_MAX_LENGTH)

    _name = field_validator("name")(_clean_name)
    _description = field_validator("description")(_clean_description)


class GroupUpdateRequest(BaseModel):
    """Fields of a group to change; a field left out is kept, and ``description: null`` clears it."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=NAME_MAX_LENGTH * 2)
    description: str | None = Field(default=None, max_length=_DESCRIPTION_MAX_LENGTH)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        if value is None:
            raise ValueError("name cannot be null")
        return _clean_name(value)

    _description = field_validator("description")(_clean_description)

    @model_validator(mode="after")
    def _something_to_change(self) -> "GroupUpdateRequest":
        if not self.model_fields_set:
            raise ValueError("pass name or description")
        return self


class GroupMergeRequest(BaseModel):
    """The group to merge into."""

    model_config = ConfigDict(extra="forbid")

    into_group_ref: str = Field(min_length=1, max_length=40)


class PublicGroup(BaseModel):
    """A group as the public list shows it: name and description only."""

    model_config = ConfigDict(extra="forbid")

    group_ref: str
    name: str
    description: str | None


class AdminGroup(BaseModel):
    """A group as a maintainer sees it."""

    model_config = ConfigDict(extra="forbid")

    group_ref: str
    name: str
    description: str | None
    status: ContributorGroupStatus
    merged_into_ref: str | None
    member_count: int
    created_at: datetime
    created_by_username: str | None


class GroupMember(BaseModel):
    """One live member of a group."""

    model_config = ConfigDict(extra="forbid")

    username: str
    full_name: str | None
    joined_at: datetime
    added_by_username: str | None


class MyGroup(BaseModel):
    """A group the signed-in account belongs to."""

    model_config = ConfigDict(extra="forbid")

    group_ref: str
    name: str
    joined_at: datetime


class MembershipResponse(BaseModel):
    """An account's live membership of a group."""

    model_config = ConfigDict(extra="forbid")

    username: str
    group_ref: str
    name: str
    joined_at: datetime


class AccountGroupRef(BaseModel):
    """A group named on an account in the admin account list."""

    model_config = ConfigDict(extra="forbid")

    group_ref: str
    name: str
