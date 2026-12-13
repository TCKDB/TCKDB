"""An address given on the form is served to a signed-in maintainer and to nobody else, and never written to a log."""

from __future__ import annotations

import logging
import re

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.config import settings
from app.db.models.account_request import AccountRequest
from app.db.models.common import AppUserRole
from app.services import account_requests
from tests.api._registration_support import (
    QUEUE_URL,
    approve,
    login,
    make_user,
    submit,
)

SENTINEL = "sentinel.7f3a91@example.org"
SENTINEL_NAME = "Sentinel Persona Quux"
MIN_OK_ROUTES = 8


def _file(anon, group_ref, n: int):
    resp = submit(
        anon,
        group_ref,
        email=f"{n}.{SENTINEL}",
        requested_username=f"sentinel-user-{n}",
        full_name=f"{SENTINEL_NAME} {n}",
    )
    assert resp.status_code == 202


@pytest.fixture
def three_states(anon, admin, group_ref):
    """One pending, one approved and one declined request, each carrying the sentinel address."""
    for n in range(3):
        _file(anon, group_ref, n)
    items = admin.get(QUEUE_URL).json()["items"]
    refs = [i["request_ref"] for i in items]
    assert approve(admin, refs[1]).status_code == 201
    assert admin.post(f"{QUEUE_URL}/{refs[2]}/decline", json={"note": f"declined {SENTINEL}"}).status_code == 200
    return refs


def _fill(route_path: str, refs: list[str], group_ref: str) -> str:
    def value(match: re.Match) -> str:
        name = match.group(1)
        if name == "request_ref":
            return refs[0]
        if name == "group_ref":
            return group_ref
        if name == "username":
            return "sentinel-user-1"
        return "x"

    return re.sub(r"\{([^}:]+)(?::[^}]*)?\}", value, route_path)


def _get_routes(app) -> list[str]:
    return sorted(
        {r.path for r in app.routes if isinstance(r, APIRoute) and "GET" in r.methods and r.path.startswith("/api/v1")}
    )


def _crawl(app, client: TestClient, refs, group_ref) -> tuple[dict[str, int], list[str]]:
    statuses: dict[str, int] = {}
    leaks: list[str] = []
    for path in _get_routes(app):
        url = _fill(path, refs, group_ref)
        resp = client.get(url)
        statuses[path] = resp.status_code
        text = resp.text
        if SENTINEL in text or SENTINEL_NAME in text:
            leaks.append(f"{path} -> {resp.status_code}")
    return statuses, leaks


class TestNoPublicRead:
    @pytest.mark.parametrize("who", ["anonymous", "user", "curator"])
    def test_no_get_route_serves_the_address(self, app, three_states, group_ref, db_session, who):
        if who != "anonymous":
            make_user(db_session, f"crawler-{who}", AppUserRole(who))
        with TestClient(app, raise_server_exceptions=False) as client:
            if who != "anonymous":
                login(client, f"crawler-{who}")
            statuses, leaks = _crawl(app, client, three_states, group_ref)
        assert leaks == []
        ok = [p for p, s in statuses.items() if s == 200]
        assert len(ok) >= MIN_OK_ROUTES, statuses
        assert "/api/v1/admin/account-requests" in statuses
        assert "/api/v1/admin/account-requests/{request_ref}" in statuses
        assert statuses["/api/v1/admin/account-requests"] in (401, 403)
        assert statuses["/api/v1/admin/account-requests/{request_ref}"] in (401, 403)
        if who == "curator":
            assert statuses["/api/v1/admin/account-requests"] == 403

    def test_the_maintainer_does_see_it(self, admin, three_states):
        assert SENTINEL in admin.get(QUEUE_URL).text

    def test_the_holder_sees_the_address_on_me_only(self, anon, admin, three_states, db_session):
        from app.db.models.app_user import AppUser

        holder = db_session.scalar(select(AppUser).where(AppUser.username == "sentinel-user-1"))
        assert holder.email == f"1.{SENTINEL}"
        users = admin.get("/api/v1/admin/users")
        assert SENTINEL not in users.text


