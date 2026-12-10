"""The outlier checks as the server runs them: what they store, when they run again, and that they change nothing."""

from __future__ import annotations

import pytest
from sqlalchemy import event, inspect, select

from app.db.models.common import RecordReviewStatus, ScientificCheckOutcome, SubmissionRecordType, ThermoTargetKind
from app.db.models.kinetics import Kinetics
from app.db.models.record_machine_review import RecordMachineReviewRow
from app.db.models.record_review import RecordReview
from app.db.models.thermo import Thermo
from app.services.consistency import kinetics_outlier, thermo_outlier
from app.services.consistency.record_checks import run_record_checks
from app.services.machine_review.query import SCIENTIFIC_CHECK_PROVIDER
from app.services.thermo_selection import H298Request, select_h298
from tests.services.scientific_read._factories import set_review
from tests.services.test_kinetics_outlier import _rate, _reaction_entry
from tests.services.test_thermo_outlier import _entry, _lot, _record

pytestmark = pytest.mark.usefixtures("stamped_scientific")

T = SubmissionRecordType
O = ScientificCheckOutcome  # noqa: E741


def _rows(session, record_type, record_id, runner):
    return list(
        session.scalars(
            select(RecordMachineReviewRow)
            .where(
                RecordMachineReviewRow.record_type == record_type,
                RecordMachineReviewRow.record_id == record_id,
                RecordMachineReviewRow.provider == SCIENTIFIC_CHECK_PROVIDER,
                RecordMachineReviewRow.model == runner,
            )
            .order_by(RecordMachineReviewRow.id)
        )
    )


def test_a_thermo_record_stores_its_outlier_outcome_and_code(db_session):
    entry = _entry(db_session)
    lot = _lot(db_session, "wB97XD", "def2-TZVP")
    _record(db_session, entry, lot, -100.0)
    far = _record(db_session, entry, lot, -60.0)
    run_record_checks(db_session, [(T.thermo, far.id)])
    (row,) = _rows(db_session, T.thermo, far.id, thermo_outlier.RUNNER)
    assert (row.check_outcome, row.check_code) == (O.finding, "h298_differs_from_other_calculations")
    summary = thermo_outlier.assemble(f["message"] for f in row.findings_json)
    assert summary["difference_kj_mol"] == pytest.approx(40.0)
    assert summary["tolerance_kj_mol"] == 25.0


def test_a_kinetics_record_stores_its_outlier_outcome_and_code(db_session):
    entry = _reaction_entry(db_session)
    _rate(db_session, entry, 1e10, tmin=1000.0, tmax=1000.0)
    far = _rate(db_session, entry, 1e12, tmin=1000.0, tmax=1000.0)
    run_record_checks(db_session, [(T.kinetics, far.id)])
    (row,) = _rows(db_session, T.kinetics, far.id, kinetics_outlier.RUNNER)
    assert (row.check_outcome, row.check_code) == (O.finding, "rate_differs_from_other_calculations")


def test_a_run_on_unchanged_inputs_appends_nothing_and_a_new_peer_restales(db_session):
    entry = _entry(db_session)
    lot = _lot(db_session, "G4")
    _record(db_session, entry, lot, -50.0)
    new = _record(db_session, entry, lot, -45.0)
    run_record_checks(db_session, [(T.thermo, new.id)])
    run_record_checks(db_session, [(T.thermo, new.id)])
    assert len(_rows(db_session, T.thermo, new.id, thermo_outlier.RUNNER)) == 1
    _record(db_session, entry, lot, -60.0)
    run_record_checks(db_session, [(T.thermo, new.id)])
    assert len(_rows(db_session, T.thermo, new.id, thermo_outlier.RUNNER)) == 2


def _columns(session, model, ids):
    session.expire_all()
    mapper = inspect(model)
    return {
        row.id: {column.key: getattr(row, column.key) for column in mapper.columns}
        for row in session.scalars(select(model).where(model.id.in_(ids)))
    }


def _selection(session, entry):
    selection = select_h298(
        session,
        species_entry_id=entry.id,
        request=H298Request(target_kind=ThermoTargetKind.equilibrium_ensemble),
        require_snapshot=False,
    )
    return selection.outcome, selection.selected_ref, tuple(a.thermo_ref for a in selection.assessments)


