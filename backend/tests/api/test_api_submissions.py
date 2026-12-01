"""End-to-end API tests for ``/api/v1/submissions/*``.

Exercises the full moderated lifecycle exposed by the new submissions
router:

* listing (mine, for-review)
* read-one + audit-events + record-links visibility
* approve / reject permission and state transitions
* supersede asserting an existing replacement link

Also pins the contract that ``/uploads/*`` direct ingestion does NOT
populate any submission table — the moderated lifecycle stays scoped to
``/bundles/*`` and ``/submissions/*``.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from sqlalchemy import func, select

from app.db.models.calculation import Calculation
from app.db.models.common import (
    CalculationType,
    SubmissionActorKind,
    SubmissionAuditEventKind,
    SubmissionKind,
    SubmissionRecordType,
    SubmissionStatus,
)
from app.db.models.kinetics import Kinetics
from app.db.models.submission import (
    Submission,
    SubmissionAuditEvent,
    SubmissionRecordLink,
)
from app.db.models.thermo import Thermo
from app.services.machine_review import (
    MachineReviewCategory,
    MachineReviewSeverity,
    MachineReviewStatus,
)
from app.services.machine_review.providers.fake import FakeMachineReviewProvider
from app.services.machine_review.run import run_machine_review_for_submission
from app.services.machine_review.schemas import (
    MACHINE_REVIEW_FORMAT,
    MachineReviewProviderFinding,
    MachineReviewProviderResult,
)
from app.services.submission import (
    append_audit_event,
    create_submission,
    link_record,
    record_machine_review_audit_event,
)
from tests.services.scientific_read._factories import (
    make_calculation,
    make_species,
    make_species_entry,
    next_inchi_key,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
EXAMPLES_DIR = REPO_ROOT / "examples" / "bundles"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _seed_submission(
    db_session,
    *,
    created_by: int,
    kind: SubmissionKind = SubmissionKind.thermo,
    title: str = "test submission",
    supersedes_submission_id: int | None = None,
) -> Submission:
    sub = create_submission(
        db_session,
        created_by=created_by,
        submission_kind=kind,
        title=title,
        supersedes_submission_id=supersedes_submission_id,
    )
    db_session.flush()
    return sub


def _load_bundle(filename: str) -> dict:
    return json.loads((EXAMPLES_DIR / filename).read_text())


def _scientific_record_counts(db_session) -> dict[str, int]:
    return {
        "calculation": db_session.scalar(select(func.count()).select_from(Calculation))
        or 0,
        "kinetics": db_session.scalar(select(func.count()).select_from(Kinetics)) or 0,
        "thermo": db_session.scalar(select(func.count()).select_from(Thermo)) or 0,
    }


# ---------------------------------------------------------------------------
# GET /submissions/mine
# ---------------------------------------------------------------------------


class TestListMine:
    def test_returns_empty_when_user_has_none(self, client):
        resp = client.get("/api/v1/submissions/mine")
        assert resp.status_code == 200
        assert resp.json() == []

    def test_returns_only_my_submissions(
        self, client, db_session, _api_test_user, _api_other_user
    ):
        mine_a = _seed_submission(db_session, created_by=_api_test_user, title="a")
        mine_b = _seed_submission(db_session, created_by=_api_test_user, title="b")
        _seed_submission(db_session, created_by=_api_other_user, title="other")

        resp = client.get("/api/v1/submissions/mine")
        assert resp.status_code == 200
        ids = [r["id"] for r in resp.json()]
        assert set(ids) == {mine_a.id, mine_b.id}

    def test_status_filter(self, client, db_session, _api_test_user):
        sub = _seed_submission(db_session, created_by=_api_test_user)

        resp = client.get(
            "/api/v1/submissions/mine",
            params={"statuses": [SubmissionStatus.approved.value]},
        )
        assert resp.status_code == 200
        assert resp.json() == []

        resp = client.get(
            "/api/v1/submissions/mine",
            params={"statuses": [SubmissionStatus.pending.value]},
        )
        assert resp.status_code == 200
        assert [r["id"] for r in resp.json()] == [sub.id]

    def test_offset_limit_pagination(self, client, db_session, _api_test_user):
        first = _seed_submission(db_session, created_by=_api_test_user, title="first")
        second = _seed_submission(db_session, created_by=_api_test_user, title="second")
        newest = _seed_submission(db_session, created_by=_api_test_user, title="newest")

        page = client.get("/api/v1/submissions/mine", params={"offset": 1, "limit": 1})
        assert page.status_code == 200
        assert [row["id"] for row in page.json()] == [second.id]
        assert first.id != newest.id


# ---------------------------------------------------------------------------
# GET /submissions/for-review
# ---------------------------------------------------------------------------


class TestListForReview:
    def test_user_role_gets_403(self, client, db_session, _api_test_user):
        _seed_submission(db_session, created_by=_api_test_user)
        resp = client.get("/api/v1/submissions/for-review")
        assert resp.status_code == 403

    def test_curator_sees_pending(
        self, client, db_session, _api_test_user, _api_curator_user, login_as
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        login_as(_api_curator_user)

        resp = client.get("/api/v1/submissions/for-review")
        assert resp.status_code == 200
        ids = [r["id"] for r in resp.json()]
        assert sub.id in ids

    def test_curator_paginates_oldest_first(
        self, client, db_session, _api_test_user, _api_curator_user, login_as
    ):
        oldest = _seed_submission(db_session, created_by=_api_test_user, title="oldest")
        _seed_submission(db_session, created_by=_api_test_user, title="middle")
        login_as(_api_curator_user)
        page = client.get("/api/v1/submissions/for-review", params={"limit": 1})
        assert page.status_code == 200
        assert page.json()[0]["id"] == oldest.id


# ---------------------------------------------------------------------------
# GET /submissions/{id}
# ---------------------------------------------------------------------------


class TestReadById:
    def test_creator_can_read_own(self, client, db_session, _api_test_user):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        resp = client.get(f"/api/v1/submissions/{sub.id}")
        assert resp.status_code == 200
        assert resp.json()["id"] == sub.id

    def test_other_user_gets_403(
        self, client, db_session, _api_other_user, login_as
    ):
        sub = _seed_submission(db_session, created_by=_api_other_user)
        # Default client identity is _api_test_user (different from the creator).
        resp = client.get(f"/api/v1/submissions/{sub.id}")
        assert resp.status_code == 403

    def test_curator_can_read_any(
        self, client, db_session, _api_test_user, _api_curator_user, login_as
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        login_as(_api_curator_user)
        resp = client.get(f"/api/v1/submissions/{sub.id}")
        assert resp.status_code == 200

    def test_admin_can_read_any(
        self, client, db_session, _api_test_user, _api_admin_user, login_as
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        login_as(_api_admin_user)
        resp = client.get(f"/api/v1/submissions/{sub.id}")
        assert resp.status_code == 200

    def test_unknown_id_returns_404(self, client):
        resp = client.get("/api/v1/submissions/999999")
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# POST /submissions/{id}/approve
# ---------------------------------------------------------------------------


class TestApprove:
    def test_user_role_gets_403(self, client, db_session, _api_test_user):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        resp = client.post(f"/api/v1/submissions/{sub.id}/approve")
        assert resp.status_code == 403

    def test_curator_can_approve(
        self, client, db_session, _api_test_user, _api_curator_user, login_as
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        login_as(_api_curator_user)

        resp = client.post(
            f"/api/v1/submissions/{sub.id}/approve",
            json={"summary": "looks good"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == SubmissionStatus.approved.value
        assert resp.json()["approved_by"] == _api_curator_user

        # Audit event appended
        events = client.get(f"/api/v1/submissions/{sub.id}/audit-events").json()
        kinds = [e["event_kind"] for e in events]
        assert SubmissionAuditEventKind.curator_approved.value in kinds

    def test_curator_who_is_creator_gets_a_coded_403(
        self, client, db_session, _api_curator_user, login_as
    ):
        sub = _seed_submission(db_session, created_by=_api_curator_user)
        login_as(_api_curator_user)

        resp = client.post(f"/api/v1/submissions/{sub.id}/approve")
        assert resp.status_code == 403
        assert resp.json()["code"] == "submission_self_approval"

    def test_double_approve_rejected(
        self, client, db_session, _api_test_user, _api_curator_user, login_as
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        login_as(_api_curator_user)

        first = client.post(f"/api/v1/submissions/{sub.id}/approve")
        assert first.status_code == 200
        second = client.post(f"/api/v1/submissions/{sub.id}/approve")
        assert second.status_code == 400


# ---------------------------------------------------------------------------
# POST /submissions/{id}/reject
# ---------------------------------------------------------------------------


class TestReject:
    def test_user_role_gets_403(self, client, db_session, _api_test_user):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        resp = client.post(
            f"/api/v1/submissions/{sub.id}/reject", json={"reason": "no"}
        )
        assert resp.status_code == 403

    def test_curator_can_reject_with_reason(
        self, client, db_session, _api_test_user, _api_curator_user, login_as
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        login_as(_api_curator_user)

        resp = client.post(
            f"/api/v1/submissions/{sub.id}/reject",
            json={"reason": "missing freq"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == SubmissionStatus.rejected.value
        assert body["rejection_reason"] == "missing freq"
        assert body["rejected_by"] == _api_curator_user

        events = client.get(f"/api/v1/submissions/{sub.id}/audit-events").json()
        kinds = [e["event_kind"] for e in events]
        assert SubmissionAuditEventKind.curator_rejected.value in kinds

    def test_missing_reason_returns_422(
        self, client, db_session, _api_test_user, _api_curator_user, login_as
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        login_as(_api_curator_user)

        resp = client.post(f"/api/v1/submissions/{sub.id}/reject", json={})
        assert resp.status_code == 422

        resp_empty = client.post(
            f"/api/v1/submissions/{sub.id}/reject", json={"reason": ""}
        )
        assert resp_empty.status_code == 422

    def test_curator_who_is_creator_gets_400(
        self, client, db_session, _api_curator_user, login_as
    ):
        sub = _seed_submission(db_session, created_by=_api_curator_user)
        login_as(_api_curator_user)

        resp = client.post(
            f"/api/v1/submissions/{sub.id}/reject", json={"reason": "self"}
        )
        assert resp.status_code == 400


# ---------------------------------------------------------------------------
# POST /submissions/{submission_ref}/supersede
# ---------------------------------------------------------------------------


class TestSupersede:
    """Supersede names both submissions by public ref, never by row id.

    It is the one write on this router open to any authenticated caller,
    which makes it a producer surface, and producer surfaces do not take
    database ids -- in the body or in the path.
    """

    def test_supersede_by_public_ref_marks_old_and_appends_audit(
        self, client, db_session, _api_test_user
    ):
        old = _seed_submission(db_session, created_by=_api_test_user, title="old")
        new = _seed_submission(
            db_session,
            created_by=_api_test_user,
            title="new",
            supersedes_submission_id=old.id,
        )
        assert old.public_ref.startswith("sub_")

        resp = client.post(
            f"/api/v1/submissions/{old.public_ref}/supersede",
            json={"new_submission_ref": new.public_ref},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["status"] == SubmissionStatus.superseded.value
        # The response names the submission by the same handle the request
        # used, so a producer can chain without ever holding a row id.
        assert body["public_ref"] == old.public_ref

        events = client.get(f"/api/v1/submissions/{old.id}/audit-events").json()
        kinds = [e["event_kind"] for e in events]
        assert SubmissionAuditEventKind.submission_superseded.value in kinds

    @staticmethod
    def _pair(db_session, user_id):
        old = _seed_submission(db_session, created_by=user_id, title="old")
        new = _seed_submission(
            db_session,
            created_by=user_id,
            title="new",
            supersedes_submission_id=old.id,
        )
        return old, new

    @staticmethod
    def _refused_at(resp) -> set[tuple]:
        """The request locations a 422 blames, and nothing else."""
        assert resp.status_code == 422, resp.text
        return {tuple(err["loc"]) for err in resp.json()["detail"]}

    def _control_succeeds(self, client, db_session, old, new) -> None:
        """The same pair, named properly, supersedes.

        Each refusal test ends here, so a 422 caused by something *other*
        than the row id under test -- the other half of the request being
        wrong -- cannot pass for the refusal.
        """
        db_session.refresh(old)
        assert old.status is not SubmissionStatus.superseded
        resp = client.post(
            f"/api/v1/submissions/{old.public_ref}/supersede",
            json={"new_submission_ref": new.public_ref},
        )
        assert resp.status_code == 200, resp.text

    def test_integer_new_submission_id_is_refused(
        self, client, db_session, _api_test_user
    ):
        """The old body shape is gone, not quietly accepted alongside."""
        old, new = self._pair(db_session, _api_test_user)

        resp = client.post(
            f"/api/v1/submissions/{old.public_ref}/supersede",
            json={"new_submission_id": new.id},
        )
        assert self._refused_at(resp) == {
            ("body", "new_submission_ref"),
            ("body", "new_submission_id"),
        }
        self._control_succeeds(client, db_session, old, new)

    def test_row_id_as_new_submission_ref_is_refused(
        self, client, db_session, _api_test_user
    ):
        """A row id smuggled into the ref field fails the ref pattern."""
        old, new = self._pair(db_session, _api_test_user)

        for smuggled in (new.id, str(new.id)):
            resp = client.post(
                f"/api/v1/submissions/{old.public_ref}/supersede",
                json={"new_submission_ref": smuggled},
            )
            assert self._refused_at(resp) == {("body", "new_submission_ref")}
        self._control_succeeds(client, db_session, old, new)

    def test_row_id_in_path_is_refused(
        self, client, db_session, _api_test_user
    ):
        old, new = self._pair(db_session, _api_test_user)

        resp = client.post(
            f"/api/v1/submissions/{old.id}/supersede",
            json={"new_submission_ref": new.public_ref},
        )
        assert self._refused_at(resp) == {("path", "submission_ref")}
        self._control_succeeds(client, db_session, old, new)

    def test_unknown_ref_returns_404_without_row_ids(
        self, client, db_session, _api_test_user
    ):
        old = _seed_submission(db_session, created_by=_api_test_user, title="old")
        missing = "sub_" + "0" * 26

        resp = client.post(
            f"/api/v1/submissions/{old.public_ref}/supersede",
            json={"new_submission_ref": missing},
        )
        assert resp.status_code == 404, resp.text
        body = resp.json()
        assert missing in json.dumps(body)
        leaked = [
            key for key in (body.get("context") or {})
            if key == "id" or key.endswith("_id")
        ]
        assert leaked == []

    def test_self_supersede_returns_400(
        self, client, db_session, _api_test_user
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        resp = client.post(
            f"/api/v1/submissions/{sub.public_ref}/supersede",
            json={"new_submission_ref": sub.public_ref},
        )
        assert resp.status_code == 400

    def test_new_without_supersedes_link_returns_400(
        self, client, db_session, _api_test_user
    ):
        old = _seed_submission(db_session, created_by=_api_test_user, title="old")
        new = _seed_submission(
            db_session, created_by=_api_test_user, title="new"
        )  # no supersedes_submission_id

        resp = client.post(
            f"/api/v1/submissions/{old.public_ref}/supersede",
            json={"new_submission_ref": new.public_ref},
        )
        assert resp.status_code == 400


class TestSupersedeOwnership:
    """Superseding needs the caller to own both submissions, or to curate.

    The same rule as every read on this router (``_can_view``): the
    submission's creator, or a curator/admin. Supersede touches two
    submissions, so it is applied to each of them. The back-link from the
    newer submission to the older one is set directly here, as no HTTP
    route sets it today.
    """

    _NOT_OWNER = "submission_supersede_not_owner"

    @staticmethod
    def _pair(db_session, *, old_owner: int, new_owner: int):
        old = _seed_submission(db_session, created_by=old_owner, title="old")
        new = _seed_submission(
            db_session,
            created_by=new_owner,
            title="new",
            supersedes_submission_id=old.id,
        )
        return old, new

    @staticmethod
    def _post(client, old, new):
        return client.post(
            f"/api/v1/submissions/{old.public_ref}/supersede",
            json={"new_submission_ref": new.public_ref},
        )

    def _assert_refused_and_untouched(self, db_session, resp, old, new) -> None:
        assert resp.status_code == 403, resp.text
        body = resp.json()
        assert body["code"] == self._NOT_OWNER
        # No database ids in the refusal: neither row id appears anywhere.
        rendered = json.dumps(body)
        for row_id in (old.id, new.id):
            assert f"_id={row_id}" not in rendered
            assert f'"id": {row_id}' not in rendered
        leaked = [
            key for key in (body.get("context") or {})
            if key == "id" or key.endswith("_id")
        ]
        assert leaked == []
        db_session.refresh(old)
        assert old.status is not SubmissionStatus.superseded
        events = db_session.scalars(
            select(SubmissionAuditEvent).where(
                SubmissionAuditEvent.event_kind.in_(
                    [
                        SubmissionAuditEventKind.submission_superseded,
                        SubmissionAuditEventKind.correction_uploaded,
                    ]
                ),
                SubmissionAuditEvent.submission_id.in_([old.id, new.id]),
            )
        ).all()
        assert events == []

    def test_non_owner_is_refused(
        self, client, db_session, _api_test_user, _api_other_user, login_as
    ):
        old, new = self._pair(
            db_session, old_owner=_api_test_user, new_owner=_api_test_user
        )
        login_as(_api_other_user)

        resp = self._post(client, old, new)
        self._assert_refused_and_untouched(db_session, resp, old, new)

        # Control: the same pair, by its owner, supersedes -- so the 403
        # above is about who asked, not about the pair.
        login_as(_api_test_user)
        assert self._post(client, old, new).status_code == 200

    def test_owner_succeeds(self, client, db_session, _api_test_user):
        old, new = self._pair(
            db_session, old_owner=_api_test_user, new_owner=_api_test_user
        )
        resp = self._post(client, old, new)
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == SubmissionStatus.superseded.value

    def test_curator_and_admin_may_supersede_anothers_pair(
        self,
        client,
        db_session,
        _api_test_user,
        _api_curator_user,
        _api_admin_user,
        login_as,
    ):
        for curating_user in (_api_curator_user, _api_admin_user):
            old, new = self._pair(
                db_session, old_owner=_api_test_user, new_owner=_api_test_user
            )
            login_as(curating_user)
            resp = self._post(client, old, new)
            assert resp.status_code == 200, resp.text
            assert resp.json()["status"] == SubmissionStatus.superseded.value

    def test_owning_only_the_old_submission_is_refused(
        self, client, db_session, _api_test_user, _api_other_user, login_as
    ):
        old, new = self._pair(
            db_session, old_owner=_api_other_user, new_owner=_api_test_user
        )
        login_as(_api_other_user)
        resp = self._post(client, old, new)
        self._assert_refused_and_untouched(db_session, resp, old, new)

    def test_owning_only_the_new_submission_is_refused(
        self, client, db_session, _api_test_user, _api_other_user, login_as
    ):
        old, new = self._pair(
            db_session, old_owner=_api_test_user, new_owner=_api_other_user
        )
        login_as(_api_other_user)
        resp = self._post(client, old, new)
        self._assert_refused_and_untouched(db_session, resp, old, new)

    def test_already_superseded_pair_is_still_refused_to_a_non_owner(
        self, client, db_session, _api_test_user, _api_other_user, login_as
    ):
        """The idempotent return is not a way round the check."""
        old, new = self._pair(
            db_session, old_owner=_api_test_user, new_owner=_api_test_user
        )
        assert self._post(client, old, new).status_code == 200
        login_as(_api_other_user)
        resp = self._post(client, old, new)
        assert resp.status_code == 403, resp.text
        assert resp.json()["code"] == self._NOT_OWNER

    def test_unknown_ref_is_still_404_for_a_non_owner(
        self, client, db_session, _api_test_user, _api_other_user, login_as
    ):
        old = _seed_submission(db_session, created_by=_api_test_user, title="old")
        missing = "sub_" + "0" * 26
        login_as(_api_other_user)

        for path_ref, body_ref in (
            (old.public_ref, missing),
            (missing, old.public_ref),
        ):
            resp = client.post(
                f"/api/v1/submissions/{path_ref}/supersede",
                json={"new_submission_ref": body_ref},
            )
            assert resp.status_code == 404, resp.text
            assert missing in json.dumps(resp.json())


# ---------------------------------------------------------------------------
# Audit events / record links visibility
# ---------------------------------------------------------------------------


class TestAuditEventsVisibility:
    def test_creator_sees_own_audit(self, client, db_session, _api_test_user):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        resp = client.get(f"/api/v1/submissions/{sub.id}/audit-events")
        assert resp.status_code == 200
        # submission_created event from create_submission
        kinds = [e["event_kind"] for e in resp.json()]
        assert SubmissionAuditEventKind.submission_created.value in kinds

    def test_audit_events_offset_limit(self, client, db_session, _api_test_user):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        first = append_audit_event(
            db_session,
            submission=sub,
            actor_user_id=_api_test_user,
            actor_kind=SubmissionActorKind.user,
            event_kind=SubmissionAuditEventKind.status_changed,
            summary="first paged event",
        )
        append_audit_event(
            db_session,
            submission=sub,
            actor_user_id=_api_test_user,
            actor_kind=SubmissionActorKind.user,
            event_kind=SubmissionAuditEventKind.status_changed,
            summary="second paged event",
        )

        response = client.get(
            f"/api/v1/submissions/{sub.id}/audit-events",
            params={"offset": 1, "limit": 1},
        )
        assert response.status_code == 200
        assert response.json()[0]["id"] == first.id

    def test_record_links_offset_limit(self, client, db_session, _api_test_user):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        first = link_record(
            db_session,
            submission=sub,
            record_type=SubmissionRecordType.calculation,
            record_id=101,
            role="first",
        )
        link_record(
            db_session,
            submission=sub,
            record_type=SubmissionRecordType.calculation,
            record_id=102,
            role="second",
        )

        response = client.get(
            f"/api/v1/submissions/{sub.id}/record-links",
            params={"offset": 1, "limit": 1},
        )
        assert response.status_code == 200
        assert response.json()[0]["id"] == first.id + 1

    def test_other_user_gets_403(
        self, client, db_session, _api_other_user
    ):
        sub = _seed_submission(db_session, created_by=_api_other_user)
        resp = client.get(f"/api/v1/submissions/{sub.id}/audit-events")
        assert resp.status_code == 403

    def test_machine_review_audit_event_round_trips_for_creator(
        self, client, db_session, _api_test_user, _api_other_user
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        link_record(
            db_session,
            submission=sub,
            record_type=SubmissionRecordType.calculation,
            record_id=321,
            role="primary",
        )
        baseline_status = sub.status
        baseline_counts = _scientific_record_counts(db_session)

        run_machine_review_for_submission(
            db_session,
            sub.id,
            provider=FakeMachineReviewProvider(),
        )
        db_session.refresh(sub)

        assert sub.status is baseline_status
        assert _scientific_record_counts(db_session) == baseline_counts

        resp = client.get(f"/api/v1/submissions/{sub.id}/audit-events")
        assert resp.status_code == 200
        events = resp.json()

        created = next(
            e
            for e in events
            if e["event_kind"] == SubmissionAuditEventKind.submission_created.value
        )
        assert created["actor_kind"] == "user"
        assert created["details_json"] is None

        precheck = next(
            e
            for e in events
            if e["event_kind"] == SubmissionAuditEventKind.llm_precheck_recorded.value
        )
        assert precheck["actor_kind"] == SubmissionActorKind.llm.value
        assert precheck["summary"] == "Fake machine review inspected 1 linked record(s)."
        assert precheck["from_status"] is None
        assert precheck["to_status"] is None
        assert precheck["details_json"] == {
            "format": MACHINE_REVIEW_FORMAT.model_dump(),
            "status": "machine_screened_pass",
            "curator_priority": None,
            "summary": "Fake machine review inspected 1 linked record(s).",
            "findings": [],
            "retrieval_sources": [],
            "model": "fake_test/machine-review",
            "provider": "FakeMachineReviewProvider",
        }

        other_sub = _seed_submission(db_session, created_by=_api_other_user)
        run_machine_review_for_submission(
            db_session,
            other_sub.id,
            provider=FakeMachineReviewProvider(),
        )
        resp = client.get(f"/api/v1/submissions/{other_sub.id}/audit-events")
        assert resp.status_code == 403

    def test_machine_review_audit_details_include_structured_findings(
        self, client, db_session, _api_test_user
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        result = MachineReviewProviderResult(
            format=MACHINE_REVIEW_FORMAT,
            status=MachineReviewStatus.machine_screened_warning,
            summary="Configured warning",
            findings=(
                MachineReviewProviderFinding(
                    severity=MachineReviewSeverity.warning,
                    category=MachineReviewCategory.provenance,
                    record_type="calculation",
                    record_ref="42",
                    message="Missing source artifact summary.",
                    evidence_keys=("missing_checks.source_artifact_present",),
                ),
            ),
            model="fake/test",
        )

        record_machine_review_audit_event(
            db_session,
            submission=sub,
            result=result,
            provider="fake_test",
        )

        resp = client.get(f"/api/v1/submissions/{sub.id}/audit-events")
        assert resp.status_code == 200
        precheck = next(
            e
            for e in resp.json()
            if e["event_kind"] == SubmissionAuditEventKind.llm_precheck_recorded.value
        )
        assert precheck["actor_kind"] == "llm"
        assert precheck["details_json"] == {
            "format": MACHINE_REVIEW_FORMAT.model_dump(),
            "status": "machine_screened_warning",
            "curator_priority": None,
            "summary": "Configured warning",
            "findings": [
                {
                    "severity": "warning",
                    "category": "provenance",
                    "record_type": "calculation",
                    "record_ref": "42",
                    "message": "Missing source artifact summary.",
                    "evidence_keys": ["missing_checks.source_artifact_present"],
                    "recommended_action": None,
                }
            ],
            "retrieval_sources": [],
            "model": "fake/test",
            "provider": "fake_test",
        }


class TestAIReviewSummary:
    def test_latest_card_chooses_newest_llm_precheck_event(
        self, client, db_session, _api_test_user
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        older = MachineReviewProviderResult(
            format=MACHINE_REVIEW_FORMAT,
            status=MachineReviewStatus.machine_screened_warning,
            summary="Older warning",
            model="fake/old",
        )
        newer = MachineReviewProviderResult(
            format=MACHINE_REVIEW_FORMAT,
            status=MachineReviewStatus.machine_screened_needs_attention,
            summary="Newer needs attention",
            model="fake/new",
        )
        old_event = record_machine_review_audit_event(
            db_session, submission=sub, result=older
        )
        new_event = record_machine_review_audit_event(
            db_session, submission=sub, result=newer
        )
        old_event.created_at = datetime(2026, 1, 1, 12, 0, 0)
        new_event.created_at = datetime(2026, 1, 2, 12, 0, 0)
        db_session.flush()

        resp = client.get(f"/api/v1/submissions/{sub.id}/ai-review-summary")

        assert resp.status_code == 200
        assert resp.json() == {
            "label": "machine_screened_needs_attention",
            "summary": "Newer needs attention",
            "model": "fake/new",
            "retrieval_source_count": 0,
            "created_at": "2026-01-02T12:00:00",
            "finding_counts": {"info": 0, "warning": 0, "critical": 0},
        }

    def test_latest_card_uses_primary_key_tie_breaker(
        self, client, db_session, _api_test_user
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        first = record_machine_review_audit_event(
            db_session,
            submission=sub,
            result=MachineReviewProviderResult(
                format=MACHINE_REVIEW_FORMAT,
                status=MachineReviewStatus.machine_screened_warning,
                summary="Lower id",
                model="fake/low",
            ),
        )
        second = record_machine_review_audit_event(
            db_session,
            submission=sub,
            result=MachineReviewProviderResult(
                format=MACHINE_REVIEW_FORMAT,
                status=MachineReviewStatus.machine_screened_warning,
                summary="Higher id",
                model="fake/high",
            ),
        )
        same_created_at = datetime(2026, 1, 3, 12, 0, 0)
        first.created_at = same_created_at
        second.created_at = same_created_at
        db_session.flush()

        resp = client.get(f"/api/v1/submissions/{sub.id}/ai-review-summary")

        assert resp.status_code == 200
        assert second.id > first.id
        assert resp.json()["summary"] == "Higher id"
        assert resp.json()["model"] == "fake/high"

    def test_finding_counts_are_deterministic(
        self, client, db_session, _api_test_user
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        record_machine_review_audit_event(
            db_session,
            submission=sub,
            result=MachineReviewProviderResult(
                format=MACHINE_REVIEW_FORMAT,
                status=MachineReviewStatus.machine_screened_warning,
                summary="Mixed severities",
                findings=(
                    MachineReviewProviderFinding(
                        severity=MachineReviewSeverity.warning,
                        category=MachineReviewCategory.provenance,
                        message="Missing source evidence.",
                    ),
                    MachineReviewProviderFinding(
                        severity=MachineReviewSeverity.info,
                        category=MachineReviewCategory.consistency,
                        message="Review note.",
                    ),
                    MachineReviewProviderFinding(
                        severity=MachineReviewSeverity.warning,
                        category=MachineReviewCategory.units,
                        message="Check units.",
                    ),
                    MachineReviewProviderFinding(
                        severity=MachineReviewSeverity.critical,
                        category=MachineReviewCategory.geometry,
                        message="Invalid geometry.",
                    ),
                ),
                model="fake/test",
            ),
        )

        resp = client.get(f"/api/v1/submissions/{sub.id}/ai-review-summary")

        assert resp.status_code == 200
        assert resp.json()["finding_counts"] == {
            "info": 1,
            "warning": 2,
            "critical": 1,
        }

    def test_the_card_reads_the_status_the_current_event_writes(
        self, client, db_session, _api_test_user
    ):
        """Kills: the card reading a ``label`` key that no current event carries (it was always null).

        The recorded event carries the reviewer's verdict as ``status``. An event that has only the retired ``label``
        key yields no label: nothing is translated from the retired vocabulary."""
        sub = _seed_submission(db_session, created_by=_api_test_user)
        record_machine_review_audit_event(
            db_session,
            submission=sub,
            result=MachineReviewProviderResult(
                format=MACHINE_REVIEW_FORMAT,
                status=MachineReviewStatus.machine_screened_needs_attention,
                summary="Current event",
                model="fake/test",
            ),
        )
        resp = client.get(f"/api/v1/submissions/{sub.id}/ai-review-summary")
        assert resp.status_code == 200
        assert resp.json()["label"] == "machine_screened_needs_attention"

        retired = _seed_submission(db_session, created_by=_api_test_user)
        append_audit_event(
            db_session,
            submission=retired,
            event_kind=SubmissionAuditEventKind.llm_precheck_recorded,
            actor_kind=SubmissionActorKind.llm,
            summary="Retired shape",
            details_json={"label": "warning", "findings": [], "model": "fake/test"},
        )
        resp = client.get(f"/api/v1/submissions/{retired.id}/ai-review-summary")
        assert resp.status_code == 200
        assert resp.json()["label"] is None

    def test_the_card_counts_retrieval_sources_and_has_no_rag_flag(
        self, client, db_session, _api_test_user
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        record_machine_review_audit_event(
            db_session,
            submission=sub,
            result=MachineReviewProviderResult(
                format=MACHINE_REVIEW_FORMAT,
                status=MachineReviewStatus.machine_screened_pass,
                summary="Cites guidance",
                retrieval_sources=("guidance.a", "guidance.b"),
                model="fake/test",
            ),
        )
        empty = _seed_submission(db_session, created_by=_api_test_user)
        record_machine_review_audit_event(
            db_session,
            submission=empty,
            result=MachineReviewProviderResult(
                format=MACHINE_REVIEW_FORMAT,
                status=MachineReviewStatus.machine_screened_pass,
                summary="Cites nothing",
                model="fake/test",
            ),
        )

        body = client.get(f"/api/v1/submissions/{sub.id}/ai-review-summary").json()
        assert "used_rag" not in body
        assert body["retrieval_source_count"] == 2
        assert client.get(f"/api/v1/submissions/{empty.id}/ai-review-summary").json()["retrieval_source_count"] == 0

    def test_missing_findings_behaves_like_empty_list(
        self, client, db_session, _api_test_user
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        append_audit_event(
            db_session,
            submission=sub,
            event_kind=SubmissionAuditEventKind.llm_precheck_recorded,
            actor_kind=SubmissionActorKind.llm,
            summary="No findings key",
            details_json={
                "format": MACHINE_REVIEW_FORMAT.model_dump(),
                "status": "machine_screened_warning",
                "summary": "No findings key",
                "model": "fake/test",
                "future_field": {"ignored": True},
            },
        )

        resp = client.get(f"/api/v1/submissions/{sub.id}/ai-review-summary")

        assert resp.status_code == 200
        assert resp.json()["finding_counts"] == {
            "info": 0,
            "warning": 0,
            "critical": 0,
        }

    def test_summary_falls_back_to_audit_event_summary(
        self, client, db_session, _api_test_user
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        append_audit_event(
            db_session,
            submission=sub,
            event_kind=SubmissionAuditEventKind.llm_precheck_recorded,
            actor_kind=SubmissionActorKind.llm,
            summary="Fallback summary",
            details_json={
                "format": MACHINE_REVIEW_FORMAT.model_dump(),
                "status": "machine_screened_warning",
                "findings": [],
                "model": "fake/test",
            },
        )

        resp = client.get(f"/api/v1/submissions/{sub.id}/ai-review-summary")

        assert resp.status_code == 200
        assert resp.json()["summary"] == "Fallback summary"

    def test_no_llm_precheck_event_returns_null(
        self, client, db_session, _api_test_user
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)

        resp = client.get(f"/api/v1/submissions/{sub.id}/ai-review-summary")

        assert resp.status_code == 200
        assert resp.json() is None

    def test_visibility_follows_submission_policy(
        self,
        client,
        db_session,
        _api_test_user,
        _api_other_user,
        _api_curator_user,
        login_as,
    ):
        sub = _seed_submission(db_session, created_by=_api_other_user)
        record_machine_review_audit_event(
            db_session,
            submission=sub,
            result=MachineReviewProviderResult(
                format=MACHINE_REVIEW_FORMAT,
                status=MachineReviewStatus.machine_screened_warning,
                summary="Private summary",
            ),
        )

        resp = client.get(f"/api/v1/submissions/{sub.id}/ai-review-summary")
        assert resp.status_code == 403

        login_as(_api_other_user)
        resp = client.get(f"/api/v1/submissions/{sub.id}/ai-review-summary")
        assert resp.status_code == 200
        assert resp.json()["summary"] == "Private summary"

        login_as(_api_curator_user)
        resp = client.get(f"/api/v1/submissions/{sub.id}/ai-review-summary")
        assert resp.status_code == 200
        assert resp.json()["summary"] == "Private summary"

    def test_audit_events_endpoint_still_exposes_full_details_json(
        self, client, db_session, _api_test_user
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        record_machine_review_audit_event(
            db_session,
            submission=sub,
            result=MachineReviewProviderResult(
                format=MACHINE_REVIEW_FORMAT,
                status=MachineReviewStatus.machine_screened_warning,
                summary="Full detail summary",
                findings=(
                    MachineReviewProviderFinding(
                        severity=MachineReviewSeverity.warning,
                        category=MachineReviewCategory.provenance,
                        message="Missing source artifact summary.",
                    ),
                ),
                model="fake/test",
            ),
            provider="fake_test",
        )

        resp = client.get(f"/api/v1/submissions/{sub.id}/audit-events")

        assert resp.status_code == 200
        precheck = next(
            e
            for e in resp.json()
            if e["event_kind"] == SubmissionAuditEventKind.llm_precheck_recorded.value
        )
        assert precheck["details_json"]["findings"] == [
            {
                "severity": "warning",
                "category": "provenance",
                "record_type": None,
                "record_ref": None,
                "message": "Missing source artifact summary.",
                "evidence_keys": [],
                "recommended_action": None,
            }
        ]
        assert precheck["details_json"]["provider"] == "fake_test"

    def test_machine_review_failed_is_advisory_not_upload_failure(
        self, client, db_session, _api_test_user
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        baseline_status = sub.status
        baseline_counts = _scientific_record_counts(db_session)
        record_machine_review_audit_event(
            db_session,
            submission=sub,
            result=MachineReviewProviderResult(
                format=MACHINE_REVIEW_FORMAT,
                status=MachineReviewStatus.machine_review_failed,
                summary="AI Review Assistant could not complete review.",
                model="fake/test",
            ),
        )
        db_session.refresh(sub)

        resp = client.get(f"/api/v1/submissions/{sub.id}/ai-review-summary")

        assert resp.status_code == 200
        assert resp.json()["label"] == "machine_review_failed"
        assert sub.status is baseline_status
        assert _scientific_record_counts(db_session) == baseline_counts

    def test_public_scientific_reads_remain_unchanged(
        self, client, db_session, _api_test_user
    ):
        species = make_species(
            db_session, smiles="CCO", inchi_key=next_inchi_key("AISUM")
        )
        entry = make_species_entry(db_session, species)
        calc = make_calculation(
            db_session,
            type=CalculationType.opt,
            species_entry_id=entry.id,
        )
        sub = _seed_submission(
            db_session,
            created_by=_api_test_user,
            kind=SubmissionKind.other,
        )
        link_record(
            db_session,
            submission=sub,
            record_type=SubmissionRecordType.calculation,
            record_id=calc.id,
            role="primary",
        )
        record_machine_review_audit_event(
            db_session,
            submission=sub,
            result=MachineReviewProviderResult(
                format=MACHINE_REVIEW_FORMAT,
                status=MachineReviewStatus.machine_screened_warning,
                summary="Submission advisory warning.",
                model="fake/test",
            ),
        )

        resp = client.get(
            f"/api/v1/scientific/calculations/{calc.public_ref}?include=trust"
        )

        assert resp.status_code == 200
        trust = resp.json()["record"]["trust"]
        assert trust["llm_precheck"] == {
            "enabled": False,
            "label": "not_run",
            "summary": None,
        }
        evidence = trust["evidence"]
        assert evidence["checks"], "the rubric ran, so checks cannot be empty"
        assert set(evidence["checks"].values()) <= {
            "passed",
            "missing",
            "warning",
            "not_applicable",
        }


_FAILED_RUN_TEXT = "Machine review failed: RuntimeError: model said SECRET-QUOTE-123"


def _seed_failed_run(db_session, sub) -> None:
    record_machine_review_audit_event(
        db_session,
        submission=sub,
        result=MachineReviewProviderResult(
            format=MACHINE_REVIEW_FORMAT,
            status=MachineReviewStatus.machine_review_failed,
            summary=_FAILED_RUN_TEXT,
            model="fake/test",
        ),
    )


def _precheck(resp):
    return next(e for e in resp.json() if e["event_kind"] == SubmissionAuditEventKind.llm_precheck_recorded.value)


class TestFailedRunTextWithheld:
    def test_submitter_and_curator_read_no_failed_run_text_in_audit_events(
        self, client, db_session, _api_test_user, _api_curator_user, login_as
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        _seed_failed_run(db_session, sub)

        for viewer in (_api_test_user, _api_curator_user):
            login_as(viewer)
            resp = client.get(f"/api/v1/submissions/{sub.id}/audit-events")
            assert resp.status_code == 200
            assert "SECRET-QUOTE-123" not in resp.text
            event = _precheck(resp)
            assert event["summary"] is None
            assert event["details_json"]["summary"] is None
            assert event["details_json"]["status"] == "machine_review_failed"

    def test_submitter_and_curator_read_no_failed_run_text_in_the_ai_review_card(
        self, client, db_session, _api_test_user, _api_curator_user, login_as
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        _seed_failed_run(db_session, sub)

        for viewer in (_api_test_user, _api_curator_user):
            login_as(viewer)
            resp = client.get(f"/api/v1/submissions/{sub.id}/ai-review-summary")
            assert resp.status_code == 200
            assert "SECRET-QUOTE-123" not in resp.text
            assert resp.json()["summary"] is None
            assert resp.json()["label"] == "machine_review_failed"

    def test_an_admin_still_reads_the_failed_run_text(
        self, client, db_session, _api_test_user, _api_admin_user, login_as
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        _seed_failed_run(db_session, sub)
        login_as(_api_admin_user)

        events = client.get(f"/api/v1/submissions/{sub.id}/audit-events")
        event = _precheck(events)
        assert event["summary"] == _FAILED_RUN_TEXT
        assert event["details_json"]["summary"] == _FAILED_RUN_TEXT
        card = client.get(f"/api/v1/submissions/{sub.id}/ai-review-summary")
        assert card.json()["summary"] == _FAILED_RUN_TEXT

    def test_other_review_events_are_unchanged_for_non_admins(
        self, client, db_session, _api_test_user, _api_curator_user, _api_admin_user, login_as
    ):
        sub = _seed_submission(db_session, created_by=_api_test_user)
        record_machine_review_audit_event(
            db_session,
            submission=sub,
            result=MachineReviewProviderResult(
                format=MACHINE_REVIEW_FORMAT,
                status=MachineReviewStatus.machine_screened_warning,
                summary="Configured warning",
                findings=(
                    MachineReviewProviderFinding(
                        severity=MachineReviewSeverity.warning,
                        category=MachineReviewCategory.provenance,
                        record_type="calculation",
                        record_ref="42",
                        message="Missing source artifact summary.",
                        evidence_keys=("missing_checks.source_artifact_present",),
                    ),
                ),
                model="fake/test",
            ),
        )
        _seed_failed_run(db_session, sub)
        login_as(_api_admin_user)
        admin_events = client.get(f"/api/v1/submissions/{sub.id}/audit-events").json()

        for viewer in (_api_test_user, _api_curator_user):
            login_as(viewer)
            events = client.get(f"/api/v1/submissions/{sub.id}/audit-events").json()
            warning = next(
                e for e in events if (e["details_json"] or {}).get("status") == "machine_screened_warning"
            )
            assert warning["summary"] == "Configured warning"
            assert warning["details_json"]["summary"] == "Configured warning"
            assert warning["details_json"]["findings"][0]["message"] == "Missing source artifact summary."
            untouched = [
                e
                for e in events
                if e["details_json"] is None or e["details_json"]["status"] != "machine_review_failed"
            ]
            assert untouched == [e for e in admin_events if e["id"] in {u["id"] for u in untouched}]
            assert len(untouched) == len(admin_events) - 1


# ---------------------------------------------------------------------------
# Bundle ingest creates submission + record links
# ---------------------------------------------------------------------------


class TestBundleSubmissionWiring:
    def test_thermo_bundle_creates_submission_audit_and_links(
        self, client, db_session
    ):
        bundle = _load_bundle("thermo-bundle.json")
        resp = client.post("/api/v1/bundles/submit", json=bundle)
        assert resp.status_code == 201, resp.text
        submission_id = resp.json()["submission_id"]

        # Submission row
        sub_resp = client.get(f"/api/v1/submissions/{submission_id}")
        assert sub_resp.status_code == 200

        # Audit trail: at minimum submission_created + ingestion_succeeded
        events = client.get(
            f"/api/v1/submissions/{submission_id}/audit-events"
        ).json()
        kinds = [e["event_kind"] for e in events]
        assert SubmissionAuditEventKind.submission_created.value in kinds
        assert SubmissionAuditEventKind.ingestion_succeeded.value in kinds

        # Record links: at least one for the imported thermo row
        links = client.get(
            f"/api/v1/submissions/{submission_id}/record-links"
        ).json()
        assert len(links) >= 1
        link_types = {link["record_type"] for link in links}
        assert "thermo" in link_types


# ---------------------------------------------------------------------------
# Direct uploads must not touch submission tables
# ---------------------------------------------------------------------------


_CONFORMER_PAYLOAD: dict = {
    "species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2},
    "geometry": {"xyz_text": "1\nH atom\nH 0.0 0.0 0.0"},
    "calculation": {
        "type": "sp",
        "software_release": {"name": "Gaussian", "version": "16"},
        "level_of_theory": {"method": "B3LYP", "basis": "6-31G(d)"},
    },
}


class TestDirectUploadsCreateSubmission:
    """Direct ``/uploads/*`` calls are reviewable contributions: each creates
    a submission, an audit trail, and record links — the same wrapper the
    hosted bundle path produces, differing only by payload shape.
    """

    def test_conformer_upload_creates_submission(self, client, db_session):
        resp = client.post("/api/v1/uploads/conformers", json=_CONFORMER_PAYLOAD)
        assert resp.status_code == 201
        submission_id = resp.json()["submission_id"]
        assert submission_id is not None

        submission = db_session.get(Submission, submission_id)
        assert submission is not None
        assert submission.submission_kind is SubmissionKind.conformer

        # Audit events and record links exist for the upload event.
        for model in (SubmissionAuditEvent, SubmissionRecordLink):
            count = (
                db_session.scalar(
                    select(func.count())
                    .select_from(model)
                    .where(model.submission_id == submission_id)
                )
                or 0
            )
            assert count > 0, f"{model.__tablename__} unexpectedly empty"
