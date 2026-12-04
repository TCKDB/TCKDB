"""How a reaction entry is written relative to a query when its two sides are one species.

A query that names species compares species, so an entry between two entries of one species (a Z to E
isomerisation) cannot be oriented by it: both lookup and search say ``same_species_different_entries``, never ``symmetric``.
``symmetric`` is for sides that are the same species entries (H + H2 = H2 + H). A query that names species entries by
public ref (``reactant_entry_refs`` / ``product_entry_refs``) is oriented at entry level.
"""

from __future__ import annotations

import pytest

from app.db.models.common import EntryOrientation, SpeciesEntryStateKind
from app.services.reaction_orientation import entry_sides
from tests.services.scientific_read._factories import (
    make_chem_reaction,
    make_kinetics,
    make_reaction_entry,
    make_species,
    make_species_entry,
    next_inchi_key,
)

_SEARCH = "/api/v1/scientific/reactions/search"
_LOOKUP = "/api/v1/lookup/reaction"
_BUTENE = "CC=CC"


def _isomerisation(db_session):
    """Z-but-2-ene to E-but-2-ene: one species, two entries, one reaction entry between them."""
    species = make_species(db_session, smiles=_BUTENE, inchi_key=next_inchi_key("EOZ"))
    z = make_species_entry(db_session, species, stereo_label="Z")
    e = make_species_entry(db_session, species, stereo_label="E")
    entry = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[species], products=[species]),
        reactant_entries=[z],
        product_entries=[e],
    )
    db_session.flush()
    return species, z, e, entry


def _search(client, **body) -> list[dict]:
    response = client.post(_SEARCH, json={"orientation": "any", "include_rejected": True, **body})
    assert response.status_code == 200, response.text[:600]
    return response.json()["records"]


def _lookup(client, **params) -> list[dict]:
    base = {"reactants": _BUTENE, "products": _BUTENE}
    response = client.get(_LOOKUP, params={**base, **params})
    assert response.status_code == 200, response.text[:600]
    return [r["summary"] for r in response.json()["results"] if r["resource_type"] == "reaction_entry"]


def test_a_z_to_e_entry_queried_by_species_reads_same_species_different_entries_on_lookup_and_search(client, db_session):
    _, z, e, entry = _isomerisation(db_session)
    own = entry_sides(entry, key=lambda p: p.species_entry_id)
    assert (own.consumes, own.produces, own.symmetric) == ((z.id,), (e.id,), False)

    (found,) = _lookup(client)
    assert found["orientation_vs_query"] == "same_species_different_entries"
    assert [(p["role"], p["species_entry_id"]) for p in found["participants"]] == [("reactant", z.id), ("product", e.id)]

    for body in ({"reactants": [_BUTENE], "products": [_BUTENE]}, {"reactants": [_BUTENE]}, {"products": [_BUTENE]}):
        (record,) = _search(client, **body)
        assert (record["reaction_entry_ref"], record["entry_orientation"]) == (entry.public_ref, "same_species_different_entries")


@pytest.mark.parametrize("orientation", ["as_queried", "opposite", "any"])
def test_same_species_different_entries_does_not_depend_on_the_orientation_asked_for(client, db_session, orientation):
    _isomerisation(db_session)
    (record,) = _search(client, reactants=[_BUTENE], products=[_BUTENE], orientation=orientation)
    assert record["entry_orientation"] == "same_species_different_entries"


