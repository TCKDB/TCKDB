"""The resonance forms of a structure that a family template is matched on, with atom numbering kept.

The moves and the filters follow RMG-Py (``rmgpy/molecule/resonance.py``, ``pathfinder.py`` and ``filtration.py``,
MIT licence): an allyl radical shift; the shifts between lone pairs, radicals and multiple bonds; the aryne and N5
shifts; the Kekule, aromatic and Clar readings of benzene rings; then the octet, charge-separation and aromaticity
filters that leave the forms RMG reacts.

``tckdb_schemas.chemistry.resonance.resonance_forms`` is not used for this. It lists drawings for species identity: it
gives one Kekule structure per drawing, has no shift in a closed-shell molecule or between a lone pair and a radical,
and filters nothing by reactivity.

A state is a Kekule structure: bond orders, unpaired electrons and lone pairs on a fixed skeleton. A form is a state
read with some of its benzene rings drawn as benzene bonds. Everything is bounded by a count; a list cut short says so.
"""

from __future__ import annotations

import itertools
from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from typing import Final

from rdkit import Chem, rdBase

from app.chemistry.reaction_families.atom_types import has_atom_type
from app.chemistry.reaction_families.structures import Structure, atom_environments

__all__ = ["MAX_STATES", "Form", "FormSet", "aromatic_rings", "form_key", "resonance_readings"]

#: Most Kekule structures listed for one molecule; a longer list is cut and marked as capped. Only structures that
#: could still pass the octet filter are counted.
MAX_STATES: Final = 2048
#: Most steps taken looking for the largest sets of rings with a sextet in one Kekule structure.
_MAX_CLAR_STEPS: Final = 5000

_OUTER = Chem.GetPeriodicTable().GetNOuterElecs
_ELECTRONEGATIVITY: Final = {
    1: 2.20,
    3: 0.98,
    6: 2.55,
    7: 3.04,
    8: 3.44,
    9: 3.98,
    14: 1.90,
    15: 2.19,
    16: 2.58,
    17: 3.16,
    35: 2.96,
    53: 2.66,
}
_BOND_TYPES: Final = {1: Chem.BondType.SINGLE, 2: Chem.BondType.DOUBLE, 3: Chem.BondType.TRIPLE}
#: Stands for a benzene bond in a form key; it is no bond RDKit would give a structure here.
_BENZENE_KEY_TYPE: Final = Chem.BondType.QUADRUPLE

# (bond orders, unpaired electrons, lone pairs), by bond and atom index
_State = tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...]]
# a state a move made, and the atoms it changed
_Made = tuple[_State, Collection[int]]


@dataclass(frozen=True, eq=False)
class Form:
    """One form of a molecule."""

    structure: Structure  # the species' atom numbering, with this form's bonds, electrons and benzene bonds
    reactive: bool  # False: passed over by a filter, and matched only by a reversible family
    #: the bond lists of the Kekule structures this form stands for; a recipe is applied to one of them
    kekule: tuple[tuple[tuple[int, int, int], ...], ...]
    key: str  # the same for two forms that differ only in atom numbering


@dataclass(frozen=True)
class FormSet:
    forms: tuple[Form, ...]
    capped: bool  # the list was cut short, so a search that finds nothing has not ruled anything out


@dataclass(frozen=True)
class _Skeleton:
    elements: tuple[int, ...]
    pairs: tuple[tuple[int, int], ...]  # bonded atoms, by bond index
    neighbours: tuple[tuple[tuple[int, int], ...], ...]  # (atom, bond index) around each atom
    rings: tuple[tuple[int, ...], ...]  # bond indices of each six-membered all-carbon ring, in ring order
    ring_atoms: tuple[tuple[int, ...], ...]
    cyclic: bool
    all_rings: tuple[tuple[int, ...], ...]  # bond indices of every ring of the smallest set


