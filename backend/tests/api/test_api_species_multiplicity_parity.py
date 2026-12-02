"""A multiplicity whose parity contradicts the species' electron count is refused on every deposit route."""

from __future__ import annotations

import pytest

from tests.api.test_api_species_smiles_hydrogen_fold import _kinetics, _thermo

CODE = "species_multiplicity_parity_mismatch"

# (smiles, charge, multiplicity, electron count)
REFUSED = [
    ("C", 0, 2, 10),
    ("[CH3]", 0, 1, 9),
    ("[OH]", 0, 1, 9),
    ("O", 0, 2, 10),
    ("O", 0, 4, 10),
]

ACCEPTED = [
    ("[CH2]", 0, 1),
    ("[CH2]", 0, 3),
    ("O=O", 0, 3),
    ("O=O", 0, 1),
    ("[CH3]", 0, 2),
    ("[H]", 0, 2),
    ("[Fe]", 0, 5),
    ("O", 0, 3),
    ("CN(C)(C)->O", 0, 1),
    ("O->[Cu+2]", 2, 2),
]


def _assert_refused(resp, electrons: int, multiplicity: int, smiles: str) -> None:
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["code"] == CODE
    assert body["context"] == {"electron_count": electrons, "multiplicity": multiplicity}
    assert f'"{smiles}"' not in resp.text


@pytest.mark.parametrize(("smiles", "charge", "multiplicity", "electrons"), REFUSED)
def test_thermo_upload_refuses(client, smiles, charge, multiplicity, electrons) -> None:
    resp = client.post("/api/v1/uploads/thermo", json=_thermo(smiles, charge, multiplicity))
    _assert_refused(resp, electrons, multiplicity, smiles)


@pytest.mark.parametrize(("smiles", "charge", "multiplicity", "electrons"), REFUSED)
def test_kinetics_upload_refuses(client, smiles, charge, multiplicity, electrons) -> None:
    """The wrong multiplicity sits on one participant of an otherwise balanced C + [OH] -> [CH3] + O reaction."""

    payload = _kinetics("C")
    payload["reaction"]["reactants"] = [
        {"species_entry": {"smiles": "C", "charge": 0, "multiplicity": 1}},
        {"species_entry": {"smiles": "[OH]", "charge": 0, "multiplicity": 2}},
    ]
    payload["reaction"]["products"] = [
        {"species_entry": {"smiles": "[CH3]", "charge": 0, "multiplicity": 2}},
        {"species_entry": {"smiles": "O", "charge": 0, "multiplicity": 1}},
    ]
    payload["reaction"]["reactants"][0]["species_entry"] = {"smiles": smiles, "charge": charge, "multiplicity": multiplicity}
    _assert_refused(client.post("/api/v1/uploads/kinetics", json=payload), electrons, multiplicity, smiles)


@pytest.mark.parametrize(("smiles", "charge", "multiplicity"), ACCEPTED)
def test_a_parity_valid_thermo_upload_is_accepted(client, smiles, charge, multiplicity) -> None:
    resp = client.post("/api/v1/uploads/thermo", json=_thermo(smiles, charge, multiplicity))
    assert resp.status_code == 201, resp.text


@pytest.mark.parametrize(("smiles", "charge", "multiplicity"), ACCEPTED)
def test_a_parity_valid_species_is_stored_with_the_row_charge(client, smiles, charge, multiplicity) -> None:
    from rdkit import Chem

    assert client.post("/api/v1/uploads/thermo", json=_thermo(smiles, charge, multiplicity)).status_code == 201
    stored = client.get("/api/v1/species", params={"smiles": smiles, "charge": charge}).json()["items"][0]
    mol = Chem.MolFromSmiles(stored["smiles"])
    assert mol is not None
    assert sum(atom.GetFormalCharge() for atom in mol.GetAtoms()) == stored["charge"] == charge


def test_a_pseudo_species_is_accepted_at_any_multiplicity(client) -> None:
    payload = _thermo("LUMP", 0, 2)
    payload["species_entry"]["molecule_kind"] = "pseudo"
    resp = client.post("/api/v1/uploads/thermo", json=payload)
    assert resp.status_code == 201, resp.text
