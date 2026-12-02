"""Read schemas for /api/v1/scientific/networks/search."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, Field

from app.db.models.common import RecordReviewStatus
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
    CursorToken,
    OrderEcho,
    Pagination,
    ProfiledRequestEcho,
    ReviewStatusSummary,
    ScientificResponse,
    WatermarkEcho,
)
from app.schemas.reads.scientific_network import (
    ScientificNetworkRecord,
)
from app.services.network_surface import normalize_surface_key

_MAX_SURFACE_KEY_LENGTH = 256

#: A surface key as a caller writes it, stored in the form the server writes; anything else is refused.
SurfaceKeyFilter = Annotated[str, Field(max_length=_MAX_SURFACE_KEY_LENGTH), AfterValidator(normalize_surface_key)]


class NetworkSearchRequest(BaseModel):
    """Service-layer request for /scientific/networks/search.

    Filters AND-combine. At least one meaningful filter is required.
    Bool fields default to ``None``; explicit ``False`` is meaningful.
    """

    # --- identity filters ------------------------------------------------
    network_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )
    species_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )
    species_entry_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )
    reaction_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )
    reaction_entry_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )
    #: Surface key, e.g. ``H4N2.q0``; matched exactly after its elements are put in Hill order.
    surface_key: SurfaceKeyFilter | None = None
    #: The species entry of a well of the network (not a fragment of a bimolecular state, not a bath gas).
    well_species_entry_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )

    # --- evidence filters ------------------------------------------------
    has_species: bool | None = None
    has_reactions: bool | None = None
    has_states: bool | None = None
    has_channels: bool | None = None
    has_solves: bool | None = None
    has_kinetics: bool | None = None
    has_chebyshev: bool | None = None
    has_plog: bool | None = None
    has_point_kinetics: bool | None = None

    # --- provenance filters ----------------------------------------------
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

    # --- temperature / pressure envelope filters -------------------------
    # Match networks whose solve-level T/P envelope at least *touches*
    # the requested range. Documented as "overlap" semantics; tight
    # superset checks are deferred.
    temperature_min: float | None = None
    temperature_max: float | None = None
    pressure_min: float | None = None
    pressure_max: float | None = None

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


class NetworkBrowseRequest(BaseModel):
    """Service-layer request for /scientific/networks/browse.

    Sibling to :class:`NetworkSearchRequest`, not a relaxation of it: no
    field here is required. Every field is duplicated verbatim from
    :class:`NetworkSearchRequest` rather than shared through a common
    base class -- same "identifier-free by construction, not by an
    unset field" argument ``TransitionStatesBrowseRequest``'s docstring
    gives for its own relationship to ``TransitionStatesSearchRequest``:
    a shared base is one edit away from a future required field
    silently reaching browse through inheritance.

    Unlike the reaction/transition-state/species browse siblings, this
    class keeps every ref filter :class:`NetworkSearchRequest` has,
    ``network_ref`` included -- narrowing an open catalogue listing down
    to one exact ``network_ref`` is a legitimate page interaction (open
    the catalogue, then narrow), not a lookup that belongs on
    ``/search`` instead.
    """

    # --- identity filters ------------------------------------------------
    network_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )
    species_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )
    species_entry_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )
    reaction_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )
    reaction_entry_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )
    #: Surface key, e.g. ``H4N2.q0``; matched exactly after its elements are put in Hill order.
    surface_key: SurfaceKeyFilter | None = None
    #: The species entry of a well of the network (not a fragment of a bimolecular state, not a bath gas).
    well_species_entry_ref: str | None = Field(
        default=None, max_length=_MAX_PUBLIC_REF_LENGTH
    )

    # --- evidence filters ------------------------------------------------
    has_species: bool | None = None
    has_reactions: bool | None = None
    has_states: bool | None = None
    has_channels: bool | None = None
    has_solves: bool | None = None
    has_kinetics: bool | None = None
    has_chebyshev: bool | None = None
    has_plog: bool | None = None
    has_point_kinetics: bool | None = None

    # --- provenance filters ----------------------------------------------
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

    # --- temperature / pressure envelope filters -------------------------
    temperature_min: float | None = None
    temperature_max: float | None = None
    pressure_min: float | None = None
    pressure_max: float | None = None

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


class ScientificNetworkSearchResponse(ScientificResponse):
    """Response envelope for /api/v1/scientific/networks/search.

    Reused verbatim (not subclassed) for
    ``/scientific/networks/browse`` -- the same relationship
    :func:`app.services.scientific_read.reactions.browse_reactions` has
    to
    :class:`~app.schemas.reads.scientific_reactions.ScientificReactionSearchResponse`.
    A search response and a browse response are the same envelope over
    the same record type, so a caller's parser for one works unmodified
    against the other.
    """

    request: RequestEcho
    review_summary: ReviewStatusSummary
    records: list[ScientificNetworkRecord]
    pagination: Pagination
    #: Where the next page starts: pass it back as ``cursor``. ``null`` on the last page. See ``Pagination``.
    next_cursor: str | None = None
    #: The snapshot a cursor traversal is pinned to (set on every page that can continue a traversal).
    watermark: WatermarkEcho | None = None


__all__ = [
    "NetworkBrowseRequest",
    "NetworkSearchRequest",
    "RequestEcho",
    "ScientificNetworkSearchResponse",
]
