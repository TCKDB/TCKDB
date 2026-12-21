"""Apply a family recipe to the atoms of one or more reactants.

The reactants are joined into one atom graph (atom numbers of later reactants are offset), the template's starred
atoms give the recipe its labels, and each action edits the graph. The result is split into product fragments.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from rdkit import Chem, rdBase
from tckdb_schemas.chemistry.constitution import constitution_mol

from app.chemistry.identity_key import species_identity_key
from app.chemistry.reaction_families.rmg_groups import Group, RecipeAction
from app.chemistry.reaction_families.structures import Structure, atom_environments

__all__ = [
    "FragmentKey",
    "RecipeInvalid",
    "RecipeRefused",
    "WorkGraph",
    "apply_recipe",
    "combine",
    "fragment_key",
    "fragment_structure",
    "fragments",
    "graph_of",
]

_OUTER_ELECTRONS = Chem.GetPeriodicTable().GetNOuterElecs


class RecipeInvalid(ValueError):
    """The recipe cannot be applied at this embedding (missing bond, negative radical count, ...)."""


class RecipeRefused(ValueError):
    """The recipe would change a benzene-ring bond, which this version does not rewrite."""


@dataclass
class WorkGraph:
    elements: list[int]
    radicals: list[int]
    lone_pairs: list[int]
    bonds: dict[tuple[int, int], int]
    benzene: set[tuple[int, int]]
    labels: dict[str, list[int]] = field(default_factory=dict)
    offsets: tuple[int, ...] = ()


def graph_of(structure: Structure) -> WorkGraph:
    """The structure as an unlabelled graph."""
    return WorkGraph(
        list(structure.elements),
        list(structure.radicals),
        list(structure.lone_pairs),
        {(low, high): order for low, high, order in structure.bonds},
        set(structure.benzene),
    )


def combine(
    structures: Sequence[Structure], groups: Sequence[Group], embeddings: Sequence[Mapping[int, int]]
) -> WorkGraph:
    """Join the reactants into one graph and label the template's starred atoms."""
    graph = WorkGraph([], [], [], {}, set())
    offsets: list[int] = []
    for structure, group, embedding in zip(structures, groups, embeddings, strict=True):
        offset = len(graph.elements)
        offsets.append(offset)
        graph.elements.extend(structure.elements)
        graph.radicals.extend(structure.radicals)
        graph.lone_pairs.extend(structure.lone_pairs)
        for low, high, order in structure.bonds:
            graph.bonds[(low + offset, high + offset)] = order
        graph.benzene.update((low + offset, high + offset) for low, high in structure.benzene)
        for atom in group.atoms:
            if atom.label:
                graph.labels.setdefault(atom.label, []).append(embedding[atom.index] + offset)
    graph.offsets = tuple(offsets)
    return graph


def _pair(first: int, second: int) -> tuple[int, int]:
    return (first, second) if first < second else (second, first)


def _bond_atoms(graph: WorkGraph, action: RecipeAction) -> tuple[int, int]:
    first_atoms = graph.labels.get(action.first, [])
    second_atoms = graph.labels.get(action.second or "", [])
    if not first_atoms or not second_atoms:
        raise RecipeInvalid("label not found")
    if action.first == action.second:
        if len(first_atoms) < 2:
            raise RecipeInvalid("label names one atom")
        first, second = first_atoms[0], first_atoms[1]
    else:
        first, second = first_atoms[0], second_atoms[0]
    if first == second:
        raise RecipeInvalid("bond to itself")
    return first, second


def apply_recipe(recipe: Sequence[RecipeAction], graph: WorkGraph) -> WorkGraph:
    """The graph after the recipe; the input is left unchanged. Raises :class:`RecipeInvalid` or :class:`RecipeRefused`."""
    work = WorkGraph(
        list(graph.elements),
        list(graph.radicals),
        list(graph.lone_pairs),
        dict(graph.bonds),
        set(graph.benzene),
        {label: list(atoms) for label, atoms in graph.labels.items()},
        graph.offsets,
    )
    for action in recipe:
        if action.kind in ("FORM_BOND", "BREAK_BOND", "CHANGE_BOND"):
            first, second = _bond_atoms(work, action)
            key = _pair(first, second)
            if key in work.benzene:
                raise RecipeRefused("benzene bond")
            if action.kind == "FORM_BOND":
                if key in work.bonds or action.amount != 1:
                    raise RecipeInvalid("cannot form this bond")
                work.bonds[key] = 1
            elif action.kind == "BREAK_BOND":
                if key not in work.bonds:
                    raise RecipeInvalid("no bond to break")
                del work.bonds[key]
            else:
                if key not in work.bonds:
                    raise RecipeInvalid("no bond to change")
                order = work.bonds[key] + action.amount
                if not 1 <= order <= 3:
                    raise RecipeInvalid("bond order out of range")
                work.bonds[key] = order
        elif action.kind in ("GAIN_RADICAL", "LOSE_RADICAL", "GAIN_PAIR", "LOSE_PAIR"):
            atoms = work.labels.get(action.first)
            if not atoms:
                raise RecipeInvalid("label not found")
            sign = 1 if action.kind.startswith("GAIN") else -1
            target = work.radicals if "RADICAL" in action.kind else work.lone_pairs
            for atom in atoms:
                target[atom] += sign * action.amount
                if target[atom] < 0:
                    raise RecipeInvalid("count below zero")
        else:
            raise RecipeInvalid("action not supported")
    return work