def _smallest_rings(structure: Structure) -> list[tuple[int, ...]]:
    """The smallest set of smallest rings, the same whatever the atom numbering or the drawing.

    RDKit's ring search can answer differently for another atom order of a cage, so it is run on the bare skeleton in
    canonical order. Its result is the symmetrised set, which may hold more rings than the smallest set. Among rings of
    one size the ones that share more than two atoms with the fewest others are taken first, then by canonical rank.
    """
    size = structure.size
    wanted = len(structure.bonds) - size + len(Chem.GetMolFrags(structure.mol))
    if wanted <= 1:
        return [tuple(ring) for ring in structure.mol.GetRingInfo().AtomRings()]
    bare = Chem.RWMol()
    for element in structure.elements:
        atom = Chem.Atom(element)
        atom.SetNoImplicit(True)
        bare.AddAtom(atom)
    for low, high, _ in structure.bonds:
        bare.AddBond(low, high, Chem.BondType.SINGLE)
    bare.UpdatePropertyCache(strict=False)
    ranks = list(Chem.CanonicalRankAtoms(bare))
    original = sorted(range(size), key=ranks.__getitem__)  # canonical position -> atom
    mol = Chem.RWMol()
    for atom in original:
        mol.AddAtom(Chem.Atom(structure.elements[atom]))
    for low, high in sorted(tuple(sorted((ranks[a], ranks[b]))) for a, b, _ in structure.bonds):
        mol.AddBond(low, high, Chem.BondType.SINGLE)
    rings = [tuple(ring) for ring in Chem.GetSymmSSSR(mol)]
    if len(rings) <= wanted:
        return [tuple(original[a] for a in ring) for ring in rings]

    def order(ring: tuple[int, ...]) -> tuple[int, int, list[int]]:
        shared = sum(max(0, len(set(ring) & set(other)) - 2) for other in rings if other != ring)
        return len(ring), shared, sorted(ring)

    chosen: list[tuple[int, ...]] = []
    basis: dict[int, int] = {}  # leading bond -> the bond set, as bits, of a sum of chosen rings
    for ring in sorted(rings, key=order):
        bits = 0
        for k in range(len(ring)):
            bits |= 1 << mol.GetBondBetweenAtoms(ring[k - 1], ring[k]).GetIdx()
        while bits and bits.bit_length() in basis:
            bits ^= basis[bits.bit_length()]
        if bits:  # not a sum of rings already taken
            basis[bits.bit_length()] = bits
            chosen.append(ring)
    return [tuple(original[a] for a in ring) for ring in chosen]


def _skeleton(structure: Structure) -> _Skeleton:
    pairs = tuple((low, high) for low, high, _ in structure.bonds)
    index = {pair: i for i, pair in enumerate(pairs)}
    neighbours: list[list[tuple[int, int]]] = [[] for _ in structure.elements]
    for i, (low, high) in enumerate(pairs):
        neighbours[low].append((high, i))
        neighbours[high].append((low, i))
    all_rings = _smallest_rings(structure)
    # As RMG reads aromaticity: a ring sharing more than two atoms with another cannot be planar.
    bridged = {
        i
        for i, j in itertools.permutations(range(len(all_rings)), 2)
        if len(set(all_rings[i]) & set(all_rings[j])) > 2
    }
    rings, ring_atoms = [], []
    for i, ring in enumerate(all_rings):
        if i in bridged or len(ring) != 6 or any(structure.elements[a] != 6 for a in ring):
            continue
        rings.append(tuple(index[_pair(ring[k], ring[(k + 1) % 6])] for k in range(6)))
        ring_atoms.append(ring)
    return _Skeleton(
        structure.elements,
        pairs,
        tuple(tuple(n) for n in neighbours),
        tuple(rings),
        tuple(ring_atoms),
        bool(all_rings),
        tuple(tuple(index[_pair(ring[k - 1], ring[k])] for k in range(len(ring))) for ring in all_rings),
    )


def _pair(first: int, second: int) -> tuple[int, int]:
    return (first, second) if first < second else (second, first)


def _charges(skeleton: _Skeleton, state: _State) -> list[int]:
    orders, rads, pairs = state
    used = [0] * len(rads)
    for (low, high), order in zip(skeleton.pairs, orders, strict=True):
        used[low] += order
        used[high] += order
    return [_OUTER(e) - used[i] - rads[i] - 2 * pairs[i] for i, e in enumerate(skeleton.elements)]


def _bond_list(skeleton: _Skeleton, orders: Sequence[int]) -> tuple[tuple[int, int, int], ...]:
    return tuple((low, high, order) for (low, high), order in zip(skeleton.pairs, orders, strict=True))


def _typed(skeleton: _Skeleton, state: _State, atoms: Iterable[int]) -> bool:
    """Whether RMG has an atom type for each of the atoms a move changed."""
    bonds = _bond_list(skeleton, state[0])
    charges = _charges(skeleton, state)
    environments = atom_environments(skeleton.elements, bonds, (), state[2], charges)
    return all(has_atom_type(environments[a]) for a in atoms)


