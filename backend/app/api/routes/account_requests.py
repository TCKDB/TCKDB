"""Public routes for account registration: the groups a requester can pick from and the request form itself."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.config import settings
from app.api.deps import get_db, get_write_db
from app.api.routes._pagination import PaginatedResponse
from app.api.server_faults import ServerFaultRoute
from app.schemas.entities.account_request import AccountRequestCreate, AccountRequestReceived
from app.schemas.entities.contributor_group import PublicGroup
from app.services import account_requests, contributor_groups
from app.services.account_requests import AccountRequestRefused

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


@router.post("/account-requests", response_model=AccountRequestReceived, status_code=202)
def request_account(
    body: AccountRequestCreate,
    session: Session = Depends(get_write_db, scope="function"),
) -> AccountRequestReceived:
    """Ask for an account. A maintainer decides; the answer is the same whatever the request turns out to be.

    A taken username, an address or ORCID iD that already has an account, a repeat of a pending request and a filled
    honeypot all answer 202 with this one body, so the form cannot be used to look anyone up. The caller learns the
    outcome from the maintainer, out of band.
    """
    if not settings.account_requests_enabled:
        raise HTTPException(status_code=403, detail="account_requests_closed: Account requests are closed here.")
    try:
        account_requests.submit(session, body)
    except AccountRequestRefused as exc:
        raise HTTPException(status_code=exc.status, detail=f"{exc.code}: {exc.detail}") from None
    return AccountRequestReceived()
