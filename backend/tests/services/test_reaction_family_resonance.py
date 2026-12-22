"""Family templates are matched on the resonance forms of a structure, not only on the drawing that is stored.

Expected forms and families are what RMG-Py gives (``scripts/dev/rmg_resonance_oracle.py``).
"""

from __future__ import annotations

import json
import random
from collections import Counter
from pathlib import Path

import pytest
from rdkit import Chem

from app.chemistry.reaction_families import derivation as derivation_module
from app.chemistry.reaction_families import forms as forms_module
from app.chemistry.reaction_families.derivation import Limits
from app.chemistry.reaction_families.forms import form_key, resonance_readings
from app.chemistry.reaction_families.mapped import derive_by_atom_map
from app.chemistry.reaction_families.reaction import ParticipantInput, derive_reaction
from app.chemistry.reaction_families.rmg_groups import parse_adjacency_list
from app.chemistry.reaction_families.structures import prepare_structure

FIXTURE = (
    Path(__file__).resolve().parents[1] / "integration" / "fixtures" / "rmg_resonance_forms" / "reactive_forms.json"
)
ELEMENTS = {"H": 1, "C": 6, "N": 7, "O": 8, "S": 16}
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
    ("R_Recombination", [("S[C]=C", 2), ("[H]", 2)], [("CC#S", 1)]),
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
    "reactants,products,expected,applications",
    [
        (
            [("c1ccc2cc3cc4cc5ccccc5cc4cc3cc2c1", 1), ("[H]", 2)],
            [("[CH]1C=c2cc3cc4cc5ccccc5cc4cc3cc2=CC1", 2)],
            {"R_Addition_MultipleBond"},
            400,
        ),
        (
            [("c1cc2ccc3ccc4ccc5ccc6ccc1c1c2c3c4c5c61", 1), ("[H]", 2)],
            [("[CH]1Cc2ccc3ccc4ccc5ccc6ccc1c1c2c3c4c5c61", 2)],
            {"R_Addition_MultipleBond"},
            600,
        ),
        ([("[CH2]C=CC=CC=CC=CC=CC=CC=CC=C", 2)], [("C=CC=CC=CC=CC=CC=CC=CC=C[CH2]", 2)], set(), 1200),
    ],
    ids=["pentacene", "coronene", "long_conjugated_radical"],
)
def test_a_large_conjugated_molecule_is_searched_within_the_bounds(
    reactants, products, expected, applications, monkeypatch
) -> None:
    real = derivation_module.apply_recipe
    applied: list[int] = []
    monkeypatch.setattr(derivation_module, "apply_recipe", lambda *a: applied.append(1) or real(*a))
    result = derive(reactants, products)
    assert result.status == "derived"
    assert names(result) == expected
    assert not result.inconclusive
    assert len(applied) <= applications


#: Molecules with many resonance structures of which only a few react: hydrogen abstraction from each.
MANY_STRUCTURES = [
    ("Nc1ncnc2[nH]cnc12", "[NH]c1ncnc2[nH]cnc12"),
    ("Cc1ccc([N+](=O)[O-])cc1[N+](=O)[O-]", "[CH2]c1ccc([N+](=O)[O-])cc1[N+](=O)[O-]"),
    (
        "Cc1c([N+](=O)[O-])cc([N+](=O)[O-])cc1[N+](=O)[O-]",
        "[CH2]c1c([N+](=O)[O-])cc([N+](=O)[O-])cc1[N+](=O)[O-]",
    ),
]


@pytest.mark.parametrize("molecule,radical", MANY_STRUCTURES, ids=["adenine", "dinitrotoluene", "trinitrotoluene"])
def test_an_ordinary_molecule_with_many_structures_leaves_nothing_open(molecule: str, radical: str) -> None:
    result = derive([(molecule, 1), ("[OH]", 2)], [(radical, 2), ("O", 1)])
    assert names(result) == {"H_Abstraction"}
    assert not result.inconclusive


