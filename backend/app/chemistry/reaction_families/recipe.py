"""Apply a family recipe to the atoms of one or more reactants.

The reactants are joined into one atom graph (atom numbers of later reactants are offset), the template's starred
atoms give the recipe its labels, and each action edits the graph. The result is split into product fragments.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import permutations

from rdkit import Chem, rdBase
from tckdb_schemas.chemistry.constitution import constitution_mol
from tckdb_schemas.chemistry.resonance import resonance_forms

from app.chemistry.identity_key import species_identity_key
from app.chemistry.reaction_families.rmg_groups import Group, RecipeAction
from app.chemistry.reaction_families.structures import Structure, atom_environments

__all__ = [
    "FragmentKey",
    "RecipeInvalid",
    "TargetKey",
    "WorkGraph",
    "apply_recipe",
    "benzene_bonds_touched",
    "carbene_radical",
    "combine",
    "fragment_key",
    "fragment_structure",
    "fragments",
    "graph_charge",
    "graph_of",
    "keys_match",
    "skeleton_signature",
    "structure_charge_pattern",
]

_OUTER_ELECTRONS = Chem.GetPeriodicTable().GetNOuterElecs


class RecipeInvalid(ValueError):
    """The recipe cannot be applied at this embedding (missing bond, negative radical count, ...)."""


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
    """The graph after the recipe; the input is left unchanged. Raises :class:`RecipeInvalid`.

    Bond orders are changed on the Kekule structure ``graph`` carries. A benzene ring one of whose bonds changes is
    no longer one in the result; the caller tries each Kekule structure the ring can be drawn with.
    """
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
        elif action.kind in ("GAIN_CHARGE", "LOSE_CHARGE"):
            # A graph stores no charges: each follows from the atom's bonds, unpaired electrons and lone pairs
            # (:func:`fragment_mol`), so the action only needs its atom.
            if not work.labels.get(action.first):
                raise RecipeInvalid("label not found")
        else:
            raise RecipeInvalid("action not supported")
    if work.benzene:
        _drop_broken_rings(graph, work)
    return work


def benzene_bonds_touched(recipe: Sequence[RecipeAction], graph: WorkGraph) -> frozenset[tuple[int, int]]:
    """The benzene bonds a bond action of the recipe names, whether or not the recipe can be applied."""
    found: set[tuple[int, int]] = set()
    for action in recipe:
        if action.kind in ("FORM_BOND", "BREAK_BOND", "CHANGE_BOND"):
            try:
                key = _pair(*_bond_atoms(graph, action))
            except RecipeInvalid:
                continue
            if key in graph.benzene:
                found.add(key)
    return frozenset(found)


def _six_cycles(pairs: set[tuple[int, int]]) -> list[frozenset[tuple[int, int]]]:
    """The six-membered cycles the bonds form."""
    around: dict[int, list[int]] = {}
    for first, second in pairs:
        around.setdefault(first, []).append(second)
        around.setdefault(second, []).append(first)
    found: set[frozenset[tuple[int, int]]] = set()

    def walk(path: list[int]) -> None:
        for other in around[path[-1]]:
            if len(path) == 6:
                if other == path[0]:
                    found.add(frozenset(_pair(path[i], path[(i + 1) % 6]) for i in range(6)))
            elif other > path[0] and other not in path:
                walk([*path, other])

    for start in around:
        walk([start])
    return list(found)


def _drop_broken_rings(before: WorkGraph, after: WorkGraph) -> None:
    changed = {pair for pair, order in before.bonds.items() if after.bonds.get(pair) != order}
    if not changed & before.benzene:
        return
    after.benzene = {pair for ring in _six_cycles(before.benzene) if not ring & changed for pair in ring}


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


def graph_charge(graph: WorkGraph) -> int:
    """The net charge of the graph: the sum of the formal charges its atoms are built with."""
    total = sum(
        _OUTER_ELECTRONS(element) - radicals - 2 * pairs
        for element, radicals, pairs in zip(graph.elements, graph.radicals, graph.lone_pairs, strict=True)
    )
    return total - 2 * sum(graph.bonds.values())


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
        sorted(
            (min(local[a], local[b]), max(local[a], local[b]), order)
            for (a, b), order in graph.bonds.items()
            if a in local
        )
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


def structure_charge_pattern(structure: Structure) -> tuple[tuple[int, int], ...]:
    """The (element, formal charge) of every charged atom of a structure, sorted."""
    return tuple(sorted((e, c) for e, c in zip(structure.elements, structure.charges, strict=True) if c))


def _charge_pattern(mol: Chem.Mol) -> tuple[tuple[int, int], ...]:
    """The (element, formal charge) of every charged atom of ``mol``, sorted."""
    return tuple(sorted((a.GetAtomicNum(), a.GetFormalCharge()) for a in mol.GetAtoms() if a.GetFormalCharge()))


def _lone_pair_count(atom: Chem.Atom) -> int:
    """Lone pairs of an atom drawn with explicit hydrogens: what the octet leaves after charge, bonds and radicals."""
    left = _OUTER_ELECTRONS(atom.GetAtomicNum()) - atom.GetFormalCharge() - atom.GetTotalValence()
    return (left - atom.GetNumRadicalElectrons()) // 2


def _takes_lone_pair(atom: Chem.Atom, neighbour: Chem.Atom) -> bool:
    """Whether an unpaired electron on ``atom`` may pair up with a lone pair of ``neighbour`` (it then moves one over)."""
    if atom.GetNumRadicalElectrons() < 1:
        return False
    pairs = _lone_pair_count(atom)
    element = atom.GetAtomicNum()
    if not (
        (element == 6 and pairs == 0)
        or (element == 7 and pairs in (0, 1))
        or (element == 8 and pairs in (1, 2))
        or (element == 16 and pairs in (0, 1, 2))
    ):
        return False
    pairs = _lone_pair_count(neighbour)
    other = neighbour.GetAtomicNum()
    return (
        (other == 6 and pairs == 1)
        or (other == 7 and pairs in (1, 2))
        or (other == 8 and pairs in (2, 3) and element != 8)  # RO[O] does not become R[O+][O-]
        or (other == 16 and pairs in (1, 2, 3))
    )


def _lone_pair_radical_shifts(mol: Chem.Mol) -> list[Chem.Mol]:
    """The drawings reached by moving one unpaired electron onto a lone pair of a neighbour, bonds unchanged.

    The atom that held the unpaired electron takes a lone pair and a charge of -1; the neighbour keeps the unpaired
    electron and takes a charge of +1 (``O=[N]-[O]`` and ``O=[N+]-[O-]``; ``[NH]N`` and ``[NH-][NH2+]``).
    """
    shifted: list[Chem.Mol] = []
    for atom in mol.GetAtoms():
        for neighbour in atom.GetNeighbors():
            if not _takes_lone_pair(atom, neighbour):
                continue
            work = Chem.RWMol(mol)
            first, second = work.GetAtomWithIdx(atom.GetIdx()), work.GetAtomWithIdx(neighbour.GetIdx())
            first.SetNumRadicalElectrons(first.GetNumRadicalElectrons() - 1)
            first.SetFormalCharge(first.GetFormalCharge() - 1)
            second.SetNumRadicalElectrons(second.GetNumRadicalElectrons() + 1)
            second.SetFormalCharge(second.GetFormalCharge() + 1)
            try:
                Chem.SanitizeMol(work)
            except (ValueError, RuntimeError):
                continue
            shifted.append(work.GetMol())
    return shifted


def _charged_atoms(mol: Chem.Mol) -> int:
    return sum(1 for a in mol.GetAtoms() if a.GetFormalCharge())


def _pattern_closure(mol: Chem.Mol) -> set[tuple[tuple[int, int], ...]] | None:
    """Charge patterns over the resonance forms of ``mol`` and of the drawings one lone-pair/radical shift from them.

    A shifted drawing is kept only when it has at most one more charge pair than the least charge-separated resonance
    form, and each resonance class is listed once. A shifted drawing whose own forms cannot be listed adds its own
    pattern. ``None`` when the forms of ``mol`` itself cannot be listed.
    """
    forms, capped = resonance_forms(mol)
    if capped:
        return None
    patterns = {_charge_pattern(form) for form in forms}
    seen = {Chem.MolToSmiles(form) for form in forms}
    limit = min(_charged_atoms(form) for form in forms) + 2
    for form in forms:
        for shifted in _lone_pair_radical_shifts(form):
            token = Chem.MolToSmiles(shifted)
            if token in seen or _charged_atoms(shifted) > limit:
                continue
            seen.add(token)
            shifted_forms, shifted_capped = resonance_forms(shifted)
            if shifted_capped:
                patterns.add(_charge_pattern(shifted))
                continue
            seen.update(Chem.MolToSmiles(f) for f in shifted_forms)
            patterns.update(_charge_pattern(f) for f in shifted_forms)
    return patterns


def carbene_radical(graph: WorkGraph, atoms: Sequence[int]) -> bool:
    """Whether a fragment holds a carbon lone pair and an unpaired electron together (a carbene radical)."""
    return any(graph.elements[a] == 6 and graph.lone_pairs[a] > 0 for a in atoms) and any(
        graph.radicals[a] > 0 for a in atoms
    )


class FragmentKey:
    """What two fragments must share to be the same species.

    The identity key is blind to bond order and radicals (ethene and the ethylene biradical share one), so the net
    charge and the unpaired electrons are part of the key. It is blind to formal charges inside the fragment too (the
    charge-separated ``[C-]#[O+]`` and the neutral ``[C]=O`` share one), so the element and formal charge of every
    charged atom must agree as well; but only up to resonance, since one species is drawn with its charges in
    different places (``N#[N+][O-]`` and ``[N-]=[N+]=O``): two keys are equal when they share the base and a charge
    pattern of some resonance form of each. The forms include the move of an unpaired electron to a lone pair beside
    it (``[O-][N+]=O`` and ``[O]N=O``; ``C[C-]=[O+]`` and ``C[C]=O``), which leaves every bond as it is.
    """

    __slots__ = ("_mol", "_patterns", "base")

    def __init__(self, base: tuple[str, int, int], mol: Chem.Mol) -> None:
        self.base = base
        self._mol = mol
        self._patterns: frozenset[tuple[tuple[int, int], ...]] | None = None

    @property
    def patterns(self) -> frozenset[tuple[tuple[int, int], ...]]:
        """The charge pattern of every resonance form of the fragment (its own when the forms cannot be listed)."""
        if self._patterns is None:
            own = _charge_pattern(self._mol)
            try:
                with rdBase.BlockLogs():
                    found = (_pattern_closure(self._mol) or set()) | {own}
            except (ValueError, RuntimeError):
                found = {own}
            self._patterns = frozenset(found)
        return self._patterns

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, FragmentKey):
            return NotImplemented
        return self.base == other.base and bool(self.patterns & other.patterns)

    __hash__ = None  # type: ignore[assignment]


class TargetKey(FragmentKey):
    """The key of a species a built fragment is compared with: its stored drawing or any form of it RMG reacts.

    A recipe builds a product from the forms RMG reacts, so ``CS(C)=O`` is built whether the sulfoxide is stored that
    way or as ``C[S+](C)[O-]``. The charge patterns of the reactive forms are read only when the stored one differs.
    """

    __slots__ = ("_reactive", "_reactive_patterns")

    def __init__(
        self, stored: FragmentKey, reactive_patterns: Callable[[], Iterable[tuple[tuple[int, int], ...]]]
    ) -> None:
        super().__init__(stored.base, stored._mol)
        self._reactive_patterns = reactive_patterns
        self._reactive: frozenset[tuple[tuple[int, int], ...]] | None = None

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, FragmentKey):
            return NotImplemented
        if self.base != other.base:
            return False
        if self.patterns & other.patterns:
            return True
        if self._reactive is None:
            self._reactive = frozenset(self._reactive_patterns())
        return bool(self._reactive & other.patterns)

    __hash__ = None  # type: ignore[assignment]


def keys_match(built: Sequence[FragmentKey], target: Sequence[FragmentKey]) -> bool:
    """Whether the two lists hold the same species, in any order."""
    if sorted(k.base for k in built) != sorted(k.base for k in target):
        return False
    groups: dict[tuple[str, int, int], list[FragmentKey]] = {}
    for key in target:
        groups.setdefault(key.base, []).append(key)
    for base, wanted in groups.items():
        have = [k for k in built if k.base == base]
        if len(have) == 1:
            if have[0] != wanted[0]:
                return False
        elif not any(all(a == b for a, b in zip(order, wanted, strict=True)) for order in permutations(have)):
            return False
    return True


def skeleton_signature(graph: WorkGraph, atoms: Sequence[int]) -> tuple[int, ...]:
    """A signature of a fragment's elements and connectivity, bond orders left out.

    Two fragments with one identity key have one skeleton, so a different signature rules a product out without
    building it. Equal signatures say nothing.
    """
    members = set(atoms)
    around: dict[int, list[int]] = {atom: [] for atom in atoms}
    for first, second in graph.bonds:
        if first in members:
            around[first].append(second)
            around[second].append(first)
    colours = {atom: graph.elements[atom] for atom in atoms}
    for _ in range(4):
        colours = {atom: hash((colours[atom], tuple(sorted(colours[n] for n in around[atom])))) for atom in atoms}
    return tuple(sorted(colours.values()))


def fragment_key(graph: WorkGraph, atoms: Sequence[int]) -> FragmentKey | None:
    """The :class:`FragmentKey` of a fragment, or ``None`` when it is not a valid molecule."""
    local = {atom: position for position, atom in enumerate(atoms)}
    return _cached_key(
        tuple(graph.elements[a] for a in atoms),
        tuple(sorted((local[a], local[b], order) for (a, b), order in graph.bonds.items() if a in local)),
        tuple(graph.radicals[a] for a in atoms),
        tuple(graph.lone_pairs[a] for a in atoms),
    )


@lru_cache(maxsize=8192)
def _cached_key(
    elements: tuple[int, ...],
    bonds: tuple[tuple[int, int, int], ...],
    radicals: tuple[int, ...],
    lone_pairs: tuple[int, ...],
) -> FragmentKey | None:
    graph = WorkGraph(
        list(elements), list(radicals), list(lone_pairs), {(a, b): order for a, b, order in bonds}, set()
    )
    mol = fragment_mol(graph, range(len(elements)))
    if mol is None:
        return None
    charge = sum(a.GetFormalCharge() for a in mol.GetAtoms())
    try:
        with rdBase.BlockLogs():
            return FragmentKey((species_identity_key(constitution_mol(mol)), charge, sum(radicals)), mol)
    except (ValueError, RuntimeError):
        return None
