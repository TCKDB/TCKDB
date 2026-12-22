"""The reaction families a reaction entry fits, derived by the server from its structures.

``family`` on a reaction entry is what the depositor declared; ``family_display`` states which family a row shows
(the declared one, or the derived ones when none was declared). This block is the server's own reading: every family
whose recipe turns the reactant structures into the product structures (``product_match``) or, where the entry states
an atom map, whose recipe applied at the mapped atoms gives exactly the bonds the other side has (``atom_map``). It is
advisory: it never changes the declared family, and a depositor who declared a family it does not list is told, not
refused.

A family is defined by RMG or by TCKDB (``origin``). A TCKDB family is listed only when no RMG family fits the
reaction; it does not say that RMG has no family, only that none of the RMG families checked was found to fit.

What it does not know
---------------------
* Templates are matched on the resonance forms of each species that the derivation lists, which are those RMG reacts
  as far as they have been compared. A family whose site is on a form that is not listed is not found, so a correctly
  declared family can read ``not_derived``.
* Only the families in ``checked_families`` are applied. A declared family outside that list reads ``not_checked``,
  which says nothing about whether it fits.
* A family whose check could not be completed (a count bound was reached, or a benzene ring could not be drawn so
  that the recipe applies) and found nothing is under ``inconclusive_families`` and is never read as a non-match.
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class ReactionFamilyOrigin(str, Enum):
    """Who defines a family: the RMG database, or TCKDB."""

    rmg = "rmg"
    tckdb = "tckdb"


class ReactionFamilyRoute(str, Enum):
    """How a family was found."""

    atom_map = "atom_map"
    product_match = "product_match"


class ReactionFamilyDirection(str, Enum):
    """Which way the reaction is written relative to the family: reactants to products, or products to reactants."""

    as_written = "as_written"
    reverse = "reverse"


class ReactionFamilyDerivationStatus(str, Enum):
    derived = "derived"
    structures_missing = "structures_missing"
    structures_unreadable = "structures_unreadable"


class DeclaredFamilyCheck(str, Enum):
    """How the depositor's declared family compares with the derived ones."""

    fits = "fits"
    not_derived = "not_derived"
    not_checked = "not_checked"
    inconclusive = "inconclusive"
    no_declared_family = "no_declared_family"
    declared_outside_vocabulary = "declared_outside_vocabulary"
    structures_unavailable = "structures_unavailable"


class AtomMapUse(str, Enum):
    used = "used"
    incomplete = "incomplete"
    geometry_unreadable = "geometry_unreadable"


class InconclusiveReason(str, Enum):
    enumeration_limit = "enumeration_limit"
    resonance_form_limit = "resonance_form_limit"
    benzene_bond_change = "benzene_bond_change"


class ReactionFamilySource(str, Enum):
    """Where the family a row shows comes from."""

    declared = "declared"
    derived = "derived"
    none = "none"


class ReactionFamilyAbsence(str, Enum):
    """Why a row shows no family, when it states none and the server derived none."""

    no_family_fits = "no_family_fits"
    structures_missing = "structures_missing"
    structures_unreadable = "structures_unreadable"
    not_derived_yet = "not_derived_yet"


class StoredCopyState(str, Enum):
    """Whether the stored derivation of an entry is usable."""

    current = "current"
    missing = "missing"
    stale = "stale"


class FamilyName(BaseModel):
    """A family identifier with the name TCKDB shows for it."""

    family: str
    display_name: str
    origin: ReactionFamilyOrigin | None = None


class ReactionFamilyDisplay(BaseModel):
    """What a row shows as its reaction family, and where it comes from.

    ``declared``: the depositor's family, with no mark; ``families`` is empty when the depositor typed a name outside
    the vocabulary (the text is in ``depositor_supplied``). ``derived``: the depositor stated none and the server
    derived these families from the structures; when several fit, all are listed, ordered by display name, and none is
    chosen. ``none``: nothing to show, and ``reason`` says why.

    ``stored_copy`` says whether the derivation kept for the entry is usable. ``missing`` and ``stale`` rows are
    derived again for the response where the read can, so the families are right and only the stored copy (the one the
    family filter searches) is behind.
    """

    source: ReactionFamilySource
    families: list[FamilyName] = Field(default_factory=list)
    reason: ReactionFamilyAbsence | None = None
    #: How many families the derivation applied; set with ``no_family_fits``.
    checked_family_count: int | None = None
    #: Families whose check could not be completed and found nothing: not ruled out. Set with ``no_family_fits``, and
    #: with a derived TCKDB family, where they are the RMG families among them.
    inconclusive_families: list[FamilyName] = Field(default_factory=list)
    stored_copy: StoredCopyState | None = None


