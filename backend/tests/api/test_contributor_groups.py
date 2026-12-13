"""The contributor-group routes: the public list, the admin routes (session only) and the account's own groups."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.api.app import create_app
from app.api.deps import get_db, get_write_db
from app.db.models.app_user import AppUser
from app.db.models.common import AppUserRole

PASSWORD = "password-123"


@pytest.fixture
def raw_client(db_session) -> TestClient:
    """TestClient without the auth override, sharing the transaction-scoped session."""
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    app.dependency_overrides[get_write_db] = lambda: db_session
    with TestClient(app) as c:
        yield c


def _register(client, username: str, role: AppUserRole | None = None, db_session=None) -> None:
    resp = client.post("/api/v1/auth/register", json={"username": username, "password": PASSWORD})
    assert resp.status_code == 201, resp.json()
    if role is not None:
        user = db_session.scalar(select(AppUser).where(AppUser.username == username))
        user.role = role
        db_session.flush()


def _login(client, username: str) -> None:
    client.cookies.clear()
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    assert resp.status_code == 200, resp.json()


@pytest.fixture
def admin_client(raw_client, db_session) -> TestClient:
    _register(raw_client, "boss", AppUserRole.admin, db_session)
    _login(raw_client, "boss")
    return raw_client


def _create(client, name: str, description: str | None = None) -> dict:
    resp = client.post("/api/v1/admin/groups", json={"name": name, "description": description})
    assert resp.status_code == 201, resp.json()
    return resp.json()


def _member(client, username: str, group_ref: str):
    return client.put(f"/api/v1/admin/accounts/{username}/groups/{group_ref}")


def _walk_ids(value, path=""):
    """Every key named ``id`` or ending ``_id`` anywhere in a JSON body."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "id" or key.endswith("_id"):
                yield f"{path}.{key}"
            yield from _walk_ids(item, f"{path}.{key}")
    elif isinstance(value, list):
        for item in value:
            yield from _walk_ids(item, path)


class TestPublicList:
    def test_it_needs_no_credential_and_shows_only_active_groups_with_three_fields(self, admin_client):
        keep = _create(admin_client, "Dana Lab", "Technion")
        gone = _create(admin_client, "Retired Lab")
        merged = _create(admin_client, "Old Name")
        assert admin_client.post(f"/api/v1/admin/groups/{gone['group_ref']}/retire").status_code == 200
        assert (
            admin_client.post(
                f"/api/v1/admin/groups/{merged['group_ref']}/merge", json={"into_group_ref": keep["group_ref"]}
            ).status_code
            == 200
        )
        admin_client.cookies.clear()

        resp = admin_client.get("/api/v1/groups")

        assert resp.status_code == 200, resp.json()
        body = resp.json()
        assert [item["name"] for item in body["items"]] == ["Dana Lab"]
        assert set(body["items"][0]) == {"group_ref", "name", "description"}
        assert body["items"][0]["group_ref"] == keep["group_ref"]
        assert body["total"] == 1
        assert not list(_walk_ids(body))

    def test_the_list_is_paginated(self, admin_client):
        for name in ("B", "a", "C"):
            _create(admin_client, name)
        page = admin_client.get("/api/v1/groups", params={"limit": 2, "offset": 1}).json()
        assert [item["name"] for item in page["items"]] == ["B", "C"]
        assert page["total"] == 3
        assert admin_client.get("/api/v1/groups", params={"limit": 201}).status_code == 422