class _Editor:
    """One move applied to a copy of a state."""

    def __init__(self, state: _State) -> None:
        self.orders, self.rads, self.pairs = list(state[0]), list(state[1]), list(state[2])
        self.atoms: set[int] = set()

    def bond(self, skeleton: _Skeleton, index: int, change: int) -> _Editor:
        self.orders[index] += change
        self.atoms.update(skeleton.pairs[index])
        return self

    def radical(self, atom: int, change: int) -> _Editor:
        self.rads[atom] += change
        self.atoms.add(atom)
        return self

    def pair(self, atom: int, change: int) -> _Editor:
        self.pairs[atom] += change
        self.atoms.add(atom)
        return self

    def done(self) -> Iterator[_Made]:
        """The edited state and the atoms the edit changed, whose atom types are still to be checked."""
        if any(not 1 <= o <= 3 for o in self.orders) or min(self.rads) < 0 or min(self.pairs) < 0:
            return
        yield (tuple(self.orders), tuple(self.rads), tuple(self.pairs)), self.atoms


def _can_lose_pair(element: int, pairs: int) -> bool:
    return (element in (7, 16) and pairs in (1, 2, 3)) or (element == 8 and pairs in (2, 3)) or (element == 6 and pairs == 1)


def _can_gain_pair(element: int, pairs: int) -> bool:
    return (element in (7, 16) and pairs in (0, 1, 2)) or (element == 8 and pairs in (1, 2)) or (element == 6 and pairs == 0)


def _allyl(sk: _Skeleton, state: _State) -> Iterator[_Made]:
    orders, rads, _ = state
    for first in range(len(rads)):
        if not rads[first]:
            continue
        for middle, b12 in sk.neighbours[first]:
            if orders[b12] > 2:
                continue
            for last, b23 in sk.neighbours[middle]:
                if last == first or orders[b23] < 2:
                    continue
                edit = _Editor(state).radical(first, -1).radical(last, 1).bond(sk, b12, 1).bond(sk, b23, -1)
                yield from edit.done()


def _lone_pair_multiple_bond(sk: _Skeleton, state: _State) -> Iterator[_Made]:
    orders, _, pairs = state
    for first, element in enumerate(sk.elements):
        if element == 6 or not pairs[first] or not _can_lose_pair(element, pairs[first]):
            continue
        for middle, b12 in sk.neighbours[first]:
            if orders[b12] > 2 or (element == 16 and sk.elements[middle] == 16):
                continue
            for last, b23 in sk.neighbours[middle]:
                if last == first or orders[b23] < 2:
                    continue
                if sk.elements[last] != 6 and not _can_gain_pair(sk.elements[last], pairs[last]):
                    continue
                edit = _Editor(state).pair(first, -1).pair(last, 1).bond(sk, b12, 1).bond(sk, b23, -1)
                yield from edit.done()


def _adjacent_lone_pair_radical(sk: _Skeleton, state: _State) -> Iterator[_Made]:
    _, rads, pairs = state
    for first, element in enumerate(sk.elements):
        lone = pairs[first]
        if not rads[first] or not (
            (element == 6 and lone == 0)
            or (element == 7 and lone in (0, 1))
            or (element == 8 and lone in (1, 2))
            or (element == 16 and lone in (0, 1, 2))
        ):
            continue
        for second, _bond in sk.neighbours[first]:
            other, have = sk.elements[second], pairs[second]
            if not (
                (other == 6 and have == 1)
                or (other == 7 and have in (1, 2))
                or (other == 8 and have in (2, 3) and element != 8)
                or (other == 16 and have in (1, 2, 3))
            ):
                continue
            edit = _Editor(state).radical(first, -1).pair(first, 1).radical(second, 1).pair(second, -1)
            yield from edit.done()


def _adjacent_lone_pair_multiple_bond(sk: _Skeleton, state: _State) -> Iterator[_Made]:
    orders, _, pairs = state
    for first, element in enumerate(sk.elements):
        if element == 6:
            continue
        for second, bond in sk.neighbours[first]:
            other = sk.elements[second]
            if other == 1:
                continue
            order = orders[bond]
            sulfur_double = element == 16 and other == 16 and order == 2
            if order <= 2 and _can_lose_pair(element, pairs[first]) and not sulfur_double:
                yield from _Editor(state).pair(first, -1).bond(sk, bond, 1).done()
            if order >= 2 and _can_gain_pair(element, pairs[first]):
                yield from _Editor(state).pair(first, 1).bond(sk, bond, -1).done()


def _adjacent_lone_pair_radical_multiple_bond(sk: _Skeleton, state: _State) -> Iterator[_Made]:
    orders, rads, pairs = state
    for first, element in enumerate(sk.elements):
        if element == 6:
            continue
        for second, bond in sk.neighbours[first]:
            order = orders[bond]
            if rads[second] and order <= 2 and _can_lose_pair(element, pairs[first]):
                edit = _Editor(state).pair(first, -1).bond(sk, bond, 1).radical(first, 1).radical(second, -1)
                yield from edit.done()
            if rads[first] and order >= 2 and _can_gain_pair(element, pairs[first]):
                edit = _Editor(state).pair(first, 1).bond(sk, bond, -1).radical(first, -1).radical(second, 1)
                yield from edit.done()


