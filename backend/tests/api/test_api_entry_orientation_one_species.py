"""An entry between two entries of one species is compared with a query species by species.

A query names species, so it cannot tell such an entry's two sides apart: lookup and search both read it as
``symmetric``, although the entry's own sides differ. This pins that reading.
"""

from __future__ import annotations

from app.db.models.common import SpeciesEntryStateKind
from app.services.reaction_orientation import entry_sides
from tests.services.scientific_read._factories import (
    make_chem_reaction,
    make_reaction_entry,
    make_species,
    make_species_entry,
    next_inchi_key,
)


def test_an_entry_between_two_entries_of_one_species_reads_symmetric_on_lookup_and_search(client, db_session):
    species = make_species(db_session, smiles="[H][H]", multiplicity=1, inchi_key=next_inchi_key("EOS"))
    ground = make_species_entry(db_session, species)
    excited = make_species_entry(
        db_session, species, electronic_state_kind=SpeciesEntryStateKind.excited, electronic_state_label="B"
    )
    entry = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[species], products=[species]),
        reactant_entries=[excited],
        product_entries=[ground],
    )
    db_session.flush()
    # The entry's own sides differ: only the species-level comparison is symmetric.
    own = entry_sides(entry, key=lambda p: p.species_entry_id)
    assert (own.consumes, own.produces, own.symmetric) == ((excited.id,), (ground.id,), False)

    lookup = client.get(
        "/api/v1/lookup/reaction",
        params={"reactants": "[H][H]", "products": "[H][H]", "reactant_multiplicities": 1, "product_multiplicities": 1},
    )
    assert lookup.status_code == 200, lookup.text[:400]
    (found,) = [r["summary"] for r in lookup.json()["results"] if r["resource_type"] == "reaction_entry"]
    assert found["orientation_vs_query"] == "symmetric"
    assert [(p["role"], p["species_entry_id"]) for p in found["participants"]] == [
        ("reactant", excited.id),
        ("product", ground.id),
    ]

    search = client.post(
        "/api/v1/scientific/reactions/search",
        json={"reactants": ["[H][H]"], "products": ["[H][H]"], "orientation": "any", "include_rejected": True},
    )
    assert search.status_code == 200, search.text[:400]
    (record,) = search.json()["records"]
    assert (record["reaction_entry_ref"], record["entry_orientation"]) == (entry.public_ref, "symmetric")
    # The two participants are different entries of one species, and the record says so.
    (reactant,), (product,) = record["reactants"], record["products"]
    assert (reactant["species_entry_ref"], product["species_entry_ref"]) == (excited.public_ref, ground.public_ref)
    assert reactant["species_ref"] == product["species_ref"] == species.public_ref
