"""The shared sweep world: every test starts from the world as built, whatever an earlier test wrote.

``test_a_write_in_one_test_is_gone_in_the_next_a`` and ``..._b`` are one test written twice. Each first asserts it sees the
world as it was built, then writes to it (a review status, a role, a login, writable thermo) and sees its own write through the
API and the session. Whichever runs second, in any order, fails if the first one's writes were not rolled back.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select, text

from app.db.models.app_user import AppUser
from app.db.models.common import AppUserRole, RecordReviewStatus, SubmissionRecordType
from tests.api.scientific._curated_sweep_world import give_writable_thermo
from tests.api.scientific._shared_sweep_world import fingerprint, freeze
from tests.services.scientific_read._backing import ADDED
from tests.services.scientific_read._factories import set_review

BASE = "/api/v1/scientific"
UNLISTED = {RecordReviewStatus.not_reviewed.value, RecordReviewStatus.under_review.value}


def _curated_calc(client, world):
    return client.get(
        f"{BASE}/calculations/{world.hidden['calc_h'].public_ref}", params={"profile": "curated"}
    )


def _baseline(client, db_session, world, _sweep_world_base):
    assert fingerprint(db_session, world) == _sweep_world_base.fingerprint, "the world is not the world as built"
    served = _curated_calc(client, world)
    assert served.status_code == 200, served.text
    assert served.json()["review_status_by_ref"][world.hidden["calc_h"].public_ref] in UNLISTED
    assert db_session.get(AppUser, world.extra["curator"].id).role is AppUserRole.curator


def _write(client, db_session, world, _sweep_world_base):
    set_review(
        db_session,
        record_type=SubmissionRecordType.calculation,
        record_id=world.hidden["calc_h"].id,
        status=RecordReviewStatus.rejected,
    )
    world.extra["curator"].role = AppUserRole.admin
    db_session.add(AppUser(username="harness-extra-admin", role=AppUserRole.admin))
    give_writable_thermo(db_session, world)
    # A write route commits through the session. That releases the session's SAVEPOINT, so only the test's own SAVEPOINT
    # stands between this write and the next test.
    db_session.commit()

    assert _curated_calc(client, world).status_code == 404, "the test does not see its own write through the API"
    assert db_session.get(AppUser, world.extra["curator"].id).role is AppUserRole.admin
    assert fingerprint(db_session, world) != _sweep_world_base.fingerprint


@pytest.fixture
def world(sweep_world, login_as):
    login_as(sweep_world.extra["curator"].id)
    return sweep_world


def test_a_write_in_one_test_is_gone_in_the_next_a(client, db_session, world, _sweep_world_base):
    _baseline(client, db_session, world, _sweep_world_base)
    _write(client, db_session, world, _sweep_world_base)


def test_a_write_in_one_test_is_gone_in_the_next_b(client, db_session, world, _sweep_world_base):
    _baseline(client, db_session, world, _sweep_world_base)
    _write(client, db_session, world, _sweep_world_base)


def test_a_commit_through_the_session_stays_inside_the_test(client, db_session, world, _sweep_world_base):
    """A route that commits releases the session's SAVEPOINT, not the test's: the write is still gone afterwards."""
    _baseline(client, db_session, world, _sweep_world_base)
    db_session.add(AppUser(username="harness-committed-admin", role=AppUserRole.admin))
    db_session.commit()
    assert db_session.scalar(select(AppUser).where(AppUser.username == "harness-committed-admin")) is not None


def test_the_next_test_does_not_see_a_commit_of_the_last(client, db_session, world, _sweep_world_base):
    _baseline(client, db_session, world, _sweep_world_base)
    assert db_session.scalar(select(AppUser).where(AppUser.username == "harness-committed-admin")) is None


def test_the_world_lives_in_the_test_session(db_session, sweep_world, _sweep_world_base):
    """Every row in the world belongs to this test's session, and the registry of added calculations is the world's."""
    assert sweep_world.extra["session"] is db_session
    for rows in (sweep_world.hidden, sweep_world.visible, {k: v for k, v in sweep_world.extra.items() if k != "session"}):
        for key, row in rows.items():
            state = sa_inspect(row, raiseerr=False)
            if state is not None and hasattr(state, "mapper"):
                assert state.session is db_session, f"{key} was loaded into another session"
    assert set(ADDED) == set(sweep_world.backed) and sweep_world.backed, "the added calculations were not restored"


def test_withholding_in_one_test_leaves_the_world_unlisted_for_the_others(
    client, db_session, sweep_world_withheld, _sweep_world_base
):
    """Withholding writes review rows: they are this test's, as the unlisted-world test next to it shows."""
    assert fingerprint(db_session, sweep_world_withheld) != _sweep_world_base.fingerprint


def test_an_unlisted_world_test_after_a_withheld_one_sees_the_world_as_built(
    client, db_session, sweep_world, _sweep_world_base
):
    assert fingerprint(db_session, sweep_world) == _sweep_world_base.fingerprint


def test_a_test_reads_unordered_links_in_the_order_they_were_inserted(db_session, sweep_world):
    """Plain index scans are off for the test, so a read with no ORDER BY does not depend on how the database has aged."""
    assert db_session.execute(text("SHOW enable_indexscan")).scalar_one() == "off"


def test_an_unknown_value_in_the_world_is_refused():
    with pytest.raises(TypeError, match="cannot copy"):
        freeze(SimpleNamespace(held=object()))
    with pytest.raises(TypeError, match="cannot copy"):
        freeze({"a": [object()]})
