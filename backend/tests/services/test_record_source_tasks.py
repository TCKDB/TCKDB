"""A source that becomes rejected or deprecated opens one curator task per approved record resting on it."""

from __future__ import annotations

import json
from contextlib import contextmanager

import pytest
from sqlalchemy import event, func, select

from app.db.models.app_user import AppUser
from app.db.models.common import (
    AppUserRole,
    RecordReviewStatus,
    StatmechCalculationRole,
    ThermoCalculationRole,
)
from app.db.models.record_review import RecordReview, RecordReviewEvent
from app.db.models.record_source_task import RecordSourceTask
from app.services.record_review import RecordRef, bulk_set_record_review_status, set_record_review_status
from tests._approval_sources_world import T, approve, approve_calculations, entry, review_status
from tests.services.scientific_read._factories import (
    attach_statmech_source_calculation,
    attach_thermo_source_calculation,
    make_calculation,
    make_statmech,
    make_thermo_scalar,
)

S = RecordReviewStatus
WALK = "record_source_task_walk"


@contextmanager
def marked_statements(session, *markers):
    seen: list[str] = []

    def hook(conn, cursor, statement, *args):
        if any(marker in statement for marker in markers):
            seen.append(statement)

    bind = session.get_bind()
    event.listen(bind, "before_cursor_execute", hook)
    try:
        yield seen
    finally:
        event.remove(bind, "before_cursor_execute", hook)


@pytest.fixture
def curator(db_session):
    actor = AppUser(username="source-task-curator", role=AppUserRole.curator)
    db_session.add(actor)
    db_session.flush()
    return actor


def _shared_world(session, *, approved: int = 2, unapproved: int = 1):
    """One calculation cited as ``freq`` by ``approved`` approved thermos and ``unapproved`` others: ``(calculation, thermos)``."""
    owner = entry(session)
    shared = make_calculation(session, species_entry_id=owner.id)
    session.flush()
    thermos = []
    for _ in range(approved + unapproved):
        thermo = make_thermo_scalar(session, species_entry=entry(session))
        attach_thermo_source_calculation(session, thermo=thermo, calculation=shared, role=ThermoCalculationRole.freq)
        approve_calculations(session, T.thermo, thermo.id, leave_ids=frozenset({shared.id}))
        thermos.append(thermo)
    for thermo in thermos[:approved]:
        approve(session, T.thermo, thermo.id)
    return shared, thermos


def _withdraw(session, curator, calculation, status=S.rejected):
    return set_record_review_status(
        session, record_type=T.calculation, record_id=calculation.id, status=status, actor=curator
    )


def _tasks(session, *, state=None):
    stmt = select(RecordSourceTask).order_by(RecordSourceTask.id)
    if state is not None:
        stmt = stmt.where(RecordSourceTask.state == state)
    session.expire_all()
    return list(session.scalars(stmt))


def test_reject_opens_one_task_per_approved_dependent(db_session, curator):
    shared, thermos = _shared_world(db_session)

    _withdraw(db_session, curator, shared)

    tasks = _tasks(db_session)
    assert sorted(t.record_id for t in tasks) == sorted(t.id for t in thermos[:2])
    assert {(t.record_type, t.source_type, t.source_id) for t in tasks} == {(T.thermo, T.calculation, shared.id)}
    assert all(t.state.value == "open" and t.source_status is S.rejected for t in tasks)
    assert all(t.public_ref for t in tasks)


def test_deprecating_an_approved_source_opens_tasks(db_session, curator):
    shared, thermos = _shared_world(db_session)
    approve(db_session, T.calculation, shared.id)

    _withdraw(db_session, curator, shared, S.deprecated)

    assert len(_tasks(db_session)) == 2


def test_reject_again_opens_none(db_session, curator):
    shared, _ = _shared_world(db_session)
    _withdraw(db_session, curator, shared)
    set_record_review_status(db_session, record_type=T.calculation, record_id=shared.id, status=S.under_review, actor=curator)
    assert len(_tasks(db_session)) == 2

    _withdraw(db_session, curator, shared)
    set_record_review_status(db_session, record_type=T.calculation, record_id=shared.id, status=S.deprecated, actor=curator)

    assert len(_tasks(db_session)) == 2, "one open task per record and source"
    assert len(_tasks(db_session, state="open")) == 2


def test_a_dependent_that_is_not_approved_gets_no_task(db_session, curator):
    shared, thermos = _shared_world(db_session, approved=0, unapproved=2)

    _withdraw(db_session, curator, shared)

    assert _tasks(db_session) == []


def _review_state(session, thermos):
    """Per thermo: its review status, reviewer, time and the number of events of its review row."""
    session.expire_all()
    out = {}
    for thermo in thermos:
        review = session.scalar(
            select(RecordReview).where(RecordReview.record_type == T.thermo, RecordReview.record_id == thermo.id)
        )
        events = session.scalar(
            select(func.count()).select_from(RecordReviewEvent).where(RecordReviewEvent.record_review_id == review.id)
        )
        out[thermo.id] = (review.status, review.reviewed_by, review.reviewed_at, events)
    return out


