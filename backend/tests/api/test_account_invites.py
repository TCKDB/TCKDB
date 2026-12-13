"""Invite links: issue, inspect, redeem, expire, re-issue and revoke."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta

import pytest
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select, text

from app.db.models.account_request import AccountInvite, AccountRequest
from app.db.models.api_key import ApiKey
from app.db.models.app_user import AppUser
from app.db.models.common import AppUserRole
from tests.api import _registration_support as _support
from tests.api._registration_support import (
    PASSWORD,
    QUEUE_URL,
    approve,
    first_pending,
    make_user,
    submit,
)

# The registration fixtures, taken by name so no other API test module can pick them up by accident.
app = _support.app
anon = _support.anon
admin = _support.admin
group_ref = _support.group_ref

INSPECT = "/api/v1/auth/invites/inspect"
REDEEM = "/api/v1/auth/invites/redeem"
NEW_PASSWORD = "a-new-password"


@pytest.fixture
def invited(anon, admin, group_ref) -> dict:
    """An approved request: the approval body, with the plain token."""
    assert submit(anon, group_ref).status_code == 202
    resp = approve(admin, first_pending(admin)["request_ref"])
    assert resp.status_code == 201, resp.json()
    return resp.json()


def _redeem(client, token, password=NEW_PASSWORD):
    return client.post(REDEEM, json={"token": token, "password": password})


def _invite(db_session) -> AccountInvite:
    return db_session.scalar(select(AccountInvite))


def _user(db_session, username="newperson") -> AppUser:
    user = db_session.scalar(select(AppUser).where(AppUser.username == username))
    db_session.refresh(user)
    return user


class TestRedeem:
    def test_redeem_works_once(self, anon, invited, db_session):
        token = invited["invite"]["token"]
        first = _redeem(anon, token)
        assert first.status_code == 201, first.json()
        assert first.json()["username"] == "newperson"
        assert "tckdb_session" in first.cookies
        assert first.headers["cache-control"] == "no-store"
        second = _redeem(anon, token, "another-password")
        assert second.status_code == 410
        assert second.json()["code"] == "invite_already_used"
        anon.cookies.clear()
        ok = anon.post("/api/v1/auth/login", json={"username": "newperson", "password": NEW_PASSWORD})
        assert ok.status_code == 200
        bad = anon.post("/api/v1/auth/login", json={"username": "newperson", "password": "another-password"})
        assert bad.status_code == 401

    def test_the_new_session_is_usable(self, anon, invited):
        assert _redeem(anon, invited["invite"]["token"]).status_code == 201
        assert anon.get("/api/v1/auth/me").status_code == 200

    def test_an_expired_invite_is_refused_and_the_account_stays_without_a_password(self, anon, invited, db_session):
        invite = _invite(db_session)
        invite.expires_at = invite.expires_at - timedelta(days=30)
        db_session.flush()
        resp = _redeem(anon, invited["invite"]["token"])
        assert (resp.status_code, resp.json()["code"]) == (410, "invite_expired")
        assert _user(db_session).password_hash is None

    def test_reissue_replaces_the_old_token(self, anon, admin, invited, db_session):
        old = invited["invite"]["token"]
        resp = admin.post("/api/v1/admin/accounts/newperson/invite")
        assert resp.status_code == 201, resp.json()
        assert resp.headers["cache-control"] == "no-store"
        new = resp.json()["token"]
        assert new != old and new.startswith("tckinv_")
        refused = _redeem(anon, old)
        assert (refused.status_code, refused.json()["code"]) == (404, "invite_invalid")
        assert _redeem(anon, new).status_code == 201

    def test_a_revoked_token_and_an_unknown_token_are_the_same_404(self, anon, admin, invited):
        assert admin.delete("/api/v1/admin/accounts/newperson/invite").status_code == 204
        revoked = _redeem(anon, invited["invite"]["token"])
        unknown = _redeem(anon, "tckinv_" + "x" * 43)
        assert (revoked.status_code, revoked.json()["code"]) == (404, "invite_invalid")
        assert (unknown.status_code, unknown.json()["code"]) == (404, "invite_invalid")
        assert revoked.json()["detail"] == unknown.json()["detail"]

    def test_an_inactive_account_cannot_redeem(self, anon, invited, db_session):
        _user(db_session).is_active = False
        db_session.flush()
        resp = _redeem(anon, invited["invite"]["token"])
        assert resp.status_code == 403
        assert resp.json()["detail"] == "Account is inactive."
        assert _user(db_session).password_hash is None

    def test_a_short_password_is_422(self, anon, invited):
        assert _redeem(anon, invited["invite"]["token"], "short").status_code == 422

    def test_login_before_redemption_matches_a_wrong_password(self, anon, invited):
        pending = anon.post("/api/v1/auth/login", json={"username": "newperson", "password": PASSWORD})
        wrong = anon.post("/api/v1/auth/login", json={"username": "nobody-here", "password": PASSWORD})
        assert pending.status_code == wrong.status_code == 401
        assert pending.content == wrong.content


class TestInspect:
    def test_inspect_reads_without_consuming(self, anon, invited, db_session):
        token = invited["invite"]["token"]
        resp = anon.post(INSPECT, json={"token": token})
        assert resp.status_code == 200, resp.json()
        assert resp.headers["cache-control"] == "no-store"
        assert set(resp.json()) == {"username", "full_name", "expires_at"}
        assert resp.json()["username"] == "newperson"
        assert _invite(db_session).redeemed_at is None
        assert _redeem(anon, token).status_code == 201

    def test_inspect_runs_the_same_refusals(self, anon, admin, invited, db_session):
        token = invited["invite"]["token"]
        assert _redeem(anon, token).status_code == 201
        assert anon.post(INSPECT, json={"token": token}).json()["code"] == "invite_already_used"
        assert anon.post(INSPECT, json={"token": "tckinv_nope"}).json()["code"] == "invite_invalid"
        invite = _invite(db_session)
        invite.redeemed_at = None
        invite.expires_at = invite.expires_at - timedelta(days=30)
        db_session.flush()
        assert anon.post(INSPECT, json={"token": token}).json()["code"] == "invite_expired"


class TestStoredToken:
    def test_only_the_hash_is_stored_and_the_token_is_never_read_back(self, anon, admin, invited, db_session):
        token = invited["invite"]["token"]
        assert _invite(db_session).token_hash == hashlib.sha256(token.encode()).hexdigest()
        for table in (AccountInvite, AccountRequest, AppUser):
            for column in sa_inspect(table).columns:
                if str(column.type).upper().startswith(("TEXT", "VARCHAR", "CHAR")):
                    hit = db_session.execute(
                        text(f'SELECT count(*) FROM "{table.__tablename__}" WHERE "{column.name}"::text LIKE :p'),
                        {"p": f"%{token}%"},
                    ).scalar()
                    assert hit == 0, f"{table.__tablename__}.{column.name}"
        ref = approve_ref = admin.get(QUEUE_URL, params={"status": "approved"}).json()["items"][0]["request_ref"]
        assert token not in admin.get(QUEUE_URL, params={"status": "approved"}).text
        assert token not in admin.get(f"{QUEUE_URL}/{ref}").text
        assert approve_ref


class TestReissueRefusals:
    def test_an_account_with_a_password_gets_no_link(self, admin, db_session):
        make_user(db_session, "has-password")
        resp = admin.post("/api/v1/admin/accounts/has-password/invite")
        assert (resp.status_code, resp.json()["code"]) == (409, "account_has_credential")

    def test_an_inactive_account_gets_no_link(self, admin, invited, db_session):
        _user(db_session).is_active = False
        db_session.flush()
        resp = admin.post("/api/v1/admin/accounts/newperson/invite")
        assert (resp.status_code, resp.json()["code"]) == (409, "account_inactive")

    @pytest.mark.parametrize("role", [AppUserRole.admin, AppUserRole.curator])
    def test_a_maintainer_or_curator_gets_no_link(self, admin, db_session, role):
        user = make_user(db_session, "staffer", role)
        user.password_hash = None
        db_session.flush()
        resp = admin.post("/api/v1/admin/accounts/staffer/invite")
        assert (resp.status_code, resp.json()["code"]) == (409, "account_role_not_invitable")

    def test_an_account_with_a_live_api_key_gets_no_link(self, admin, db_session):
        user = make_user(db_session, "keyholder")
        user.password_hash = None
        db_session.add(ApiKey(user_id=user.id, key_hash="0" * 64))
        db_session.flush()
        resp = admin.post("/api/v1/admin/accounts/keyholder/invite")
        assert (resp.status_code, resp.json()["code"]) == (409, "account_has_credential")

    def test_a_revoked_api_key_does_not_block_a_link(self, admin, db_session):
        user = make_user(db_session, "oldkey")
        user.password_hash = None
        db_session.add(ApiKey(user_id=user.id, key_hash="1" * 64, revoked_at=datetime(2026, 1, 1)))
        db_session.flush()
        assert admin.post("/api/v1/admin/accounts/oldkey/invite").status_code == 201

    def test_an_unknown_account(self, admin):
        resp = admin.post("/api/v1/admin/accounts/nobody-here/invite")
        assert (resp.status_code, resp.json()["code"]) == (404, "user_not_found")

    def test_revoke_then_revoke_again(self, admin, invited):
        assert admin.delete("/api/v1/admin/accounts/newperson/invite").status_code == 204
        again = admin.delete("/api/v1/admin/accounts/newperson/invite")
        assert (again.status_code, again.json()["code"]) == (404, "invite_not_found")

    def test_revoke_with_no_invite_at_all(self, admin, db_session):
        make_user(db_session, "plain")
        assert admin.delete("/api/v1/admin/accounts/plain/invite").status_code == 404

    def test_reissue_for_an_account_with_no_prior_invite(self, admin, db_session):
        user = make_user(db_session, "bare")
        user.password_hash = None
        db_session.flush()
        resp = admin.post("/api/v1/admin/accounts/bare/invite")
        assert resp.status_code == 201
        assert resp.json()["username"] == "bare"
