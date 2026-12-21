"""The families derived for each reaction entry, kept in two tables, and what a read makes of them.

The derivation itself is :func:`app.services.reaction_family_derivation.derive_cached`. This module keeps its result
(:func:`store_family_derivations`, called when an entry is deposited and by ``scripts/ops/derive_reaction_families.py``),
tells a read whether the kept copy can be trusted (:func:`stored_copies`), builds the family a row shows
(:func:`family_displays`) and answers the family filter from the kept rows (:func:`classify_for_family_filter`).

A kept copy is current when its method version, its family-data commit and its inputs digest equal the ones a derivation
made now would carry. Anything else is ``missing`` (no header) or ``stale``. A read never serves a stale copy as
current: it derives the entry again for the response and says the copy is behind. The family filter searches kept rows
only, so it cannot consider an undeclared entry whose copy is missing or stale, and says how many.

Rows found at an atom map name the transition-state entry of the map. A read leaves out the rows of an entry its profile
hides, the way the derivation of the response leaves out the map.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from sqlalchemy import and_, delete, insert, select
from sqlalchemy.orm import Session

from app.chemistry.reaction_families.reaction import ROUTE_ATOM_MAP, ROUTE_PRODUCT_MATCH
from app.chemistry.reaction_families.rmg_groups import manifest
from app.chemistry.reaction_family_display import reaction_family_display_name
from app.db.models.common import (
    DerivedFamilyDirection,
    DerivedFamilyRoute,
    ReactionFamilyDerivationState,
    ReactionRole,
    SubmissionRecordType,
)
from app.db.models.reaction import ReactionEntry, ReactionFamily
from app.db.models.reaction_family_derivation import ReactionEntryDerivedFamily, ReactionEntryFamilyDerivation
from app.db.models.transition_state import TransitionStateEntry
from app.schemas.reads.scientific_reaction_family import (
    FamilyName,
    ReactionFamilyAbsence,
    ReactionFamilyDerivation,
    ReactionFamilyDerivationStatus,
    ReactionFamilyDisplay,
    ReactionFamilyOrigin,
    ReactionFamilySource,
    StoredCopyState,
)
from app.services.reaction_family_derivation import (
    current_version,
    derive_cached,
    inputs_digests,
    load_maps,
    load_participants,
    origin_of,
)
from app.services.scientific_read.common import review_floor_predicate, where_visible

__all__ = [
    "CAUSE_CURRENT",
    "CAUSE_MISSING",
    "CAUSE_STALE_INPUTS",
    "CAUSE_STALE_VERSION",
    "FamilyFilterClassification",
    "StoredCopy",
    "classify_for_family_filter",
    "copy_causes",
    "family_displays",
    "family_name",
    "store_family_derivations",
    "stored_copies",
    "visible_transition_state_entry_ids",
]

logger = logging.getLogger(__name__)

_STATUS_ABSENCE = {
    ReactionFamilyDerivationStatus.structures_missing: ReactionFamilyAbsence.structures_missing,
    ReactionFamilyDerivationStatus.structures_unreadable: ReactionFamilyAbsence.structures_unreadable,
}


def family_name(identifier: str) -> FamilyName:
    """The identifier with the name TCKDB shows for it and who defines it."""
    return FamilyName(
        family=identifier, display_name=reaction_family_display_name(identifier), origin=origin_of(identifier)
    )


def _sorted_names(identifiers: Iterable[str]) -> list[FamilyName]:
    names = [family_name(i) for i in set(identifiers)]
    return sorted(names, key=lambda n: (n.display_name, n.family))


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


def store_family_derivations(session: Session, entry_ids: Sequence[int]) -> int:
    """Derive each entry from every stored atom map it has and replace its kept rows; the number of entries written.

    The rows carry the matches of every map, so a read can leave out the maps its profile hides. An entry whose
    derivation raises is left as it was and logged: a deposit never fails for the chemistry.
    """
    ids = sorted(set(entry_ids))
    if not ids:
        return 0
    participants = load_participants(session, ids)
    maps, _ = load_maps(session, ids, visible_only=False)
    digests = inputs_digests(session, ids, participants)
    method_version, commit, tckdb_digest = current_version()
    release = str(manifest()["release_tag"])
    family_ids = {name: family_id for family_id, name in session.execute(select(ReactionFamily.id, ReactionFamily.name))}

    headers: list[dict] = []
    matches: list[dict] = []
    written: list[int] = []
    for entry_id in ids:
        sides = participants[entry_id]
        try:
            derivation = derive_cached(
                sides[ReactionRole.reactant], sides[ReactionRole.product], maps.get(entry_id, ()), False
            )
        except Exception:
            logger.exception("reaction family derivation failed for a reaction entry")
            continue
        written.append(entry_id)
        headers.append(
            {
                "reaction_entry_id": entry_id,
                "status": ReactionFamilyDerivationState(derivation.status),
                "reason": derivation.reason,
                "method_version": method_version,
                "family_data_release": release,
                "family_data_commit": commit,
                "tckdb_family_data_digest": tckdb_digest,
                "inputs_digest": digests[entry_id],
                "checked_families": list(derivation.checked),
                "inconclusive_families": sorted(derivation.inconclusive),
            }
        )
        seen: set[tuple] = set()
        for m in derivation.matches:
            family_id = family_ids.get(m.family)
            key = (m.family, m.route, m.direction, m.map_key)
            if family_id is None or key in seen:
                continue
            seen.add(key)
            matches.append(
                {
                    "reaction_entry_id": entry_id,
                    "reaction_family_id": family_id,
                    "route": DerivedFamilyRoute(m.route),
                    "direction": DerivedFamilyDirection(m.direction),
                    "transition_state_entry_id": m.map_key if m.route == ROUTE_ATOM_MAP else None,
                }
            )
    if written:
        session.execute(delete(ReactionEntryDerivedFamily).where(ReactionEntryDerivedFamily.reaction_entry_id.in_(written)))
        session.execute(
            delete(ReactionEntryFamilyDerivation).where(ReactionEntryFamilyDerivation.reaction_entry_id.in_(written))
        )
        session.execute(insert(ReactionEntryFamilyDerivation), headers)
        if matches:
            session.execute(insert(ReactionEntryDerivedFamily), matches)
        session.flush()
    return len(written)


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


@dataclass
class StoredMatch:
    family: str
    route: str
    direction: str
    transition_state_entry_id: int | None


@dataclass
class StoredCopy:
    """The kept derivation of one entry and whether it can be trusted."""

    state: StoredCopyState
    header: ReactionEntryFamilyDerivation | None = None
    matches: list[StoredMatch] = field(default_factory=list)

    def visible_families(self, visible_ts: set[int]) -> set[str]:
        """The families of the matches a reader may see: every ``product_match``, and a map's where its entry is visible."""
        return {
            m.family
            for m in self.matches
            if m.route == ROUTE_PRODUCT_MATCH or (m.transition_state_entry_id in visible_ts)
        }


