"""The review queue shows each record's deposit warnings and scientific-check results, and lists flagged records first.

Checks run when a deposit is stored and when an evidence recheck runs; a check that fails records ``not_run`` and never
fails the deposit.
"""

from __future__ import annotations

import pytest
from sqlalchemy import event, select
from tckdb_schemas.upload_warning import UploadWarning

from app.db.models.common import ScientificCheckOutcome, SubmissionRecordType
from app.db.models.record_machine_review import RecordMachineReviewRow
from app.db.models.submission import Submission
from app.schemas.reads.scientific_check_results import SCIENTIFIC_CHECK_MESSAGES
from app.services.consistency import gibbs as gibbs_module
from app.services.deposit_warnings import insert_record_warning
from app.services.machine_review.query import SCIENTIFIC_CHECK_PROVIDER
from app.services.record_review import ensure_record_review
from tests.services.scientific_read._factories import (
    bare,
    make_species,
    make_species_entry,
    make_thermo_scalar,
)

make_thermo_scalar = bare(make_thermo_scalar)

SECRET = "DEPOSITOR_SECRET_TEXT"
QUEUE = "/api/v1/record-reviews/queue"
_G_BROKEN = {"temperature_k": 500.0, "h_kj_mol": -50.0, "s_j_mol_k": 200.0, "g_kj_mol": -100.0}
_G_HOLDS = {"temperature_k": 500.0, "h_kj_mol": -50.0, "s_j_mol_k": 200.0, "g_kj_mol": -150.0}


_CONFORMER = {
    "species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2},
    "geometry": {"xyz_text": "1\nH atom\nH 0.0 0.0 0.0"},
    "calculation": {
        "type": "sp",
        "software_release": {"name": "Gaussian", "version": "16"},
        "level_of_theory": {"method": "B3LYP", "basis": "6-31G(d)"},
    },
    "label": "queue-signals",
}


def _thermo_payload(point: dict | None = None) -> dict:
    payload = {
        "enthalpy_reference_kind": "formation_298k",
        "species_entry": {"smiles": "C", "charge": 0, "multiplicity": 1},
        "scientific_origin": "computed",
        "h298_kj_mol": -74.6,
        "thermodynamic_target": {"kind": "equilibrium_ensemble"},
    }
    if point is not None:
        payload["points"] = [point]
    return payload


def _deposit_thermo(client, point: dict | None = None):
    response = client.post("/api/v1/uploads/thermo", json=_thermo_payload(point))
    assert response.status_code == 201, response.text
    return response.json()


def _records(client, **params) -> dict[tuple[str, int], dict]:
    response = client.get(QUEUE, params={"limit": 200, "include_reference": "true", **params})
    assert response.status_code == 200, response.text
    body = response.json()
    return {
        (r["record_type"], r["record_id"]): r
        for subject in [*body["subjects"], *(body["reference_subjects"] or [])]
        for r in subject["records"]
    }


