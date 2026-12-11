"""A statmech record with torsions reads back on both legacy routes."""

from __future__ import annotations

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from tests.services.scientific_read._factories import (
    attach_statmech_torsion,
    make_species,
    make_species_entry,
    make_statmech,
    next_inchi_key,
    set_review,
)


def _statmech_with_torsions(db_session):
    entry = make_species_entry(
        db_session, make_species(db_session, smiles="CC", inchi_key=next_inchi_key("TOR"))
    )
    row = make_statmech(db_session, species_entry=entry)
    attach_statmech_torsion(db_session, statmech=row, torsion_index=1)
    attach_statmech_torsion(db_session, statmech=row, torsion_index=2, atoms=None)
    set_review(
        db_session,
        record_type=SubmissionRecordType.statmech,
        record_id=row.id,
        status=RecordReviewStatus.approved,
    )
    return entry, row


def _assert_torsions(torsions: list[dict]) -> None:
    assert [t["torsion_index"] for t in torsions] == [1, 2]
    assert [c["atom1_index"] for c in torsions[0]["coordinates"]] == [1]
    assert torsions[1]["coordinates"] == []


def test_the_statmech_list_route_reads_a_record_with_torsions(client, db_session):
    _, row = _statmech_with_torsions(db_session)
    response = client.get("/api/v1/statmech", params={"include_reference": "true"})
    assert response.status_code == 200, response.text
    (item,) = [i for i in response.json()["items"] if i["id"] == row.id]
    _assert_torsions(item["torsions"])


def test_the_statmech_detail_route_reads_a_record_with_torsions(client, db_session):
    _, row = _statmech_with_torsions(db_session)
    response = client.get(f"/api/v1/statmech/{row.id}")
    assert response.status_code == 200, response.text
    _assert_torsions(response.json()["torsions"])


def test_the_species_entry_statmech_route_reads_a_record_with_torsions(client, db_session):
    entry, _ = _statmech_with_torsions(db_session)
    response = client.get(f"/api/v1/species-entries/{entry.id}/statmech")
    assert response.status_code == 200, response.text
    (item,) = response.json()
    _assert_torsions(item["torsions"])
