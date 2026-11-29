from __future__ import annotations

import hashlib
from datetime import datetime
from typing import TYPE_CHECKING, Any, Optional

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    FetchedValue,
    Float,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    and_,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, CreatedByMixin, PublicRefMixin, TimestampMixin
from app.db.models.common import (
    ConformerAssignmentScopeKind,
    ConformerSelectionKind,
    MoleculeKind,
    ReactionRole,
    ScientificOriginKind,
    SpeciesEntryReviewRole,
    SpeciesEntryStateKind,
    StationaryPointKind,
    StereoKind,
    StereoResolution,
)
from app.db.types import RDKitMol

if TYPE_CHECKING:
    from app.db.models.app_user import AppUser
    from app.db.models.calculation import Calculation
    from app.db.models.reaction import ReactionParticipant
    from app.db.models.statmech import Statmech
    from app.db.models.thermo import Thermo
    from app.db.models.transport import Transport


def identity_key_is(key: str):
    """``species.identity_inchi_fixedh = key``, stated so that ``uq_species_identity`` serves it."""
    digest = hashlib.md5(key.encode()).hexdigest()
    return and_(Species.identity_inchi_fixedh_md5 == digest, Species.identity_inchi_fixedh == key)


def _default_identity_key(context) -> str:
    from app.chemistry.identity_key import stored_identity_key

    values = context.get_current_parameters()
    kind = values["kind"]
    return stored_identity_key(getattr(kind, "value", kind), values["smiles"])


class Species(Base, TimestampMixin, PublicRefMixin):
    """Store graph-defined species identities without resolved stereo or 3D conformers."""

    __tablename__ = "species"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[MoleculeKind] = mapped_column(
        SAEnum(MoleculeKind, name="molecule_kind"),
        nullable=False,
    )
    #: The display drawing: one resonance form, stereo-blind and isotope-free. Not the key.
    smiles: Mapped[str] = mapped_column(Text, nullable=False)
    #: Standard InChIKey of the display drawing.
    inchi_key: Mapped[str] = mapped_column(CHAR(27), nullable=False)
    #: The identity key (:mod:`app.chemistry.identity_key`): FixedH InChI of the bond-free skeleton. With ``charge``
    #: and ``multiplicity`` it is what a species is. Writers state it; a row created without one gets the key of
    #: its ``smiles`` (its own label when that is not a structure).
    identity_inchi_fixedh: Mapped[str] = mapped_column(Text, nullable=False, default=_default_identity_key)
    #: ``md5`` of the key, for the unique index; kept by ``trg_species_identity_key_hash``.
    identity_inchi_fixedh_md5: Mapped[str] = mapped_column(CHAR(32), nullable=False, server_default=FetchedValue())
    charge: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    multiplicity: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    stereo_kind: Mapped[StereoKind] = mapped_column(
        SAEnum(StereoKind, name="stereo_kind"),
        nullable=False,
    )

    #: The species this row was merged into, or ``NULL`` for a live row.
    #: A species keyed on stereo marks (``C/C=C/C``, ``CC=CC``) and another keyed on
    #: the constitution are one species; the rows that lose are KEPT, with their
    #: public ref and their own curation history, and forward one hop to the survivor.
    #: Results (entries, reaction participants, third-body colliders) were moved to
    #: the survivor. Never set by the application; written by the
    #: merge procedure and refused to chain by ``trg_species_merge_marker``.
    merged_into_species_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("species.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
    )

    entries: Mapped[list["SpeciesEntry"]] = relationship(
        back_populates="species",
        cascade="save-update, merge",
        foreign_keys="SpeciesEntry.species_id",
    )

    reaction_participants: Mapped[list["ReactionParticipant"]] = relationship(
        back_populates="species",
    )

    __table_args__ = (
        # Identity = identity key + charge + multiplicity. The key keeps tautomers apart
        # (standard InChIKey merges some); multiplicity distinguishes spin states that
        # SMILES/InChI cannot encode (singlet vs triplet CH2, O2 states).
        # Unique over LIVE rows only: a merged-away row keeps its key and forwards to its survivor.
        # Unique on the key's hash: a large molecule's InChI exceeds a btree entry. A lookup states both the hash
        # and the key (:func:`identity_key_is`).
        Index(
            "uq_species_identity",
            "identity_inchi_fixedh_md5",
            "charge",
            "multiplicity",
            unique=True,
            postgresql_where=text("merged_into_species_id IS NULL"),
        ),
        # inchi_key stays for cross-notation / external-DB lookup but is
        # non-unique: one InChIKey may map to several species.
        Index("ix_species_inchi_key", "inchi_key"),
        Index("ix_species_merged_into_species_id", "merged_into_species_id"),
        CheckConstraint("multiplicity >= 1", name="multiplicity_ge_1"),
        CheckConstraint(
            "merged_into_species_id IS NULL OR merged_into_species_id <> id",
            name="not_merged_into_itself",
        ),
    )

    @property
    def as_reactant_in(self) -> list["ReactionParticipant"]:
        """Return reaction-participant rows where this species is a reactant."""
        return [
            rp for rp in self.reaction_participants if rp.role == ReactionRole.reactant
        ]

    @property
    def as_product_in(self) -> list["ReactionParticipant"]:
        """Return reaction-participant rows where this species is a product."""
        return [
            rp for rp in self.reaction_participants if rp.role == ReactionRole.product
        ]