class TestAdminGroups:
    def test_create_then_a_case_variant_is_a_409_with_the_code(self, admin_client):
        created = _create(admin_client, "Dana Lab", "Technion")
        assert created["status"] == "active"
        assert created["member_count"] == 0
        assert created["created_by_username"] == "boss"
        assert created["merged_into_ref"] is None
        assert not list(_walk_ids(created))

        again = admin_client.post("/api/v1/admin/groups", json={"name": "dana lab"})

        assert again.status_code == 409
        assert again.json()["code"] == "group_name_taken"

    def test_a_blank_name_is_a_422(self, admin_client):
        assert admin_client.post("/api/v1/admin/groups", json={"name": "   "}).status_code == 422
        assert admin_client.post("/api/v1/admin/groups", json={"name": "x", "extra": 1}).status_code == 422

    def test_rename_and_a_merged_group_cannot_be_edited(self, admin_client):
        first = _create(admin_client, "First")
        second = _create(admin_client, "Second")
        resp = admin_client.patch(f"/api/v1/admin/groups/{first['group_ref']}", json={"name": "First Lab"})
        assert resp.status_code == 200 and resp.json()["name"] == "First Lab"
        assert resp.json()["group_ref"] == first["group_ref"]
        admin_client.post(f"/api/v1/admin/groups/{first['group_ref']}/merge", json={"into_group_ref": second["group_ref"]})

        stale = admin_client.patch(f"/api/v1/admin/groups/{first['group_ref']}", json={"name": "Again"})
        assert stale.status_code == 409
        assert stale.json()["code"] == "group_not_active"

    def test_merge_moves_members_and_reports_the_target(self, admin_client, db_session):
        source = _create(admin_client, "Source")
        target = _create(admin_client, "Target")
        _register(admin_client, "ann", db_session=db_session)
        _login(admin_client, "boss")
        assert _member(admin_client, "ann", source["group_ref"]).status_code == 201

        merged = admin_client.post(
            f"/api/v1/admin/groups/{source['group_ref']}/merge", json={"into_group_ref": target["group_ref"]}
        )

        assert merged.status_code == 200, merged.json()
        assert merged.json()["status"] == "merged"
        assert merged.json()["merged_into_ref"] == target["group_ref"]
        members = admin_client.get(f"/api/v1/admin/groups/{target['group_ref']}/members").json()
        assert [m["username"] for m in members["items"]] == ["ann"]
        assert set(members["items"][0]) == {"username", "full_name", "joined_at", "added_by_username"}
        assert members["items"][0]["added_by_username"] == "boss"
        assert admin_client.get(f"/api/v1/admin/groups/{source['group_ref']}/members").json()["items"] == []

    def test_merge_refusals_carry_their_codes(self, admin_client):
        one = _create(admin_client, "One")
        two = _create(admin_client, "Two")
        own = admin_client.post(f"/api/v1/admin/groups/{one['group_ref']}/merge", json={"into_group_ref": one["group_ref"]})
        assert own.status_code == 409 and own.json()["code"] == "group_merge_into_self"
        admin_client.post(f"/api/v1/admin/groups/{two['group_ref']}/retire")
        closed = admin_client.post(
            f"/api/v1/admin/groups/{one['group_ref']}/merge", json={"into_group_ref": two["group_ref"]}
        )
        assert closed.status_code == 409 and closed.json()["code"] == "group_not_active"
        unknown = admin_client.post(
            f"/api/v1/admin/groups/{one['group_ref']}/merge", json={"into_group_ref": "grp_" + "a" * 26}
        )
        assert unknown.status_code == 404 and unknown.json()["code"] == "group_not_found"

    def test_retire_refuses_a_group_with_members(self, admin_client, db_session):
        group = _create(admin_client, "G")
        _register(admin_client, "ann", db_session=db_session)
        _login(admin_client, "boss")
        _member(admin_client, "ann", group["group_ref"])
        resp = admin_client.post(f"/api/v1/admin/groups/{group['group_ref']}/retire")
        assert resp.status_code == 409 and resp.json()["code"] == "group_has_members"

    def test_the_list_filters_by_status_and_counts_members(self, admin_client, db_session):
        live = _create(admin_client, "Live")
        gone = _create(admin_client, "Gone")
        admin_client.post(f"/api/v1/admin/groups/{gone['group_ref']}/retire")
        _register(admin_client, "ann", db_session=db_session)
        _login(admin_client, "boss")
        _member(admin_client, "ann", live["group_ref"])

        everything = admin_client.get("/api/v1/admin/groups").json()
        by_name = {item["name"]: item for item in everything["items"]}
        assert by_name["Live"]["member_count"] == 1
        assert by_name["Gone"]["status"] == "retired"
        only = admin_client.get("/api/v1/admin/groups", params={"status": "retired"}).json()
        assert [item["name"] for item in only["items"]] == ["Gone"]
        assert not list(_walk_ids(everything))

    def test_unknown_refs_and_users_are_404s_with_codes(self, admin_client):
        missing = "grp_" + "b" * 26
        for method, url in (
            ("patch", f"/api/v1/admin/groups/{missing}"),
            ("post", f"/api/v1/admin/groups/{missing}/retire"),
            ("get", f"/api/v1/admin/groups/{missing}/members"),
        ):
            resp = getattr(admin_client, method)(url, **({"json": {"name": "x"}} if method == "patch" else {}))
            assert resp.status_code == 404, (method, url)
            assert resp.json()["code"] == "group_not_found"
        group = _create(admin_client, "G")
        resp = _member(admin_client, "ghost", group["group_ref"])
        assert resp.status_code == 404 and resp.json()["code"] == "user_not_found"
        resp = _member(admin_client, "boss", missing)
        assert resp.status_code == 404 and resp.json()["code"] == "group_not_found"


