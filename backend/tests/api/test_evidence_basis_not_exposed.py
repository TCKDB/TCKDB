"""The stored evidence basis is named only where a record is listed as reference tier, and on a refused or skipped approval."""

from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import select

from app.db.models.common import EvidenceBasis, SubmissionRecordType
from app.db.models.record_review import RecordReview
from tests.api.test_api_statmech_upload import _freq_calc_payload, _sp_calc_payload, _statmech_payload

_GOLDEN = Path(__file__).parent / "golden" / "openapi.json"

#: Column names and the enum values no other vocabulary shares.
_TOKENS = ("evidence_basis", "basis_checked_at", "calculations_with_outputs", "partial_calculations")


def _named(text: str) -> list[str]:
    return [token for token in _TOKENS if token in text]


#: The response models that name the basis besides the reference items: the reads of a submission, shown to its
#: depositor and to curators, on a record its approval left as it was and on its record links.
_NAMING_MODELS = [
    "EvidenceBasis",
    "SubmissionDetailRead",
    "SubmissionRecordAwaitingApprovalRead",
    "SubmissionRecordLinkRead",
    "SubmissionUnapprovedRecordRead",
]


def _naming_models(document: dict) -> list[str]:
    return sorted(name for name, schema in document["components"]["schemas"].items() if _named(json.dumps(schema)))


def _reference_items(document: dict) -> list[str]:
    """The item models of a reference list: they state their record's tier next to its basis."""
    return sorted(
        name
        for name, schema in document["components"]["schemas"].items()
        if {"tier", "evidence_basis"} <= set(schema.get("properties", {}))
    )


def test_the_openapi_document_and_its_golden_name_the_basis_only_on_submission_reads_and_reference_items(client) -> None:
    live = client.get("/openapi.json")
    assert live.status_code == 200
    for document in (live.json(), json.loads(_GOLDEN.read_text())):
        assert len(document["paths"]) > 100
        assert _named(json.dumps(document["paths"])) == []
        items = _reference_items(document)
        assert items, "no reference item model states its evidence basis"
        assert _naming_models(document) == sorted([*_NAMING_MODELS, *items])
        assert all(name.startswith(("Reference", "LookupReference")) for name in items), items


def test_no_response_about_a_stamped_record_carries_the_basis(
    client, db_session, login_as, _api_curator_user
) -> None:
    deposit = client.post(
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
    assert deposit.status_code == 201, deposit.text
    statmech_id = deposit.json()["id"]
    review = db_session.scalar(
        select(RecordReview).where(
            RecordReview.record_type == SubmissionRecordType.statmech, RecordReview.record_id == statmech_id
        )
    )
    assert review.evidence_basis is EvidenceBasis.calculations

    reads = [
        f"/api/v1/statmech/{statmech_id}?include_reference=true",
        f"/api/v1/record-reviews/statmech/{statmech_id}",
        "/api/v1/record-reviews?record_type=statmech",
        "/api/v1/record-reviews/queue",
        "/api/v1/record-reviews/queue?include_reference=true",
        f"/api/v1/submissions/{deposit.json()['submission_id']}",
    ]
    assert _named(deposit.text) == []
    login_as(_api_curator_user)
    for path in reads:
        response = client.get(path)
        assert response.status_code == 200, (path, response.text[:300])
        assert json.loads(response.text)
        assert _named(response.text) == [], path
