"""A species as an atom graph with explicit hydrogens, radicals and lone pairs: what a family template is matched on.

A structure is read from a participant's stored SMILES, charge and multiplicity. Anything that cannot be read with
confidence raises :class:`StructureUnreadable`; the reason is a short machine token and is never guessed around.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Final

from rdkit import Chem, rdBase
from tckdb_schemas.chemistry.species_identity import drawn_identity_mol_from_smiles

from app.chemistry.reaction_families.atom_types import AtomEnv

__all__ = ["Structure", "StructureUnreadable", "atom_environments", "prepare_structure"]

BENZENE: Final = "B"
_BOND_ORDER = {Chem.BondType.SINGLE: 1, Chem.BondType.DOUBLE: 2, Chem.BondType.TRIPLE: 3}


class StructureUnreadable(ValueError):
    """The SMILES, charge and multiplicity of a participant do not give one unambiguous electronic structure."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, eq=False)
class Structure:
    """An explicit-hydrogen atom graph. Bond orders are 1, 2, 3; ``benzene`` lists the bonds of benzene rings."""

    smiles: str
    charge: int
    multiplicity: int
    elements: tuple[int, ...]
    radicals: tuple[int, ...]
    lone_pairs: tuple[int, ...]
    charges: tuple[int, ...]
    in_ring: tuple[bool, ...]
    environments: tuple[AtomEnv, ...]
    bonds: tuple[tuple[int, int, int], ...]  # (low, high, order), sorted
    benzene: frozenset[tuple[int, int]]
    mol: Chem.Mol  # explicit hydrogens, kekulized, for substructure matching

    @property
    def size(self) -> int:
        return len(self.elements)


def _check_electrons(mol: Chem.Mol, multiplicity: int) -> tuple[bool, list[int]]:
    """Whether the multiplicity is the drawn radicals' high-spin value, and the atoms carrying radicals."""
    radical_atoms = [a.GetIdx() for a in mol.GetAtoms() if a.GetNumRadicalElectrons()]
    drawn = sum(a.GetNumRadicalElectrons() for a in mol.GetAtoms())
    return multiplicity == drawn + 1, radical_atoms


def _benzene_bonds(mol: Chem.Mol) -> set[tuple[int, int]]:
    """Bonds of six-membered all-carbon aromatic rings, read before the molecule is kekulized."""
    found: set[tuple[int, int]] = set()
    for ring in mol.GetRingInfo().AtomRings():
        if len(ring) != 6:
            continue
        atoms = [mol.GetAtomWithIdx(i) for i in ring]
        if not all(a.GetAtomicNum() == 6 and a.GetIsAromatic() for a in atoms):
            continue
        for k in range(6):
            first, second = ring[k], ring[(k + 1) % 6]
            if mol.GetBondBetweenAtoms(first, second).GetIsAromatic():
                found.add((min(first, second), max(first, second)))
    return found


def atom_environments(
    elements: Sequence[int],
    bonds: Sequence[tuple[int, int, int]],
    benzene: Collection[tuple[int, int]],
    lone_pairs: Sequence[int],
    charges: Sequence[int],
) -> tuple[AtomEnv, ...]:
    """What an atom-type test reads about each atom: its element, the bonds around it, lone pairs and charge."""
    counts = [[0, 0, 0, 0, 0, 0] for _ in elements]  # single, double, triple, benzene, double to O, double to S
    for first, second, order in bonds:
        is_benzene = (first, second) in benzene
        for here, there in ((first, second), (second, first)):
            if is_benzene:
                counts[here][3] += 1
            else:
                counts[here][order - 1] += 1
                if order == 2 and elements[there] == 8:
                    counts[here][4] += 1
                if order == 2 and elements[there] == 16:
                    counts[here][5] += 1
    return tuple(
        AtomEnv(elements[i], c[0], c[1], c[2], c[3], c[4], c[5], lone_pairs[i], charges[i])
        for i, c in enumerate(counts)
    )


