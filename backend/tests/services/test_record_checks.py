"""Single-record scientific checks run by the server: when they run, what they store, and that they never raise."""

from __future__ import annotations

import pytest
from sqlalchemy import select

import app.services.consistency.record_checks as record_checks
from app.db.models.common import RecordReviewStatus, ScientificCheckOutcome, SubmissionRecordType
from app.db.models.record_machine_review import RecordMachineReviewRow
from app.db.models.record_review import RecordReview
from app.db.models.thermo import Thermo
from app.schemas.reads.scientific_check_results import SCIENTIFIC_CHECK_MESSAGES
from app.services.consistency import formation_0k, gibbs, isotope_identity, kinetics_outlier, thermo_outlier, wide_basin
from app.services.consistency.record_checks import RECORD_CHECKS, outcome_of, run_record_checks
from app.services.evidence_basis_recheck import recheck_records
from tests.services.scientific_read._backing import review_basis
from tests.services.test_advisory_gibbs import DECLARED, upload_thermo

T = SubmissionRecordType
O = ScientificCheckOutcome  # noqa: E741


def _point(g: float) -> dict:
    return {"temperature_k": 500.0, "h_kj_mol": -50.0, "s_j_mol_k": 200.0, "g_kj_mol": g}


def _rows(session, thermo) -> list[RecordMachineReviewRow]:
    return list(
        session.scalars(
            select(RecordMachineReviewRow)
            .where(
                RecordMachineReviewRow.record_type == T.thermo,
                RecordMachineReviewRow.record_id == thermo.id,
                RecordMachineReviewRow.model == gibbs.RUNNER,
            )
            .order_by(RecordMachineReviewRow.id)
        )
    )


def _thermo(session, g: float) -> Thermo:
    return upload_thermo(session, enthalpy_reference_kind=DECLARED, points=[_point(g)])


def test_checks_run_after_recheck_records(db_session):
    thermo = _thermo(db_session, -150.0)
    db_session.add(
        RecordReview(
            record_type=T.thermo, record_id=thermo.id, status=RecordReviewStatus.not_reviewed,
            **review_basis(db_session, T.thermo, thermo.id),
        )
    )
    db_session.flush()

    recheck_records(db_session, {T.thermo: [thermo.id]})
    (first,) = _rows(db_session, thermo)
    assert (first.check_outcome, first.check_code) == (O.passed, "gibbs_point_identity_holds")

    thermo.points[0].g_kj_mol = -100.0
    db_session.flush()
    recheck_records(db_session, {T.thermo: [thermo.id]})
    rows = _rows(db_session, thermo)
    assert [(r.check_outcome, r.check_code) for r in rows] == [
        (O.passed, "gibbs_point_identity_holds"),
        (O.finding, "gibbs_point_identity_broken"),
    ]

    recheck_records(db_session, {T.thermo: [thermo.id]})
    assert len(_rows(db_session, thermo)) == 2, "a run on unchanged inputs appended a row"


def test_a_check_that_raises_stores_not_run_with_a_code(db_session, monkeypatch):
    thermo = _thermo(db_session, -150.0)
    for failure, code in (
        (RuntimeError("boom"), "check_failed"),
        (ValueError("refused"), "check_refused_input"),
        (record_checks.ConfigurationError("no engine"), "check_engine_unavailable"),
    ):
        def _raise(record, failure=failure):
            raise failure

        monkeypatch.setattr(gibbs, "compare_gibbs", _raise)
        run_record_checks(db_session, [(T.thermo, thermo.id)])
        last = _rows(db_session, thermo)[-1]
        assert (last.check_outcome, last.check_code) == (O.not_run, code)
        assert code in SCIENTIFIC_CHECK_MESSAGES


def test_a_failure_to_write_the_not_run_row_is_logged_and_never_raised(db_session, monkeypatch, caplog):
    thermo = _thermo(db_session, -150.0)

    def _raise(record):
        raise RuntimeError("boom")

    def _cannot_write(*args, **kwargs):
        raise RuntimeError("cannot write")

    monkeypatch.setattr(gibbs, "compare_gibbs", _raise)
    monkeypatch.setattr(record_checks, "create_record_machine_review_row", _cannot_write)
    run_record_checks(db_session, [(T.thermo, thermo.id)])
    assert _rows(db_session, thermo) == []
    assert "cannot write" in caplog.text or "boom" in caplog.text


def test_a_record_that_no_longer_exists_is_skipped(db_session):
    run_record_checks(db_session, [(T.thermo, 2_000_000_000)])
    assert db_session.scalar(select(RecordMachineReviewRow.id).limit(1)) is None


