"""Availability facets and counts leave reference-tier records out, under both profiles."""

from __future__ import annotations

import pytest

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from tests.services.scientific_read._factories import (
    make_chem_reaction,
    make_kinetics,
    make_reaction_entry,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    make_transition_state,
    make_transport,
    next_inchi_key,
    set_review,
)
from tests.services.scientific_read._reference_world import build_reference_world

BASE = "/api/v1/scientific"
APPROVED = RecordReviewStatus.approved
R = SubmissionRecordType
PROFILES = ["exploratory", "curated"]


def _reference_only_entry(session):
    """A species entry whose thermo, statmech and transport are all reference tier."""
    species = make_species(session, inchi_key=next_inchi_key("RFA"))
    entry = make_species_entry(session, species)
    make_thermo_scalar(session, species_entry=entry, backed=False)
    make_statmech(session, species_entry=entry, backed=False)
    make_transport(session, species_entry=entry, backed=False)
    set_review(session, record_type=R.species, record_id=species.id, status=APPROVED)
    set_review(session, record_type=R.species_entry, record_id=entry.id, status=APPROVED)
    return entry


@pytest.mark.parametrize("profile", PROFILES)
def test_a_species_entry_with_only_reference_records_reports_none_available(client, db_session, profile):
    """Kills: has_thermo / has_statmech / has_transport counting reference records."""
    entry = _reference_only_entry(db_session)
    response = client.get(
        f"{BASE}/species/search",
        params={"species_entry_ref": entry.public_ref, "include": "thermo,statmech,transport", "profile": profile},
    )
    assert response.status_code == 200, response.text
    (record,) = response.json()["records"]
    (entry_record,) = record["entries"]
    availability = entry_record["availability"]
    assert (availability["has_thermo"], availability["has_statmech"], availability["has_transport"]) == (False,) * 3
    assert entry_record["thermo_summary"]["refs"] == []


@pytest.mark.parametrize("profile", PROFILES)
def test_a_reaction_entry_with_only_reference_kinetics_reports_none(client, db_session, profile):
    """Kills: has_kinetics and kinetics_count counting reference records."""
    world = build_reference_world(db_session)
    reactant = make_species(db_session, inchi_key=next_inchi_key("RFR"))
    product = make_species(db_session, inchi_key=next_inchi_key("RFP"))
    reactant_entry = make_species_entry(db_session, reactant)
    product_entry = make_species_entry(db_session, product)
    chem = make_chem_reaction(db_session, reactants=[reactant], products=[product])
    reaction_entry = make_reaction_entry(
        db_session, reaction=chem, reactant_entries=[reactant_entry], product_entries=[product_entry]
    )
    make_kinetics(db_session, reaction_entry=reaction_entry, backed=False)
    make_transition_state(db_session, reaction_entry=reaction_entry)  # an entry with one is not reference-only
    for record_type, record_id in (
        (R.species, reactant.id), (R.species, product.id), (R.species_entry, reactant_entry.id),
        (R.species_entry, product_entry.id), (R.reaction, chem.id), (R.reaction_entry, reaction_entry.id),
    ):
        set_review(db_session, record_type=record_type, record_id=record_id, status=APPROVED)
    response = client.get(f"{BASE}/reactions/browse", params={"limit": 100, "profile": profile})
    assert response.status_code == 200, response.text
    rows = {r["reaction_entry_ref"]: r["availability"] for r in response.json()["records"]}
    availability = rows[reaction_entry.public_ref]
    assert availability["has_kinetics"] is False
    assert availability["kinetics_count"] == 0
    # The world's reaction entry holds one scientific and one reference fit: only the scientific one is counted.
    if profile == "exploratory":
        assert rows[world.extra["reaction_entry"].public_ref]["kinetics_count"] == 1


@pytest.mark.parametrize("profile", PROFILES)
def test_a_network_counts_leave_out_reference_solves_and_their_fits(client, db_session, profile):
    """Kills: solve_count and kinetics_count counting a reference solve or the fits of one."""
    world = build_reference_world(db_session)
    network = world.extra["network"]
    set_review(db_session, record_type=R.network, record_id=network.id, status=APPROVED)
    set_review(db_session, record_type=R.network_solve, record_id=world.records["nsolve_s"].id, status=APPROVED)
    response = client.get(f"{BASE}/networks/{network.public_ref}", params={"profile": profile})
    assert response.status_code == 200, response.text
    evidence = response.json()["record"]["evidence_summary"]
    assert evidence["solve_count"] == 1
    assert evidence["kinetics_count"] == 1
