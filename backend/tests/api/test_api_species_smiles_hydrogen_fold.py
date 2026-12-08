"""A SMILES whose default RDKit reading drops a hydrogen's stated charge or bond is refused on every deposit route."""

from __future__ import annotations

import pytest

from tests.api.test_api_reads import _hydrogen_conformer_payload

CODE = "species_smiles_hydrogen_folded"
FOLDED = ["C[H+]", "[H+]C", "C([H+2])[H-2]", "[H]->[Fe]", "[H]->O"]
ISOTOPE_REFOLDED = [("[2H+]C", 1, 2), ("[3H+]C", 1, 2), ("[2H+]O", 1, 1)]
DATIVE_DONOR = ["[2H]->O", "[H]->[H]", "C[H]->O", "C[H]->[Fe]", "[H][H]->[W]"]
DONOR_CODE = "species_smiles_hydrogen_dative_donor"

# (smiles, charge, multiplicity, display smiles) as stored before the check existed.
ACCEPTED = [
    ("C", 0, 1, "C"),
    ("[H][H]", 0, 1, "[H][H]"),
    ("[H+]", 1, 1, "[H+]"),
    ("[H-]", -1, 1, "[H-]"),
    ("[H]", 0, 2, "[H]"),
    ("[2H][2H]", 0, 1, "[H][H]"),
    ("[2H-]C", -1, 2, "[H-]C"),
    ("[H-]->[Fe]", -1, 1, "[H-]->[Fe]"),
    ("[NH3]->[Cu]", 0, 2, "[NH3]->[Cu]"),
    ("[FeH]", 0, 2, "[FeH]"),
    ("O->[Cu+2]", 2, 2, "[OH2]->[Cu+2]"),
    ("CN(C)(C)->O", 0, 1, "C[N+](C)(C)[O-]"),
    ("O<-n1ccccc1", 0, 1, "[O-][n+]1ccccc1"),
    ("[CH3]", 0, 2, "[CH3]"),
    ("[OH]", 0, 2, "[OH]"),
    ("[NH4+]", 1, 1, "[NH4+]"),
    ("[O-]C", -1, 1, "C[O-]"),
    ("c1ccccc1", 0, 1, "c1ccccc1"),
    ("c1ccncc1", 0, 1, "c1ccncc1"),
    ("c1ccccc1:[H]", 0, 1, "c1ccccc1"),
]

NASA = {
    "t_low": 200.0, "t_mid": 1000.0, "t_high": 6000.0,
    "a1": 4.19864056, "a2": -2.03643410e-3, "a3": 6.52040211e-6,
    "a4": -5.48797062e-9, "a5": 1.77197817e-12,
    "a6": -3.02937267e4, "a7": -8.49032208e-1,
    "b1": 2.67703787, "b2": 2.97318160e-3, "b3": -7.73769690e-7,
    "b4": 9.44336689e-11, "b5": -4.26900959e-15,
    "b6": -2.98858938e4, "b7": 6.88255571,
}


def _thermo(smiles: str, charge: int = 0, multiplicity: int = 1) -> dict:
    return {
        "enthalpy_reference_kind": "formation_298k",
        "species_entry": {"smiles": smiles, "charge": charge, "multiplicity": multiplicity},
        "scientific_origin": "experimental",
        "h298_kj_mol": -241.826,
        "s298_j_mol_k": 188.835,
        "tmin_k": 200.0,
        "tmax_k": 6000.0,
        "nasa": NASA,
        "note": "reference data",
        "thermodynamic_target": {"kind": "equilibrium_ensemble"},
    }