def test_the_z_entry_ref_gives_as_queried_and_the_e_entry_ref_gives_opposite_on_search(client, db_session):
    _, z, e, entry = _isomerisation(db_session)
    cases = [
        ({"reactant_entry_refs": [z.public_ref]}, "as_queried"),
        ({"reactant_entry_refs": [e.public_ref]}, "opposite"),
        ({"product_entry_refs": [e.public_ref]}, "as_queried"),
        ({"product_entry_refs": [z.public_ref]}, "opposite"),
        ({"reactant_entry_refs": [z.public_ref], "product_entry_refs": [e.public_ref]}, "as_queried"),
        ({"reactant_entry_refs": [e.public_ref], "product_entry_refs": [z.public_ref]}, "opposite"),
        ({"reactants": [_BUTENE], "product_entry_refs": [e.public_ref]}, "as_queried"),
        ({"reactants": [_BUTENE], "product_entry_refs": [z.public_ref]}, "opposite"),
    ]
    for body, expected in cases:
        (record,) = _search(client, **body)
        assert (record["reaction_entry_ref"], record["entry_orientation"]) == (entry.public_ref, expected), body


def test_the_z_entry_ref_gives_as_queried_and_the_e_entry_ref_gives_opposite_on_lookup(client, db_session):
    _, z, e, _ = _isomerisation(db_session)
    for params, expected in (
        ({"reactant_entry_refs": z.public_ref}, "as_queried"),
        ({"reactant_entry_refs": e.public_ref}, "opposite"),
        ({"product_entry_refs": e.public_ref}, "as_queried"),
        ({"reactant_entry_refs": z.public_ref, "product_entry_refs": e.public_ref}, "as_queried"),
        ({"reactant_entry_refs": e.public_ref, "product_entry_refs": z.public_ref}, "opposite"),
    ):
        (found,) = _lookup(client, **params)
        assert found["orientation_vs_query"] == expected, params


def test_a_query_that_names_only_the_species_of_an_entry_ref_still_finds_it_by_that_ref_alone(client, db_session):
    _, z, _, entry = _isomerisation(db_session)
    (record,) = _search(client, reactant_entry_refs=[z.public_ref], orientation="as_queried")
    assert record["reaction_entry_ref"] == entry.public_ref


def test_an_entry_ref_that_names_no_entry_gives_an_empty_answer_on_search_and_on_lookup(client, db_session):
    _isomerisation(db_session)
    missing = "spe_doesnotexistdoesnotexist234567"
    assert _search(client, reactant_entry_refs=[missing]) == []
    assert _search(client, reactants=[_BUTENE], product_entry_refs=[missing]) == []
    for path in (_LOOKUP, _LOOKUP + "-kinetics"):
        empty = client.get(path, params={"reactants": _BUTENE, "products": _BUTENE, "reactant_entry_refs": missing})
        assert empty.status_code == 200, empty.text[:300]
        assert empty.json()["results"] == []


def test_a_named_entry_decides_only_the_entries_that_hold_it(client, db_session):
    species, z, e, entry = _isomerisation(db_session)
    other = make_species_entry(db_session, species, stereo_label="Z2")
    between_others = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[species], products=[species]),
        reactant_entries=[z],
        product_entries=[other],
    )
    db_session.flush()
    by_e = {r["reaction_entry_ref"]: r["entry_orientation"] for r in _search(client, reactant_entry_refs=[e.public_ref])}
    assert by_e == {entry.public_ref: "opposite"}
    by_z = {r["reaction_entry_ref"]: r["entry_orientation"] for r in _search(client, reactant_entry_refs=[z.public_ref])}
    assert by_z == {entry.public_ref: "as_queried", between_others.public_ref: "as_queried"}


def test_the_orientation_filter_uses_the_entry_level_reading_when_an_entry_is_named(client, db_session):
    _, z, e, entry = _isomerisation(db_session)
    assert _search(client, reactant_entry_refs=[e.public_ref], orientation="as_queried") == []
    (record,) = _search(client, reactant_entry_refs=[e.public_ref], orientation="opposite")
    assert (record["reaction_entry_ref"], record["entry_orientation"]) == (entry.public_ref, "opposite")
    (record,) = _search(client, reactant_entry_refs=[z.public_ref], orientation="as_queried")
    assert record["entry_orientation"] == "as_queried"
    assert _search(client, reactant_entry_refs=[z.public_ref], orientation="opposite") == []


