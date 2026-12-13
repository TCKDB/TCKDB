"""The public account-request form and the maintainer queue that answers it."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.api.config import settings
from app.db.models.account_request import AccountRequest
from app.db.models.app_user import AppUser
from app.db.models.common import AppUserRole
from app.db.models.contributor_group import ContributorGroup, ContributorGroupMembership
from tests.api import _registration_support as _support
from tests.api._registration_support import (
    FORM_URL,
    ORCID,
    OTHER_ORCID,
    PASSWORD,
    QUEUE_URL,
    RECEIVED,
    approve,
    counts,
    first_pending,
    form,
    login,
    make_user,
    submit,
    walk_keys,
)

# The registration fixtures, taken by name so no other API test module can pick them up by accident.
app = _support.app
anon = _support.anon
admin = _support.admin
group_ref = _support.group_ref


def _rows(db_session) -> list[AccountRequest]:
    return list(db_session.scalars(select(AccountRequest).order_by(AccountRequest.id)))


class TestPublicForm:
    def test_valid_request_answers_a_fixed_body_and_creates_nothing_but_the_request(
        self, anon, admin, group_ref, db_session
    ):
        before = counts(db_session)
        resp = submit(anon, group_ref)
        assert resp.status_code == 202
        assert resp.json() == RECEIVED
        assert "set-cookie" not in resp.headers
        after = counts(db_session)
        assert after["requests"] == before["requests"] + 1
        for table in ("users", "invites", "groups", "memberships"):
            assert after[table] == before[table]
        login_resp = anon.post("/api/v1/auth/login", json={"username": "newperson", "password": PASSWORD})
        assert login_resp.status_code == 401

    def test_same_email_in_another_case_counts_a_submission_and_keeps_the_first(self, anon, group_ref, db_session):
        first = submit(anon, group_ref, orcid=ORCID, affiliation="First Uni", message="first words")
        second = submit(
            anon,
            group_ref,
            email="NEW.Person@Example.org",
            full_name="Someone Else",
            requested_username="someoneelse",
            orcid=OTHER_ORCID,
            affiliation="Elsewhere",
            message="overwrite attempt",
        )
        assert first.status_code == second.status_code == 202
        assert first.content == second.content
        (row,) = _rows(db_session)
        assert row.submit_count == 2
        assert row.last_submitted_at is not None
        assert (row.full_name, row.requested_username, row.email) == ("New Person", "newperson", "new.person@example.org")
        assert (row.orcid, row.affiliation, row.message) == (ORCID, "First Uni", "first words")

    def test_same_orcid_with_another_email_is_a_second_row_and_both_are_flagged(self, anon, admin, group_ref, db_session):
        submit(anon, group_ref, orcid=ORCID)
        submit(anon, group_ref, email="other@example.org", requested_username="other", orcid=ORCID)
        assert len(_rows(db_session)) == 2
        items = admin.get(QUEUE_URL).json()["items"]
        assert [i["orcid_matches_other_request"] for i in items] == [True, True]

    def test_an_email_that_has_an_account_gets_the_same_answer_and_a_queue_flag(
        self, anon, admin, group_ref, db_session
    ):
        make_user(db_session, "holder", email="Taken@Example.org")
        resp = submit(anon, group_ref, email="taken@example.org")
        assert resp.status_code == 202
        assert resp.json() == RECEIVED
        item = first_pending(admin)
        assert item["email_matches_existing_account"] is True
        refused = approve(admin, item["request_ref"])
        assert refused.status_code == 409
        assert refused.json()["code"] == "email_taken"

    def test_a_taken_username_gets_the_same_answer(self, anon, admin, group_ref, db_session):
        make_user(db_session, "newperson")
        resp = submit(anon, group_ref)
        assert resp.status_code == 202
        assert resp.json() == RECEIVED
        assert first_pending(admin)["username_matches_existing_account"] is True

    def test_a_filled_honeypot_is_answered_and_stores_nothing(self, anon, group_ref, db_session):
        resp = submit(anon, group_ref, website="http://spam.example")
        assert resp.status_code == 202
        assert resp.json() == RECEIVED
        assert counts(db_session)["requests"] == 0

    def test_closed_form_is_refused(self, anon, group_ref, monkeypatch):
        monkeypatch.setattr(settings, "account_requests_enabled", False)
        resp = submit(anon, group_ref)
        assert resp.status_code == 403
        assert resp.json()["code"] == "account_requests_closed"

    def test_pending_cap_is_refused_with_503(self, anon, group_ref, monkeypatch):
        monkeypatch.setattr(settings, "account_request_max_pending", 1)
        assert submit(anon, group_ref).status_code == 202
        resp = submit(anon, group_ref, email="two@example.org", requested_username="two")
        assert resp.status_code == 503
        assert resp.json()["code"] == "account_request_queue_full"

    def test_a_repeat_of_a_pending_address_is_answered_when_the_queue_is_full(
        self, anon, admin, group_ref, db_session, monkeypatch
    ):
        monkeypatch.setattr(settings, "account_request_max_pending", 1)
        assert submit(anon, group_ref).status_code == 202
        again = submit(anon, group_ref, email="NEW.person@example.org")
        assert again.status_code == 202
        assert again.json() == RECEIVED
        assert first_pending(admin)["submit_count"] == 2
        assert submit(anon, group_ref, email="two@example.org", requested_username="two").status_code == 503

    def test_unknown_group_is_a_404(self, anon):
        resp = submit(anon, "grp_doesnotexist")
        assert resp.status_code == 404
        assert resp.json()["code"] == "group_not_found"

    def test_retired_group_is_a_404(self, anon, admin, group_ref):
        assert admin.post(f"/api/v1/admin/groups/{group_ref}/retire").status_code == 200
        resp = submit(anon, group_ref)
        assert resp.status_code == 404
        assert resp.json()["code"] == "group_not_found"

    def test_a_merged_group_forwards_to_its_target(self, anon, admin, group_ref, db_session):
        target = admin.post("/api/v1/admin/groups", json={"name": "Merged Home"}).json()["group_ref"]
        assert admin.post(f"/api/v1/admin/groups/{group_ref}/merge", json={"into_group_ref": target}).status_code == 200
        assert submit(anon, group_ref).status_code == 202
        (row,) = _rows(db_session)
        assert db_session.get(ContributorGroup, row.requested_group_id).public_ref == target

    def test_a_proposed_group_name_is_stored_instead(self, anon, db_session):
        resp = anon.post(FORM_URL, json=form(proposed_group_name="  Brand New Lab "))
        assert resp.status_code == 202
        (row,) = _rows(db_session)
        assert row.requested_group_id is None
        assert row.proposed_group_name == "Brand New Lab"

    @pytest.mark.parametrize(
        "over",
        [
            {"extra_field": "x"},
            {"requested_username": "ab"},
            {"requested_username": "has space"},
            {"full_name": "x" * 201},
            {"message": "x" * 2001},
            {"affiliation": "x" * 301},
            {"email": "not-an-email"},
            {"orcid": "0000-0002-1825-0098"},
            {"proposed_group_name": "Both"},
        ],
    )
    def test_malformed_bodies_are_422(self, anon, group_ref, over):
        resp = submit(anon, group_ref, **over)
        assert resp.status_code == 422

    def test_neither_group_choice_is_422(self, anon):
        assert anon.post(FORM_URL, json=form()).status_code == 422

    def test_an_orcid_url_longer_than_forty_characters_is_accepted(self, anon, group_ref, db_session):
        url = f"https://www.orcid.org/{ORCID}"
        assert len(url) > 40
        assert submit(anon, group_ref, orcid=url).status_code == 202
        assert _rows(db_session)[0].orcid == ORCID

    @pytest.mark.parametrize(
        "field", ["full_name", "message", "affiliation", "orcid", "requested_username", "proposed_group_name", "email"]
    )
    def test_a_control_character_is_a_422_that_echoes_nothing(self, anon, group_ref, field):
        marker = "marker-7d1e"
        body = form(group_ref, **{field: f"{marker}\x00{marker}"})
        if field == "proposed_group_name":
            body.pop("group_ref")
        resp = anon.post(FORM_URL, json=body)
        assert resp.status_code == 422
        assert marker not in resp.text

    def test_a_message_may_span_lines(self, anon, group_ref, db_session):
        assert submit(anon, group_ref, message="line one\nline two").status_code == 202
        assert _rows(db_session)[0].message == "line one\nline two"

    def test_orcid_is_stored_normalised(self, anon, group_ref, db_session):
        submit(anon, group_ref, orcid="0000000218250097")
        (row,) = _rows(db_session)
        assert row.orcid == ORCID


class TestQueueAndDecisions:
    def _filed(self, anon, group_ref, **over):
        assert submit(anon, group_ref, **over).status_code == 202

    def test_queue_lists_pending_by_default_with_every_field_and_no_ids(self, anon, admin, group_ref):
        self._filed(anon, group_ref, orcid=ORCID, affiliation="Uni", message="hello")
        body = admin.get(QUEUE_URL).json()
        assert body["total"] == 1
        item = body["items"][0]
        assert item["status"] == "pending"
        assert item["email"] == "new.person@example.org"
        assert (item["requested_username"], item["full_name"], item["orcid"]) == ("newperson", "New Person", ORCID)
        assert (item["affiliation"], item["message"]) == ("Uni", "hello")
        assert item["requested_group"]["group_ref"] == group_ref
        assert item["submit_count"] == 1
        assert item["invite_status"] == "none"
        assert item["personal_data_purged"] is False
        assert item["request_ref"].startswith("areq_")
        for flag in (
            "email_matches_existing_account",
            "orcid_matches_existing_account",
            "orcid_matches_other_request",
            "username_matches_existing_account",
        ):
            assert item[flag] is False
        assert not [path for path, key in walk_keys(body) if key == "id" or key.endswith("_id")]

    def test_queue_paginates_and_filters_by_status(self, anon, admin, group_ref):
        for i in range(3):
            self._filed(anon, group_ref, email=f"p{i}@example.org", requested_username=f"per{i}")
        page = admin.get(QUEUE_URL, params={"limit": 2}).json()
        assert (page["total"], len(page["items"])) == (3, 2)
        rest = admin.get(QUEUE_URL, params={"limit": 2, "offset": 2}).json()
        assert len(rest["items"]) == 1
        assert admin.get(QUEUE_URL, params={"status": "declined"}).json()["total"] == 0

    def test_detail_read_and_unknown_ref(self, anon, admin, group_ref):
        self._filed(anon, group_ref)
        ref = first_pending(admin)["request_ref"]
        assert admin.get(f"{QUEUE_URL}/{ref}").json()["request_ref"] == ref
        missing = admin.get(f"{QUEUE_URL}/areq_missing")
        assert missing.status_code == 404
        assert missing.json()["code"] == "account_request_not_found"

    def test_approval_creates_a_passwordless_account_and_nulls_the_request_email(
        self, anon, admin, group_ref, db_session
    ):
        self._filed(anon, group_ref, orcid=ORCID, affiliation="Uni")
        ref = first_pending(admin)["request_ref"]
        resp = approve(admin, ref)
        assert resp.status_code == 201, resp.json()
        body = resp.json()
        assert resp.headers["cache-control"] == "no-store"
        assert body["username"] == "newperson"
        assert [g["group_ref"] for g in body["groups"]] == [group_ref]
        assert body["invite"]["token"].startswith("tckinv_")
        assert len(body["invite"]["token"]) == 50
        user = db_session.scalar(select(AppUser).where(AppUser.username == "newperson"))
        assert user.role is AppUserRole.user
        assert user.password_hash is None
        assert user.is_active is True
        assert (user.full_name, user.email, user.orcid, user.affiliation) == (
            "New Person",
            "new.person@example.org",
            ORCID,
            "Uni",
        )
        row = db_session.scalar(select(AccountRequest))
        db_session.refresh(row)
        assert row.status.value == "approved"
        assert row.email is None
        assert row.created_user_id == user.id
        assert row.group_outcome.value == "requested_existing"
        assert db_session.scalar(
            select(ContributorGroupMembership).where(ContributorGroupMembership.user_id == user.id)
        )
        detail = admin.get(f"{QUEUE_URL}/{ref}").json()
        assert detail["invite_status"] == "live"
        assert detail["created_username"] == "newperson"
        assert detail["decided_by_username"] == "boss"

    def test_username_override(self, anon, admin, group_ref):
        self._filed(anon, group_ref)
        ref = first_pending(admin)["request_ref"]
        assert approve(admin, ref, username="chosen.name").json()["username"] == "chosen.name"

    def test_accept_proposed_creates_the_group(self, anon, admin, db_session):
        assert anon.post(FORM_URL, json=form(proposed_group_name="Fresh Lab")).status_code == 202
        ref = first_pending(admin)["request_ref"]
        resp = approve(admin, ref, group_action="accept_proposed", accepted_name="Fresh Lab Renamed")
        assert resp.status_code == 201, resp.json()
        assert [g["name"] for g in resp.json()["groups"]] == ["Fresh Lab Renamed"]
        assert db_session.scalar(select(AccountRequest)).group_outcome.value == "proposed_accepted"

    def test_merge_proposed_uses_the_target(self, anon, admin, group_ref, db_session):
        assert anon.post(FORM_URL, json=form(proposed_group_name="Dana Laboratory")).status_code == 202
        ref = first_pending(admin)["request_ref"]
        resp = approve(admin, ref, group_action="merge_proposed", group_ref=group_ref)
        assert resp.status_code == 201, resp.json()
        assert [g["group_ref"] for g in resp.json()["groups"]] == [group_ref]
        assert db_session.scalar(select(AccountRequest)).group_outcome.value == "proposed_merged"

    def test_decline_proposed_with_extra_groups(self, anon, admin, group_ref, db_session):
        assert anon.post(FORM_URL, json=form(proposed_group_name="Nope Lab")).status_code == 202
        ref = first_pending(admin)["request_ref"]
        resp = approve(admin, ref, group_action="decline_proposed", extra_group_refs=[group_ref])
        assert resp.status_code == 201, resp.json()
        assert db_session.scalar(select(AccountRequest)).group_outcome.value == "proposed_declined"

    def test_extra_groups_are_added_on_top(self, anon, admin, group_ref):
        other = admin.post("/api/v1/admin/groups", json={"name": "Second"}).json()["group_ref"]
        self._filed(anon, group_ref)
        ref = first_pending(admin)["request_ref"]
        resp = approve(admin, ref, extra_group_refs=[other])
        assert sorted(g["group_ref"] for g in resp.json()["groups"]) == sorted([group_ref, other])

    def test_a_username_clash_refuses_and_leaves_nothing_behind(self, anon, admin, group_ref, db_session):
        self._filed(anon, group_ref)
        make_user(db_session, "newperson")
        ref = first_pending(admin)["request_ref"]
        before = counts(db_session)
        resp = approve(admin, ref)
        assert resp.status_code == 409
        assert resp.json()["code"] == "username_taken"
        assert counts(db_session) == before
        assert first_pending(admin)["status"] == "pending"

    def test_a_group_name_clash_leaves_nothing_behind(self, anon, admin, db_session):
        assert anon.post(FORM_URL, json=form(proposed_group_name="Taken Name")).status_code == 202
        admin.post("/api/v1/admin/groups", json={"name": "taken name"})
        ref = first_pending(admin)["request_ref"]
        before = counts(db_session)
        resp = approve(admin, ref, group_action="accept_proposed")
        assert resp.status_code == 409
        assert resp.json()["code"] == "group_name_taken"
        assert counts(db_session) == before
        assert first_pending(admin)["status"] == "pending"

    def test_a_failure_after_the_new_group_is_made_removes_the_group(self, anon, admin, db_session):
        assert anon.post(FORM_URL, json=form(proposed_group_name="Fresh Lab")).status_code == 202
        ref = first_pending(admin)["request_ref"]
        before = counts(db_session)
        resp = approve(admin, ref, group_action="accept_proposed", extra_group_refs=["grp_missing"])
        assert (resp.status_code, resp.json()["code"]) == (404, "group_not_found")
        assert counts(db_session) == before
        assert first_pending(admin)["status"] == "pending"

    def test_a_failure_after_the_account_is_made_removes_account_and_memberships(
        self, anon, admin, group_ref, db_session, monkeypatch
    ):
        from app.services import account_requests

        self._filed(anon, group_ref)
        ref = first_pending(admin)["request_ref"]
        before = counts(db_session)

        def boom(*args, **kwargs):
            raise account_requests.AccountRequestRefused("account_request_not_pending", 409, "late refusal")

        monkeypatch.setattr(account_requests, "issue_invite", boom)
        resp = approve(admin, ref)
        assert resp.status_code == 409
        assert counts(db_session) == before
        assert first_pending(admin)["status"] == "pending"

    def test_email_clash_in_another_case(self, anon, admin, group_ref, db_session):
        self._filed(anon, group_ref)
        make_user(db_session, "holder", email="NEW.PERSON@example.org")
        resp = approve(admin, first_pending(admin)["request_ref"])
        assert (resp.status_code, resp.json()["code"]) == (409, "email_taken")

    def test_orcid_clash(self, anon, admin, group_ref, db_session):
        self._filed(anon, group_ref, orcid=ORCID)
        make_user(db_session, "holder", orcid=ORCID)
        item = first_pending(admin)
        assert item["orcid_matches_existing_account"] is True
        resp = approve(admin, item["request_ref"])
        assert (resp.status_code, resp.json()["code"]) == (409, "orcid_taken")

    def test_a_proposal_action_on_a_request_that_named_a_group_is_422(self, anon, admin, group_ref):
        self._filed(anon, group_ref)
        ref = first_pending(admin)["request_ref"]
        resp = approve(admin, ref, group_action="accept_proposed")
        assert (resp.status_code, resp.json()["code"]) == (422, "account_request_group_action_invalid")

    def test_ending_with_no_group_is_422(self, anon, admin, db_session):
        assert anon.post(FORM_URL, json=form(proposed_group_name="Nope")).status_code == 202
        ref = first_pending(admin)["request_ref"]
        before = counts(db_session)
        resp = approve(admin, ref, group_action="decline_proposed")
        assert (resp.status_code, resp.json()["code"]) == (422, "account_request_group_required")
        assert counts(db_session) == before

    def test_an_inactive_requested_group_is_refused(self, anon, admin, group_ref):
        self._filed(anon, group_ref)
        ref = first_pending(admin)["request_ref"]
        admin.post(f"/api/v1/admin/groups/{group_ref}/retire")
        resp = approve(admin, ref)
        assert (resp.status_code, resp.json()["code"]) == (409, "group_not_active")

    def test_a_decided_request_is_not_decided_again(self, anon, admin, group_ref):
        self._filed(anon, group_ref)
        ref = first_pending(admin)["request_ref"]
        assert approve(admin, ref).status_code == 201
        again = approve(admin, ref)
        assert (again.status_code, again.json()["code"]) == (409, "account_request_not_pending")
        decline = admin.post(f"{QUEUE_URL}/{ref}/decline", json={})
        assert (decline.status_code, decline.json()["code"]) == (409, "account_request_not_pending")

    def test_decline_records_the_note_and_the_decider(self, anon, admin, group_ref):
        self._filed(anon, group_ref)
        ref = first_pending(admin)["request_ref"]
        resp = admin.post(f"{QUEUE_URL}/{ref}/decline", json={"note": "not a chemist"})
        assert resp.status_code == 200
        assert resp.json() == {"request_ref": ref, "status": "declined"}
        detail = admin.get(f"{QUEUE_URL}/{ref}").json()
        assert (detail["decision_note"], detail["decided_by_username"]) == ("not a chemist", "boss")

    def test_a_resubmission_after_a_decline_is_a_new_row_that_shows_the_earlier_one(self, anon, admin, group_ref):
        self._filed(anon, group_ref)
        first = first_pending(admin)["request_ref"]
        admin.post(f"{QUEUE_URL}/{first}/decline", json={})
        self._filed(anon, group_ref)
        item = first_pending(admin)
        assert item["request_ref"] != first
        assert [p["request_ref"] for p in item["prior_requests"]] == [first]
        assert item["prior_requests"][0]["status"] == "declined"

    def test_unknown_request_on_decide_is_404(self, admin):
        assert approve(admin, "areq_missing").status_code == 404
        assert admin.post(f"{QUEUE_URL}/areq_missing/decline", json={}).status_code == 404


_ADMIN_ROUTES = [
    ("GET", QUEUE_URL, None),
    ("GET", f"{QUEUE_URL}/areq_x", None),
    ("POST", f"{QUEUE_URL}/areq_x/approve", {"group_action": "use_requested"}),
    ("POST", f"{QUEUE_URL}/areq_x/decline", {}),
    ("POST", "/api/v1/admin/accounts/someone/invite", None),
    ("DELETE", "/api/v1/admin/accounts/someone/invite", None),
]


class TestRoles:
    @pytest.mark.parametrize("method,url,body", _ADMIN_ROUTES)
    def test_anonymous_is_401(self, anon, method, url, body):
        assert anon.request(method, url, json=body).status_code == 401

    @pytest.mark.parametrize("method,url,body", _ADMIN_ROUTES)
    def test_an_admin_api_key_alone_is_401(self, anon, admin, method, url, body):
        key = admin.post("/api/v1/auth/api-keys", json={}).json()["key"]
        anon.cookies.clear()
        resp = anon.request(method, url, json=body, headers={"X-API-Key": key})
        assert resp.status_code == 401

    @pytest.mark.parametrize("role", [AppUserRole.curator, AppUserRole.user])
    @pytest.mark.parametrize("method,url,body", _ADMIN_ROUTES)
    def test_other_roles_are_403(self, anon, db_session, role, method, url, body):
        make_user(db_session, "someone-else", role)
        login(anon, "someone-else")
        assert anon.request(method, url, json=body).status_code == 403