class TestMemberships:
    def test_put_is_201_then_200_and_delete_refuses_the_last_group(self, admin_client, db_session):
        one, two = _create(admin_client, "One"), _create(admin_client, "Two")
        _register(admin_client, "ann", db_session=db_session)
        _login(admin_client, "boss")

        first = _member(admin_client, "ann", one["group_ref"])
        again = _member(admin_client, "ann", one["group_ref"])
        assert first.status_code == 201, first.json()
        assert again.status_code == 200
        assert first.json()["username"] == "ann" and first.json()["group_ref"] == one["group_ref"]
        assert set(first.json()) == {"username", "group_ref", "name", "joined_at"}

        last = admin_client.delete(f"/api/v1/admin/accounts/ann/groups/{one['group_ref']}")
        assert last.status_code == 409 and last.json()["code"] == "last_group_membership"
        live = admin_client.get(f"/api/v1/admin/groups/{one['group_ref']}/members").json()["items"]
        assert [m["username"] for m in live] == ["ann"]

        assert _member(admin_client, "ann", two["group_ref"]).status_code == 201
        removed = admin_client.delete(f"/api/v1/admin/accounts/ann/groups/{one['group_ref']}")
        assert removed.status_code == 204
        assert admin_client.get(f"/api/v1/admin/groups/{one['group_ref']}/members").json()["items"] == []

    def test_a_group_that_is_not_active_takes_no_member(self, admin_client, db_session):
        group = _create(admin_client, "G")
        admin_client.post(f"/api/v1/admin/groups/{group['group_ref']}/retire")
        _register(admin_client, "ann", db_session=db_session)
        _login(admin_client, "boss")
        resp = _member(admin_client, "ann", group["group_ref"])
        assert resp.status_code == 409 and resp.json()["code"] == "group_not_active"


class TestMyGroups:
    def test_a_session_and_an_api_key_both_see_only_live_memberships(self, admin_client, db_session):
        one, two = _create(admin_client, "One"), _create(admin_client, "Two")
        _register(admin_client, "ann", db_session=db_session)
        _login(admin_client, "boss")
        _member(admin_client, "ann", one["group_ref"])
        _member(admin_client, "ann", two["group_ref"])
        admin_client.delete(f"/api/v1/admin/accounts/ann/groups/{one['group_ref']}")

        _login(admin_client, "ann")
        by_session = admin_client.get("/api/v1/auth/me/groups")
        assert by_session.status_code == 200, by_session.json()
        assert [g["group_ref"] for g in by_session.json()] == [two["group_ref"]]
        assert set(by_session.json()[0]) == {"group_ref", "name", "joined_at"}

        key = admin_client.post("/api/v1/auth/api-keys", json={}).json()["key"]
        admin_client.cookies.clear()
        by_key = admin_client.get("/api/v1/auth/me/groups", headers={"X-API-Key": key})
        assert by_key.status_code == 200 and by_key.json() == by_session.json()

    def test_anonymous_callers_are_refused(self, raw_client):
        assert raw_client.get("/api/v1/auth/me/groups").status_code == 401


