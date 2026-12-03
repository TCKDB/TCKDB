"""A reaction merged into another keeps its public ref: the ref resolves to the survivor and the response says so."""

from __future__ import annotations

from app.db.models.reaction import ChemReaction, ReactionEntry

REACTIONS = "/api/v1/uploads/reactions"
SEARCH = "/api/v1/scientific/reactions/search"
_C2H6 = {"species_entry": {"smiles": "CC", "charge": 0, "multiplicity": 1}}
_CH3 = {"species_entry": {"smiles": "[CH3]", "charge": 0, "multiplicity": 2}}


def test_the_ref_of_a_merged_reaction_resolves_to_the_survivor_and_the_response_says_so(client, db_session):
    written = client.post(REACTIONS, json={"reactants": [_C2H6], "products": [_CH3, _CH3]})
    mirror = client.post(REACTIONS, json={"reactants": [_CH3, _CH3], "products": [_C2H6]})
    assert written.status_code == mirror.status_code == 201, mirror.text[:400]
    survivor = db_session.get(ChemReaction, written.json()["reaction_id"])
    assert mirror.json()["reaction_id"] == survivor.id
    # The row a merge leaves behind: its own ref, no entry, and the row that now stands for it.
    merged = ChemReaction(stoichiometry_hash="f" * 64, merged_into_chem_reaction_id=survivor.id)
    db_session.add(merged)
    db_session.flush()
    assert merged.public_ref.startswith("rxn_") and merged.public_ref != survivor.public_ref
    entry_refs = sorted(
        db_session.get(ReactionEntry, response.json()["id"]).public_ref for response in (written, mirror)
    )

    via_survivor = client.get(SEARCH, params={"reaction_ref": survivor.public_ref})
    via_merged = client.get(SEARCH, params={"reaction_ref": merged.public_ref})

    assert via_survivor.status_code == via_merged.status_code == 200, via_merged.text[:400]
    assert via_survivor.json()["request"]["merged_refs"] == {}
    assert via_merged.json()["request"]["merged_refs"] == {merged.public_ref: survivor.public_ref}
    for response in (via_survivor, via_merged):
        records = response.json()["records"]
        assert sorted(record["reaction_entry_ref"] for record in records) == entry_refs
        assert {record["reaction_ref"] for record in records} == {survivor.public_ref}
        assert sorted(record["equation"] for record in records) == ["CC = [CH3] + [CH3]", "[CH3] + [CH3] = CC"]
