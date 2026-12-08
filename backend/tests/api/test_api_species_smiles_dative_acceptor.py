"""An unbracketed dative acceptor that loses hydrogens is refused on every deposit route."""

from __future__ import annotations

import pytest

from tests.api.test_api_species_smiles_hydrogen_fold import _thermo, _transition_state

CODE = "species_smiles_dative_acceptor_hydrogens"
CONTEXT = {"acceptor_element": "B", "acceptor_hydrogens": 2, "acceptor_hydrogens_without_dative": 3}

# (smiles, charge, multiplicity)
ACCEPTED = [
    ("N->[Fe]", 0, 5),
    ("N->[BH3-]", -1, 2),
    ("C.[Fe]", 0, 1),
    ("[H][H].[W]", 0, 1),
    ("[Fe]CC", 0, 2),
]

# Bracketed acceptors RDKit writes without brackets: (smiles, charge, multiplicity)
BRACKETED_AS_WRITTEN = [
    ("N->[BH2]", 0, 2),
    ("N->[CH3]", 0, 2),
    ("Cl->[BH2]", 0, 2),
]


def _assert_refused(resp) -> None:
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["code"] == CODE
    assert body["context"] == CONTEXT
    assert "->" not in body["detail"]


@pytest.mark.parametrize("multiplicity", [1, 2])
def test_an_unbracketed_acceptor_is_refused_on_thermo(client, multiplicity: int) -> None:
    _assert_refused(client.post("/api/v1/uploads/thermo", json=_thermo("N->B", 0, multiplicity)))


def test_an_unbracketed_acceptor_is_refused_as_unmapped_smiles(client) -> None:
    payload = _thermo("C")
    payload["species_entry"]["unmapped_smiles"] = "N->B"
    _assert_refused(client.post("/api/v1/uploads/thermo", json=payload))


def test_an_unbracketed_acceptor_is_refused_on_a_transition_state(client) -> None:
    _assert_refused(client.post("/api/v1/uploads/transition-states", json=_transition_state("N->B")))


def test_the_charge_separated_spelling_is_stored(client) -> None:
    assert client.post("/api/v1/uploads/thermo", json=_thermo("[NH3+][BH3-]", 0, 1)).status_code == 201
    stored = client.get("/api/v1/species", params={"smiles": "[NH3+][BH3-]", "charge": 0}).json()["items"][0]
    assert stored["smiles"] == "[BH3-][NH3+]"


@pytest.mark.parametrize(("smiles", "charge", "multiplicity"), ACCEPTED)
def test_bracketed_acceptors_and_a_contact_left_out_are_accepted(client, smiles, charge, multiplicity) -> None:
    assert client.post("/api/v1/uploads/thermo", json=_thermo(smiles, charge, multiplicity)).status_code == 201


@pytest.mark.parametrize(("smiles", "charge", "multiplicity"), BRACKETED_AS_WRITTEN)
def test_a_bracketed_acceptor_is_stored_and_its_stored_text_is_read_again(client, smiles, charge, multiplicity) -> None:
    from app.chemistry.species import drawn_identity_mol_from_smiles

    assert client.post("/api/v1/uploads/thermo", json=_thermo(smiles, charge, multiplicity)).status_code == 201
    stored = client.get("/api/v1/species", params={"smiles": smiles, "charge": charge}).json()["items"][0]["smiles"]
    assert drawn_identity_mol_from_smiles(stored).GetNumAtoms() > 0


@pytest.mark.parametrize("adduct", ["N->[BH2]", "N->[CH3]"])
def test_a_reaction_with_a_bracketed_acceptor_balances_from_its_stored_text(client, adduct: str) -> None:
    acceptor = adduct.split("->")[1]
    payload = {
        "reaction": {
            "reactants": [{"species_entry": {"smiles": adduct, "charge": 0, "multiplicity": 2}}],
            "products": [
                {"species_entry": {"smiles": "N", "charge": 0, "multiplicity": 1}},
                {"species_entry": {"smiles": acceptor, "charge": 0, "multiplicity": 2}},
            ],
        },
        "scientific_origin": "experimental",
        "a": 1.0e13,
        "a_units": "per_s",
        "n": 0.0,
        "reported_ea": 50.0,
        "reported_ea_units": "kj_mol",
        "tmin_k": 300.0,
        "tmax_k": 1500.0,
        "note": "dissociation",
    }
    assert client.post("/api/v1/uploads/kinetics", json=payload).status_code == 201
    assert client.post("/api/v1/uploads/kinetics", json=payload).status_code == 201