def visible_transition_state_entry_ids(session: Session, ts_entry_ids: Iterable[int]) -> set[int]:
    """The transition-state entries among ``ts_entry_ids`` the active profile's review floor leaves visible."""
    ids = set(ts_entry_ids)
    if not ids:
        return set()
    statement = where_visible(
        select(TransitionStateEntry.id).where(TransitionStateEntry.id.in_(ids)),
        review_floor_predicate(TransitionStateEntry.id, SubmissionRecordType.transition_state_entry),
    )
    return set(session.scalars(statement))


#: Why a kept derivation cannot be used, or ``current`` when it can.
CAUSE_CURRENT = "current"
CAUSE_MISSING = "missing"
#: Computed under another method version or other family data.
CAUSE_STALE_VERSION = "stale_version"
#: Computed under the current version, from structures or atom maps the entry no longer has.
CAUSE_STALE_INPUTS = "stale_inputs"


def copy_causes(
    session: Session, ids: Sequence[int]
) -> tuple[dict[int, ReactionEntryFamilyDerivation], dict[int, str]]:
    """The kept header of each entry that has one, and for each entry whether its kept derivation is current and,
    when it is not, why."""
    method_version, commit, tckdb_digest = current_version()
    headers = {
        h.reaction_entry_id: h
        for h in session.scalars(
            select(ReactionEntryFamilyDerivation).where(ReactionEntryFamilyDerivation.reaction_entry_id.in_(ids))
        )
    }
    digests = inputs_digests(session, list(headers))
    causes: dict[int, str] = {}
    for entry_id in ids:
        header = headers.get(entry_id)
        if header is None:
            causes[entry_id] = CAUSE_MISSING
        elif (
            header.method_version != method_version
            or header.family_data_commit != commit
            or header.tckdb_family_data_digest != tckdb_digest
        ):
            causes[entry_id] = CAUSE_STALE_VERSION
        elif header.inputs_digest != digests[entry_id]:
            causes[entry_id] = CAUSE_STALE_INPUTS
        else:
            causes[entry_id] = CAUSE_CURRENT
    return headers, causes


