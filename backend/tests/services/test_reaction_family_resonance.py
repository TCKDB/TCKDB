"""Family templates are matched on the resonance forms of a structure, not only on the drawing that is stored.

Expected forms and families are what RMG-Py gives (``scripts/dev/rmg_resonance_oracle.py``).
"""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest
from rdkit import Chem

from app.chemistry.reaction_families import derivation as derivation_module
from app.chemistry.reaction_families.derivation import Limits
from app.chemistry.reaction_families.forms import form_key, resonance_readings
from app.chemistry.reaction_families.mapped import derive_by_atom_map
from app.chemistry.reaction_families.reaction import ParticipantInput, derive_reaction
from app.chemistry.reaction_families.rmg_groups import parse_adjacency_list
from app.chemistry.reaction_families.structures import prepare_structure

FIXTURE = (
    Path(__file__).resolve().parents[1] / "integration" / "fixtures" / "rmg_resonance_forms" / "reactive_forms.json"
)
ELEMENTS = {"H": 1, "C": 6, "N": 7, "O": 8}
ORDERS = {"S": 1, "D": 2, "T": 3, "B": 1}


def side(*specs: tuple[str, int]) -> list[ParticipantInput]:
    return [ParticipantInput(smiles, 0, multiplicity, True) for smiles, multiplicity in specs]


def derive(reactants, products, **kwargs):
    return derive_reaction(side(*reactants), side(*products), with_evidence=False, **kwargs)


def names(result) -> set[str]:
    return {m.family for m in result.matches}


def _rmg_forms() -> dict[str, list[str]]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["forms"]


def _read_rmg(text: str) -> tuple[int, str]:
    """The multiplicity and form key of one of RMG's adjacency lists."""
    lines = text.strip().splitlines()
    multiplicity = 1
    if lines[0].startswith("multiplicity"):
        multiplicity = int(lines.pop(0).split()[1])
    group = parse_adjacency_list("\n".join(lines))
    index = {atom.index: i for i, atom in enumerate(group.atoms)}
    bonds, benzene = [], []
    for bond in group.bonds:
        low, high = sorted((index[bond.first], index[bond.second]))
        (order,) = bond.orders
        bonds.append((low, high, ORDERS[order]))
        if order == "B":
            benzene.append((low, high))
    elements = [ELEMENTS[next(iter(atom.atom_types))] for atom in group.atoms]
    radicals = [next(iter(atom.radicals)) for atom in group.atoms]
    pairs = [next(iter(atom.lone_pairs)) for atom in group.atoms]
    return multiplicity, form_key(elements, bonds, benzene, radicals, pairs)


@pytest.mark.parametrize("smiles", sorted(_rmg_forms()))
def test_the_reactive_forms_are_those_rmg_reacts(smiles: str) -> None:
    read = [_read_rmg(text) for text in _rmg_forms()[smiles]]
    structure = prepare_structure(smiles, 0, read[0][0])
    forms = resonance_readings(structure)
    assert not forms.capped
    assert {f.key for f in forms.forms if f.reactive} == {key for _, key in read}


#: Reactions RMG-Py gives the family for, whose reacting site is not on the stored drawing.
OTHER_FORM = [
    ("Diels_alder_addition", [("c1ccc2ccccc2c1", 1), ("C#C", 1)], [("C1=CC2C=CC1c1ccccc12", 1)]),
    ("R_Addition_MultipleBond", [("c1ccccc1", 1), ("[H]", 2)], [("[CH]1C=CC=CC1", 2)]),
    ("R_Addition_MultipleBond", [("Cc1ccccc1", 1), ("[CH3]", 2)], [("CC1C=CC=C[C]1C", 2)]),
    (
        "R_Addition_MultipleBond",
        [("c1cc2ccc3cccc4ccc(c1)c2c34", 1), ("[H]", 2)],
        [("[CH]1Cc2cccc3ccc4cccc1c4c23", 2)],
    ),
    (
        "R_Addition_MultipleBond",
        [("c1cc2ccc3ccc4ccc5ccc6ccc1c1c2c3c4c5c61", 1), ("[H]", 2)],
        [("[CH]1Cc2ccc3ccc4ccc5ccc6ccc1c1c2c3c4c5c61", 2)],
    ),
    ("R_Recombination", [("[CH2]C=CC", 2), ("[H]", 2)], [("C=CCC", 1)]),
    ("Disproportionation", [("[NH]N", 2), ("[CH3]", 2)], [("C", 1), ("[N-]=[NH2+]", 1)]),
    ("R_Addition_MultipleBond", [("[H]", 2), ("N#[N+][O-]", 1)], [("[N]=NO", 2)]),
]


@pytest.mark.parametrize("family,reactants,products", OTHER_FORM, ids=lambda v: str(v)[:40])
def test_a_family_that_needs_another_form_is_derived_and_nothing_is_left_open(family, reactants, products) -> None:
    result = derive(reactants, products)
    assert result.status == "derived"
    assert family in names(result), (result.matches, result.inconclusive)
    assert not result.inconclusive


@pytest.mark.parametrize(
    "reactants,products,expected",
    [
        ([("c1ccccc1", 1), ("C#C", 1)], [("C1=CC2C=CC1C=C2", 1)], {"Diels_alder_addition_Aromatic"}),
        ([("[CH]=O", 2), ("[CH3]", 2)], [("C", 1), ("[C-]#[O+]", 1)], {"CO_Disproportionation"}),
    ],
    ids=["benzene_is_not_a_diene", "formyl_has_no_charge_separated_form"],
)
def test_a_form_rmg_does_not_react_gives_no_family(reactants, products, expected) -> None:
    assert names(derive(reactants, products)) == expected


