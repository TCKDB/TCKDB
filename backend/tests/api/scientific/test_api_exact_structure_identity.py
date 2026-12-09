"""Exact structure search matches the species identity key and the drawn charge.

Covers the three surfaces with an exact mode: ``/species/browse`` (``mode=exact``),
``/species/structure-search`` (``mode=exact``) and the transition-state ``participant_smiles`` filter.
Rows are seeded through ``resolve_species_entry`` so each one carries the identity key production gives it.
"""

from __future__ import annotations

from urllib.parse import quote

import pytest

from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
from app.services.species_resolution import resolve_species_entry
from tests.services.scientific_read._factories import (
    make_chem_reaction,
    make_reaction_entry,
    make_transition_state,
    make_transition_state_entry,
)

BROWSE = "/api/v1/scientific/species/browse"
SEARCH = "/api/v1/scientific/species/structure-search"
TS_BROWSE = "/api/v1/scientific/transition-states/browse"
TS_SEARCH = "/api/v1/scientific/transition-states/search"


def _entry(db_session, smiles: str, *, charge: int = 0, multiplicity: int = 1):
    return resolve_species_entry(
        db_session, SpeciesEntryIdentityPayload(smiles=smiles, charge=charge, multiplicity=multiplicity)
    )


def _browse(client, smiles: str, **filters) -> set[str]:
    params = "&".join(f"{k}={v}" for k, v in filters.items())
    resp = client.get(f"{BROWSE}?mode=exact&query_smiles={quote(smiles, safe='')}&limit=200&include_without_data=true&{params}")
    assert resp.status_code == 200, resp.text
    return {r["species_ref"] for r in resp.json()["records"]}


def _search_get(client, smiles: str, **filters) -> set[str]:
    params = "&".join(f"{k}={v}" for k, v in filters.items())
    resp = client.get(f"{SEARCH}?mode=exact&query_smiles={quote(smiles, safe='')}&limit=200&{params}")
    assert resp.status_code == 200, resp.text
    return {r["species_ref"] for r in resp.json()["records"]}


def _search_post(client, smiles: str, **filters) -> set[str]:
    resp = client.post(SEARCH, json={"mode": "exact", "query_smiles": smiles, "limit": 200, **filters})
    assert resp.status_code == 200, resp.text
    return {r["species_ref"] for r in resp.json()["records"]}


SPECIES_SURFACES = [_browse, _search_get, _search_post]
SPECIES_IDS = ["browse", "search-get", "search-post"]


@pytest.mark.parametrize("find", SPECIES_SURFACES, ids=SPECIES_IDS)
@pytest.mark.parametrize(
    ("stored", "multiplicity", "drawn"),
    [
        ("[CH2]C(C)=O", 2, "C=C(C)[O]"),
        ("C=C(C)[O]", 2, "[CH2]C(C)=O"),
    ],
)
def test_a_resonance_drawing_finds_the_stored_species(db_session, client, find, stored, multiplicity, drawn):
    entry = _entry(db_session, stored, multiplicity=multiplicity)
    assert entry.species.public_ref in find(client, drawn)


@pytest.mark.parametrize("find", SPECIES_SURFACES, ids=SPECIES_IDS)
@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("NC=O", "N=CO"),
        ("O=c1cccc[nH]1", "Oc1ccccn1"),
        ("CC(C)=O", "C=C(C)O"),
    ],
)
def test_tautomers_do_not_match_each_other(db_session, client, find, first, second):
    a = _entry(db_session, first)
    b = _entry(db_session, second)
    assert a.species_id != b.species_id
    found_from_a = find(client, first)
    found_from_b = find(client, second)
    assert a.species.public_ref in found_from_a
    assert b.species.public_ref not in found_from_a
    assert b.species.public_ref in found_from_b
    assert a.species.public_ref not in found_from_b


@pytest.mark.parametrize("find", SPECIES_SURFACES, ids=SPECIES_IDS)
def test_the_drawn_charge_must_match(db_session, client, find):
    hydroxide = _entry(db_session, "[OH-]", charge=-1, multiplicity=1)
    radical = _entry(db_session, "[OH]", charge=0, multiplicity=2)
    assert hydroxide.species_id != radical.species_id

    from_anion = find(client, "[OH-]")
    assert hydroxide.species.public_ref in from_anion
    assert radical.species.public_ref not in from_anion

    from_radical = find(client, "[OH]")
    assert radical.species.public_ref in from_radical
    assert hydroxide.species.public_ref not in from_radical


@pytest.mark.parametrize("find", SPECIES_SURFACES, ids=SPECIES_IDS)
def test_every_multiplicity_matches_unless_one_is_requested(db_session, client, find):
    doublet = _entry(db_session, "[CH]", multiplicity=2)
    quartet = _entry(db_session, "[CH]", multiplicity=4)
    assert doublet.species_id != quartet.species_id

    both = find(client, "[CH]")
    assert {doublet.species.public_ref, quartet.species.public_ref} <= both

    only_quartet = find(client, "[CH]", multiplicity=4)
    assert quartet.species.public_ref in only_quartet
    assert doublet.species.public_ref not in only_quartet

    only_doublet = find(client, "[CH]", multiplicity=2)
    assert doublet.species.public_ref in only_doublet
    assert quartet.species.public_ref not in only_doublet


@pytest.mark.parametrize("find", [_search_get, _search_post], ids=["search-get", "search-post"])
def test_the_multiplicity_filter_is_echoed(db_session, client, find):
    _entry(db_session, "[CH]", multiplicity=2)
    if find is _search_get:
        resp = client.get(f"{SEARCH}?mode=exact&query_smiles=%5BCH%5D&multiplicity=2")
    else:
        resp = client.post(SEARCH, json={"mode": "exact", "query_smiles": "[CH]", "multiplicity": 2})
    assert resp.status_code == 200, resp.text
    assert resp.json()["request"]["filter"]["multiplicity"] == 2