def _states(
    session: Session, ids: Sequence[int]
) -> tuple[dict[int, ReactionEntryFamilyDerivation], dict[int, StoredCopyState]]:
    """The kept header of each entry that has one, and whether each entry's kept derivation can be trusted."""
    headers, causes = copy_causes(session, ids)
    states = {
        entry_id: (
            StoredCopyState.current
            if cause == CAUSE_CURRENT
            else StoredCopyState.missing
            if cause == CAUSE_MISSING
            else StoredCopyState.stale
        )
        for entry_id, cause in causes.items()
    }
    return headers, states


def stored_copies(session: Session, entry_ids: Sequence[int]) -> dict[int, StoredCopy]:
    """The kept derivation of each entry: ``current``, ``stale`` (another version or other inputs) or ``missing``."""
    ids = sorted(set(entry_ids))
    if not ids:
        return {}
    headers, states = _states(session, ids)
    copies = {i: StoredCopy(states[i], headers.get(i)) for i in ids}
    current = [i for i in ids if states[i] is StoredCopyState.current]
    if current:
        for entry_id, name, route, direction, ts_id in session.execute(
            select(
                ReactionEntryDerivedFamily.reaction_entry_id,
                ReactionFamily.name,
                ReactionEntryDerivedFamily.route,
                ReactionEntryDerivedFamily.direction,
                ReactionEntryDerivedFamily.transition_state_entry_id,
            )
            .join(ReactionFamily, ReactionFamily.id == ReactionEntryDerivedFamily.reaction_family_id)
            .where(ReactionEntryDerivedFamily.reaction_entry_id.in_(current))
            .order_by(ReactionEntryDerivedFamily.id)
        ):
            copies[entry_id].matches.append(StoredMatch(name, route.value, direction.value, ts_id))
    return copies


def _derived_display(
    status: ReactionFamilyDerivationStatus,
    families: Iterable[str],
    checked: int,
    inconclusive: Iterable[str],
    stored_copy: StoredCopyState,
) -> ReactionFamilyDisplay:
    if status is not ReactionFamilyDerivationStatus.derived:
        return ReactionFamilyDisplay(
            source=ReactionFamilySource.none, reason=_STATUS_ABSENCE[status], stored_copy=stored_copy
        )
    names = _sorted_names(families)
    if names:
        # Beside a family TCKDB defines, say which RMG families were not ruled out.
        beside_tckdb = any(n.origin is ReactionFamilyOrigin.tckdb for n in names)
        return ReactionFamilyDisplay(
            source=ReactionFamilySource.derived,
            families=names,
            inconclusive_families=(
                [n for n in _sorted_names(inconclusive) if n.origin is ReactionFamilyOrigin.rmg] if beside_tckdb else []
            ),
            stored_copy=stored_copy,
        )
    return ReactionFamilyDisplay(
        source=ReactionFamilySource.none,
        reason=ReactionFamilyAbsence.no_family_fits,
        checked_family_count=checked,
        inconclusive_families=_sorted_names(inconclusive),
        stored_copy=stored_copy,
    )