def _n5_radical(sk: _Skeleton, state: _State) -> Iterator[_Made]:
    orders, rads, pairs = state
    charges = _charges(sk, state)
    for centre, element in enumerate(sk.elements):
        around = sk.neighbours[centre]
        doubles = sum(orders[b] == 2 for _, b in around)
        if element != 7 or pairs[centre] or rads[centre] or charges[centre] != 1 or len(around) != 3 or doubles != 1:
            continue
        for second, b12 in around:
            if not (rads[second] and orders[b12] == 1 and not charges[second]
                    and _can_gain_pair(sk.elements[second], pairs[second])):
                continue
            for third, b13 in around:
                if (third != second and orders[b13] == 1 and charges[third] < 0
                        and _can_lose_pair(sk.elements[third], pairs[third])):
                    edit = _Editor(state).radical(second, -1).pair(second, 1).pair(third, -1).radical(third, 1)
                    yield from edit.done()
                    break
            break


def _aryne(sk: _Skeleton, state: _State) -> Iterator[_Made]:
    """The cumulene and alkyne drawings of a six-membered ring holding an aryne."""
    for ring in sk.rings:
        orders = [state[0][b] for b in ring]
        text = "".join("SDT"[o - 1] for o in orders)
        for shift in range(6):
            turned = text[shift:] + text[:shift]
            new = {"TSDSDS": "DDSDSD", "DDDSDS": "STSDSD"}.get(turned)
            if new is None:
                continue
            edit = _Editor(state)
            for k in range(6):
                bond = ring[(shift + k) % 6]
                edit.bond(sk, bond, "SDT".index(new[k]) + 1 - state[0][bond])
            yield from edit.done()


def _alternating(state: _State, ring: Sequence[int]) -> bool:
    orders = [state[0][b] for b in ring]
    return orders in ([1, 2] * 3, [2, 1] * 3)


def _ring_flip(sk: _Skeleton, state: _State) -> Iterator[_Made]:
    """The other Kekule structure of each alternating ring; flips connect the Kekule structures of fused rings."""
    for ring in sk.rings:
        if _alternating(state, ring):
            orders = list(state[0])
            for bond in ring:
                orders[bond] = 3 - orders[bond]
            yield (tuple(orders), state[1], state[2]), ()


def _closure(sk: _Skeleton, starts: Sequence[_State], moves: Sequence, gate: bool) -> tuple[list[_State], bool]:
    """Every state the moves reach from ``starts``, one step further at a time, and whether the cap cut the list.

    With ``gate``, a state far from the best octet or charge separation seen is kept but not moved on, as RMG does, and
    one too far from the best octet to pass the octet filter is left out. A step is taken whole or not at all, and the
    best values are read over a whole step, so what a cut list holds does not depend on how the atoms are numbered.
    """
    level = list(dict.fromkeys(starts))[:MAX_STATES]
    queue = list(level)
    seen = set(queue)
    best_octet = best_span = float("inf")
    while level:
        if gate:
            scores = [(_octet_deviation(sk, s), _charge_span(sk, s)) for s in level]
            best_octet = min(best_octet, *(octet for octet, _ in scores))
            best_span = min(best_span, *(span for _, span in scores))
            level = [
                s for s, (octet, span) in zip(level, scores, strict=True)
                if octet <= best_octet + 2 and span <= best_span + 1
            ]
        following: list[_State] = []
        for state in level:
            for move in moves:
                for new, changed in move(sk, state):
                    if new in seen or (changed and not _typed(sk, new, changed)):
                        continue
                    seen.add(new)
                    if gate and _octet_deviation(sk, new) > best_octet + 2:
                        continue
                    following.append(new)
            if len(queue) + len(following) > MAX_STATES:
                return queue, True
        queue += following
        level = following
    return queue, False


def _octet_deviation(sk: _Skeleton, state: _State) -> float:
    orders, rads, pairs = state
    total = 0.0
    for atom, element in enumerate(sk.elements):
        if element in (1, 3):
            continue
        electrons = 2 * (sum(orders[b] for _, b in sk.neighbours[atom]) + pairs[atom]) + rads[atom]
        if element in (6, 7, 8):
            total += abs(8 - electrons)
        elif element == 16:
            if pairs[atom] <= 1:
                total += min(abs(8 - electrons), abs(10 - electrons), abs(12 - electrons))
            else:
                total += abs(8 - electrons)
        if element == 16:  # RMG penalises a triple bond between two sulfurs only
            total += 0.5 * sum(orders[b] == 3 and sk.elements[n] == 16 for n, b in sk.neighbours[atom])
        if rads[atom] >= 2 and (
            (element == 7 and pairs[atom] == 0) or (element in (8, 16) and pairs[atom] in (0, 1, 2))
        ):
            total += 3
    return total


