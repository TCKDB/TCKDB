"""Embedded conformers with chosen backbone torsions, written as XYZ text in a shuffled atom order."""

from __future__ import annotations

import itertools
import random

from rdkit import Chem
from rdkit.Chem import AllChem
from rdkit.Chem import rdMolTransforms as T

from app.schemas.fragments.geometry import GeometryPayload


def atom_order(count: int, order: int) -> list[int]:
    """The atom indices of an ``count``-atom molecule in the file order of the shuffle ``order`` (0 keeps them)."""

    index = list(range(count))
    if order:
        random.Random(order).shuffle(index)
    return index


def xyz_of(smiles: str, torsions: list[tuple[tuple[int, int, int, int], float]], *, seed: int = 3, order: int = 0) -> str:
    """XYZ block of ``smiles`` with each ``(atoms, degrees)`` torsion set, atoms listed in the shuffle ``order``."""

    mol = Chem.AddHs(Chem.MolFromSmiles(smiles))
    if AllChem.EmbedMolecule(mol, randomSeed=seed) != 0:
        raise RuntimeError(f"cannot embed {smiles}")
    conf = mol.GetConformer()
    for (a, b, c, d), angle in torsions:
        T.SetDihedralDeg(conf, a, b, c, d, angle)
        measured = T.GetDihedralDeg(conf, a, b, c, d)
        assert abs(((measured - angle + 180) % 360) - 180) < 5, (smiles, (a, b, c, d), measured)
    index = atom_order(mol.GetNumAtoms(), order)
    lines = [str(len(index)), ""]
    for i in index:
        p = conf.GetAtomPosition(i)
        lines.append(f"{mol.GetAtomWithIdx(i).GetSymbol()} {p.x:.5f} {p.y:.5f} {p.z:.5f}")
    return "\n".join(lines) + "\n"


def geometry(
    smiles: str, torsions, *, seed: int = 3, order: int = 0, isotopes: dict[int, int] | None = None
) -> GeometryPayload:
    """``isotopes`` maps an atom index of ``smiles`` (hydrogens last) to its mass number."""

    xyz = xyz_of(smiles, torsions, seed=seed, order=order)
    labelled = None
    if isotopes:
        count = Chem.AddHs(Chem.MolFromSmiles(smiles)).GetNumAtoms()
        file_index = {atom: i + 1 for i, atom in enumerate(atom_order(count, order))}
        labelled = {file_index[atom]: mass for atom, mass in isotopes.items()}
    return GeometryPayload(xyz_text=xyz, isotopes=labelled)


def backbone_isomers(smiles: str, torsions: list[tuple[int, int, int, int]]):
    """Every trans/cis assignment of ``torsions``: ``(label, [(atoms, degrees), ...])``."""

    for angles in itertools.product((180.0, 0.0), repeat=len(torsions)):
        label = "/".join("t" if a == 180 else "c" for a in angles)
        yield label, list(zip(torsions, angles, strict=True))


def smiles_orders(smiles: str, count: int = 3) -> list[str]:
    """``smiles`` written from different root atoms (distinct atom orders)."""

    mol = Chem.MolFromSmiles(smiles)
    out: list[str] = []
    for root in range(mol.GetNumAtoms()):
        text = Chem.MolToSmiles(mol, rootedAtAtom=root, canonical=False)
        if text not in out:
            out.append(text)
        if len(out) == count:
            break
    return out
