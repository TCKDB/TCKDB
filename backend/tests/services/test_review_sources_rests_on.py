"""What a product record rests on, counted by review status: one statement per page."""

from __future__ import annotations

from contextlib import contextmanager

from sqlalchemy import event

from app.db.models.calculation import Calculation
from app.db.models.common import RecordReviewStatus, SubmissionRecordType, ThermoCalculationRole
from app.db.models.network_pdep import NetworkSolveTransport
from app.services import review_sources
from app.services.review_sources import required_sources
from app.services.scientific_read.common import attach_rests_on, fetch_review_badges
from tests._approval_sources_world import (
    T,
    approve,
    approve_calculations,
    entry,
    linked_calculations,
    solve_with_hp_kinetics,
)
from tests.services.scientific_read._factories import (
    attach_thermo_source_calculation,
    make_thermo_scalar,
    make_transport,
)

MARKER = "rests_on_edge"
NR = RecordReviewStatus.not_reviewed
AP = RecordReviewStatus.approved


@contextmanager
def marked_statements(session):
    """The statements the block runs that carry the rests-on marker."""
    seen: list[str] = []

    def hook(conn, cursor, statement, *args):
        if MARKER in statement:
            seen.append(statement)

    bind = session.get_bind()
    event.listen(bind, "before_cursor_execute", hook)
    try:
        yield seen
    finally:
        event.remove(bind, "before_cursor_execute", hook)


def _thermo(session):
    return make_thermo_scalar(session, species_entry=entry(session))


def _distinct_calculations(session, record_type, record_id) -> int:
    return len({calculation_id for calculation_id, _ in linked_calculations(session, record_type, record_id)})


def test_counts_required_and_identities_by_status(db_session) -> None:
    thermo = _thermo(db_session)
    approve_calculations(db_session, T.thermo, thermo.id, leave_roles=frozenset({"freq"}))
    total = _distinct_calculations(db_session, T.thermo, thermo.id)

    found = review_sources.rests_on(db_session, T.thermo, [thermo.id])

    assert found[thermo.id]["required"] == {AP: total - 1, NR: 1}
    assert found[thermo.id]["identity"] == {NR: 1}


def test_an_unbacked_thermo_has_no_required_sources(db_session) -> None:
    thermo = make_thermo_scalar(db_session, species_entry=entry(db_session), backed=False)
    db_session.expire_all()

    found = review_sources.rests_on(db_session, T.thermo, [thermo.id])

    assert found[thermo.id].get("required", {}) == {}


def test_one_statement_whatever_the_page_size(db_session) -> None:
    ids = [_thermo(db_session).id for _ in range(10)]

    with marked_statements(db_session) as one:
        review_sources.rests_on(db_session, T.thermo, ids[:1])
    with marked_statements(db_session) as many:
        found = review_sources.rests_on(db_session, T.thermo, ids)

    assert len(one) == 1
    assert len(many) == 1
    assert set(found) == set(ids)


def test_no_statement_for_a_non_product_or_no_ids(db_session) -> None:
    thermo = _thermo(db_session)
    with marked_statements(db_session) as seen:
        assert review_sources.rests_on(db_session, T.calculation, [thermo.id]) == {}
        assert review_sources.rests_on(db_session, T.species_entry, [thermo.species_entry_id]) == {}
        assert review_sources.rests_on(db_session, T.thermo, []) == {}
    assert seen == []


def test_identities_are_never_required(db_session) -> None:
    solve, kinetics = solve_with_hp_kinetics(db_session)
    other = entry(db_session)
    transport = make_transport(db_session, species_entry=other)
    db_session.add(NetworkSolveTransport(solve_id=solve.id, species_entry_id=other.id, transport_id=transport.id))
    db_session.flush()
    key = (T.network_solve, solve.id)
    gate = {(t, i) for t, i, _ in required_sources(db_session, [key])[key]}
    assert (T.kinetics, kinetics.id) in gate
    assert (T.transport, transport.id) not in gate

    found = review_sources.rests_on(db_session, T.network_solve, [solve.id])[solve.id]
    assert sum(found["required"].values()) == len(gate)
    assert sum(found["identity"].values()) == 2

    approve(db_session, T.transport, transport.id)
    after = review_sources.rests_on(db_session, T.network_solve, [solve.id])[solve.id]
    assert after["required"] == found["required"]
    assert after["identity"][AP] == 1


def test_source_reached_twice_counts_once(db_session) -> None:
    thermo = _thermo(db_session)
    approve_calculations(db_session, T.thermo, thermo.id)
    calculation_id, role = linked_calculations(db_session, T.thermo, thermo.id)[0]
    other_role = next(r for r in ThermoCalculationRole if r.value not in {role, "imported"})
    attach_thermo_source_calculation(
        db_session, thermo=thermo, calculation=db_session.get(Calculation, calculation_id), role=other_role
    )
    pairs = linked_calculations(db_session, T.thermo, thermo.id)
    assert len(pairs) > len({c for c, _ in pairs})

    found = review_sources.rests_on(db_session, T.thermo, [thermo.id])[thermo.id]

    assert sum(found["required"].values()) == len({c for c, _ in pairs})


def test_fetch_review_badges_default_has_no_rests_on(db_session) -> None:
    thermo = _thermo(db_session)

    with marked_statements(db_session) as plain:
        badge = fetch_review_badges(db_session, record_type=SubmissionRecordType.thermo, record_ids=[thermo.id])[thermo.id]
    assert badge.rests_on is None
    assert plain == []

    with marked_statements(db_session) as opted:
        badges = fetch_review_badges(db_session, record_type=SubmissionRecordType.thermo, record_ids=[thermo.id])
        attach_rests_on(db_session, SubmissionRecordType.thermo, badges)
        badge = badges[thermo.id]
    assert badge.rests_on is not None
    assert len(opted) == 1


def test_a_non_product_badge_has_no_rests_on_even_when_asked(db_session) -> None:
    other = entry(db_session)
    with marked_statements(db_session) as seen:
        badges = fetch_review_badges(db_session, record_type=SubmissionRecordType.species_entry, record_ids=[other.id])
        attach_rests_on(db_session, SubmissionRecordType.species_entry, badges)
        badge = badges[other.id]
    assert badge.rests_on is None
    assert seen == []


def test_badges_for_a_page_cost_one_statement(db_session) -> None:
    ids = [_thermo(db_session).id for _ in range(6)]

    with marked_statements(db_session) as seen:
        badges = fetch_review_badges(db_session, record_type=SubmissionRecordType.thermo, record_ids=ids)
        attach_rests_on(db_session, SubmissionRecordType.thermo, badges)

    assert len(seen) == 1
    assert all(badge.rests_on is not None for badge in badges.values())