def _charge_span(sk: _Skeleton, state: _State) -> float:
    charges = _charges(sk, state)
    return (sum(map(abs, charges)) - abs(sum(charges))) / 2


class _Perception:
    """Which six-membered carbon rings of a state are aromatic, as RDKit reads them; remembered per state."""

    def __init__(self, sk: _Skeleton) -> None:
        self.sk = sk
        self.seen: dict[tuple[tuple[int, ...], tuple[int, ...]], tuple[int, ...]] = {}

    def __call__(self, state: _State) -> tuple[int, ...]:
        if not self.sk.rings:
            return ()
        key = (state[0], state[1])
        if key not in self.seen:
            self.seen[key] = self._read(state)
        return self.seen[key]

    def _read(self, state: _State) -> tuple[int, ...]:
        sk = self.sk
        charges = _charges(sk, state)
        rw = Chem.RWMol()
        for atom, element in enumerate(sk.elements):
            made = Chem.Atom(element)
            made.SetFormalCharge(charges[atom])
            made.SetNumRadicalElectrons(state[1][atom])
            made.SetNoImplicit(True)
            rw.AddAtom(made)
        for (low, high), order in zip(sk.pairs, state[0], strict=True):
            rw.AddBond(low, high, _BOND_TYPES[order])
        mol = rw.GetMol()
        try:
            with rdBase.BlockLogs():
                Chem.SanitizeMol(mol)
        except (ValueError, RuntimeError):
            return ()
        return tuple(
            i
            for i, ring in enumerate(sk.rings)
            if all(mol.GetBondWithIdx(b).GetBondType() == Chem.BondType.AROMATIC for b in ring)
        )


def _clar_sets(sk: _Skeleton, rings: Sequence[int]) -> tuple[list[tuple[int, ...]], bool]:
    """The largest sets of the rings no two of which share an atom, and whether a bound cut the search."""
    atoms = {i: set(sk.ring_atoms[i]) for i in rings}
    best: list[tuple[int, ...]] = []
    size = steps = 0

    def grow(chosen: tuple[int, ...], rest: Sequence[int]) -> None:
        nonlocal size, steps
        steps += 1
        if len(chosen) + len(rest) < size or len(best) >= MAX_STATES or steps > _MAX_CLAR_STEPS:
            return
        if not rest:
            if len(chosen) > size:
                size = len(chosen)
                best.clear()
            best.append(chosen)
            return
        head, tail = rest[0], rest[1:]
        grow((*chosen, head), [r for r in tail if not atoms[r] & atoms[head]])
        grow(chosen, tail)

    grow((), list(rings))
    return [s for s in best if s], len(best) >= MAX_STATES or steps > _MAX_CLAR_STEPS


@dataclass
class _Reading:
    state: _State  # one Kekule structure it stands for
    benzene: frozenset[int]  # bond indices read as benzene bonds
    kekule: list[tuple[int, ...]]


def _readings(
    sk: _Skeleton, states: Sequence[_State], perceive: _Perception, polycyclic: bool, most: int
) -> tuple[list[_Reading], bool]:
    found: dict[tuple, _Reading] = {}
    cut = False

    def add(state: _State, rings: Iterable[int]) -> None:
        benzene = frozenset(b for i in rings for b in sk.rings[i])
        rest = tuple(o if b not in benzene else 0 for b, o in enumerate(state[0]))
        key = (rest, benzene, state[1], state[2])
        reading = found.get(key)
        if reading is None:
            found[key] = _Reading(state, benzene, [state[0]])
        elif state[0] not in reading.kekule:
            reading.kekule.append(state[0])

    # A placement of the electrons that leaves no ring a sextet in any Kekule structure has no aromatic form.
    benzenoid = {(s[1], s[2]) for s in states if any(_alternating(s, ring) for ring in sk.rings)}
    sextets: dict[tuple, list[tuple[int, ...]]] = {}
    largest: dict[tuple, int] = {}
    for state in states:
        aromatic = perceive(state)
        add(state, ())
        if aromatic and len(aromatic) == most and (state[1], state[2]) in benzenoid:
            add(state, aromatic)  # RMG's optimal aromatic form: only of the structures with the most aromatic rings
        if polycyclic:
            rings = [i for i in range(len(sk.rings)) if _alternating(state, sk.rings[i])]
            sets, short = _clar_sets(sk, rings)
            cut = cut or short
            sextets[state] = sets
            if sets:
                place = (state[1], state[2])
                largest[place] = max(largest.get(place, 0), len(sets[0]))
    for state, sets in sextets.items():
        for chosen in sets:
            if len(chosen) == largest[(state[1], state[2])]:
                add(state, chosen)
    return list(found.values()), cut


