"""The reaction families the server derived for a reaction entry, kept so a filter can search them.

A reaction entry states the family the depositor declared, if any. The server also derives the families its stored
structures (and any stored atom map) fit; see :mod:`app.chemistry.reaction_families`. These two tables keep that
derivation.

This is recomputable derived data, neither a result nor a curation record: it is replaced, never appended to, when the
entry is derived again. A row says what the method named by ``method_version`` found in the family definitions named by
``family_data_commit`` (RMG's) and ``tckdb_family_data_digest`` (TCKDB's own), from the inputs ``inputs_digest``
summarises. A reader that finds any of these different from the current one treats the stored copy as stale and does not trust it.

Two tables, because one entry's matches depend on which atom maps a reader may see:

* ``reaction_entry_family_derivation`` is the header, one row per entry: the status, what was checked and what could
  not be decided, and the version it was computed under.
* ``reaction_entry_derived_family`` is one row per match. A match found from an atom map names the transition-state
  entry whose map found it, so a read can leave out the matches of an entry its review floor hides.

Neither table is covered by the accepted-science immutability triggers: recomputing under an approved entry must work.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Text,
    func,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models.common import DerivedFamilyDirection, DerivedFamilyRoute, ReactionFamilyDerivationState


class ReactionEntryFamilyDerivation(Base):
    """The derivation of one reaction entry: its status and the version it was computed under."""

    __tablename__ = "reaction_entry_family_derivation"

    reaction_entry_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "reaction_entry.id",
            name="fk_reaction_entry_family_derivation_entry",
            ondelete="CASCADE",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        primary_key=True,
    )
    status: Mapped[ReactionFamilyDerivationState] = mapped_column(
        SAEnum(ReactionFamilyDerivationState, name="reaction_family_derivation_state"), nullable=False
    )
    #: Why the structures could not be used, as a short token; null when ``status`` is ``derived``.
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    method_version: Mapped[str] = mapped_column(Text, nullable=False)
    family_data_release: Mapped[str] = mapped_column(Text, nullable=False)
    family_data_commit: Mapped[str] = mapped_column(Text, nullable=False)
    #: One digest over the version and files of the family definitions TCKDB wrote. Null on a row computed before
    #: they existed, which therefore reads as stale.
    tckdb_family_data_digest: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    #: SHA-256 of the inputs the derivation read: each participant's structure and every stored atom map of the entry,
    #: whether or not a reader may see it. A change in any of them makes the stored copy stale.
    inputs_digest: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    #: The families the derivation applied.
    checked_families: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    #: Families whose check could not be completed and found nothing: no verdict, never a non-match.
    inconclusive_families: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False, server_default="{}")
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "(status = 'derived') = (reason IS NULL)",
            name="reason_iff_not_derived",
        ),
    )


class ReactionEntryDerivedFamily(Base):
    """One family a reaction entry fits, by one route."""

    __tablename__ = "reaction_entry_derived_family"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    reaction_entry_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "reaction_entry.id",
            name="fk_reaction_entry_derived_family_entry",
            ondelete="CASCADE",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        nullable=False,
    )
    reaction_family_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "reaction_family.id",
            name="fk_reaction_entry_derived_family_family",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        nullable=False,
    )
    route: Mapped[DerivedFamilyRoute] = mapped_column(
        SAEnum(DerivedFamilyRoute, name="derived_family_route"), nullable=False
    )
    direction: Mapped[DerivedFamilyDirection] = mapped_column(
        SAEnum(DerivedFamilyDirection, name="derived_family_direction"), nullable=False
    )
    #: The transition-state entry whose atom map found the match; null for ``product_match``.
    transition_state_entry_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey(
            "transition_state_entry.id",
            name="fk_reaction_entry_derived_family_ts_entry",
            ondelete="CASCADE",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        nullable=True,
    )

    __table_args__ = (
        CheckConstraint(
            "(route = 'atom_map') = (transition_state_entry_id IS NOT NULL)",
            name="ts_entry_iff_atom_map",
        ),
        Index(
            "uq_reaction_entry_derived_family_product_match",
            "reaction_entry_id",
            "reaction_family_id",
            "direction",
            unique=True,
            postgresql_where="route = 'product_match'",
        ),
        Index(
            "uq_reaction_entry_derived_family_atom_map",
            "reaction_entry_id",
            "reaction_family_id",
            "direction",
            "transition_state_entry_id",
            unique=True,
            postgresql_where="route = 'atom_map'",
        ),
        Index("ix_reaction_entry_derived_family_family", "reaction_family_id", "reaction_entry_id"),
        Index("ix_reaction_entry_derived_family_ts_entry", "transition_state_entry_id"),
    )
