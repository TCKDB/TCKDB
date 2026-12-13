"""Read schemas for the scientific Network / PDep read surface.

Covers the detail endpoint and is reused by the search response:

- ``GET /api/v1/scientific/networks/{network_ref_or_id}``
- ``GET/POST /api/v1/scientific/networks/search``

The Network surface ships at the **network grain** (one record per
``network`` row). Channels, states, solves, kinetics are exposed as
bounded **embedded summaries** under explicit include tokens. States and
channels do not have public refs; solves and network-kinetics rows do, and
their standalone detail endpoints are live at
``/scientific/network-solves/{ref}`` and
``/scientific/network-kinetics/{ref}``.

Kinetics coefficient payloads (Chebyshev coefficient matrix, PLOG
rows, point-table triplets) are deliberately **not** inlined under
``include=kinetics`` — the summary surfaces shape metadata
(`chebyshev_shape`, `plog_entry_count`, `point_count`) only. The live
``/scientific/network-kinetics/{ref}`` standalone surface exposes full
coefficient arrays under explicit, bounded include tokens.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field
from tckdb_schemas.network_declarations import (
    NetworkObservableDeclaration,
    NetworkProtocolDeclaration,
    StoredNetworkTargetDeclaration,
)

from app.db.models.common import (
    CalculationType,
    EnergyCorrectionConvention,
    EnergyZeroConvention,
    NetworkChannelKind,
    NetworkChannelMechanism,
    NetworkChannelRateTreatment,
    NetworkEnergyTransferScope,
    NetworkKineticsModelKind,
    NetworkSolveCalculationRole,
    NetworkSolveKind,
    NetworkSolveMethod,
    NetworkSpeciesRole,
    NetworkStateKind,
    ScientificOriginKind,
)
from app.schemas.reads.scientific_common import (
    LevelOfTheorySummary,
    LiteratureSummary,
    ProfiledRequestEcho,
    RecordLicenseBlock,
    RecordReviewBadge,
    ReviewStatusSummary,
    ScientificResponse,
    SoftwareReleaseSummary,
    WorkflowToolReleaseSummary,
)
from app.schemas.reads.scientific_deposit_warnings import RecordWarnings, SubmissionWarnings
from app.schemas.reads.scientific_entry_facets import EntryFacetFields
from app.schemas.reads.scientific_network_composition import (
    NetworkStateComposition,
)

# ---------------------------------------------------------------------------
# Request
# ---------------------------------------------------------------------------


class NetworkDetailRequest(BaseModel):
    """Service-layer request for the network detail read."""

    include: list[str] = Field(default_factory=list)


class RequestEcho(ProfiledRequestEcho):
    """Echo of the parsed include list, post-validation and post-policy."""

    include: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Core block
# ---------------------------------------------------------------------------


class NetworkCoreBlock(BaseModel):
    """Direct network-row metadata.

    The Network ORM row carries ``name`` / ``description`` / optional
    literature / software_release / workflow_tool_release pointers but
    no temperature/pressure ranges of its own — those live on
    ``network_solve``. The detail endpoint surfaces the union of
    solve-level T/P ranges as an aggregate (``solve_temperature_min`` /
    ``solve_temperature_max`` etc.) so a caller browsing networks can
    see the covered envelope at a glance.
    """

    network_id: int | None = None
    network_ref: str
    name: str | None = None
    description: str | None = None
    #: ``<Hill formula>.q<charge>`` of the network's states; ``null`` for a network with no states.
    surface_key: str | None = None
    solve_temperature_min_k: float | None = None
    solve_temperature_max_k: float | None = None
    solve_pressure_min_bar: float | None = None
    solve_pressure_max_bar: float | None = None
    created_at: datetime
    review: RecordReviewBadge


# ---------------------------------------------------------------------------
# Embedded summaries
# ---------------------------------------------------------------------------


class NetworkSpeciesSummary(EntryFacetFields):
    """One ``network_species`` row projected for ``include=species``.

    Composite PK is ``(network_id, species_entry_id, role)`` so there's
    no standalone id to expose; participants are addressed by
    ``species_entry_ref`` + ``role`` pair.
    """

    species_entry_id: int | None = None
    species_entry_ref: str
    #: The short discriminator that says which entry of the species this
    #: participant is. ``canonical_smiles`` is the *species'* and is shared
    #: by every entry under it -- for example two diazene
    #: entries sit under one ``N=N``, and without this they read as the same
    #: participant listed twice. ``None`` for the plain ground-state,
    #: stereo-unlabelled entry.
    species_entry_label: str | None = None
    species_ref: str
    role: NetworkSpeciesRole
    canonical_smiles: str | None = None
    inchi_key: str | None = None


class NetworkReactionSummary(BaseModel):
    """One ``network_reaction`` row projected for ``include=reactions``."""

    reaction_entry_id: int | None = None
    reaction_entry_ref: str
    reaction_id: int | None = None
    reaction_ref: str


class NetworkStateSummary(BaseModel):
    """One ``network_state`` row projected for ``include=states``.

    No public_ref on ``network_state``; states are identified by
    ``network_state_id`` (policy-gated) + ``composition_hash`` (always
    present — it's a deduplication key over species participants, not
    an internal id).
    """

    network_state_id: int | None = None
    composition_hash: str
    kind: NetworkStateKind
    label: str | None = None
    participant_count: int
    composition: NetworkStateComposition


class NetworkChannelSummary(BaseModel):
    """One ``network_channel`` row projected for ``include=channels``.

    Source/sink state pointers use the composition_hash because
    ``network_state`` has no public_ref. Composition_hash is unique
    per ``(network_id, composition_hash)`` so it's a stable address
    within a network.

    ``mechanism`` is always present and states, as a machine token, why
    ``microreactions`` looks the way it does: an ``elementary`` channel names
    its elementary step(s), a ``well_skipping`` one has none because a
    chemically-activated pathway has no single elementary step behind it. A
    caller never has to read an empty ``microreactions`` list and guess whether
    the pathway is multi-step or the deposit was incomplete.
    """

    network_channel_id: int | None = None
    channel_key: str | None = None
    kind: NetworkChannelKind
    mechanism: NetworkChannelMechanism
    source_state_composition_hash: str
    sink_state_composition_hash: str
    source_state_id: int | None = None
    sink_state_id: int | None = None
    has_kinetics: bool
    microreactions: list["NetworkChannelMicroreactionSummary"] = Field(default_factory=list)


class NetworkChannelMicroreactionSummary(BaseModel):
    """A microscopic reaction/TS path supporting one macroscopic channel.

    ``transition_state_entry_ref`` is ``None`` for a barrierless or
    variational path, which has no saddle point; ``path_kind`` states which
    case this is as a machine token so a caller never has to infer it from a
    missing field.
    """

    reaction_entry_ref: str
    transition_state_entry_ref: str | None = None
    path_kind: Literal["saddle_point", "barrierless"]


class NetworkSolveBathGasSummary(BaseModel):
    """One ``network_solve_bath_gas`` row.

    Composite PK is ``(solve_id, species_entry_id)`` with no standalone
    id; surfaces species_entry_ref + mole_fraction.
    """

    species_entry_id: int | None = None
    species_entry_ref: str
    mole_fraction: float


class NetworkSolveSummary(BaseModel):
    """One ``network_solve`` row projected for ``include=solves``.

    NetworkSolve has its own public_ref (``nsolve_…``) so a future PR
    can ship a `/scientific/network-solves/{ref}` standalone detail
    endpoint without changing this schema.
    """

    network_solve_id: int | None = None
    network_solve_ref: str
    # Whether the master equation was solved here or the rates were read out
    # of a paper. A consumer comparing two solves of the same network needs
    # this to tell "we computed it" from "a paper says so".
    #
    # Deliberately **required, with no default**. ``network_solve.kind`` is
    # NOT NULL, so every row this schema can ever project provably has one;
    # a default would only ever fire when a *builder forgot to project it*,
    # and defaulting to ``computed`` would then read the stronger scientific
    # claim out of an absence. Required means that mistake raises a
    # ValidationError at construction instead of silently shipping a false
    # provenance claim. The field is present in every response and is in the
    # OpenAPI ``required`` array.
    kind: NetworkSolveKind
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
    created_at: datetime
    review: RecordReviewBadge
    bath_gases: list[NetworkSolveBathGasSummary] = Field(default_factory=list)
    bath_gas_count: int
    energy_transfer_count: int
    source_calculation_count: int


class NetworkKineticsSummary(BaseModel):
    """One ``network_kinetics`` row projected for ``include=kinetics``.

    ``network_kinetics`` has a public ref and a live standalone detail
    endpoint. This compact embedded summary omits that ref and exposes only
    a policy-gated id plus the (channel_id, solve_id, model_kind) context.
    Coefficient payloads (Chebyshev matrix, PLOG rows, point triplets) are
    intentionally **not** inlined here — only shape metadata travels. The
    standalone ``/scientific/network-kinetics/{ref}`` endpoint exposes those
    payloads under explicit, bounded include tokens.
    """

    network_kinetics_id: int | None = None
    network_channel_id: int | None = None
    network_solve_id: int | None = None
    network_solve_ref: str | None = None
    # Named ``network_solve_kind`` rather than ``kind`` because ``model_kind``
    # already occupies the unqualified sense here (Chebyshev vs PLOG). This is
    # the parent solve's origin, not the rate's functional form.
    #
    # Required, no default — see :class:`NetworkSolveSummary`.
    # ``network_kinetics.solve_id`` is NOT NULL and FK-constrained, so the
    # parent solve, and therefore its kind, always exists.
    network_solve_kind: NetworkSolveKind
    channel_source_composition_hash: str
    channel_sink_composition_hash: str
    model_kind: NetworkKineticsModelKind
    tmin_k: float | None = None
    tmax_k: float | None = None
    pmin_bar: float | None = None
    pmax_bar: float | None = None
    plog_entry_count: int | None = None
    point_count: int | None = None
    chebyshev_shape: str | None = None  # e.g. "6x4"


class NetworkSourceCalculationSummary(BaseModel):
    """One ``network_solve_source_calculation`` row projected for
    ``include=source_calculations``.

    Compact calculation projection — full calc detail remains behind
    ``/scientific/calculations/{ref}``.
    """

    role: NetworkSolveCalculationRole
    network_solve_ref: str
    network_solve_id: int | None = None
    calculation_id: int | None = None
    calculation_ref: str
    calculation_type: CalculationType
    level_of_theory: LevelOfTheorySummary | None = None
    software_release: SoftwareReleaseSummary | None = None
    workflow_tool_release: WorkflowToolReleaseSummary | None = None


# ---------------------------------------------------------------------------
# Evidence + available sections + review history
# ---------------------------------------------------------------------------


class NetworkEvidenceSummary(BaseModel):
    """Bounded evidence projection. Counts come from cheap aggregates
    over the child tables; the ``has_*`` booleans report which kinetics
    model kinds are present anywhere in the network."""

    species_count: int
    reaction_count: int
    state_count: int
    channel_count: int
    solve_count: int
    kinetics_count: int
    source_calculation_count: int
    has_chebyshev: bool
    has_plog: bool
    has_point_kinetics: bool


class AvailableNetworkSections(BaseModel):
    """Boolean map describing which include sections have data."""

    has_species: bool
    has_reactions: bool
    has_states: bool
    has_channels: bool
    has_solves: bool
    has_kinetics: bool
    has_source_calculations: bool
    has_review: bool


class NetworkReviewEntry(BaseModel):
    """One ``record_review`` row projected for ``include=review``."""

    status: str
    reviewed_at: datetime | None = None
    reviewed_by: int | None = None
    note: str | None = None


# ---------------------------------------------------------------------------
# Record + response envelope
# ---------------------------------------------------------------------------


class ScientificNetworkRecord(BaseModel):
    """One Network projected as a scientific record.

    Default response carries the core block + bounded evidence and
    available_sections summaries + optional provenance pointers
    (software_release / workflow_tool_release / literature when the
    network row carries them). Heavy include blocks populate only
    when their tokens are present.
    """

    network: NetworkCoreBlock
    software_release: SoftwareReleaseSummary | None = None
    workflow_tool_release: WorkflowToolReleaseSummary | None = None
    literature: LiteratureSummary | None = None
    evidence_summary: NetworkEvidenceSummary
    available_sections: AvailableNetworkSections

    species: list[NetworkSpeciesSummary] | None = None
    reactions: list[NetworkReactionSummary] | None = None
    states: list[NetworkStateSummary] | None = None
    channels: list[NetworkChannelSummary] | None = None
    solves: list[NetworkSolveSummary] | None = None
    kinetics: list[NetworkKineticsSummary] | None = None
    source_calculations: list[NetworkSourceCalculationSummary] | None = None
    review_history: list[NetworkReviewEntry] | None = None


class ScientificNetworkDetailResponse(ScientificResponse):
    """Response envelope for ``GET /scientific/networks/{handle}``."""

    #: The deposit-time warnings of each record this response names, with its public ref (see
    #: ``scientific_deposit_warnings``). Present by default; list and search responses do not carry it.
    record_warnings: list[RecordWarnings] = Field(default_factory=list)
    #: Warnings about the deposit that no one record could take, once per submission a named record belongs to
    #: (see ``scientific_deposit_warnings``). Present by default; list and search responses do not carry it.
    deposit_warnings: list[SubmissionWarnings] = Field(default_factory=list)
    request: RequestEcho
    review_summary: ReviewStatusSummary
    record: ScientificNetworkRecord


# ---------------------------------------------------------------------------
# Network-solve standalone detail surface
# ---------------------------------------------------------------------------


class NetworkSolveCoreBlock(BaseModel):
    """Direct ``network_solve`` row metadata for the standalone solve
    detail surface.

    Larger than :class:`NetworkSolveSummary` (which is the embedded
    projection on the network detail surface): the core block carries
    only the row-level scalars and review badge; the bath-gas list /
    child counts that the embedded summary inlines move to per-include
    blocks on the solve surface.
    """

    network_solve_id: int | None = None
    network_solve_ref: str
    # See :class:`NetworkSolveSummary` — a reported record that read back
    # indistinguishably from a computed one would be worse than no record.
    # Required, no default, for the reason given there.
    kind: NetworkSolveKind
    me_method: NetworkSolveMethod | None = None
    interpolation_model: str | None = None
    grain_size_cm_inv: float | None = None
    grain_count: int | None = None
    emax_kj_mol: float | None = None
    tmin_k: float | None = None
    tmax_k: float | None = None
    pmin_bar: float | None = None
    pmax_bar: float | None = None
    # Attributed claims, served as stored (``tckdb_schemas.network_declarations``). ``null``
    # is "not stated", never "valid everywhere". A stored claim that no longer parses is not
    # served: the field is ``null`` and ``declarations_unreadable`` is true.
    target: StoredNetworkTargetDeclaration | None = None
    protocol: NetworkProtocolDeclaration | None = None
    validation: NetworkValidationRead | None = None
    declarations_unreadable: bool = False
    # The solve's declared determinations, in creation order; empty when none was declared.
    determinations: list["NetworkDeterminationRead"] = Field(default_factory=list)
    note: str | None = None
    created_at: datetime
    review: RecordReviewBadge
    license: RecordLicenseBlock | None = None


class NetworkValidationEntryRead(BaseModel):
    """One cited piece of evidence as served: the stored entry, with a reference the caller may not see withheld.

    ``reference_solve_ref`` is served only when the solve it names is visible to the caller. A reference to a
    solve the read profile hides is ``null``, like every ref to a hidden record, and nothing else changes:
    ``reference_withheld`` is kept for wire compatibility and is always false on this surface (a reference to a
    solve that cannot be seen is refused at upload, so a ``true`` could only mean a hidden solve exists).
    """

    kind: str
    metric: str | None = None
    value: float | None = None
    domain: dict | None = None
    channel_keys: list[str] = Field(default_factory=list)
    reference_solve_ref: str | None = None
    reference_withheld: bool = False
    reference_dataset: str | None = None
    initialization: str | None = None
    window: str | None = None
    limitations: str | None = None


class NetworkValidationRead(BaseModel):
    """The validation declaration as served (``version``, and its entries with hidden references withheld)."""

    version: int
    entries: list[NetworkValidationEntryRead]


class NetworkDeterminationRead(BaseModel):
    """One declared determination of a channel's coefficient within a solve.

    Identity, immutable once created. The fits that share it are alternate representations of
    one determination, not independent support for one another.
    """

    determination_ref: str
    determination_key: str
    channel_key: str
    observable: NetworkObservableDeclaration


class NetworkContextSummary(BaseModel):
    """Lightweight parent-network pointer for a solve record.

    The full network detail remains at
    ``GET /scientific/networks/{network_ref}``.
    """

    network_id: int | None = None
    network_ref: str
    name: str | None = None
    description: str | None = None
    surface_key: str | None = None


class NetworkSolveEnergyTransferSummary(BaseModel):
    """One ``network_solve_energy_transfer`` row projected for
    ``include=energy_transfer`` on the solve detail.

    ORM fields: ``model`` (free text), ``alpha0_cm_inv`` (Å — actually
    cm⁻¹ for an exponential-down model's α₀), ``t_exponent``
    (dimensionless power-law exponent on T/T_ref),
    ``t_ref_k`` (reference temperature in K), ``note``.

    ``scope`` says what the declaration was specified over. On a
    ``network_wide`` row ``state_composition_hash`` and
    ``collider_species_entry_ref`` are null *by declaration* — the producer
    determined one ⟨ΔE⟩down for the entire network — not because the fields
    were dropped.

    ``scientific_origin`` and ``literature`` are the source the depositor states for the parameters. Null means not
    stated; nothing is filled from another record.
    """

    energy_transfer_id: int | None = None
    scope: NetworkEnergyTransferScope = NetworkEnergyTransferScope.per_well
    state_composition_hash: str | None = None
    collider_species_entry_ref: str | None = None
    model: str | None = None
    alpha0_cm_inv: float | None = None
    t_exponent: float | None = None
    t_ref_k: float | None = None
    note: str | None = None
    scientific_origin: ScientificOriginKind | None = None
    literature: LiteratureSummary | None = None


class NetworkSolveStateEnergySourceSummary(BaseModel):
    """The calculation one participant of a state contributes to its energy.

    ``species_entry_ref`` is the participant it is the source for; null only when the
    state-level ``source_calculation_ref`` slot names a calculation that belongs to no participant of the
    state (never inferred from another row).
    ``stoichiometry`` is that participant's coefficient in the state.
    """

    species_entry_ref: str | None = None
    stoichiometry: int | None = None
    calculation_ref: str
    #: The participant's own ``freq`` whose zero-point energy is added to ``calculation_ref``
    #: (``electronic_plus_zpe``); null when none was cited.
    zpe_calculation_ref: str | None = None


class NetworkSolveStateEnergySummary(BaseModel):
    """A solve-specific state energy and its explicit conventions.

    A state with several species has an energy that is a sum, so its sources are listed per
    participant in ``sources``. ``source_calculation_ref`` is the older single slot: on a state
    with more than one participant it is one summand of several, never the whole of it. When
    ``sources`` name some but not all participants ``partial_sources`` is true; no other
    participant's source is borrowed from elsewhere.

    ``source_sum_comparison`` is what the upload concluded when it held the stated energy against
    the sum of the stored energies of ``sources``: ``agrees``, or ``not_compared`` with
    ``source_sum_not_compared_reason``. Null on a row deposited before the comparison existed
    (not assessed, not a pass). A disagreement is never stored: it refused the upload.
    """

    state_composition_hash: str
    energy_kj_mol: float
    energy_zero_convention: EnergyZeroConvention
    correction_convention: EnergyCorrectionConvention
    convention_note: str | None = None
    source_calculation_ref: str | None = None
    sources: list[NetworkSolveStateEnergySourceSummary] = Field(default_factory=list)
    partial_sources: bool = False
    source_sum_comparison: Literal["agrees", "not_compared"] | None = None
    source_sum_not_compared_reason: str | None = None
    energy_precision_kj_mol: float | None = None
    #: The factor the ZPEs were scaled with, as stated; null is "not stated", never one.
    zpe_scale_factor: float | None = None


class NetworkSolveChannelBarrierSummary(BaseModel):
    """One solve-scoped barrier for a specific channel/reaction/TS path.

    Barriers are oriented by the channel (source → sink) and signed relative
    to ``energy_zero_convention``; a submerged barrier is negative.
    """

    channel_key: str
    reaction_entry_ref: str
    transition_state_entry_ref: str
    forward_barrier_kj_mol: float
    reverse_barrier_kj_mol: float
    energy_zero_convention: EnergyZeroConvention
    correction_convention: EnergyCorrectionConvention
    convention_note: str | None = None
    source_calculation_ref: str | None = None


class NetworkSolveCollisionParameterSummary(BaseModel):
    """The Lennard-Jones parameters a solve used for one species, with the transport record they are from.

    One row per link the depositor stated; a species with no row was not linked, and nothing is filled in from
    another transport record of the species. The record is an input the solve was run with, so it is listed whatever
    its tier. ``tier`` is ``reference`` when its stored evidence basis is not a scientific one, else ``scientific``.
    ``scientific_origin``, ``literature`` and ``note`` are the source the transport record states. ``review`` is its
    own review badge. The record's own detail read still answers ``record_is_reference_tier`` without
    ``include_reference=true``.
    """

    species_entry_ref: str
    transport_ref: str
    sigma_angstrom: float
    epsilon_over_k_k: float
    tier: Literal["scientific", "reference"]
    scientific_origin: ScientificOriginKind
    literature: LiteratureSummary | None = None
    note: str | None = None
    review: RecordReviewBadge


class NetworkSolveChannelTreatmentSummary(BaseModel):
    """How a solve obtained the microcanonical rate of one channel path.

    One row per treatment the depositor stated. ``transition_state_entry_ref`` is ``null`` for a barrierless
    path. ``high_pressure_kinetics_ref`` is the high-pressure-limit rate an ``inverse_laplace_transform`` started
    from. It is ``null`` for every other treatment, and for a transform whose rate the read profile withholds.
    """

    channel_key: str
    reaction_entry_ref: str
    transition_state_entry_ref: str | None = None
    path_kind: Literal["saddle_point", "barrierless"]
    treatment: NetworkChannelRateTreatment
    high_pressure_kinetics_ref: str | None = None


class NetworkSolveEvidenceSummary(BaseModel):
    """Bounded evidence projection for one network solve."""

    bath_gas_count: int
    energy_transfer_count: int
    state_energy_count: int
    source_calculation_count: int
    kinetics_count: int
    has_chebyshev: bool
    has_plog: bool
    has_point_kinetics: bool


class AvailableNetworkSolveSections(BaseModel):
    """Boolean map describing which include sections have data."""

    has_bath_gas: bool
    has_energy_transfer: bool
    has_state_energies: bool
    has_channel_barriers: bool
    has_collision_parameters: bool = False
    has_channel_treatments: bool = False
    has_source_calculations: bool
    has_kinetics: bool
    has_review: bool


class ScientificNetworkSolveRecord(BaseModel):
    """One ``network_solve`` projected as a scientific record.

    Default response: solve core block + parent-network context +
    bounded evidence and available_sections summaries. Include tokens
    expand to bath-gas list, energy-transfer rows, source calculation
    summaries, kinetics summaries (model_kind + shape metadata only —
    coefficient payloads are deferred to a future
    ``/scientific/network-kinetics/{ref}`` endpoint).

    ``network`` is the owner of the solve. It is never ``null`` under the default (exploratory) profile. Under
    ``profile=curated`` it is ``null`` when that network is below the review floor: the solve stays visible, the
    network it solves is withheld, and nothing about the solve is hidden on the network's account. The key is
    always present.
    """

    network_solve: NetworkSolveCoreBlock
    #: The network this solve belongs to. Never ``null`` under the default (exploratory) profile. Under
    #: ``profile=curated`` it is ``null`` when that network is below the review floor: the solve stays visible
    #: and the network it solves is withheld; nothing about the solve is hidden on the network's account.
    #: The key is always present.
    network: NetworkContextSummary | None
    software_release: SoftwareReleaseSummary | None = None
    workflow_tool_release: WorkflowToolReleaseSummary | None = None
    literature: LiteratureSummary | None = None
    evidence_summary: NetworkSolveEvidenceSummary
    available_sections: AvailableNetworkSolveSections

    bath_gas: list[NetworkSolveBathGasSummary] | None = None
    energy_transfer: list[NetworkSolveEnergyTransferSummary] | None = None
    state_energies: list[NetworkSolveStateEnergySummary] | None = None
    channel_barriers: list[NetworkSolveChannelBarrierSummary] | None = None
    collision_parameters: list[NetworkSolveCollisionParameterSummary] | None = None
    channel_treatments: list[NetworkSolveChannelTreatmentSummary] | None = None
    source_calculations: list[NetworkSourceCalculationSummary] | None = None
    kinetics: list[NetworkKineticsSummary] | None = None
    review_history: list[NetworkReviewEntry] | None = None


class ScientificNetworkSolveDetailResponse(ScientificResponse):
    """Response envelope for
    ``GET /scientific/network-solves/{handle}``."""

    #: The deposit-time warnings of each record this response names, with its public ref (see
    #: ``scientific_deposit_warnings``). Present by default; list and search responses do not carry it.
    record_warnings: list[RecordWarnings] = Field(default_factory=list)
    #: Warnings about the deposit that no one record could take, once per submission a named record belongs to
    #: (see ``scientific_deposit_warnings``). Present by default; list and search responses do not carry it.
    deposit_warnings: list[SubmissionWarnings] = Field(default_factory=list)
    request: RequestEcho
    review_summary: ReviewStatusSummary
    #: The record, unless it is reference tier: a reference-tier record is served only with
    #: ``include_reference=true`` and then under ``reference_record``, never here.
    record: ScientificNetworkSolveRecord | None = None
    reference_record: ScientificNetworkSolveRecord | None = None


__all__ = [
    "AvailableNetworkSections",
    "AvailableNetworkSolveSections",
    "NetworkChannelMicroreactionSummary",
    "NetworkChannelSummary",
    "NetworkContextSummary",
    "NetworkCoreBlock",
    "NetworkDetailRequest",
    "NetworkEvidenceSummary",
    "NetworkKineticsSummary",
    "NetworkReactionSummary",
    "NetworkReviewEntry",
    "NetworkSolveBathGasSummary",
    "NetworkSolveChannelBarrierSummary",
    "NetworkSolveCoreBlock",
    "NetworkSolveEnergyTransferSummary",
    "NetworkSolveEvidenceSummary",
    "NetworkSolveStateEnergySourceSummary",
    "NetworkSolveStateEnergySummary",
    "NetworkSolveSummary",
    "NetworkSourceCalculationSummary",
    "NetworkSpeciesSummary",
    "NetworkStateSummary",
    "RequestEcho",
    "ScientificNetworkDetailResponse",
    "ScientificNetworkRecord",
    "ScientificNetworkSolveDetailResponse",
    "ScientificNetworkSolveRecord",
]