class SpeciesEntry(Base, TimestampMixin, CreatedByMixin, PublicRefMixin):
    """Store one stereochemically, electronically, or isotopically resolved species form.

    The resolved identity tuple is unique, with nullable identity components
    deduped in PostgreSQL using `NULLS NOT DISTINCT`.

    * ``stereo_descriptor`` is the stereo key: one comma-separated token per potential
      stereo element, ordered by canonical atom rank. Tokens: ``R`` ``S`` (centre), ``r`` ``s``
      (pseudo-asymmetric centre), ``E`` ``Z`` (double bond, or an odd cumulene), ``e`` ``z`` (pseudo-asymmetric
      double bond), ``Ra`` ``Sa`` (the axis of an allene or any even cumulene; ``Ra`` is IUPAC ``M``, a negative
      torsion between the two CIP-higher substituents, and ``Sa`` is ``P``), ``-`` (not stereogenic in this
      configuration) and ``?`` (unknown, or not representable). An allene's token is read from geometry or from
      the chirality mark in the SMILES; an odd cumulene's from geometry only; ``NULL`` only for an achiral species.
    """

    __tablename__ = "species_entry"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    species_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("species.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )

    kind: Mapped[StationaryPointKind] = mapped_column(
        SAEnum(StationaryPointKind, name="stationary_point_kind"),
        nullable=False,
        default=StationaryPointKind.minimum,
        server_default=StationaryPointKind.minimum.value,
    )

    mol: Mapped[Optional[str]] = mapped_column(RDKitMol(), nullable=True)
    unmapped_smiles: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    #: Derived display text for the configuration: the descriptor,
    #: or ``NULL`` when the entry has no stereo element or none is resolved.
    #: Not part of identity and never accepted as a key.
    stereo_label: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    #: Canonical stereo descriptor -- the entry's stereo key: one
    #: token per potential stereo element (``R S r s E Z e z Ra Sa - ?``; see
    #: :mod:`app.chemistry.stereo` for the vocabulary), ordered by
    #: canonical atom rank of the stereo-stripped constitution.
    #: ``NULL`` only when the species is achiral (no stereo element). Partial and
    #: unknown configurations are their own entries (``E,?`` is not ``E,E``).
    stereo_descriptor: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    #: Derived: ``resolved`` / ``partial`` / ``unresolved`` from the descriptor's
    #: ``?`` tokens; ``NULL`` iff ``stereo_descriptor`` is.
    stereo_resolution: Mapped[Optional[StereoResolution]] = mapped_column(
        SAEnum(StereoResolution, name="stereo_resolution"),
        nullable=True,
    )

    #: Derived search/display text: canonical isomeric SMILES (isotopes
    #: stripped) of a fully resolved configuration, where one can be written. A
    #: sigma-vinyl radical's E/Z cannot be, so this is NULL there. Not the key.
    stereo_smiles: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    #: Canonical stereo-free SMILES of the drawing ``stereo_descriptor`` is written against; ``NULL`` when that is the
    #: species' stored form or there is no descriptor. Part of the key: one descriptor can name different bonds on
    #: different drawings.
    stereo_frame_smiles: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    #: The entry this row was merged into, or ``NULL`` for a live row.
    #: Two entries that name one configuration of one species are one entry. The
    #: row that loses is KEPT -- public ref, reviews, machine reviews, release
    #: selections, supersession edges stay on it -- and forwards one hop to the
    #: survivor, which holds the results (thermo, statmech, calculations, ...).
    merged_into_species_entry_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("species_entry.id", deferrable=True, initially="IMMEDIATE"),
        nullable=True,
    )

    electronic_state_kind: Mapped[SpeciesEntryStateKind] = mapped_column(
        SAEnum(SpeciesEntryStateKind, name="species_entry_state_kind"),
        nullable=False,
        default=SpeciesEntryStateKind.ground,
        server_default=SpeciesEntryStateKind.ground.value,
    )
    electronic_state_label: Mapped[Optional[str]] = mapped_column(
        String(8),
        nullable=True,
    )
    term_symbol_raw: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
    )
    term_symbol: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    #: Canonical, atom-resolved isotope key — the canonical SMILES of the
    #: isotope-labelled identity molecule (e.g. ``[2H]C([2H])([2H])O``).
    #: ``NULL`` means every atom is at its most abundant natural isotope,
    #: which is the stable all-standard key: it does not depend on RDKit
    #: canonicalization, so pre-existing entries keep their identity exactly.
    #: Derived server-side by
    #: :func:`app.chemistry.species.canonical_isotope_key`; never accepted
    #: from an uploader.
    isotope_key: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    #: DEPRECATED free-text isotopologue annotation. It is not part
    #: of identity (it would let a producer mint two species identities that
    #: differed only by an arbitrary string with no atom-resolved isotope
    #: content anywhere in the schema), is not accepted on any
    #: upload/Create/Update schema, and is never written by the application.
    #: The column is retained (rather than dropped) so that a deployment that
    #: already stored annotations here does not lose them; ``isotope_key``
    #: supersedes it.
    isotopologue_label: Mapped[Optional[str]] = mapped_column(
        String(64),
        nullable=True,
    )

    species: Mapped["Species"] = relationship(back_populates="entries")

    conformer_groups: Mapped[list["ConformerGroup"]] = relationship(
        back_populates="species_entry",
        cascade="save-update, merge",
    )

    calculations: Mapped[list["Calculation"]] = relationship(
        back_populates="species_entry",
        foreign_keys="Calculation.species_entry_id",
    )

    thermo_records: Mapped[list["Thermo"]] = relationship(
        back_populates="species_entry",
        cascade="save-update, merge",
        foreign_keys="Thermo.species_entry_id",
    )

    statmech_records: Mapped[list["Statmech"]] = relationship(
        back_populates="species_entry",
        cascade="save-update, merge",
        foreign_keys="Statmech.species_entry_id",
    )
    transport_records: Mapped[list["Transport"]] = relationship(
        back_populates="species_entry",
        cascade="save-update, merge",
        foreign_keys="Transport.species_entry_id",
    )

    reviews: Mapped[list["SpeciesEntryReview"]] = relationship(
        back_populates="species_entry",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        Index("ix_species_entry_species_id", "species_id"),
        Index("ix_species_entry_stereo_smiles", "stereo_smiles"),
        CheckConstraint(
            "stereo_descriptor IS NULL OR stereo_descriptor ~ '^(Ra|Sa|[RSrsEZez?-])(,(Ra|Sa|[RSrsEZez?-]))*$'",
            name="stereo_descriptor_vocabulary",
        ),
        CheckConstraint(
            "(stereo_descriptor IS NULL) = (stereo_resolution IS NULL)",
            name="stereo_resolution_iff_descriptor",
        ),
        # Unique over LIVE entries; a merged-away entry keeps its key and forwards.
        Index(
            "uq_species_entry_species_id",
            "species_id",
            "stereo_descriptor",
            "stereo_frame_smiles",
            "electronic_state_kind",
            "electronic_state_label",
            "term_symbol",
            "isotope_key",
            unique=True,
            postgresql_nulls_not_distinct=True,
            postgresql_where=text("merged_into_species_entry_id IS NULL"),
        ),
        Index("ix_species_entry_merged_into_species_entry_id", "merged_into_species_entry_id"),
        CheckConstraint(
            "merged_into_species_entry_id IS NULL OR merged_into_species_entry_id <> id",
            name="not_merged_into_itself",
        ),
    )


