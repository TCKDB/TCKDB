"""Bulk approval approves sources before the records resting on them and refuses a record one at a time."""

from __future__ import annotations

import time

import pytest
from sqlalchemy import select, text

from app.api.errors import RecordReviewConflict
from app.db.models.app_user import AppUser
from app.db.models.common import NetworkKineticsModelKind, RecordReviewStatus
from app.db.models.network_pdep import NetworkChannel
from app.db.models.reaction import ReactionEntry
from app.services.record_review import RecordRef, bulk_set_record_review_status, split_sources_unapproved_targets
from app.services.review_sources import dependency_depth
from tests._approval_sources_world import (
    T,
    approval_order,
    approve,
    approve_calculations,
    entry,
    review_status,
    solve_with_hp_kinetics,
)
from tests.services.scientific_read._backing import back_with_outputs
from tests.services.scientific_read._factories import bare as bare_factory
from tests.services.scientific_read._factories import (
    make_kinetics,
    make_network_kinetics,
    make_statmech,
    make_thermo_scalar,
    set_review,
)


def _bulk(session, curator_id: int, targets, **kwargs):
    actor = session.get(AppUser, curator_id)
    return bulk_set_record_review_status(
        session, targets=[RecordRef(t, i) for t, i in targets], status=RecordReviewStatus.approved, actor=actor, **kwargs
    )


def _thermo_with_open_freq(session):
    thermo = make_thermo_scalar(session, species_entry=entry(session))
    (freq,) = approve_calculations(session, T.thermo, thermo.id, leave_roles=frozenset({"freq"}))
    return thermo, freq


@pytest.mark.parametrize("order", ["product_first", "source_first"])
def test_source_and_product_in_one_call_either_order(db_session, _api_curator_user, order) -> None:
    thermo, freq = _thermo_with_open_freq(db_session)
    targets = [(T.thermo, thermo.id), (T.calculation, freq)]
    if order == "source_first":
        targets.reverse()

    rows = _bulk(db_session, _api_curator_user, targets)

    assert [r.record_id for r in rows] == [i for _, i in targets]
    assert review_status(db_session, T.thermo, thermo.id) == "approved"
    assert review_status(db_session, T.calculation, freq) == "approved"
    assert approval_order(db_session, targets) == [(T.calculation, freq), (T.thermo, thermo.id)]


def test_keep_order_with_a_source_after_its_record_raises_and_writes_nothing(db_session, _api_curator_user) -> None:
    thermo, freq = _thermo_with_open_freq(db_session)

    with pytest.raises(RuntimeError, match="keep_order"):
        _bulk(db_session, _api_curator_user, [(T.thermo, thermo.id), (T.calculation, freq)], keep_order=True)

    assert review_status(db_session, T.thermo, thermo.id) in (None, "not_reviewed")
    assert review_status(db_session, T.calculation, freq) in (None, "not_reviewed")


def test_keep_order_with_the_source_first_is_approved_in_that_order(db_session, _api_curator_user) -> None:
    thermo, freq = _thermo_with_open_freq(db_session)

    rows = _bulk(db_session, _api_curator_user, [(T.calculation, freq), (T.thermo, thermo.id)], keep_order=True)

    assert [r.record_id for r in rows] == [freq, thermo.id]
    assert review_status(db_session, T.thermo, thermo.id) == "approved"
    assert review_status(db_session, T.calculation, freq) == "approved"


def test_outside_unapproved_source_refused_rest_goes_through(db_session, _api_curator_user) -> None:
    refused, freq = _thermo_with_open_freq(db_session)
    clean = make_thermo_scalar(db_session, species_entry=entry(db_session))
    approve_calculations(db_session, T.thermo, clean.id)
    out: list = []

    rows = _bulk(db_session, _api_curator_user, [(T.thermo, refused.id), (T.thermo, clean.id)], refused_out=out)

    assert [r.record_id for r in rows] == [clean.id]
    assert review_status(db_session, T.thermo, refused.id) == "not_reviewed"
    assert review_status(db_session, T.thermo, clean.id) == "approved"
    assert len(out) == 1
    entry_out = out[0]
    assert entry_out["record_type"] == "thermo"
    assert entry_out["evidence_basis"] == "calculations_with_outputs"
    assert [(s["record_type"], s["role"], s["review_status"]) for s in entry_out["required_sources"]] == [
        ("calculation", "freq", "not_reviewed")
    ]
    assert review_status(db_session, T.calculation, freq) in (None, "not_reviewed")


def test_without_refused_out_raises_and_writes_nothing(db_session, _api_curator_user) -> None:
    refused, _freq = _thermo_with_open_freq(db_session)
    clean = make_thermo_scalar(db_session, species_entry=entry(db_session))
    approve_calculations(db_session, T.thermo, clean.id)

    with pytest.raises(RecordReviewConflict, match="required_sources_not_approved") as raised:
        _bulk(db_session, _api_curator_user, [(T.thermo, clean.id), (T.thermo, refused.id)])

    assert raised.value.context["record_type"] == "thermo"
    assert review_status(db_session, T.thermo, clean.id) in (None, "not_reviewed")
    assert review_status(db_session, T.thermo, refused.id) in (None, "not_reviewed")