def test_an_entry_named_on_both_sides_does_not_decide_the_way_round(client, db_session):
    ethanol = make_species(db_session, smiles="CCO", inchi_key=next_inchi_key("EOEt"))
    butene = make_species(db_session, smiles=_BUTENE, inchi_key=next_inchi_key("EOBu"))
    ethanol_entry = make_species_entry(db_session, ethanol)
    z, e = make_species_entry(db_session, butene, stereo_label="Z"), make_species_entry(db_session, butene, stereo_label="E")
    entry = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[ethanol, butene], products=[ethanol, butene]),
        reactant_entries=[ethanol_entry, z],
        product_entries=[ethanol_entry, e],
    )
    db_session.flush()
    (record,) = _search(client, reactant_entry_refs=[ethanol_entry.public_ref])
    assert (record["reaction_entry_ref"], record["entry_orientation"]) == (entry.public_ref, "same_species_different_entries")
    (found,) = _lookup(client, reactants="CCO.CC=CC".split("."), products="CCO.CC=CC".split("."),
                       reactant_entry_refs=ethanol_entry.public_ref)
    assert found["orientation_vs_query"] == "same_species_different_entries"
    (record,) = _search(client, reactant_entry_refs=[ethanol_entry.public_ref, e.public_ref])
    assert record["entry_orientation"] == "opposite"


def test_a_named_entry_is_counted_not_just_present(client, db_session):
    species = make_species(db_session, smiles=_BUTENE, inchi_key=next_inchi_key("EOCnt"))
    z, e = make_species_entry(db_session, species, stereo_label="Z"), make_species_entry(db_session, species, stereo_label="E")
    entry = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[species, species], products=[species, species]),
        reactant_entries=[z, e],
        product_entries=[z, z],
    )
    db_session.flush()
    (record,) = _search(client, reactant_entry_refs=[z.public_ref, z.public_ref])
    assert (record["reaction_entry_ref"], record["entry_orientation"]) == (entry.public_ref, "opposite")
    (record,) = _search(client, reactant_entry_refs=[z.public_ref, e.public_ref])
    assert record["entry_orientation"] == "as_queried"
    assert _search(client, reactant_entry_refs=[e.public_ref, e.public_ref]) == []


def test_a_ref_whose_species_is_not_among_the_smiles_of_its_side_is_refused(client, db_session):
    _, z, e, _ = _isomerisation(db_session)
    other = make_species(db_session, smiles="CCO", inchi_key=next_inchi_key("EOOth"))
    other_entry = make_species_entry(db_session, other)
    db_session.flush()
    for body in (
        {"reactants": ["CCO"], "reactant_entry_refs": [z.public_ref]},
        {"reactants": [_BUTENE], "products": [_BUTENE], "product_entry_refs": [other_entry.public_ref]},
    ):
        refused = client.post(_SEARCH, json=body)
        assert refused.status_code == 422, refused.text[:300]
        assert refused.json()["code"] == "species_entry_ref_contradicts_query"
        assert refused.json()["context"]["reason"] == "species_not_among_the_side"
    refused = client.get(
        _LOOKUP, params={"reactants": _BUTENE, "products": _BUTENE, "reactant_entry_refs": other_entry.public_ref}
    )
    assert refused.status_code == 422, refused.text[:300]
    assert refused.json()["code"] == "species_entry_ref_contradicts_query"


def test_more_refs_than_the_side_holds_is_refused_with_its_own_reason(client, db_session):
    _, z, e, _ = _isomerisation(db_session)
    body = {"reactants": [_BUTENE], "reactant_entry_refs": [z.public_ref, e.public_ref]}
    refused = client.post(_SEARCH, json=body)
    assert refused.status_code == 422, refused.text[:300]
    assert refused.json()["code"] == "species_entry_ref_contradicts_query"
    context = refused.json()["context"]
    assert context["reason"] == "more_refs_than_the_side_holds"
    assert (context["side"], context["species_entry_ref"]) == ("reactant", e.public_ref)
    refused = client.get(
        _LOOKUP,
        params={"reactants": _BUTENE, "products": _BUTENE, "reactant_entry_refs": [z.public_ref, e.public_ref]},
    )
    assert refused.status_code == 422, refused.text[:300]
    assert refused.json()["context"]["reason"] == "more_refs_than_the_side_holds"


