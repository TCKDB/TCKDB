"""Depositor-typed text on a scientific read, kept apart from TCKDB's own vocabulary."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ReactionEntryDepositorSupplied(BaseModel):
    """What the depositor of a reaction entry typed where TCKDB has no word of its own.

    Depositor text: show it as theirs, never as a TCKDB family, and do not filter on it.
    """

    reaction_family: str = Field(description="The family name the depositor gave, outside TCKDB's seeded families.")
    reaction_family_source_note: str | None = Field(
        default=None, description="The depositor's note on where that family name comes from."
    )


def reaction_entry_depositor_supplied(raw: str | None, note: str | None) -> ReactionEntryDepositorSupplied | None:
    """The depositor block of an entry, or ``None`` when the entry states no family outside the seeded ones."""
    if raw is None:
        return None
    return ReactionEntryDepositorSupplied(reaction_family=raw, reaction_family_source_note=note)
