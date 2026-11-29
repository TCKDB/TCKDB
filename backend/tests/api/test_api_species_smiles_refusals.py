"""A species SMILES RDKit would truncate is refused on upload, lookup and search routes."""

from __future__ import annotations

import pytest

from app.chemistry.identity_key import identity_key_of_smiles
from app.chemistry.species import canonical_species_identity, species_identity_key_of
from app.schemas.fragments.identity import SpeciesEntryIdentityPayload
from app.services.scientific_read.structure_query import identity_key_of_query
from tests.api.scientific.test_api_scientific_structure_search import _make_real_species
from tests.api.test_api_reads import _hydrogen_conformer_payload

BAD = "CCéé"
SEARCH_URL = "/api/v1/scientific/species/structure-search"


def _bypassed(smiles: str) -> SpeciesEntryIdentityPayload:
    return SpeciesEntryIdentityPayload.model_construct(smiles=smiles, charge=0, multiplicity=1)


@pytest.mark.parametrize("smiles", [BAD, "*C", "C~C", "[#0]C", "[#0]", "[CH65540]"])
def test_backend_chokepoint_refuses_without_the_validator(smiles: str) -> None:
    for call in (canonical_species_identity, species_identity_key_of):
        with pytest.raises(ValueError) as info:
            call(_bypassed(smiles))
        assert getattr(info.value, "code", None) == "species_smiles_invalid"


def test_identity_key_of_query_refuses_instead_of_truncating() -> None:
    with pytest.raises(ValueError) as info:
        identity_key_of_query(BAD)
    assert info.value.code == "species_smiles_invalid"


def test_an_unparseable_query_still_keys_as_its_text() -> None:
    assert identity_key_of_query("C(") == "C("
    assert identity_key_of_smiles("C(") == ""


@pytest.mark.parametrize(
    ("smiles", "problem"), [(BAD, "outside_alphabet"), ("*C", "wildcard_atom"), ("CC O", "whitespace")]
)
def test_upload_refuses(client, smiles: str, problem: str) -> None:
    payload = _hydrogen_conformer_payload()
    payload["species_entry"]["smiles"] = smiles
    resp = client.post("/api/v1/uploads/conformers", json=payload)
    assert resp.status_code == 422, resp.text
    assert "species_smiles_invalid" in resp.text
    assert problem in resp.text
    assert "é" not in resp.text


def test_lookup_species_refuses(client, db_session) -> None:
    _make_real_species(db_session, "CC")
    resp = client.get("/api/v1/lookup/species", params={"smiles": BAD, "charge": 0, "multiplicity": 1})
    assert resp.status_code == 422, resp.text
    assert "species_smiles_invalid" in resp.text
    resp = client.get("/api/v1/lookup/species", params={"smiles": "*C", "charge": 0, "multiplicity": 1})
    assert resp.status_code == 422
    assert "wildcard_atom" in resp.text


def test_lookup_species_unparseable_is_unchanged(client) -> None:
    resp = client.get("/api/v1/lookup/species", params={"smiles": "C(", "charge": 0, "multiplicity": 1})
    assert resp.status_code == 200
    assert "species_identity_none" in resp.json()["match"]["detail_codes"]


def test_species_list_filter_refuses(client, db_session) -> None:
    _make_real_species(db_session, "CC")
    resp = client.get("/api/v1/species", params={"smiles": BAD})
    assert resp.status_code == 422, resp.text
    assert "species_smiles_invalid" in resp.text


def test_structure_search_exact_refuses(client, db_session) -> None:
    _make_real_species(db_session, "CC")
    resp = client.get(SEARCH_URL, params={"query_smiles": BAD, "mode": "exact"})
    assert resp.status_code == 422, resp.text
    assert "invalid_structure_query" in resp.text


def test_structure_search_substructure_keeps_wildcard_but_refuses_whitespace(client, db_session) -> None:
    _make_real_species(db_session, "CCO")
    ok = client.get(SEARCH_URL, params={"query_smiles": "*C", "mode": "substructure"})
    assert ok.status_code == 200, ok.text
    bad = client.get(SEARCH_URL, params={"query_smiles": "CC O", "mode": "substructure"})
    assert bad.status_code == 422
    assert "invalid_structure_query" in bad.text