def test_a_family_whose_elements_are_absent_is_not_left_open_by_a_cut_list(monkeypatch) -> None:
    monkeypatch.setattr(forms_module, "MAX_STATES", 4)
    result = derive([("Nc1ncnc2[nH]cnc12", 1), ("[OH]", 2)], [("[NH]c1ncnc2[nH]cnc12", 2), ("O", 1)])
    assert result.inconclusive
    assert not set(result.inconclusive) & {"Br_Abstraction", "Cl_Abstraction", "F_Abstraction", "Li_Abstraction"}


HETEROAROMATIC = [
    ("Nc1ncnc2[nH]cnc12", 1),
    ("c1ncc2[nH]cnc2n1", 1),
    ("[NH]c1ncnc2[nH]cnc12", 2),
    ("[NH]c1nc(=O)c2nc[nH]c2[nH]1", 2),
]


def _form_keys(smiles: str, multiplicity: int) -> tuple[bool, Counter]:
    found = resonance_readings(prepare_structure(smiles, 0, multiplicity))
    return found.capped, Counter((f.key, f.reactive) for f in found.forms)


@pytest.mark.parametrize("cap", [None, 100], ids=["whole", "cut"])
@pytest.mark.parametrize("smiles,multiplicity", HETEROAROMATIC)
def test_the_forms_do_not_depend_on_atom_order(smiles: str, multiplicity: int, cap, monkeypatch) -> None:
    if cap is not None:
        monkeypatch.setattr(forms_module, "MAX_STATES", cap)
    expected = _form_keys(smiles, multiplicity)
    for seed in range(4):
        assert _form_keys(_shuffled(smiles, seed), multiplicity) == expected


def test_a_heteroaromatic_recombination_does_not_depend_on_atom_order() -> None:
    radicals = ["[CH3]", "[NH]c1ncnc2[nH]cnc12"]
    product = "CC12[N-]C=NC(=N)C1=NC=[NH+]2"
    for seed in range(9):
        result = derive([(_shuffled(s, seed), 2) for s in radicals], [(_shuffled(product, seed), 1)])
        assert names(result) == {"R_Recombination"}
        assert not result.inconclusive


#: Reactions for which RMG-Py gives one of the two ring-closing hydrogen shifts and not the other: the other would be
#: read from a Kekule drawing of a ring that stays benzene.
ONE_OF_THE_SHIFTS = [
    ("C1=Cc2ccccc2CC1", "c1cc2c3c(c1)C3CCC2", 1, {"Intra_RH_Add_Exocyclic"}),
    ("C1=Cc2ccccc2C1", "c1cc2c3c(c1)C3CC2", 1, {"Intra_RH_Add_Exocyclic"}),
    ("C1=Cc2ccccc2CC1", "c1cc2c3c(c1)C(CC2)C3", 1, {"Intra_RH_Add_Endocyclic"}),
    ("[CH2]c1cccc2ccccc12", "[CH2]C1=CC2Cc3c1cccc32", 2, {"Intra_RH_Add_Endocyclic"}),
    ("[CH2]c1cccc2ccccc12", "C=C1[CH]C2Cc3c1cccc32", 2, {"Intra_RH_Add_Endocyclic"}),
    ("[CH2]c1cccc2ccccc12", "[CH2]C1=CCC2c3cccc1c32", 2, {"Intra_RH_Add_Exocyclic"}),
    ("C=Cc1ccccc1[CH2]", "[CH2]C1C2=CC=CC1C2=C", 2, {"Intra_RH_Add_Endocyclic", "Intra_R_Add_Exocyclic"}),
]


@pytest.mark.parametrize("reactant,product,multiplicity,expected", ONE_OF_THE_SHIFTS, ids=range(len(ONE_OF_THE_SHIFTS)))
def test_a_form_the_aromaticity_filter_removes_gives_no_family_rmg_does_not(
    reactant: str, product: str, multiplicity: int, expected: set[str]
) -> None:
    result = derive([(reactant, multiplicity)], [(product, multiplicity)])
    assert names(result) == expected
    assert not result.inconclusive


