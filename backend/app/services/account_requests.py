"""Account requests: the public form's write, the maintainer's decisions and the retention purge.

Nothing here logs a request's address, name or ORCID iD, and a database refusal is turned into a code before it can
reach a log line: the driver's message names the offending value.

Refusals are :class:`AccountRequestRefused`; an unknown request is a :class:`~app.api.errors.NotFoundError`. Timestamps
the database sets come from its clock, as the column defaults do.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta

from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.api.config import settings
from app.api.errors import not_found
from app.db.models.account_request import AccountInvite, AccountRequest
from app.db.models.app_user import AppUser
from app.db.models.common import (
    AccountRequestGroupOutcome,
    AccountRequestStatus,
    AppUserRole,
    ContributorGroupStatus,
)
from app.db.models.contributor_group import ContributorGroup
from app.schemas.entities.account_request import (
    AccountRequestCreate,
    AdminAccountRequest,
    ApprovedInvite,
    ApproveRequest,
    ApproveResponse,
    PriorRequest,
)
from app.schemas.entities.contributor_group import AccountGroupRef
from app.services import contributor_groups
from app.services.auth import invite_state, issue_invite
from app.services.public_refs import make_opaque_ref

logger = logging.getLogger(__name__)

ACCOUNT_REQUEST_NOT_FOUND = "account_request_not_found"
ACCOUNT_REQUEST_NOT_PENDING = "account_request_not_pending"
ACCOUNT_REQUEST_QUEUE_FULL = "account_request_queue_full"
ACCOUNT_REQUEST_UNAVAILABLE = "account_request_unavailable"
ACCOUNT_REQUEST_FAILED = "account_request_failed"
GROUP_REQUIRED = "account_request_group_required"
GROUP_ACTION_INVALID = "account_request_group_action_invalid"
USERNAME_TAKEN = "username_taken"
EMAIL_TAKEN = "email_taken"
ORCID_TAKEN = "orcid_taken"

_TAKEN_MESSAGES = {
    USERNAME_TAKEN: "That username is already in use.",
    EMAIL_TAKEN: "That email address is already in use.",
    ORCID_TAKEN: "That ORCID iD is already in use.",
}

#: The ``app_user`` uniqueness rules approval can trip, by the constraint name the driver reports.
APPROVAL_CONFLICTS: dict[str, str] = {
    "uq_app_user_username": USERNAME_TAKEN,
    "uq_app_user_email": EMAIL_TAKEN,
    "uq_app_user_orcid": ORCID_TAKEN,
}


class AccountRequestRefused(Exception):
    """A request the account-request rules refuse: ``code`` is the stable token, ``status`` the HTTP status."""

    def __init__(self, code: str, status: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.detail = message


@contextmanager
def _scrubbed_driver_errors(action: str) -> Iterator[None]:
    """Turn a driver error into a coded refusal that names no value.

    SQLAlchemy's error text carries every bound parameter, which here is the requester's address, name and message,
    so only the exception type and SQLSTATE are logged and the driver's error is dropped.
    """
    try:
        yield
    except AccountRequestRefused:
        raise
    except DBAPIError as exc:
        logger.error(
            "account request %s failed: %s sqlstate=%s",
            action,
            type(exc).__name__,
            getattr(exc.orig, "sqlstate", None),
        )
        if isinstance(exc, OperationalError):
            raise AccountRequestRefused(
                ACCOUNT_REQUEST_UNAVAILABLE, 503, "Database temporarily unavailable. Retry shortly."
            ) from None
        raise AccountRequestRefused(
            ACCOUNT_REQUEST_FAILED, 500, "The database refused this request and nothing from it was saved."
        ) from None


def _taken(code: str) -> AccountRequestRefused:
    return AccountRequestRefused(code, 409, _TAKEN_MESSAGES[code])


# ---------------------------------------------------------------------------
# The public form
# ---------------------------------------------------------------------------


def _form_group(session: Session, ref: str) -> ContributorGroup:
    """The active group a form names: a merged group forwards to its target, a retired one is not found."""
    group = contributor_groups.get_group_by_ref(session, ref)
    if group.status is ContributorGroupStatus.merged and group.merged_into_group_id is not None:
        group = session.get(ContributorGroup, group.merged_into_group_id)
    if group is None or group.status is not ContributorGroupStatus.active:
        raise not_found("group", ref=ref, code=contributor_groups.GROUP_NOT_FOUND)
    return group


def submit(session: Session, body: AccountRequestCreate) -> None:
    """Record a request, or count a repeat of one still pending; the first submission's fields are never replaced.

    A filled honeypot stores nothing. The caller answers the same way whatever happened here.
    """
    if body.website and body.website.strip():
        return
    group = _form_group(session, body.group_ref) if body.group_ref is not None else None
    table = AccountRequest.__table__
    with _scrubbed_driver_errors("submission"):
        purge_expired(session)
        # A repeat of an address already pending adds no row, so a full queue still answers it.
        repeat = session.scalar(
            select(AccountRequest.id).where(
                AccountRequest.status == AccountRequestStatus.pending,
                func.lower(AccountRequest.email) == func.lower(body.email),
            )
        )
        if repeat is None:
            pending = session.scalar(
                select(func.count())
                .select_from(AccountRequest)
                .where(AccountRequest.status == AccountRequestStatus.pending)
            )
            if (pending or 0) >= settings.account_request_max_pending:
                raise AccountRequestRefused(
                    ACCOUNT_REQUEST_QUEUE_FULL, 503, "Too many requests are waiting for review; try again later."
                )
        # A Core insert does not run the mapper's public-ref listener, so the ref is set here.
        stmt = pg_insert(table).values(
            public_ref=make_opaque_ref("areq"),
            status=AccountRequestStatus.pending,
            requested_username=body.requested_username,
            full_name=body.full_name,
            email=body.email,
            orcid=body.orcid,
            affiliation=body.affiliation,
            message=body.message,
            requested_group_id=group.id if group is not None else None,
            proposed_group_name=body.proposed_group_name,
            submit_count=1,
            last_submitted_at=func.now(),
        )
        session.execute(
            stmt.on_conflict_do_update(
                index_elements=[func.lower(table.c.email)],
                index_where=text("status = 'pending'"),
                set_={"submit_count": table.c.submit_count + 1, "last_submitted_at": func.now()},
            )
        )


# ---------------------------------------------------------------------------
# Retention
# ---------------------------------------------------------------------------

_PERSONAL_FIELDS = ("requested_username", "full_name", "email", "orcid", "affiliation", "message", "decision_note")


def purge_expired(session: Session, *, dry_run: bool = False) -> int:
    """Clear the personal fields of decided requests past their retention window; return how many rows.

    Declined and approved requests have their own windows. Pending requests are never touched. The group choice stays,
    because a request must always name one. With ``dry_run`` the rows are counted and left alone.
    """
    windows = (
        (AccountRequestStatus.declined, settings.account_request_declined_retention_days),
        (AccountRequestStatus.approved, settings.account_request_approved_retention_days),
    )
    expired = or_(
        *(
            and_(
                AccountRequest.status == status,
                AccountRequest.decided_at < func.localtimestamp() - timedelta(days=days),
            )
            for status, days in windows
        )
    )
    unpurged = and_(AccountRequest.personal_data_purged_at.is_(None), expired)
    if dry_run:
        return session.scalar(select(func.count()).select_from(AccountRequest).where(unpurged)) or 0
    values: dict[str, object] = dict.fromkeys(_PERSONAL_FIELDS)
    values["personal_data_purged_at"] = func.now()
    result = session.execute(
        update(AccountRequest).where(unpurged).values(**values).execution_options(synchronize_session="fetch")
    )
    return result.rowcount or 0


# ---------------------------------------------------------------------------
# The maintainer's reads
# ---------------------------------------------------------------------------


def _usernames(session: Session, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    return dict(session.execute(select(AppUser.id, AppUser.username).where(AppUser.id.in_(ids))).all())


def _views(session: Session, rows: list[AccountRequest]) -> list[AdminAccountRequest]:
    """The rows as maintainers see them; every lookup is one query for the whole page.

    Earlier requests are linked by address or ORCID iD. Approval clears the address, so an approved request is found
    again by its ORCID iD only; ``email_matches_existing_account`` still flags the address.
    """
    if not rows:
        return []
    people = _usernames(
        session, {r.decided_by for r in rows if r.decided_by} | {r.created_user_id for r in rows if r.created_user_id}
    )
    group_ids = {r.requested_group_id for r in rows if r.requested_group_id}
    groups = {}
    if group_ids:
        groups = {
            g.id: g for g in session.scalars(select(ContributorGroup).where(ContributorGroup.id.in_(group_ids)))
        }

    emails = {r.email.lower() for r in rows if r.email}
    orcids = {r.orcid for r in rows if r.orcid}
    names = {r.requested_username for r in rows if r.requested_username}
    account_emails = set(
        session.scalars(select(func.lower(AppUser.email)).where(func.lower(AppUser.email).in_(emails)))
        if emails
        else []
    )
    account_orcids = set(session.scalars(select(AppUser.orcid).where(AppUser.orcid.in_(orcids))) if orcids else [])
    account_names = set(session.scalars(select(AppUser.username).where(AppUser.username.in_(names))) if names else [])

    related: list[AccountRequest] = []
    if emails or orcids:
        clauses = []
        if emails:
            clauses.append(func.lower(AccountRequest.email).in_(emails))
        if orcids:
            clauses.append(AccountRequest.orcid.in_(orcids))
        related = list(
            session.scalars(select(AccountRequest).where(or_(*clauses)).order_by(AccountRequest.created_at, AccountRequest.id))
        )

    created_ids = {r.created_user_id for r in rows if r.created_user_id}
    latest_invite: dict[int, AccountInvite] = {}
    if created_ids:
        for invite in session.scalars(
            select(AccountInvite).where(AccountInvite.user_id.in_(created_ids)).order_by(AccountInvite.id)
        ):
            latest_invite[invite.user_id] = invite

    views = []
    for row in rows:
        others = [
            o
            for o in related
            if o.id != row.id
            and ((row.email and o.email and o.email.lower() == row.email.lower()) or (row.orcid and o.orcid == row.orcid))
        ]
        group = groups.get(row.requested_group_id) if row.requested_group_id else None
        invite = latest_invite.get(row.created_user_id) if row.created_user_id else None
        views.append(
            AdminAccountRequest(
                request_ref=row.public_ref,
                status=row.status,
                created_at=row.created_at,
                submit_count=row.submit_count,
                last_submitted_at=row.last_submitted_at,
                requested_username=row.requested_username,
                full_name=row.full_name,
                email=row.email,
                orcid=row.orcid,
                affiliation=row.affiliation,
                message=row.message,
                requested_group=AccountGroupRef(group_ref=group.public_ref, name=group.name) if group else None,
                proposed_group_name=row.proposed_group_name,
                decided_at=row.decided_at,
                decided_by_username=people.get(row.decided_by) if row.decided_by else None,
                decision_note=row.decision_note,
                group_outcome=row.group_outcome,
                created_username=people.get(row.created_user_id) if row.created_user_id else None,
                invite_status=invite_state(invite) if invite is not None else "none",
                email_matches_existing_account=bool(row.email) and row.email.lower() in account_emails,
                orcid_matches_existing_account=bool(row.orcid) and row.orcid in account_orcids,
                orcid_matches_other_request=bool(row.orcid) and any(o.orcid == row.orcid for o in others),
                username_matches_existing_account=bool(row.requested_username)
                and row.requested_username in account_names,
                prior_requests=[
                    PriorRequest(request_ref=o.public_ref, status=o.status, decided_at=o.decided_at) for o in others
                ],
                personal_data_purged=row.personal_data_purged_at is not None,
            )
        )
    return views


def list_queue(
    session: Session, *, status: AccountRequestStatus, limit: int, offset: int
) -> tuple[list[AdminAccountRequest], int]:
    """The requests in ``status``, oldest first, with the total; purges expired personal data first."""
    purge_expired(session)
    where = AccountRequest.status == status
    total = session.scalar(select(func.count()).select_from(AccountRequest).where(where)) or 0
    rows = list(
        session.scalars(
            select(AccountRequest)
            .where(where)
            .order_by(AccountRequest.created_at, AccountRequest.id)
            .offset(offset)
            .limit(limit)
        )
    )
    return _views(session, rows), total


def _get(session: Session, ref: str, *, lock: bool = False) -> AccountRequest:
    query = select(AccountRequest).where(AccountRequest.public_ref == ref)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    row = session.scalar(query)
    if row is None:
        raise not_found("account request", ref=ref, code=ACCOUNT_REQUEST_NOT_FOUND)
    return row


def get_request(session: Session, ref: str) -> AdminAccountRequest:
    """One request as a maintainer sees it; purges expired personal data first."""
    purge_expired(session)
    return _views(session, [_get(session, ref)])[0]


# ---------------------------------------------------------------------------
# Decisions
# ---------------------------------------------------------------------------


def _locked_pending(session: Session, ref: str) -> AccountRequest:
    row = _get(session, ref, lock=True)
    if row.status is not AccountRequestStatus.pending:
        raise AccountRequestRefused(ACCOUNT_REQUEST_NOT_PENDING, 409, "This request has already been decided.")
    return row


def _conflict_code(session: Session, row: AccountRequest, username: str) -> str | None:
    """The code for an account that already holds this username, address or ORCID iD, or ``None``."""
    if session.scalar(select(AppUser.id).where(AppUser.username == username)) is not None:
        return USERNAME_TAKEN
    if row.email and session.scalar(select(AppUser.id).where(func.lower(AppUser.email) == row.email.lower())) is not None:
        return EMAIL_TAKEN
    if row.orcid and session.scalar(select(AppUser.id).where(AppUser.orcid == row.orcid)) is not None:
        return ORCID_TAKEN
    return None


def _invalid_action(message: str) -> AccountRequestRefused:
    return AccountRequestRefused(GROUP_ACTION_INVALID, 422, message)


def _active(group: ContributorGroup) -> ContributorGroup:
    if group.status is not ContributorGroupStatus.active:
        raise AccountRequestRefused(
            contributor_groups.GROUP_NOT_ACTIVE, 409, f"The group is {group.status.value}, not active."
        )
    return group


def _resolve_groups(
    session: Session, row: AccountRequest, body: ApproveRequest, *, actor: AppUser
) -> tuple[list[ContributorGroup], AccountRequestGroupOutcome | None]:
    """The groups the account joins and what became of the request's group choice."""
    action = body.group_action
    proposed = row.proposed_group_name
    groups: list[ContributorGroup] = []
    outcome: AccountRequestGroupOutcome
    if action == "use_requested":
        if row.requested_group_id is None:
            raise _invalid_action("This request proposed a new group; choose how to answer the proposal.")
        if body.group_ref is not None or body.accepted_name is not None:
            raise _invalid_action("group_ref and accepted_name do not apply to use_requested.")
        groups.append(_active(session.get(ContributorGroup, row.requested_group_id)))
        outcome = AccountRequestGroupOutcome.requested_existing
    else:
        if proposed is None:
            raise _invalid_action("This request named an existing group; use use_requested.")
        if action == "accept_proposed":
            if body.group_ref is not None:
                raise _invalid_action("group_ref does not apply to accept_proposed.")
            groups.append(
                contributor_groups.create_group(
                    session, name=body.accepted_name or proposed, description=None, actor=actor
                )
            )
            outcome = AccountRequestGroupOutcome.proposed_accepted
        else:
            if body.accepted_name is not None:
                raise _invalid_action("accepted_name applies only to accept_proposed.")
            if action == "merge_proposed" and body.group_ref is None:
                raise _invalid_action("merge_proposed needs the group_ref to merge into.")
            if body.group_ref is not None:
                groups.append(_active(contributor_groups.get_group_by_ref(session, body.group_ref)))
            outcome = (
                AccountRequestGroupOutcome.proposed_merged
                if action == "merge_proposed"
                else AccountRequestGroupOutcome.proposed_declined
            )
    for extra_ref in body.extra_group_refs:
        extra = _active(contributor_groups.get_group_by_ref(session, extra_ref))
        if extra.id not in {g.id for g in groups}:
            groups.append(extra)
    if not groups:
        raise AccountRequestRefused(GROUP_REQUIRED, 422, "An account needs at least one group.")
    return groups, outcome