class ConformerGroup(Base, TimestampMixin, CreatedByMixin, PublicRefMixin):
    """Store one deduplicated conformational-basin identity for a species entry.

    A basin is a connected component of the entry's *defining* observations (converged optimisations): two are
    linked when the matcher says they share a basin, and the group is everything the links reach. Identity is
    geometric only. ``representative_*`` is derived, never identity: the most central defining member (the
    medoid), kept so reads can show a basin's own torsions. It is not what an upload is matched against.

    A group a merge emptied keeps its row (a cited ``cg_`` ref must resolve) with no representative and
    ``merged_into_conformer_group_id`` naming the group that took its members.
    """

    __tablename__ = "conformer_group"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    species_entry_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("species_entry.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )

    label: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    representative_fingerprint_json: Mapped[Optional[dict]] = mapped_column(
        JSONB, nullable=True
    )
    representative_coords_json: Mapped[Optional[list]] = mapped_column(
        JSONB, nullable=True
    )
    #: The observation the two ``representative_*`` columns were taken from: the defining member that minimises
    #: the summed best-mapping torsion distance to the other defining members (ties: lowest id). For a group with
    #: no defining member (a provisional basin of partly optimised structures) it is the first member filed.
    representative_observation_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey(
            "conformer_observation.id",
            deferrable=True,
            initially="IMMEDIATE",
            name="fk_conformer_group_representative_observation_id",
            # conformer_group <-> conformer_observation reference each other; the FK from the group is added after
            # both tables exist, so metadata can be sorted and created.
            use_alter=True,
        ),
        nullable=True,
    )
    #: Set on a group emptied by a merge: the group that took its members.
    merged_into_conformer_group_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey(
            "conformer_group.id",
            deferrable=True,
            initially="IMMEDIATE",
            name="fk_conformer_group_merged_into_conformer_group_id",
        ),
        nullable=True,
    )
    #: Whether every pair of defining members matches (a clique). ``False`` is a *wide basin*: a chain of
    #: structures each linked to the next, whose ends are further apart than the tolerance. It is reported, never
    #: split. ``NULL`` when the group has no defining member.
    basin_is_clique: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    #: The largest per-rotor torsion difference between any two defining members under the best mapping, in degrees.
    basin_span_deg: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    #: Per defining member (observation id as a string), the summed best-mapping distance to the other defining
    #: members: what the medoid minimises. Derived and kept so that a new member updates the representative and the
    #: shape in O(k) comparisons rather than O(k^2). Valid only while its keys are exactly the group's defining
    #: members; a reader that finds them different rebuilds it.
    basin_distance_sums_json: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)

    species_entry: Mapped["SpeciesEntry"] = relationship(
        back_populates="conformer_groups"
    )

    merged_into: Mapped[Optional["ConformerGroup"]] = relationship(
        foreign_keys=[merged_into_conformer_group_id], remote_side="ConformerGroup.id"
    )

    observations: Mapped[list["ConformerObservation"]] = relationship(
        back_populates="conformer_group",
        cascade="save-update, merge",
        foreign_keys="ConformerObservation.conformer_group_id",
    )

    selections: Mapped[list["ConformerSelection"]] = relationship(
        back_populates="conformer_group",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        Index("ix_conformer_group_species_entry_id", "species_entry_id"),
        # the wide-basin listing: a handful of rows among all groups
        Index(
            "ix_conformer_group_wide_basin",
            "id",
            postgresql_where="basin_is_clique IS FALSE",
        ),
        UniqueConstraint(
            "species_entry_id",
            "label",
            name="uq_conformer_group_species_entry_id",
        ),
    )