#: The same species drawn two ways: (one reaction, the same reaction with one participant redrawn).
DRAWINGS = [
    ([("[H]", 2), ("N#[N+][O-]", 1)], [("[N]=NO", 2)], [("[H]", 2), ("[N-]=[N+]=O", 1)], [("[N]=NO", 2)]),
    ([("[CH2]C=CC", 2), ("[H]", 2)], [("C=CCC", 1)], [("C=C[CH]C", 2), ("[H]", 2)], [("C=CCC", 1)]),
    (
        [("[NH]N", 2), ("[CH3]", 2)],
        [("C", 1), ("[N-]=[NH2+]", 1)],
        [("[NH-][NH2+]", 2), ("[CH3]", 2)],
        [("C", 1), ("[N-]=[NH2+]", 1)],
    ),
    (
        [("[CH]=O", 2), ("[CH3]", 2)],
        [("C", 1), ("[C-]#[O+]", 1)],
        [("[CH-]=[O+]", 2), ("[CH3]", 2)],
        [("C", 1), ("[C-]#[O+]", 1)],
    ),
    ([("C1=CC=CC=C1", 1), ("[H]", 2)], [("[CH]1C=CC=CC1", 2)], [("c1ccccc1", 1), ("[H]", 2)], [("C1=C[CH]C=CC1", 2)]),
]


@pytest.mark.parametrize("left,right,other_left,other_right", DRAWINGS, ids=range(len(DRAWINGS)))
def test_the_families_do_not_depend_on_the_drawing(left, right, other_left, other_right) -> None:
    first, second = derive(left, right), derive(other_left, other_right)
    assert names(first) == names(second) != set()
    assert first.inconclusive == second.inconclusive


def _shuffled(smiles: str, seed: int) -> str:
    mol = Chem.AddHs(Chem.MolFromSmiles(smiles))
    order = list(range(mol.GetNumAtoms()))
    random.Random(seed).shuffle(order)
    return Chem.MolToSmiles(Chem.RenumberAtoms(mol, order), canonical=False)


@pytest.mark.parametrize("family,reactants,products", OTHER_FORM, ids=lambda v: str(v)[:40])
def test_the_families_do_not_depend_on_atom_order_or_direction(family, reactants, products) -> None:
    expected = names(derive(reactants, products))
    for seed in range(2):
        again = derive(
            [(_shuffled(s, seed), m) for s, m in reversed(reactants)], [(_shuffled(s, seed), m) for s, m in products]
        )
        assert names(again) == expected
    assert family in names(derive(products, reactants))


def _allyl_map(hydrogen_on: int) -> set[tuple[str, str]]:
    """Allyl drawn ``[CH2]C=C`` plus H to propene, the map putting the H atom on carbon 0 or 2 of the allyl.

    Atoms: allyl C0 C1 C2, H3-H4 on C0, H5 on C1, H6-H7 on C2; the H atom. Propene is written ``C=CC``: C0 C1 C2,
    H3-H4 on C0, H5 on C1, H6-H8 on C2 (the methyl).
    """
    reactants = [prepare_structure("[CH2]C=C", 0, 2), prepare_structure("[H]", 0, 2)]
    products = [prepare_structure("C=CC", 0, 1)]
    if hydrogen_on == 2:  # the carbon the drawing gives no radical becomes the methyl
        allyl = {0: 0, 1: 1, 2: 2, 3: 3, 4: 4, 5: 5, 6: 6, 7: 7}
    else:  # C0 becomes the methyl, C2 the CH2 group
        allyl = {0: 2, 1: 1, 2: 0, 3: 6, 4: 7, 5: 5, 6: 3, 7: 4}
    outcome = derive_by_atom_map(
        reactants,
        products,
        [allyl, {0: 8}],
        [{i: i for i in range(9)}],
        families=("R_Recombination",),
    )
    assert outcome.status == "used" and outcome.result is not None
    return {(m.family, m.direction) for m in outcome.result.matches}


@pytest.mark.parametrize("carbon", [0, 2])
def test_the_atom_map_route_reads_the_same_forms_on_its_own_atom_numbers(carbon: int) -> None:
    assert _allyl_map(carbon) == {("R_Recombination", "as_written")}


@pytest.mark.parametrize("limits", [Limits(max_forms=1), Limits(max_total_candidates=0)], ids=["forms", "work"])
def test_a_search_cut_short_by_a_bound_is_inconclusive_and_not_a_non_match(limits: Limits) -> None:
    reactants, products = [("[NH]N", 2), ("[CH3]", 2)], [("C", 1), ("[N-]=[NH2+]", 1)]
    assert "Disproportionation" in names(derive(reactants, products))
    result = derive(reactants, products, families=("Disproportionation",), limits=limits)
    assert names(result) == set()
    assert result.inconclusive == {"Disproportionation": "resonance_form_limit"}


@pytest.mark.parametrize(
    "reactants,products",
    [
        ([("c1ccc2cc3cc4cc5ccccc5cc4cc3cc2c1", 1), ("[H]", 2)], [("[CH]1C=c2cc3cc4cc5ccccc5cc4cc3cc2=CC1", 2)]),
        ([("[CH2]C=CC=CC=CC=CC=CC=CC=CC=C", 2)], [("C=CC=CC=CC=CC=CC=CC=CC=C[CH2]", 2)]),
    ],
    ids=["pentacene", "long_conjugated_radical"],
)
def test_a_large_conjugated_molecule_is_searched_within_the_bounds(reactants, products, monkeypatch) -> None:
    real = derivation_module.apply_recipe
    applied: list[int] = []
    monkeypatch.setattr(derivation_module, "apply_recipe", lambda *a: applied.append(1) or real(*a))
    result = derive(reactants, products)
    assert result.status == "derived"
    assert len(applied) <= Limits().max_total_candidates
