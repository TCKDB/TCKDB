"""Deriving reaction families from structures alone (no atom map, no database)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from rdkit import Chem
from tckdb_schemas.chemistry.resonance import resonance_forms

from app.chemistry.reaction_families import derivation as derivation_module
from app.chemistry.reaction_families import recipe as recipe_module
from app.chemistry.reaction_families.derivation import IMPLEMENTED_FAMILIES, Limits
from app.chemistry.reaction_families.reaction import (
    ParticipantInput,
    derive_reaction,
)
from app.chemistry.reaction_families.recipe import (
    WorkGraph,
    _charge_pattern,
    carbene_radical,
    fragment_key,
    graph_of,
)
from app.chemistry.reaction_families.rmg_groups import EXCLUDED_FAMILY_PREFIXES, RecipeAction, family_names
from app.chemistry.reaction_families.structures import prepare_structure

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
    assert "Cation_R_Recombination" in result.not_checked and "H_Abstraction" not in result.not_checked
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


@pytest.mark.parametrize(
    "reactants,products",
    [
        ([("[C-]#[O+]", 1), ("[CH3]", 2)], [("C[C]=O", 2)]),
        ([("[H]", 2), ("[C-]#[S+]", 1)], [("S=[CH]", 2)]),
    ],
)
def test_addition_to_charge_separated_co_and_cs_is_the_carbene_addition_family(reactants, products) -> None:
    result = derive(reactants, products)
    assert result.status == "derived"
    assert families(result) == {"R_Addition_CSm" if "S" in reactants[1][0] else "R_Addition_COm"}


def test_addition_to_a_carbon_carbon_double_bond_is_still_found() -> None:
    assert "R_Addition_MultipleBond" in families(derive([("C=C", 1), ("[CH3]", 2)], [("[CH2]CC", 2)]))


def _key_of(smiles: str, multiplicity: int):
    structure = prepare_structure(smiles, 0, multiplicity)
    return fragment_key(graph_of(structure), range(structure.size))


def test_fragment_key_does_not_tell_a_charge_separated_acetyl_from_acetyl() -> None:
    assert _key_of("C[C-]=[O+]", 2) == _key_of("C[C]=O", 2)
    assert _key_of("C[C]=O", 2) == _key_of("C[C]=O", 2)


def test_fragment_key_does_not_tell_resonance_drawings_of_one_species_apart() -> None:
    allyl = prepare_structure("[CH2]C=C", 0, 2)
    graph = graph_of(allyl)
    carbons = [i for i, element in enumerate(allyl.elements) if element == 6]
    terminal = next(c for c in carbons if allyl.radicals[c])
    middle = next(c for c in carbons if c != terminal and (min(c, terminal), max(c, terminal)) in graph.bonds)
    far = next(c for c in carbons if c not in (terminal, middle))
    flipped = WorkGraph(
        list(graph.elements),
        [1 if i == far else 0 if i == terminal else r for i, r in enumerate(graph.radicals)],
        list(graph.lone_pairs),
        {**graph.bonds, tuple(sorted((terminal, middle))): 2, tuple(sorted((middle, far))): 1},
        set(),
    )
    assert fragment_key(flipped, range(allyl.size)) == fragment_key(graph, range(allyl.size))


def test_the_ethylene_biradical_is_still_not_ethene() -> None:
    assert _key_of("C=C", 1) != _key_of("[CH2][CH2]", 3)


def test_forbidden_reactant_group_rejects_ho2_disproportionation_to_singlet_o2() -> None:
    result = derive([("O[O]", 2), ("[NH2]", 2)], [("N", 1), ("O=O", 1)])
    assert "Disproportionation" not in families(result)


def test_forbidden_groups_rule_out_h_abstraction_either_way_round_with_rmgs_product_labels() -> None:
    result = derive([("[CH2][CH2]", 3), ("C", 1)], [("C[CH2]", 2), ("[CH3]", 2)])
    assert "H_Abstraction" not in families(result)


def _group_and_structure(group_text: str, smiles: str):
    from app.chemistry.reaction_families.group_query import compile_group
    from app.chemistry.reaction_families.rmg_groups import parse_adjacency_list

    group = parse_adjacency_list(group_text)
    structure = prepare_structure(smiles, 0, 1)
    embeddings, truncated = compile_group(group).embeddings(structure, 400)
    assert embeddings and not truncated
    return group, embeddings


@pytest.mark.parametrize(
    "labels,fires",
    [
        ({0: "*1", 1: "*2"}, True),  # the molecule's labels are exactly the group's
        ({0: "*1"}, False),  # the group names a label the molecule lacks
        ({0: "*1", 1: "*2", 2: "*3"}, False),  # the molecule has a label the group lacks
        ({0: "*2", 1: "*1"}, True),  # labelled atoms may sit at either end of a symmetric group
        ({2: "*1", 1: "*2"}, False),  # a labelled atom outside the match is not pinned to its group atom
    ],
)
def test_forbidden_group_fires_only_when_its_labels_are_the_molecules_labels(labels, fires) -> None:
    from app.chemistry.reaction_families.group_query import matches_with_labels

    group, embeddings = _group_and_structure("1 *1 Cs u0 {2,S}\n2 *2 Cs u0 {1,S}\n", "CC")
    assert matches_with_labels(group, embeddings, labels) is fires


def test_a_label_on_the_wrong_group_atom_does_not_fire() -> None:
    from app.chemistry.reaction_families.group_query import matches_with_labels

    group, embeddings = _group_and_structure("1 *1 Cs u0 {2,S}\n2 *2 Cs u0 {3,S} {1,S}\n3 *3 Cs u0 {2,S}\n", "CCC")
    # In propane the middle carbon is atom 1; the group's middle atom is *2.
    assert matches_with_labels(group, embeddings, {0: "*1", 1: "*2", 2: "*3"}) is True
    assert matches_with_labels(group, embeddings, {1: "*1", 0: "*2", 2: "*3"}) is False


def test_cdd_is_a_carbon_with_two_double_bonds_and_nothing_else() -> None:
    from app.chemistry.reaction_families.atom_types import AtomEnv, is_supported, type_matches

    assert is_supported("Cdd")
    allene_centre = AtomEnv(6, 0, 2, 0, 0, 0, 0, 0)
    carbon_dioxide = AtomEnv(6, 0, 2, 0, 0, 2, 0, 0)
    methylene = AtomEnv(6, 2, 1, 0, 0, 0, 0, 0)
    assert type_matches(frozenset({"Cdd"}), allene_centre)
    assert type_matches(frozenset({"Cdd"}), carbon_dioxide)
    assert not type_matches(frozenset({"Cdd"}), methylene)
    assert not type_matches(frozenset({"Cdd"}), AtomEnv(6, 0, 2, 0, 0, 0, 0, 1))  # carbene lone pair
    assert not type_matches(frozenset({"Cdd"}), AtomEnv(6, 0, 2, 0, 0, 0, 0, 0, 1))  # charged


def test_the_derivation_method_version_is_six() -> None:
    assert derive([("[CH3]", 2), ("[CH3]", 2)], [("CC", 1)]).method_version == "6"


@pytest.mark.parametrize("monoxide", ["[C]=O", "[C-]#[O+]"])
def test_carbon_monoxide_gives_the_same_families_whichever_way_it_is_drawn(monoxide) -> None:
    for radical in ("[CH3]", "[H]"):
        product = ("C", 1) if radical == "[CH3]" else ("[H][H]", 1)
        result = derive([(radical, 2), ("[CH]=O", 2)], [product, (monoxide, 1)])
        assert families(result) == {"CO_Disproportionation"}, (radical, monoxide)


@pytest.mark.parametrize(
    ("radical", "adduct", "monochalcogenide"),
    [
        ("[CH3]", "C[C]=O", "[C]=O"),
        ("[CH3]", "C[C]=O", "[C-]#[O+]"),
        ("[H]", "[CH]=S", "[C]=S"),
        ("[H]", "[CH]=S", "[C-]#[S+]"),
    ],
)
def test_addition_to_carbon_monoxide_or_monosulfide_is_its_own_family_whichever_way_it_is_drawn(
    radical, adduct, monochalcogenide
) -> None:
    result = derive([(radical, 2), (monochalcogenide, 1)], [(adduct, 2)])
    assert result.status == "derived"
    assert families(result) == {"R_Addition_CSm" if "S" in monochalcogenide else "R_Addition_COm"}


@pytest.mark.parametrize("drawing", ["[C]=O", "[C]=S"])
def test_a_triplet_monoxide_is_read_as_drawn(drawing) -> None:

    structure = prepare_structure(drawing, 0, 3)
    assert sum(structure.radicals) == 2


def test_fragment_key_does_not_tell_charge_resonance_drawings_of_one_species_apart() -> None:
    assert _key_of("N#[N+][O-]", 1) == _key_of("[N-]=[N+]=O", 1)


@pytest.mark.parametrize("nitrous_oxide", ["N#[N+][O-]", "[N-]=[N+]=O"])
def test_a_product_drawn_with_its_charges_elsewhere_is_still_the_built_species(nitrous_oxide) -> None:
    result = derive([("[N-]=[N+]([H])[O]", 2)], [("[H]", 2), (nitrous_oxide, 1)])
    assert families(result) == {"R_Addition_MultipleBond"}


@pytest.mark.parametrize(
    ("count", "expected"),
    [
        (4, {"*1": "*2", "*2": "*1", "*3": "*3", "*4": "*4"}),
        (5, {"*1": "*2", "*2": "*1", "*3": "*3", "*4": "*5", "*5": "*4"}),
        (
            8,
            {"*1": "*2", "*2": "*1", "*3": "*3", "*4": "*5", "*5": "*4", "*6": "*8", "*7": "*7", "*8": "*6"},
        ),
    ],
)
def test_the_products_of_an_intra_h_migration_are_relabelled_as_rmg_relabels_them(count, expected) -> None:
    from app.chemistry.reaction_families.derivation import product_labels

    labels = {atom: f"*{atom + 1}" for atom in range(count)}
    assert {atom: product_labels("intra_H_migration", labels)[atom] for atom in labels} == {
        atom: expected[label] for atom, label in labels.items()
    }
    assert product_labels("H_Abstraction", {0: "*1", 1: "*2", 2: "*3"}) == {0: "*3", 1: "*2", 2: "*1"}
    assert product_labels("Disproportionation", {0: "*1", 1: "*2"}) == {0: "*1", 1: "*2"}


def test_a_product_that_cannot_be_built_is_not_checked_not_ruled_out(monkeypatch) -> None:
    reactants, products = [("C", 1), ("[OH]", 2)], [("[CH3]", 2), ("O", 1)]
    assert families(derive(reactants, products)) == {"H_Abstraction"}
    monkeypatch.setattr(derivation_module, "fragment_structure", lambda graph, atoms: None)
    result = derive(reactants, products)
    assert "H_Abstraction" not in families(result)
    assert result.inconclusive.get("H_Abstraction") == "enumeration_limit"


@pytest.mark.parametrize(
    ("reactants", "products"),
    [
        ([("[NH]N", 2)], [("[N-][NH3+]", 2)]),
        ([("[N-][NH3+]", 2)], [("[NH]N", 2)]),
    ],
)
def test_a_one_two_hydrogen_shift_between_aminonitrene_and_hydrazinyl_is_intra_h_migration(reactants, products) -> None:
    assert "intra_H_migration" in families(derive(reactants, products))


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (("[NH-][NH2+]", 2), ("[NH]N", 2)),
        (("[O-][N+]=O", 2), ("[O]N=O", 2)),
        (("[NH-][NH+]", 3), ("[NH][NH]", 3)),
    ],
)
def test_fragment_key_links_a_radical_beside_a_lone_pair_with_its_charge_separated_drawing(first, second) -> None:
    assert _key_of(*first) == _key_of(*second)


@pytest.mark.parametrize(
    ("reactants", "products"),
    [
        ([("[C-]#[O+]", 1), ("[CH3]", 2)], [("C[C-]=[O+]", 2)]),
        ([("[H]", 2), ("[C-]#[S+]", 1)], [("[CH-]=[S+]", 2)]),
    ],
)
def test_addition_to_co_or_cs_is_its_own_family_when_the_product_is_drawn_charge_separated(
    reactants, products
) -> None:
    result = derive(reactants, products)
    assert result.status == "derived"
    assert families(result) == {"R_Addition_CSm" if "S" in reactants[1][0] else "R_Addition_COm"}


def test_a_built_product_with_a_carbon_lone_pair_and_an_unpaired_electron_is_refused() -> None:
    def refused(smiles: str, multiplicity: int) -> bool:
        structure = prepare_structure(smiles, 0, multiplicity)
        return carbene_radical(graph_of(structure), range(structure.size))

    assert refused("C[C-]=[O+]", 2)
    assert not refused("C[C]=O", 2)
    assert not refused("[CH2]", 1)  # a carbene lone pair with no unpaired electron


def _own_resonance_patterns(smiles: str, multiplicity: int) -> set:
    structure = prepare_structure(smiles, 0, multiplicity)
    forms, _ = resonance_forms(structure.mol)
    return {_charge_pattern(form) for form in forms}


def _count_resonance_calls(monkeypatch) -> list[int]:
    calls = [0]
    original = recipe_module.resonance_forms

    def counted(*args, **kwargs):
        calls[0] += 1
        return original(*args, **kwargs)

    monkeypatch.setattr(recipe_module, "resonance_forms", counted)
    return calls


@pytest.mark.parametrize(
    ("smiles", "multiplicity"),
    [
        ("[CH2]c1ccc(cc1)[N+](=O)[O-]", 2),
        ("[O]c1ccc(cc1)[N+](=O)[O-]", 2),
        ("[CH2]C=CC=CC=CC=C[N+](=O)[O-]", 2),
    ],
)
def test_a_radical_with_a_nitro_group_keeps_every_resonance_pattern_with_a_bounded_search(
    smiles, multiplicity, monkeypatch
) -> None:
    structure = prepare_structure(smiles, 0, multiplicity)
    calls = _count_resonance_calls(monkeypatch)
    key = fragment_key(graph_of(structure), range(structure.size))
    assert key is not None
    patterns = key.patterns
    assert calls[0] <= 4
    assert patterns >= _own_resonance_patterns(smiles, multiplicity)


def test_an_abstraction_giving_a_diamino_phenoxyl_is_derived_with_a_bounded_resonance_search(monkeypatch) -> None:
    calls = _count_resonance_calls(monkeypatch)
    result = derive([("[OH]", 2), ("Nc1ccc(O)cc1N", 1)], [("O", 1), ("[O]c1ccc(N)c(N)c1", 2)])
    assert "H_Abstraction" in families(result)
    assert calls[0] <= 40


def test_a_diazo_phenoxyl_drawn_two_ways_is_one_species() -> None:
    assert _key_of("[O]c1cc(N)c(N)cc1C=[N+]=[N-]", 2) == _key_of("[O]c1cc(N)c(N)cc1[CH-][N+]#N", 2)


# ---- every neutral gas-phase family --------------------------------------------------------------------------------


def test_every_family_of_the_data_set_is_derived_unless_it_is_excluded_by_name() -> None:
    excluded = {name for name in family_names() if name.startswith(("Surface_", "Cation_"))}
    assert len(excluded) == 49
    assert list(IMPLEMENTED_FAMILIES) == sorted(set(family_names()) - excluded)
    assert len(IMPLEMENTED_FAMILIES) == 85
    assert set(EXCLUDED_FAMILY_PREFIXES) == {"Surface_", "Cation_"} and all(EXCLUDED_FAMILY_PREFIXES.values())


NAMED_REACTIONS = {
    "Intra_Disproportionation": ([("[CH2]C[CH2]", 3)], [("C=CC", 1)]),
    "XY_Addition_MultipleBond": ([("CC(C)Cl", 1)], [("C=CC", 1), ("Cl", 1)]),
    "Ketoenol": ([("C=CO", 1)], [("CC=O", 1)]),
    "intra_NO2_ONO_conversion": ([("C[N+](=O)[O-]", 1)], [("CON=O", 1)]),
}


@pytest.mark.parametrize("family", sorted(NAMED_REACTIONS))
@pytest.mark.parametrize("flipped", [False, True], ids=["as_given", "other_way_round"])
def test_a_named_reaction_derives_exactly_its_family(family, flipped) -> None:
    reactants, products = NAMED_REACTIONS[family]
    if flipped:
        reactants, products = products, reactants
    result = derive(reactants, products)
    assert result.status == "derived"
    assert families(result) == {family}


HYDRAZINE_WITHOUT_A_FAMILY = [
    ([("NN", 1)], [("[H][H]", 1), ("[N-]=[NH2+]", 1)]),
    ([("NN", 1)], [("[H][H]", 1), ("N=N", 1)]),
    ([("NN", 1)], [("[NH-][NH3+]", 1)]),
    ([("[NH-][NH3+]", 1)], [("[H][H]", 1), ("N=N", 1)]),
    ([("[N-][NH3+]", 2)], [("[H][H]", 1), ("[N]=N", 2)]),
]


@pytest.mark.parametrize(("reactants", "products"), HYDRAZINE_WITHOUT_A_FAMILY)
def test_a_hydrazine_reaction_rmg_has_no_family_for_derives_nothing(reactants, products) -> None:
    result = derive(reactants, products)
    assert (result.status, result.matches, result.inconclusive) == ("derived", [], {})


def test_an_excluded_family_is_listed_as_not_checked() -> None:
    result = derive([("C", 1), ("[OH]", 2)], [("[CH3]", 2), ("O", 1)])
    assert len(result.checked) == 85 and len(result.not_checked) == 49
    assert all(name.startswith(("Surface_", "Cation_")) for name in result.not_checked)


@pytest.mark.parametrize(
    ("family", "swaps"),
    [
        ("F_Abstraction", {"*1": "*3", "*3": "*1"}),
        ("Cl_Abstraction", {"*1": "*3", "*3": "*1"}),
        ("Br_Abstraction", {"*1": "*3", "*3": "*1"}),
        ("Intra_ene_reaction", {"*1": "*2", "*2": "*1", "*3": "*5", "*5": "*3"}),
        ("6_membered_central_C-C_shift", {"*1": "*3", "*3": "*1", "*4": "*6", "*6": "*4"}),
        ("1,2_shiftC", {"*2": "*3", "*3": "*2"}),
        ("Intra_R_Add_Exo_scission", {"*1": "*3", "*3": "*1"}),
        ("intra_substitutionS_isomerization", {"*2": "*3", "*3": "*2"}),
        ("1,2_XY_interchange", {"*1": "*4", "*4": "*1"}),
        # RMG's reverseMap branch changes no atom label, and these families have no rule of their own.
        ("intra_halogen_migration", {}),
        ("Substitution_O", {}),
        ("1,3_sigmatropic_rearrangement", {}),
    ],
)
def test_the_products_of_an_own_reverse_family_are_relabelled_as_rmg_relabels_them(family, swaps) -> None:
    from app.chemistry.reaction_families.derivation import product_labels

    labels = {atom: f"*{atom + 1}" for atom in range(6)}
    assert product_labels(family, labels) == {atom: swaps.get(label, label) for atom, label in labels.items()}


def test_an_own_reverse_family_with_forbidden_groups_and_no_labelling_rule_is_not_checked(monkeypatch) -> None:
    table = dict(derivation_module._PRODUCT_SWAPS)
    del table["F_Abstraction"]
    monkeypatch.setattr(derivation_module, "_PRODUCT_SWAPS", table)
    derivation_module.prepare_family.cache_clear()
    try:
        assert derivation_module.prepare_family("F_Abstraction") == "product_labels_not_defined"
    finally:
        monkeypatch.undo()
        derivation_module.prepare_family.cache_clear()


def test_a_forbidden_group_rules_out_a_relabelled_product_of_f_abstraction(monkeypatch) -> None:
    # The product CH2CH2F carries a radical beside its new C-F bond, which F_Abstraction forbids of a reactant.
    reaction = ([("[CH2][CH2]", 3), ("FC(F)(F)F", 1)], [("[CH2]CF", 2), ("F[C](F)F", 2)])
    assert "F_Abstraction" not in families(derive(*reaction))
    monkeypatch.setattr(derivation_module, "product_labels", lambda family, labels: dict(labels))
    assert "F_Abstraction" in families(derive(*reaction))


def test_a_long_radical_has_no_family_left_open_by_a_search_bound() -> None:
    result = derive([("[CH2]CCCCCCCCC", 2)], [("C[CH]CCCCCCCC", 2)])
    assert "intra_H_migration" in families(result)
    assert result.inconclusive == {}


def test_a_biradical_recombination_in_a_large_molecule_is_derived() -> None:
    result = derive([("[CH2]CCCCCCCCC[CH2]", 3)], [("C1CCCCCCCCCC1", 1)])
    assert "Birad_recombination" in families(result)


@pytest.mark.parametrize(
    ("family", "smiles", "expected"),
    [
        ("Birad_recombination", "[CH2]CC[CH2]", 2),
        ("Birad_recombination", "[CH2]CCF", 0),
        ("Birad_recombination", "[CH2]C(Cl)C[O]", 2),
        ("intra_halogen_migration", "[CH2]CC[CH2]", 0),
        ("intra_halogen_migration", "[CH2]CCF", 1),
        ("intra_halogen_migration", "[CH2]C(Cl)C[O]", 2),
    ],
)
def test_matching_a_two_piece_template_piece_by_piece_finds_what_one_query_finds(family, smiles, expected) -> None:
    from dataclasses import replace

    multiplicity = 1 + prepare_radicals(smiles)
    structure = prepare_structure(smiles, 0, multiplicity)
    prepared = derivation_module.prepare_family(family)
    seen = 0
    for variant in prepared.variants:
        (compiled,) = variant.compiled
        assert len(compiled.pieces) == 2
        whole = replace(compiled, pieces=()).embeddings(structure, 100_000)
        assert not whole[1]
        assert compiled.embeddings(structure, 100_000) == whole
        seen += len(whole[0])
    assert seen == expected


def prepare_radicals(smiles: str) -> int:
    return sum(a.GetNumRadicalElectrons() for a in Chem.MolFromSmiles(smiles).GetAtoms())


def test_a_family_the_unpaired_electrons_rule_out_is_not_left_open_by_a_search_bound() -> None:
    # Both sides hold one unpaired electron, so a family that pairs two up cannot fit, however large the molecule.
    result = derive([("C=C[C](C)CCCCC=C(C)C", 2)], [("C=CC1(C)CCCCC1[C](C)C", 2)])
    assert result.status == "derived"
    assert "Intra_Disproportionation" not in result.inconclusive
