"""Shared fixtures and helpers for the account-request and invite tests.

Import the fixtures into a test module by name; they share the transaction-scoped ``db_session``.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.api.app import create_app
from app.api.deps import get_db, get_write_db
from app.db.models.account_request import AccountInvite, AccountRequest
from app.db.models.app_user import AppUser
from app.db.models.common import AppUserRole
from app.db.models.contributor_group import ContributorGroup, ContributorGroupMembership
from app.services.auth import hash_password

PASSWORD = "password-123"
FORM_URL = "/api/v1/account-requests"
QUEUE_URL = "/api/v1/admin/account-requests"
ORCID = "0000-0002-1825-0097"
OTHER_ORCID = "0000-0001-5109-3700"
RECEIVED = {"status": "received"}


def make_user(
    db_session, username: str, role: AppUserRole = AppUserRole.user, *, email: str | None = None, orcid: str | None = None
) -> AppUser:
    user = AppUser(
        username=username,
        role=role,
        email=email,
        orcid=orcid,
        password_hash=hash_password(PASSWORD),
        is_active=True,
    )
    db_session.add(user)
    db_session.flush()
    return user


def login(client: TestClient, username: str, password: str = PASSWORD) -> None:
    client.cookies.clear()
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.json()


@pytest.fixture
def app(db_session):
    application = create_app()
    application.dependency_overrides[get_db] = lambda: db_session
    application.dependency_overrides[get_write_db] = lambda: db_session
    return application


@pytest.fixture
def anon(app) -> TestClient:
    with TestClient(app) as client:
        yield client


@pytest.fixture
def admin(app, db_session) -> TestClient:
    make_user(db_session, "boss", AppUserRole.admin)
    with TestClient(app) as client:
        login(client, "boss")
        yield client


@pytest.fixture
def group_ref(admin) -> str:
    resp = admin.post("/api/v1/admin/groups", json={"name": "Dana Lab"})
    assert resp.status_code == 201, resp.json()
    return resp.json()["group_ref"]


def form(group_ref: str | None = None, **over: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "requested_username": "newperson",
        "full_name": "New Person",
        "email": "new.person@example.org",
    }
    if group_ref is not None:
        body["group_ref"] = group_ref
    body.update(over)
    return {k: v for k, v in body.items() if v is not None}


def submit(client: TestClient, group_ref: str, **over: Any):
    return client.post(FORM_URL, json=form(group_ref, **over))


def counts(db_session) -> dict[str, int]:
    return {
        "users": db_session.scalar(select(func.count()).select_from(AppUser)),
        "invites": db_session.scalar(select(func.count()).select_from(AccountInvite)),
        "groups": db_session.scalar(select(func.count()).select_from(ContributorGroup)),
        "memberships": db_session.scalar(select(func.count()).select_from(ContributorGroupMembership)),
        "requests": db_session.scalar(select(func.count()).select_from(AccountRequest)),
    }


def first_pending(admin: TestClient) -> dict:
    resp = admin.get(QUEUE_URL)
    assert resp.status_code == 200, resp.json()
    return resp.json()["items"][0]


def approve(admin: TestClient, request_ref: str, **body: Any):
    body.setdefault("group_action", "use_requested")
    return admin.post(f"{QUEUE_URL}/{request_ref}/approve", json=body)


def walk_keys(value, path: str = ""):
    """Every dict key anywhere in a JSON body, with its path."""
    if isinstance(value, dict):
        for key, inner in value.items():
            yield f"{path}.{key}", key
            yield from walk_keys(inner, f"{path}.{key}")
    elif isinstance(value, list):
        for index, inner in enumerate(value):
            yield from walk_keys(inner, f"{path}[{index}]")