def test_a_ref_that_is_on_no_entry_of_the_matched_reaction_is_refused(client, db_session):
    species, z, e, entry = _isomerisation(db_session)
    unused = make_species_entry(db_session, species, stereo_label="Z2")
    db_session.flush()
    refused = client.get(
        _LOOKUP, params={"reactants": _BUTENE, "products": _BUTENE, "reactant_entry_refs": unused.public_ref}
    )
    assert refused.status_code == 422, refused.text[:300]
    assert refused.json()["code"] == "species_entry_ref_contradicts_query"
    assert refused.json()["context"]["reason"] == "not_on_the_reaction"
    refused = client.post(_SEARCH, json={"reaction_entry_ref": entry.public_ref, "reactant_entry_refs": [unused.public_ref]})
    assert refused.status_code == 422, refused.text[:300]
    assert refused.json()["context"]["reason"] == "not_on_the_reaction"


def test_a_ref_beside_the_smiles_of_its_own_species_works_under_exact_match(client, db_session):
    _, z, e, entry = _isomerisation(db_session)
    (record,) = _search(client, reactants=[_BUTENE], products=[_BUTENE], reactant_entry_refs=[z.public_ref], match="exact")
    assert (record["reaction_entry_ref"], record["entry_orientation"]) == (entry.public_ref, "as_queried")
    (record,) = _search(
        client, reactants=[_BUTENE], products=[_BUTENE], reactant_entry_refs=[e.public_ref], match="exact"
    )
    assert record["entry_orientation"] == "opposite"


def test_kinetics_search_honours_entry_refs_like_reaction_search(client, db_session):
    species, z, e, entry = _isomerisation(db_session)
    other = make_species_entry(db_session, species, stereo_label="Z2")
    between_others = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[species], products=[species]),
        reactant_entries=[z],
        product_entries=[other],
    )
    make_kinetics(db_session, reaction_entry=entry)
    make_kinetics(db_session, reaction_entry=between_others)
    make_species(db_session, smiles="CCO", inchi_key=next_inchi_key("EOKi"))
    db_session.flush()

    def records(response):
        assert response.status_code == 200, response.text[:300]
        return {r["reaction"]["reaction_entry_ref"]: r["reaction"]["entry_orientation"] for r in response.json()["records"]}

    posted = client.post("/api/v1/scientific/kinetics/search", json={"include_rejected": True, "reactant_entry_refs": [e.public_ref]})
    assert records(posted) == {entry.public_ref: "opposite"}
    got = client.get("/api/v1/scientific/kinetics/search", params={"reactant_entry_refs": z.public_ref, "include_rejected": True})
    assert records(got) == {entry.public_ref: "as_queried", between_others.public_ref: "as_queried"}
    by_species = client.post("/api/v1/scientific/kinetics/search", json={"include_rejected": True, "reactants": [_BUTENE]})
    assert set(records(by_species).values()) == {"same_species_different_entries"}
    contradiction = client.post(
        "/api/v1/scientific/kinetics/search", json={"reactants": ["CCO"], "reactant_entry_refs": [z.public_ref]}
    )
    assert contradiction.status_code == 422
    assert contradiction.json()["code"] == "species_entry_ref_contradicts_query"


def test_the_missing_filter_refusal_lists_the_entry_refs(client):
    refused = client.post(_SEARCH, json={})
    assert refused.status_code == 422
    assert refused.json()["code"] == "missing_reaction_search_filter"
    assert "reactant_entry_refs" in refused.json()["detail"] and "product_entry_refs" in refused.json()["detail"]