def _kinetics(reactant: str) -> dict:
    return {
        "reaction": {
            "reactants": [
                {"species_entry": {"smiles": reactant, "charge": 0, "multiplicity": 1}},
                {"species_entry": {"smiles": "[OH]", "charge": 0, "multiplicity": 2}},
            ],
            "products": [
                {"species_entry": {"smiles": "O", "charge": 0, "multiplicity": 1}},
                {"species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2}},
            ],
        },
        "scientific_origin": "experimental",
        "a": 2.16e8,
        "a_units": "cm3_mol_s",
        "n": 1.51,
        "reported_ea": 14.35,
        "reported_ea_units": "kj_mol",
        "tmin_k": 200.0,
        "tmax_k": 2500.0,
        "note": "evaluated rate expression",
    }


def _transition_state(unmapped_smiles: str | None) -> dict:
    payload = {
        "reaction": {
            "reactants": [
                {"species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2}},
                {"species_entry": {"smiles": "[H][H]", "charge": 0, "multiplicity": 1}},
            ],
            "products": [
                {"species_entry": {"smiles": "[H]", "charge": 0, "multiplicity": 2}},
                {"species_entry": {"smiles": "[H][H]", "charge": 0, "multiplicity": 1}},
            ],
        },
        "charge": 0,
        "multiplicity": 2,
        "geometry": {"xyz_text": "3\nH3 TS\nH 0.0 0.0 0.0\nH 0.0 0.0 0.9\nH 0.0 0.0 1.8"},
        "primary_opt": {
            "type": "opt",
            "software_release": {"name": "Gaussian", "version": "16"},
            "level_of_theory": {"method": "CCSD(T)", "basis": "cc-pVTZ"},
            "opt_result": {"converged": True},
        },
        "additional_calculations": [
            {
                "type": "freq",
                "software_release": {"name": "Gaussian", "version": "16"},
                "level_of_theory": {"method": "CCSD(T)", "basis": "cc-pVTZ"},
                "freq_result": {"n_imag": 1, "imag_freq_cm1": -1510.0},
            }
        ],
        "label": "H + H2 collinear TS",
    }
    if unmapped_smiles is not None:
        payload["unmapped_smiles"] = unmapped_smiles
    return payload


def _assert_refused(resp) -> None:
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["code"] == CODE
    assert body["context"]["readable_with_hydrogens"] in (True, False)


@pytest.mark.parametrize("smiles", FOLDED)
def test_thermo_upload_refuses(client, smiles: str) -> None:
    _assert_refused(client.post("/api/v1/uploads/thermo", json=_thermo(smiles)))


@pytest.mark.parametrize("smiles", FOLDED)
def test_kinetics_upload_refuses(client, smiles: str) -> None:
    _assert_refused(client.post("/api/v1/uploads/kinetics", json=_kinetics(smiles)))


def test_the_message_does_not_echo_the_text(client) -> None:
    resp = client.post("/api/v1/uploads/thermo", json=_thermo("C([H+2])[H-2]"))
    assert resp.status_code == 422
    assert resp.json()["context"]["hydrogen_charges"] == [-2, 2]
    assert "[H+2]" not in resp.text


def test_a_mapped_species_smiles_is_refused(client) -> None:
    payload = _hydrogen_conformer_payload()
    payload["species_entry"]["smiles"] = "[CH3:1][H+:2]"
    _assert_refused(client.post("/api/v1/uploads/conformers", json=payload))


@pytest.mark.parametrize("smiles", ["[H]->O", "C[H+]"])
def test_a_folded_transition_state_smiles_is_refused_even_with_a_geometry(client, smiles: str) -> None:
    _assert_refused(client.post("/api/v1/uploads/transition-states", json=_transition_state(smiles)))


def test_an_unreadable_transition_state_smiles_still_uploads(client) -> None:
    resp = client.post("/api/v1/uploads/transition-states", json=_transition_state("C[H]O"))
    assert resp.status_code == 201, resp.text


def test_a_supplied_species_entry_unmapped_smiles_is_checked(client) -> None:
    payload = _thermo("C")
    payload["species_entry"]["unmapped_smiles"] = "C[H+]"
    _assert_refused(client.post("/api/v1/uploads/thermo", json=payload))


@pytest.mark.parametrize(("smiles", "charge", "multiplicity", "display"), ACCEPTED)
def test_an_unfolded_thermo_upload_is_stored_as_before(client, smiles, charge, multiplicity, display) -> None:
    resp = client.post("/api/v1/uploads/thermo", json=_thermo(smiles, charge, multiplicity))
    assert resp.status_code == 201, resp.text
    species = client.get("/api/v1/species", params={"smiles": smiles, "charge": charge}).json()
    assert species["total"] == 1
    assert species["items"][0]["smiles"] == display


def test_a_folded_query_no_longer_matches_methane(client) -> None:
    assert client.post("/api/v1/uploads/thermo", json=_thermo("C")).status_code == 201
    assert client.get("/api/v1/species", params={"smiles": "C"}).json()["total"] == 1
    assert client.get("/api/v1/species", params={"smiles": "C[H+]"}).json()["total"] == 0


@pytest.mark.parametrize(("smiles", "charge", "multiplicity"), ISOTOPE_REFOLDED)
def test_a_charged_isotopologue_is_refused_not_stored_as_its_neutral_parent(client, smiles, charge, multiplicity) -> None:
    resp = client.post("/api/v1/uploads/thermo", json=_thermo(smiles, charge, multiplicity))
    _assert_refused(resp)
    assert resp.json()["context"]["isotope_blind"] is True
    assert client.get("/api/v1/species", params={"smiles": "C"}).json()["total"] == 0


def _assert_donor_refused(resp) -> None:
    assert resp.status_code == 422, resp.text
    body = resp.json()
    assert body["code"] == DONOR_CODE
    assert body["context"] == {"hydrogen_donor_charges": [0]}
    assert "single bond" not in body["detail"]


@pytest.mark.parametrize("smiles", DATIVE_DONOR)
def test_a_hydrogen_dative_donor_is_refused_on_thermo(client, smiles: str) -> None:
    multiplicity = 2 if smiles == "[H]->[H]" else 1
    _assert_donor_refused(client.post("/api/v1/uploads/thermo", json=_thermo(smiles, 0, multiplicity)))


def test_a_hydrogen_dative_donor_is_refused_on_a_transition_state(client) -> None:
    _assert_donor_refused(client.post("/api/v1/uploads/transition-states", json=_transition_state("[2H]->O")))


def test_a_hydrogen_dative_donor_is_refused_as_unmapped_smiles(client) -> None:
    payload = _thermo("C")
    payload["species_entry"]["unmapped_smiles"] = "[2H]->O"
    _assert_donor_refused(client.post("/api/v1/uploads/thermo", json=payload))


@pytest.mark.parametrize(("smiles", "charge", "multiplicity", "display"), ACCEPTED)
def test_the_stored_smiles_has_the_row_charge(client, smiles, charge, multiplicity, display) -> None:
    from rdkit import Chem

    assert client.post("/api/v1/uploads/thermo", json=_thermo(smiles, charge, multiplicity)).status_code == 201
    stored = client.get("/api/v1/species", params={"smiles": smiles, "charge": charge}).json()["items"][0]
    mol = Chem.MolFromSmiles(stored["smiles"])
    assert mol is not None
    assert sum(atom.GetFormalCharge() for atom in mol.GetAtoms()) == stored["charge"] == charge
