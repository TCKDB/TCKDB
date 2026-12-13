"""What the site relies on to open a rejected or deprecated record from a link.

A lookup by ref under the default profile leaves a rejected or deprecated record out and counts it in
``request.hidden_by_default``; the same lookup with the matching include flag returns it with its review status and note.
The detail-by-ref routes the site's other pages use return such a record without a flag.
"""

from __future__ import annotations

from app.db.models.common import CalculationType, RecordReviewStatus, SubmissionRecordType
from tests.services.scientific_read._factories import (
    make_calculation,
    make_chem_reaction,
    make_reaction_entry,
    make_species,
    make_species_entry,
    next_inchi_key,
    set_review,
)

BASE = "/api/v1/scientific"
S = RecordReviewStatus


def _entry_review(db_session, entry, status, note=None):
    set_review(
        db_session, record_type=SubmissionRecordType.species_entry, record_id=entry.id, status=status, note=note,
        store_energy=False,
    )


def test_a_rejected_entry_is_counted_by_default_and_returned_when_lifted(client, db_session):
    species = make_species(db_session, smiles="CCO", inchi_key=next_inchi_key("HLC"))
    entry = make_species_entry(db_session, species)
    _entry_review(db_session, entry, S.rejected, note="Wrong spin state.")

    default = client.get(f"{BASE}/species/search", params={"species_entry_ref": entry.public_ref}).json()
    assert [e for r in default["records"] for e in r["entries"]] == []
    assert default["request"]["hidden_by_default"]["counts"] == {"rejected": 1, "deprecated": 0}

    lifted = client.get(
        f"{BASE}/species/search", params={"species_entry_ref": entry.public_ref, "include_rejected": "true"}
    ).json()
    [found] = [e for r in lifted["records"] for e in r["entries"] if e["species_entry_ref"] == entry.public_ref]
    assert found["review"]["status"] == "rejected"
    assert found["review"]["note"] == "Wrong spin state."


def test_a_molecule_whose_only_entry_is_rejected_is_served_with_no_entries_and_counted(client, db_session):
    species = make_species(db_session, smiles="CCO", inchi_key=next_inchi_key("HLM"))
    entry = make_species_entry(db_session, species)
    _entry_review(db_session, entry, S.rejected)

    default = client.get(f"{BASE}/species/search", params={"species_ref": species.public_ref, "limit": 1}).json()
    [record] = default["records"]
    assert record["species_ref"] == species.public_ref
    assert record["entries"] == []
    assert default["request"]["hidden_by_default"]["counts"] == {"rejected": 1, "deprecated": 0}

    lifted = client.get(
        f"{BASE}/species/search", params={"species_ref": species.public_ref, "limit": 1, "include_rejected": "true"}
    ).json()
    assert [e["species_entry_ref"] for e in lifted["records"][0]["entries"]] == [entry.public_ref]


def test_a_deprecated_entry_beside_a_sibling_is_found_by_its_own_ref_with_the_flag(client, db_session):
    species = make_species(db_session, smiles="CCO", inchi_key=next_inchi_key("HLS"))
    hidden = make_species_entry(db_session, species)
    make_species_entry(db_session, species)
    _entry_review(db_session, hidden, S.deprecated)

    by_ref = client.get(f"{BASE}/species/search", params={"species_entry_ref": hidden.public_ref}).json()
    assert [e for r in by_ref["records"] for e in r["entries"]] == []
    assert by_ref["request"]["hidden_by_default"]["counts"] == {"rejected": 0, "deprecated": 1}

    lifted = client.get(
        f"{BASE}/species/search", params={"species_entry_ref": hidden.public_ref, "include_deprecated": "true"}
    ).json()
    assert [e["species_entry_ref"] for r in lifted["records"] for e in r["entries"]] == [hidden.public_ref]


def test_a_reaction_whose_entries_are_all_deprecated_is_counted_and_returned_when_lifted(client, db_session):
    reactant = make_species(db_session, smiles="CC", inchi_key=next_inchi_key("HLR"))
    product = make_species(db_session, smiles="CCC", inchi_key=next_inchi_key("HLP"))
    chem = make_chem_reaction(db_session, reactants=[reactant], products=[product])
    product_entry = make_species_entry(db_session, product)
    entries = [
        make_reaction_entry(
            db_session, reaction=chem, reactant_entries=[make_species_entry(db_session, reactant, stereo_label=f"r{i}")],
            product_entries=[product_entry],
        )
        for i in range(2)
    ]
    for entry in entries:
        set_review(
            db_session, record_type=SubmissionRecordType.reaction_entry, record_id=entry.id, status=S.deprecated,
            store_energy=False,
        )

    default = client.get(f"{BASE}/reactions/search", params={"reaction_ref": chem.public_ref}).json()
    assert default["records"] == []
    assert default["request"]["hidden_by_default"]["counts"] == {"rejected": 0, "deprecated": 2}

    lifted = client.get(
        f"{BASE}/reactions/search", params={"reaction_ref": chem.public_ref, "include_deprecated": "true"}
    ).json()
    assert {r["reaction_entry_ref"] for r in lifted["records"]} == {e.public_ref for e in entries}


def test_a_rejected_calculation_is_served_by_ref_without_a_flag(client, db_session):
    species = make_species(db_session, smiles="C=O", inchi_key=next_inchi_key("HLK"))
    entry = make_species_entry(db_session, species)
    calc = make_calculation(db_session, type=CalculationType.sp, species_entry_id=entry.id)
    set_review(
        db_session, record_type=SubmissionRecordType.calculation, record_id=calc.id, status=S.rejected, store_energy=False
    )

    response = client.get(f"{BASE}/calculations/{calc.public_ref}")
    assert response.status_code == 200
    assert response.json()["record"]["calculation"]["review"]["status"] == "rejected"
