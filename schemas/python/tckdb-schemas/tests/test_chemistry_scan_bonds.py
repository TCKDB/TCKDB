"""The bonds a torsion scan turns, read against the molecular graph: rotor bonds, delocalised bonds, geometry pivots."""

from __future__ import annotations

import random

import pytest

pytest.importorskip("rdkit")

from rdkit import Chem  # noqa: E402
from rdkit.Chem import AllChem  # noqa: E402

from tckdb_schemas.chemistry import (  # noqa: E402
    delocalised_pivots,
    geometry_atom_map,
    resonance_forms,
    resonance_multiple_bonds,
    structural_rotor_bonds,
    structural_rotor_count,
)

#: Drawings that exercise every part of the rotor rule: radicals, ions, ylides, ring and closed-shell conjugation.
_DRAWINGS = [
    "[CH2]C=C",
    "C=C[CH2]",
    "C[CH]C=C",
    "C#C[CH2]",
    "[CH2]c1ccccc1",
    "C=C[CH]C=C",
    "[O-][N+](=O)C",
    "C[N+](C)=[CH-]",
    "NC=O",
    "[NH2+]=C[O-]",
    "CC",
    "CCCC",
    "C=CC=C",
    "C[C](C)C=O",
    "[CH2]C=CC=C",
]


def _mol(smiles: str) -> Chem.Mol:
    return Chem.AddHs(Chem.MolFromSmiles(smiles))


def _xyz(smiles: str) -> str:
    """An embedded geometry of the species, as XYZ text, from a fixed seed."""
    mol = _mol(smiles)
    assert AllChem.EmbedMolecule(mol, randomSeed=7) == 0
    AllChem.MMFFOptimizeMolecule(mol)
    return Chem.MolToXYZBlock(mol)


@pytest.mark.parametrize("smiles", _DRAWINGS)
def test_the_rotor_bonds_are_the_rotors_the_count_counts(smiles):
    mol = _mol(smiles)
    assert len(structural_rotor_bonds(mol)) == structural_rotor_count(mol)


@pytest.mark.parametrize("smiles", _DRAWINGS)
def test_a_bond_is_never_both_a_rotor_and_a_delocalised_bond(smiles):
    mol = _mol(smiles)
    assert structural_rotor_bonds(mol).isdisjoint(resonance_multiple_bonds(mol))


@pytest.mark.parametrize(
    "smiles,delocalised,not_delocalised",
    [
        pytest.param("[CH2]C=C", [(0, 1), (1, 2)], [], id="allyl"),
        pytest.param("C=C[CH2]", [(0, 1), (1, 2)], [], id="allyl-drawn-the-other-way"),
        pytest.param("C#C[CH2]", [(1, 2)], [], id="propargyl"),
        pytest.param("C[CH]C=C", [(1, 2)], [(0, 1)], id="crotyl"),
        pytest.param("C[C](C)C=O", [(1, 3)], [(0, 1), (1, 2)], id="alpha-carbonyl-radical"),
        pytest.param("CCC", [], [(0, 1), (1, 2)], id="propane"),
        pytest.param("CC", [], [(0, 1)], id="ethane"),
        pytest.param("C=CC=C", [(0, 1), (2, 3)], [(1, 2)], id="butadiene-keeps-its-single-bond"),
    ],
)
def test_the_delocalised_bonds_of_a_molecule(smiles, delocalised, not_delocalised):
    mol = _mol(smiles)
    found = resonance_multiple_bonds(mol)
    for first, second in delocalised:
        assert frozenset((first, second)) in found, (first, second)
    for first, second in not_delocalised:
        assert frozenset((first, second)) not in found, (first, second)


@pytest.mark.parametrize("smiles", ["[CH2]C=C", "[CH2]C=CC=C", "C=C[CH]C=C", "[CH2]c1ccccc1"])
def test_the_delocalised_bonds_do_not_depend_on_which_end_of_the_molecule_is_which(smiles):
    """No automorphism moves a delocalised bond to a localised one, so any graph match gives the same answer."""
    mol = _mol(smiles)
    found = resonance_multiple_bonds(mol)
    assert found
    graph = Chem.RWMol()
    for atom in mol.GetAtoms():
        graph.AddAtom(Chem.Atom(atom.GetAtomicNum()))
    for bond in mol.GetBonds():
        graph.AddBond(bond.GetBeginAtomIdx(), bond.GetEndAtomIdx(), Chem.BondType.SINGLE)
    swaps = graph.GetMol().GetSubstructMatches(graph.GetMol(), uniquify=False, maxMatches=5000)
    assert len(swaps) > 1
    for match in swaps:
        moved = frozenset(frozenset(match[i] for i in bond) for bond in found)
        assert moved == found


