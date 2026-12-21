"""A family template group as an RDKit query plus the checks a query cannot express.

RDKit finds the embeddings of the group's element-and-connectivity skeleton (``uniquify`` off, with a count cap, so a
truncated enumeration is detected rather than silent). Each embedding is then checked in Python against the rest of
the group: atom types, radical and lone-pair counts, charge, ring membership and the allowed bond orders.

A group of several unconnected pieces is matched piece by piece and the embeddings combined where they share no atom.
The cap then bounds each piece: one query over both pieces would grow as the square of the molecule's size.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import product

from rdkit import Chem, rdBase

from app.chemistry.reaction_families.atom_types import element_numbers, is_supported, type_matches
from app.chemistry.reaction_families.rmg_groups import Group
from app.chemistry.reaction_families.structures import Structure

__all__ = ["CompiledGroup", "Embedding", "UnsupportedGroup", "compile_group", "group_labels", "matches_with_labels"]

#: group atom index -> structure atom index
Embedding = dict[int, int]

_ORDER_NAME = {1: "S", 2: "D", 3: "T"}


class UnsupportedGroup(ValueError):
    """The group uses something this matcher does not define."""


@dataclass(frozen=True)
class CompiledGroup:
    group: Group
    query: Chem.Mol
    atom_order: tuple[int, ...]  # group atom index for each query atom position
    pieces: tuple[CompiledGroup, ...] = ()  # the connected pieces, when there is more than one

    def embeddings(self, structure: Structure, cap: int) -> tuple[list[Embedding], bool]:
        """The embeddings of the group in the structure, in a stable order, and whether the cap cut the list short.

        ``cap`` bounds the skeleton matches RDKit returns for each connected piece, so the bound is on enumeration work.
        """
        if self.pieces:
            return self._combined(structure, cap)
        with rdBase.BlockLogs():
            raw = structure.mol.GetSubstructMatches(
                self.query, uniquify=False, maxMatches=cap + 1, useChirality=False
            )
        truncated = len(raw) > cap
        found: list[Embedding] = []
        for match in raw[:cap]:
            mapping = {self.atom_order[position]: atom for position, atom in enumerate(match)}
            if self._accepts(structure, mapping):
                found.append(mapping)
        return found, truncated

    def _combined(self, structure: Structure, cap: int) -> tuple[list[Embedding], bool]:
        per_piece = [piece.embeddings(structure, cap) for piece in self.pieces]
        found: list[Embedding] = []
        for choice in product(*(embeddings for embeddings, _ in per_piece)):
            mapping: Embedding = {}
            for embedding in choice:
                mapping |= embedding
            if len(set(mapping.values())) == len(mapping):
                found.append(mapping)
        return found, any(truncated for _, truncated in per_piece)

    def _accepts(self, structure: Structure, mapping: Embedding) -> bool:
        for atom in self.group.atoms:
            index = mapping[atom.index]
            env = structure.environments[index]
            if not type_matches(atom.atom_types, env):
                return False
            if atom.radicals is not None and structure.radicals[index] not in atom.radicals:
                return False
            if atom.lone_pairs is not None and env.lone_pairs not in atom.lone_pairs:
                return False
            if atom.charges is not None and structure.charges[index] not in atom.charges:
                return False
            if atom.ring is not None and int(structure.in_ring[index]) not in atom.ring:
                return False
        for bond in self.group.bonds:
            first, second = sorted((mapping[bond.first], mapping[bond.second]))
            if bond_token(structure, first, second) not in bond.orders:
                return False
        return True


def group_labels(group: Group) -> frozenset[str]:
    """The atom labels a group carries."""
    return frozenset(atom.label for atom in group.atoms if atom.label)


def matches_with_labels(group: Group, embeddings: Sequence[Embedding], labels: Mapping[int, str]) -> bool:
    """Whether a labelled structure matches a group the way RMG matches a forbidden group.

    ``labels`` maps the structure atoms that carry a label to that label. The group applies only when its labels are
    exactly the structure's labels, and then only through an embedding that places every labelled structure atom on a
    group atom with the same label. A group with fewer labels than the structure never applies, nor one with more.
    """
    if group_labels(group) != frozenset(labels.values()):
        return False
    label_of = {atom.index: atom.label for atom in group.atoms}
    for embedding in embeddings:
        placed = {structure_atom: group_atom for group_atom, structure_atom in embedding.items()}
        if all(atom in placed and label_of[placed[atom]] == label for atom, label in labels.items()):
            return True
    return False


def bond_token(structure: Structure, first: int, second: int) -> str:
    """The RMG order token (``S``, ``D``, ``T``, ``B``) of the bond between two atoms, or ``""`` when there is none."""
    if (first, second) in structure.benzene:
        return "B"
    for low, high, order in structure.bonds:
        if (low, high) == (first, second):
            return _ORDER_NAME[order]
    return ""


def compile_group(group: Group) -> CompiledGroup:
    """Build the query for a group, or raise :class:`UnsupportedGroup`."""
    if group.multiplicity is not None:
        raise UnsupportedGroup("group constrains the multiplicity")
    rw = Chem.RWMol()
    position: dict[int, int] = {}
    atom_order: list[int] = []
    for atom in group.atoms:
        for name in atom.atom_types:
            if not is_supported(name):
                raise UnsupportedGroup(f"atom type {name}")
        numbers = element_numbers(atom.atom_types)
        smarts = "[*]" if numbers is None else "[" + ",".join(f"#{n}" for n in sorted(numbers)) + "]"
        position[atom.index] = rw.AddAtom(Chem.AtomFromSmarts(smarts))
        atom_order.append(atom.index)
    for bond in group.bonds:
        if "Q" in bond.orders or ("vdW" in bond.orders and len(bond.orders) == 1):
            raise UnsupportedGroup("bond order not supported")
        index = rw.AddBond(position[bond.first], position[bond.second], Chem.BondType.SINGLE) - 1
        loose = bond.orders & {"B", "vdW", "Q"}
        types = sorted({"S": "-", "D": "=", "T": "#"}[o] for o in bond.orders if o in ("S", "D", "T"))
        if loose:
            # Benzene bonds are kekulized in the target, so the skeleton query accepts any bond for them.
            types = ["-", "=", "#"]
        rw.ReplaceBond(index, Chem.BondFromSmarts(",".join(types)))
    query = rw.GetMol()
    query.UpdatePropertyCache(strict=False)
    Chem.FastFindRings(query)
    components = group.components()
    pieces = tuple(compile_group(piece) for piece in components) if len(components) > 1 else ()
    return CompiledGroup(group=group, query=query, atom_order=tuple(atom_order), pieces=pieces)
