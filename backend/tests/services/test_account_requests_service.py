"""Retention purge of decided account requests."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select, text

from app.api.config import settings
from app.db.models.account_request import AccountRequest
from app.db.models.app_user import AppUser
from app.db.models.common import AccountRequestStatus, AppUserRole
from app.services import account_requests

PERSONAL = ("requested_username", "full_name", "email", "orcid", "affiliation", "message", "decision_note")


def _user(session, username: str) -> AppUser:
    user = AppUser(username=username, role=AppUserRole.user)
    session.add(user)
    session.flush()
    return user


def _request(session, status: AccountRequestStatus, *, age_days: int | None, n: int, proposed="Some Lab"):
    """A request with every personal field set, decided ``age_days`` ago (``None`` for pending)."""
    decider = _user(session, f"decider{n}")
    created = _user(session, f"created{n}") if status is AccountRequestStatus.approved else None
    row = AccountRequest(
        status=status,
        requested_username=f"name{n}",
        full_name=f"Full Name {n}",
        email=None if status is AccountRequestStatus.approved else f"p{n}@example.org",
        orcid="0000-0002-1825-0097" if n == 0 else None,
        affiliation="Uni",
        message="words",
        proposed_group_name=proposed,
        decision_note="note" if status is not AccountRequestStatus.pending else None,
        decided_by=None if status is AccountRequestStatus.pending else decider.id,
        created_user_id=created.id if created else None,
    )
    if status is not AccountRequestStatus.pending:
        row.decided_at = func.now()
    session.add(row)
    session.flush()
    if age_days is not None:
        session.execute(
            text("UPDATE account_request SET decided_at = now() - make_interval(days => :d) WHERE id = :i"),
            {"d": age_days, "i": row.id},
        )
    session.refresh(row)
    return row


def _purged(row) -> bool:
    return row.personal_data_purged_at is not None


def test_declined_requests_are_purged_after_the_window_and_not_before(db_session):
    old = _request(db_session, AccountRequestStatus.declined, age_days=91, n=1)
    young = _request(db_session, AccountRequestStatus.declined, age_days=89, n=2)
    assert account_requests.purge_expired(db_session) == 1
    db_session.refresh(old)
    db_session.refresh(young)
    assert _purged(old) and not _purged(young)
    assert all(getattr(old, f) is None for f in PERSONAL)
    assert all(getattr(young, f) is not None for f in ("requested_username", "full_name", "email", "message"))


def test_approved_requests_are_purged_after_the_shorter_window(db_session):
    old = _request(db_session, AccountRequestStatus.approved, age_days=31, n=1)
    young = _request(db_session, AccountRequestStatus.approved, age_days=29, n=2)
    assert account_requests.purge_expired(db_session) == 1
    db_session.refresh(old)
    db_session.refresh(young)
    assert _purged(old) and not _purged(young)
    assert all(getattr(old, f) is None for f in PERSONAL)
    assert young.full_name == "Full Name 2"


def test_pending_requests_are_never_purged(db_session):
    pending = _request(db_session, AccountRequestStatus.pending, age_days=None, n=1)
    db_session.execute(text("UPDATE account_request SET created_at = now() - interval '2000 days'"))
    assert account_requests.purge_expired(db_session) == 0
    db_session.refresh(pending)
    assert pending.email == "p1@example.org" and not _purged(pending)


def test_the_proposed_group_name_and_the_stub_survive(db_session):
    row = _request(db_session, AccountRequestStatus.declined, age_days=400, n=1, proposed="Kept Lab")
    account_requests.purge_expired(db_session)
    db_session.refresh(row)
    assert row.proposed_group_name == "Kept Lab"
    assert row.status is AccountRequestStatus.declined
    assert row.decided_at is not None and row.decided_by is not None
    assert row.public_ref.startswith("areq_")


def test_a_purged_row_is_not_counted_twice(db_session):
    _request(db_session, AccountRequestStatus.declined, age_days=400, n=1)
    assert account_requests.purge_expired(db_session) == 1
    assert account_requests.purge_expired(db_session) == 0


def test_dry_run_counts_without_writing(db_session):
    row = _request(db_session, AccountRequestStatus.declined, age_days=400, n=1)
    assert account_requests.purge_expired(db_session, dry_run=True) == 1
    db_session.refresh(row)
    assert row.email is not None and not _purged(row)


def test_windows_follow_the_settings(db_session, monkeypatch):
    row = _request(db_session, AccountRequestStatus.declined, age_days=10, n=1)
    monkeypatch.setattr(settings, "account_request_declined_retention_days", 5)
    assert account_requests.purge_expired(db_session) == 1
    db_session.refresh(row)
    assert _purged(row)


@pytest.fixture
def _client_parts(db_session):
    from fastapi.testclient import TestClient

    from app.api.app import create_app
    from app.api.deps import get_db, get_write_db

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_write_db] = lambda: db_session
    with TestClient(app) as client:
        yield client


def test_the_queue_read_and_the_public_post_both_purge(_client_parts, db_session):
    from tests.api._registration_support import QUEUE_URL, login, make_user

    client = _client_parts
    make_user(db_session, "boss", AppUserRole.admin)
    login(client, "boss")
    old = _request(db_session, AccountRequestStatus.declined, age_days=400, n=1)
    assert client.get(QUEUE_URL, params={"status": "declined"}).json()["items"][0]["personal_data_purged"] is True
    db_session.refresh(old)
    assert _purged(old)

    again = _request(db_session, AccountRequestStatus.declined, age_days=400, n=2)
    group = client.post("/api/v1/admin/groups", json={"name": "G"}).json()["group_ref"]
    client.cookies.clear()
    resp = client.post(
        "/api/v1/account-requests",
        json={"requested_username": "abc", "full_name": "A B", "email": "ab@example.org", "group_ref": group},
    )
    assert resp.status_code == 202
    db_session.refresh(again)
    assert _purged(again)
    assert db_session.scalar(select(func.count()).select_from(AccountRequest)) == 3