@pytest.mark.parametrize("bad", [BAD, "*C", "[CH65540]", "[#0]C"])
@pytest.mark.parametrize(
    ("path", "param"),
    [
        ("/api/v1/scientific/species/search", "smiles"),
        ("/api/v1/scientific/reactions/search", "reactants"),
        ("/api/v1/scientific/reactions/browse", "reactant_smiles"),
    ],
)
def test_scientific_smiles_filters_refuse(client, db_session, path: str, param: str, bad: str) -> None:
    _make_real_species(db_session, "CC")
    resp = client.get(path, params={param: bad})
    assert resp.status_code == 422, resp.text
    assert "species_smiles_invalid" in resp.text


@pytest.mark.parametrize("bad", [BAD, "*C", "[CH65540]", "[#0]C"])
@pytest.mark.parametrize("path", ["browse", "search"])
def test_ts_participant_smiles_refuses(client, db_session, path: str, bad: str) -> None:
    _make_real_species(db_session, "CC")
    resp = client.get(f"/api/v1/scientific/transition-states/{path}", params={"participant_smiles": bad})
    assert resp.status_code == 422, resp.text
    assert "invalid_structure_query" in resp.text


def test_lookup_species_calculation_refuses(client, db_session) -> None:
    _make_real_species(db_session, "CC")
    resp = client.get(
        "/api/v1/lookup/species-calculation",
        params={"smiles": BAD, "charge": 0, "multiplicity": 1, "type": "opt", "method": "wb97xd"},
    )
    assert resp.status_code == 422, resp.text
    assert "species_smiles_invalid" in resp.text


def test_lookup_reaction_refuses(client, db_session) -> None:
    _make_real_species(db_session, "CC")
    resp = client.get("/api/v1/lookup/reaction", params={"reactants": [BAD], "products": ["CC"]})
    assert resp.status_code == 422, resp.text
    assert "species_smiles_invalid" in resp.text


def test_structure_similarity_keeps_wildcard(client, db_session) -> None:
    _make_real_species(db_session, "CCO")
    resp = client.get(SEARCH_URL, params={"query_smiles": "*C", "mode": "similarity"})
    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize("label", ["N2_bath", "PLAIN_ID", "DOES_NOT_EXIST_SMILES"])
def test_a_label_still_keys_as_its_text(label: str) -> None:
    assert identity_key_of_query(label) == label


# (smiles, charge, multiplicity, identity key, display smiles), as computed before the alphabet check existed.
VALID = [
    ("[2H]C", 0, 1, "InChI=1/CH4/h1H4", "C"),
    ("[NH4+]", 1, 1, "InChI=1/H3N/h1H3/p+1/fH4N/h1H/q+1", "[NH4+]"),
    ("C[C@H](O)F", 0, 1, "InChI=1/C2H5FO/c1-2(3)4/h2,4H,1H3", "CC(O)F"),
    ("[NH3]->[Cu]", 0, 1, "InChI=1/Cu.H2N/h;1H2/q+1;-1/rCuH2N/c1-2/h2H2", "[NH3]->[Cu]"),
    ("c1ccccc1", 0, 1, "InChI=1/C6H6/c1-2-4-6-5-3-1/h1-6H", "c1ccccc1"),
    ("[Fe+3]", 3, 1, "InChI=1/Fe", "[Fe+3]"),
    ("F/C=C/F", 0, 1, "InChI=1/C2H2F2/c3-1-2-4/h1-2H", "FC=CF"),
    ("[O-][N+](=O)C", 0, 1, "InChI=1/CH3NO2/c1-2(3)4/h1H3", "C[N+](=O)[O-]"),
    ("[CH3]", 0, 2, "InChI=1/CH3/h1H3", "[CH3]"),
]


@pytest.mark.parametrize(("smiles", "charge", "multiplicity", "key", "display"), VALID)
def test_valid_smiles_still_resolve(smiles: str, charge: int, multiplicity: int, key: str, display: str) -> None:
    payload = SpeciesEntryIdentityPayload(smiles=smiles, charge=charge, multiplicity=multiplicity)
    assert payload.smiles == smiles
    assert species_identity_key_of(payload) == key == identity_key_of_smiles(smiles)
    assert canonical_species_identity(payload)[0] == display