class FamilyMatch(str, Enum):
    """How a row came to match a family filter."""

    declared = "declared"
    derived = "derived"


class FamilyFilterReport(BaseModel):
    """What a family filter searched.

    The filter matches an entry whose declared family is the requested one, or one that declares none and has a stored
    derived family that is. An entry that declares none and has no usable stored derivation cannot be considered; the
    counts say how many such entries the listing otherwise holds.
    """

    family: str
    display_name: str
    origin: ReactionFamilyOrigin | None = None
    matched_declared: int
    matched_derived: int
    not_considered_missing: int
    not_considered_stale: int


class ReactionFamilyDataSource(BaseModel):
    """The RMG family definitions the derivation read."""

    source: str
    release: str
    commit: str


class TckdbFamilyDataSource(BaseModel):
    """The family definitions TCKDB wrote that the derivation read."""

    source: str
    version: str
    #: One digest over the version and the definition files.
    digest: str


class DerivedReactionFamily(BaseModel):
    family: str
    display_name: str
    origin: ReactionFamilyOrigin | None = None
    route: ReactionFamilyRoute
    direction: ReactionFamilyDirection
    #: The transition-state entry whose atom map found this match; null for ``product_match``.
    transition_state_entry_ref: str | None = None
    #: An atom-mapped reaction SMILES of the matching assignment. The numbers are the derivation's own, not a stored
    #: map. Present on the entry read only. A free electron has no atoms and is left out, so for a family that consumes
    #: one the two sides differ by one charge; the entry's participants show the electron.
    evidence: str | None = None


class InconclusiveFamily(BaseModel):
    family: str
    display_name: str
    origin: ReactionFamilyOrigin | None = None
    reason: InconclusiveReason


class DerivedAtomMapUse(BaseModel):
    transition_state_entry_ref: str
    status: AtomMapUse


#: The sentence of each warning code, with the context keys it is written from. TCKDB's words only: the declared
#: family named in it is a vocabulary name, never depositor text.
REACTION_FAMILY_WARNING_MESSAGES: dict[str, str] = {
    "reaction_family_declared_not_derived": (
        "The declared family {declared_family} is not among the families derived from the stored structures of this "
        "reaction. The derivation searches the resonance forms of each species within its bounds, so a family it could "
        "not complete, or one that needs a form it does not list, is not shown as fitting."
    ),
}


class ReactionFamilyWarning(BaseModel):
    """A finding in TCKDB's words, built from ``code`` and ``context``."""

    code: str
    message: str
    context: dict[str, Any] = Field(default_factory=dict)

    @classmethod
    def of(cls, code: str, **context: Any) -> ReactionFamilyWarning:
        """The warning for ``code``, its message written from the code's sentence and ``context``."""
        return cls(code=code, message=REACTION_FAMILY_WARNING_MESSAGES[code].format(**context), context=context)


class ReactionFamilyDerivation(BaseModel):
    status: ReactionFamilyDerivationStatus
    #: Why the structures could not be used, as a short token; null when ``status`` is ``derived``.
    reason: str | None = None
    family_data: ReactionFamilyDataSource
    tckdb_family_data: TckdbFamilyDataSource | None = None
    method_version: str
    matches: list[DerivedReactionFamily] = Field(default_factory=list)
    #: The families the derivation applied. Every family of the vocabulary not listed here was not checked.
    checked_families: list[str] = Field(default_factory=list)
    inconclusive_families: list[InconclusiveFamily] = Field(default_factory=list)
    atom_maps: list[DerivedAtomMapUse] = Field(default_factory=list)
    declared_family_check: DeclaredFamilyCheck
    warnings: list[ReactionFamilyWarning] = Field(default_factory=list)