def _rows(db_session, record_type: SubmissionRecordType, record_id: int, runner: str):
    return list(
        db_session.scalars(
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


def _check(record: dict, name: str) -> dict:
    (found,) = [c for c in record["scientific_checks"] if c["check"] == name]
    return found


def test_queue_item_shows_deposit_warning_and_check_finding(client, db_session, login_as, _api_curator_user):
    body = _deposit_thermo(client, _G_BROKEN)
    submission = db_session.get(Submission, body["submission_id"])
    warning = UploadWarning.from_code(
        field=f"species['{SECRET}'].thermo",
        code="level_of_theory_disagrees_with_artifact",
        context={
            "component": "method",
            "software": "molpro",
            "observed_in": "output_log",
            "depositor_supplied": {"declared_value": SECRET, "observed_value": SECRET},
        },
    )
    # The stored sentence can hold depositor text; the queue must render its own from the code.
    stored_message = f"The depositor wrote {SECRET}."
    assert insert_record_warning(
        db_session,
        submission_id=submission.id,
        record_type=SubmissionRecordType.thermo,
        record_id=body["id"],
        warning=warning.model_copy(update={"message": stored_message}),
        written_by=submission.created_by,
    )
    login_as(_api_curator_user)
    response = client.get(QUEUE, params={"limit": 200, "include_reference": "true"})
    assert response.status_code == 200, response.text
    assert SECRET not in response.text
    item = _records(client)[("thermo", body["id"])]

    ours = [w for w in item["deposit_warnings"] if w["code"] == "level_of_theory_disagrees_with_artifact"]
    assert [w["field"] for w in ours] == ["species[*].thermo"]
    assert set(ours[0]) == {"code", "message", "field", "register_entry"}
    assert ours[0]["message"] == warning.message
    assert ours[0]["message"] != stored_message
    gibbs = _check(item, "gibbs_self_consistency")
    assert gibbs["outcome"] == "finding"
    assert gibbs["code"] == "gibbs_point_identity_broken"
    assert gibbs["message"] == SCIENTIFIC_CHECK_MESSAGES["gibbs_point_identity_broken"]
    assert item["flagged"] is True


def test_a_record_whose_checks_hold_shows_them_as_passed(client, db_session, login_as, _api_curator_user):
    body = _deposit_thermo(client, _G_HOLDS)
    login_as(_api_curator_user)
    records = _records(client)
    item = records[("thermo", body["id"])]
    assert (_check(item, "gibbs_self_consistency")["outcome"], _check(item, "gibbs_self_consistency")["code"]) == (
        "passed",
        "gibbs_point_identity_holds",
    )
    assert item["flagged"] is bool(item["deposit_warnings"])
    # The thermo-only deposit has no geometry, so its species entry's isotope check judged nothing.
    entry = next(r for (kind, _), r in records.items() if kind == "species_entry")
    isotope = _check(entry, "isotope_identity_consistency")
    assert (isotope["outcome"], isotope["code"]) == ("not_judged", "no_geometry_not_judged")
    assert isotope["message"] == SCIENTIFIC_CHECK_MESSAGES["no_geometry_not_judged"]


def test_an_entry_with_a_geometry_shows_its_isotope_check_as_passed(client, db_session, login_as, _api_curator_user):
    response = client.post("/api/v1/uploads/conformers", json=_CONFORMER)
    assert response.status_code == 201, response.text
    login_as(_api_curator_user)
    entries = [r for (kind, _), r in _records(client).items() if kind == "species_entry"]
    outcomes = [(c["outcome"], c["code"]) for r in entries for c in r["scientific_checks"]
                if c["check"] == "isotope_identity_consistency"]
    assert outcomes == [("passed", "no_conflict_found")]


def test_a_record_whose_only_signal_is_an_evidence_gap_is_flagged(client, db_session, login_as, _api_curator_user):
    from tests.api.test_api_gapped_approval import _gapped_thermo

    login_as(_api_curator_user)
    thermo = _gapped_thermo(db_session)
    ensure_record_review(db_session, record_type=SubmissionRecordType.thermo, record_id=thermo.id)
    db_session.flush()
    item = _records(client)[("thermo", thermo.id)]
    assert [g["code"] for g in item["evidence_gaps"]] == ["thermo_target_not_stated"]
    assert item["deposit_warnings"] == []
    assert all(c["outcome"] not in ("finding",) for c in item["scientific_checks"])
    assert item["flagged"] is True


def test_an_applicable_check_with_no_row_reads_never_run(client, db_session, login_as, _api_curator_user):
    entry = make_species_entry(db_session, make_species(db_session))
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    from app.db.models.common import RecordReviewStatus
    from app.db.models.record_review import RecordReview
    from tests.services.scientific_read._backing import review_basis

    db_session.add(
        RecordReview(
            record_type=SubmissionRecordType.thermo,
            record_id=thermo.id,
            status=RecordReviewStatus.not_reviewed,
            **review_basis(db_session, SubmissionRecordType.thermo, thermo.id),
        )
    )
    db_session.flush()
    login_as(_api_curator_user)
    item = _records(client)[("thermo", thermo.id)]
    gibbs = _check(item, "gibbs_self_consistency")
    assert (gibbs["outcome"], gibbs["code"], gibbs["message"]) == (
        "not_run",
        "never_run",
        SCIENTIFIC_CHECK_MESSAGES["never_run"],
    )
    assert item["flagged"] is False


def test_checks_run_after_deposit(client, db_session):
    thermo = _deposit_thermo(client, _G_BROKEN)
    (row,) = _rows(db_session, SubmissionRecordType.thermo, thermo["id"], "gibbs_self_consistency")
    assert (row.check_outcome, row.check_code) == (ScientificCheckOutcome.finding, "gibbs_point_identity_broken")

    conformer = client.post("/api/v1/uploads/conformers", json=_CONFORMER)
    assert conformer.status_code == 201, conformer.text
    written = {
        (row.record_type.value, row.model): (row.check_outcome, row.check_code)
        for row in db_session.scalars(
            select(RecordMachineReviewRow).where(RecordMachineReviewRow.provider == SCIENTIFIC_CHECK_PROVIDER)
        )
    }
    models = {model for _, model in written}
    assert {
        "gibbs_self_consistency",
        "isotope_identity_consistency",
        "wide_basin_consistency",
        "thermo_outlier_comparison",
    } <= models
    assert all(outcome is not None and code is not None for outcome, code in written.values())


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (RuntimeError("boom"), "check_failed"),
        (ValueError("refused"), "check_refused_input"),
        (None, "check_engine_unavailable"),
    ],
)
def test_raising_check_records_not_run_and_deposit_succeeds(
    client, db_session, login_as, _api_curator_user, monkeypatch, failure, code
):
    if failure is None:
        from app.services.consistency.engine import ConfigurationError as failure_type

        failure = failure_type("no engine")

    def _raise(thermo):
        raise failure

    monkeypatch.setattr(gibbs_module, "compare_gibbs", _raise)

    body = _deposit_thermo(client, _G_BROKEN)
    (row,) = _rows(db_session, SubmissionRecordType.thermo, body["id"], "gibbs_self_consistency")
    assert (row.check_outcome, row.check_code) == (ScientificCheckOutcome.not_run, code)

    login_as(_api_curator_user)
    item = _records(client)[("thermo", body["id"])]
    gibbs = _check(item, "gibbs_self_consistency")
    assert (gibbs["outcome"], gibbs["code"]) == ("not_run", code)
    assert gibbs["message"] == SCIENTIFIC_CHECK_MESSAGES[code]
    assert item["flagged"] is bool(item["deposit_warnings"]), "a check that did not run is not a finding"


