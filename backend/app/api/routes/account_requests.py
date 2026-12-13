"""Public reads for account registration: the list of groups a requester can pick from."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.api.routes._pagination import PaginatedResponse
from app.api.server_faults import ServerFaultRoute
from app.schemas.entities.contributor_group import PublicGroup
from app.services import contributor_groups

router = APIRouter(route_class=ServerFaultRoute)


@router.get("/groups", response_model=PaginatedResponse[PublicGroup])
def list_public_groups(
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_db),
) -> PaginatedResponse[PublicGroup]:
    """The active contributor groups, by name: public, and only a name and a description each."""
    active = contributor_groups.public_active_groups()
    total = session.scalar(select(func.count()).select_from(active.order_by(None).subquery()))
    rows = session.scalars(active.offset(offset).limit(limit)).all()
    return PaginatedResponse(
        items=[PublicGroup(group_ref=g.public_ref, name=g.name, description=g.description) for g in rows],
        total=total or 0,
        skip=offset,
        limit=limit,
    )

