"""Read schemas for /api/v1/scientific/network-solves/search.

Records reuse :class:`ScientificNetworkSolveRecord` from the
network-solve detail endpoint so search and detail callers parse
responses with one set of code.

Naming note: the request schema uses ``solve_method`` to filter on
``NetworkSolve.me_method`` (the master-equation method, a
``NetworkSolveMethod`` token). The ``method`` / ``basis``
fields target the **source-calculation** level-of-theory join, same
as the network search surface. This matches the convention used by
the network search (where ``method`` is the LoT method) and keeps
the public API ergonomically aligned.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

from app.db.models.common import NetworkSolveKind, NetworkSolveMethod, RecordReviewStatus
from app.schemas.reads._field_bounds import (
    MAX_BASIS_LENGTH as _MAX_BASIS_LENGTH,
)
from app.schemas.reads._field_bounds import (
    MAX_METHOD_LENGTH as _MAX_METHOD_LENGTH,
)
from app.schemas.reads._field_bounds import (
    MAX_PUBLIC_REF_LENGTH as _MAX_PUBLIC_REF_LENGTH,
)
from app.schemas.reads._field_bounds import (
    MAX_SOFTWARE_NAME_LENGTH as _MAX_SOFTWARE_NAME_LENGTH,
)
from app.schemas.reads._field_bounds import (
    MAX_WORKFLOW_TOOL_LENGTH as _MAX_WORKFLOW_TOOL_LENGTH,
)
from app.schemas.reads.scientific_common import (
    REFERENCE_PAGINATION_DESCRIPTION,
    REFERENCE_RECORDS_DESCRIPTION,
    CursorToken,
    OrderEcho,
    Pagination,
    ProfiledRequestEcho,
    ReferencePagination,
    ReviewStatusSummary,
    ScientificResponse,
    WatermarkEcho,
    is_unset,
    reference_item_model,
)
from app.schemas.reads.scientific_network import (
    ScientificNetworkSolveRecord,
)


class NetworkSolveSearchRequest(BaseModel):
    """Service-layer request for /scientific/network-solves/search.

    Filters AND-combine. At least one meaningful filter is required.
    Bool filter fields default to ``None``; explicit ``False`` is
    meaningful.
    """

    # --- identity filters ------------------------------------------------
    network_solve_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )
    network_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )

    # --- scalar filters --------------------------------------------------
    # ``kind`` selects solves by origin: ``computed`` (the master equation was
    # solved here, with its inputs) or ``reported`` (k(T,P) transcribed from a
    # publication). A consumer that will only accept re-derivable rates filters
    # on ``computed``; an operator looking for what blocks a downgrade filters
    # on ``reported``.
    kind: NetworkSolveKind | None = None
    # ``solve_method`` matches NetworkSolve.me_method exactly.
    solve_method: NetworkSolveMethod | None = None

    # --- T/P envelope filters (overlap semantics) -------------------------
    temperature_min: float | None = None
    temperature_max: float | None = None
    pressure_min: float | None = None
    pressure_max: float | None = None

    # --- evidence filters ------------------------------------------------
    has_bath_gas: bool | None = None
    has_energy_transfer: bool | None = None
    has_source_calculations: bool | None = None
    has_kinetics: bool | None = None
    has_chebyshev: bool | None = None
    has_plog: bool | None = None
    has_point_kinetics: bool | None = None

    # --- provenance filters (through source calcs) -----------------------
    method: str | None = Field(default=None, max_length=_MAX_METHOD_LENGTH)
    basis: str | None = Field(default=None, max_length=_MAX_BASIS_LENGTH)
    software: str | None = Field(
        default=None, max_length=_MAX_SOFTWARE_NAME_LENGTH
    )
    software_version: str | None = Field(default=None, max_length=128)
    workflow_tool: str | None = Field(
        default=None, max_length=_MAX_WORKFLOW_TOOL_LENGTH
    )
    workflow_tool_version: str | None = Field(default=None, max_length=128)

    # --- review filters --------------------------------------------------
    min_review_status: RecordReviewStatus | None = None
    include_rejected: bool = False
    include_deprecated: bool = False

    # --- sort / include / pagination -------------------------------------
    sort: str | None = None  # rejected non-None per v0 sort policy
    include: list[str] = Field(default_factory=list)
    offset: int = 0
    cursor: CursorToken = None
    limit: int = 50


class RequestEcho(ProfiledRequestEcho):
    filter: dict[str, Any]
    sort: OrderEcho
    include: list[str] = Field(default_factory=list)


if TYPE_CHECKING:
    ReferenceScientificNetworkSolveRecord = ScientificNetworkSolveRecord
else:
    ReferenceScientificNetworkSolveRecord = reference_item_model(ScientificNetworkSolveRecord)


class ScientificNetworkSolveSearchResponse(ScientificResponse):
    request: RequestEcho
    review_summary: ReviewStatusSummary
    records: list[ScientificNetworkSolveRecord]
    pagination: Pagination
    #: Where the next page starts: pass it back as ``cursor``. ``null`` on the last page. See ``Pagination``.
    next_cursor: str | None = None
    #: The snapshot a cursor traversal is pinned to (set on every page that can continue a traversal).
    watermark: WatermarkEcho | None = None

    #: With include_reference=true: the reference-tier records this read left out of ``records`` (see
    #: ``request.reference_tier``). Same item shape plus ``tier``, ``reported_as`` and ``evidence_basis``.
    reference_records: list[ReferenceScientificNetworkSolveRecord] | None = Field(
        default=None, exclude_if=is_unset, description=REFERENCE_RECORDS_DESCRIPTION
    )
    reference_pagination: ReferencePagination | None = Field(
        default=None, exclude_if=is_unset, description=REFERENCE_PAGINATION_DESCRIPTION
    )


__all__ = [
    "NetworkSolveSearchRequest",
    "RequestEcho",
    "ScientificNetworkSolveSearchResponse",
]