def _charge_distances(sk: _Skeleton, charges: Sequence[int]) -> tuple[int, int]:
    """The summed path lengths, in atoms, between charges of opposite and of the same sign."""
    charged = [a for a, c in enumerate(charges) if c]
    opposite = same = 0
    for i, first in enumerate(charged):
        length = {first: 1}
        queue = [first]
        for atom in queue:
            for other, _ in sk.neighbours[atom]:
                if other not in length:
                    length[other] = length[atom] + 1
                    queue.append(other)
        for second in charged[i + 1 :]:
            if second not in length:
                continue
            if (charges[first] > 0) != (charges[second] > 0):
                opposite += length[second]
            else:
                same += length[second]
    return opposite, same


def _by_electronegativity(sk: _Skeleton, readings: list[_Reading], allow_empty: bool) -> list[_Reading]:
    kept = []
    for reading in readings:
        positive = negative = 0.0
        for atom, charge in enumerate(_charges(sk, reading.state)):
            element = sk.elements[atom]
            if charge > 0:
                positive += _ELECTRONEGATIVITY.get(element, 0.0) * charge
                if element == 8:
                    positive += 1  # RMG penalises a positive oxygen; no fluoride anion sits beside one here
            elif charge < 0:
                negative += _ELECTRONEGATIVITY.get(element, 0.0) * -charge
        if positive <= negative:
            kept.append(reading)
    return kept if kept or allow_empty else list(readings)


def _by_proximity(sk: _Skeleton, readings: list[_Reading]) -> list[_Reading]:
    distances = [_charge_distances(sk, _charges(sk, r.state)) for r in readings]
    nearest = min((d[0] for d in distances), default=0)
    near = [(r, d) for r, d in zip(readings, distances, strict=True) if d[0] <= nearest]
    furthest = max((d[1] for _, d in near), default=0)
    return [r for r, d in near if d[1] >= furthest]


def _multiple_bonds(reading: _Reading) -> set[int]:
    return {b for b, o in enumerate(reading.state[0]) if o > 1 and b not in reading.benzene}


def _charge_filter(sk: _Skeleton, readings: list[_Reading]) -> tuple[list[_Reading], list[_Reading]]:
    """RMG's charge filter: the least separated forms, and those one step further that open a new reactive site.

    The second list is filled where even the least separated forms carry charges. It holds those, and those opening a
    new site, that are passed over for where their charges sit: they are not reacted, but a reversible family may match
    them, as it may the forms the aromaticity filter rejects.
    """
    spans = [_charge_span(sk, r.state) for r in readings]
    least = min(spans)
    closest = [r for r, s in zip(readings, spans, strict=True) if s == least]
    new_site: list[_Reading] = []
    if len(set(spans)) > 1:
        further = [r for r, s in zip(readings, spans, strict=True) if s == least + 1]
        readings = [r for r, s in zip(readings, spans, strict=True) if s == least]
        radicals = {a for r in readings for a, n in enumerate(r.state[1]) if n}
        multiple = {b for r in readings for b in _multiple_bonds(r)}
        new_site = [
            r
            for r in further
            if any(n and a not in radicals for a, n in enumerate(r.state[1]))
            or any(
                b not in multiple and not (sk.elements[sk.pairs[b][0]] == sk.elements[sk.pairs[b][1]] == 16)
                for b in _multiple_bonds(r)
            )
        ]
        readings = _by_proximity(sk, _by_electronegativity(sk, readings, False))
        if new_site:
            readings = readings + _by_proximity(sk, _by_electronegativity(sk, new_site, True))
    if least:
        readings = _by_proximity(sk, _by_electronegativity(sk, readings, False))
    kept = {id(r) for r in readings}
    return readings, [r for r in closest + new_site if id(r) not in kept] if least else []


def _uncharged_short_of_octet(
    sk: _Skeleton, readings: Sequence[_Reading], deviations: Sequence[float]
) -> list[_Reading]:
    """The uncharged forms nearest the octet, where every form that passes the octet filter separates charges.

    This is a singlet carbene beside a lone pair: ``C[C]O``, which passes only as ``C[C-]=[OH+]``. The uncharged form is
    not reacted, but a reversible family may match it, as it may the forms the other filters pass over.
    """
    least = min(deviations)
    if any(d == least and not _charge_span(sk, r.state) for r, d in zip(readings, deviations, strict=True)):
        return []
    uncharged = [
        (d, r)
        for r, d in zip(readings, deviations, strict=True)
        if d > least and not r.benzene and not _charge_span(sk, r.state)
    ]
    nearest = min((d for d, _ in uncharged), default=None)
    return [r for d, r in uncharged if d == nearest]