def test_status_never_changes_automatically(db_session, curator):
    shared, thermos = _shared_world(db_session)
    before = _review_state(db_session, thermos)

    _withdraw(db_session, curator, shared)

    assert _review_state(db_session, thermos) == before
    assert before[thermos[0].id][0] is S.approved


def test_reapproval_leaves_the_task_open(db_session, curator):
    shared, _ = _shared_world(db_session)
    _withdraw(db_session, curator, shared)
    set_record_review_status(db_session, record_type=T.calculation, record_id=shared.id, status=S.under_review, actor=curator)
    approve(db_session, T.calculation, shared.id)

    assert len(_tasks(db_session, state="open")) == 2


def test_bulk_withdrawal_opens_no_task_for_a_dependent_withdrawn_in_the_same_act(db_session, curator):
    shared, thermos = _shared_world(db_session)
    first, second = thermos[:2]

    bulk_set_record_review_status(
        db_session,
        targets=[RecordRef(T.calculation, shared.id), RecordRef(T.thermo, first.id)],
        status=S.deprecated,
        actor=curator,
    )

    assert [t.record_id for t in _tasks(db_session)] == [second.id]


def _bulk_world(session, curator, count: int):
    """``count`` calculations each cited by one approved statmech: ``(calculations, statmechs)``."""
    calculations, statmechs = [], []
    for _ in range(count):
        owner = entry(session)
        statmech = make_statmech(session, species_entry=owner)
        calculation = make_calculation(session, species_entry_id=owner.id)
        session.flush()
        attach_statmech_source_calculation(
            session, statmech=statmech, calculation=calculation, role=StatmechCalculationRole.freq
        )
        approve_calculations(session, T.statmech, statmech.id, leave_ids=frozenset({calculation.id}))
        approve(session, T.statmech, statmech.id)
        calculations.append(calculation)
        statmechs.append(statmech)
    return calculations, statmechs


def test_task_statements_do_not_grow_with_the_dependents(db_session, curator):
    counts = {}
    for size in (2, 6):
        calculations, statmechs = _bulk_world(db_session, curator, size)
        with marked_statements(db_session, WALK, "INSERT INTO record_source_task") as seen:
            bulk_set_record_review_status(
                db_session,
                targets=[RecordRef(T.calculation, c.id) for c in calculations],
                status=S.rejected,
                actor=curator,
            )
        counts[size] = len(seen)
        opened = {t.record_id for t in _tasks(db_session) if t.record_id in {s.id for s in statmechs}}
        assert opened == {s.id for s in statmechs}

    assert counts[2] == counts[6] > 0


def test_a_single_withdrawal_runs_one_walk(db_session, curator):
    shared, _ = _shared_world(db_session)

    with marked_statements(db_session, WALK) as seen:
        _withdraw(db_session, curator, shared)

    assert len(seen) == 1


def test_scientific_record_supersession_opens_a_task(db_session, curator):
    from app.services.scientific_record_supersession import supersede_scientific_record

    owner = entry(db_session)
    old, new = (make_statmech(db_session, species_entry=owner) for _ in range(2))
    thermo = make_thermo_scalar(db_session, species_entry=owner, statmech_id=old.id)
    for statmech in (old, new):
        approve_calculations(db_session, T.statmech, statmech.id)
        approve(db_session, T.statmech, statmech.id)
    approve_calculations(db_session, T.thermo, thermo.id)
    approve(db_session, T.thermo, thermo.id)

    supersede_scientific_record(
        db_session,
        record_type=T.statmech,
        superseded_record_id=old.id,
        superseding_record_id=new.id,
        actor=curator,
        reason="corrected model",
    )

    (task,) = _tasks(db_session)
    assert (task.record_type, task.record_id, task.source_type, task.source_id) == (T.thermo, thermo.id, T.statmech, old.id)
    assert task.source_status is S.deprecated


def test_a_superseding_submission_opens_tasks_in_constant_statements(
    client, db_session, login_as, _api_curator_user, _api_test_user
):
    from tests.services.test_submission_approval_sources import _approve, _calculations_of, _submission

    login_as(_api_curator_user)
    counts = {}
    for size in (2, 6):
        owner = entry(db_session)
        kept = make_statmech(db_session, species_entry=owner)
        old = _submission(
            db_session, _api_test_user, [(T.statmech, kept.id), *_calculations_of(db_session, (T.statmech, kept.id))]
        )
        assert _approve(client, db_session, old, _api_curator_user).status_code == 200
        dependents = []
        for _ in range(size):
            thermo = make_thermo_scalar(db_session, species_entry=owner, statmech_id=kept.id)
            approve_calculations(db_session, T.thermo, thermo.id)
            approve(db_session, T.thermo, thermo.id)
            dependents.append(thermo)
        replacement = make_statmech(db_session, species_entry=owner)
        records = [(T.statmech, replacement.id), *_calculations_of(db_session, (T.statmech, replacement.id))]
        new = _submission(db_session, _api_test_user, records, supersedes=old)

        with marked_statements(db_session, WALK, "INSERT INTO record_source_task") as seen:
            response = _approve(client, db_session, new, _api_curator_user)

        assert response.status_code == 200, response.text
        assert review_status(db_session, T.statmech, kept.id) == "deprecated"
        counts[size] = len(seen)
        opened = {t.record_id for t in _tasks(db_session) if (t.source_type, t.source_id) == (T.statmech, kept.id)}
        assert opened == {d.id for d in dependents}

    assert counts[2] == counts[6] > 0


