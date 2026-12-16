"""Which bonds a torsion scan turns, read against the species' molecular graph.

A producer knows a scan by the atoms of a geometry (the two pivot atoms of a dihedral). The thermo-target rule
(:class:`tckdb_schemas.chemistry.RotorFacts`) wants to know how many of those scans turn a delocalised bond, one the
rotor rule does not count as a rotor (the CH2 torsions of allyl). :func:`delocalised_pivots` answers that: it reads the
connectivity of the geometry, matches it to the SMILES graph, and looks the pivot bonds up in
:func:`tckdb_schemas.chemistry.rotors.resonance_multiple_bonds`.
"""

from __future__ import annotations

from collections.abc import Sequence

from rdkit import Chem
from rdkit.Chem import rdDetermineBonds

from tckdb_schemas.chemistry.rotors import resonance_multiple_bonds

__all__ = ["delocalised_pivots", "geometry_atom_map"]


def _graph(mol: Chem.Mol) -> Chem.Mol:
    """The bare graph of a molecule: its elements joined by single bonds, with no charge, radical or bond order."""
    graph = Chem.RWMol()
    for atom in mol.GetAtoms():
        graph.AddAtom(Chem.Atom(atom.GetAtomicNum()))
    for bond in mol.GetBonds():
        graph.AddBond(bond.GetBeginAtomIdx(), bond.GetEndAtomIdx(), Chem.BondType.SINGLE)
    return graph.GetMol()


def _species_mol(mol_or_smiles: str | Chem.Mol) -> Chem.Mol | None:
    """The molecule with explicit hydrogens, or ``None`` when a SMILES does not parse."""
    if isinstance(mol_or_smiles, str):
        parsed = Chem.MolFromSmiles(mol_or_smiles) if mol_or_smiles else None
    elif isinstance(mol_or_smiles, Chem.Mol):
        parsed = mol_or_smiles
    else:
        raise TypeError(f"expected a SMILES string or an RDKit molecule, not {type(mol_or_smiles).__name__}")
    return None if parsed is None else Chem.AddHs(parsed)


def _read_geometry(xyz_text: str) -> Chem.Mol | None:
    """The geometry's atoms joined by the bonds its distances imply, or ``None`` when the text does not parse."""
    try:
        geometry = Chem.MolFromXYZBlock(xyz_text)
        if geometry is None:
            return None
        rdDetermineBonds.DetermineConnectivity(geometry)
    except (ValueError, RuntimeError):
        return None
    return geometry


def _match(species: Chem.Mol, geometry: Chem.Mol) -> tuple[int, ...] | None:
    """For each geometry atom, the species atom it is, or ``None`` when the two graphs are not the same."""
    if species.GetNumAtoms() != geometry.GetNumAtoms() or species.GetNumBonds() != geometry.GetNumBonds():
        return None
    found = _graph(geometry).GetSubstructMatch(_graph(species))
    if not found:
        return None
    # ``found[s]`` is the geometry atom of species atom ``s``; the two graphs have the same size, so it is a bijection.
    inverse = [0] * len(found)
    for species_index, geometry_index in enumerate(found):
        inverse[geometry_index] = species_index
    return tuple(inverse)


def geometry_atom_map(mol_or_smiles: str | Chem.Mol, xyz_text: str) -> tuple[int, ...] | None:
    """Which atom of the species each atom of a geometry is, by matching their molecular graphs.

    The geometry's bonds come from its interatomic distances, the species' from its SMILES with explicit hydrogens;
    bond orders, charges and radicals are ignored. Atoms the graph cannot tell apart (the hydrogens of a methyl group,
    the two ends of allyl) map to one of their equivalents, so a rule that depends on the answer must not depend on
    which.

    :param mol_or_smiles: The species; a SMILES is parsed and explicit hydrogens are added.
    :param xyz_text: The geometry as XYZ text (atom count, comment, one line per atom).
    :returns: ``result[i]`` is the species atom index of geometry atom ``i`` (0-based), or ``None`` when the SMILES or
        the XYZ does not parse, the elements differ, or the graphs do not match.
    :raises TypeError: ``mol_or_smiles`` is neither a string nor a molecule.
    """
    species = _species_mol(mol_or_smiles)
    geometry = _read_geometry(xyz_text)
    if species is None or geometry is None:
        return None
    return _match(species, geometry)


def delocalised_pivots(
    mol_or_smiles: str | Chem.Mol, xyz_text: str, pivots: Sequence[tuple[int, int]]
) -> tuple[bool, ...] | None:
    """Whether the bond between each pair of pivot atoms is one the rotor rule treats as delocalised.

    A bond is delocalised when :func:`tckdb_schemas.chemistry.rotors.resonance_multiple_bonds` holds it: it is double
    or triple in a resonance form the rule reads (the CH2-CH bonds of allyl, the CH2-C bond of propargyl, the bond from
    an alpha-carbonyl radical centre to its carbonyl carbon), or it joins a cation to an anion. Count the scans whose
    pivots are all delocalised to give ``RotorFacts.delocalised_scans``.

    :param mol_or_smiles: The species; a SMILES is parsed and explicit hydrogens are added.
    :param xyz_text: The geometry the pivots refer to, as XYZ text.
    :param pivots: ``(i, j)`` pairs of 1-based atom numbers in the geometry, the two central atoms of a dihedral.
    :returns: One flag per pivot pair, or ``None`` when the geometry does not match the species (see
        :func:`geometry_atom_map`), a number is out of range, or a pair is not bonded in the geometry.
    :raises TypeError: ``mol_or_smiles`` is neither a string nor a molecule.
    """
    species = _species_mol(mol_or_smiles)
    geometry = _read_geometry(xyz_text)
    if species is None or geometry is None:
        return None
    atom_map = _match(species, geometry)
    if atom_map is None:
        return None
    delocalised = resonance_multiple_bonds(species)
    flags: list[bool] = []
    for first, second in pivots:
        if not (1 <= first <= len(atom_map) and 1 <= second <= len(atom_map)) or first == second:
            return None
        if geometry.GetBondBetweenAtoms(first - 1, second - 1) is None:
            return None
        flags.append(frozenset((atom_map[first - 1], atom_map[second - 1])) in delocalised)
    return tuple(flags)