def test_a_record_type_with_no_check_is_skipped(db_session):
    run_record_checks(db_session, [(T.transport, 1), (T.calculation, 1)])
    assert db_session.scalar(select(RecordMachineReviewRow.id).limit(1)) is None


@pytest.mark.parametrize(
    ("runner", "reasons", "expected"),
    [
        (wide_basin.RUNNER, [wide_basin.WIDE_BASIN], (O.finding, "wide_basin")),
        (wide_basin.RUNNER, [wide_basin.ALL_DEFINING_MEMBERS_WITHIN_TOLERANCE],
         (O.passed, "all_defining_members_within_tolerance")),
        (wide_basin.RUNNER, [wide_basin.NO_DEFINING_MEMBER_NOT_JUDGED],
         (O.not_judged, "no_defining_member_not_judged")),
        (isotope_identity.RUNNER, [isotope_identity.GEOMETRY_DECLARES_ISOTOPE_ENTRY_IS_PROTIUM],
         (O.finding, "geometry_declares_isotope_entry_is_protium")),
        (isotope_identity.RUNNER, [isotope_identity.NO_CONFLICT_FOUND], (O.passed, "no_conflict_found")),
        (isotope_identity.RUNNER, [isotope_identity.ENTRY_NOT_PROTIUM],
         (O.not_judged, "entry_declares_isotopes_not_judged")),
        (gibbs.RUNNER, [gibbs.NO_STORED_GIBBS_VALUES], (O.not_judged, "no_stored_gibbs_values")),
    ],
)
def test_outcome_of_maps_each_reason(runner, reasons, expected):
    # A check that examined something; the zero-geometry reading is its own test below.
    assert outcome_of(runner, [{"reason": reason, "geometries_examined": 1} for reason in reasons]) == expected


def test_an_isotope_check_that_examined_no_geometry_is_not_judged_never_passed():
    nothing = {"reason": isotope_identity.NO_CONFLICT_FOUND, "geometries_examined": 0}
    assert outcome_of(isotope_identity.RUNNER, [nothing]) == (O.not_judged, "no_geometry_not_judged")
    examined = {"reason": isotope_identity.NO_CONFLICT_FOUND, "geometries_examined": 2}
    assert outcome_of(isotope_identity.RUNNER, [examined]) == (O.passed, "no_conflict_found")


def test_outcome_of_gibbs_reads_the_point_identity_flag():
    holds = {"source": "point", "within_float_precision": True, "reason": None}
    broken = {"source": "point", "within_float_precision": False, "reason": None}
    fit_only = {"source": "nasa7", "within_float_precision": None, "reason": None}
    unjudged = {"source": "point", "within_float_precision": None, "reason": "charged_species_out_of_scope"}
    assert outcome_of(gibbs.RUNNER, [holds, fit_only]) == (O.passed, "gibbs_point_identity_holds")
    # A stored point that could not be compared leaves the record not judged, not verified.
    assert outcome_of(gibbs.RUNNER, [holds, unjudged]) == (O.not_judged, "gibbs_point_identity_not_assessable")
    assert outcome_of(gibbs.RUNNER, [unjudged, broken]) == (O.finding, "gibbs_point_identity_broken")
    assert outcome_of(gibbs.RUNNER, [holds, broken]) == (O.finding, "gibbs_point_identity_broken")
    assert outcome_of(gibbs.RUNNER, [fit_only]) == (O.not_judged, "gibbs_point_identity_not_assessable")
    assert outcome_of(gibbs.RUNNER, [unjudged]) == (O.not_judged, "gibbs_point_identity_not_assessable")


def formation_0k_codes():
    return {
        formation_0k.AGREE, formation_0k.DISAGREE, formation_0k.H298_ABSENT, formation_0k.H0_ABSENT,
        formation_0k.OUT_OF_SCOPE, formation_0k.REFERENCE_NOT_STATED, formation_0k.PHASE_NOT_GAS,
        formation_0k.ELEMENT_OUTSIDE_TABLE, formation_0k.STATMECH_NOT_CITED, formation_0k.INCREMENT_UNAVAILABLE,
    }


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        (formation_0k.DISAGREE, O.finding),
        (formation_0k.AGREE, O.passed),
        *((reason, O.not_judged) for reason in formation_0k_codes() - {formation_0k.AGREE, formation_0k.DISAGREE}),
    ],
)
def test_outcome_of_reads_the_summary_of_the_formation_0k_check(reason, expected):
    element = {"part": "element", "element": "C", "reason": "ignored"}
    assert outcome_of(formation_0k.RUNNER, [element, {"part": "summary", "reason": reason}]) == (expected, reason)


