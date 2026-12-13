"""Schemas for account requests, their maintainer decisions and the invite links that follow.

The public form's validators raise fixed messages, so a 422 never carries what the caller typed.
"""

from __future__ import annotations

import unicodedata
from datetime import datetime
from typing import Any, Literal

from email_validator import EmailNotValidError, validate_email
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from tckdb_schemas.utils import normalize_orcid

from app.db.models.common import AccountRequestGroupOutcome, AccountRequestStatus
from app.schemas.entities.contributor_group import AccountGroupRef
from app.services.contributor_groups import normalise_group_name

USERNAME_PATTERN = r"^[A-Za-z0-9._-]+$"
USERNAME_MIN_LENGTH = 3
USERNAME_MAX_LENGTH = 40
EMAIL_MAX_LENGTH = 254

InviteStatus = Literal["none", "live", "expired", "redeemed", "revoked"]
GroupAction = Literal["use_requested", "accept_proposed", "merge_proposed", "decline_proposed"]


_TEXT_WHITESPACE = frozenset("\t\n\r")


def reject_control_characters(value: Any, *, allow_whitespace: bool = False) -> Any:
    """The value, or a fixed message when a string carries a control character such as NUL.

    The database refuses NUL, and its error text carries every bound value, so the form never lets one through.
    """
    if not isinstance(value, str):
        return value
    for char in value:
        if unicodedata.category(char) == "Cc" and not (allow_whitespace and char in _TEXT_WHITESPACE):
            raise ValueError("contains a control character")
    return value


def _no_controls(value: Any) -> Any:
    return reject_control_characters(value)


def _no_controls_in_text(value: Any) -> Any:
    return reject_control_characters(value, allow_whitespace=True)


def clean_email(value: str) -> str:
    """The address, stripped; a fixed message when it is not one."""
    try:
        validate_email(value.strip(), check_deliverability=False)
    except EmailNotValidError:
        raise ValueError("not a valid email address") from None
    return value.strip()


def clean_orcid(value: str | None) -> str | None:
    """The ORCID iD in its hyphenated form; a fixed message when it is not one. It is the requester's claim only."""
    if value is None:
        return None
    try:
        return normalize_orcid(value)
    except ValueError:
        raise ValueError("not a valid ORCID iD") from None


class AccountRequestCreate(BaseModel):
    """What the public form sends. Exactly one of ``group_ref`` and ``proposed_group_name`` names the group."""

    model_config = ConfigDict(extra="forbid")

    requested_username: str = Field(
        min_length=USERNAME_MIN_LENGTH, max_length=USERNAME_MAX_LENGTH, pattern=USERNAME_PATTERN
    )
    full_name: str = Field(min_length=1, max_length=200)
    email: str = Field(max_length=EMAIL_MAX_LENGTH)
    orcid: str | None = Field(default=None, max_length=64)
    affiliation: str | None = Field(default=None, max_length=300)
    group_ref: str | None = Field(default=None, min_length=1, max_length=40)
    proposed_group_name: str | None = Field(default=None, max_length=240)
    message: str | None = Field(default=None, max_length=2000)
    #: A field no person sees; a bot fills it.
    website: str | None = Field(default=None, max_length=200)

    _plain = field_validator(
        "requested_username",
        "full_name",
        "email",
        "orcid",
        "affiliation",
        "group_ref",
        "proposed_group_name",
        "website",
        mode="before",
    )(_no_controls)
    _text = field_validator("message", mode="before")(_no_controls_in_text)

    @field_validator("full_name")
    @classmethod
    def _full_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("a name is required")
        return cleaned

    _email = field_validator("email")(clean_email)
    _orcid = field_validator("orcid")(clean_orcid)

    @field_validator("affiliation", "message")
    @classmethod
    def _blank_is_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None

    @field_validator("proposed_group_name")
    @classmethod
    def _proposed(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            return normalise_group_name(value)
        except ValueError:
            raise ValueError("a group name is 1 to 120 characters") from None

    @model_validator(mode="after")
    def _one_group_choice(self) -> "AccountRequestCreate":
        if (self.group_ref is None) == (self.proposed_group_name is None):
            raise ValueError("name exactly one of group_ref and proposed_group_name")
        return self


class AccountRequestReceived(BaseModel):
    """The one answer the public form gives."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["received"] = "received"


class PriorRequest(BaseModel):
    """An earlier request from the same address or ORCID iD."""

    model_config = ConfigDict(extra="forbid")

    request_ref: str
    status: AccountRequestStatus
    decided_at: datetime | None


class AdminAccountRequest(BaseModel):
    """A request as a maintainer sees it: the only place the address is served."""

    model_config = ConfigDict(extra="forbid")

    request_ref: str
    status: AccountRequestStatus
    created_at: datetime
    submit_count: int
    last_submitted_at: datetime | None
    requested_username: str | None
    full_name: str | None
    email: str | None
    #: The requester's own claim; nothing here checks it.
    orcid: str | None
    affiliation: str | None
    message: str | None
    requested_group: AccountGroupRef | None
    proposed_group_name: str | None
    decided_at: datetime | None
    decided_by_username: str | None
    decision_note: str | None
    group_outcome: AccountRequestGroupOutcome | None
    created_username: str | None
    invite_status: InviteStatus
    email_matches_existing_account: bool
    orcid_matches_existing_account: bool
    orcid_matches_other_request: bool
    username_matches_existing_account: bool
    prior_requests: list[PriorRequest]
    personal_data_purged: bool


class ApproveRequest(BaseModel):
    """How to answer a request: the username (default: the requested one) and what happens to the group."""

    model_config = ConfigDict(extra="forbid")

    username: str | None = Field(
        default=None, min_length=USERNAME_MIN_LENGTH, max_length=USERNAME_MAX_LENGTH, pattern=USERNAME_PATTERN
    )
    group_action: GroupAction
    group_ref: str | None = Field(default=None, min_length=1, max_length=40)
    accepted_name: str | None = Field(default=None, max_length=240)
    extra_group_refs: list[str] = Field(default_factory=list, max_length=20)

    _plain = field_validator("username", "group_ref", "accepted_name", mode="before")(_no_controls)

    @field_validator("extra_group_refs", mode="before")
    @classmethod
    def _extra_refs(cls, value: Any) -> Any:
        if isinstance(value, list):
            for item in value:
                reject_control_characters(item)
        return value

    @field_validator("accepted_name")
    @classmethod
    def _accepted(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalise_group_name(value)


class InviteIssued(BaseModel):
    """A fresh invite link's token, shown once."""

    model_config = ConfigDict(extra="forbid")

    username: str
    token: str
    expires_at: datetime


class ApprovedInvite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str
    expires_at: datetime


class ApproveResponse(BaseModel):
    """The new account, its groups and its invite link; the token is not shown again."""

    model_config = ConfigDict(extra="forbid")

    request_ref: str
    username: str
    groups: list[AccountGroupRef]
    invite: ApprovedInvite


class DeclineRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=2000)

    _text = field_validator("note", mode="before")(_no_controls_in_text)


class DeclineResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_ref: str
    status: AccountRequestStatus


class InviteTokenBody(BaseModel):
    """An invite token, sent in the body so it never sits in a URL."""

    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=128)


class InviteRedeemBody(InviteTokenBody):
    password: str = Field(min_length=8, max_length=1024)


class InviteInspectResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str
    full_name: str | None
    expires_at: datetime
