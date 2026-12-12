"""A rejected source opens a task for every approved record resting on it through required edges; a deprecated one only
for its direct dependents. Each task names the withdrawn root and the direct source the record reaches it through."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db.models.app_user import AppUser
from app.db.models.common import AppUserRole, RecordReviewStatus, RecordSourceTaskOutcome
from app.db.models.record_source_task import RecordSourceTask
from app.services import record_source_tasks
from app.services.record_review import RecordRef, bulk_set_record_review_status, set_record_review_status
from tests._approval_sources_world import T, approve, chain_world, deep_world
from tests.services.test_record_source_tasks import WALK, marked_statements

S = RecordReviewStatus


@pytest.fixture
def curator(db_session):
    actor = AppUser(username="chain-task-curator", role=AppUserRole.curator)
    db_session.add(actor)
    db_session.flush()
    return actor


def _withdraw(session, curator, calculation, status=S.rejected):
    return set_record_review_status(session, record_type=T.calculation, record_id=calculation.id, status=status, actor=curator)


def _tasks(session):
    session.expire_all()
    return list(session.scalars(select(RecordSourceTask).order_by(RecordSourceTask.id)))


def test_reject_opens_tasks_through_the_chain_with_root_and_via(db_session, curator):
    world = chain_world(db_session)

    _withdraw(db_session, curator, world.freq)

    by_record = {(t.record_type, t.record_id): t for t in _tasks(db_session)}
    assert set(by_record) == {(T.statmech, world.statmech.id), (T.thermo, world.thermo.id)}
    direct = by_record[(T.statmech, world.statmech.id)]
    through = by_record[(T.thermo, world.thermo.id)]
    assert (direct.source_type, direct.source_id, direct.via_type, direct.via_id) == (
        T.calculation, world.freq.id, T.calculation, world.freq.id
    )
    assert (through.source_type, through.source_id, through.via_type, through.via_id) == (
        T.calculation, world.freq.id, T.statmech, world.statmech.id
    )
    assert all(t.source_status is S.rejected and t.outcome is None for t in by_record.values())


def test_the_deep_chain_opens_a_task_at_every_level(db_session, curator):
    world = deep_world(db_session)

    _withdraw(db_session, curator, world.freq)

    got = {(t.record_type, t.record_id): (t.via_type, t.via_id) for t in _tasks(db_session)}
    assert got == {
        (T.statmech, world.statmech.id): (T.calculation, world.freq.id),
        (T.thermo, world.thermo.id): (T.statmech, world.statmech.id),
        (T.kinetics, world.kinetics.id): (T.statmech, world.statmech.id),
        (T.network_solve, world.solve.id): (T.kinetics, world.kinetics.id),
    }


def test_deprecate_opens_tasks_for_direct_dependents_only(db_session, curator):
    world = chain_world(db_session)

    _withdraw(db_session, curator, world.freq, S.deprecated)

    (task,) = _tasks(db_session)
    assert (task.record_type, task.record_id, task.source_status) == (T.statmech, world.statmech.id, S.deprecated)


def test_idempotent_on_reject_again(db_session, curator):
    world = chain_world(db_session)
    _withdraw(db_session, curator, world.freq)
    set_record_review_status(db_session, record_type=T.calculation, record_id=world.freq.id, status=S.under_review, actor=curator)

    _withdraw(db_session, curator, world.freq)

    assert len(_tasks(db_session)) == 2


def test_a_dependent_that_is_not_approved_gets_no_task_but_the_chain_passes_through_it(db_session, curator):
    world = chain_world(db_session)
    set_record_review_status(db_session, record_type=T.statmech, record_id=world.statmech.id, status=S.under_review, actor=curator)

    _withdraw(db_session, curator, world.freq)

    (task,) = _tasks(db_session)
    assert (task.record_type, task.via_type, task.via_id) == (T.thermo, T.statmech, world.statmech.id)


def test_resolve_stores_the_outcome_and_a_resolved_task_is_returned_unchanged(db_session, curator):
    world = chain_world(db_session)
    _withdraw(db_session, curator, world.freq)
    task = next(t for t in _tasks(db_session) if t.record_type is T.statmech)

    first = record_source_tasks.resolve_task(
        db_session, task.public_ref, actor=curator, outcome=RecordSourceTaskOutcome.stands, note="sound"
    )
    again = record_source_tasks.resolve_task(
        db_session, task.public_ref, actor=curator, outcome=RecordSourceTaskOutcome.affected, note="changed my mind"
    )

    assert first.outcome is RecordSourceTaskOutcome.stands and again.outcome is RecordSourceTaskOutcome.stands
    assert again.resolution_note == "sound"


def _chain_batch(session, size: int):
    """``size`` calculations, each behind its own statmech and thermo: the calculations."""
    freqs = []
    for _ in range(size):
        world = chain_world(session)
        freqs.append(world.freq)
    return freqs


def test_task_statements_equal_for_2_and_10_dependents_and_depth_1_and_3(db_session, curator):
    counts = {}
    for size in (2, 10):
        freqs = _chain_batch(db_session, size)
        with marked_statements(db_session, WALK, "INSERT INTO record_source_task") as seen:
            bulk_set_record_review_status(
                db_session, targets=[RecordRef(T.calculation, c.id) for c in freqs], status=S.rejected, actor=curator
            )
        counts[f"{size} chains"] = len(seen)
    shallow = chain_world(db_session)
    with marked_statements(db_session, WALK, "INSERT INTO record_source_task") as seen:
        _withdraw(db_session, curator, shallow.freq, S.deprecated)
    counts["depth 1"] = len(seen)
    deep = deep_world(db_session)
    with marked_statements(db_session, WALK, "INSERT INTO record_source_task") as seen:
        _withdraw(db_session, curator, deep.freq)
    counts["depth 3"] = len(seen)

    assert len(set(counts.values())) == 1 and counts["depth 3"] > 0, counts


def test_an_exempted_record_opens_no_task_on_a_later_rejection_with_the_same_status(db_session, curator):
    world = chain_world(db_session)
    _withdraw(db_session, curator, world.freq)
    tasks = {t.record_type: t for t in _tasks(db_session)}
    record_source_tasks.resolve_task(
        db_session, tasks[T.statmech].public_ref, actor=curator, outcome=RecordSourceTaskOutcome.stands, note=None
    )
    record_source_tasks.resolve_task(
        db_session, tasks[T.thermo].public_ref, actor=curator, outcome=RecordSourceTaskOutcome.affected, note=None
    )
    set_record_review_status(db_session, record_type=T.calculation, record_id=world.freq.id, status=S.under_review, actor=curator)

    _withdraw(db_session, curator, world.freq)

    assert len(_tasks(db_session)) == 2


def test_a_rejected_transport_a_solve_cites_opens_no_task_for_the_solve(db_session, curator):
    from app.db.models.common import ScientificOriginKind
    from app.db.models.network_pdep import NetworkSolveTransport
    from tests._approval_sources_world import approve_calculations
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
    lj_entry = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("CTK")))
    transport = make_transport(
        db_session,
        species_entry=lj_entry,
        scientific_origin=ScientificOriginKind.estimated,
        literature_id=make_literature(db_session, title="Library").id,
        backed=False,
    )
    db_session.add(NetworkSolveTransport(solve_id=solve.id, species_entry_id=lj_entry.id, transport_id=transport.id))
    db_session.flush()
    approve_calculations(db_session, T.network_solve, solve.id)
    approve(db_session, T.network_solve, solve.id)

    set_record_review_status(db_session, record_type=T.transport, record_id=transport.id, status=S.rejected, actor=curator)

    assert _tasks(db_session) == []
