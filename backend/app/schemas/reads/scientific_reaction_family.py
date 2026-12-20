"""The reaction families a reaction entry fits, derived by the server from its structures.

``family`` on a reaction entry is what the depositor declared. This block is the server's own reading: every family
whose recipe turns the reactant structures into the product structures (``product_match``) or, where the entry states
an atom map, whose recipe applied at the mapped atoms gives exactly the bonds the other side has (``atom_map``). It is
advisory: it never changes the declared family, and a depositor who declared a family it does not list is told, not
refused.

What it does not know
---------------------
* Only the stored drawing of each species is searched. A family whose site exists only in another resonance form of a
  reactant is not found, so a correctly declared family can read ``not_derived``.
* Only the families in ``checked_families`` are applied. A declared family outside that list reads ``not_checked``,
  which says nothing about whether it fits.
* A family whose search was cut short by a count bound and found nothing is under ``inconclusive_families`` and is
  never read as a non-match.
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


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
    benzene_bond_change = "benzene_bond_change"


class ReactionFamilyDataSource(BaseModel):
    """The family definitions the derivation read."""

    source: str
    release: str
    commit: str


class DerivedReactionFamily(BaseModel):
    family: str
    route: ReactionFamilyRoute
    direction: ReactionFamilyDirection
    #: The transition-state entry whose atom map found this match; null for ``product_match``.
    transition_state_entry_ref: str | None = None
    #: An atom-mapped reaction SMILES of the matching assignment. The numbers are the derivation's own, not a stored
    #: map. Present on the entry read only.
    evidence: str | None = None


class InconclusiveFamily(BaseModel):
    family: str
    reason: InconclusiveReason


class DerivedAtomMapUse(BaseModel):
    transition_state_entry_ref: str
    status: AtomMapUse


#: The sentence of each warning code, with the context keys it is written from. TCKDB's words only: the declared
#: family named in it is a vocabulary name, never depositor text.
REACTION_FAMILY_WARNING_MESSAGES: dict[str, str] = {
    "reaction_family_declared_not_derived": (
        "The declared family {declared_family} is not among the families derived from the stored structures of this "
        "reaction. The derivation searches one stored drawing of each species, so a family that applies only through "
        "another resonance form of a reactant is not found."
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
    method_version: str
    matches: list[DerivedReactionFamily] = Field(default_factory=list)
    #: The families the derivation applied. Every family of the vocabulary not listed here was not checked.
    checked_families: list[str] = Field(default_factory=list)
    inconclusive_families: list[InconclusiveFamily] = Field(default_factory=list)
    atom_maps: list[DerivedAtomMapUse] = Field(default_factory=list)
    declared_family_check: DeclaredFamilyCheck
    warnings: list[ReactionFamilyWarning] = Field(default_factory=list)
