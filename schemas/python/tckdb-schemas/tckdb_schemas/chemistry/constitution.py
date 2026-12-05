"""The stereo-blind constitution of a molecule and the canonical atom order read from it."""

from __future__ import annotations

from rdkit import Chem

__all__ = ["canonical_atom_order", "constitution_mol", "renumbered"]

_REMOVE_HS = Chem.RemoveHsParameters()
_REMOVE_HS.removeDefiningBondStereo = True


def constitution_mol(marked: Chem.Mol) -> Chem.Mol:
    """The stereo-blind molecule: all stereo removed, hydrogens stripped again.

    RDKit keeps a hydrogen explicit while it defines a double-bond mark
    (``[H]/N=N\\\\[H]``); once the mark is gone that hydrogen is ordinary, so
    ``[H]/N=N\\\\[H]`` and ``N=N`` have one constitution. An isotopic hydrogen
    stays explicit (it is part of what the molecule is).

    :param marked: Molecule, isotopes cleared for a species key or kept for an entry.
    """

    constitution = Chem.Mol(marked)
    Chem.RemoveStereochemistry(constitution)
    constitution = Chem.RemoveHs(constitution, _REMOVE_HS)
    Chem.SanitizeMol(constitution)
    return constitution


def canonical_atom_order(mol: Chem.Mol) -> list[int]:
    """``mol``'s atom indices in the tie-broken canonical order of its stereo-free constitution, dropped hydrogens last.

    A molecule renumbered by it (:func:`renumbered`) is the same object whatever atom order it was written in.
    """

    tagged = Chem.Mol(mol)
    for atom in tagged.GetAtoms():
        atom.SetIntProp("_order_idx", atom.GetIdx())
    constitution = constitution_mol(tagged)
    ranks = list(Chem.CanonicalRankAtoms(constitution, breakTies=True, includeChirality=False))
    kept = [constitution.GetAtomWithIdx(i).GetIntProp("_order_idx") for i in sorted(range(len(ranks)), key=ranks.__getitem__)]
    position = {atom: i for i, atom in enumerate(kept)}

    def after(index: int) -> tuple[int, int]:
        bound = [position[n.GetIdx()] for n in mol.GetAtomWithIdx(index).GetNeighbors() if n.GetIdx() in position]
        return (min(bound, default=len(kept)), index)

    return kept + sorted((i for i in range(mol.GetNumAtoms()) if i not in position), key=after)


def renumbered(mol: Chem.Mol, order: list[int]) -> Chem.Mol:
    """``mol`` with atom ``order[i]`` as atom ``i``, its molecule properties kept."""

    out = Chem.RenumberAtoms(mol, order)
    for key in mol.GetPropNames(includePrivate=True):
        out.SetProp(key, mol.GetProp(key))
    return out