class ConformerObservation(Base, TimestampMixin, CreatedByMixin, PublicRefMixin):
    """Store one provenance-bearing conformer observation assigned to a basin."""

    __tablename__ = "conformer_observation"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    conformer_group_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("conformer_group.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )

    assignment_scheme_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey(
            "conformer_assignment_scheme.id",
            deferrable=True,
            initially="IMMEDIATE",
            name="fk_conformer_observation_assignment_scheme_id",
        ),
        nullable=True,
    )

    scientific_origin: Mapped[ScientificOriginKind] = mapped_column(
        SAEnum(ScientificOriginKind, name="scientific_origin_kind"),
        nullable=False,
        default=ScientificOriginKind.computed,
        server_default=ScientificOriginKind.computed.value,
    )

    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    torsion_fingerprint_json: Mapped[Optional[dict]] = mapped_column(
        JSONB, nullable=True
    )
    #: The structure in the species' canonical atom order (the coordinates basin matching compares), so an upload
    #: does not have to re-read ``geometry_atom`` and re-map every member. Derived from the geometry; not the
    #: stored fingerprint's ``raw_torsions_deg``, which is a display value.
    mapped_coords_json: Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)

    conformer_group: Mapped["ConformerGroup"] = relationship(
        back_populates="observations", foreign_keys=[conformer_group_id]
    )
    calculations: Mapped[list["Calculation"]] = relationship(
        back_populates="conformer_observation",
        foreign_keys="Calculation.conformer_observation_id",
    )
    assignment_scheme: Mapped[Optional["ConformerAssignmentScheme"]] = relationship(
        back_populates="observations"
    )

    __table_args__ = (
        Index("ix_conformer_observation_conformer_group_id", "conformer_group_id"),
    )


