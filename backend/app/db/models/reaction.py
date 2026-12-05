from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, CreatedByMixin, PublicRefMixin, TimestampMixin
from app.db.models.common import ReactionRole

if TYPE_CHECKING:
    from app.db.models.kinetics import Kinetics
    from app.db.models.reaction_atom_map import ReactionAtomMap
    from app.db.models.species import Species, SpeciesEntry
    from app.db.models.transition_state import TransitionState


class ReactionFamily(Base, TimestampMixin):
    __tablename__ = "reaction_family"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(Text, unique=True, nullable=False)

    entries: Mapped[list["ReactionEntry"]] = relationship(
        back_populates="reaction_family"
    )


class ChemReaction(Base, TimestampMixin, PublicRefMixin):
    __tablename__ = "chem_reaction"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    stoichiometry_hash: Mapped[Optional[str]] = mapped_column(CHAR(64), nullable=True)
    #: The reaction this row was merged into, or ``NULL`` for a live row.
    #: Two reactions whose participants became one species are one reaction. The
    #: row that loses is kept, with its public ref and curation history, and
    #: forwards one hop to the survivor, whose entries it handed over.
    merged_into_chem_reaction_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("chem_reaction.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
    )

    participants: Mapped[list["ReactionParticipant"]] = relationship(
        back_populates="reaction",
        cascade="all, delete-orphan",
    )
    entries: Mapped[list["ReactionEntry"]] = relationship(
        back_populates="reaction",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        # Unique over LIVE reactions; a merged-away reaction keeps its hash.
        Index(
            "uq_chem_reaction_stoichiometry_hash",
            "stoichiometry_hash",
            unique=True,
            postgresql_where=text("merged_into_chem_reaction_id IS NULL"),
        ),
        Index("ix_chem_reaction_merged_into_chem_reaction_id", "merged_into_chem_reaction_id"),
        CheckConstraint(
            "merged_into_chem_reaction_id IS NULL OR merged_into_chem_reaction_id <> id",
            name="not_merged_into_itself",
        ),
    )


class ReactionParticipant(Base):
    """Compressed stoichiometric summary for a reaction graph identity.

    A reaction is the unordered pair of its two sides. ``side`` (1 or 2) only
    says which species stand together: it is the order of the first deposit and
    names neither reactants nor products. The orientation a depositor wrote is
    on ``reaction_entry_structure_participant``. Repeated species on one side
    are represented with ``stoichiometry``.
    """

    __tablename__ = "reaction_participant"

    reaction_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("chem_reaction.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    species_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("species.id", deferrable=True, initially="IMMEDIATE"),
        primary_key=True,
    )
    side: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    stoichiometry: Mapped[int] = mapped_column(SmallInteger, nullable=False)

    reaction: Mapped["ChemReaction"] = relationship(back_populates="participants")
    species: Mapped["Species"] = relationship(back_populates="reaction_participants")

    __table_args__ = (
        CheckConstraint("stoichiometry >= 1", name="stoichiometry_ge_1"),
        CheckConstraint("side IN (1, 2)", name="side_1_or_2"),
    )


class ReactionEntry(Base, TimestampMixin, CreatedByMixin, PublicRefMixin):
    __tablename__ = "reaction_entry"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    reaction_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("chem_reaction.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )
    #: The family of the reaction as this entry writes it. A family names a direction (an addition and its mirror
    #: scission are one reaction), so it is stated here and not on the reaction.
    reaction_family_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("reaction_family.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
        index=True,
    )
    reaction_family_raw: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reaction_family_source_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    reaction: Mapped["ChemReaction"] = relationship(back_populates="entries")
    reaction_family: Mapped[Optional["ReactionFamily"]] = relationship(back_populates="entries")
    structure_participants: Mapped[list["ReactionEntryStructureParticipant"]] = (
        relationship(
            back_populates="reaction_entry",
            cascade="all, delete-orphan",
            order_by="ReactionEntryStructureParticipant.participant_index",
        )
    )
    transition_states: Mapped[list["TransitionState"]] = relationship(
        back_populates="reaction_entry",
        cascade="all, delete-orphan",
    )
    kinetics_records: Mapped[list["Kinetics"]] = relationship(
        back_populates="reaction_entry",
        cascade="all, delete-orphan",
        foreign_keys="Kinetics.reaction_entry_id",
    )
    #: Atom correspondences across this micro reaction, one per
    #: transition-state candidate. Empty is the ordinary state for
    #: a reaction deposited without an atom map, and for every barrierless
    #: channel.
    atom_maps: Mapped[list["ReactionAtomMap"]] = relationship(
        back_populates="reaction_entry",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        CheckConstraint(
            "reaction_family_raw IS NULL OR reaction_family_source_note IS NOT NULL",
            name="reaction_family_raw_requires_source_note",
        ),
    )


class ReactionEntryStructureParticipant(Base, TimestampMixin, CreatedByMixin):
    __tablename__ = "reaction_entry_structure_participant"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    reaction_entry_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "reaction_entry.id",
            deferrable=True,
            initially="IMMEDIATE",
            name="fk_reaction_entry_structure_participant_reaction_entry_id",
        ),
        nullable=False,
    )
    species_entry_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "species_entry.id",
            deferrable=True,
            initially="IMMEDIATE",
            name="fk_reaction_entry_structure_participant_species_entry_id",
        ),
        nullable=False,
        index=True,
    )
    role: Mapped[ReactionRole] = mapped_column(
        SAEnum(ReactionRole, name="reaction_role"),
        nullable=False,
    )
    participant_index: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    reaction_entry: Mapped["ReactionEntry"] = relationship(
        back_populates="structure_participants"
    )
    species_entry: Mapped["SpeciesEntry"] = relationship()

    __table_args__ = (
        CheckConstraint(
            "participant_index >= 1",
            name="participant_index_ge_1",
        ),
        UniqueConstraint(
            "reaction_entry_id",
            "role",
            "participant_index",
            name="uq_reaction_entry_structure_participant_reaction_entry_id",
        ),
        # Redundant on its own terms — ``id`` is already the primary key. It
        # exists to be the target of ``reaction_atom_map_pair``'s
        # ``(structure_participant_id, side)`` foreign key, which keeps a
        # mapped atom's declared leg in step with the role of the participant
        # it belongs to.
        UniqueConstraint(
            "id",
            "role",
            name="uq_reaction_entry_structure_participant_id",
        ),
    )