NITRO = "[N+](=O)[O-]"
TRINITROBENZYL = f"[CH2]c1c({NITRO})cc({NITRO})cc1{NITRO}"
TRINITROMETHYL = "O=[N+]([O-])[C]([N+](=O)[O-])[N+](=O)[O-]"

#: Radicals beside charge-separated groups: the charge filter drops the drawing with the radical on the reacting atom.
BESIDE_CHARGES = [
    (TRINITROBENZYL, "[H]", f"Cc1c({NITRO})cc({NITRO})cc1{NITRO}"),
    (f"[O]c1c({NITRO})cc({NITRO})cc1{NITRO}", "[H]", f"Oc1c({NITRO})cc({NITRO})cc1{NITRO}"),
    (TRINITROMETHYL, "[H]", "O=[N+]([O-])C([N+](=O)[O-])[N+](=O)[O-]"),
    (TRINITROMETHYL, "[CH3]", "CC([N+](=O)[O-])([N+](=O)[O-])[N+](=O)[O-]"),
    ("[N-]=[N+]=N[CH]N=[N+]=[N-]", "[H]", "[N-]=[N+]=NCN=[N+]=[N-]"),
]


@pytest.mark.parametrize(
    "radical,partner,product",
    BESIDE_CHARGES,
    ids=["trinitrobenzyl", "picryloxyl", "trinitromethyl_H", "trinitromethyl_CH3", "diazidomethyl"],
)
def test_a_radical_beside_charge_separated_groups_recombines(radical: str, partner: str, product: str) -> None:
    result = derive([(radical, 2), (partner, 2)], [(product, 1)])
    assert "R_Recombination" in names(result), (result.matches, result.inconclusive)
    assert not result.inconclusive


#: A ring double bond held on an atom with two of them (a ring cumulene or a ring S(IV)) stays where it is drawn.
RING_CUMULENES = [
    ("R_Addition_MultipleBond", [("C1=C=CN=CC=1", 1), ("[H]", 2)], [("[c]1ccncc1", 2)]),
    ("R_Addition_MultipleBond", [("C1=C=CN=CC=1", 1), ("[CH3]", 2)], [("Cc1ccnc[c]1", 2)]),
    ("R_Recombination", [("[CH2]C1=C=CC=S1", 2), ("[H]", 2)], [("CC1=C=CC=S1", 1)]),
    ("H_Abstraction", [("CC1=C=CC=S1", 1), ("[OH]", 2)], [("[CH2]C1=C=CC=S1", 2), ("O", 1)]),
    ("Ketoenol", [("[CH2]c1cccs1", 2)], [("[CH2]C1=C=CC=S1", 2)]),
]


@pytest.mark.parametrize("family,reactants,products", RING_CUMULENES, ids=lambda v: str(v)[:40])
def test_a_ring_cumulene_keeps_its_families(family, reactants, products) -> None:
    result = derive(reactants, products)
    expected = "intra_H_migration" if family == "Ketoenol" else family
    assert expected in names(result), (result.matches, result.inconclusive)


@pytest.mark.parametrize(
    "smiles,multiplicity",
    [
        ("C1=C=CN=CC=1", 1),
        ("[CH2]C1=C=CC=S1", 2),
        ("[CH2]C1=SC=C=C1", 2),
        ("C1=S=CC=C1", 1),
        ("CC1=C=CC=S1", 1),
        ("[CH2]C1=CC2Cc3c1cccc32", 2),
    ],
)
def test_no_form_gives_an_atom_more_bonds_than_it_can_hold(smiles: str, multiplicity: int) -> None:
    for form in resonance_readings(prepare_structure(smiles, 0, multiplicity)).forms:
        for atom, element in enumerate(form.structure.elements):
            held = sum(order for low, high, order in form.structure.bonds if atom in (low, high))
            assert element != 6 or held <= 4, form.key


def test_a_ring_that_only_the_symmetrised_ring_set_holds_does_not_unmake_an_aromatic_ring() -> None:
    radical = prepare_structure("[CH2]C1=CC2Cc3c1cccc32", 0, 2)
    assert any(form.structure.benzene for form in resonance_readings(radical).forms)


