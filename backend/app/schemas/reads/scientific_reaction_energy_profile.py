"""Read schema for ``GET /scientific/reaction-entries/{ref}/energy-profile``.

Electronic-energy profiles (reactants, transition state, products) of one reaction entry. One profile per
transition-state entry, level of theory and program, and per open-shell spin reference when the transition-state point
is closed-shell. Every point of a profile comes from that one program and agrees on every level identity field but spin
treatment (each point states the level it ran at). A profile whose points state no spin treatment and give the same
energies as one that states it is listed under that one (``same_energies_from``), not repeated.
"""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field

from app.db.models.common import RecordReviewStatus, SpinTreatment
from app.schemas.reads.scientific_common import LevelOfTheorySummary, ProfiledRequestEcho, ScientificResponse

ENERGY_KIND: Literal["electronic"] = "electronic"

PROFILE_DEFINITION = (
    "Each molecule's energy at this level (up to spin treatment) from this program: points at the transition state's own "
    "level are used first, then its spin variants; within that set, its lowest single-point energy, or, only when it has "
    "no single point there, its lowest optimisation final energy (an optimisation recorded as not "
    "converged is not used). Electronic energy, no zero-point correction. Reactant and product energies are summed "
    "over the entry's participants, each counted once per occurrence."
)


class EnergyProfileUnavailableCode(str, Enum):
    """Why a transition-state entry has no complete profile at a level and program."""

    no_reactant_energy_at_level = "no_reactant_energy_at_level"
    no_product_energy_at_level = "no_product_energy_at_level"
    points_from_different_programs = "points_from_different_programs"
    no_ts_energy = "no_ts_energy"
    #: The only energies there are come from calculations with no recorded software release, so no program can be named.
    no_program_recorded = "no_program_recorded"


class EnergyProfileRequestEcho(ProfiledRequestEcho):
    reaction_entry_ref: str
    #: These three apply to the transition-state entries and to the kinetics records in ``cited_by_kinetics``;
    #: ``min_review_status`` also narrows the calculations a point may come from (rejected and deprecated ones are never used).
    include_rejected: bool = False
    include_deprecated: bool = False
    min_review_status: RecordReviewStatus | None = None
    #: What the default hid, split by kind: ``transition_state_entries`` and ``kinetics_records`` (the summed count is in
    #: ``hidden_by_default``). Empty when the profile hides nothing by default (curated).
    hidden_by_default_by_scope: dict[str, dict[str, int]] = Field(default_factory=dict)


class EnergyProfileSoftware(BaseModel):
    program: str
    version: str | None = None
    revision: str | None = None
    build: str | None = None


class EnergyProfileMolecule(BaseModel):
    """One participant's energy point. ``count`` is how many times the entry lists it on its side."""

    species_entry_ref: str
    count: int
    calculation_ref: str
    #: The level this point ran at; it may differ from the profile's in spin treatment only.
    level_of_theory: LevelOfTheorySummary
    energy_type: Literal["single_point", "optimization"]
    electronic_energy_hartree: float
    software: EnergyProfileSoftware
    #: Review badge of the calculation the energy comes from.
    review_status: RecordReviewStatus
    #: True for an optimisation final energy whose convergence the deposit did not record (used, but not confirmed).
    convergence_unrecorded: bool = False


class EnergyProfileTransitionState(BaseModel):
    transition_state_entry_ref: str
    calculation_ref: str
    level_of_theory: LevelOfTheorySummary
    energy_type: Literal["single_point", "optimization"]
    electronic_energy_hartree: float
    software: EnergyProfileSoftware
    review_status: RecordReviewStatus
    convergence_unrecorded: bool = False


class EnergyProfileValues(BaseModel):
    reactants: float
    transition_state: float
    products: float


