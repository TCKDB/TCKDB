"""``include=thermo|statmech|transport|conformers`` names records by public ref, never by integer id."""

from __future__ import annotations

import pytest

from tests.api.scientific._integer_id_keys import integer_id_leaks
from tests.services.scientific_read._factories import (
    make_conformer_group,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    make_transport,
    next_inchi_key,
)

BASE = "/api/v1/scientific"
SUMMARIES = ("thermo_summary", "statmech_summary", "transport_summary", "conformers_summary")


@pytest.fixture
def entry_with_every_section(db_session):
    """An entry holding one record of each kind a section summary names."""
    entry = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("SECREF")))
    rows = {
        "thermo_summary": make_thermo_scalar(db_session, species_entry=entry),
        "statmech_summary": make_statmech(db_session, species_entry=entry),
        "transport_summary": make_transport(db_session, species_entry=entry),
        "conformers_summary": make_conformer_group(db_session, entry),
    }
    return entry, rows


def test_species_search_summaries_carry_no_integer_id(client, entry_with_every_section):
    """Kills: a section summary serving the integer primary keys of its records."""
    entry, _ = entry_with_every_section
    response = client.get(f"{BASE}/species/search", params={"species_entry_ref": entry.public_ref, "include": "all"})
    assert response.status_code == 200, response.text
    body = response.json()
    (entry_record,) = body["records"][0]["entries"]
    assert all(entry_record[name] is not None for name in SUMMARIES)
    assert integer_id_leaks(body) == []


def test_species_search_summaries_name_their_records_by_public_ref(client, entry_with_every_section):
    """Kills: a summary that is empty, or names a record by anything but its public ref."""
    entry, rows = entry_with_every_section
    response = client.get(f"{BASE}/species/search", params={"species_entry_ref": entry.public_ref, "include": "all"})
    assert response.status_code == 200, response.text
    (entry_record,) = response.json()["records"][0]["entries"]
    for name, row in rows.items():
        expected = {"refs": [row.public_ref]}
        if name == "conformers_summary":
            # Only the conformers section says how many constrained-only groups it left out.
            expected["constrained_groups_omitted"] = 0
        assert entry_record[name] == expected, name


def test_species_browse_with_include_all_carries_no_integer_id(client, entry_with_every_section):
    """Kills: the whole-corpus listing serving a record id under ``include=all``."""
    entry, _ = entry_with_every_section
    response = client.get(f"{BASE}/species/browse", params={"include": "all", "limit": 200})
    assert response.status_code == 200, response.text
    body = response.json()
    assert any(r["species_ref"] == entry.species.public_ref for r in body["records"])
    assert integer_id_leaks(body) == []
