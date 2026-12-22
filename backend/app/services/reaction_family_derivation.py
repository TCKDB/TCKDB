"""Derivation of the families of reaction entries, from their stored structures and atom maps.

The derivation is a function of the participants' structures, the atom maps, the family data and the method version,
and is cached in process under exactly that key. A read runs it for the entries a response returns, after paging,
never for a whole candidate set, with the atom maps its profile may see. The rows kept for an entry
(:mod:`app.services.reaction_family_storage`) are derived from every map the entry has, and a read filters them to
the maps it may see.
"""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import asdict
from threading import Lock

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.chemistry.reaction_families.derivation import METHOD_VERSION
from app.chemistry.reaction_families.reaction import (
    ROUTE_ATOM_MAP,
    AtomMapInput,
    Derivation,
    MapGeometry,
    ParticipantInput,
    derive_reaction,
)
from app.chemistry.reaction_families.rmg_groups import (
    family_origin,
    manifest,
    tckdb_family_digest,
    tckdb_manifest,
)
from app.chemistry.reaction_family_display import reaction_family_display_name
from app.db.models.common import MoleculeKind, ReactionRole, SubmissionRecordType
from app.db.models.geometry import GeometryAtom
from app.db.models.reaction import ReactionEntry, ReactionEntryStructureParticipant, ReactionFamily
from app.db.models.reaction_atom_map import ReactionAtomMap, ReactionAtomMapPair
from app.db.models.species import Species, SpeciesEntry
from app.db.models.transition_state import TransitionStateEntry
from app.schemas.reads.scientific_reaction_family import (
    AtomMapUse,
    DeclaredFamilyCheck,
    DerivedAtomMapUse,
    DerivedReactionFamily,
    InconclusiveFamily,
    InconclusiveReason,
    ReactionFamilyDataSource,
    ReactionFamilyDerivation,
    ReactionFamilyDerivationStatus,
    ReactionFamilyDirection,
    ReactionFamilyOrigin,
    ReactionFamilyRoute,
    ReactionFamilyWarning,
    TckdbFamilyDataSource,
)
from app.services.scientific_read.common import review_floor_predicate, where_visible

__all__ = [
    "WARNING_DECLARED_NOT_DERIVED",
    "current_version",
    "derive_cached",
    "derive_for_entries",
    "inputs_digests",
    "load_maps",
    "load_participants",
    "origin_of",
]

WARNING_DECLARED_NOT_DERIVED = "reaction_family_declared_not_derived"

_CACHE_SIZE = 4096
_cache: OrderedDict[str, Derivation] = OrderedDict()
_cache_lock = Lock()


