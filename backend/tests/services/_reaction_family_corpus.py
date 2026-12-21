"""Reactions of a published RMG model with RMG's own family labels, for checking family derivation against RMG.

Species come from the model's species dictionary (RMG adjacency lists, read with the family-file reader of
:mod:`app.chemistry.reaction_families.rmg_groups`), reactions and their ``Template reaction`` labels from its Cantera
YAML.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml
from rdkit import Chem

from app.chemistry.reaction_families.rmg_groups import parse_adjacency_list

CORPUS_DIR = Path(__file__).resolve().parents[1] / "integration" / "fixtures" / "rmg_formic_acid_wu2026"

_ORDER = {"S": Chem.BondType.SINGLE, "D": Chem.BondType.DOUBLE, "T": Chem.BondType.TRIPLE}


@dataclass(frozen=True)
class CorpusSpecies:
    name: str
    smiles: str
    charge: int
    multiplicity: int


@dataclass(frozen=True)
class CorpusReaction:
    equation: str
    family: str
    reactants: tuple[CorpusSpecies, ...]
    products: tuple[CorpusSpecies, ...]


def _species_from_adjacency_list(name: str, text: str) -> CorpusSpecies:
    """A species read from an RMG adjacency list.

    The multiplicity is the list's own ``multiplicity`` line, else its unpaired electrons plus one (RMG's rule), never
    the radicals RDKit adds back when it sanitises the drawing: a singlet carbene written with a lone pair has none.
    """
    group = parse_adjacency_list(text)
    table = Chem.GetPeriodicTable()
    rw = Chem.RWMol()
    position: dict[int, int] = {}
    for atom in group.atoms:
        (symbol,) = atom.atom_types
        position[atom.index] = rw.AddAtom(Chem.Atom(symbol))
    used = dict.fromkeys(position, 0)
    aromatic: set[int] = set()
    for bond in group.bonds:
        (order,) = bond.orders
        if order == "B":
            rw.AddBond(position[bond.first], position[bond.second], Chem.BondType.AROMATIC)
            rw.GetBondBetweenAtoms(position[bond.first], position[bond.second]).SetIsAromatic(True)
            aromatic |= {bond.first, bond.second}
            used[bond.first] += 1.5
            used[bond.second] += 1.5
            continue
        rw.AddBond(position[bond.first], position[bond.second], _ORDER[order])
        used[bond.first] += {"S": 1, "D": 2, "T": 3}[order]
        used[bond.second] += {"S": 1, "D": 2, "T": 3}[order]
    charge = 0
    unpaired = 0
    for atom in group.atoms:
        (radicals,) = atom.radicals or {0}
        (charges,) = atom.charges or {0}
        charge += charges
        unpaired += radicals
        rd_atom = rw.GetAtomWithIdx(position[atom.index])
        rd_atom.SetFormalCharge(charges)
        rd_atom.SetNumRadicalElectrons(radicals)
        rd_atom.SetNoImplicit(True)
        rd_atom.SetIsAromatic(atom.index in aromatic)
        if atom.index not in aromatic:  # a fused-ring atom has three half bonds, one more than its valence
            assert table.GetNOuterElecs(rd_atom.GetAtomicNum()) - charges - used[atom.index] - radicals >= 0
    mol = rw.GetMol()
    Chem.SanitizeMol(mol)
    (multiplicity,) = group.multiplicity or {unpaired + 1}
    return CorpusSpecies(name, Chem.MolToSmiles(mol), charge, multiplicity)


def species_dictionary() -> dict[str, CorpusSpecies]:
    blocks = (CORPUS_DIR / "species_dictionary.txt").read_text(encoding="utf-8").strip().split("\n\n")
    species: dict[str, CorpusSpecies] = {}
    for block in blocks:
        name, _, body = block.partition("\n")
        species[name.strip()] = _species_from_adjacency_list(name.strip(), body)
    return species


def reactions() -> list[CorpusReaction]:
    species = species_dictionary()
    data = yaml.safe_load((CORPUS_DIR / "chem_annotated.yaml").read_text(encoding="utf-8"))
    found: list[CorpusReaction] = []
    for entry in data["reactions"]:
        note = entry.get("note", "")
        family = re.search(r"Template reaction: (\S+)", note)
        equation = entry["equation"]
        if family is None or ("<=>" not in equation and "=>" not in equation):
            continue
        left, _, right = (
            re.split(r"\s*<=>\s*|\s*=>\s*", equation, maxsplit=1)[0],
            None,
            re.split(r"\s*<=>\s*|\s*=>\s*", equation, maxsplit=1)[1],
        )
        sides = []
        for side in (left, right):
            names = [n.strip() for n in re.sub(r"\(\+M\)", "", side).split(" + ")]
            sides.append(tuple(species[n] for n in names if n))
        found.append(CorpusReaction(equation, family.group(1), sides[0], sides[1]))
    return found
