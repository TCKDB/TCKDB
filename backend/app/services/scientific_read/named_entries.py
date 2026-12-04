"""The species entries a reaction query names by public ref, and the refusals for refs that contradict the query."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.error_contract import CodedValueError
from app.db.models.reaction import ReactionEntryStructureParticipant
from app.db.models.species import SpeciesEntry
from app.services.scientific_read.handles import NO_MATCH, reconcile_species_entry_pair

CODE_REF_CONTRADICTS_QUERY = "species_entry_ref_contradicts_query"


@dataclass(frozen=True)
class NamedEntries:
    """Species entries named as reactants and products: their ids, species ids and public refs, in the order named."""

    reactants: tuple[int, ...] = ()
    products: tuple[int, ...] = ()
    reactant_species: tuple[int, ...] = ()
    product_species: tuple[int, ...] = ()
    reactant_refs: tuple[str, ...] = ()
    product_refs: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.reactants or self.products)


def resolve_named_entries(
    session: Session, reactant_refs: Iterable[str] | None, product_refs: Iterable[str] | None
) -> NamedEntries | None:
    """The entries the refs name; ``None`` when any ref names no species entry (the query then matches nothing)."""
    resolved: dict[str, list[tuple[int, int, str]]] = {"reactant": [], "product": []}
    for side, refs in (("reactant", reactant_refs), ("product", product_refs)):
        for ref in refs or []:
            entry_id = reconcile_species_entry_pair(session, id_value=None, ref_value=ref)
            if entry_id is NO_MATCH or entry_id is None:
                return None
            species_id = session.scalar(select(SpeciesEntry.species_id).where(SpeciesEntry.id == entry_id))
            if species_id is None:
                return None
            resolved[side].append((entry_id, species_id, ref))  # type: ignore[arg-type]
    r, p = resolved["reactant"], resolved["product"]
    return NamedEntries(
        reactants=tuple(e for e, _, _ in r),
        products=tuple(e for e, _, _ in p),
        reactant_species=tuple(s for _, s, _ in r),
        product_species=tuple(s for _, s, _ in p),
        reactant_refs=tuple(ref for _, _, ref in r),
        product_refs=tuple(ref for _, _, ref in p),
    )


def _refuse(side: str, ref: str, reason: str, message: str) -> CodedValueError:
    return CodedValueError(
        CODE_REF_CONTRADICTS_QUERY,
        message,
        context={"side": side, "species_entry_ref": ref, "reason": reason},
    )


def _side_slots(
    species: Sequence[int], refs: Sequence[str], slots: Sequence[Collection[int]], side: str
) -> list[Collection[int]]:
    """The side's species slots: the named species when the query gives the side no SMILES, else the SMILES' own.

    :raises CodedValueError: ``species_entry_ref_contradicts_query``: a ref's species is not among the SMILES of its side,
        or the refs name more entries than the side's SMILES hold.
    """
    if not slots:
        return [frozenset({s}) for s in species]
    remaining = list(slots)
    for species_id, ref in zip(species, refs, strict=True):
        for i, slot in enumerate(remaining):
            if species_id in slot:
                del remaining[i]
                break
        else:
            if any(species_id in slot for slot in slots):
                raise _refuse(
                    side,
                    ref,
                    "more_refs_than_the_side_holds",
                    f"{side}_entry_refs names more species entries of a species than the {side} SMILES the query "
                    f"gives hold. Give one {side} SMILES for each entry named, or name fewer entries.",
                )
            raise _refuse(
                side,
                ref,
                "species_not_among_the_side",
                f"{side}_entry_refs names a species entry whose species is not one of the {side} SMILES the query "
                f"gives. Name the species entries of the {side}s given, or drop the SMILES for that side.",
            )
    return list(slots)


def slots_with_named(
    named: NamedEntries,
    reactant_slots: Sequence[Collection[int]],
    product_slots: Sequence[Collection[int]],
) -> tuple[list[Collection[int]], list[Collection[int]]]:
    """Both sides' species slots with the named entries' species counted in once.

    A ref beside the SMILES of its own species on the same side adds nothing, so ``match=exact`` still compares the
    equation the query writes.

    :raises CodedValueError: ``species_entry_ref_contradicts_query``.
    """
    return (
        _side_slots(named.reactant_species, named.reactant_refs, reactant_slots, "reactant"),
        _side_slots(named.product_species, named.product_refs, product_slots, "product"),
    )


def refuse_refs_off_the_reaction(session: Session, named: NamedEntries, reaction_entry_ids: Collection[int]) -> None:
    """Refuse a named species entry that no reaction entry of ``reaction_entry_ids`` holds.

    :raises CodedValueError: ``species_entry_ref_contradicts_query``: a ref is not on the matched reaction's sides.
    """
    on_reaction = set(
        session.scalars(
            select(ReactionEntryStructureParticipant.species_entry_id).where(
                ReactionEntryStructureParticipant.reaction_entry_id.in_(list(reaction_entry_ids))
            )
        )
    )
    for side, entry_ids, refs in (
        ("reactant", named.reactants, named.reactant_refs),
        ("product", named.products, named.product_refs),
    ):
        for entry_id, ref in zip(entry_ids, refs, strict=True):
            if entry_id not in on_reaction:
                raise _refuse(
                    side,
                    ref,
                    "not_on_the_reaction",
                    f"{side}_entry_refs names a species entry that is on no side of the reaction the query matches.",
                )
