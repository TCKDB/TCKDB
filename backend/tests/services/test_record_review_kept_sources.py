"""An approval keeps a replaced record that an approved record rests on, and reports it by public ref."""

from __future__ import annotations

from datetime import datetime, timezone

from app.db.models.calculation import Calculation
from app.db.models.common import RecordReviewStatus, SubmissionStatus
from app.services.record_review import RecordRef, bulk_set_record_review_status
from tests._approval_sources_world import T, approve_calculations, entry, review_status
from tests.services.scientific_read._backing import back_with_outputs
from tests.services.scientific_read._factories import attach_statmech_torsion, make_statmech, make_thermo_scalar
from tests.services.test_submission_approval_sources import _approve, _calculations_of, _submission


def _world(client, db_session, curator_id: int, uploader_id: int, *, with_thermo: bool = True):
    """An approved statmech A, a replacing statmech A' in an approved later submission, and a thermo citing A."""
    owner = entry(db_session)
    old_statmech = make_statmech(db_session, species_entry=owner)
    back_with_outputs(db_session, T.statmech, old_statmech.id)
    old = _submission(
        db_session, uploader_id, [(T.statmech, old_statmech.id), *_calculations_of(db_session, (T.statmech, old_statmech.id))]
    )
    assert _approve(client, db_session, old, curator_id).status_code == 200

    new_statmech = make_statmech(db_session, species_entry=owner)
    back_with_outputs(db_session, T.statmech, new_statmech.id)
    new = _submission(
        db_session,
        uploader_id,
        [(T.statmech, new_statmech.id), *_calculations_of(db_session, (T.statmech, new_statmech.id))],
        supersedes=old,
    )
    new.status = SubmissionStatus.approved
    new.approved_by = curator_id
    new.approved_at = datetime.now(timezone.utc).replace(tzinfo=None)
    records = [(T.statmech, new_statmech.id)]
    thermo = None
    if with_thermo:
        thermo = make_thermo_scalar(db_session, species_entry=owner, statmech_id=old_statmech.id)
        back_with_outputs(db_session, T.thermo, thermo.id)
        records.append((T.thermo, thermo.id))
    for record in records:
        approve_calculations(db_session, *record)
    db_session.flush()
    return old_statmech, new_statmech, thermo


def test_bulk_approval_keeps_a_replaced_record_a_cited_record_rests_on(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    actor = login_as(_api_curator_user)
    old_statmech, new_statmech, thermo = _world(client, db_session, _api_curator_user, _api_test_user)

    kept: list[dict[str, str]] = []
    bulk_set_record_review_status(
        db_session,
        targets=[RecordRef(T.statmech, new_statmech.id), RecordRef(T.thermo, thermo.id)],
        status=RecordReviewStatus.approved,
        actor=actor,
        kept_out=kept,
    )

    assert review_status(db_session, T.statmech, new_statmech.id) == "approved"
    assert review_status(db_session, T.thermo, thermo.id) == "approved"
    assert review_status(db_session, T.statmech, old_statmech.id) == "approved"
    assert kept == [{"record_type": "statmech", "record_ref": old_statmech.public_ref}]


def test_bulk_approval_deprecates_a_replaced_record_nothing_rests_on(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    actor = login_as(_api_curator_user)
    old_statmech, new_statmech, _thermo = _world(client, db_session, _api_curator_user, _api_test_user)

    kept: list[dict[str, str]] = []
    bulk_set_record_review_status(
        db_session,
        targets=[RecordRef(T.statmech, new_statmech.id)],
        status=RecordReviewStatus.approved,
        actor=actor,
        kept_out=kept,
    )

    assert review_status(db_session, T.statmech, old_statmech.id) == "deprecated"
    assert kept == []


def test_bulk_approval_reports_a_calculation_kept_by_a_torsion_scan_source(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    """A replaced record's calculation that only a torsion scan source of an approved record rests on stays approved."""
    actor = login_as(_api_curator_user)
    old_statmech, new_statmech, _ = _world(client, db_session, _api_curator_user, _api_test_user, with_thermo=False)
    scan_id = next(c for _, c in _calculations_of(db_session, (T.statmech, old_statmech.id)))
    scan = db_session.get(Calculation, scan_id)
    attach_statmech_torsion(db_session, statmech=new_statmech, source_scan_calculation=scan)
    assert review_status(db_session, T.calculation, scan_id) == "approved"

    kept: list[dict[str, str]] = []
    bulk_set_record_review_status(
        db_session,
        targets=[RecordRef(T.statmech, new_statmech.id)],
        status=RecordReviewStatus.approved,
        actor=actor,
        kept_out=kept,
    )

    assert review_status(db_session, T.statmech, old_statmech.id) == "deprecated"
    assert review_status(db_session, T.calculation, scan_id) == "approved"
    assert kept == [{"record_type": "calculation", "record_ref": scan.public_ref}]


def test_single_status_route_reports_no_kept_records_when_none_are(
    client, db_session, login_as, _api_curator_user, _api_test_user
) -> None:
    login_as(_api_curator_user)
    owner = entry(db_session)
    statmech = make_statmech(db_session, species_entry=owner)
    back_with_outputs(db_session, T.statmech, statmech.id)
    approve_calculations(db_session, T.statmech, statmech.id)

    response = client.patch(f"/api/v1/record-reviews/statmech/{statmech.id}", json={"status": "approved"})

    assert response.status_code == 200, response.text
    assert response.json()["superseded_records_kept"] == []