def test_refusal_propagates_from_statmech_to_thermo(db_session, _api_curator_user) -> None:
    species_entry = entry(db_session)
    statmech = make_statmech(db_session, species_entry=species_entry)
    thermo = make_thermo_scalar(db_session, species_entry=species_entry, statmech_id=statmech.id)
    back_with_outputs(db_session, T.thermo, thermo.id)
    approve_calculations(db_session, T.thermo, thermo.id)
    approve_calculations(db_session, T.statmech, statmech.id, leave_roles=frozenset({"freq"}))
    out: list = []

    rows = _bulk(db_session, _api_curator_user, [(T.statmech, statmech.id), (T.thermo, thermo.id)], refused_out=out)

    assert rows == []
    assert {e["record_type"] for e in out} == {"statmech", "thermo"}
    thermo_entry = next(e for e in out if e["record_type"] == "thermo")
    assert [(s["record_type"], s["role"], s["review_status"]) for s in thermo_entry["required_sources"]] == [
        ("statmech", "statmech", "not_reviewed")
    ]
    assert review_status(db_session, T.thermo, thermo.id) == "not_reviewed"


def test_a_statmech_approved_in_the_call_lets_its_thermo_through(db_session, _api_curator_user) -> None:
    species_entry = entry(db_session)
    statmech = make_statmech(db_session, species_entry=species_entry)
    thermo = make_thermo_scalar(db_session, species_entry=species_entry, statmech_id=statmech.id)
    back_with_outputs(db_session, T.thermo, thermo.id)
    approve_calculations(db_session, T.thermo, thermo.id)
    approve_calculations(db_session, T.statmech, statmech.id)

    _bulk(db_session, _api_curator_user, [(T.thermo, thermo.id), (T.statmech, statmech.id)])

    assert approval_order(db_session, [(T.thermo, thermo.id), (T.statmech, statmech.id)]) == [
        (T.statmech, statmech.id),
        (T.thermo, thermo.id),
    ]


def test_an_approved_record_is_not_asked_again(db_session, _api_curator_user) -> None:
    thermo, freq = _thermo_with_open_freq(db_session)
    approve(db_session, T.calculation, freq)
    _bulk(db_session, _api_curator_user, [(T.thermo, thermo.id)])
    set_review(db_session, record_type=T.calculation, record_id=freq, status=RecordReviewStatus.under_review)
    out: list = []

    rows = _bulk(db_session, _api_curator_user, [(T.thermo, thermo.id)], refused_out=out)

    assert out == []
    assert [r.record_id for r in rows] == [thermo.id]
    assert review_status(db_session, T.thermo, thermo.id) == "approved"


def test_basis_refusal_still_raises(db_session, _api_curator_user) -> None:
    thermo = make_thermo_scalar(db_session, species_entry=entry(db_session), backed=False)

    with pytest.raises(RecordReviewConflict, match="reference_record_not_approvable"):
        _bulk(db_session, _api_curator_user, [(T.thermo, thermo.id)], refused_out=[])


def test_a_refused_record_with_no_review_row_still_names_its_derived_basis(db_session) -> None:
    thermo = bare_factory(make_thermo_scalar)(db_session, species_entry=entry(db_session))
    back_with_outputs(db_session, T.thermo, thermo.id)
    approve_calculations(db_session, T.thermo, thermo.id, leave_roles=frozenset({"freq"}))
    assert review_status(db_session, T.thermo, thermo.id) is None

    approvable, refused = split_sources_unapproved_targets(db_session, [RecordRef(T.thermo, thermo.id)])

    assert approvable == []
    assert [entry_["evidence_basis"] for entry_ in refused] == ["calculations_with_outputs"]


@pytest.mark.parametrize("order", ["solve_first", "kinetics_first"])
def test_solve_and_its_high_pressure_kinetics_in_one_call_either_order(db_session, _api_curator_user, order) -> None:
    solve, kinetics = solve_with_hp_kinetics(db_session)
    approve_calculations(db_session, T.network_solve, solve.id)
    approve_calculations(db_session, T.kinetics, kinetics.id)
    targets = [(T.network_solve, solve.id), (T.kinetics, kinetics.id)]
    if order == "kinetics_first":
        targets.reverse()

    rows = _bulk(db_session, _api_curator_user, targets)

    assert [r.record_id for r in rows] == [i for _, i in targets]
    assert review_status(db_session, T.network_solve, solve.id) == "approved"
    assert review_status(db_session, T.kinetics, kinetics.id) == "approved"
    assert approval_order(db_session, targets) == [(T.kinetics, kinetics.id), (T.network_solve, solve.id)]


def test_solve_with_high_pressure_kinetics_outside_the_call_is_refused_alone(db_session, _api_curator_user) -> None:
    solve, kinetics = solve_with_hp_kinetics(db_session)
    approve_calculations(db_session, T.network_solve, solve.id)
    out: list = []

    rows = _bulk(db_session, _api_curator_user, [(T.network_solve, solve.id)], refused_out=out)

    assert rows == []
    assert [(s["record_type"], s["role"]) for s in out[0]["required_sources"]] == [("kinetics", "high_pressure_kinetics")]
    assert review_status(db_session, T.kinetics, kinetics.id) in (None, "not_reviewed")


