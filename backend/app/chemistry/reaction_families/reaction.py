"""Derive the families of one reaction from its participants' structures and the atom maps it states.

This is the whole derivation for one reaction entry, free of the database: the caller supplies plain participant and
map inputs and gets back every family that fits, the route that found it, and what could not be checked.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from app.chemistry.reaction_families.derivation import (
    DEFAULT_LIMITS,
    IMPLEMENTED_FAMILIES,
    METHOD_VERSION,
    Limits,
    derive_by_product_match,
)
from app.chemistry.reaction_families.mapped import align_geometry, derive_by_atom_map
from app.chemistry.reaction_families.rmg_groups import ORIGIN_RMG, ORIGIN_TCKDB, family_data_version, family_origin
from app.chemistry.reaction_families.structures import Structure, StructureUnreadable, prepare_structure

__all__ = [
    "ROUTE_ATOM_MAP",
    "ROUTE_PRODUCT_MATCH",
    "AtomMapInput",
    "Derivation",
    "DerivedMatch",
    "MapGeometry",
    "MapStatus",
    "ParticipantInput",
    "derive_reaction",
]

ROUTE_ATOM_MAP = "atom_map"
ROUTE_PRODUCT_MATCH = "product_match"

STATUS_DERIVED = "derived"
STATUS_MISSING = "structures_missing"
STATUS_UNREADABLE = "structures_unreadable"


@dataclass(frozen=True)
class ParticipantInput:
    """One reactant or product occurrence, as stored."""

    smiles: str | None
    charge: int
    multiplicity: int
    has_structure: bool  # false for a free electron or any participant that is not an atom-resolved molecule


@dataclass(frozen=True)
class MapGeometry:
    """The geometry one participant's atoms are counted in by a map."""

    side: str  # "reactant" | "product"
    participant_index: int  # 1-based, as the map states it
    atom_indices: tuple[int, ...]  # stored atom_index of each atom below, in the same order
    elements: tuple[str, ...]
    coordinates: tuple[tuple[float, float, float], ...]


@dataclass(frozen=True)
class AtomMapInput:
    key: int  # the map's transition-state entry
    geometries: tuple[MapGeometry, ...]
    pairs: tuple[tuple[str, int, int, int], ...]  # (side, participant_index, atom_index, ts_atom_index)


@dataclass(frozen=True)
class DerivedMatch:
    family: str
    route: str
    direction: str
    evidence: str | None = None
    map_key: int | None = None


@dataclass(frozen=True)
class MapStatus:
    key: int
    status: str  # used | incomplete | geometry_unreadable


@dataclass
class Derivation:
    status: str
    reason: str | None = None
    matches: list[DerivedMatch] = field(default_factory=list)
    checked: list[str] = field(default_factory=list)
    not_checked: list[str] = field(default_factory=list)
    #: family -> ``enumeration_limit``, ``resonance_form_limit`` or ``benzene_bond_change``: no verdict, never a non-match
    inconclusive: dict[str, str] = field(default_factory=dict)
    maps: list[MapStatus] = field(default_factory=list)
    #: TCKDB families that fit but are not listed in ``matches``, because an RMG family fits the reaction
    withheld: set[str] = field(default_factory=set)
    method_version: str = METHOD_VERSION
    family_data: str = field(default_factory=family_data_version)


def _structures(participants: Sequence[ParticipantInput]) -> tuple[list[Structure], str | None, str | None]:
    """The participants' structures, or the status and reason that stopped the reading."""
    structures: list[Structure] = []
    for participant in participants:
        if not participant.has_structure or not participant.smiles:
            return [], STATUS_MISSING, "participant_has_no_structure"
        try:
            structures.append(prepare_structure(participant.smiles, participant.charge, participant.multiplicity))
        except StructureUnreadable as error:
            return [], STATUS_UNREADABLE, error.reason
    return structures, None, None


def derive_reaction(
    reactants: Sequence[ParticipantInput],
    products: Sequence[ParticipantInput],
    maps: Sequence[AtomMapInput] = (),
    *,
    families: Sequence[str] = IMPLEMENTED_FAMILIES,
    limits: Limits = DEFAULT_LIMITS,
    with_evidence: bool = True,
) -> Derivation:
    """Every family that fits the reaction. Participants are given in participant-index order.

    A TCKDB family is listed only when no RMG family fits by ``product_match``; otherwise the TCKDB families that
    fit are in ``withheld``. A ``product_match`` needs no atom map, so the answer is the same for every reader.
    """
    if not reactants or not products:
        return Derivation(STATUS_MISSING, "reaction_has_an_empty_side")
    left, status, reason = _structures(reactants)
    right: list[Structure] = []
    if status is None:
        right, status, reason = _structures(products)
    if status is not None:
        return Derivation(status, reason)
    matched = derive_by_product_match(left, right, families=families, limits=limits, with_evidence=with_evidence)
    derivation = Derivation(
        STATUS_DERIVED,
        checked=list(matched.checked),
        not_checked=list(matched.not_checked),
        inconclusive=dict(matched.inconclusive),
    )
    derivation.matches.extend(
        DerivedMatch(m.family, ROUTE_PRODUCT_MATCH, m.direction, m.evidence) for m in matched.matches
    )
    for atom_map in maps:
        outcome = _map_route(atom_map, left, right, families, limits, with_evidence)
        derivation.maps.append(MapStatus(atom_map.key, outcome[0]))
        derivation.matches.extend(outcome[1])
    if any(family_origin(m.family) == ORIGIN_RMG for m in matched.matches):
        derivation.withheld = {m.family for m in derivation.matches if family_origin(m.family) == ORIGIN_TCKDB}
        derivation.matches = [m for m in derivation.matches if m.family not in derivation.withheld]
    derivation.matches.sort(key=lambda m: (m.family, m.route, m.direction, m.map_key or 0))
    derivation.maps.sort(key=lambda m: m.key)
    return derivation


def _map_route(
    atom_map: AtomMapInput,
    left: Sequence[Structure],
    right: Sequence[Structure],
    families: Sequence[str],
    limits: Limits,
    with_evidence: bool,
) -> tuple[str, list[DerivedMatch]]:
    sides = {"reactant": left, "product": right}
    to_ts: dict[tuple[str, int], dict[int, int]] = {}
    for geometry in atom_map.geometries:
        structure = sides[geometry.side][geometry.participant_index - 1]
        aligned = align_geometry(structure, geometry.elements, geometry.coordinates)
        if aligned is None:
            return "geometry_unreadable", []
        by_atom_index = dict(zip(geometry.atom_indices, aligned, strict=True))
        mapping: dict[int, int] = {}
        for side, participant_index, atom_index, ts_atom in atom_map.pairs:
            if (side, participant_index) == (geometry.side, geometry.participant_index):
                mapping[by_atom_index[atom_index]] = ts_atom
        to_ts[(geometry.side, geometry.participant_index)] = mapping
    reactant_maps = [to_ts.get(("reactant", i + 1), {}) for i in range(len(left))]
    product_maps = [to_ts.get(("product", i + 1), {}) for i in range(len(right))]
    outcome = derive_by_atom_map(
        left, right, reactant_maps, product_maps, families=families, limits=limits, with_evidence=with_evidence
    )
    if outcome.status != "used" or outcome.result is None:
        return "incomplete", []
    return "used", [
        DerivedMatch(m.family, ROUTE_ATOM_MAP, m.direction, m.evidence, atom_map.key) for m in outcome.result.matches
    ]
