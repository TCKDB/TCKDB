"""Admin routes for contributor groups and account memberships.

Every route needs a logged-in admin (a session, not an API key). Groups and memberships are addressed by public ref and
username, never by id.
"""

from __future__ import annotations

from collections.abc import Sequence

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_write_db, require_session_admin
from app.api.routes._pagination import PaginatedResponse
from app.api.server_faults import ServerFaultRoute
from app.db.models.app_user import AppUser
from app.db.models.common import ContributorGroupStatus
from app.db.models.contributor_group import ContributorGroup, ContributorGroupMembership
from app.schemas.entities.contributor_group import (
    AdminGroup,
    GroupCreateRequest,
    GroupMember,
    GroupMergeRequest,
    GroupUpdateRequest,
    MembershipResponse,
)
from app.services import contributor_groups
from app.services.contributor_groups import GroupRefused

router = APIRouter(route_class=ServerFaultRoute)


def _refusal(exc: GroupRefused) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=f"{exc.code}: {exc.message}")


def _admin_groups(session: Session, groups: Sequence[ContributorGroup]) -> list[AdminGroup]:
    """The groups as maintainers see them, with member counts and names looked up in one query each."""
    ids = [g.id for g in groups]
    counts: dict[int, int] = {}
    if ids:
        counts = dict(
            session.execute(
                select(ContributorGroupMembership.group_id, func.count())
                .where(ContributorGroupMembership.group_id.in_(ids), ContributorGroupMembership.ended_at.is_(None))
                .group_by(ContributorGroupMembership.group_id)
            ).all()
        )
    target_ids = {g.merged_into_group_id for g in groups if g.merged_into_group_id is not None}
    target_refs: dict[int, str] = {}
    if target_ids:
        target_refs = dict(
            session.execute(
                select(ContributorGroup.id, ContributorGroup.public_ref).where(ContributorGroup.id.in_(target_ids))
            ).all()
        )
    creator_ids = {g.created_by for g in groups if g.created_by is not None}
    creators: dict[int, str] = {}
    if creator_ids:
        creators = dict(session.execute(select(AppUser.id, AppUser.username).where(AppUser.id.in_(creator_ids))).all())
    return [
        AdminGroup(
            group_ref=g.public_ref,
            name=g.name,
            description=g.description,
            status=g.status,
            merged_into_ref=target_refs.get(g.merged_into_group_id) if g.merged_into_group_id is not None else None,
            member_count=counts.get(g.id, 0),
            created_at=g.created_at,
            created_by_username=creators.get(g.created_by) if g.created_by is not None else None,
        )
        for g in groups
    ]


@router.get("/groups", response_model=PaginatedResponse[AdminGroup])
def list_groups(
    status: ContributorGroupStatus | None = None,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _admin: AppUser = Depends(require_session_admin),
    session: Session = Depends(get_db),
) -> PaginatedResponse[AdminGroup]:
    """Every group with its status and live member count, by name; ``status`` narrows."""
    filters = [] if status is None else [ContributorGroup.status == status]
    total = session.scalar(select(func.count()).select_from(ContributorGroup).where(*filters))
    rows = session.scalars(
        select(ContributorGroup)
        .where(*filters)
        .order_by(func.lower(ContributorGroup.name), ContributorGroup.id)
        .offset(offset)
        .limit(limit)
    ).all()
    return PaginatedResponse(items=_admin_groups(session, rows), total=total or 0, skip=offset, limit=limit)


@router.post("/groups", response_model=AdminGroup, status_code=201)
def create_group(
    request: GroupCreateRequest,
    admin: AppUser = Depends(require_session_admin),
    session: Session = Depends(get_write_db, scope="function"),
) -> AdminGroup:
    """Add a group; a name differing only in case from an existing one is refused with 409 ``group_name_taken``."""
    try:
        group = contributor_groups.create_group(
            session, name=request.name, description=request.description, actor=admin
        )
    except GroupRefused as exc:
        raise _refusal(exc) from None
    return _admin_groups(session, [group])[0]


@router.patch("/groups/{group_ref}", response_model=AdminGroup)
def update_group(
    group_ref: str,
    request: GroupUpdateRequest,
    _admin: AppUser = Depends(require_session_admin),
    session: Session = Depends(get_write_db, scope="function"),
) -> AdminGroup:
    """Rename a group or change its description; only an active group is edited (409 ``group_not_active``)."""
    group = contributor_groups.get_group_by_ref(session, group_ref)
    changes = {
        field: getattr(request, field) for field in ("name", "description") if field in request.model_fields_set
    }
    try:
        contributor_groups.update_group(session, group, **changes)
    except GroupRefused as exc:
        raise _refusal(exc) from None
    return _admin_groups(session, [group])[0]