def fragments(graph: WorkGraph) -> list[list[int]]:
    """Connected atom groups of the graph, each sorted, ordered by their lowest atom."""
    parent = list(range(len(graph.elements)))

    def find(item: int) -> int:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    for first, second in graph.bonds:
        parent[find(first)] = find(second)
    groups: dict[int, list[int]] = {}
    for atom in range(len(graph.elements)):
        groups.setdefault(find(atom), []).append(atom)
    return sorted(groups.values(), key=lambda members: members[0])


def formula_signature(graph: WorkGraph, atoms: Sequence[int]) -> tuple[tuple[int, int], ...]:
    counts: dict[int, int] = {}
    for atom in atoms:
        counts[graph.elements[atom]] = counts.get(graph.elements[atom], 0) + 1
    return tuple(sorted(counts.items()))


def fragment_mol(graph: WorkGraph, atoms: Sequence[int], *, atom_maps: bool = False) -> Chem.Mol | None:
    """An RDKit molecule for a fragment (hydrogens explicit), or ``None`` when RDKit cannot sanitise it."""
    local = {atom: position for position, atom in enumerate(atoms)}
    members = set(atoms)
    degree = dict.fromkeys(atoms, 0)
    for (first, second), order in graph.bonds.items():
        if first in members:
            degree[first] += order
            degree[second] += order
    rw = Chem.RWMol()
    for atom in atoms:
        element = graph.elements[atom]
        charge = _OUTER_ELECTRONS(element) - degree[atom] - graph.radicals[atom] - 2 * graph.lone_pairs[atom]
        rd_atom = Chem.Atom(element)
        rd_atom.SetFormalCharge(charge)
        rd_atom.SetNumRadicalElectrons(graph.radicals[atom])
        rd_atom.SetNoImplicit(True)
        if atom_maps:
            rd_atom.SetAtomMapNum(atom + 1)
        rw.AddAtom(rd_atom)
    order_type = {1: Chem.BondType.SINGLE, 2: Chem.BondType.DOUBLE, 3: Chem.BondType.TRIPLE}
    for (first, second), order in sorted(graph.bonds.items()):
        if first in members:
            rw.AddBond(local[first], local[second], order_type[order])
    mol = rw.GetMol()
    try:
        with rdBase.BlockLogs():
            Chem.SanitizeMol(mol)
    except (ValueError, RuntimeError):
        return None
    return mol


def fragment_structure(graph: WorkGraph, atoms: Sequence[int]) -> Structure | None:
    """A fragment as a :class:`Structure` (atoms numbered by their place in *atoms*), or ``None`` when it is not valid.

    Typed the way a stored participant is, so a template group is matched on it exactly as on a reactant.
    """
    mol = fragment_mol(graph, atoms)
    if mol is None:
        return None
    local = {atom: position for position, atom in enumerate(atoms)}
    ring_info = mol.GetRingInfo()
    in_ring = tuple(ring_info.NumAtomRings(i) > 0 for i in range(mol.GetNumAtoms()))
    try:
        with rdBase.BlockLogs():
            Chem.Kekulize(mol, clearAromaticFlags=True)
    except (ValueError, RuntimeError):
        return None
    bonds = tuple(
        sorted((min(local[a], local[b]), max(local[a], local[b]), order) for (a, b), order in graph.bonds.items() if a in local)
    )
    benzene = frozenset((min(local[a], local[b]), max(local[a], local[b])) for a, b in graph.benzene if a in local)
    elements = tuple(graph.elements[atom] for atom in atoms)
    radicals = tuple(graph.radicals[atom] for atom in atoms)
    lone_pairs = tuple(graph.lone_pairs[atom] for atom in atoms)
    charges = tuple(a.GetFormalCharge() for a in mol.GetAtoms())
    return Structure(
        smiles="",
        charge=sum(charges),
        multiplicity=sum(radicals) + 1,
        elements=elements,
        radicals=radicals,
        lone_pairs=lone_pairs,
        charges=charges,
        in_ring=in_ring,
        environments=atom_environments(elements, bonds, benzene, lone_pairs, charges),
        bonds=bonds,
        benzene=benzene,
        mol=mol,
    )


#: A fragment's electronic state: identity key, net charge, unpaired electrons, and the (element, formal charge) of
#: each charged atom in sorted order.
FragmentKey = tuple[str, int, int, tuple[tuple[int, int], ...]]


def fragment_key(graph: WorkGraph, atoms: Sequence[int]) -> FragmentKey | None:
    """What two fragments must share to be the same species: identity key, charge, unpaired electrons and charged atoms.

    The identity key is blind to bond order and radicals (ethene and the ethylene biradical share one), so the
    unpaired electrons are part of the key. It is blind to formal charges inside the fragment too (the charge-separated
    ``[C-]#[O+]`` product ``R[C-]=[O+]`` and the acyl radical ``R[C]=O`` share one), so the element and formal charge
    of every charged atom are part of the key. ``None`` when the fragment is not a valid molecule.
    """
    mol = fragment_mol(graph, atoms)
    if mol is None:
        return None
    charge = sum(a.GetFormalCharge() for a in mol.GetAtoms())
    unpaired = sum(graph.radicals[atom] for atom in atoms)
    charged = tuple(sorted((a.GetAtomicNum(), a.GetFormalCharge()) for a in mol.GetAtoms() if a.GetFormalCharge()))
    try:
        with rdBase.BlockLogs():
            return species_identity_key(constitution_mol(mol)), charge, unpaired, charged
    except (ValueError, RuntimeError):
        return None