def _digest(
    reactants: Sequence[ParticipantInput],
    products: Sequence[ParticipantInput],
    maps: Sequence[AtomMapInput],
    with_evidence: bool,
) -> str:
    source = manifest()
    payload = json.dumps(
        [
            [source["release_commit"], tckdb_family_digest(), METHOD_VERSION, with_evidence],
            [[p.smiles, p.charge, p.multiplicity, p.has_structure, p.is_electron] for p in reactants],
            [[p.smiles, p.charge, p.multiplicity, p.has_structure, p.is_electron] for p in products],
            [[m.key, m.geometries, m.pairs] for m in maps],
        ],
        default=asdict,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def derive_cached(
    reactants: Sequence[ParticipantInput],
    products: Sequence[ParticipantInput],
    maps: Sequence[AtomMapInput],
    with_evidence: bool,
) -> Derivation:
    key = _digest(reactants, products, maps, with_evidence)
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None:
            _cache.move_to_end(key)
            return hit
    result = derive_reaction(reactants, products, maps, with_evidence=with_evidence)
    with _cache_lock:
        _cache[key] = result
        while len(_cache) > _CACHE_SIZE:
            _cache.popitem(last=False)
    return result


def origin_of(family: str) -> ReactionFamilyOrigin | None:
    """Who defines the family, or ``None`` for a name neither RMG's data nor TCKDB's holds."""
    origin = family_origin(family)
    return None if origin is None else ReactionFamilyOrigin(origin)


def current_version() -> tuple[str, str, str]:
    """The method version, the RMG family-data commit and the TCKDB definitions digest a derivation made now is
    computed under."""
    return METHOD_VERSION, str(manifest()["release_commit"]), tckdb_family_digest()


def inputs_digests(
    session: Session,
    entry_ids: Sequence[int],
    participants: dict[int, dict[ReactionRole, list[ParticipantInput]]] | None = None,
) -> dict[int, str]:
    """A digest of what the derivation of each entry reads: its participants' structures and every atom map it has.

    A map counts whether or not a reader may see it, and by its transition-state entry and number of atom pairs
    (a stored map is never edited). The digest ignores the method and the family data, which a stored derivation
    records beside it.
    """
    ids = sorted(set(entry_ids))
    if not ids:
        return {}
    sides = participants if participants is not None else load_participants(session, ids)
    signatures: dict[int, list[list[int]]] = {i: [] for i in ids}
    for entry_id, map_id, ts_id, pairs in session.execute(
        select(
            ReactionAtomMap.reaction_entry_id,
            ReactionAtomMap.id,
            ReactionAtomMap.transition_state_entry_id,
            func.count(ReactionAtomMapPair.id),
        )
        .outerjoin(ReactionAtomMapPair, ReactionAtomMapPair.atom_map_id == ReactionAtomMap.id)
        .where(ReactionAtomMap.reaction_entry_id.in_(ids))
        .group_by(ReactionAtomMap.reaction_entry_id, ReactionAtomMap.id, ReactionAtomMap.transition_state_entry_id)
        .order_by(ReactionAtomMap.reaction_entry_id, ReactionAtomMap.id)
    ).all():
        signatures[entry_id].append([map_id, ts_id, pairs])
    out: dict[int, str] = {}
    for entry_id in ids:
        roles = sides[entry_id]
        payload = json.dumps(
            [
                [
                    [p.smiles, p.charge, p.multiplicity, p.has_structure, p.is_electron]
                    for p in roles[ReactionRole.reactant]
                ],
                [
                    [p.smiles, p.charge, p.multiplicity, p.has_structure, p.is_electron]
                    for p in roles[ReactionRole.product]
                ],
                signatures[entry_id],
            ],
            separators=(",", ":"),
        )
        out[entry_id] = hashlib.sha256(payload.encode()).hexdigest()
    return out


def load_participants(session: Session, entry_ids: Sequence[int]) -> dict[int, dict[ReactionRole, list[ParticipantInput]]]:
    rows = session.execute(
        select(
            ReactionEntryStructureParticipant.reaction_entry_id,
            ReactionEntryStructureParticipant.role,
            Species.kind,
            Species.smiles,
            Species.charge,
            Species.multiplicity,
        )
        .join(SpeciesEntry, SpeciesEntry.id == ReactionEntryStructureParticipant.species_entry_id)
        .join(Species, Species.id == SpeciesEntry.species_id)
        .where(ReactionEntryStructureParticipant.reaction_entry_id.in_(entry_ids))
        .order_by(
            ReactionEntryStructureParticipant.reaction_entry_id,
            ReactionEntryStructureParticipant.role,
            ReactionEntryStructureParticipant.participant_index,
        )
    ).all()
    found: dict[int, dict[ReactionRole, list[ParticipantInput]]] = {
        i: {ReactionRole.reactant: [], ReactionRole.product: []} for i in entry_ids
    }
    for entry_id, role, kind, smiles, charge, multiplicity in rows:
        found[entry_id][role].append(
            ParticipantInput(
                smiles,
                charge,
                multiplicity,
                kind == MoleculeKind.molecule and bool(smiles),
                is_electron=kind == MoleculeKind.electron,
            )
        )
    return found


def load_maps(
    session: Session, entry_ids: Sequence[int], *, visible_only: bool = True
) -> tuple[dict[int, list[AtomMapInput]], dict[int, str]]:
    """The atom maps of the entries, by entry, and the public ref of each map's transition-state entry.

    With ``visible_only`` (a read's view) only the maps ``has_atom_map`` counts are returned, so a map of a
    transition-state entry the review floor hides is left out. Without it, every stored map is.
    """
    statement = select(
        ReactionAtomMap.id,
        ReactionAtomMap.reaction_entry_id,
        ReactionAtomMap.transition_state_entry_id,
        TransitionStateEntry.public_ref,
    ).join(TransitionStateEntry, TransitionStateEntry.id == ReactionAtomMap.transition_state_entry_id)
    statement = statement.where(ReactionAtomMap.reaction_entry_id.in_(entry_ids))
    if visible_only:
        statement = where_visible(
            statement,
            review_floor_predicate(
                ReactionAtomMap.transition_state_entry_id, SubmissionRecordType.transition_state_entry
            ),
        )
    headers = session.execute(statement.order_by(ReactionAtomMap.id)).all()
    refs = {ts_id: ref for _, _, ts_id, ref in headers}
    if not headers:
        return {}, refs
    map_ids = [h[0] for h in headers]
    pair_rows = session.execute(
        select(
            ReactionAtomMapPair.atom_map_id,
            ReactionAtomMapPair.side,
            ReactionEntryStructureParticipant.participant_index,
            ReactionAtomMapPair.geometry_id,
            ReactionAtomMapPair.atom_index,
            ReactionAtomMapPair.ts_atom_index,
        )
        .join(
            ReactionEntryStructureParticipant,
            ReactionEntryStructureParticipant.id == ReactionAtomMapPair.structure_participant_id,
        )
        .where(ReactionAtomMapPair.atom_map_id.in_(map_ids))
        .order_by(ReactionAtomMapPair.atom_map_id, ReactionAtomMapPair.side, ReactionAtomMapPair.atom_index)
    ).all()
    geometry_ids = sorted({row[3] for row in pair_rows})
    atoms: dict[int, list[tuple[int, str, float, float, float]]] = {}
    for geometry_id, atom_index, element, x, y, z in session.execute(
        select(
            GeometryAtom.geometry_id,
            GeometryAtom.atom_index,
            GeometryAtom.element,
            GeometryAtom.x,
            GeometryAtom.y,
            GeometryAtom.z,
        )
        .where(GeometryAtom.geometry_id.in_(geometry_ids))
        .order_by(GeometryAtom.geometry_id, GeometryAtom.atom_index)
    ).all():
        atoms.setdefault(geometry_id, []).append((atom_index, element.strip(), x, y, z))
    built: dict[int, list[AtomMapInput]] = {}
    for map_id, entry_id, ts_id, _ in headers:
        geometries: dict[tuple[str, int], int] = {}
        pairs: list[tuple[str, int, int, int]] = []
        for pair_map, side, participant_index, geometry_id, atom_index, ts_atom in pair_rows:
            if pair_map != map_id:
                continue
            geometries[(side.value, participant_index)] = geometry_id
            pairs.append((side.value, participant_index, atom_index, ts_atom))
        shapes = tuple(
            MapGeometry(
                side=side,
                participant_index=index,
                atom_indices=tuple(a[0] for a in atoms[geometry_id]),
                elements=tuple(a[1] for a in atoms[geometry_id]),
                coordinates=tuple((a[2], a[3], a[4]) for a in atoms[geometry_id]),
            )
            for (side, index), geometry_id in sorted(geometries.items())
        )
        built.setdefault(entry_id, []).append(AtomMapInput(ts_id, shapes, tuple(pairs)))
    return built, refs


def _declared_check(
    derivation: Derivation, declared: str | None, raw: str | None
) -> tuple[DeclaredFamilyCheck, list[ReactionFamilyWarning]]:
    if declared is None:
        return (
            DeclaredFamilyCheck.declared_outside_vocabulary if raw else DeclaredFamilyCheck.no_declared_family,
            [],
        )
    if derivation.status != "derived":
        return DeclaredFamilyCheck.structures_unavailable, []
    if declared in derivation.withheld or any(m.family == declared for m in derivation.matches):
        return DeclaredFamilyCheck.fits, []
    if declared not in derivation.checked:
        return DeclaredFamilyCheck.not_checked, []
    if declared in derivation.inconclusive:
        return DeclaredFamilyCheck.inconclusive, []
    return DeclaredFamilyCheck.not_derived, [
        ReactionFamilyWarning.of(WARNING_DECLARED_NOT_DERIVED, declared_family=declared)
    ]


def _read_model(
    derivation: Derivation,
    declared: str | None,
    raw: str | None,
    ts_refs: dict[int, str],
    with_evidence: bool,
) -> ReactionFamilyDerivation:
    source = manifest()
    check, warnings = _declared_check(derivation, declared, raw)
    return ReactionFamilyDerivation(
        status=ReactionFamilyDerivationStatus(derivation.status),
        reason=derivation.reason,
        family_data=ReactionFamilyDataSource(
            source=str(source["source"]), release=str(source["release_tag"]), commit=str(source["release_commit"])
        ),
        tckdb_family_data=TckdbFamilyDataSource(
            source=str(tckdb_manifest()["source"]),
            version=str(tckdb_manifest()["version"]),
            digest=tckdb_family_digest(),
        ),
        method_version=derivation.method_version,
        matches=[
            DerivedReactionFamily(
                family=m.family,
                display_name=reaction_family_display_name(m.family),
                origin=origin_of(m.family),
                route=ReactionFamilyRoute(m.route),
                direction=ReactionFamilyDirection(m.direction),
                transition_state_entry_ref=ts_refs.get(m.map_key) if m.route == ROUTE_ATOM_MAP and m.map_key else None,
                evidence=m.evidence if with_evidence else None,
            )
            for m in derivation.matches
        ],
        checked_families=list(derivation.checked),
        inconclusive_families=[
            InconclusiveFamily(
                family=name,
                display_name=reaction_family_display_name(name),
                origin=origin_of(name),
                reason=InconclusiveReason(reason),
            )
            for name, reason in sorted(derivation.inconclusive.items())
        ],
        atom_maps=[
            DerivedAtomMapUse(transition_state_entry_ref=ts_refs[m.key], status=AtomMapUse(m.status))
            for m in derivation.maps
            if m.key in ts_refs
        ],
        declared_family_check=check,
        warnings=warnings,
    )


def derive_for_entries(
    session: Session, entry_ids: Sequence[int], *, with_evidence: bool
) -> dict[int, ReactionFamilyDerivation]:
    """The derivation for each reaction entry, in one batch of queries."""
    ids = sorted(set(entry_ids))
    if not ids:
        return {}
    participants = load_participants(session, ids)
    maps, ts_refs = load_maps(session, ids)
    entries = {
        entry.id: (entry, name)
        for entry, name in session.execute(
            select(ReactionEntry, ReactionFamily.name)
            .outerjoin(ReactionFamily, ReactionFamily.id == ReactionEntry.reaction_family_id)
            .where(ReactionEntry.id.in_(ids))
        ).all()
    }
    out: dict[int, ReactionFamilyDerivation] = {}
    for entry_id in ids:
        entry, declared = entries[entry_id]
        sides = participants[entry_id]
        derivation = derive_cached(
            sides[ReactionRole.reactant], sides[ReactionRole.product], maps.get(entry_id, ()), with_evidence
        )
        out[entry_id] = _read_model(derivation, declared, entry.reaction_family_raw, ts_refs, with_evidence)
    return out