class EnergyProfileSameEnergiesCalculation(BaseModel):
    """One calculation of a profile listed under ``same_energies_from``, with the energy it carries."""

    role: Literal["reactant", "transition_state", "product"]
    species_entry_ref: str | None = None
    calculation_ref: str
    energy_type: Literal["single_point", "optimization"]
    electronic_energy_hartree: float
    review_status: RecordReviewStatus


class EnergyProfileSameEnergies(BaseModel):
    """Another profile of the same transition-state entry and program that gives the same energies."""

    level_of_theory: LevelOfTheorySummary
    energy_types: list[Literal["single_point", "optimization"]]
    versions: list[str | None]
    #: The largest difference, in hartree, between a point here and the matching point of the profile carrying this block.
    largest_difference_hartree: float
    #: Reactants, transition state, products. Listed, never used for the profile that carries this block.
    calculations: list[EnergyProfileSameEnergiesCalculation]


class ReactionEnergyProfile(BaseModel):
    """One complete profile from one program: reactants, transition state and products at one level, spin aside."""

    transition_state_entry_ref: str
    transition_state_entry_review_status: RecordReviewStatus
    #: The transition-state point's level. Every point agrees with it on every identity field but spin treatment. The
    #: open-shell points share one spin treatment, which is the transition state's when its point is open-shell.
    level_of_theory: LevelOfTheorySummary
    program: str
    #: The spin treatments the points ran with (``None`` last), so a restricted/unrestricted mix is stated, not hidden.
    spin_treatments: list[SpinTreatment | None]
    #: The kinds of energy the points use and the program versions they come from, so mixing is stated, not hidden.
    energy_types: list[Literal["single_point", "optimization"]]
    versions: list[str | None]
    energy_kind: Literal["electronic"] = ENERGY_KIND
    definition: str = PROFILE_DEFINITION
    reactants: list[EnergyProfileMolecule]
    transition_state: EnergyProfileTransitionState
    products: list[EnergyProfileMolecule]
    #: Reactant and product values are sums over ``reactants`` and ``products`` weighted by ``count``.
    energy_hartree: EnergyProfileValues
    #: Relative to the reactants (so ``reactants`` is 0).
    relative_kj_mol: EnergyProfileValues
    #: Profiles of this transition-state entry and program whose points state no spin treatment and agree with every
    #: energy here; this profile's points state it. Empty when none.
    same_energies_from: list[EnergyProfileSameEnergies] = Field(default_factory=list)


class EnergyProfileUnavailable(BaseModel):
    """A transition-state entry (at a level and program when it has an energy there) with no complete profile."""

    transition_state_entry_ref: str
    transition_state_entry_review_status: RecordReviewStatus
    code: EnergyProfileUnavailableCode
    level_of_theory: LevelOfTheorySummary | None = None
    program: str | None = None


class CitedCalculation(BaseModel):
    """A calculation a kinetics record cites for an energy, with the energy it carries."""

    role: Literal["reactant_energy", "product_energy", "ts_energy"]
    calculation_ref: str
    review_status: RecordReviewStatus
    species_entry_ref: str | None = None
    transition_state_entry_ref: str | None = None
    level_of_theory_ref: str | None = None
    level_of_theory: LevelOfTheorySummary | None = None
    software: EnergyProfileSoftware | None = None
    energy_type: Literal["single_point", "optimization"] | None = None
    electronic_energy_hartree: float | None = None


class KineticsCitedEnergies(BaseModel):
    """The energy calculations one kinetics record cites. Never merged into the profiles."""

    kinetics_ref: str
    calculations: list[CitedCalculation] = Field(default_factory=list)


class ReactionEnergyProfileResponse(ScientificResponse):
    """Profiles in display order of the transition-state entries, then level and program. Nothing is chosen."""

    request: EnergyProfileRequestEcho
    reaction_entry_ref: str
    profiles: list[ReactionEnergyProfile] = Field(default_factory=list)
    unavailable: list[EnergyProfileUnavailable] = Field(default_factory=list)
    cited_by_kinetics: list[KineticsCitedEnergies] = Field(default_factory=list)