def test_an_entry_between_two_entries_of_one_species_in_different_states_reads_same_species_different_entries(client, db_session):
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

    lookup = client.get(
        _LOOKUP,
        params={"reactants": "[H][H]", "products": "[H][H]", "reactant_multiplicities": 1, "product_multiplicities": 1},
    )
    assert lookup.status_code == 200, lookup.text[:400]
    (found,) = [r["summary"] for r in lookup.json()["results"] if r["resource_type"] == "reaction_entry"]
    assert found["orientation_vs_query"] == "same_species_different_entries"

    (record,) = _search(client, reactants=["[H][H]"], products=["[H][H]"])
    assert (record["reaction_entry_ref"], record["entry_orientation"]) == (entry.public_ref, "same_species_different_entries")
    (reactant,), (product,) = record["reactants"], record["products"]
    assert (reactant["species_entry_ref"], product["species_entry_ref"]) == (excited.public_ref, ground.public_ref)
    assert reactant["species_ref"] == product["species_ref"] == species.public_ref


def test_sides_that_are_the_same_species_entries_stay_symmetric(client, db_session):
    h = make_species(db_session, smiles="[H]", multiplicity=2, inchi_key=next_inchi_key("EOH"))
    h2 = make_species(db_session, smiles="[H][H]", multiplicity=1, inchi_key=next_inchi_key("EOH2"))
    h_entry, h2_entry = make_species_entry(db_session, h), make_species_entry(db_session, h2)
    entry = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[h, h2], products=[h2, h]),
        reactant_entries=[h_entry, h2_entry],
        product_entries=[h2_entry, h_entry],
    )
    db_session.flush()

    (record,) = _search(client, reactants=["[H]", "[H][H]"], products=["[H][H]", "[H]"])
    assert (record["reaction_entry_ref"], record["entry_orientation"]) == (entry.public_ref, "symmetric")
    (record,) = _search(client, reactant_entry_refs=[h_entry.public_ref])
    assert record["entry_orientation"] == "symmetric"
    (found,) = _lookup(
        client,
        reactants=["[H]", "[H][H]"],
        products=["[H][H]", "[H]"],
        reactant_multiplicities=[2, 1],
        product_multiplicities=[1, 2],
    )
    assert found["orientation_vs_query"] == "symmetric"


def test_an_ordinary_entry_is_oriented_as_before_by_species_and_by_entry_ref(client, db_session):
    a = make_species(db_session, smiles="CCO", inchi_key=next_inchi_key("EOA"))
    b = make_species(db_session, smiles="CC=O", inchi_key=next_inchi_key("EOB"))
    a_entry, b_entry = make_species_entry(db_session, a), make_species_entry(db_session, b)
    entry = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(db_session, reactants=[a], products=[b]),
        reactant_entries=[a_entry],
        product_entries=[b_entry],
    )
    db_session.flush()

    for body, expected in (
        ({"reactants": ["CCO"]}, "as_queried"),
        ({"reactants": ["CC=O"]}, "opposite"),
        ({"reactants": ["CCO"], "products": ["CC=O"]}, "as_queried"),
        ({"reactant_entry_refs": [a_entry.public_ref]}, "as_queried"),
        ({"reactant_entry_refs": [b_entry.public_ref]}, "opposite"),
        ({"reactant_entry_refs": [a_entry.public_ref], "product_entry_refs": [b_entry.public_ref]}, "as_queried"),
    ):
        (record,) = _search(client, **body)
        assert (record["reaction_entry_ref"], record["entry_orientation"]) == (entry.public_ref, expected), body

    (found,) = _lookup(client, reactants="CCO", products="CC=O")
    assert found["orientation_vs_query"] == "as_queried"
    (found,) = _lookup(client, reactants="CC=O", products="CCO")
    assert found["orientation_vs_query"] == "opposite"
    (found,) = _lookup(client, reactants="CCO", products="CC=O", reactant_entry_refs=a_entry.public_ref)
    assert found["orientation_vs_query"] == "as_queried"


def test_same_species_different_entries_is_a_declared_orientation():
    assert EntryOrientation.same_species_different_entries.value == "same_species_different_entries"
