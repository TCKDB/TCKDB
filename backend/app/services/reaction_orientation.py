"""Which side of a reaction entry a rate consumes and which it produces.

A reaction entry keeps the orientation its depositor wrote; a kinetics record's ``direction`` is relative to it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Hashable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.common import EntryOrientation, KineticsDirection, RateOrientationBasis, ReactionRole, SideRelation
from app.db.models.reaction import ReactionEntry, ReactionEntryStructureParticipant
from app.db.models.species import SpeciesEntry
from app.schemas.entities.kinetics import KineticsRead
from app.schemas.fragments.rate_orientation import RateOrientation, RateOrientationSpecies


@dataclass(frozen=True)
class Sides:
    """Two sides, one item per molecule in the order written; equality between sides ignores that order."""

    consumes: tuple[Hashable, ...]
    produces: tuple[Hashable, ...]

    def swapped(self) -> Sides:
        return Sides(consumes=self.produces, produces=self.consumes)

    @property
    def empty(self) -> bool:
        return not self.consumes and not self.produces

    @property
    def symmetric(self) -> bool:
        """Both sides hold the same molecules; sides with no molecule are not symmetric."""
        return not self.empty and Counter(self.consumes) == Counter(self.produces)


def _token(value: Any) -> Any:
    return getattr(value, "value", value)


def participant_sides(participants: Iterable[Any], key: Callable[[Any], Hashable] | None = None) -> Sides:
    """The sides of structure participants as written: reactants are consumed, products produced."""
    key = key or (lambda p: p.species_entry_id)
    ordered = sorted(participants, key=lambda p: p.participant_index)
    return Sides(
        consumes=tuple(key(p) for p in ordered if _token(p.role) == ReactionRole.reactant.value),
        produces=tuple(key(p) for p in ordered if _token(p.role) == ReactionRole.product.value),
    )


def entry_sides(entry: ReactionEntry, key: Callable[[Any], Hashable] | None = None) -> Sides:
    """The entry's sides as written, by species entry id unless ``key`` says otherwise."""
    return participant_sides(entry.structure_participants, key)


def effective_sides(entry: ReactionEntry | Sides, direction: KineticsDirection | str | None) -> Sides | None:
    """The sides a rate of this direction runs between; ``None`` when the direction names no single side."""
    sides = entry if isinstance(entry, Sides) else entry_sides(entry)
    token = _token(direction)
    if token == KineticsDirection.forward.value:
        return sides
    if token == KineticsDirection.reverse.value:
        return sides.swapped()
    return None


def orientation(entry: ReactionEntry | Sides, direction: KineticsDirection | str | None) -> tuple[RateOrientationBasis, Sides | None]:
    """The basis of a rate's orientation and the sides it states.

    No sides are stated for a rate with no direction or an entry with no participant.
    """
    sides = entry if isinstance(entry, Sides) else entry_sides(entry)
    token = _token(direction)
    if token is None or sides.empty:
        return RateOrientationBasis.not_recorded, None
    effective = effective_sides(sides, token)
    assert effective is not None
    if sides.symmetric:
        return RateOrientationBasis.symmetric, effective
    if token == KineticsDirection.forward.value:
        return RateOrientationBasis.entry_as_written, effective
    return RateOrientationBasis.entry_reversed, effective


def relation(a: Sides, b: Sides) -> SideRelation:
    """How two pairs of sides relate, each side compared as a multiset."""
    if a.empty or b.empty:
        return SideRelation.unrelated
    a_sides = (Counter(a.consumes), Counter(a.produces))
    b_sides = (Counter(b.consumes), Counter(b.produces))
    same = a_sides == b_sides
    opposite = a_sides == b_sides[::-1]
    if same and opposite:
        return SideRelation.symmetric
    if same:
        return SideRelation.same
    if opposite:
        return SideRelation.opposite
    return SideRelation.unrelated


def same_species_orientation(entry_reactants: Sequence[Hashable], entry_products: Sequence[Hashable]) -> EntryOrientation:
    """The reading of an entry whose two sides hold the same species, given its sides as species-entry ids.

    ``symmetric`` when the sides are the same species entries; ``same_species_different_entries`` when they are different entries of the
    species, which a query that names species cannot tell apart.
    """
    return EntryOrientation.symmetric if Counter(entry_reactants) == Counter(entry_products) else EntryOrientation.same_species_different_entries