def _statement_count(client, db_session, **params) -> int:
    statements = 0
    engine = db_session.connection().engine

    def _before(conn, cursor, statement, parameters, context, executemany):
        nonlocal statements
        statements += 1

    event.listen(engine, "before_cursor_execute", _before)
    try:
        response = client.get(QUEUE, params={"limit": 200, **params})
        assert response.status_code == 200, response.text
    finally:
        event.remove(engine, "before_cursor_execute", _before)
    return statements


@pytest.mark.parametrize("order", ["default", "flagged_first"])
def test_queue_signals_do_not_cost_more_queries_for_a_longer_page(
    client, db_session, login_as, _api_curator_user, order
):
    from app.db.models.common import RecordReviewStatus
    from app.db.models.record_review import RecordReview
    from tests.services.scientific_read._backing import review_basis

    def _seed(n: int) -> None:
        for i in range(n):
            entry = make_species_entry(db_session, make_species(db_session))
            thermo = make_thermo_scalar(db_session, species_entry=entry, h298_kj_mol=-400.0 - i)
            db_session.add(
                RecordReview(
                    record_type=SubmissionRecordType.thermo,
                    record_id=thermo.id,
                    status=RecordReviewStatus.under_review,
                    **review_basis(db_session, SubmissionRecordType.thermo, thermo.id),
                )
            )
            db_session.flush()
            assert insert_record_warning(
                db_session,
                submission_id=None,
                record_type=SubmissionRecordType.thermo,
                record_id=thermo.id,
                warning=UploadWarning.from_code(
                    field="thermo", code="reaction_atom_map_absent", context=None
                ),
                written_by=None,
            )
            from app.services.consistency.record_checks import run_record_checks

            run_record_checks(db_session, [(SubmissionRecordType.thermo, thermo.id)])

    login_as(_api_curator_user)
    _seed(2)
    two = _statement_count(client, db_session, order=order)
    _seed(8)
    ten = _statement_count(client, db_session, order=order)
    assert ten == two, f"the queue cost {two} statements for 2 subjects and {ten} for 10"
    body = client.get(QUEUE, params={"limit": 200, "order": order}).json()
    records = [r for s in body["subjects"] for r in s["records"]]
    assert len(records) == 10 and all(r["deposit_warnings"] for r in records)


def test_the_order_option_is_refused_when_unknown(client, login_as, _api_curator_user):
    login_as(_api_curator_user)
    assert client.get(QUEUE, params={"order": "newest"}).status_code == 422


