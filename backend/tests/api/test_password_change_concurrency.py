"""Password changes against logins and key requests already under way, on real transactions."""

from __future__ import annotations

import hashlib
import io
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.api import deps as api_deps
from app.api.app import create_app
from app.db.models.api_key import ApiKey
from app.db.models.app_user import AppUser
from app.db.models.user_session import UserSession
from app.services.auth import create_session, end_sessions, hash_password, set_password, verify_password
from scripts import reset_password as cli
from tests.api.test_account_invite_concurrency import scratch_engine  # noqa: F401  (a fixture)

OLD, NEW = "the-old-password", "a-new-password"
AUTH = "/api/v1/auth"


def _legacy_hash(plain: str) -> str:
    salt = b"0123456789abcdef"
    digest = hashlib.pbkdf2_hmac("sha256", plain.encode(), salt, 1000)
    return f"pbkdf2_sha256$1000${salt.hex()}${digest.hex()}"


@pytest.fixture
def engine(scratch_engine):  # noqa: F811
    previous = api_deps.bind_ambient_session_factory(scratch_engine)
    yield scratch_engine
    api_deps.bind_ambient_session_factory(previous)


@pytest.fixture
def account(engine):
    """``(user id, username, token of a live session)``."""
    with Session(engine) as session:
        user = AppUser(username=f"pw-{uuid.uuid4().hex[:10]}", password_hash=hash_password(OLD))
        session.add(user)
        session.flush()
        _, token = create_session(session, user)
        session.commit()
        return user.id, user.username, token


def _set_hash(engine, user_id: int, value: str) -> None:
    with Session(engine) as session, session.begin():
        session.get_one(AppUser, user_id).password_hash = value


def _hash(engine, user_id: int) -> str:
    with Session(engine) as session:
        return session.get_one(AppUser, user_id).password_hash


def _count(engine, model, user_id: int) -> int:
    with Session(engine) as session:
        live = select(func.count()).select_from(model).where(model.user_id == user_id, model.revoked_at.is_(None))
        return session.scalar(live)


def _post(path: str, body: dict, token: str | None = None):
    with TestClient(create_app()) as client:
        if token:
            client.cookies.set("tckdb_session", token)
        return client.post(AUTH + path, json=body)


def _during(engine, change, request):
    """Make *request* while *change* is done but not committed; commit once the request is waiting for it."""
    with ThreadPoolExecutor(max_workers=1) as pool, Session(engine) as session:
        change(session)
        pending = pool.submit(request)
        deadline = time.monotonic() + 20
        waiting = 0
        with engine.connect() as probe:
            while not waiting and not pending.done() and time.monotonic() < deadline:
                waiting = probe.scalar(
                    text(
                        "SELECT count(*) FROM pg_stat_activity"
                        " WHERE datname = current_database() AND wait_event_type = 'Lock'"
                    )
                )
                probe.rollback()
                time.sleep(0.02)
        session.commit()
        response = pending.result(timeout=30)
    assert waiting, "the request did not wait for the change"
    return response


def _reset(user_id: int):
    def change(session: Session) -> None:
        user = session.get_one(AppUser, user_id)
        set_password(session, user, NEW)
        end_sessions(session, user)

    return change


@pytest.mark.parametrize("legacy", [False, True])
def test_a_login_under_way_with_the_old_password_is_refused(engine, account, legacy):
    user_id, username, _ = account
    if legacy:  # a hash that login would upgrade, writing the old password back
        _set_hash(engine, user_id, _legacy_hash(OLD))
    resp = _during(engine, _reset(user_id), lambda: _post("/login", {"username": username, "password": OLD}))
    assert resp.status_code == 401
    assert _count(engine, UserSession, user_id) == 0
    assert verify_password(NEW, _hash(engine, user_id))


def test_a_login_survives_another_login_upgrading_the_hash(engine, account):
    user_id, username, _ = account
    _set_hash(engine, user_id, _legacy_hash(OLD))

    def upgrade(session: Session) -> None:
        session.get_one(AppUser, user_id).password_hash = hash_password(OLD)
        session.flush()

    resp = _during(engine, upgrade, lambda: _post("/login", {"username": username, "password": OLD}))
    assert resp.status_code == 200


def test_a_key_request_under_way_is_refused(engine, account):
    user_id, _, token = account
    resp = _during(engine, _reset(user_id), lambda: _post("/api-keys", {"label": "late"}, token))
    assert resp.status_code == 401
    assert _count(engine, ApiKey, user_id) == 0


def test_a_second_change_is_judged_against_the_first(engine, account):
    user_id, _, token = account
    body = {"current_password": OLD, "new_password": "a-third-password"}
    resp = _during(engine, _reset(user_id), lambda: _post("/password", body, token))
    assert (resp.status_code, resp.json()["code"]) == (403, "current_password_incorrect")
    assert verify_password(NEW, _hash(engine, user_id))


def test_the_route_saves_the_change(engine, account):
    user_id, _, token = account
    assert _post("/password", {"current_password": OLD, "new_password": NEW}, token).status_code == 200
    assert verify_password(NEW, _hash(engine, user_id))
    assert _count(engine, UserSession, user_id) == 1


def test_the_command_saves_the_change(engine, account, monkeypatch):
    user_id, username, _ = account
    monkeypatch.setattr(cli, "create_engine", lambda *args, **kwargs: engine)
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO(NEW + "\n"))
    assert cli.main(["--username", username]) == 0
    assert verify_password(NEW, _hash(engine, user_id))
    assert _count(engine, UserSession, user_id) == 0
