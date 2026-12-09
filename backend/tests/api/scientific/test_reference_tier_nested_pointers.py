"""A shown record never names a reference-tier record, under either profile."""

from __future__ import annotations

import pytest

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from tests.services.scientific_read._factories import (
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    next_inchi_key,
    set_review,
)

BASE = "/api/v1/scientific"


@pytest.mark.parametrize("profile", ["exploratory", "curated"])
def test_a_thermo_does_not_point_at_a_reference_statmech(client, db_session, profile):
    """Kills: dropping the reference set from the ref guard's withheld refs."""
    entry = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("NPT")))
    reference_statmech = make_statmech(db_session, species_entry=entry, backed=False)
    thermo = make_thermo_scalar(db_session, species_entry=entry, statmech_id=reference_statmech.id)
    set_review(
        db_session, record_type=SubmissionRecordType.thermo, record_id=thermo.id, status=RecordReviewStatus.approved
    )
    response = client.get(f"{BASE}/species-entries/{entry.public_ref}/thermo?profile={profile}")
    assert response.status_code == 200, response.text
    assert thermo.public_ref in response.text
    assert reference_statmech.public_ref not in response.text


def test_the_pointer_is_named_when_the_statmech_is_scientific(client, db_session):
    """The control: the same shape with a calculation-backed statmech names it."""
    entry = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("NPU")))
    statmech = make_statmech(db_session, species_entry=entry)
    thermo = make_thermo_scalar(db_session, species_entry=entry, statmech_id=statmech.id)
    response = client.get(f"{BASE}/species-entries/{entry.public_ref}/thermo")
    assert thermo.public_ref in response.text
    assert statmech.public_ref in response.text