class TestNoErrorBodyEcho:
    def test_422_bodies_do_not_carry_the_value(self, anon, group_ref):
        bad_email = submit(anon, group_ref, email=f"{SENTINEL} not valid", full_name=SENTINEL_NAME)
        bad_orcid = submit(anon, group_ref, orcid=f"0000-0002-1825-009{SENTINEL}")
        wrong_digit = submit(anon, group_ref, orcid="0000-0002-1825-0098", message=SENTINEL)
        for resp in (bad_email, bad_orcid, wrong_digit):
            assert resp.status_code == 422
            assert SENTINEL not in resp.text
            assert SENTINEL_NAME not in resp.text
        assert "0000-0002-1825-0098" not in wrong_digit.text

    def test_404_and_429_bodies_do_not_carry_the_value(self, anon, group_ref, monkeypatch):
        missing = submit(anon, "grp_missing", email=SENTINEL)
        assert missing.status_code == 404
        assert SENTINEL not in missing.text
        monkeypatch.setattr(settings, "rate_limit_enabled", True)
        monkeypatch.setattr(settings, "rate_limit_account_request_per_hour", 1)
        from app.api.rate_limit import reset_rate_limit_store

        reset_rate_limit_store()
        try:
            assert submit(anon, group_ref, email=SENTINEL).status_code == 202
            limited = submit(anon, group_ref, email=SENTINEL)
            assert limited.status_code == 429
            assert SENTINEL not in limited.text
        finally:
            reset_rate_limit_store()

    def test_closed_and_full_bodies_do_not_carry_the_value(self, anon, group_ref, monkeypatch):
        monkeypatch.setattr(settings, "account_request_max_pending", 1)
        assert submit(anon, group_ref, email="first@example.org").status_code == 202
        full = submit(anon, group_ref, email=SENTINEL)
        assert full.status_code == 503
        assert SENTINEL not in full.text
        monkeypatch.setattr(settings, "account_requests_enabled", False)
        closed = submit(anon, group_ref, email=SENTINEL)
        assert closed.status_code == 403
        assert SENTINEL not in closed.text


class TestNoLogging:
    def test_the_address_is_never_logged_across_the_flow(self, anon, admin, group_ref, db_session, caplog, monkeypatch):
        caplog.set_level(logging.WARNING)
        caplog.set_level(logging.DEBUG, logger="app")

        assert submit(anon, group_ref, email=SENTINEL, full_name=SENTINEL_NAME).status_code == 202
        assert submit(anon, group_ref, email=SENTINEL.upper(), full_name="x").status_code == 202
        assert submit(anon, group_ref, email=f"{SENTINEL} bad").status_code == 422
        assert submit(anon, "grp_missing", email=SENTINEL).status_code == 404

        ref = admin.get(QUEUE_URL).json()["items"][0]["request_ref"]
        assert approve(admin, ref).status_code == 201

        # A second request for the same address, approved after the account holds it: a pre-check refusal.
        assert submit(anon, group_ref, email=SENTINEL, requested_username="again").status_code == 202
        again = admin.get(QUEUE_URL).json()["items"][0]["request_ref"]
        assert approve(admin, again).json()["code"] == "email_taken"

        # The database refusal, with the pre-check skipped: the driver's own message names the address.
        with monkeypatch.context() as patched:
            patched.setattr(account_requests, "_conflict_code", lambda *a, **k: None)
            refused = approve(admin, again, username="another-name")
        assert refused.status_code == 409
        assert refused.json()["code"] == "email_taken"

        assert admin.post(f"{QUEUE_URL}/{again}/decline", json={"note": "no"}).status_code == 200
        assert SENTINEL not in caplog.text
        assert SENTINEL.upper() not in caplog.text
        assert SENTINEL_NAME not in caplog.text
        for record in caplog.records:
            assert SENTINEL not in record.getMessage()
            assert SENTINEL not in str(record.args)
            assert SENTINEL not in str(record.exc_info)
        assert db_session.scalar(select(AccountRequest.id).limit(1)) is not None