def test_the_delocalised_bonds_of_a_molecule_too_large_to_enumerate_are_read_as_written():
    mol = _mol("".join(["C=C[CH]C"] * 10))
    assert resonance_forms(mol)[1], "the molecule must be too large to enumerate for this test to mean anything"
    found = resonance_multiple_bonds(mol)
    # Each radical centre's bond to its C=C is delocalised, as are the written double bonds.
    radical = next(a.GetIdx() for a in mol.GetAtoms() if a.GetNumRadicalElectrons())
    pi = next(n.GetIdx() for n in mol.GetAtomWithIdx(radical).GetNeighbors() if n.GetSymbol() == "C" and any(
        b.GetBondType() == Chem.BondType.DOUBLE for b in n.GetBonds()))
    assert frozenset((radical, pi)) in found
    assert structural_rotor_bonds(mol).isdisjoint(found)


def test_the_geometry_maps_to_the_species_atoms_by_graph():
    mapped = geometry_atom_map("C[CH]C=C", _xyz("C[CH]C=C"))
    assert mapped is not None
    assert sorted(mapped) == list(range(len(mapped)))
    mol = _mol("C[CH]C=C")
    # The geometry was written in the species' own atom order, so heavy atoms map onto themselves up to symmetry.
    assert [mol.GetAtomWithIdx(i).GetSymbol() for i in mapped] == [a.GetSymbol() for a in mol.GetAtoms()]


#: The geometry ARC records for allyl, atoms in the order ARC wrote them (heavy atoms first, then the hydrogens).
_ALLYL_XYZ = """8
allyl
C       1.22032300   -0.19603700   -0.00000000
C       0.00000000    0.44328800   -0.00000000
C      -1.22032300   -0.19603600    0.00000000
H       2.14795100    0.35923400   -0.00000000
H       1.28193100   -1.27768600   -0.00000000
H       0.00000000    1.52961400   -0.00000000
H      -1.28193000   -1.27768600    0.00000000
H      -2.14795100    0.35923400    0.00000000
"""


def _reordered(xyz_text: str, order: list[int]) -> str:
    """The geometry with its atoms rewritten in a new order: new atom ``i`` is old atom ``order[i]``."""
    _count, comment, *atoms = xyz_text.strip().splitlines()
    assert sorted(order) == list(range(len(atoms)))
    return "\n".join([str(len(atoms)), comment, *(atoms[old] for old in order)]) + "\n"


def _reversed(n: int) -> list[int]:
    return list(range(n))[::-1]


def _shuffled(n: int) -> list[int]:
    order = list(range(n))
    random.Random(11).shuffle(order)
    assert order != sorted(order)
    return order


@pytest.mark.parametrize("make_order", [_reversed, _shuffled], ids=["reversed", "shuffled"])
def test_a_geometry_written_in_another_atom_order_maps_to_the_species_atoms_it_is(make_order):
    smiles = "C[CH]C=C"
    species = _mol(smiles)
    order = make_order(species.GetNumAtoms())
    shuffled = _reordered(_xyz(smiles), order)
    mapped = geometry_atom_map(smiles, shuffled)
    assert mapped is not None
    assert mapped != tuple(range(len(mapped))), "the geometry is not in the species' atom order"
    # The four heavy atoms each sit in a different place in the graph, so each maps to exactly one species atom.
    for new, old in enumerate(order):
        if species.GetAtomWithIdx(old).GetAtomicNum() == 6:
            assert mapped[new] == old, (new, old)
    # Every atom is an atom of its own element, and every bond of the geometry is a bond of the species.
    assert sorted(mapped) == list(range(len(mapped)))
    assert [species.GetAtomWithIdx(i).GetAtomicNum() for i in mapped] == [
        species.GetAtomWithIdx(old).GetAtomicNum() for old in order
    ]
    for new, old in enumerate(order):
        for neighbour in species.GetAtomWithIdx(old).GetNeighbors():
            assert species.GetBondBetweenAtoms(mapped[new], mapped[order.index(neighbour.GetIdx())]) is not None


