"""Read-oriented composition schemas for the network read API.

These schemas join the pure table CRUD schemas in
``app/schemas/entities/network.py`` and ``app/schemas/entities/network_pdep.py``
into graph-shaped responses suitable for frontend consumption.

They are strictly read-only: they embed nested entity payloads where the
consumer expects a stitched object, while still carrying the raw IDs so
clients can follow links if needed.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.db.models.common import (
    ArrheniusAUnits,
    NetworkChannelKind,
    NetworkChannelMechanism,
    NetworkEnergyTransferScope,
    NetworkKineticsModelKind,
    NetworkSolveCalculationRole,
    NetworkSolveKind,
    NetworkSolveMethod,
    NetworkSpeciesRole,
    NetworkStateKind,
    PressureUnit,
    ScientificOriginKind,
    TemperatureUnit,
)
from app.schemas.common import ORMBaseSchema
from app.schemas.entities.calculation import CalculationRead
from app.schemas.entities.literature import LiteratureRead
from app.schemas.entities.network_pdep import (
    NetworkKineticsChebyshevRead,
    NetworkKineticsPlogRead,
    NetworkKineticsPointRead,
)
from app.schemas.entities.reaction import ReactionEntryRead
from app.schemas.entities.software import SoftwareReleaseRead
from app.schemas.entities.species_entry import SpeciesEntryRead
from app.schemas.entities.workflow import WorkflowToolReleaseRead

# ---------------------------------------------------------------------------
# Network species / reaction link reads (embed the linked entity)
# ---------------------------------------------------------------------------


class NetworkSpeciesLinkRead(ORMBaseSchema):
    """A species link on a network, with the linked species entry embedded."""

    network_id: int
    species_entry_id: int
    role: NetworkSpeciesRole
    species_entry: SpeciesEntryRead | None = None


class NetworkReactionLinkRead(ORMBaseSchema):
    """A reaction link on a network, with the linked reaction entry embedded."""

    network_id: int
    reaction_entry_id: int
    reaction_entry: ReactionEntryRead | None = None


# ---------------------------------------------------------------------------
# Network states, state participants, and channels
# ---------------------------------------------------------------------------


class NetworkStateParticipantRead(ORMBaseSchema):
    """A species composition entry within a network state."""

    state_id: int
    species_entry_id: int
    stoichiometry: int
    species_entry: SpeciesEntryRead | None = None


class NetworkStateRead(ORMBaseSchema):
    """A macroscopic state within a reaction network."""

    id: int
    network_id: int
    kind: NetworkStateKind
    composition_hash: str
    label: str | None = None
    participants: list[NetworkStateParticipantRead] = Field(default_factory=list)


class NetworkChannelRead(ORMBaseSchema):
    """A directed phenomenological channel between two network states."""

    id: int
    network_id: int
    source_state_id: int
    sink_state_id: int
    kind: NetworkChannelKind
    # Always present: says whether this channel is one elementary step or a
    # chemically-activated well-skipping pathway, so an empty microreaction
    # set is never ambiguous.
    mechanism: NetworkChannelMechanism
    channel_key: str | None = None


# ---------------------------------------------------------------------------
# Solve sub-entities (bath gas, energy transfer, source calcs)
# ---------------------------------------------------------------------------


class NetworkSolveBathGasRead(ORMBaseSchema):
    """Bath gas entry for one solve, with the linked species entry embedded."""

    solve_id: int
    species_entry_id: int
    mole_fraction: float
    species_entry: SpeciesEntryRead | None = None


class NetworkSolveEnergyTransferRead(ORMBaseSchema):
    """Energy transfer model parameters for one solve.

    ``scope`` says what the declaration was specified over, so a consumer can
    tell a well-resolved ⟨ΔE⟩down from one model declared for the whole
    network. On a ``network_wide`` row ``state_id`` and
    ``collider_species_entry_id`` are null by declaration. ``scientific_origin``
    and ``literature`` are what the depositor states for the parameters; null
    means not stated.
    """

    id: int
    solve_id: int
    scope: NetworkEnergyTransferScope = NetworkEnergyTransferScope.per_well
    state_id: int | None = None
    collider_species_entry_id: int | None = None
    model: str | None = None
    alpha0_cm_inv: float | None = None
    t_exponent: float | None = None
    t_ref_k: float | None = None
    note: str | None = None
    scientific_origin: ScientificOriginKind | None = None
    literature_id: int | None = None
    literature: LiteratureRead | None = None


class NetworkSolveStateEnergySourceRead(BaseModel):
    """The calculation one participant of a state contributes to its energy."""

    species_entry_id: int | None = None
    stoichiometry: int | None = None
    calculation_id: int
    #: The participant's own ``freq`` whose zero-point energy is added to ``calculation_id``
    #: (``electronic_plus_zpe``); null when none was cited.
    zpe_calculation_id: int | None = None


class NetworkSolveStateEnergyRead(ORMBaseSchema):
    """One explicit state energy used by a master-equation solve.

    ``source_calculation_id`` is the older single slot: on a state with several participants it is
    one summand of several. ``sources`` lists one calculation per participant and
    ``partial_sources`` is true when they cover some but not all of them.
    ``source_sum_comparison`` is null on a row deposited before the sum check existed.
    """

    solve_id: int
    state_id: int
    energy_kj_mol: float
    energy_zero_convention: str
    correction_convention: str
    source_calculation_id: int | None = None
    sources: list[NetworkSolveStateEnergySourceRead] = Field(default_factory=list)
    partial_sources: bool = False
    source_sum_comparison: str | None = None
    source_sum_not_compared_reason: str | None = None
    energy_precision_kj_mol: float | None = None
    #: The factor the ZPEs were scaled with, as stated; null is "not stated", never one.
    zpe_scale_factor: float | None = None


class NetworkSolveSourceCalculationRead(ORMBaseSchema):
    """A solve → calculation link, with the linked calculation embedded."""

    solve_id: int
    calculation_id: int
    role: NetworkSolveCalculationRole
    calculation: CalculationRead | None = None


# ---------------------------------------------------------------------------
# Network kinetics (polymorphic: exactly one of chebyshev / plog / points)
# ---------------------------------------------------------------------------


class NetworkKineticsRead(BaseModel):
    """Read schema for one fitted k(T,P) record on a channel for a solve.

    Exactly one of ``chebyshev``, ``plog``, or ``points`` will be populated
    according to ``model_kind``. The others are absent (``None`` or empty
    list).
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    channel_id: int
    solve_id: int
    model_kind: NetworkKineticsModelKind

    tmin_k: float | None = None
    tmax_k: float | None = None
    pmin_bar: float | None = None
    pmax_bar: float | None = None

    rate_units: ArrheniusAUnits | None = None
    pressure_units: PressureUnit | None = None
    temperature_units: TemperatureUnit | None = None
    stores_log10_k: bool | None = None

    note: str | None = None
    created_at: datetime

    chebyshev: NetworkKineticsChebyshevRead | None = None
    plog_entries: list[NetworkKineticsPlogRead] = Field(default_factory=list)
    points: list[NetworkKineticsPointRead] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Network solve list / detail