def form_key(
    elements: Sequence[int],
    bonds: Iterable[tuple[int, int, int]],
    benzene: Iterable[tuple[int, int]],
    radicals: Sequence[int],
    lone_pairs: Sequence[int],
) -> str:
    """A string two forms share exactly when one is the other renumbered."""
    delocalised = set(benzene)
    rw = Chem.RWMol()
    for element, unpaired, pairs in zip(elements, radicals, lone_pairs, strict=True):
        atom = Chem.Atom(element)
        atom.SetIsotope(1 + unpaired + 8 * pairs)
        atom.SetNoImplicit(True)
        rw.AddAtom(atom)
    for low, high, order in bonds:
        rw.AddBond(low, high, _BENZENE_KEY_TYPE if (low, high) in delocalised else _BOND_TYPES[order])
    mol = rw.GetMol()
    mol.UpdatePropertyCache(strict=False)
    Chem.FastFindRings(mol)
    return Chem.MolToSmiles(mol)


def _form(structure: Structure, sk: _Skeleton, reading: _Reading, reactive: bool) -> Form:
    _, rads, pairs = reading.state
    # One Kekule structure stands in the form; which one does not matter, so the first in a fixed order is taken.
    orders = min(reading.kekule)
    bonds = _bond_list(sk, orders)
    benzene = frozenset(sk.pairs[b] for b in reading.benzene)
    charges = tuple(_charges(sk, reading.state))
    mol = Chem.RWMol(structure.mol)
    for (low, high), order in zip(sk.pairs, orders, strict=True):
        mol.GetBondBetweenAtoms(low, high).SetBondType(_BOND_TYPES[order])
    made = replace(
        structure,
        radicals=rads,
        lone_pairs=pairs,
        charges=charges,
        bonds=bonds,
        benzene=benzene,
        environments=atom_environments(sk.elements, bonds, benzene, pairs, charges),
        mol=mol,
    )
    return Form(
        made,
        reactive,
        tuple(_bond_list(sk, o) for o in sorted(reading.kekule)),
        form_key(sk.elements, bonds, benzene, rads, pairs),
    )


def aromatic_rings(structure: Structure) -> list[frozenset[tuple[int, int]]]:
    """The bonds of each six-membered carbon ring that is aromatic in the structure as drawn."""
    sk = _skeleton(structure)
    state: _State = (tuple(o for _, _, o in structure.bonds), structure.radicals, structure.lone_pairs)
    return [frozenset(sk.pairs[b] for b in sk.rings[i]) for i in _Perception(sk)(state)]


def _ring_structures(sk: _Skeleton, state: _State) -> list[_State]:
    """Every way of placing the ring double bonds of the drawn state on the same atoms, or none when too many.

    Only a double bond between two atoms that each hold no other ring double bond is placed anew. A ring cumulene or
    a ring S(IV) keeps its double bonds as drawn.
    """
    ring_bonds = sorted({b for ring in sk.all_rings for b in ring})
    held = [0] * len(sk.elements)
    for bond in ring_bonds:
        if state[0][bond] == 2:
            for atom in sk.pairs[bond]:
                held[atom] += 1
    unpaired = {
        atom
        for bond in ring_bonds
        if state[0][bond] == 2 and all(held[a] == 1 for a in sk.pairs[bond])
        for atom in sk.pairs[bond]
    }
    open_bonds = [b for b in ring_bonds if state[0][b] <= 2 and all(a in unpaired for a in sk.pairs[b])]
    base = list(state[0])
    for bond in open_bonds:
        base[bond] = 1
    around: dict[int, list[tuple[int, int]]] = {atom: [] for atom in unpaired}
    for bond in open_bonds:
        first, second = sk.pairs[bond]
        around[first].append((second, bond))
        around[second].append((first, bond))
    found: list[_State] = []
    steps = 0

    def place(free: frozenset[int], doubles: tuple[int, ...]) -> None:
        nonlocal steps
        steps += 1
        if steps > _MAX_CLAR_STEPS or len(found) > MAX_STATES:
            return
        if not free:
            orders = list(base)
            for bond in doubles:
                orders[bond] = 2
            found.append((tuple(orders), state[1], state[2]))
            return
        atom = min(free, key=lambda a: (sum(n in free for n, _ in around[a]), a))
        for other, bond in around[atom]:
            if other in free:
                place(free - {atom, other}, (*doubles, bond))

    place(frozenset(unpaired), ())
    return [] if steps > _MAX_CLAR_STEPS or len(found) > MAX_STATES else found


