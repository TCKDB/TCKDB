"""Read schemas for the scientific Network-Kinetics standalone detail surface.

Covers:

- ``GET /api/v1/scientific/network-kinetics/{network_kinetics_ref_or_id}``

This is the next slice on top of the
``/scientific/networks/{ref}`` / ``/scientific/network-solves/{ref}``
surfaces. `NetworkKinetics` now has a ``nkin_…`` public ref, so the
model-specific payloads (Chebyshev coefficient matrix, PLOG rows,
point-tabulated triples) can be surfaced explicitly on their own
endpoint — the network and solve surfaces still keep these out of
their embedded summaries (shape metadata only).
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field
from tckdb_schemas.network_declarations import NetworkRepresentationDeclaration, NetworkValidationMetric

from app.db.models.common import (
    ArrheniusAUnits,
    NetworkChannelKind,
    NetworkKineticsModelKind,
    NetworkRepresentationRole,
    NetworkSolveKind,
    NetworkSolveMethod,
    PressureUnit,
    TemperatureUnit,
)
from app.schemas.reads.scientific_common import (
    RecordLicenseBlock,
    RecordReviewBadge,
    ReviewStatusSummary,
    ScientificResponse,
)
from app.schemas.reads.scientific_network import (
    NetworkDeterminationRead,
    NetworkReviewEntry,
    NetworkSourceCalculationSummary,
    RequestEcho,
)
from app.schemas.reads.scientific_network_composition import (
    NetworkStateComposition,
    NetworkStateCompositionParticipant,
)

# ---------------------------------------------------------------------------
# Core block
# ---------------------------------------------------------------------------


class NetworkKineticsCoreBlock(BaseModel):
    """Direct ``network_kinetics`` row metadata for the standalone surface.

    The shape metadata (``chebyshev_shape``, ``plog_entry_count``,
    ``point_count``) is computed from the per-parameterization child
    tables and is the same projection the embedded summary on the
    network and network-solve surfaces uses — anti-drift tests assert
    parity for the shared subset.
    """

    network_kinetics_id: int | None = None
    network_kinetics_ref: str

    model_kind: NetworkKineticsModelKind

    tmin_k: float | None = None
    tmax_k: float | None = None
    pmin_bar: float | None = None
    pmax_bar: float | None = None

    rate_units: ArrheniusAUnits | None = None
    pressure_units: PressureUnit | None = None
    temperature_units: TemperatureUnit | None = None
    stores_log10_k: bool | None = None

    chebyshev_shape: str | None = None
    plog_entry_count: int | None = None
    point_count: int | None = None

    # The determination this fit is one representation of, its role and its own declared
    # identity. ``null`` on all three is "never said" (a fit deposited without them), and its
    # relationship to the channel's other fits is then unresolved, not independent and not
    # alternate. ``declaration_unreadable`` is true when a stored claim no longer parses.
    determination: NetworkDeterminationRead | None = None
    representation_role: NetworkRepresentationRole | None = None
    representation: NetworkRepresentationDeclaration | None = None
    declaration_unreadable: bool = False

    note: str | None = None
    created_at: datetime
    review: RecordReviewBadge
    license: RecordLicenseBlock | None = None


# ---------------------------------------------------------------------------
# Parent context blocks
# ---------------------------------------------------------------------------


class NetworkKineticsNetworkContext(BaseModel):
    """Lightweight parent-network pointer for a network-kinetics record."""

    network_id: int | None = None
    network_ref: str
    name: str | None = None
    description: str | None = None


class NetworkKineticsSolveContext(BaseModel):
    """Lightweight parent-solve pointer for a network-kinetics record.

    ``kind`` is carried here rather than left to the solve detail endpoint
    because it qualifies *these rates*: it says whether the k(T,P) in this
    record were produced by a master equation this database holds, or
    transcribed from a publication whose inputs it does not. A consumer
    pulling rates should not have to make a second request to find that out.
    """

    network_solve_id: int | None = None
    network_solve_ref: str
    # Required, no default. ``network_kinetics.solve_id`` is NOT NULL and
    # ``network_solve.kind`` is NOT NULL, so this is always knowable; a
    # default could only mask a builder that forgot to project it, and the
    # value it would mask with is the stronger claim.
    kind: NetworkSolveKind
    me_method: NetworkSolveMethod | None = None


class NetworkKineticsChannelContext(BaseModel):
    """Lightweight parent-channel pointer for a network-kinetics record.

    ``NetworkChannel`` has no public_ref today, so ``network_channel_ref``
    is always ``None``. The composition_hash pair acts as the stable
    per-network address.
    """

    network_channel_id: int | None = None
    network_channel_ref: str | None = None
    channel_kind: NetworkChannelKind
    source_state_composition_hash: str
    sink_state_composition_hash: str
    source_state: NetworkStateComposition
    sink_state: NetworkStateComposition


# ---------------------------------------------------------------------------
# Per-include payloads
# ---------------------------------------------------------------------------


class NetworkKineticsChebyshevCoefficient(BaseModel):
    """One Chebyshev coefficient row projected from the JSONB matrix.

    Order keys are zero-based polynomial indices on temperature and
    pressure respectively.
    """

    temperature_order: int
    pressure_order: int
    coefficient: float


class NetworkKineticsChebyshevPayload(BaseModel):
    """Chebyshev coefficient payload for ``include=coefficients`` on a
    Chebyshev kinetics record. Empty / ``None`` for non-Chebyshev kinds.

    The flattened coefficient list is capped at ``settings.public_max_limit``
    rows to bound response size on pathological matrices. When the
    coefficient count exceeds the cap, ``coefficients_truncated`` is
    ``True`` and ``coefficient_count_total`` reports the full flattened
    count so callers can paginate or escalate.
    """

    n_temperature: int
    n_pressure: int
    coefficients: list[NetworkKineticsChebyshevCoefficient] = Field(
        default_factory=list
    )
    coefficient_count_total: int = 0
    coefficients_truncated: bool = False


class NetworkKineticsPLOGEntry(BaseModel):
    """One ``network_kinetics_plog`` row projected for ``include=plog``."""

    pressure_bar: float
    entry_index: int
    a: float
    a_units: ArrheniusAUnits | None = None
    n: float
    ea_kj_mol: float


class NetworkKineticsPointEntry(BaseModel):
    """One ``network_kinetics_point`` row projected for ``include=points``."""

    temperature_k: float
    pressure_bar: float
    rate_value: float


class NetworkKineticsFitErrorMetric(BaseModel):
    """One measure of a fit's distance from a table, and its value.

    ``max_log10_error`` and ``rms_log10_error`` are the maximum and the root mean square of ``log10(k_fit / k_table)``
    in absolute value; ``max_relative_error`` is the maximum of ``|k_fit / k_table - 1|``.
    """

    metric: NetworkValidationMetric
    value: float


class NetworkKineticsComputedFitError(BaseModel):
    """The error of this fit against a table of its determination, measured by TCKDB when the table was deposited.

    Computed over the table points inside the fit's stated temperature and pressure range; ``points_outside_range``
    table points were not used. It is TCKDB's own measurement (``origin``), never a value the depositor stated.

    :param table_representation_key: The key the table declared within the determination.
    """

    origin: Literal["computed_by_tckdb"] = "computed_by_tckdb"
    table_representation_key: str | None
    points_used: int
    points_outside_range: int
    metrics: list[NetworkKineticsFitErrorMetric]


# ---------------------------------------------------------------------------
# Evidence + available sections
# ---------------------------------------------------------------------------


class NetworkKineticsEvidenceSummary(BaseModel):
    """Bounded evidence projection for one network-kinetics record."""

    has_chebyshev_coefficients: bool
    chebyshev_coefficient_count: int
    has_plog_entries: bool
    plog_entry_count: int
    has_point_entries: bool
    point_count: int
    source_calculation_count: int


class AvailableNetworkKineticsSections(BaseModel):
    """Boolean map describing which include sections have data."""

    has_coefficients: bool
    has_plog: bool
    has_points: bool
    has_source_calculations: bool
    has_review: bool


# ---------------------------------------------------------------------------
# Record + response envelope
# ---------------------------------------------------------------------------


class ScientificNetworkKineticsRecord(BaseModel):
    """One ``network_kinetics`` projected as a scientific record.

    Default response: kinetics core block + parent network / solve /
    channel context + bounded evidence and available_sections
    summaries. Include tokens expand the response:

    - ``coefficients`` — Chebyshev coefficient rows (None for
      non-Chebyshev kinds). The payload is capped at
      ``public_max_limit`` rows and exposes
      ``coefficient_count_total`` + ``coefficients_truncated``.
    - ``plog`` — pressure-specific Arrhenius rows as a bare list,
      capped at ``public_max_limit`` rows. Sibling fields
      ``plog_entry_count_total`` + ``plog_entries_truncated`` on the
      record carry the truncation metadata. Empty list / zero count /
      ``False`` for non-PLOG kinds when requested.
    - ``points`` — tabulated (T, P, k) entries, capped at
      ``public_max_limit`` rows. When the count exceeds the cap,
      ``points_truncated`` is True and ``point_count_total`` reports
      the full count.
    - ``source_calculations`` — compact source-calc summaries from the
      parent solve.
    - ``review`` — review history rows (only when the parent solve is
      reviewable; ``NetworkKinetics`` itself is not in
      ``SubmissionRecordType``).

    ``network`` is the owner of the fit's solve. It is never ``null`` under the default (exploratory) profile.
    Under ``profile=curated`` it is ``null`` when that network is below the review floor: the fit (reviewed
    through its solve) stays visible, the network it belongs to is withheld, and nothing about the fit is hidden
    on the network's account. The key is always present.
    """

    network_kinetics: NetworkKineticsCoreBlock
    network: NetworkKineticsNetworkContext | None
    network_solve: NetworkKineticsSolveContext
    network_channel: NetworkKineticsChannelContext

    evidence_summary: NetworkKineticsEvidenceSummary
    available_sections: AvailableNetworkKineticsSections

    coefficients: NetworkKineticsChebyshevPayload | None = None
    plog: list[NetworkKineticsPLOGEntry] | None = None
    plog_entry_count_total: int | None = None
    plog_entries_truncated: bool | None = None
    points: list[NetworkKineticsPointEntry] | None = None
    point_count_total: int | None = None
    points_truncated: bool | None = None
    source_calculations: list[NetworkSourceCalculationSummary] | None = None
    review_history: list[NetworkReviewEntry] | None = None
    fit_errors: list[NetworkKineticsComputedFitError] = Field(default_factory=list)


class ScientificNetworkKineticsDetailResponse(ScientificResponse):
    """Response envelope for
    ``GET /scientific/network-kinetics/{handle}``."""

    request: RequestEcho
    review_summary: ReviewStatusSummary
    #: The record, unless it is reference tier: a reference-tier record is served only with
    #: ``include_reference=true`` and then under ``reference_record``, never here.
    record: ScientificNetworkKineticsRecord | None = None
    reference_record: ScientificNetworkKineticsRecord | None = None


__all__ = [
    "AvailableNetworkKineticsSections",
    "NetworkKineticsChannelContext",
    "NetworkKineticsChebyshevCoefficient",
    "NetworkKineticsChebyshevPayload",
    "NetworkKineticsComputedFitError",
    "NetworkKineticsCoreBlock",
    "NetworkKineticsEvidenceSummary",
    "NetworkKineticsFitErrorMetric",
    "NetworkKineticsNetworkContext",
    "NetworkKineticsPLOGEntry",
    "NetworkKineticsPointEntry",
    "NetworkKineticsSolveContext",
    "NetworkStateComposition",
    "NetworkStateCompositionParticipant",
    "ScientificNetworkKineticsDetailResponse",
    "ScientificNetworkKineticsRecord",
]
