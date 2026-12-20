"""The atom-map route, on the ARC fixture reaction that states a map (HCO + CH4 -> CH2O + CH3)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from app.chemistry.reaction_families import derivation as derivation_module
from app.chemistry.reaction_families.mapped import derive_by_atom_map
from app.chemistry.reaction_families.reaction import (
    AtomMapInput,
    MapGeometry,
    ParticipantInput,
    derive_reaction,
)
from app.chemistry.reaction_families.structures import prepare_structure

PAYLOAD = (
    Path(__file__).resolve().parents[1]
    / "fixtures/arc_runs/reaction_1/tckdb_payloads/computed_reaction/CHO-CH4-CH2O-CH3.payload.json"
)


@pytest.fixture(scope="module")
def payload() -> dict:
    return json.loads(PAYLOAD.read_text(encoding="utf-8"))


def _participants(payload: dict, keys: list[str]) -> list[ParticipantInput]:
    species = {s["key"]: s["species_entry"] for s in payload["species"]}
    return [ParticipantInput(species[k]["smiles"], 0, species[k]["multiplicity"], True) for k in keys]


def _map_input(payload: dict, participants: list[dict]) -> AtomMapInput:
    geometries = {}
    for species in payload["species"]:
        for conformer in species["conformers"]:
            geometries[conformer["geometry"]["key"]] = conformer["geometry"]["xyz_text"]
    shapes, pairs = [], []
    for entry in participants:
        lines = geometries[entry["geometry_key"]].strip().splitlines()[2:]
        rows = [line.split() for line in lines]
        shapes.append(
            MapGeometry(
                side=entry["side"],
                participant_index=entry["participant_index"],
                atom_indices=tuple(range(1, len(rows) + 1)),
                elements=tuple(r[0] for r in rows),
                coordinates=tuple((float(r[1]), float(r[2]), float(r[3])) for r in rows),
            )
        )
        pairs += [
            (entry["side"], entry["participant_index"], int(atom), ts) for atom, ts in entry["atom_to_ts"].items()
        ]
    return AtomMapInput(7, tuple(shapes), tuple(pairs))


def _derive(payload: dict, participants: list[dict]):
    return derive_reaction(
        _participants(payload, payload["reactant_keys"]),
        _participants(payload, payload["product_keys"]),
        [_map_input(payload, participants)],
    )


def _routes(result, family: str = "H_Abstraction") -> set[str]:
    return {m.route for m in result.matches if m.family == family}


def test_the_mapped_reaction_is_found_by_both_routes(payload) -> None:
    result = _derive(payload, payload["atom_map"]["participants"])
    assert _routes(result) == {"atom_map", "product_match"}
    assert [(m.status, m.key) for m in result.maps] == [("used", 7)]
    (mapped,) = [m for m in result.matches if m.route == "atom_map" and m.family == "H_Abstraction"]
    assert mapped.map_key == 7 and mapped.direction == "as_written" and mapped.evidence


def test_a_wrong_map_loses_the_atom_map_match_but_not_the_product_match(payload) -> None:
    participants = copy.deepcopy(payload["atom_map"]["participants"])
    # Exchange the carbon of formyl with the carbon of methane: a bijection, element-preserving, chemically wrong.
    participants[0]["atom_to_ts"]["1"], participants[1]["atom_to_ts"]["1"] = (
        participants[1]["atom_to_ts"]["1"],
        participants[0]["atom_to_ts"]["1"],
    )
    result = _derive(payload, participants)
    assert _routes(result) == {"product_match"}
    assert result.maps[0].status == "used"


def test_a_partial_map_is_reported_and_not_used(payload) -> None:
    participants = copy.deepcopy(payload["atom_map"]["participants"])
    del participants[1]["atom_to_ts"]["5"]
    result = _derive(payload, participants)
    assert result.maps[0].status == "incomplete"
    assert _routes(result) == {"product_match"}


def test_a_geometry_that_is_not_the_species_is_reported(payload) -> None:
    participants = copy.deepcopy(payload["atom_map"]["participants"])
    wrong = _map_input(payload, participants)
    first = wrong.geometries[0]
    broken = MapGeometry(
        first.side, first.participant_index, first.atom_indices[:-1], first.elements[:-1], first.coordinates[:-1]
    )
    swapped = AtomMapInput(wrong.key, (broken, *wrong.geometries[1:]), wrong.pairs)
    result = derive_reaction(
        _participants(payload, payload["reactant_keys"]), _participants(payload, payload["product_keys"]), [swapped]
    )
    assert result.maps[0].status == "geometry_unreadable"
    assert _routes(result) == {"product_match"}


def test_breaking_the_recipe_removes_the_atom_map_match(payload, monkeypatch) -> None:
    real = derivation_module.apply_recipe
    monkeypatch.setattr(
        derivation_module,
        "apply_recipe",
        lambda recipe, graph: real(tuple(a for a in recipe if a.kind != "FORM_BOND"), graph),
    )
    result = _derive(payload, payload["atom_map"]["participants"])
    assert _routes(result) == set()


def test_a_correct_map_of_a_disproportionation_gives_that_family_and_not_an_abstraction() -> None:
    """CH3 + C2H5 -> CH4 + C2H4, the hydrogen taken from the ethyl methyl group.

    An abstraction breaks and forms the same bonds; it would leave the biradical CH2-CH2, which is not the ethene the
    map pairs those atoms with.
    """
    reactants = [prepare_structure("[CH3]", 0, 2), prepare_structure("C[CH2]", 0, 2)]
    products = [prepare_structure("C", 0, 1), prepare_structure("C=C", 0, 1)]
    # Reactant atoms in order: methyl C0 H1-3; ethyl C4 (methyl) C5 (radical) H6-8 on C4, H9-10 on C5.
    reactant_to_ts = [{0: 0, 1: 1, 2: 2, 3: 3}, {i: 4 + i for i in range(7)}]
    product_to_ts = [{0: 0, 1: 1, 2: 2, 3: 3, 4: 6}, {0: 4, 1: 5, 2: 7, 3: 8, 4: 9, 5: 10}]
    outcome = derive_by_atom_map(
        reactants, products, reactant_to_ts, product_to_ts, families=("Disproportionation", "H_Abstraction")
    )
    assert outcome.status == "used" and outcome.result is not None
    assert {(m.family, m.direction) for m in outcome.result.matches} == {("Disproportionation", "as_written")}
