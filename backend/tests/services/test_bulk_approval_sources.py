"""Bulk approval approves sources before the records resting on them and refuses a record one at a time."""

from __future__ import annotations

import pytest

from app.api.errors import RecordReviewConflict
from app.db.models.app_user import AppUser
from app.db.models.common import RecordReviewStatus
from app.services.record_review import RecordRef, bulk_set_record_review_status, split_sources_unapproved_targets
from tests._approval_sources_world import (
    T,
    approval_order,
    approve,
    approve_calculations,
    entry,
    review_status,
)
from tests.services.scientific_read._backing import back_with_outputs
from tests.services.scientific_read._factories import bare as bare_factory
from tests.services.scientific_read._factories import make_statmech, make_thermo_scalar, set_review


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
