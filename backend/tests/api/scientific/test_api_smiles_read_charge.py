"""SMILES reads match the species identity key and the charge the SMILES draws.

Covers ``GET /species``, ``/scientific/species/search``, ``/scientific/thermo/search``,
``/scientific/species-calculations/search`` and reaction search/browse. Rows are seeded through
``resolve_species_entry`` so each one carries the identity key production gives it.
"""

from __future__ import annotations

from urllib.parse import quote

import pytest

from app.db.models.common import CalculationType
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
from app.services.species_resolution import resolve_species_entry
from tests.services.scientific_read._factories import (
    make_calculation,
    make_chem_reaction,
    make_reaction_entry,
    make_thermo_scalar,
    unique_smiles,
)

SPECIES_LIST = "/api/v1/species"
SPECIES_SEARCH = "/api/v1/scientific/species/search"
THERMO_SEARCH = "/api/v1/scientific/thermo/search"
CALC_SEARCH = "/api/v1/scientific/species-calculations/search"
REACTION_SEARCH = "/api/v1/scientific/reactions/search"
REACTION_BROWSE = "/api/v1/scientific/reactions/browse"


_SESSION: list = []


@pytest.fixture(autouse=True)
def _bind_session(db_session):
    _SESSION[:] = [db_session]
    yield
    _SESSION.clear()


def _entry(db_session, smiles: str, *, charge: int = 0, multiplicity: int = 1):
    return resolve_species_entry(
        db_session, SpeciesEntryIdentityPayload(smiles=smiles, charge=charge, multiplicity=multiplicity)
    )


def _qs(smiles: str, **filters) -> str:
    extra = "".join(f"&{k}={v}" for k, v in filters.items())
    return f"smiles={quote(smiles, safe='')}&limit=200{extra}"


def _list_refs(client, smiles: str, **filters) -> set[str]:
    from app.db.models.species import Species

    resp = client.get(f"{SPECIES_LIST}?{_qs(smiles, **filters)}")
    assert resp.status_code == 200, resp.text
    ids = {r["id"] for r in resp.json()["items"]}
    return {s.public_ref for s in _SESSION[0].query(Species).filter(Species.id.in_(ids))} if ids else set()


def _search_get(client, smiles: str, **filters) -> set[str]:
    resp = client.get(f"{SPECIES_SEARCH}?{_qs(smiles, **filters)}")
    assert resp.status_code == 200, resp.text
    return {r["species_ref"] for r in resp.json()["records"]}


def _thermo(client, method: str, smiles: str, **filters) -> set[str]:
    if method == "get":
        resp = client.get(f"{THERMO_SEARCH}?{_qs(smiles, **filters)}")
    else:
        resp = client.post(THERMO_SEARCH, json={"smiles": smiles, "limit": 200, **filters})
    assert resp.status_code == 200, resp.text
    return {r["species"]["species_ref"] for r in resp.json()["records"]}


def _thermo_get(client, smiles: str, **filters) -> set[str]:
    return _thermo(client, "get", smiles, **filters)


def _thermo_post(client, smiles: str, **filters) -> set[str]:
    return _thermo(client, "post", smiles, **filters)


def _calcs(client, smiles: str, **filters) -> set[str]:
    resp = client.get(f"{CALC_SEARCH}?{_qs(smiles, **filters)}")
    assert resp.status_code == 200, resp.text
    return {r["species"]["species_ref"] for r in resp.json()["records"]}


# Surfaces that list species directly, and those that list records scoped to a species.
SPECIES_SURFACES = [_list_refs, _search_get]
SPECIES_IDS = ["list", "search-get"]
RECORD_SURFACES = [_thermo_get, _thermo_post, _calcs]
RECORD_IDS = ["thermo-get", "thermo-post", "calculations"]


def _seed_records(db_session, entry) -> None:
    make_thermo_scalar(db_session, species_entry=entry)
    make_calculation(db_session, type=CalculationType.sp, species_entry_id=entry.id)


@pytest.mark.parametrize("find", SPECIES_SURFACES, ids=SPECIES_IDS)
def test_the_drawn_charge_must_match_on_species_reads(db_session, client, find):
    hydroxide = _entry(db_session, "[OH-]", charge=-1)
    radical = _entry(db_session, "[OH]", multiplicity=2)
    assert hydroxide.species_id != radical.species_id

    from_anion = find(client, "[OH-]")
    assert hydroxide.species.public_ref in from_anion
    assert radical.species.public_ref not in from_anion

    from_radical = find(client, "[OH]")
    assert radical.species.public_ref in from_radical
    assert hydroxide.species.public_ref not in from_radical