DMSO = ("CS(C)=O", "C[S+](C)[O-]")
SULFINYL = ("C[S]=O", "C[S+][O-]")
SULFONE = ("CS(C)(=O)=O", "C[S+](C)(=O)[O-]", "C[S+2](C)([O-])[O-]")
SULFONYL = ("C[S](=O)=O", "C[S+]([O-])=O")
PHOSPHINE_OXIDE = ("CP(C)(C)=O", "C[P+](C)(C)[O-]")
PHOSPHINOYL = ("C[P](C)=O", "C[P+](C)[O-]")


@pytest.mark.parametrize(
    "radicals,products",
    [(SULFINYL, DMSO), (SULFONYL, SULFONE), (PHOSPHINOYL, PHOSPHINE_OXIDE)],
    ids=["sulfoxide", "sulfone", "phosphine_oxide"],
)
def test_an_oxide_recombines_whichever_way_each_side_is_drawn(radicals, products) -> None:
    for radical in radicals:
        for product in products:
            left, right = [(radical, 2), ("[CH3]", 2)], [(product, 1)]
            for result in (derive(left, right), derive(right, left)):
                assert "R_Recombination" in names(result), (radical, product, result.inconclusive)


def test_the_atom_map_route_takes_an_oxide_drawn_either_way() -> None:
    for radical in SULFINYL:
        for product in DMSO:
            left = [prepare_structure(radical, 0, 2), prepare_structure("[CH3]", 0, 2)]
            right = prepare_structure(product, 0, 1)
            joined = Chem.CombineMols(left[0].mol, left[1].mol)
            sulfur = left[0].elements.index(16)
            pattern = Chem.RWMol()
            for atom in joined.GetAtoms():
                pattern.AddAtom(Chem.Atom(atom.GetAtomicNum()))
            for bond in joined.GetBonds():
                pattern.AddBond(bond.GetBeginAtomIdx(), bond.GetEndAtomIdx(), Chem.BondType.SINGLE)
            pattern.AddBond(sulfur, left[0].size + left[1].elements.index(6), Chem.BondType.SINGLE)
            whole = Chem.RWMol()
            for element in right.elements:
                whole.AddAtom(Chem.Atom(element))
            for low, high, _ in right.bonds:
                whole.AddBond(low, high, Chem.BondType.SINGLE)
            for mol in (pattern, whole):
                mol.UpdatePropertyCache(strict=False)
            match = whole.GetSubstructMatch(pattern)
            assert len(match) == right.size
            maps = [dict(enumerate(range(left[0].size))), {i: left[0].size + i for i in range(left[1].size)}]
            outcome = derive_by_atom_map(left, [right], maps, [{atom: i for i, atom in enumerate(match)}])
            assert "R_Recombination" in {m.family for m in outcome.result.matches}, (radical, product)


@pytest.mark.parametrize(
    "carbenes,product",
    [
        (("C[C]O", "C[C-]=[OH+]"), "C=CO"),
        (("C[C]N", "C[C-]=[NH2+]"), "C=CN"),
        (("C[C]OC", "C[C-]=[O+]C"), "C=COC"),
        (("C[C]S", "C[C-]=[SH+]"), "C=CS"),
        (("CC[C]O", "CC[C-]=[OH+]"), "CC=CO"),
        (("C[C]C",), "C=CC"),
    ],
    ids=lambda v: str(v)[:20],
)
def test_a_singlet_carbene_beside_a_lone_pair_keeps_its_rmg_family(carbenes, product) -> None:
    for carbene in carbenes:
        assert names(derive([(carbene, 1)], [(product, 1)])) == {"Singlet_Carbene_Intra_Disproportionation"}


@pytest.mark.parametrize("smiles", ["[CH2]C1=CC2Cc3c1cccc32", "[CH2]C12CC3Cc4c3ccc1c42"])
def test_the_forms_of_a_strained_cage_do_not_depend_on_atom_order(smiles: str) -> None:
    expected = _form_keys(smiles, 2)
    for seed in range(20):
        assert _form_keys(_shuffled(smiles, seed), 2) == expected