def _constraint_name(exc: IntegrityError) -> str | None:
    return getattr(getattr(exc.orig, "diag", None), "constraint_name", None)


def approve(session: Session, ref: str, body: ApproveRequest, *, actor: AppUser) -> ApproveResponse:
    """Turn a pending request into a passwordless account in its groups with a one-time invite link.

    Everything after the request lock runs in a savepoint, so a refusal leaves no account, group, membership or invite
    behind. The plain token is in the returned value only.
    """
    row = _locked_pending(session, ref)
    with _scrubbed_driver_errors("approval"):
        return _approve_locked(session, row, body, actor=actor)


def _approve_locked(session: Session, row: AccountRequest, body: ApproveRequest, *, actor: AppUser) -> ApproveResponse:
    try:
        with session.begin_nested():
            username = body.username or row.requested_username
            code = _conflict_code(session, row, username)
            if code is not None:
                raise _taken(code)
            groups, outcome = _resolve_groups(session, row, body, actor=actor)
            user = AppUser(
                username=username,
                email=row.email,
                full_name=row.full_name,
                affiliation=row.affiliation,
                orcid=row.orcid,
                password_hash=None,
                role=AppUserRole.user,
                is_active=True,
            )
            session.add(user)
            session.flush()
            for group in groups:
                contributor_groups.add_membership(session, user, group, actor=actor)
            invite, token = issue_invite(session, user, actor=actor, account_request_id=row.id)
            row.status = AccountRequestStatus.approved
            row.decided_at = func.now()
            row.decided_by = actor.id
            row.group_outcome = outcome
            row.created_user_id = user.id
            row.email = None
            session.flush()
            return ApproveResponse(
                request_ref=row.public_ref,
                username=user.username,
                groups=[AccountGroupRef(group_ref=g.public_ref, name=g.name) for g in groups],
                invite=ApprovedInvite(token=token, expires_at=invite.expires_at),
            )
    except IntegrityError as exc:
        # The driver's message names the offending value; only the constraint name is used.
        constraint = _constraint_name(exc)
        code = APPROVAL_CONFLICTS.get(constraint or "")
        if code is None:
            logger.warning(
                "account approval refused by an unmapped integrity rule: constraint=%r sqlstate=%r",
                constraint,
                getattr(exc.orig, "sqlstate", None),
            )
            raise AccountRequestRefused(
                "unique_conflict", 409, "Username, email or ORCID iD already in use."
            ) from None
        raise _taken(code) from None


def decline(session: Session, ref: str, *, note: str | None, actor: AppUser) -> AccountRequest:
    """Close a pending request without an account; nothing is sent to the requester."""
    row = _locked_pending(session, ref)
    with _scrubbed_driver_errors("decision"):
        row.status = AccountRequestStatus.declined
        row.decided_at = func.now()
        row.decided_by = actor.id
        row.decision_note = note
        session.flush()
    return row
