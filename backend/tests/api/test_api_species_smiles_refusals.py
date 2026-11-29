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


@pytest.mark.parametrize("smiles", [BAD, "*C", "C~C"])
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


def test_valid_smiles_still_resolve() -> None:
    for smiles in ("[2H]C", "[NH4+]", "C[C@H](O)F", "F/C=C/F", "[NH3]->[Cu]", "c1ccccc1", "[Fe+3]"):
        assert identity_key_of_smiles(smiles), smiles