def test_the_outlier_checks_never_change_a_value_or_a_selection(db_session):
    entry = _entry(db_session)
    lot = _lot(db_session, "G4")
    thermos = [_record(db_session, entry, lot, value) for value in (-50.0, -48.0, 100.0)]
    for thermo in thermos:
        set_review(db_session, record_type=T.thermo, record_id=thermo.id, status=RecordReviewStatus.under_review)
    reaction = _reaction_entry(db_session)
    rates = [_rate(db_session, reaction, a) for a in (1e10, 1e10, 1e14)]
    for rate in rates:
        set_review(db_session, record_type=T.kinetics, record_id=rate.id, status=RecordReviewStatus.under_review)

    thermo_ids, rate_ids = [t.id for t in thermos], [r.id for r in rates]
    before = (
        _columns(db_session, Thermo, thermo_ids),
        _columns(db_session, Kinetics, rate_ids),
        _columns(db_session, RecordReview, [r.id for r in db_session.scalars(select(RecordReview))]),
        _selection(db_session, entry),
    )
    run_record_checks(db_session, [(T.thermo, i) for i in thermo_ids] + [(T.kinetics, i) for i in rate_ids])
    after = (
        _columns(db_session, Thermo, thermo_ids),
        _columns(db_session, Kinetics, rate_ids),
        _columns(db_session, RecordReview, [r.id for r in db_session.scalars(select(RecordReview))]),
        _selection(db_session, entry),
    )
    assert after == before
    assert before[3][2], "the selection saw no candidate, so it was never at risk"
    flagged = {
        (r.record_type, r.record_id)
        for r in db_session.scalars(
            select(RecordMachineReviewRow).where(
                RecordMachineReviewRow.model.in_([thermo_outlier.RUNNER, kinetics_outlier.RUNNER]),
                RecordMachineReviewRow.check_outcome == O.finding,
            )
        )
    }
    assert (T.thermo, thermo_ids[2]) in flagged and (T.kinetics, rate_ids[2]) in flagged


@pytest.mark.parametrize(
    ("record_type", "module", "function", "code"),
    [
        (T.thermo, thermo_outlier, "compare_thermo_outlier", "check_failed"),
        (T.kinetics, kinetics_outlier, "compare_kinetics_outlier", "check_failed"),
    ],
)
def test_a_check_that_raises_stores_not_run_and_never_raises(db_session, monkeypatch, record_type, module, function, code):
    if record_type is T.thermo:
        entry = _entry(db_session)
        record = _record(db_session, entry, _lot(db_session, "G4"), -50.0)
    else:
        record = _rate(db_session, _reaction_entry(db_session), 1e10)

    def _raise(_record):
        raise RuntimeError("boom")

    monkeypatch.setattr(module, function, _raise)
    run_record_checks(db_session, [(record_type, record.id)])
    (row,) = _rows(db_session, record_type, record.id, module.RUNNER)
    assert (row.check_outcome, row.check_code) == (O.not_run, code)


def _statements(session, record_type, record_id) -> int:
    count = 0

    def _count(*args):
        nonlocal count
        count += 1

    session.expire_all()
    engine = session.connection().engine
    event.listen(engine, "before_cursor_execute", _count)
    try:
        run_record_checks(session, [(record_type, record_id)])
    finally:
        event.remove(engine, "before_cursor_execute", _count)
    return count


def test_the_thermo_check_costs_the_same_statements_for_any_number_of_peers(db_session):
    lot = _lot(db_session, "G4")
    small_entry, large_entry = _entry(db_session), _entry(db_session)
    _record(db_session, small_entry, lot, -50.0)
    for value in range(8):
        _record(db_session, large_entry, lot, -50.0 + value)
    small = _record(db_session, small_entry, lot, -49.0)
    large = _record(db_session, large_entry, lot, -49.0)
    assert _statements(db_session, T.thermo, large.id) == _statements(db_session, T.thermo, small.id)


def test_the_kinetics_check_costs_the_same_statements_for_any_number_of_peers(db_session):
    small_entry, large_entry = _reaction_entry(db_session), _reaction_entry(db_session)
    _rate(db_session, small_entry, 1e10)
    for value in range(8):
        _rate(db_session, large_entry, 1e10 * (1 + value / 10))
    small = _rate(db_session, small_entry, 2e10)
    large = _rate(db_session, large_entry, 2e10)
    assert _statements(db_session, T.kinetics, large.id) == _statements(db_session, T.kinetics, small.id)