def test_a_multiplicity_below_one_is_refused(client):
    assert client.get(f"{SEARCH}?mode=exact&query_smiles=C&multiplicity=0").status_code == 422
    assert client.post(SEARCH, json={"mode": "exact", "query_smiles": "C", "multiplicity": 0}).status_code == 422


def test_substructure_ignores_an_omitted_multiplicity(db_session, client):
    doublet = _entry(db_session, "[CH2]C(C)=O", multiplicity=2)
    resp = client.get(f"{SEARCH}?mode=substructure&query_smiles=CC&limit=200")
    assert resp.status_code == 200, resp.text
    assert doublet.species.public_ref in {r["species_ref"] for r in resp.json()["records"]}


def test_an_unparseable_exact_smiles_names_its_field(client):
    for url, field in (
        (f"{SEARCH}?mode=exact&query_smiles=C1CC", "query_smiles"),
        (f"{BROWSE}?mode=exact&query_smiles=C1CC", "query_smiles"),
        (f"{TS_BROWSE}?participant_smiles=C1CC", "participant_smiles"),
    ):
        resp = client.get(url)
        assert resp.status_code == 422, resp.text
        assert "invalid_structure_query" in resp.text
        assert field in resp.text
        assert "could not parse" in resp.text
        assert "SMILES alphabet" not in resp.text


@pytest.mark.parametrize("bad", ["*C", "CC%20O", "[CH65540]"])
def test_an_exact_smiles_outside_the_alphabet_is_refused_as_such(client, bad):
    for url, field in (
        (f"{SEARCH}?mode=exact&query_smiles={bad}", "query_smiles"),
        (f"{BROWSE}?mode=exact&query_smiles={bad}", "query_smiles"),
        (f"{TS_BROWSE}?participant_smiles={bad}", "participant_smiles"),
    ):
        resp = client.get(url)
        assert resp.status_code == 422, resp.text
        assert "invalid_structure_query" in resp.text
        assert field in resp.text
        assert "SMILES alphabet" in resp.text
        assert "could not parse" not in resp.text


# ---------------------------------------------------------------------------
# Transition-state participant_smiles
# ---------------------------------------------------------------------------


def _ts_with_reactant(db_session, reactant_smiles: str, *, charge: int = 0, multiplicity: int = 1, product: str = "CCCCCC"):
    reactant = _entry(db_session, reactant_smiles, charge=charge, multiplicity=multiplicity)
    other = _entry(db_session, product)
    reaction = make_chem_reaction(db_session, reactants=[reactant.species], products=[other.species])
    rxe = make_reaction_entry(db_session, reaction=reaction, reactant_entries=[reactant], product_entries=[other])
    ts = make_transition_state(db_session, reaction_entry=rxe, label="TS0")
    return make_transition_state_entry(db_session, transition_state=ts).public_ref


def _ts_refs(client, base: str, smiles: str) -> set[str]:
    resp = client.get(f"{base}?participant_smiles={quote(smiles, safe='')}&limit=200")
    assert resp.status_code == 200, resp.text
    return {r["transition_state_entry"]["transition_state_entry_ref"] for r in resp.json()["records"]}


@pytest.mark.parametrize("base", [TS_BROWSE, TS_SEARCH], ids=["ts-browse", "ts-search"])
@pytest.mark.parametrize(
    ("first", "second"),
    [("NC=O", "N=CO"), ("O=c1cccc[nH]1", "Oc1ccccn1"), ("CC(C)=O", "C=C(C)O")],
)
def test_participant_tautomers_do_not_match_each_other(db_session, client, base, first, second):
    ts_first = _ts_with_reactant(db_session, first)
    ts_second = _ts_with_reactant(db_session, second)
    found = _ts_refs(client, base, first)
    assert ts_first in found
    assert ts_second not in found


@pytest.mark.parametrize("base", [TS_BROWSE, TS_SEARCH], ids=["ts-browse", "ts-search"])
def test_participant_resonance_drawing_matches(db_session, client, base):
    ts = _ts_with_reactant(db_session, "[CH2]C(C)=O", multiplicity=2)
    assert ts in _ts_refs(client, base, "C=C(C)[O]")


@pytest.mark.parametrize("base", [TS_BROWSE, TS_SEARCH], ids=["ts-browse", "ts-search"])
def test_participant_charge_must_match(db_session, client, base):
    ts_anion = _ts_with_reactant(db_session, "[OH-]", charge=-1, multiplicity=1)
    ts_radical = _ts_with_reactant(db_session, "[OH]", multiplicity=2)
    from_anion = _ts_refs(client, base, "[OH-]")
    assert ts_anion in from_anion
    assert ts_radical not in from_anion
    from_radical = _ts_refs(client, base, "[OH]")
    assert ts_radical in from_radical
    assert ts_anion not in from_radical


@pytest.mark.parametrize("base", [TS_BROWSE, TS_SEARCH], ids=["ts-browse", "ts-search"])
def test_participant_matches_at_every_multiplicity(db_session, client, base):
    ts_doublet = _ts_with_reactant(db_session, "[CH]", multiplicity=2)
    ts_quartet = _ts_with_reactant(db_session, "[CH]", multiplicity=4, product="CCCCC")
    found = _ts_refs(client, base, "[CH]")
    assert {ts_doublet, ts_quartet} <= found