@pytest.mark.parametrize("find", RECORD_SURFACES, ids=RECORD_IDS)
def test_the_drawn_charge_must_match_on_record_reads(db_session, client, find):
    hydroxide = _entry(db_session, "[OH-]", charge=-1)
    radical = _entry(db_session, "[OH]", multiplicity=2)
    _seed_records(db_session, hydroxide)
    _seed_records(db_session, radical)

    from_anion = find(client, "[OH-]")
    assert hydroxide.species.public_ref in from_anion
    assert radical.species.public_ref not in from_anion

    from_radical = find(client, "[OH]")
    assert radical.species.public_ref in from_radical
    assert hydroxide.species.public_ref not in from_radical


@pytest.mark.parametrize("find", SPECIES_SURFACES, ids=SPECIES_IDS)
def test_a_cation_does_not_find_the_neutral_species(db_session, client, find):
    cation = _entry(db_session, "[CH3+]", charge=1)
    radical = _entry(db_session, "[CH3]", multiplicity=2)
    assert cation.species_id != radical.species_id

    from_cation = find(client, "[CH3+]")
    assert cation.species.public_ref in from_cation
    assert radical.species.public_ref not in from_cation

    from_radical = find(client, "[CH3]")
    assert radical.species.public_ref in from_radical
    assert cation.species.public_ref not in from_radical


@pytest.mark.parametrize("find", SPECIES_SURFACES, ids=SPECIES_IDS)
@pytest.mark.parametrize(
    ("stored", "charge", "multiplicity", "drawn"),
    [
        ("[CH2]C(C)=O", 0, 2, "C=C(C)[O]"),
        ("CC(C)=[OH+]", 1, 1, "C[C+](C)O"),
        ("C[C+](C)O", 1, 1, "CC(C)=[OH+]"),
    ],
)
def test_a_resonance_drawing_still_finds_its_species(
    db_session, client, find, stored, charge, multiplicity, drawn
):
    entry = _entry(db_session, stored, charge=charge, multiplicity=multiplicity)
    assert entry.species.public_ref in find(client, drawn)


@pytest.mark.parametrize("find", SPECIES_SURFACES, ids=SPECIES_IDS)
def test_every_multiplicity_matches_unless_one_is_requested(db_session, client, find):
    doublet = _entry(db_session, "[CH]", multiplicity=2)
    quartet = _entry(db_session, "[CH]", multiplicity=4)
    assert {doublet.species.public_ref, quartet.species.public_ref} <= find(client, "[CH]")
    only_quartet = find(client, "[CH]", multiplicity=4)
    assert quartet.species.public_ref in only_quartet
    assert doublet.species.public_ref not in only_quartet


@pytest.mark.parametrize("find", SPECIES_SURFACES, ids=SPECIES_IDS)
def test_a_label_is_found_by_its_text_at_its_charge(db_session, client, find):
    from tests.services.scientific_read._factories import make_species

    label = f"LBL_{unique_smiles()}"
    plain = make_species(db_session, smiles=label)
    cation = make_species(db_session, smiles=label, charge=1, multiplicity=2)
    assert {plain.public_ref, cation.public_ref} <= find(client, label)
    assert find(client, label, charge=1) == {cation.public_ref}


@pytest.mark.parametrize("find", [_search_get, _list_refs], ids=["search-get", "list"])
def test_unparseable_text_finds_nothing_and_is_not_refused(client, find):
    assert find(client, "C(") == set()


# ---------------------------------------------------------------------------
# An explicit charge must agree with the drawn one
# ---------------------------------------------------------------------------


def _refusal_urls(smiles: str, charge: int):
    q = _qs(smiles, charge=charge)
    return {
        "list": ("get", f"{SPECIES_LIST}?{q}", None),
        "search-get": ("get", f"{SPECIES_SEARCH}?{q}", None),
        "thermo-get": ("get", f"{THERMO_SEARCH}?{q}", None),
        "thermo-post": ("post", THERMO_SEARCH, {"smiles": smiles, "charge": charge}),
        "calculations": ("get", f"{CALC_SEARCH}?{q}", None),
    }


@pytest.mark.parametrize("surface", ["list", "search-get", "thermo-get", "thermo-post", "calculations"])
def test_a_charge_that_contradicts_the_drawing_is_refused(client, surface):
    method, url, body = _refusal_urls("[OH-]", 0)[surface]
    resp = client.get(url) if method == "get" else client.post(url, json=body)
    assert resp.status_code == 422, resp.text
    assert "species_smiles_charge_mismatch" in resp.text
    assert "declared_charge" in resp.text and "smiles_charge" in resp.text


@pytest.mark.parametrize("surface", ["list", "search-get", "thermo-get", "thermo-post", "calculations"])
def test_a_charge_that_agrees_with_the_drawing_is_accepted(client, surface):
    method, url, body = _refusal_urls("[OH-]", -1)[surface]
    resp = client.get(url) if method == "get" else client.post(url, json=body)
    assert resp.status_code == 200, resp.text


