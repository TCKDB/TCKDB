"""A pseudo-species is a storable participant: stored by its label, never read as a structure.

Each route that resolves a species accepts ``molecule_kind: pseudo`` and serves it back as sent. A label is not
SMILES, so nothing on this path may parse it.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select
from tckdb_schemas.fragments.identity import ELECTRON_SMILES

from app.db.models.common import MoleculeKind, StereoKind
from app.db.models.species import Species, SpeciesEntry

LUMP = {"molecule_kind": "pseudo", "smiles": "LUMP", "charge": 0, "multiplicity": 2}
H = {"smiles": "[H]", "charge": 0, "multiplicity": 2}
H2 = {"smiles": "[H][H]", "charge": 0, "multiplicity": 1}
TOOL = {"name": "Arkane", "version": "3.2"}


def _kinetics(pseudo: dict) -> dict:
    return {
        "reaction": {
            "reversible": False,
            "reactants": [{"species_entry": pseudo}, {"species_entry": H}],
            "products": [{"species_entry": H2}],
        },
        "scientific_origin": "computed",
        "model_kind": "modified_arrhenius",
        "a": 1.0e13,
        "a_units": "cm3_mol_s",
        "n": 0.5,
        "reported_ea": 10.0,
        "reported_ea_units": "kj_mol",
        "tmin_k": 300.0,
        "tmax_k": 2000.0,
        "direction": "forward",
        "workflow_tool_release": TOOL,
    }


def _thermo(pseudo: dict) -> dict:
    return {
        "enthalpy_reference_kind": "formation_298k",
        "species_entry": pseudo,
        "h298_kj_mol": -10.0,
        "s298_j_mol_k": 200.0,
        "tmin_k": 300.0,
        "tmax_k": 2000.0,
    }


def _transport(pseudo: dict) -> dict:
    return {
        "species_entry": pseudo,
        "scientific_origin": "computed",
        "sigma_angstrom": 3.5,
        "epsilon_over_k_k": 120.0,
        "dipole_debye": 0.0,
        "polarizability_angstrom3": 1.0,
        "rotational_relaxation": 1.0,
    }


def _reaction(pseudo: dict) -> dict:
    return {
        "reversible": False,
        "reactants": [{"species_entry": pseudo}, {"species_entry": H}],
        "products": [{"species_entry": H2}],
    }


ROUTES = {
    "kinetics": ("/api/v1/uploads/kinetics", _kinetics),
    "thermo": ("/api/v1/uploads/thermo", _thermo),
    "transport": ("/api/v1/uploads/transport", _transport),
    "reaction": ("/api/v1/uploads/reactions", _reaction),
}


def _pseudo_rows(db_session) -> list[Species]:
    return list(db_session.scalars(select(Species).where(Species.kind == MoleculeKind.pseudo)))


@pytest.mark.parametrize("route", sorted(ROUTES))
def test_a_pseudo_participant_stores_and_reads_back(client, db_session, route):
    url, build = ROUTES[route]
    response = client.post(url, json=build(LUMP))
    assert response.status_code == 201, response.text[:800]

    (row,) = _pseudo_rows(db_session)
    read = client.get(f"/api/v1/species/{row.id}")
    assert read.status_code == 200, read.text
    body = read.json()
    assert (body["smiles"], body["charge"], body["multiplicity"], body["kind"]) == ("LUMP", 0, 2, "pseudo")
    assert body["stereo_kind"] == StereoKind.achiral.value
    assert len(body["inchi_key"]) == 27


def test_the_same_label_charge_and_multiplicity_is_one_species_across_routes(client, db_session):
    for url, build in ROUTES.values():
        response = client.post(url, json=build(LUMP))
        assert response.status_code == 201, (url, response.text[:800])

    assert len(_pseudo_rows(db_session)) == 1
    assert db_session.scalar(select(func.count()).select_from(SpeciesEntry).where(SpeciesEntry.species_id == _pseudo_rows(db_session)[0].id)) == 1


def test_a_different_multiplicity_is_a_different_species(client, db_session):
    for multiplicity in (2, 4):
        response = client.post(ROUTES["thermo"][0], json=_thermo({**LUMP, "multiplicity": multiplicity}))
        assert response.status_code == 201, response.text[:800]

    assert sorted(row.multiplicity for row in _pseudo_rows(db_session)) == [2, 4]


def test_a_pseudo_label_equal_to_a_stored_molecule_smiles_is_a_kind_conflict(client, db_session):
    ethane = {"smiles": "CC", "charge": 0, "multiplicity": 1}
    assert client.post(ROUTES["thermo"][0], json=_thermo(ethane)).status_code == 201

    response = client.post(
        ROUTES["thermo"][0], json=_thermo({"molecule_kind": "pseudo", "smiles": "CC", "charge": 0, "multiplicity": 1})
    )
    assert response.status_code == 422, response.text[:800]
    assert response.json()["code"] == "species_kind_conflict"
    assert _pseudo_rows(db_session) == []


def test_a_molecule_and_an_electron_deposit_are_unchanged(client, db_session):
    methane = {"smiles": "C", "charge": 0, "multiplicity": 1}
    assert client.post(ROUTES["thermo"][0], json=_thermo(methane)).status_code == 201
    electron = {"molecule_kind": "electron", "smiles": ELECTRON_SMILES, "charge": -1, "multiplicity": 2}
    reaction = {
        "reversible": False,
        "reactants": [{"species_entry": {"smiles": "[OH-]", "charge": -1, "multiplicity": 1}}, {"species_entry": H}],
        "products": [{"species_entry": {"smiles": "O", "charge": 0, "multiplicity": 1}}, {"species_entry": electron}],
    }
    response = client.post(ROUTES["reaction"][0], json=reaction)
    assert response.status_code == 201, response.text[:800]

    rows = {row.kind: row for row in db_session.scalars(select(Species)) if row.smiles in ("C", ELECTRON_SMILES)}
    methane_row = next(row for row in db_session.scalars(select(Species)) if row.smiles == "C")
    assert methane_row.kind == MoleculeKind.molecule
    assert methane_row.inchi_key == "VNWKTOKETHGBQD-UHFFFAOYSA-N"
    assert methane_row.identity_inchi_fixedh.startswith("InChI=")
    assert rows[MoleculeKind.electron].inchi_key == "ELECTRON-NO-INCHIKEY-EXISTS"
