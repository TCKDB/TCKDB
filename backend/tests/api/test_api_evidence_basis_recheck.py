"""The stored evidence basis follows output logs attached after the deposit."""

from __future__ import annotations

import base64

import pytest
from sqlalchemy import select, text

from app.db.models.common import EvidenceBasis, RecordReviewStatus, SubmissionRecordType
from app.db.models.record_review import RecordReview
from app.services.consistency.evidence_basis import STALE, compare_evidence_basis
from tests.api.artifact_urls import artifacts_url
from tests.api.test_api_statmech_upload import _freq_calc_payload, _sp_calc_payload, _statmech_payload

STATMECH = SubmissionRecordType.statmech
_LOG = " Entering Gaussian System, Link 0=g16\n Gaussian 16:  ES64L-G16RevC.01 3-Jul-2019\n # hf/sto-3g\n"


@pytest.fixture(autouse=True)
def _stub_store(monkeypatch):
    monkeypatch.setattr(
        "app.services.artifact_persistence.store_artifact",
        lambda content, sha256: f"s3://test-bucket/{sha256[:2]}/{sha256}",
    )


def _deposit_statmech(client) -> int:
    response = client.post(
        "/api/v1/uploads/statmech",
        json=_statmech_payload(
            species_entry={"smiles": "CO", "charge": 0, "multiplicity": 1},
            calculations=[
                {"key": "freq1", "calculation": _freq_calc_payload()},
                {"key": "sp1", "calculation": _sp_calc_payload()},
            ],
            source_calculations=[
                {"calculation_key": "freq1", "role": "freq"},
                {"calculation_key": "sp1", "role": "sp"},
            ],
        ),
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _source_calculations(db_session, statmech_id: int) -> dict[str, int]:
    rows = db_session.execute(
        text("SELECT role::text, calculation_id FROM statmech_source_calculation WHERE statmech_id = :s"),
        {"s": statmech_id},
    ).all()
    return dict(rows)


def _attach(client, calculation_id: int, *, kind: str = "output_log", filename: str = "late.log"):
    response = client.post(
        artifacts_url(client, calculation_id),
        json={"artifacts": [{"kind": kind, "filename": filename, "content_base64": base64.b64encode(_LOG.encode()).decode()}]},
    )
    assert response.status_code == 201, response.text
    return response


def _review(db_session, statmech_id: int) -> RecordReview:
    db_session.expire_all()
    return db_session.scalar(
        select(RecordReview).where(RecordReview.record_type == STATMECH, RecordReview.record_id == statmech_id)
    )


def _events(db_session, review: RecordReview) -> list[tuple]:
    return [
        tuple(row)
        for row in db_session.execute(
            text(
                "SELECT event_kind::text, from_status::text, to_status::text, details_json "
                "FROM record_review_event WHERE record_review_id = :r ORDER BY id"
            ),
            {"r": review.id},
        )
    ]


def test_logs_attached_after_a_statmech_deposit_raise_its_stored_basis(client, db_session) -> None:
    statmech_id = _deposit_statmech(client)
    calculations = _source_calculations(db_session, statmech_id)
    assert sorted(calculations) == ["freq", "sp"]
    deposited = _review(db_session, statmech_id)
    assert deposited.evidence_basis is EvidenceBasis.calculations
    deposited_at = deposited.basis_checked_at

    _attach(client, calculations["freq"])
    after_one = _review(db_session, statmech_id)
    assert after_one.evidence_basis is EvidenceBasis.calculations

    _attach(client, calculations["sp"])
    after_both = _review(db_session, statmech_id)
    assert after_both.evidence_basis is EvidenceBasis.calculations_with_outputs
    assert after_both.basis_checked_at >= after_one.basis_checked_at >= deposited_at
    assert after_both.status is RecordReviewStatus.not_reviewed
    assert _events(db_session, after_both) == [
        ("created", None, "not_reviewed", None),
        ("basis_change", None, None, {"from_basis": "calculations", "to_basis": "calculations_with_outputs"}),
    ]
    assert compare_evidence_basis(db_session).of_state(STALE) == []


def test_an_input_deck_attached_later_leaves_the_stored_basis(client, db_session) -> None:
    statmech_id = _deposit_statmech(client)
    for calculation_id in _source_calculations(db_session, statmech_id).values():
        _attach(client, calculation_id, kind="input", filename="late.gjf")

    review = _review(db_session, statmech_id)
    assert review.evidence_basis is EvidenceBasis.calculations
    assert [kind for kind, *_ in _events(db_session, review)] == ["created"]