class ConformerGroupMergePending(Base, TimestampMixin):
    """Work a live upload decided on but could not carry out, in two kinds.

    **A merge owed** (``kept_conformer_group_id`` set): two conformer groups the upload linked, whose younger one
    cannot be emptied by this role.

    **A re-file owed** (``kept_conformer_group_id`` NULL): a structure that defines no basin and now belongs in a basin
    other than the group it sits in, which this role may not move (it was approved, or a thermo/statmech record cites
    it as evidence). There is no target group yet, and none is created until the owner role completes the re-file.

    The merge, in detail:

    An upload that links two groups (a structure within tolerance of a defining member of each) merges the younger
    into the older. When approved records point at the younger group -- an approved observation, thermo target,
    statmech declaration or member -- only a declared repair may move them, and the API role cannot declare one. The
    new observation is filed under the older group and this row records the merge still owed. The owner-role
    reassignment (``reassign_conformer_groups`` over the entries listed here) completes it through
    ``accepted_science_repair`` and stamps ``completed_at``. Rows are never deleted.
    """

    __tablename__ = "conformer_group_merge_pending"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    species_entry_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("species_entry.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )
    #: The older group, which keeps its row. ``NULL`` for the other kind of owed work: an observation that must be
    #: re-filed into a basin that has no group yet (``absorbed_conformer_group_id`` is then the group it sits in now,
    #: and the owner-role reassignment creates the target row when it completes the re-file).
    kept_conformer_group_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey(
            "conformer_group.id",
            deferrable=True,
            initially="IMMEDIATE",
            name="fk_conformer_group_merge_pending_kept_group",
        ),
        nullable=True,
    )
    #: The younger group, to be emptied (and kept, with ``merged_into_conformer_group_id`` set).
    absorbed_conformer_group_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "conformer_group.id",
            deferrable=True,
            initially="IMMEDIATE",
            name="fk_conformer_group_merge_pending_absorbed_group",
        ),
        nullable=False,
    )
    #: The upload whose structure linked the two groups.
    conformer_observation_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey(
            "conformer_observation.id",
            deferrable=True,
            initially="IMMEDIATE",
            name="fk_conformer_group_merge_pending_observation",
        ),
        nullable=False,
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=False), nullable=True)
    completed_by_revision: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "kept_conformer_group_id IS NULL OR kept_conformer_group_id <> absorbed_conformer_group_id",
            name="kept_differs_from_absorbed",
        ),
        UniqueConstraint(
            "kept_conformer_group_id",
            "absorbed_conformer_group_id",
            "conformer_observation_id",
            name="uq_conformer_group_merge_pending_merge",
        ),
        # One OPEN re-file per observation, however many uploads follow; a later upload updates it.
        Index(
            "uq_conformer_group_merge_pending_open_refile",
            "conformer_observation_id",
            unique=True,
            postgresql_where="kept_conformer_group_id IS NULL AND completed_at IS NULL",
        ),
        Index(
            "ix_conformer_group_merge_pending_open",
            "species_entry_id",
            postgresql_where="completed_at IS NULL",
        ),
    )