def _outlier_pair(db_session, *, method="wB97XD", basis="def2-TZVP", gap=30.0):
    """Two computed thermo records of one species entry ``gap`` kJ/mol apart, both under review."""
    from app.db.models.common import RecordReviewStatus
    from tests.services.scientific_read._factories import set_review
    from tests.services.test_thermo_outlier import _entry, _lot, _record

    entry = _entry(db_session)
    lot = _lot(db_session, method, basis)
    first = _record(db_session, entry, lot, -100.0)
    second = _record(db_session, entry, lot, -100.0 + gap)
    for thermo in (first, second):
        set_review(
            db_session,
            record_type=SubmissionRecordType.thermo,
            record_id=thermo.id,
            status=RecordReviewStatus.under_review,
        )
    return first, second


def test_thermo_outlier_reaches_queue_flagged(client, db_session, login_as, _api_curator_user):
    from app.services.consistency.record_checks import run_record_checks

    first, second = _outlier_pair(db_session)
    run_record_checks(db_session, [(SubmissionRecordType.thermo, second.id)])
    login_as(_api_curator_user)
    body = client.get(QUEUE, params={"limit": 200, "order": "flagged_first", "include_reference": "true"}).json()
    records = [r for s in [*body["subjects"], *(body["reference_subjects"] or [])] for r in s["records"]]
    item = next(r for r in records if (r["record_type"], r["record_id"]) == ("thermo", second.id))
    outlier = _check(item, "thermo_outlier_comparison")
    assert (outlier["outcome"], outlier["code"]) == ("finding", "h298_differs_from_other_calculations")
    assert "+30.0 kJ/mol" in outlier["message"]
    assert "25 kJ/mol" in outlier["message"]
    assert first.public_ref in outlier["message"]
    assert "DFT without bond corrections" in outlier["message"]
    assert item["flagged"] is True
    flagged_first = [r for r in records if r["flagged"]]
    assert records[: len(flagged_first)] == flagged_first and item in flagged_first
    # The earlier record was not re-run, so it still reads as never run.
    earlier = next(r for r in records if (r["record_type"], r["record_id"]) == ("thermo", first.id))
    assert _check(earlier, "thermo_outlier_comparison")["code"] == "never_run"


def test_kinetics_outlier_reaches_queue_flagged(client, db_session, login_as, _api_curator_user):
    from app.db.models.common import RecordReviewStatus
    from app.services.consistency.record_checks import run_record_checks
    from tests.services.scientific_read._factories import set_review
    from tests.services.test_kinetics_outlier import _rate, _reaction_entry

    entry = _reaction_entry(db_session)
    rates = [_rate(db_session, entry, a, tmin=1000.0, tmax=1000.0) for a in (1e10, 1e12)]
    for rate in rates:
        set_review(
            db_session,
            record_type=SubmissionRecordType.kinetics,
            record_id=rate.id,
            status=RecordReviewStatus.under_review,
        )
    run_record_checks(db_session, [(SubmissionRecordType.kinetics, rates[1].id)])
    login_as(_api_curator_user)
    item = _records(client)[("kinetics", rates[1].id)]
    outlier = _check(item, "kinetics_outlier_comparison")
    assert (outlier["outcome"], outlier["code"]) == ("finding", "rate_differs_from_other_calculations")
    assert "1000 K" in outlier["message"] and "limit x3.0" in outlier["message"]
    assert item["flagged"] is True


def test_outlier_message_holds_no_depositor_text(client, db_session, login_as, _api_curator_user):
    from app.db.models.common import EnergyCorrectionApplicationRole, EnergyCorrectionSchemeKind
    from app.services.consistency.record_checks import run_record_checks
    from tests.services.scientific_read._factories import make_applied_energy_correction, make_energy_correction_scheme

    first, second = _outlier_pair(db_session, method=f"{SECRET}-method", basis=SECRET)
    scheme = make_energy_correction_scheme(
        db_session, name=SECRET, kind=EnergyCorrectionSchemeKind.bac_petersson, note=SECRET
    )
    make_applied_energy_correction(
        db_session,
        target_species_entry=second.species_entry,
        scheme=scheme,
        application_role=EnergyCorrectionApplicationRole.bac_total,
        source_calculation=second.source_calculations[0].calculation,
        note=SECRET,
    )
    first.note = second.note = SECRET
    db_session.flush()
    run_record_checks(db_session, [(SubmissionRecordType.thermo, second.id)])
    login_as(_api_curator_user)
    response = client.get(QUEUE, params={"limit": 200, "include_reference": "true"})
    assert response.status_code == 200, response.text
    assert SECRET not in response.text
    item = _records(client)[("thermo", second.id)]
    assert _check(item, "thermo_outlier_comparison")["outcome"] == "finding"
    assert scheme.public_ref in _check(item, "thermo_outlier_comparison")["message"]