def entry_readings(
    entry_reactants: Sequence[Hashable],
    entry_products: Sequence[Hashable],
    named_reactants: Sequence[Hashable],
    named_products: Sequence[Hashable],
) -> tuple[bool, bool]:
    """Whether an entry is written as the named species entries are, and whether it is written the other way round.

    Every sequence holds species-entry ids, compared as counts: naming an entry twice needs it twice on its side. A
    side the query leaves empty constrains nothing, so both readings can fit.
    """
    reactants, products = Counter(entry_reactants), Counter(entry_products)
    named_r, named_p = Counter(named_reactants), Counter(named_products)
    return named_r <= reactants and named_p <= products, named_r <= products and named_p <= reactants


def named_entry_orientation(
    entry_reactants: Sequence[Hashable],
    entry_products: Sequence[Hashable],
    named_reactants: Sequence[Hashable],
    named_products: Sequence[Hashable],
) -> EntryOrientation | None:
    """How an entry is written relative to the species entries a query names; ``None`` when they do not decide it.

    ``as_queried`` or ``opposite`` when exactly one reading fits. ``None`` when both fit (a named entry on both sides
    says nothing about the way round) or neither does; the species are compared instead.
    """
    as_written, swapped = entry_readings(entry_reactants, entry_products, named_reactants, named_products)
    if as_written == swapped:
        return None
    return EntryOrientation.as_queried if as_written else EntryOrientation.opposite


def stoichiometries(side: Iterable[Hashable]) -> tuple[int, ...]:
    """The stoichiometric coefficients of one side, sorted."""
    return tuple(sorted(Counter(side).values()))


def _species_list(side: tuple[Hashable, ...]) -> list[RateOrientationSpecies]:
    return [
        RateOrientationSpecies(species_entry_ref=str(ref), stoichiometry=count)
        for ref, count in Counter(side).items()  # first written first
    ]


def rate_orientation(
    sides: Sides, direction: KineticsDirection | str | None, *, reaction_entry_ref: str
) -> RateOrientation:
    """The read block for one rate; ``sides`` hold species-entry public refs."""
    basis, stated = orientation(sides, direction)
    return RateOrientation(
        consumes=None if stated is None else _species_list(stated.consumes),
        produces=None if stated is None else _species_list(stated.produces),
        basis=basis,
        reaction_entry_ref=reaction_entry_ref,
    )


def entry_ref_sides(session: Session, reaction_entry_ids: Iterable[int]) -> dict[int, tuple[str, Sides]]:
    """``reaction entry id -> (its public ref, its sides as species-entry public refs)``."""
    ids = set(reaction_entry_ids)
    if not ids:
        return {}
    refs = dict(session.execute(select(ReactionEntry.id, ReactionEntry.public_ref).where(ReactionEntry.id.in_(ids))).all())
    grouped: dict[int, list[Any]] = {entry_id: [] for entry_id in refs}
    for row in session.execute(
        select(
            ReactionEntryStructureParticipant.reaction_entry_id,
            ReactionEntryStructureParticipant.role,
            ReactionEntryStructureParticipant.participant_index,
            SpeciesEntry.public_ref.label("species_entry_ref"),
        )
        .join(SpeciesEntry, SpeciesEntry.id == ReactionEntryStructureParticipant.species_entry_id)
        .where(ReactionEntryStructureParticipant.reaction_entry_id.in_(ids))
    ):
        grouped[row.reaction_entry_id].append(row)
    return {
        entry_id: (refs[entry_id], participant_sides(rows, key=lambda p: p.species_entry_ref))
        for entry_id, rows in grouped.items()
    }


def kinetics_reads(session: Session, rows: list[Any]) -> list[KineticsRead]:
    """The entity read schema of each kinetics row, with its rate orientation."""
    orientations = rate_orientations(session, rows)
    for row in rows:
        row.rate_orientation = orientations[row.id]
    return [KineticsRead.model_validate(row) for row in rows]


def rate_orientations(session: Session, rows: Iterable[Any]) -> dict[int, RateOrientation]:
    """``kinetics id -> rate_orientation`` for rows carrying ``id``, ``reaction_entry_id`` and ``direction``."""
    rows = list(rows)
    by_entry = entry_ref_sides(session, {row.reaction_entry_id for row in rows})
    return {
        row.id: rate_orientation(
            by_entry[row.reaction_entry_id][1], row.direction, reaction_entry_ref=by_entry[row.reaction_entry_id][0]
        )
        for row in rows
    }


__all__ = [
    "Sides",
    "effective_sides",
    "entry_readings",
    "entry_ref_sides",
    "entry_sides",
    "kinetics_reads",
    "named_entry_orientation",
    "orientation",
    "participant_sides",
    "rate_orientation",
    "rate_orientations",
    "relation",
    "same_species_orientation",
    "stoichiometries",
]