def test_a_kinetics_bridged_to_a_solve_and_a_solve_citing_a_kinetics_go_through_in_one_call(
    db_session, _api_curator_user
) -> None:
    solve, hp = solve_with_hp_kinetics(db_session)
    approve_calculations(db_session, T.network_solve, solve.id)
    approve_calculations(db_session, T.kinetics, hp.id)
    bridged = make_kinetics(db_session, reaction_entry=db_session.get(ReactionEntry, hp.reaction_entry_id))
    fit = make_network_kinetics(
        db_session,
        channel=db_session.scalars(select(NetworkChannel).where(NetworkChannel.network_id == solve.network_id)).one(),
        solve=solve,
        model_kind=NetworkKineticsModelKind.chebyshev,
    )
    bridged.network_kinetics_id = fit.id
    db_session.flush()
    approve_calculations(db_session, T.kinetics, bridged.id)
    targets = [(T.kinetics, bridged.id), (T.network_solve, solve.id), (T.kinetics, hp.id)]

    _bulk(db_session, _api_curator_user, targets)

    assert approval_order(db_session, targets) == [(T.kinetics, hp.id), (T.network_solve, solve.id), (T.kinetics, bridged.id)]


def _cycle(db_session):
    """A solve and its high-pressure kinetics, the kinetics then re-bridged to that solve in SQL."""
    solve, kinetics = solve_with_hp_kinetics(db_session)
    channel = db_session.scalars(select(NetworkChannel).where(NetworkChannel.network_id == solve.network_id)).one()
    fit = make_network_kinetics(db_session, channel=channel, solve=solve, model_kind=NetworkKineticsModelKind.chebyshev)
    db_session.execute(text("UPDATE kinetics SET network_kinetics_id = :f WHERE id = :k"), {"f": fit.id, "k": kinetics.id})
    approve_calculations(db_session, T.network_solve, solve.id)
    approve_calculations(db_session, T.kinetics, kinetics.id)
    return solve, kinetics


def test_records_resting_on_each_other_are_both_refused_and_nothing_is_approved(db_session, _api_curator_user) -> None:
    solve, kinetics = _cycle(db_session)
    targets = [(T.network_solve, solve.id), (T.kinetics, kinetics.id)]
    out: list = []

    started = time.monotonic()
    rows = _bulk(db_session, _api_curator_user, targets, refused_out=out)

    assert time.monotonic() - started < 10
    assert rows == []
    assert {e["record_type"] for e in out} == {"network_solve", "kinetics"}
    named = {e["record_type"]: [(s["record_type"], s["review_status"]) for s in e["required_sources"]] for e in out}
    assert named["network_solve"] == [("kinetics", "not_reviewed")]
    assert named["kinetics"] == [("network_solve", "not_reviewed")]
    for record_type, record_id in targets:
        assert review_status(db_session, record_type, record_id) in (None, "not_reviewed")


def test_dependency_depth_reports_a_cycle_as_blocked(db_session) -> None:
    solve, kinetics = _cycle(db_session)
    free = make_thermo_scalar(db_session, species_entry=entry(db_session))
    keys = [(T.network_solve, solve.id), (T.kinetics, kinetics.id), (T.thermo, free.id)]

    depth, blocked = dependency_depth(db_session, keys)

    assert blocked == {(T.network_solve, solve.id), (T.kinetics, kinetics.id)}
    assert depth[(T.thermo, free.id)] == 0
    assert depth[(T.thermo, free.id)] < depth[(T.kinetics, kinetics.id)]


@pytest.mark.parametrize("order", ["solve_first", "kinetics_first"])
def test_a_cycle_with_a_gapped_member_is_refused_by_the_split_whatever_the_order(db_session, order) -> None:
    solve, kinetics = _cycle(db_session)
    # The kinetics record carries a named gap, as a record left to the gap refusal does.
    db_session.execute(
        text(
            "UPDATE record_review SET evidence_gaps = ARRAY['thermo_target_not_stated']::text[] "
            "WHERE record_type = 'kinetics' AND record_id = :k"
        ),
        {"k": kinetics.id},
    )
    targets = [(T.network_solve, solve.id), (T.kinetics, kinetics.id)]
    if order == "kinetics_first":
        targets.reverse()

    approvable, refused = split_sources_unapproved_targets(db_session, [RecordRef(t, i) for t, i in targets])

    assert approvable == []
    by_type = {e["record_type"]: e for e in refused}
    assert set(by_type) == {"network_solve", "kinetics"}
    assert [(s["record_type"], s["review_status"]) for s in by_type["network_solve"]["required_sources"]] == [
        ("kinetics", "not_reviewed")
    ]
    assert [(s["record_type"], s["review_status"]) for s in by_type["kinetics"]["required_sources"]] == [
        ("network_solve", "not_reviewed")
    ]
    for record_type, record_id in targets:
        assert review_status(db_session, record_type, record_id) in (None, "not_reviewed")
