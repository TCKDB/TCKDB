"""Contributor groups: a maintainer-kept list, memberships with history, merge forwarding and the peer query.

Refusals are :class:`GroupRefused` (409) or :class:`~app.api.errors.NotFoundError` (404); the routes turn them into
the ``code: message`` detail. Timestamps come from the database clock, as the column defaults do.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Select, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.errors import NotFoundError, not_found
from app.db.models.account_request import AccountRequest
from app.db.models.app_user import AppUser
from app.db.models.common import AccountRequestStatus, ContributorGroupStatus, GroupMembershipEnd
from app.db.models.contributor_group import ContributorGroup, ContributorGroupMembership

GROUP_NOT_FOUND = "group_not_found"
USER_NOT_FOUND = "user_not_found"
GROUP_NAME_TAKEN = "group_name_taken"
GROUP_NOT_ACTIVE = "group_not_active"
GROUP_MERGE_INTO_SELF = "group_merge_into_self"
GROUP_HAS_MEMBERS = "group_has_members"
LAST_GROUP_MEMBERSHIP = "last_group_membership"

NAME_MAX_LENGTH = 120
_NAME_INDEX = "uq_contributor_group_lower_name"
_LIVE_MEMBERSHIP_INDEX = "uq_contributor_group_membership_live"

#: Marks a field a caller did not pass, so ``None`` can mean "clear it".
UNSET = object()


class GroupRefused(Exception):
    """A request the group rules refuse: ``code`` is the stable token, ``status`` the HTTP status."""

    def __init__(self, code: str, status: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.message = message


def normalise_group_name(name: str) -> str:
    """The name with surrounding whitespace removed; 1 to :data:`NAME_MAX_LENGTH` characters."""
    cleaned = name.strip()
    if not cleaned or len(cleaned) > NAME_MAX_LENGTH:
        raise ValueError(f"a group name is 1 to {NAME_MAX_LENGTH} characters")
    return cleaned


def _constraint_name(exc: IntegrityError) -> str | None:
    return getattr(getattr(exc.orig, "diag", None), "constraint_name", None)


def _name_taken() -> GroupRefused:
    return GroupRefused(GROUP_NAME_TAKEN, 409, "A group with this name exists; names are compared ignoring case.")


def _not_active(group: ContributorGroup) -> GroupRefused:
    return GroupRefused(GROUP_NOT_ACTIVE, 409, f"The group is {group.status.value}, not active.")


def _name_in_use(session: Session, name: str, *, exclude_id: int | None = None) -> bool:
    query = select(ContributorGroup.id).where(func.lower(ContributorGroup.name) == name.lower())
    if exclude_id is not None:
        query = query.where(ContributorGroup.id != exclude_id)
    return session.scalar(query.limit(1)) is not None


def get_group_by_ref(session: Session, ref: str, *, lock: bool = False) -> ContributorGroup:
    """The group with this public ref; ``lock`` takes the row ``FOR UPDATE``."""
    query = select(ContributorGroup).where(ContributorGroup.public_ref == ref)
    if lock:
        query = query.with_for_update()
    group = session.scalar(query)
    if group is None:
        raise not_found("group", ref=ref, code=GROUP_NOT_FOUND)
    return group


def get_user_by_username(session: Session, username: str) -> AppUser:
    """The account with this username."""
    user = session.scalar(select(AppUser).where(AppUser.username == username))
    if user is None:
        raise NotFoundError("account not found", code=USER_NOT_FOUND)
    return user


def create_group(session: Session, *, name: str, description: str | None, actor: AppUser) -> ContributorGroup:
    """Add an active group named ``name``."""
    cleaned = normalise_group_name(name)
    if _name_in_use(session, cleaned):
        raise _name_taken()
    group = ContributorGroup(name=cleaned, description=description, created_by=actor.id)
    try:
        with session.begin_nested():
            session.add(group)
            session.flush()
    except IntegrityError as exc:
        if _constraint_name(exc) == _NAME_INDEX:
            raise _name_taken() from None
        raise
    return group


def update_group(
    session: Session,
    group: ContributorGroup,
    *,
    name: object = UNSET,
    description: object = UNSET,
) -> ContributorGroup:
    """Rename a group or change its description; only an active group is edited."""
    session.refresh(group, with_for_update=True)
    if group.status is not ContributorGroupStatus.active:
        raise _not_active(group)
    if name is not UNSET:
        cleaned = normalise_group_name(str(name))
        if _name_in_use(session, cleaned, exclude_id=group.id):
            raise _name_taken()
        group.name = cleaned
    if description is not UNSET:
        group.description = None if description is None else str(description)
    try:
        with session.begin_nested():
            session.flush()
    except IntegrityError as exc:
        if _constraint_name(exc) == _NAME_INDEX:
            raise _name_taken() from None
        raise
    return group


def _lock_groups(session: Session, *groups: ContributorGroup) -> None:
    """Lock the rows in id order so two merges naming the same pair cannot deadlock, and re-read them."""
    ids = sorted({g.id for g in groups})
    session.scalars(
        select(ContributorGroup).where(ContributorGroup.id.in_(ids)).order_by(ContributorGroup.id).with_for_update()
    ).all()
    for group in groups:
        session.refresh(group)


def merge_group(
    session: Session, source: ContributorGroup, into: ContributorGroup, *, actor: AppUser
) -> ContributorGroup:
    """Merge ``source`` into ``into``.

    The source's live memberships end with reason ``group_merged`` and open in the target (an account already there
    keeps its own). Pending requests naming the source name the target, and earlier merges into the source forward to
    the target, so forwarding stays one hop.
    """
    if source.id == into.id:
        raise GroupRefused(GROUP_MERGE_INTO_SELF, 409, "A group cannot be merged into itself.")
    _lock_groups(session, source, into)
    for group in (source, into):
        if group.status is not ContributorGroupStatus.active:
            raise _not_active(group)

    live = session.scalars(
        select(ContributorGroupMembership)
        .where(ContributorGroupMembership.group_id == source.id, ContributorGroupMembership.ended_at.is_(None))
        .order_by(ContributorGroupMembership.id)
        .with_for_update()
    ).all()
    already_there = set(
        session.scalars(
            select(ContributorGroupMembership.user_id).where(
                ContributorGroupMembership.group_id == into.id, ContributorGroupMembership.ended_at.is_(None)
            )
        )
    )
    now = func.now()
    for membership in live:
        membership.ended_at = now
        membership.end_reason = GroupMembershipEnd.group_merged
        membership.ended_by = actor.id
    session.flush()
    for membership in live:
        if membership.user_id not in already_there:
            session.add(
                ContributorGroupMembership(user_id=membership.user_id, group_id=into.id, added_by=actor.id)
            )

    session.execute(
        update(AccountRequest)
        .where(AccountRequest.requested_group_id == source.id, AccountRequest.status == AccountRequestStatus.pending)
        .values(requested_group_id=into.id)
        .execution_options(synchronize_session="fetch")
    )
    session.execute(
        update(ContributorGroup)
        .where(ContributorGroup.merged_into_group_id == source.id)
        .values(merged_into_group_id=into.id)
        .execution_options(synchronize_session="fetch")
    )
    source.status = ContributorGroupStatus.merged
    source.merged_into_group_id = into.id
    session.flush()
    return source


def retire_group(session: Session, group: ContributorGroup) -> ContributorGroup:
    """Close a group to new members and to the public list; a group with live members is refused."""
    _lock_groups(session, group)
    if group.status is not ContributorGroupStatus.active:
        raise _not_active(group)
    if live_member_count(session, group.id):
        raise GroupRefused(GROUP_HAS_MEMBERS, 409, "The group still has members; move or remove them first.")
    group.status = ContributorGroupStatus.retired
    session.flush()
    return group


def live_member_count(session: Session, group_id: int) -> int:
    return (
        session.scalar(
            select(func.count())
            .select_from(ContributorGroupMembership)
            .where(ContributorGroupMembership.group_id == group_id, ContributorGroupMembership.ended_at.is_(None))
        )
        or 0
    )


def _live_membership(session: Session, user_id: int, group_id: int) -> ContributorGroupMembership | None:
    return session.scalar(
        select(ContributorGroupMembership).where(
            ContributorGroupMembership.user_id == user_id,
            ContributorGroupMembership.group_id == group_id,
            ContributorGroupMembership.ended_at.is_(None),
        )
    )


def add_membership(
    session: Session, user: AppUser, group: ContributorGroup, *, actor: AppUser
) -> tuple[ContributorGroupMembership, bool]:
    """Put ``user`` in ``group``; returns the live membership and whether this call created it."""
    session.execute(
        select(ContributorGroup.id).where(ContributorGroup.id == group.id).with_for_update(read=True)
    )
    session.refresh(group)
    existing = _live_membership(session, user.id, group.id)
    if existing is not None:
        return existing, False
    if group.status is not ContributorGroupStatus.active:
        raise _not_active(group)
    membership = ContributorGroupMembership(user_id=user.id, group_id=group.id, added_by=actor.id)
    try:
        with session.begin_nested():
            session.add(membership)
            session.flush()
    except IntegrityError as exc:
        if _constraint_name(exc) != _LIVE_MEMBERSHIP_INDEX:
            raise
        existing = _live_membership(session, user.id, group.id)
        if existing is None:
            raise
        return existing, False
    return membership, True


def end_membership(session: Session, user: AppUser, group: ContributorGroup, *, actor: AppUser) -> bool:
    """End ``user``'s live membership of ``group``; False when there is none.

    An account's last live membership is not ended. The account row is locked so two removals cannot each see the
    other group still there.
    """
    session.execute(select(AppUser.id).where(AppUser.id == user.id).with_for_update())
    membership = _live_membership(session, user.id, group.id)
    if membership is None:
        return False
    remaining = session.scalar(
        select(func.count())
        .select_from(ContributorGroupMembership)
        .where(ContributorGroupMembership.user_id == user.id, ContributorGroupMembership.ended_at.is_(None))
    )
    if (remaining or 0) <= 1:
        raise GroupRefused(
            LAST_GROUP_MEMBERSHIP, 409, "An account keeps at least one group; add another before removing this one."
        )
    membership.ended_at = func.now()
    membership.end_reason = GroupMembershipEnd.removed
    membership.ended_by = actor.id
    session.flush()
    return True


def live_groups_for_user(session: Session, user_id: int) -> list[tuple[ContributorGroup, datetime]]:
    """The groups ``user_id`` belongs to now, with when they joined, by name."""
    rows = session.execute(
        select(ContributorGroup, ContributorGroupMembership.created_at)
        .join(ContributorGroupMembership, ContributorGroupMembership.group_id == ContributorGroup.id)
        .where(ContributorGroupMembership.user_id == user_id, ContributorGroupMembership.ended_at.is_(None))
        .order_by(func.lower(ContributorGroup.name), ContributorGroup.id)
    ).all()
    return [(group, joined) for group, joined in rows]


def public_active_groups() -> Select[tuple[ContributorGroup]]:
    """The groups the public list shows: active ones, by name."""
    return (
        select(ContributorGroup)
        .where(ContributorGroup.status == ContributorGroupStatus.active)
        .order_by(func.lower(ContributorGroup.name), ContributorGroup.id)
    )


def group_peer_ids(session: Session, user_id: int, *, at: datetime | None = None) -> set[int]:
    """The other accounts sharing a group with ``user_id``: now, or at the time ``at``.

    A membership covers the half-open interval from its start to its end, so at the instant a merge ends one
    membership and opens the next an account is counted once.
    """
    mine = ContributorGroupMembership
    theirs = select(ContributorGroupMembership).subquery()
    query = (
        select(theirs.c.user_id)
        .join(mine, mine.group_id == theirs.c.group_id)
        .where(mine.user_id == user_id, theirs.c.user_id != user_id)
        .distinct()
    )
    if at is None:
        query = query.where(mine.ended_at.is_(None), theirs.c.ended_at.is_(None))
    else:
        query = query.where(
            mine.created_at <= at,
            (mine.ended_at.is_(None)) | (mine.ended_at > at),
            theirs.c.created_at <= at,
            (theirs.c.ended_at.is_(None)) | (theirs.c.ended_at > at),
        )
    return set(session.scalars(query))