def test_the_refusal_names_both_charges(client):
    resp = client.get(f"{SPECIES_SEARCH}?{_qs('[OH-]', charge=0)}")
    assert resp.status_code == 422
    context = resp.json()["error"]["context"] if "error" in resp.json() else resp.json()["context"]
    assert context == {"declared_charge": 0, "smiles_charge": -1}


def test_a_ref_does_not_skip_the_refusal(db_session, client):
    radical = _entry(db_session, "[OH]", multiplicity=2)
    resp = client.get(f"{SPECIES_SEARCH}?{_qs('[OH-]', charge=0)}&species_ref=spc_aaaaaaaaaaaaaaaaaaaaaaaaaa")
    assert resp.status_code == 422, resp.text
    assert "species_smiles_charge_mismatch" in resp.text
    resp = client.get(f"{SPECIES_SEARCH}?{_qs('[OH-]', charge=0)}&species_ref={radical.species.public_ref}")
    assert resp.status_code == 422, resp.text


@pytest.mark.parametrize(
    "handle",
    [
        "species_ref=spc_aaaaaaaaaaaaaaaaaaaaaaaaaa",
        "species_ref={species_ref}",
        "species_entry_ref={entry_ref}",
        "species_id={species_id}",
        "species_entry_id={entry_id}",
    ],
)
def test_a_handle_does_not_skip_the_calculations_refusal(db_session, client, handle):
    radical = _entry(db_session, "[OH]", multiplicity=2)
    handle = handle.format(
        species_ref=radical.species.public_ref,
        entry_ref=radical.public_ref,
        species_id=radical.species.id,
        entry_id=radical.id,
    )
    resp = client.get(f"{CALC_SEARCH}?{_qs('[OH-]', charge=0)}&{handle}")
    assert resp.status_code == 422, resp.text
    assert "species_smiles_charge_mismatch" in resp.text


# ---------------------------------------------------------------------------
# Reactions
# ---------------------------------------------------------------------------


def _reaction(db_session, reactants, products):
    """``reactants`` / ``products``: ``(smiles, charge, multiplicity)`` triples; returns the reaction entry's ref."""
    r_entries = [_entry(db_session, s, charge=c, multiplicity=m) for s, c, m in reactants]
    p_entries = [_entry(db_session, s, charge=c, multiplicity=m) for s, c, m in products]
    chem = make_chem_reaction(db_session, reactants=[e.species for e in r_entries], products=[e.species for e in p_entries])
    return make_reaction_entry(
        db_session, reaction=chem, reactant_entries=r_entries, product_entries=p_entries
    ).public_ref


def _two_reactions(db_session):
    radical_rxn = _reaction(
        db_session, [("[OH]", 0, 2), ("[H][H]", 0, 1)], [("O", 0, 1), ("[H]", 0, 2)]
    )
    anion_rxn = _reaction(
        db_session, [("[OH-]", -1, 1), ("CBr", 0, 1)], [("CO", 0, 1), ("[Br-]", -1, 1)]
    )
    return radical_rxn, anion_rxn


def _rxn_refs(resp) -> set[str]:
    assert resp.status_code == 200, resp.text
    return {r["reaction_entry_ref"] for r in resp.json()["records"]}


def _rxn_search_get(client, side: str, smiles: str) -> set[str]:
    return _rxn_refs(client.get(f"{REACTION_SEARCH}?{side}={quote(smiles, safe='')}&limit=200"))


def _rxn_search_post(client, side: str, smiles: str) -> set[str]:
    return _rxn_refs(client.post(REACTION_SEARCH, json={side: [smiles], "limit": 200}))


def _rxn_browse(client, side: str, smiles: str) -> set[str]:
    key = "reactant_smiles" if side == "reactants" else "product_smiles"
    return _rxn_refs(client.get(f"{REACTION_BROWSE}?{key}={quote(smiles, safe='')}&limit=200"))


@pytest.mark.parametrize("find", [_rxn_search_get, _rxn_search_post, _rxn_browse], ids=["get", "post", "browse"])
def test_a_reaction_search_matches_the_drawn_charge(db_session, client, find):
    radical_rxn, anion_rxn = _two_reactions(db_session)

    from_radical = find(client, "reactants", "[OH]")
    assert radical_rxn in from_radical
    assert anion_rxn not in from_radical

    from_anion = find(client, "reactants", "[OH-]")
    assert anion_rxn in from_anion
    assert radical_rxn not in from_anion

    from_bromide = find(client, "products", "[Br-]")
    assert anion_rxn in from_bromide
    assert radical_rxn not in from_bromide


@pytest.mark.parametrize("find", [_rxn_search_get, _rxn_browse], ids=["search", "browse"])
def test_a_reaction_search_matches_a_resonance_drawing(db_session, client, find):
    rxn = _reaction(db_session, [("[CH2]C(C)=O", 0, 2), ("[H]", 0, 2)], [("CC(C)=O", 0, 1)])
    assert rxn in find(client, "reactants", "C=C(C)[O]")