@pytest.mark.parametrize("make_order", [_reversed, _shuffled], ids=["reversed", "shuffled"])
def test_pivots_given_in_the_numbering_of_a_reordered_geometry_are_read_on_the_atoms_they_name(make_order):
    smiles = "C[CH]C=C"
    order = make_order(_mol(smiles).GetNumAtoms())
    shuffled = _reordered(_xyz(smiles), order)

    def number(old: int) -> int:
        """The 1-based number in the reordered geometry of the atom the SMILES numbers ``old`` (0-based)."""
        return order.index(old) + 1

    radical_to_vinyl = (number(1), number(2))
    methyl_to_radical = (number(0), number(1))
    assert delocalised_pivots(smiles, shuffled, [radical_to_vinyl]) == (True,)
    assert delocalised_pivots(smiles, shuffled, [methyl_to_radical]) == (False,)
    assert delocalised_pivots(smiles, shuffled, [radical_to_vinyl, methyl_to_radical]) == (True, False)
    assert delocalised_pivots(smiles, shuffled, [methyl_to_radical, radical_to_vinyl]) == (False, True)


def test_the_atoms_of_allyl_written_hydrogens_first_still_map_to_the_carbons_they_are():
    order = [3, 4, 5, 6, 7, 0, 1, 2]
    shuffled = _reordered(_ALLYL_XYZ, order)
    mapped = geometry_atom_map("[CH2]C=C", shuffled)
    assert mapped is not None
    assert mapped != tuple(range(8))
    assert mapped[6] == 1, "the central carbon is atom 7 of the reordered geometry"
    assert {mapped[5], mapped[7]} == {0, 2}, "the two ends of allyl map to the two ends, either way round"
    assert all(index >= 3 for index in mapped[:5]), "the first five atoms are hydrogens"
    # The carbons are now atoms 6, 7 and 8: both bonds are delocalised, and atoms 1 and 2 are not bonded.
    assert delocalised_pivots("[CH2]C=C", shuffled, [(6, 7), (7, 8)]) == (True, True)
    assert delocalised_pivots("[CH2]C=C", shuffled, [(1, 2)]) is None


def test_the_geometry_of_a_different_species_does_not_map():
    assert geometry_atom_map("C[CH]C=C", _xyz("CCCC")) is None
    assert geometry_atom_map("CCO", _xyz("CCN")) is None
    assert geometry_atom_map("CC", "not an xyz") is None
    assert geometry_atom_map("", _xyz("CC")) is None


def test_the_pivots_of_a_crotyl_geometry_say_which_bond_is_delocalised():
    xyz = _xyz("C[CH]C=C")
    # Heavy atoms are numbered in the SMILES order: C1 methyl, C2 radical CH, C3 =CH, C4 =CH2 (1-based).
    assert delocalised_pivots("C[CH]C=C", xyz, [(2, 3)]) == (True,)
    assert delocalised_pivots("C[CH]C=C", xyz, [(1, 2)]) == (False,)
    assert delocalised_pivots("C[CH]C=C", xyz, [(1, 2), (2, 3)]) == (False, True)
    assert delocalised_pivots("C[CH]C=C", xyz, []) == ()


def test_both_pivots_of_an_allyl_geometry_are_delocalised():
    xyz = _xyz("[CH2]C=C")
    assert delocalised_pivots("[CH2]C=C", xyz, [(1, 2), (2, 3)]) == (True, True)


def test_the_pivots_of_a_geometry_that_does_not_match_or_is_not_bonded_are_unknown():
    assert delocalised_pivots("C[CH]C=C", _xyz("CCCC"), [(1, 2)]) is None
    xyz = _xyz("C[CH]C=C")
    assert delocalised_pivots("C[CH]C=C", xyz, [(1, 4)]) is None
    assert delocalised_pivots("C[CH]C=C", xyz, [(1, 99)]) is None
    assert delocalised_pivots("C[CH]C=C", xyz, [(0, 1)]) is None
    assert delocalised_pivots("C[CH]C=C", xyz, [(2, 2)]) is None
    assert delocalised_pivots("not a smiles", xyz, [(1, 2)]) is None


def test_a_molecule_is_accepted_in_place_of_a_smiles():
    xyz = _xyz("C[CH]C=C")
    assert delocalised_pivots(Chem.MolFromSmiles("C[CH]C=C"), xyz, [(2, 3)]) == (True,)


def test_something_that_is_neither_a_smiles_nor_a_molecule_is_refused():
    with pytest.raises(TypeError):
        delocalised_pivots(42, "", [])  # type: ignore[arg-type]