def _canonical(sk: _Skeleton, states: Sequence[_State]) -> list[_State]:
    """The states that come first by their atom-order-free key; renumberings of one another are all kept."""
    keyed = [(form_key(sk.elements, _bond_list(sk, s[0]), (), s[1], s[2]), s) for s in states]
    first = min(key for key, _ in keyed)
    return [s for key, s in keyed if key == first]


def _kekule_start(sk: _Skeleton, states: Sequence[_State]) -> list[_State]:
    """The Kekule structure of an aromatic molecule the shifts are made from, whatever structure was drawn.

    RMG shifts electrons from one Kekule structure it picks itself. Here it is one with the most alternating rings,
    the first by its atom-order-free key.
    """
    ringed = [(sum(_alternating(s, ring) for ring in sk.rings), s) for s in states]
    best = max(n for n, _ in ringed)
    return _canonical(sk, [s for n, s in ringed if n == best])


def resonance_readings(structure: Structure) -> FormSet:
    """The forms of ``structure`` a template is matched on, in an order that does not depend on the drawing."""
    sk = _skeleton(structure)
    start: _State = (tuple(o for _, _, o in structure.bonds), structure.radicals, structure.lone_pairs)
    perceive = _Perception(sk)
    # A ring with a heteroatom has no ring flip: its double bonds are placed from the same start for every drawing.
    if any(structure.elements[a] != 6 for ring in sk.all_rings for b in ring for a in sk.pairs[b]):
        placed = _ring_structures(sk, start)
        if placed:
            start = _canonical(sk, placed)[0]
    if structure.charge:
        # RMG generates no resonance forms for an ion.
        reading = _Reading(start, frozenset(b for i in perceive(start) for b in sk.rings[i]), [start[0]])
        return FormSet((_form(structure, sk, reading, True),), False)
    radical = any(structure.radicals)
    drawn_aromatic = perceive(start)
    aromatic_atoms = {a for i in drawn_aromatic for a in sk.ring_atoms[i]}
    aryl = bool(radical and drawn_aromatic) and all(a in aromatic_atoms for a, n in enumerate(structure.radicals) if n)
    allyl = radical and not aryl

    capped = False
    most = 0
    searched = [start]
    if sk.rings:
        search = [_ring_flip, _aryne] + ([_allyl] if allyl else [])
        states, capped = _closure(sk, searched, search, False)
        most = max(len(perceive(s)) for s in states)
    aromatic, polycyclic = most > 0, most > 1
    starts = [start]
    if aromatic:
        starts = _kekule_start(sk, states)

    moves: list = []
    if allyl:
        moves.append(_allyl)
    if sk.cyclic:
        moves.append(_aryne)
    if any(e == 7 and not p for e, p in zip(sk.elements, structure.lone_pairs, strict=True)):
        moves.append(_n5_radical)
    if any(structure.lone_pairs):
        moves += [_adjacent_lone_pair_radical, _adjacent_lone_pair_multiple_bond,
                  _adjacent_lone_pair_radical_multiple_bond]
        if not aromatic:
            moves.append(_lone_pair_multiple_bond)
    states, cut = _closure(sk, starts, moves, True)
    capped = capped or cut
    if sk.rings:
        # Every Kekule structure of each placement of the electrons reached: a flip moves none of them.
        states, cut = _closure(sk, states, [_ring_flip], False)
        capped = capped or cut

    readings, cut = _readings(sk, states, perceive, polycyclic, most)
    capped = capped or cut
    if not aromatic:
        readings = [r for r in readings if not r.benzene]
    deviations = [_octet_deviation(sk, r.state) for r in readings]
    least = min(deviations)
    short = _uncharged_short_of_octet(sk, readings, deviations)
    readings, passed_over = _charge_filter(sk, [r for r, d in zip(readings, deviations, strict=True) if d == least])
    passed_over += short

    def passes_aromaticity(reading: _Reading) -> bool:
        if not aromatic or reading.benzene:
            return True
        return not polycyclic and not any(_alternating(reading.state, ring) for ring in sk.rings)

    forms = [_form(structure, sk, r, passes_aromaticity(r)) for r in readings]
    forms += [_form(structure, sk, r, False) for r in passed_over]
    forms.sort(key=lambda f: (not f.reactive, f.key, f.structure.bonds, f.structure.radicals, sorted(f.structure.benzene)))
    return FormSet(tuple(forms), capped)