@router.post("/groups/{group_ref}/merge", response_model=AdminGroup)
def merge_group(
    group_ref: str,
    request: GroupMergeRequest,
    admin: AppUser = Depends(require_session_admin),
    session: Session = Depends(get_write_db, scope="function"),
) -> AdminGroup:
    """Merge this group into another: its live members move, and pending requests and earlier merges follow."""
    source = contributor_groups.get_group_by_ref(session, group_ref)
    target = contributor_groups.get_group_by_ref(session, request.into_group_ref)
    try:
        contributor_groups.merge_group(session, source, target, actor=admin)
    except GroupRefused as exc:
        raise _refusal(exc) from None
    return _admin_groups(session, [source])[0]


@router.post("/groups/{group_ref}/retire", response_model=AdminGroup)
def retire_group(
    group_ref: str,
    _admin: AppUser = Depends(require_session_admin),
    session: Session = Depends(get_write_db, scope="function"),
) -> AdminGroup:
    """Close a group to new members and to the public list; a group with live members is refused."""
    group = contributor_groups.get_group_by_ref(session, group_ref)
    try:
        contributor_groups.retire_group(session, group)
    except GroupRefused as exc:
        raise _refusal(exc) from None
    return _admin_groups(session, [group])[0]


@router.get("/groups/{group_ref}/members", response_model=PaginatedResponse[GroupMember])
def list_group_members(
    group_ref: str,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    _admin: AppUser = Depends(require_session_admin),
    session: Session = Depends(get_db),
) -> PaginatedResponse[GroupMember]:
    """The live members of a group, by username."""
    group = contributor_groups.get_group_by_ref(session, group_ref)
    live = (ContributorGroupMembership.group_id == group.id, ContributorGroupMembership.ended_at.is_(None))
    total = session.scalar(select(func.count()).select_from(ContributorGroupMembership).where(*live))
    adder = AppUser.__table__.alias("adder")
    rows = session.execute(
        select(AppUser.username, AppUser.full_name, ContributorGroupMembership.created_at, adder.c.username)
        .select_from(ContributorGroupMembership)
        .join(AppUser, AppUser.id == ContributorGroupMembership.user_id)
        .outerjoin(adder, adder.c.id == ContributorGroupMembership.added_by)
        .where(*live)
        .order_by(AppUser.username)
        .offset(offset)
        .limit(limit)
    ).all()
    return PaginatedResponse(
        items=[
            GroupMember(username=username, full_name=full_name, joined_at=joined, added_by_username=added_by)
            for username, full_name, joined, added_by in rows
        ],
        total=total or 0,
        skip=offset,
        limit=limit,
    )


@router.put(
    "/accounts/{username}/groups/{group_ref}",
    response_model=MembershipResponse,
    status_code=201,
    responses={200: {"model": MembershipResponse, "description": "The account was already a member."}},
)
def put_membership(
    username: str,
    group_ref: str,
    response: Response,
    admin: AppUser = Depends(require_session_admin),
    session: Session = Depends(get_write_db, scope="function"),
) -> MembershipResponse:
    """Put an account in a group: 201 when this call adds it, 200 when it already belongs."""
    user = contributor_groups.get_user_by_username(session, username)
    group = contributor_groups.get_group_by_ref(session, group_ref)
    try:
        membership, created = contributor_groups.add_membership(session, user, group, actor=admin)
    except GroupRefused as exc:
        raise _refusal(exc) from None
    if not created:
        response.status_code = 200
    return MembershipResponse(
        username=user.username, group_ref=group.public_ref, name=group.name, joined_at=membership.created_at
    )


@router.delete("/accounts/{username}/groups/{group_ref}", status_code=204)
def delete_membership(
    username: str,
    group_ref: str,
    admin: AppUser = Depends(require_session_admin),
    session: Session = Depends(get_write_db, scope="function"),
) -> Response:
    """End an account's membership of a group. An account's last group is refused (409 ``last_group_membership``)."""
    user = contributor_groups.get_user_by_username(session, username)
    group = contributor_groups.get_group_by_ref(session, group_ref)
    try:
        contributor_groups.end_membership(session, user, group, actor=admin)
    except GroupRefused as exc:
        raise _refusal(exc) from None
    return Response(status_code=204)