def family_displays(
    session: Session,
    entry_ids: Sequence[int],
    *,
    derivations: Mapping[int, ReactionFamilyDerivation] | None = None,
) -> dict[int, ReactionFamilyDisplay]:
    """The family each entry's row shows.

    A declared family is shown as it is. For an entry that declares none, a current kept derivation supplies the
    families (leaving out the maps the profile hides). Otherwise ``derivations``, the response's own derivation,
    does; a caller that cannot derive passes none, and such an entry reads ``not_derived_yet``.
    """
    ids = sorted(set(entry_ids))
    if not ids:
        return {}
    declared = {
        entry_id: (name, raw)
        for entry_id, name, raw in session.execute(
            select(ReactionEntry.id, ReactionFamily.name, ReactionEntry.reaction_family_raw)
            .outerjoin(ReactionFamily, ReactionFamily.id == ReactionEntry.reaction_family_id)
            .where(ReactionEntry.id.in_(ids))
        )
    }
    copies = stored_copies(session, ids)
    visible_ts = visible_transition_state_entry_ids(
        session,
        {m.transition_state_entry_id for c in copies.values() for m in c.matches if m.transition_state_entry_id},
    )
    out: dict[int, ReactionFamilyDisplay] = {}
    for entry_id in ids:
        name, raw = declared[entry_id]
        copy = copies[entry_id]
        if name is not None:
            out[entry_id] = ReactionFamilyDisplay(
                source=ReactionFamilySource.declared, families=[family_name(name)], stored_copy=copy.state
            )
        elif raw:
            out[entry_id] = ReactionFamilyDisplay(source=ReactionFamilySource.declared, stored_copy=copy.state)
        elif copy.state is StoredCopyState.current and copy.header is not None:
            out[entry_id] = _derived_display(
                ReactionFamilyDerivationStatus(copy.header.status.value),
                copy.visible_families(visible_ts),
                len(copy.header.checked_families),
                copy.header.inconclusive_families,
                copy.state,
            )
        elif derivations is not None and entry_id in derivations:
            derivation = derivations[entry_id]
            out[entry_id] = _derived_display(
                derivation.status,
                (m.family for m in derivation.matches),
                len(derivation.checked_families),
                (f.family for f in derivation.inconclusive_families),
                copy.state,
            )
        else:
            out[entry_id] = ReactionFamilyDisplay(
                source=ReactionFamilySource.none, reason=ReactionFamilyAbsence.not_derived_yet, stored_copy=copy.state
            )
    return out


# ---------------------------------------------------------------------------
# The family filter
# ---------------------------------------------------------------------------


@dataclass
class FamilyFilterClassification:
    """How the entries of a candidate set stand against one family.

    ``declared``: the entry declares the family. ``derived``: it declares none and a usable kept derivation has the
    family. ``missing`` and ``stale``: it declares none and its kept derivation cannot be used, so the filter could not
    consider it. An entry in none of the four is not a match.
    """

    declared: set[int] = field(default_factory=set)
    derived: set[int] = field(default_factory=set)
    missing: set[int] = field(default_factory=set)
    stale: set[int] = field(default_factory=set)

    @property
    def not_considered(self) -> set[int]:
        return self.missing | self.stale

    @property
    def kept(self) -> set[int]:
        return self.declared | self.derived | self.missing | self.stale

    def match_of(self, entry_id: int) -> str | None:
        if entry_id in self.declared:
            return "declared"
        if entry_id in self.derived:
            return "derived"
        return None


def classify_for_family_filter(
    session: Session, entries: Sequence[ReactionEntry], family_id: int
) -> FamilyFilterClassification:
    """Classify ``entries`` against the family with id ``family_id``, from the kept rows only."""
    result = FamilyFilterClassification()
    undeclared: list[int] = []
    for entry in entries:
        if entry.reaction_family_id == family_id:
            result.declared.add(entry.id)
        elif entry.reaction_family_id is None and not entry.reaction_family_raw:
            undeclared.append(entry.id)
    if not undeclared:
        return result
    _, states = _states(session, undeclared)
    usable: list[int] = []
    for entry_id in undeclared:
        state = states[entry_id]
        if state is StoredCopyState.missing:
            result.missing.add(entry_id)
        elif state is StoredCopyState.stale:
            result.stale.add(entry_id)
        else:
            usable.append(entry_id)
    if usable:
        rows = session.execute(
            select(
                ReactionEntryDerivedFamily.reaction_entry_id,
                ReactionEntryDerivedFamily.route,
                ReactionEntryDerivedFamily.transition_state_entry_id,
            ).where(
                and_(
                    ReactionEntryDerivedFamily.reaction_entry_id.in_(usable),
                    ReactionEntryDerivedFamily.reaction_family_id == family_id,
                )
            )
        ).all()
        visible_ts = visible_transition_state_entry_ids(session, {ts for _, _, ts in rows if ts is not None})
        for entry_id, route, ts_id in rows:
            if route is DerivedFamilyRoute.product_match or ts_id in visible_ts:
                result.derived.add(entry_id)
    return result
