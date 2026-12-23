"""Changing a password: the current one is required, and every earlier session ends."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models.api_key import ApiKey
from app.services.auth import create_api_key, verify_password
from tests.api import _registration_support as _support
from tests.api._registration_support import PASSWORD, login, make_user

app = _support.app

URL = "/api/v1/auth/password"
LOGIN = "/api/v1/auth/login"
ME = "/api/v1/auth/me"
NEW = "a-new-password"


@pytest.fixture
def alice(db_session):
    return make_user(db_session, "alice")


@pytest.fixture
def alice_client(app, alice):
    with TestClient(app) as c:
        login(c, "alice")
        yield c


def _change(alice_client, current=PASSWORD, new=NEW):
    return alice_client.post(URL, json={"current_password": current, "new_password": new})


def _can_login(app, password) -> bool:
    with TestClient(app) as c:
        return c.post(LOGIN, json={"username": "alice", "password": password}).status_code == 200


def test_the_new_password_replaces_the_old_one(app, alice_client):
    resp = _change(alice_client)
    assert resp.status_code == 200, resp.json()
    assert resp.json()["username"] == "alice"
    assert resp.headers["cache-control"] == "no-store"
    assert _can_login(app, NEW)
    assert not _can_login(app, PASSWORD)


def test_other_sessions_end_and_the_caller_stays_signed_in(app, alice_client):
    old_token = alice_client.cookies["tckdb_session"]
    with TestClient(app) as other, TestClient(app) as thief:
        login(other, "alice")
        thief.cookies.set("tckdb_session", old_token)
        assert other.get(ME).status_code == 200
        assert thief.get(ME).status_code == 200
        assert _change(alice_client).status_code == 200
        assert alice_client.cookies["tckdb_session"] != old_token
        assert alice_client.get(ME).status_code == 200
        assert other.get(ME).status_code == 401
        assert thief.get(ME).status_code == 401


def test_another_accounts_session_is_untouched(app, alice_client, db_session):
    make_user(db_session, "bob")
    with TestClient(app) as bob:
        login(bob, "bob")
        assert _change(alice_client).status_code == 200
        assert bob.get(ME).status_code == 200


def test_a_wrong_current_password_changes_nothing(alice_client, alice):
    resp = _change(alice_client, current="not-the-password")
    assert (resp.status_code, resp.json()["code"]) == (403, "current_password_incorrect")
    assert verify_password(PASSWORD, alice.password_hash)
    assert alice_client.get(ME).status_code == 200


@pytest.mark.parametrize("new", ["short", "x" * 1025])
def test_an_unusable_new_password_is_refused(alice_client, alice, new):
    assert _change(alice_client, new=new).status_code == 422
    assert verify_password(PASSWORD, alice.password_hash)


def test_api_keys_keep_working_but_cannot_change_a_password(app, alice_client, alice, db_session):
    _, key = create_api_key(db_session, alice, label="arc")
    with TestClient(app, headers={"X-API-Key": key}) as c:
        assert _change(c).status_code == 401
        assert _change(alice_client).status_code == 200
        assert c.get(ME).status_code == 200
    assert db_session.scalar(select(ApiKey.revoked_at).where(ApiKey.user_id == alice.id)) is None


def test_signed_out_is_refused(app, alice):
    with TestClient(app) as c:
        assert _change(c).status_code == 401