# ---------------------------------------------------------------------------


class _NetworkSolveBase(ORMBaseSchema):
    id: int
    network_id: int
    created_at: datetime
    created_by: int | None = None

    # Solved here, or transcribed from a publication. Required,
    # no default: the column is NOT NULL, so a read schema that had to
    # supply one would be inventing provenance rather than reporting it.
    kind: NetworkSolveKind

    literature_id: int | None = None
    software_release_id: int | None = None
    workflow_tool_release_id: int | None = None

    me_method: NetworkSolveMethod | None = None
    interpolation_model: str | None = None

    grain_size_cm_inv: float | None = None
    grain_count: int | None = None
    emax_kj_mol: float | None = None

    tmin_k: float | None = None
    tmax_k: float | None = None
    pmin_bar: float | None = None
    pmax_bar: float | None = None

    note: str | None = None


class NetworkSolveListItemRead(_NetworkSolveBase):
    """Lightweight summary for the per-network solve listing."""

    literature: LiteratureRead | None = None
    software_release: SoftwareReleaseRead | None = None
    workflow_tool_release: WorkflowToolReleaseRead | None = None

    bath_gas_count: int = 0
    source_calculation_count: int = 0
    kinetics_count: int = 0


class NetworkSolveDetailRead(_NetworkSolveBase):
    """Full detail for one master-equation solve."""

    literature: LiteratureRead | None = None
    software_release: SoftwareReleaseRead | None = None
    workflow_tool_release: WorkflowToolReleaseRead | None = None

    bath_gases: list[NetworkSolveBathGasRead] = Field(default_factory=list)
    # Deprecated compatibility alias: populated only when exactly one row
    # exists. New clients must consume the plural, scoped collection.
    energy_transfer: NetworkSolveEnergyTransferRead | None = None
    energy_transfers: list[NetworkSolveEnergyTransferRead] = Field(default_factory=list)
    state_energies: list[NetworkSolveStateEnergyRead] = Field(default_factory=list)
    source_calculations: list[NetworkSolveSourceCalculationRead] = Field(
        default_factory=list
    )
    kinetics: list[NetworkKineticsRead] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Network list / detail
# ---------------------------------------------------------------------------


class _NetworkBase(ORMBaseSchema):
    id: int
    name: str | None = None
    description: str | None = None
    surface_key: str | None = None
    created_at: datetime
    created_by: int | None = None

    literature_id: int | None = None
    software_release_id: int | None = None
    workflow_tool_release_id: int | None = None


class NetworkListItemRead(_NetworkBase):
    """Lightweight network summary for the paginated /networks list."""

    literature: LiteratureRead | None = None
    software_release: SoftwareReleaseRead | None = None
    workflow_tool_release: WorkflowToolReleaseRead | None = None

    species_count: int = 0
    reaction_count: int = 0
    state_count: int = 0
    channel_count: int = 0
    solve_count: int = 0


class NetworkDetailRead(_NetworkBase):
    """Detailed structural view of a network.

    Does not inline the heavy per-solve kinetics payload — only a
    ``solve_count`` is returned; fetch the solve detail endpoint for
    kinetics data.
    """

    literature: LiteratureRead | None = None
    software_release: SoftwareReleaseRead | None = None
    workflow_tool_release: WorkflowToolReleaseRead | None = None

    species: list[NetworkSpeciesLinkRead] = Field(default_factory=list)
    reactions: list[NetworkReactionLinkRead] = Field(default_factory=list)
    states: list[NetworkStateRead] = Field(default_factory=list)
    channels: list[NetworkChannelRead] = Field(default_factory=list)
    solve_count: int = 0