def test_every_code_a_check_can_store_has_a_sentence():
    emitted = {
        "wide_basin", "all_defining_members_within_tolerance", "no_defining_member_not_judged",
        "geometry_declares_isotope_entry_is_protium", "no_conflict_found", "entry_declares_isotopes_not_judged",
        "no_geometry_not_judged",
        "no_stored_gibbs_values", "gibbs_point_identity_broken", "gibbs_point_identity_holds",
        "gibbs_point_identity_not_assessable", "check_failed", "check_refused_input", "check_engine_unavailable",
        "never_run",
        thermo_outlier.H298_DIFFERS, thermo_outlier.H298_WITHIN_TOLERANCE, thermo_outlier.NO_OTHER_VALUE,
        thermo_outlier.RECORD_NOT_CALCULATION_BACKED, thermo_outlier.RECORD_WITHOUT_H298,
        thermo_outlier.REFERENCE_NOT_STATED, thermo_outlier.TARGET_NOT_STATED,
        kinetics_outlier.RATE_DIFFERS, kinetics_outlier.RATE_WITHIN_FACTOR, kinetics_outlier.NO_OTHER_RATE,
        kinetics_outlier.NO_SHARED_TEMPERATURE, kinetics_outlier.RATE_NOT_EVALUABLE,
        kinetics_outlier.RECORD_NOT_CALCULATION_BACKED,
        *formation_0k_codes(),
    }
    assert emitted <= set(SCIENTIFIC_CHECK_MESSAGES)
    assert {spec.runner for specs in RECORD_CHECKS.values() for spec in specs} == {
        gibbs.RUNNER, isotope_identity.RUNNER, wide_basin.RUNNER, thermo_outlier.RUNNER, kinetics_outlier.RUNNER,
        formation_0k.RUNNER,
    }


@pytest.mark.parametrize(
    ("runner", "reason", "expected"),
    [
        (thermo_outlier.RUNNER, thermo_outlier.H298_DIFFERS, (O.finding, thermo_outlier.H298_DIFFERS)),
        (thermo_outlier.RUNNER, thermo_outlier.H298_WITHIN_TOLERANCE, (O.passed, thermo_outlier.H298_WITHIN_TOLERANCE)),
        (thermo_outlier.RUNNER, thermo_outlier.NO_OTHER_VALUE, (O.not_judged, thermo_outlier.NO_OTHER_VALUE)),
        (kinetics_outlier.RUNNER, kinetics_outlier.RATE_DIFFERS, (O.finding, kinetics_outlier.RATE_DIFFERS)),
        (kinetics_outlier.RUNNER, kinetics_outlier.RATE_WITHIN_FACTOR,
         (O.passed, kinetics_outlier.RATE_WITHIN_FACTOR)),
        (kinetics_outlier.RUNNER, kinetics_outlier.NO_SHARED_TEMPERATURE,
         (O.not_judged, kinetics_outlier.NO_SHARED_TEMPERATURE)),
    ],
)
def test_outcome_of_reads_the_summary_of_an_outlier_check(runner, reason, expected):
    detail = [{"part": "point", "reason": "ignored"}, {"part": "skipped", "ref": "x", "reason": "rejected"}]
    assert outcome_of(runner, [*detail, {"part": "summary", "reason": reason}]) == expected


def _entry_with_calculations(session, n: int):
    from tests.services.scientific_read._factories import (
        attach_geometry_atoms,
        attach_input_geometry,
        attach_output_geometry,
        make_calculation,
        make_geometry,
        make_species,
        make_species_entry,
    )

    entry = make_species_entry(session, make_species(session))
    for _ in range(n):
        calculation = make_calculation(session, species_entry_id=entry.id)
        for attach in (attach_input_geometry, attach_output_geometry):
            geometry = make_geometry(session, natoms=2)
            attach_geometry_atoms(session, geometry=geometry, symbols=["H", "H"], coords=[[0, 0, 0], [0, 0, 0.74]])
            attach(session, calculation=calculation, geometry=geometry)
    session.flush()
    return entry


def _statements_of_one_run(session, entry) -> int:
    from sqlalchemy import event

    statements = 0

    def _count(*args):
        nonlocal statements
        statements += 1

    session.expire_all()
    engine = session.connection().engine
    event.listen(engine, "before_cursor_execute", _count)
    try:
        run_record_checks(session, [(T.species_entry, entry.id)])
    finally:
        event.remove(engine, "before_cursor_execute", _count)
    return statements


def test_the_isotope_check_costs_the_same_statements_for_any_number_of_calculations(db_session):
    small = _entry_with_calculations(db_session, 1)
    large = _entry_with_calculations(db_session, 6)
    assert _statements_of_one_run(db_session, large) == _statements_of_one_run(db_session, small)
