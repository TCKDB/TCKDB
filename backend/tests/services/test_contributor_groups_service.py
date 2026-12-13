"""Contributor groups: merge forwarding, membership history, the last-group rule and the peer query."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app.api.errors import NotFoundError
from app.db.models.account_request import AccountRequest
from app.db.models.app_user import AppUser
from app.db.models.common import (
    AccountRequestStatus,
    AppUserRole,
    ContributorGroupStatus,
    GroupMembershipEnd,
    RecordReviewStatus,
    SubmissionKind,
    SubmissionRecordType,
    SubmissionSourceKind,
)
from app.db.models.contributor_group import ContributorGroup, ContributorGroupMembership
from app.db.models.submission import Submission, SubmissionRecordLink
from app.services import contributor_groups as groups
from app.services.contributor_groups import GroupRefused
from app.services.record_review import set_record_review_status
from app.services.submission import approve_submission
from tests._approval_sample import check_required_records
from tests.services.scientific_read._backing import approve_required_sources, back_with_outputs
from tests.services.scientific_read._factories import bare as bare_factory
from tests.services.scientific_read._factories import make_species, make_species_entry, make_thermo_scalar

make_thermo_scalar = bare_factory(make_thermo_scalar)


def _user(session, username: str, role: AppUserRole = AppUserRole.user) -> AppUser:
    user = AppUser(username=username, role=role)
    session.add(user)
    session.flush()
    return user


@pytest.fixture
def admin(db_session) -> AppUser:
    return _user(db_session, "grp_admin", AppUserRole.admin)


def _group(session, admin, name: str) -> ContributorGroup:
    return groups.create_group(session, name=name, description=None, actor=admin)


def _live(session, group: ContributorGroup) -> set[str]:
    return set(
        session.scalars(
            select(AppUser.username)
            .join(ContributorGroupMembership, ContributorGroupMembership.user_id == AppUser.id)
            .where(ContributorGroupMembership.group_id == group.id, ContributorGroupMembership.ended_at.is_(None))
        )
    )


def _pending_request(session, group: ContributorGroup, email: str) -> AccountRequest:
    request = AccountRequest(status=AccountRequestStatus.pending, email=email, requested_group_id=group.id)
    session.add(request)
    session.flush()
    return request


class TestCreateAndNames:
    def test_a_group_gets_a_ref_and_is_active(self, db_session, admin):
        group = groups.create_group(db_session, name="  Dana Lab ", description="Technion", actor=admin)
        assert group.public_ref.startswith("grp_")
        assert group.name == "Dana Lab"
        assert group.status is ContributorGroupStatus.active
        assert group.created_by == admin.id

    def test_a_name_differing_only_in_case_is_refused(self, db_session, admin):
        _group(db_session, admin, "Dana Lab")
        with pytest.raises(GroupRefused) as caught:
            _group(db_session, admin, "dana LAB")
        assert caught.value.code == groups.GROUP_NAME_TAKEN
        assert caught.value.status == 409

    def test_the_database_rule_is_translated_when_the_pre_check_is_raced(self, db_session, admin, monkeypatch):
        _group(db_session, admin, "Dana Lab")
        monkeypatch.setattr(groups, "_name_in_use", lambda *_a, **_k: False)
        with pytest.raises(GroupRefused) as caught:
            _group(db_session, admin, "DANA lab")
        assert caught.value.code == groups.GROUP_NAME_TAKEN
        # The session survives: the refusal rolled back only its own savepoint.
        assert _group(db_session, admin, "Another").status is ContributorGroupStatus.active

    @pytest.mark.parametrize("name", ["", "   ", "x" * 121])
    def test_a_blank_or_overlong_name_is_refused(self, db_session, admin, name):
        with pytest.raises(ValueError):
            groups.create_group(db_session, name=name, description=None, actor=admin)

    def test_rename_keeps_the_ref_and_refuses_a_taken_name(self, db_session, admin):
        first = _group(db_session, admin, "First")
        _group(db_session, admin, "Second")
        renamed = groups.update_group(db_session, first, name="First Lab")
        assert renamed.name == "First Lab" and renamed.public_ref == first.public_ref
        with pytest.raises(GroupRefused) as caught:
            groups.update_group(db_session, first, name="second")
        assert caught.value.code == groups.GROUP_NAME_TAKEN

    def test_renaming_a_group_to_its_own_name_in_another_case_is_allowed(self, db_session, admin):
        first = _group(db_session, admin, "First")
        assert groups.update_group(db_session, first, name="FIRST").name == "FIRST"

    def test_the_description_can_be_cleared(self, db_session, admin):
        group = groups.create_group(db_session, name="G", description="text", actor=admin)
        groups.update_group(db_session, group, description=None)
        assert group.description is None

    def test_an_unknown_ref_is_a_coded_404(self, db_session):
        with pytest.raises(NotFoundError) as caught:
            groups.get_group_by_ref(db_session, "grp_" + "a" * 26)
        assert caught.value.code == groups.GROUP_NOT_FOUND
        with pytest.raises(NotFoundError) as caught:
            groups.get_user_by_username(db_session, "nobody")
        assert caught.value.code == groups.USER_NOT_FOUND


class TestMembership:
    def test_adding_is_idempotent(self, db_session, admin):
        group = _group(db_session, admin, "G")
        member = _user(db_session, "m1")
        first, created = groups.add_membership(db_session, member, group, actor=admin)
        second, created_again = groups.add_membership(db_session, member, group, actor=admin)
        assert created and not created_again
        assert first.id == second.id
        assert first.added_by == admin.id

    def test_a_group_that_is_not_active_takes_no_members(self, db_session, admin):
        group = _group(db_session, admin, "G")
        groups.retire_group(db_session, group)
        with pytest.raises(GroupRefused) as caught:
            groups.add_membership(db_session, _user(db_session, "m1"), group, actor=admin)
        assert caught.value.code == groups.GROUP_NOT_ACTIVE

    def test_ending_the_last_live_membership_is_refused(self, db_session, admin):
        group = _group(db_session, admin, "G")
        member = _user(db_session, "m1")
        groups.add_membership(db_session, member, group, actor=admin)
        with pytest.raises(GroupRefused) as caught:
            groups.end_membership(db_session, member, group, actor=admin)
        assert caught.value.code == groups.LAST_GROUP_MEMBERSHIP
        assert _live(db_session, group) == {"m1"}

    def test_ending_one_of_two_keeps_history(self, db_session, admin):
        one, two = _group(db_session, admin, "One"), _group(db_session, admin, "Two")
        member = _user(db_session, "m1")
        groups.add_membership(db_session, member, one, actor=admin)
        groups.add_membership(db_session, member, two, actor=admin)

        assert groups.end_membership(db_session, member, one, actor=admin) is True

        ended = db_session.scalar(
            select(ContributorGroupMembership).where(ContributorGroupMembership.group_id == one.id)
        )
        assert ended.ended_at is not None
        assert ended.end_reason is GroupMembershipEnd.removed
        assert ended.ended_by == admin.id
        assert _live(db_session, one) == set() and _live(db_session, two) == {"m1"}
        # A member who left can be added again: history stays, a new row opens.
        _row, created = groups.add_membership(db_session, member, one, actor=admin)
        assert created

    def test_ending_a_membership_that_does_not_exist_is_a_no_op(self, db_session, admin):
        group = _group(db_session, admin, "G")
        assert groups.end_membership(db_session, _user(db_session, "m1"), group, actor=admin) is False

    def test_live_groups_for_a_user(self, db_session, admin):
        one, two = _group(db_session, admin, "One"), _group(db_session, admin, "Two")
        member = _user(db_session, "m1")
        groups.add_membership(db_session, member, two, actor=admin)
        groups.add_membership(db_session, member, one, actor=admin)
        assert [g.name for g, _joined in groups.live_groups_for_user(db_session, member.id)] == ["One", "Two"]


class TestMerge:
    def test_live_memberships_move_and_users_already_there_are_skipped(self, db_session, admin):
        source, target = _group(db_session, admin, "Source"), _group(db_session, admin, "Target")
        a, b, both = _user(db_session, "a"), _user(db_session, "b"), _user(db_session, "both")
        for user in (a, b, both):
            groups.add_membership(db_session, user, source, actor=admin)
        groups.add_membership(db_session, both, target, actor=admin)

        groups.merge_group(db_session, source, target, actor=admin)

        assert source.status is ContributorGroupStatus.merged
        assert source.merged_into_group_id == target.id
        assert _live(db_session, source) == set()
        assert _live(db_session, target) == {"a", "b", "both"}
        ended = db_session.scalars(
            select(ContributorGroupMembership).where(ContributorGroupMembership.group_id == source.id)
        ).all()
        assert {m.end_reason for m in ended} == {GroupMembershipEnd.group_merged}
        assert {m.ended_by for m in ended} == {admin.id}
        rows_for_both = db_session.scalars(
            select(ContributorGroupMembership).where(
                ContributorGroupMembership.user_id == both.id, ContributorGroupMembership.group_id == target.id
            )
        ).all()
        assert len(rows_for_both) == 1

    def test_pending_requests_move_to_the_target(self, db_session, admin):
        source, target = _group(db_session, admin, "Source"), _group(db_session, admin, "Target")
        request = _pending_request(db_session, source, "p@example.org")

        groups.merge_group(db_session, source, target, actor=admin)

        db_session.refresh(request)
        assert request.requested_group_id == target.id

    def test_merging_a_into_b_then_b_into_c_forwards_a_to_c(self, db_session, admin):
        a, b, c = (_group(db_session, admin, n) for n in "ABC")
        groups.merge_group(db_session, a, b, actor=admin)
        groups.merge_group(db_session, b, c, actor=admin)
        db_session.refresh(a)
        assert a.merged_into_group_id == c.id
        assert b.merged_into_group_id == c.id

    def test_a_merge_into_itself_is_refused(self, db_session, admin):
        group = _group(db_session, admin, "G")
        with pytest.raises(GroupRefused) as caught:
            groups.merge_group(db_session, group, group, actor=admin)
        assert caught.value.code == groups.GROUP_MERGE_INTO_SELF

    def test_a_group_that_is_not_active_cannot_be_merged_or_a_target(self, db_session, admin):
        live, retired, merged = (_group(db_session, admin, n) for n in ("Live", "Retired", "Merged"))
        groups.retire_group(db_session, retired)
        groups.merge_group(db_session, merged, live, actor=admin)
        for source, target in ((retired, live), (live, retired), (merged, live), (live, merged)):
            with pytest.raises(GroupRefused) as caught:
                groups.merge_group(db_session, source, target, actor=admin)
            assert caught.value.code == groups.GROUP_NOT_ACTIVE


class TestRetireAndRename:
    def test_a_group_with_live_members_is_not_retired(self, db_session, admin):
        group = _group(db_session, admin, "G")
        groups.add_membership(db_session, _user(db_session, "m1"), group, actor=admin)
        with pytest.raises(GroupRefused) as caught:
            groups.retire_group(db_session, group)
        assert caught.value.code == groups.GROUP_HAS_MEMBERS

    def test_an_empty_group_is_retired_and_then_not_renamed_or_retired_again(self, db_session, admin):
        group = _group(db_session, admin, "G")
        groups.retire_group(db_session, group)
        assert group.status is ContributorGroupStatus.retired
        with pytest.raises(GroupRefused) as caught:
            groups.update_group(db_session, group, name="Other")
        assert caught.value.code == groups.GROUP_NOT_ACTIVE
        with pytest.raises(GroupRefused) as caught:
            groups.retire_group(db_session, group)
        assert caught.value.code == groups.GROUP_NOT_ACTIVE


class TestPublicList:
    def test_only_active_groups_in_name_order(self, db_session, admin):
        zed, alpha, gone, merged = (_group(db_session, admin, n) for n in ("zed", "Alpha", "Gone", "Merged"))
        groups.retire_group(db_session, gone)
        groups.merge_group(db_session, merged, alpha, actor=admin)
        names = [g.name for g in db_session.scalars(groups.public_active_groups())]
        assert names == ["Alpha", "zed"]


class TestPeerIds:
    @staticmethod
    def _set_interval(session, user, group, created_at, ended_at=None):
        row = session.scalar(
            select(ContributorGroupMembership).where(
                ContributorGroupMembership.user_id == user.id, ContributorGroupMembership.group_id == group.id
            )
        )
        row.created_at = created_at
        if ended_at is not None:
            row.ended_at = ended_at
            row.end_reason = GroupMembershipEnd.removed
            row.ended_by = row.added_by
        session.flush()

    def test_the_other_live_members_of_the_users_groups_and_never_the_user(self, db_session, admin):
        one, two, other = (_group(db_session, admin, n) for n in ("One", "Two", "Other"))
        me, peer1, peer2, stranger = (_user(db_session, n) for n in ("me", "peer1", "peer2", "stranger"))
        groups.add_membership(db_session, me, one, actor=admin)
        groups.add_membership(db_session, me, two, actor=admin)
        groups.add_membership(db_session, peer1, one, actor=admin)
        groups.add_membership(db_session, peer2, two, actor=admin)
        groups.add_membership(db_session, peer2, one, actor=admin)
        groups.add_membership(db_session, stranger, other, actor=admin)

        assert groups.group_peer_ids(db_session, me.id) == {peer1.id, peer2.id}
        assert groups.group_peer_ids(db_session, stranger.id) == set()

    def test_an_ended_membership_is_not_a_peer_now_but_was_at_an_earlier_time(self, db_session, admin):
        group = _group(db_session, admin, "G")
        me, gone = _user(db_session, "me"), _user(db_session, "gone")
        groups.add_membership(db_session, me, group, actor=admin)
        groups.add_membership(db_session, gone, group, actor=admin)
        start = datetime(2026, 1, 1)
        self._set_interval(db_session, me, group, start)
        self._set_interval(db_session, gone, group, start, start + timedelta(days=10))

        assert groups.group_peer_ids(db_session, me.id) == set()
        assert groups.group_peer_ids(db_session, me.id, at=start + timedelta(days=5)) == {gone.id}
        # The interval is half-open: the end instant is outside it.
        assert groups.group_peer_ids(db_session, me.id, at=start + timedelta(days=10)) == set()
        assert groups.group_peer_ids(db_session, me.id, at=start - timedelta(days=1)) == set()

    def test_after_a_merge_the_target_members_are_peers_exactly_once(self, db_session, admin):
        source, target = _group(db_session, admin, "Source"), _group(db_session, admin, "Target")
        me, mate, resident = (_user(db_session, n) for n in ("me", "mate", "resident"))
        groups.add_membership(db_session, me, source, actor=admin)
        groups.add_membership(db_session, mate, source, actor=admin)
        groups.add_membership(db_session, resident, target, actor=admin)
        groups.merge_group(db_session, source, target, actor=admin)

        assert groups.group_peer_ids(db_session, me.id) == {mate.id, resident.id}
        # At the merge instant the source membership has ended and the target one has begun.
        merge_time = db_session.scalar(
            select(ContributorGroupMembership.ended_at).where(ContributorGroupMembership.group_id == source.id)
        )
        assert groups.group_peer_ids(db_session, me.id, at=merge_time) == {mate.id, resident.id}

    def test_nothing_outside_the_tests_calls_it(self):
        from pathlib import Path

        app_root = Path(groups.__file__).resolve().parents[1]
        callers = [
            str(path.relative_to(app_root))
            for path in app_root.rglob("*.py")
            if path.name != "contributor_groups.py" and "group_peer_ids" in path.read_text()
        ]
        assert callers == []


class TestOwnGroupRuleIsOff:
    """A curator in the depositor's group still approves what the depositor deposited."""

    def test_a_curator_in_the_depositors_group_approves_the_record_and_the_submission(self, db_session, admin):
        group = _group(db_session, admin, "Shared lab")
        depositor = _user(db_session, "dep_g", AppUserRole.user)
        curator = _user(db_session, "cur_g", AppUserRole.curator)
        groups.add_membership(db_session, depositor, group, actor=admin)
        groups.add_membership(db_session, curator, group, actor=admin)

        species = make_species(db_session, smiles="[H][H]")
        entry = make_species_entry(db_session, species)
        thermo = make_thermo_scalar(db_session, species_entry=entry)
        back_with_outputs(db_session, SubmissionRecordType.thermo, thermo.id)
        approve_required_sources(db_session, SubmissionRecordType.thermo, thermo.id)
        thermo.created_by = depositor.id
        submission = Submission(
            created_by=depositor.id, submission_kind=SubmissionKind.conformer, source_kind=SubmissionSourceKind.api
        )
        db_session.add(submission)
        db_session.flush()
        db_session.add(
            SubmissionRecordLink(
                submission_id=submission.id, record_type=SubmissionRecordType.thermo, record_id=thermo.id
            )
        )
        db_session.flush()

        row = set_record_review_status(
            db_session,
            record_type=SubmissionRecordType.species,
            record_id=species.id,
            status=RecordReviewStatus.approved,
            actor=curator,
        )
        assert row.status is RecordReviewStatus.approved

        check_required_records(db_session, submission.id, curator)
        approved = approve_submission(db_session, submission_id=submission.id, actor=curator)
        assert approved.id == submission.id
