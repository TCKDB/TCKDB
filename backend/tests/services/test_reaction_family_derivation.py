"""Deriving reaction families from structures alone (no atom map, no database)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.chemistry.reaction_families import derivation as derivation_module
from app.chemistry.reaction_families.derivation import IMPLEMENTED_FAMILIES, Limits
from app.chemistry.reaction_families.reaction import (
    ParticipantInput,
    derive_reaction,
)
from app.chemistry.reaction_families.rmg_groups import RecipeAction

ARC_RUNS = Path(__file__).resolve().parents[1] / "fixtures" / "arc_runs"
BACKEND = Path(__file__).resolve().parents[2]


def side(*specs: tuple[str, int]) -> list[ParticipantInput]:
    return [ParticipantInput(smiles, 0, multiplicity, True) for smiles, multiplicity in specs]


def derive(reactants, products, **kwargs):
    return derive_reaction(side(*reactants), side(*products), **kwargs)


def found(result) -> set[tuple[str, str]]:
    return {(m.family, m.direction) for m in result.matches}


def _arc_cases() -> list[tuple[str, str, list[tuple[str, int]], list[tuple[str, int]]]]:
    cases = []
    for path in sorted(ARC_RUNS.glob("*/tckdb_payloads/computed_reaction/*.payload.json")):
        payload = json.loads(path.read_text(encoding="utf-8"))
        entries = {s["key"]: s["species_entry"] for s in payload["species"]}
        reactants = [(entries[k]["smiles"], entries[k]["multiplicity"]) for k in payload["reactant_keys"]]
        products = [(entries[k]["smiles"], entries[k]["multiplicity"]) for k in payload["product_keys"]]
        cases.append((path.parts[-4], payload["reaction_family"], reactants, products))
    return cases


ARC_CASES = _arc_cases()


def test_the_arc_fixtures_are_all_found() -> None:
    assert len(ARC_CASES) == 13
    assert {c[1] for c in ARC_CASES} == {"H_Abstraction", "intra_H_migration"}


@pytest.mark.parametrize("scenario,family,reactants,products", ARC_CASES, ids=[c[0] for c in ARC_CASES])
def test_an_arc_fixture_reaction_derives_its_declared_family_without_a_map(
    scenario, family, reactants, products
) -> None:
    result = derive(reactants, products)
    assert result.status == "derived"
    assert (family, "as_written") in found(result), (scenario, found(result))
    assert {m.route for m in result.matches} == {"product_match"}


def test_h_abstraction_is_not_a_recombination() -> None:
    result = derive([("C", 1), ("[OH]", 2)], [("[CH3]", 2), ("O", 1)])
    assert [m.family for m in result.matches] == ["H_Abstraction"]


def test_recombination_is_not_an_abstraction() -> None:
    result = derive([("[CH3]", 2), ("[CH3]", 2)], [("CC", 1)])
    assert [(m.family, m.direction) for m in result.matches] == [("R_Recombination", "as_written")]


def test_the_reverse_direction_is_found_and_marked() -> None:
    result = derive([("CC", 1)], [("[CH3]", 2), ("[CH3]", 2)])
    assert found(result) == {("R_Recombination", "reverse")}
    result = derive([("[CH2]CC", 2)], [("C=C", 1), ("[CH3]", 2)])
    assert ("R_Addition_MultipleBond", "reverse") in found(result)


def test_an_own_reverse_family_reports_as_written_even_when_listed_backwards() -> None:
    forward = derive([("C", 1), ("[OH]", 2)], [("[CH3]", 2), ("O", 1)])
    backward = derive([("[CH3]", 2), ("O", 1)], [("C", 1), ("[OH]", 2)])
    assert found(forward) == found(backward) == {("H_Abstraction", "as_written")}


def test_the_participant_order_does_not_change_the_answer_or_the_evidence() -> None:
    a = derive([("[CH]=O", 2), ("C", 1)], [("C=O", 1), ("[CH3]", 2)])
    b = derive([("C", 1), ("[CH]=O", 2)], [("[CH3]", 2), ("C=O", 1)])
    assert [(m.family, m.direction, m.evidence) for m in a.matches] == [
        (m.family, m.direction, m.evidence) for m in b.matches
    ]
    assert a.matches[0].evidence and ">>" in a.matches[0].evidence


def test_a_singlet_carbene_inserts_and_a_triplet_does_not() -> None:
    singlet = derive([("[CH2]", 1), ("C", 1)], [("CC", 1)])
    assert ("1,2_Insertion_carbene", "as_written") in found(singlet)
    triplet = derive([("[CH2]", 3), ("C", 1)], [("CC", 1)])
    assert "1,2_Insertion_carbene" not in {m.family for m in triplet.matches}


def test_ho2_elimination_from_a_peroxy_radical() -> None:
    result = derive([("CCO[O]", 2)], [("C=C", 1), ("[O]O", 2)])
    assert ("HO2_Elimination_from_PeroxyRadical", "as_written") in found(result)


def test_an_unmapped_intramolecular_reaction_is_matched_by_its_products() -> None:
    result = derive([("C[CH]C", 2)], [("[CH2]CC", 2)])
    assert found(result) == {("intra_H_migration", "as_written")}


def test_the_enumeration_bound_makes_a_family_inconclusive_not_a_non_match() -> None:
    reactants, products = [("CCCCCCCCCC", 1), ("[OH]", 2)], [("CCCCC[CH]CCCC", 2), ("O", 1)]
    assert ("H_Abstraction", "as_written") in found(derive(reactants, products))
    capped = derive(reactants, products, limits=Limits(max_embeddings=1))
    assert "H_Abstraction" not in {m.family for m in capped.matches}
    assert capped.inconclusive["H_Abstraction"] == "enumeration_limit"
    # No family turns decane and OH into an alcohol and an H atom: unbounded, that is a plain non-match.
    other = [("CCCCCCCCCCO", 1), ("[H]", 2)]
    assert derive(reactants, other).inconclusive == {}
    assert (
        derive(reactants, other, limits=Limits(max_candidates=2)).inconclusive["H_Abstraction"] == "enumeration_limit"
    )


def test_families_that_are_not_implemented_are_listed_as_not_checked() -> None:
    result = derive([("C", 1), ("[OH]", 2)], [("[CH3]", 2), ("O", 1)])
    assert set(result.checked) == set(IMPLEMENTED_FAMILIES)
    assert "Retroene" in result.not_checked and "H_Abstraction" not in result.not_checked
    assert len(result.checked) + len(result.not_checked) == 134


def test_a_participant_without_a_structure_gives_structures_missing() -> None:
    electron = ParticipantInput(None, -1, 2, False)
    result = derive_reaction([*side(("[CH3]", 2)), electron], side(("[CH3-]", 1)))
    assert (result.status, result.matches) == ("structures_missing", [])


@pytest.mark.parametrize(
    "smiles,multiplicity,reason",
    [
        ("not a smiles (", 1, "smiles_not_readable"),
        ("O=O", 3, "multiplicity_disagrees_with_drawn_radicals"),
    ],
)
def test_a_structure_that_cannot_be_read_gives_structures_unreadable(smiles, multiplicity, reason) -> None:
    result = derive([(smiles, multiplicity), ("C", 1)], [("CC", 1)])
    assert (result.status, result.reason, result.matches) == ("structures_unreadable", reason, [])


# ---- the tests above must be able to fail -------------------------------------------------------------------------


def _recipe_without(kind: str):
    real = derivation_module.apply_recipe

    def broken(recipe, graph):
        return real(tuple(a for a in recipe if a.kind != kind), graph)

    return broken


@pytest.mark.parametrize("dropped", ["FORM_BOND", "BREAK_BOND"])
def test_breaking_the_recipe_stops_the_fixture_families_being_derived(monkeypatch, dropped) -> None:
    monkeypatch.setattr(derivation_module, "apply_recipe", _recipe_without(dropped))
    for _, family, reactants, products in ARC_CASES:
        assert (family, "as_written") not in found(derive(reactants, products))
    if dropped == "FORM_BOND":
        assert derive([("[CH3]", 2), ("[CH3]", 2)], [("CC", 1)]).matches == []


def test_swapping_gain_and_lose_radical_stops_an_abstraction_being_derived(monkeypatch) -> None:
    real = derivation_module.apply_recipe
    swap = {"GAIN_RADICAL": "LOSE_RADICAL", "LOSE_RADICAL": "GAIN_RADICAL"}

    def swapped(recipe, graph):
        return real(tuple(RecipeAction(swap.get(a.kind, a.kind), a.first, a.second, a.amount) for a in recipe), graph)

    monkeypatch.setattr(derivation_module, "apply_recipe", swapped)
    assert derive([("C", 1), ("[OH]", 2)], [("[CH3]", 2), ("O", 1)]).matches == []


def test_the_result_does_not_depend_on_the_hash_seed() -> None:
    script = (
        "import json;from app.chemistry.reaction_families.reaction import *;"
        "side=lambda *s:[ParticipantInput(a,0,b,True) for a,b in s];"
        "r=derive_reaction(side(('[CH]=O',2),('C',1)),side(('C=O',1),('[CH3]',2)));"
        "print(json.dumps([[m.family,m.route,m.direction,m.evidence] for m in r.matches]))"
    )
    outputs = set()
    for seed in ("1", "2024"):
        done = subprocess.run(
            [sys.executable, "-c", script],
            cwd=BACKEND,
            env={"PYTHONHASHSEED": seed, "PATH": "/usr/bin", "PYTHONPATH": str(BACKEND)},
            capture_output=True,
            text=True,
            check=True,
        )
        outputs.add(done.stdout.strip().splitlines()[-1])
    assert len(outputs) == 1 and "H_Abstraction" in outputs.pop()


def families(result) -> set[str]:
    return {m.family for m in result.matches}


def test_ethene_is_not_the_ethylene_biradical() -> None:
    """The identity key is blind to radicals; the electronic state still tells the products apart."""
    result = derive([("[CH3]", 2), ("C[CH2]", 2)], [("C", 1), ("C=C", 1)])
    assert families(result) == {"Disproportionation"}


def test_a_disproportionation_is_not_an_abstraction_when_the_other_side_is_triplet_oxygen() -> None:
    abstraction = derive([("O[O]", 2), ("[CH3]", 2)], [("[O][O]", 3), ("C", 1)])
    assert families(abstraction) == {"H_Abstraction"}
    assert "Disproportionation" not in families(derive([("C", 1), ("[O][O]", 3)], [("[CH3]", 2), ("O[O]", 2)]))


def test_an_allyl_plus_hydrogen_recombination_is_not_a_multiple_bond_addition() -> None:
    result = derive([("[CH2]C=C", 2), ("[H]", 2)], [("CC=C", 1)])
    assert families(result) == {"R_Recombination"}


def test_a_singlet_carbene_carbon_is_not_a_saturated_carbon() -> None:
    from app.chemistry.reaction_families.atom_types import AtomEnv, type_matches

    carbene = AtomEnv(6, 2, 0, 0, 0, 0, 0, 1)
    methane = AtomEnv(6, 4, 0, 0, 0, 0, 0, 0)
    assert type_matches(frozenset({"C2s"}), carbene) and not type_matches(frozenset({"Cs"}), carbene)
    assert type_matches(frozenset({"Cs"}), methane)


def test_a_charged_atom_is_not_typed_as_its_neutral_form() -> None:
    from app.chemistry.reaction_families.atom_types import AtomEnv, type_matches

    cation = AtomEnv(6, 3, 0, 0, 0, 0, 0, 0, 1)
    neutral = AtomEnv(6, 4, 0, 0, 0, 0, 0, 0, 0)
    oxonium = AtomEnv(8, 2, 0, 0, 0, 0, 0, 2, 1)
    assert not type_matches(frozenset({"Cs"}), cation) and type_matches(frozenset({"Cs"}), neutral)
    assert not type_matches(frozenset({"O2s"}), oxonium)