def test_a_supersession_deprecating_calculations_opens_tasks_in_constant_statements(
    client, db_session, login_as, _api_curator_user, _api_test_user
):
    """The calculations a superseding submission deprecates add no statements; one task opens per record and source.

    The superseded submission holds one statmech with no dependents, whose calculations leave with it, and one with
    two approved thermos, whose calculations stay because those thermos still read them.
    """
    from tests.services.test_submission_approval_sources import _approve, _calculations_of, _submission

    login_as(_api_curator_user)
    counts = {}
    for size in (2, 6):
        owner = entry(db_session)
        alone, held = (make_statmech(db_session, species_entry=owner) for _ in range(2))
        for _ in range(size):
            extra = make_calculation(db_session, species_entry_id=owner.id)
            db_session.flush()
            attach_statmech_source_calculation(
                db_session, statmech=alone, calculation=extra, role=StatmechCalculationRole.freq
            )
        leaving = _calculations_of(db_session, (T.statmech, alone.id))
        staying = _calculations_of(db_session, (T.statmech, held.id))
        old = _submission(db_session, _api_test_user, [(T.statmech, alone.id), (T.statmech, held.id), *leaving, *staying])
        assert _approve(client, db_session, old, _api_curator_user).status_code == 200
        dependents = []
        for _ in range(2):
            thermo = make_thermo_scalar(db_session, species_entry=owner, statmech_id=held.id)
            approve_calculations(db_session, T.thermo, thermo.id)
            approve(db_session, T.thermo, thermo.id)
            dependents.append(thermo)
        replacement = make_statmech(db_session, species_entry=owner)
        records = [(T.statmech, replacement.id), *_calculations_of(db_session, (T.statmech, replacement.id))]
        new = _submission(db_session, _api_test_user, records, supersedes=old)

        with marked_statements(db_session, WALK, "INSERT INTO record_source_task") as seen:
            response = _approve(client, db_session, new, _api_curator_user)

        assert response.status_code == 200, response.text
        assert [review_status(db_session, *key) for key in leaving] == ["deprecated"] * len(leaving)
        assert len(leaving) >= size
        counts[size] = len(seen)
        superseded = {(T.statmech, alone.id), (T.statmech, held.id), *leaving, *staying}
        opened = [
            (t.record_type, t.record_id, t.source_type, t.source_id)
            for t in _tasks(db_session)
            if (t.source_type, t.source_id) in superseded
        ]
        expected = [(T.thermo, d.id, T.statmech, held.id) for d in dependents]
        assert sorted(opened, key=str) == sorted(expected, key=str), "one task per record and source"

    assert counts[2] == counts[6] > 0


def test_withdrawing_a_transport_a_solve_cites_opens_no_task(client, db_session, curator):
    """A transport a solve cites is identity, not a source an approval waits for: no task opens and the solve stays listed."""
    from app.db.models.common import ScientificOriginKind
    from app.db.models.network_pdep import NetworkSolveTransport
    from tests.services.scientific_read._factories import (
        make_literature,
        make_network,
        make_network_solve,
        make_species,
        make_species_entry,
        make_transport,
        next_inchi_key,
    )

    network = make_network(db_session)
    solve = make_network_solve(db_session, network=network)
    lj_entry = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("RST")))
    library = make_transport(
        db_session,
        species_entry=lj_entry,
        scientific_origin=ScientificOriginKind.estimated,
        literature_id=make_literature(db_session, title="Library of transport values").id,
        backed=False,
    )
    db_session.add(NetworkSolveTransport(solve_id=solve.id, species_entry_id=lj_entry.id, transport_id=library.id))
    db_session.flush()
    approve_calculations(db_session, T.network_solve, solve.id)
    approve(db_session, T.network_solve, solve.id)
    approve(db_session, T.network, network.id)

    set_record_review_status(
        db_session, record_type=T.transport, record_id=library.id, status=S.rejected, actor=curator
    )

    assert _tasks(db_session) == []
    listed = client.get(f"/api/v1/scientific/network-solves/search?network_ref={network.public_ref}&profile=curated")
    assert listed.status_code == 200, listed.text[:500]
    (record,) = listed.json()["records"]
    assert solve.public_ref in json.dumps(record)