class TestUserList:
    def test_each_account_carries_its_groups_and_no_group_filters(self, admin_client, db_session):
        group = _create(admin_client, "G")
        _register(admin_client, "ann", db_session=db_session)
        _register(admin_client, "bob", db_session=db_session)
        _login(admin_client, "boss")
        _member(admin_client, "ann", group["group_ref"])

        everyone = admin_client.get("/api/v1/admin/users").json()["items"]
        by_name = {u["username"]: u for u in everyone}
        assert by_name["ann"]["groups"] == [{"group_ref": group["group_ref"], "name": "G"}]
        assert by_name["bob"]["groups"] == []
        assert all("email" not in u and "orcid" not in u for u in everyone)

        ungrouped = admin_client.get("/api/v1/admin/users", params={"no_group": "true"}).json()
        assert {"bob", "boss"} <= {u["username"] for u in ungrouped["items"]}
        assert "ann" not in {u["username"] for u in ungrouped["items"]}
        assert ungrouped["total"] == len(ungrouped["items"])
        grouped = admin_client.get("/api/v1/admin/users", params={"no_group": "false"}).json()
        assert {"ann", "bob", "boss"} <= {u["username"] for u in grouped["items"]}


class TestRoles:
    """Every admin group and account route is session-only and admin-only."""

    ROUTES = (
        ("get", "/api/v1/admin/groups", None),
        ("post", "/api/v1/admin/groups", {"name": "Roles probe"}),
        ("patch", "/api/v1/admin/groups/{ref}", {"name": "Renamed"}),
        ("post", "/api/v1/admin/groups/{ref}/merge", {"into_group_ref": "{ref}"}),
        ("post", "/api/v1/admin/groups/{ref}/retire", None),
        ("get", "/api/v1/admin/groups/{ref}/members", None),
        ("put", "/api/v1/admin/accounts/boss/groups/{ref}", None),
        ("delete", "/api/v1/admin/accounts/boss/groups/{ref}", None),
    )

    def _call(self, client, method, url, body, ref, headers=None):
        url = url.format(ref=ref)
        kwargs = {"headers": headers or {}}
        if body is not None:
            kwargs["json"] = {k: v.format(ref=ref) if isinstance(v, str) else v for k, v in body.items()}
        return getattr(client, method)(url, **kwargs)

    def test_anonymous_is_401_a_curator_session_is_403_and_an_admin_key_alone_is_401(self, admin_client, db_session):
        ref = _create(admin_client, "Probe")["group_ref"]
        key = admin_client.post("/api/v1/auth/api-keys", json={}).json()["key"]
        _register(admin_client, "carol", AppUserRole.curator, db_session)

        for method, url, body in self.ROUTES:
            admin_client.cookies.clear()
            anonymous = self._call(admin_client, method, url, body, ref)
            assert anonymous.status_code == 401, (method, url)

            by_key = self._call(admin_client, method, url, body, ref, headers={"X-API-Key": key})
            assert by_key.status_code == 401, (method, url)

            _login(admin_client, "carol")
            curator = self._call(admin_client, method, url, body, ref)
            assert curator.status_code == 403, (method, url, curator.json())

    def test_a_plain_user_is_403(self, admin_client, db_session):
        ref = _create(admin_client, "Probe")["group_ref"]
        _register(admin_client, "plain", db_session=db_session)
        _login(admin_client, "plain")
        for method, url, body in self.ROUTES:
            assert self._call(admin_client, method, url, body, ref).status_code == 403, (method, url)

    def test_the_user_list_stays_admin_only(self, admin_client, db_session):
        _register(admin_client, "carol", AppUserRole.curator, db_session)
        _login(admin_client, "carol")
        assert admin_client.get("/api/v1/admin/users", params={"no_group": "true"}).status_code == 403