#: Carbon monoxide and monosulfide are one species whether drawn ``[C]=O`` or ``[C-]#[O+]`` (the identity key does
#: not tell them apart), but RMG's templates type only the charge-separated drawing, so that is the one derived on.
#: Only the singlet is swapped: a stated triplet is read as drawn.
_CHARGE_SEPARATED = {"[C]=O": "[C-]#[O+]", "[C]=S": "[C-]#[S+]"}


def _charge_separated_monoxide(drawn: Chem.Mol, multiplicity: int) -> Chem.Mol:
    if multiplicity != 1:
        return drawn
    replacement = _CHARGE_SEPARATED.get(Chem.MolToSmiles(drawn))
    return Chem.MolFromSmiles(replacement) if replacement else drawn


def prepare_structure(smiles: str, charge: int, multiplicity: int) -> Structure:
    """The structure of a species, or :class:`StructureUnreadable` when it is not a single clear electronic structure."""
    try:
        with rdBase.BlockLogs():
            drawn = drawn_identity_mol_from_smiles(smiles)
    except ValueError as error:  # CodedValidationError is a ValueError
        raise StructureUnreadable("smiles_not_readable") from error
    drawn = _charge_separated_monoxide(drawn, multiplicity)
    mol = Chem.AddHs(drawn)
    Chem.SanitizeMol(mol)
    if sum(a.GetFormalCharge() for a in mol.GetAtoms()) != charge:
        raise StructureUnreadable("charge_disagrees_with_smiles")
    if mol.GetNumAtoms() == 0:
        raise StructureUnreadable("no_atoms")
    if len(Chem.GetMolFrags(mol)) != 1:
        raise StructureUnreadable("not_one_connected_molecule")
    benzene = _benzene_bonds(mol)
    ring_info = mol.GetRingInfo()
    in_ring = tuple(ring_info.NumAtomRings(i) > 0 for i in range(mol.GetNumAtoms()))
    Chem.Kekulize(mol, clearAromaticFlags=True)
    natural, radical_atoms = _check_electrons(mol, multiplicity)
    radicals = [a.GetNumRadicalElectrons() for a in mol.GetAtoms()]
    if not natural:
        # A singlet is the one case where the multiplicity lowers the drawn radicals: two electrons on one atom pair
        # up into a lone pair (a singlet carbene) and are counted with the lone pairs below. Any other mismatch is a
        # spin state a drawing cannot show.
        if multiplicity == 1 and len(radical_atoms) == 1 and radicals[radical_atoms[0]] == 2:
            radicals[radical_atoms[0]] = 0
        else:
            raise StructureUnreadable("multiplicity_disagrees_with_drawn_radicals")
    table = Chem.GetPeriodicTable()
    bonds: list[tuple[int, int, int]] = []
    valence_used = [0] * mol.GetNumAtoms()
    for bond in mol.GetBonds():
        order = _BOND_ORDER.get(bond.GetBondType())
        if order is None:
            raise StructureUnreadable("bond_type_not_supported")
        first, second = sorted((bond.GetBeginAtomIdx(), bond.GetEndAtomIdx()))
        bonds.append((first, second, order))
        valence_used[first] += order
        valence_used[second] += order
    lone_pairs: list[int] = []
    for atom in mol.GetAtoms():
        i = atom.GetIdx()
        electrons = table.GetNOuterElecs(atom.GetAtomicNum()) - atom.GetFormalCharge()
        free = electrons - valence_used[i] - radicals[i]
        if free < 0 or free % 2:
            raise StructureUnreadable("electron_count_not_closed")
        lone_pairs.append(free // 2)
    elements = tuple(a.GetAtomicNum() for a in mol.GetAtoms())
    charges = tuple(a.GetFormalCharge() for a in mol.GetAtoms())
    environments = atom_environments(elements, bonds, benzene, lone_pairs, charges)
    return Structure(
        smiles=smiles,
        charge=charge,
        multiplicity=multiplicity,
        elements=elements,
        radicals=tuple(radicals),
        lone_pairs=tuple(lone_pairs),
        charges=charges,
        in_ring=in_ring,
        environments=environments,
        bonds=tuple(sorted(bonds)),
        benzene=frozenset(benzene),
        mol=mol,
    )
