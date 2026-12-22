"""The atom-map route: apply a family at the atoms a depositor's map says react, and check the result atom for atom:
the built graph must have the bonds the other side has and, fragment by fragment, the same species there (identity,
charge and unpaired electrons), so a family that builds the right skeleton with the wrong electronic state is refused.

A stored atom map has two legs, reactant atoms to saddle-point atoms and product atoms to saddle-point atoms, counted
in each participant's own geometry. This module aligns every geometry to its species' structure, composes the legs
into reactant atom to product atom, and then applies each family at every template embedding on one side: the family
is kept when the graph it builds has exactly the bonds the other side has under the map and each built fragment is the
species the map pairs it with.

The map fixes which atom is which, not which side is the family's reactant side, so both directions are tried.
A map numbers atoms only, so a free electron of the reaction is not part of it; the electrons of each side are passed
in as counts.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from rdkit import Chem

from app.chemistry.geometry import resolve_element_symbol
from app.chemistry.normal_modes import perceive_bonds
from app.chemistry.reaction_families.derivation import (
    AS_WRITTEN,
    DEFAULT_LIMITS,
    IMPLEMENTED_FAMILIES,
    REVERSE,
    FamilyOutcome,
    Limits,
    ProductMatchResult,
    _Accept,
    _evidence,
    _run_families,
    target_key,
)
from app.chemistry.reaction_families.recipe import WorkGraph, fragment_key
from app.chemistry.reaction_families.structures import Structure

__all__ = ["MapOutcome", "align_geometry", "derive_by_atom_map"]


@dataclass(frozen=True)
class MapOutcome:
    status: str  # used | incomplete | not_a_bijection
    result: ProductMatchResult | None = None


def align_geometry(
    structure: Structure, elements: Sequence[str], coordinates: Sequence[Sequence[float]]
) -> tuple[int, ...] | None:
    """The structure atom of each geometry atom, or ``None`` when the geometry is not that structure.

    Bonds are perceived from the distances and compared with the structure's connectivity, bond orders left out. An
    isomorphism is any assignment that keeps the elements and the bonds; atoms the structure cannot tell apart may be
    exchanged, which changes nothing the family check reads.
    """
    if len(elements) != structure.size:
        return None
    try:
        symbols = [resolve_element_symbol(e).capitalize() for e in elements]
        bonds = perceive_bonds(symbols, np.asarray(coordinates, dtype=float))
    except (ValueError, RuntimeError):
        return None
    if len(bonds) != len(structure.bonds):
        return None
    pattern = Chem.RWMol()
    for symbol in symbols:
        pattern.AddAtom(Chem.Atom(symbol))
    for first, second in bonds:
        pattern.AddBond(first - 1, second - 1, Chem.BondType.SINGLE)
    skeleton = Chem.RWMol()
    for element in structure.elements:
        skeleton.AddAtom(Chem.Atom(element))
    for low, high, _ in structure.bonds:
        skeleton.AddBond(low, high, Chem.BondType.SINGLE)
    skeleton_mol, pattern_mol = skeleton.GetMol(), pattern.GetMol()
    for mol in (skeleton_mol, pattern_mol):
        mol.UpdatePropertyCache(strict=False)
    match = skeleton_mol.GetSubstructMatch(pattern_mol, useChirality=False)
    if len(match) != len(symbols):
        return None
    return tuple(match)


def _offsets(structures: Sequence[Structure]) -> list[int]:
    offsets, total = [], 0
    for structure in structures:
        offsets.append(total)
        total += structure.size
    return offsets


def derive_by_atom_map(
    reactants: Sequence[Structure],
    products: Sequence[Structure],
    reactant_to_ts: Sequence[Mapping[int, int]],
    product_to_ts: Sequence[Mapping[int, int]],
    *,
    families: Sequence[str] = IMPLEMENTED_FAMILIES,
    limits: Limits = DEFAULT_LIMITS,
    with_evidence: bool = True,
    electrons: tuple[int, int] = (0, 0),
) -> MapOutcome:
    """Families that turn one side into the other atom for atom under the composed map.

    Each ``*_to_ts`` entry is one participant's mapping from its structure atoms to saddle-point atom numbers, in the
    order of ``reactants`` / ``products``.
    """
    if any(len(m) != s.size for m, s in zip(reactant_to_ts, reactants, strict=True)) or any(
        len(m) != s.size for m, s in zip(product_to_ts, products, strict=True)
    ):
        return MapOutcome("incomplete")
    r_off, p_off = _offsets(reactants), _offsets(products)
    ts_to_product: dict[int, int] = {}
    for offset, mapping in zip(p_off, product_to_ts, strict=True):
        for atom, ts_atom in mapping.items():
            if ts_atom in ts_to_product:
                return MapOutcome("not_a_bijection")
            ts_to_product[ts_atom] = offset + atom
    forward: dict[int, int] = {}
    for offset, mapping in zip(r_off, reactant_to_ts, strict=True):
        for atom, ts_atom in mapping.items():
            if ts_atom not in ts_to_product:
                return MapOutcome("not_a_bijection")
            forward[offset + atom] = ts_to_product[ts_atom]
    if len(set(forward.values())) != len(forward) or len(forward) != len(ts_to_product):
        return MapOutcome("not_a_bijection")
    backward = {p: r for r, p in forward.items()}

    def bonds_of(structures: Sequence[Structure], offsets: Sequence[int]) -> set[tuple[int, int]]:
        return {(low + o, high + o) for s, o in zip(structures, offsets, strict=True) for low, high, _ in s.bonds}

    def relabel(bonds: set[tuple[int, int]], table: Mapping[int, int]) -> frozenset[tuple[int, int]]:
        return frozenset((min(table[a], table[b]), max(table[a], table[b])) for a, b in bonds)

    expected = {
        AS_WRITTEN: relabel(bonds_of(products, p_off), backward),  # in reactant numbering
        REVERSE: relabel(bonds_of(reactants, r_off), forward),  # in product numbering
    }
    sources = {AS_WRITTEN: (list(reactants), list(products)), REVERSE: (list(products), list(reactants))}

    # Per direction: the structures the built graph must equal, where each starts in the built numbering's target
    # side, and the table from a built atom to its atom on that side.
    targets = {AS_WRITTEN: (p_off, forward), REVERSE: (r_off, backward)}
    target_keys = {
        AS_WRITTEN: [target_key(s) for s in products],
        REVERSE: [target_key(s) for s in reactants],
    }

    def accepts(direction: str) -> _Accept:
        offsets, table = targets[direction]

        def connected(graph: WorkGraph, parts: list[list[int]]) -> bool:
            return frozenset(graph.bonds) == expected[direction]

        def check(graph: WorkGraph, parts: list[list[int]]) -> bool:
            for part in parts:
                there = table[part[0]]
                index = max(i for i, offset in enumerate(offsets) if offset <= there)
                built = fragment_key(graph, part)
                if built is None or built != target_keys[direction][index]:
                    return False
            return True

        return _Accept(connected, check)

    def record(result: ProductMatchResult, name: str, direction: str, shown: str, source: Sequence[Structure],
               found: tuple[WorkGraph, list[list[int]]]) -> None:
        if not any(m.family == name and m.direction == shown for m in result.matches):
            evidence = _evidence(source, found[0], found[1], direction) if with_evidence else None
            result.matches.append(FamilyOutcome(name, shown, evidence))

    return MapOutcome(
        "used", _run_families(families, sources, accepts, limits, record, merge=False, electrons=electrons)
    )