class ConformerSelection(Base, TimestampMixin, CreatedByMixin):
    """Store explicit workflow, curation, or UI selections for conformer groups.

    `NULL` assignment-scheme references are treated as identical for dedupe.
    """

    __tablename__ = "conformer_selection"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    conformer_group_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("conformer_group.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )

    assignment_scheme_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey(
            "conformer_assignment_scheme.id",
            deferrable=True,
            initially="IMMEDIATE",
            name="fk_conformer_selection_assignment_scheme_id",
        ),
        nullable=True,
    )

    selection_kind: Mapped[ConformerSelectionKind] = mapped_column(
        SAEnum(ConformerSelectionKind, name="conformer_selection_kind"),
        nullable=False,
    )

    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    conformer_group: Mapped["ConformerGroup"] = relationship(
        back_populates="selections"
    )
    assignment_scheme: Mapped[Optional["ConformerAssignmentScheme"]] = relationship(
        back_populates="selections"
    )

    __table_args__ = (
        UniqueConstraint(
            "conformer_group_id",
            "assignment_scheme_id",
            "selection_kind",
            name="uq_conformer_selection_conformer_group_id",
            postgresql_nulls_not_distinct=True,
        ),
    )


class ConformerAssignmentScheme(Base, TimestampMixin, CreatedByMixin, PublicRefMixin):
    """Store versioned metadata about conformer-assignment or selection logic.

    This table is optional in the simplified design. It is useful when the
    application wants to preserve provenance for how conformers were assigned or
    how selections such as lowest-energy/display-default were determined.
    """

    __tablename__ = "conformer_assignment_scheme"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    name: Mapped[str] = mapped_column(String(128), nullable=False)
    # TCKDB owns the scheme: its version is an integer, never text.
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    scope: Mapped[ConformerAssignmentScopeKind] = mapped_column(
        SAEnum(ConformerAssignmentScopeKind, name="conformer_assignment_scope_kind"),
        nullable=False,
        default=ConformerAssignmentScopeKind.canonical,
        server_default=ConformerAssignmentScopeKind.canonical.value,
    )

    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    parameters_json: Mapped[Optional[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=True,
    )
    code_commit: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    is_default: Mapped[bool] = mapped_column(
        nullable=False,
        default=False,
        server_default="false",
    )

    selections: Mapped[list["ConformerSelection"]] = relationship(
        back_populates="assignment_scheme",
        cascade="all, delete-orphan",
    )
    observations: Mapped[list["ConformerObservation"]] = relationship(
        back_populates="assignment_scheme"
    )

    __table_args__ = (
        UniqueConstraint(
            "name",
            "version",
            name="uq_conformer_assignment_scheme_name",
        ),
        CheckConstraint("version >= 1", name="version_positive"),
    )


class SpeciesEntryReview(Base, TimestampMixin):
    """Store explicit human review or curation events for species entries."""

    __tablename__ = "species_entry_review"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    species_entry_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("species_entry.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )

    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("app_user.id", deferrable=True, initially="IMMEDIATE"),
        nullable=False,
    )

    role: Mapped[SpeciesEntryReviewRole] = mapped_column(
        SAEnum(SpeciesEntryReviewRole, name="species_entry_review_role"),
        nullable=False,
    )

    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    species_entry: Mapped["SpeciesEntry"] = relationship(back_populates="reviews")
    user: Mapped["AppUser"] = relationship()

    __table_args__ = (
        UniqueConstraint(
            "species_entry_id",
            "user_id",
            "role",
            name="uq_species_entry_review_species_entry_id",
        ),
    )
