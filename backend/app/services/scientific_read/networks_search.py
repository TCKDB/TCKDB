"""Service implementation for /api/v1/scientific/networks/search and
/api/v1/scientific/networks/browse.

``search_networks`` 422s (``missing_filter``) on a request with no
meaningful filter, to keep an accidental unbounded scan off a route
other callers rely on staying a lookup. ``browse_networks`` is the
identifier-free catalogue sibling that closes the gap that guard
creates -- see its own docstring and
``app/services/scientific_read/reactions.py::browse_reactions`` for the
precedent this follows. Both share the entire candidate-query and
materialization pipeline via ``_run_network_query``; the only
difference between them is whether ``_enforce_at_least_one_filter``
runs first.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import and_, exists, select
from sqlalchemy.orm import Session

from app.db.models.calculation import Calculation
from app.db.models.common import (
    NetworkKineticsModelKind,
    NetworkStateKind,
    SubmissionRecordType,
)
from app.db.models.level_of_theory import LevelOfTheory
from app.db.models.network import Network, NetworkReaction, NetworkSpecies
from app.db.models.network_pdep import (
    NetworkChannel,
    NetworkKinetics,
    NetworkSolve,
    NetworkSolveSourceCalculation,
    NetworkState,
    NetworkStateParticipant,
)
from app.db.models.reaction import ChemReaction, ReactionEntry
from app.db.models.software import Software, SoftwareRelease
from app.db.models.species import Species, SpeciesEntry
from app.db.models.workflow import WorkflowTool, WorkflowToolRelease
from app.schemas.reads.scientific_common import (
    REVIEW_RANK,
    RecordReviewBadge,
    browse_order,
)
from app.schemas.reads.scientific_network import (
    ScientificNetworkRecord,
)
from app.schemas.reads.scientific_network_search import (
    NetworkBrowseRequest,
    NetworkSearchRequest,
    RequestEcho,
    ScientificNetworkSearchResponse,
)
from app.services.scientific_read.common import (
    build_pagination,
    fetch_review_badges,
    linked_evidence_predicate,
    reject_client_sort,
    review_floor_predicate,
    review_summary,
    validate_includes,
    validate_pagination,
    visible_statuses,
    where_visible,
)
from app.services.scientific_read.handles import resolve_filter_ref
from app.services.scientific_read.hidden_by_default import (
    hidden_by_default_from_statuses,
    record_hidden_by_default,
)
from app.services.scientific_read.internal_ids import (
    filter_internal_ids_from_resolved,
)
from app.services.scientific_read.keyset import Paging
from app.services.scientific_read.lot_identity_filters import basis_matches, method_matches
from app.services.scientific_read.networks import (
    _INTERNAL_INCLUDE_TOKENS,
    _LEGAL_INCLUDE_TOKENS,
    build_network_record,
)
from app.services.software_resolution import software_name_clause, workflow_tool_name_clause

_MEANINGFUL_FILTER_FIELDS: tuple[str, ...] = (
    "network_ref",
    "species_ref",
    "species_entry_ref",
    "reaction_ref",
    "reaction_entry_ref",
    "surface_key",
    "well_species_entry_ref",
    "has_species",
    "has_reactions",
    "has_states",
    "has_channels",
    "has_solves",
    "has_kinetics",
    "has_chebyshev",
    "has_plog",
    "has_point_kinetics",
    "method",
    "basis",
    "software",
    "software_version",
    "workflow_tool",
    "workflow_tool_version",
    "temperature_min",
    "temperature_max",
    "pressure_min",
    "pressure_max",
)

_DEFAULT_SORT_ECHO = browse_order("review_rank", "created_at", "id")


def search_networks(
    session: Session, request: NetworkSearchRequest
) -> ScientificNetworkSearchResponse:
    """Multi-axis network search (MVP). At least one filter is required."""
    reject_client_sort(request.sort)
    offset, limit = validate_pagination(request.offset, request.limit)
    includes = validate_includes(
        request.include,
        _LEGAL_INCLUDE_TOKENS,
        "/scientific/networks/search",
        internal_tokens=_INTERNAL_INCLUDE_TOKENS,
    )
    includes = filter_internal_ids_from_resolved(includes)

    _enforce_at_least_one_filter(request)

    return _run_network_query(
        session, request, includes=includes, offset=offset, limit=limit, endpoint="/scientific/networks/search"
    )


def browse_networks(
    session: Session, request: NetworkBrowseRequest
) -> ScientificNetworkSearchResponse:
    """List networks with no filter required, for a catalogue page.

    See ``/scientific/networks/browse``. This is the identifier-free
    catalogue read :func:`search_networks` deliberately cannot serve:
    that function's ``missing_filter`` 422 keeps an accidental unbounded
    scan off a route whose other callers rely on it staying a narrowed
    lookup. Relaxing that guard in place would make one route mean two
    different things depending on which query parameters happened to be
    present, so this is a sibling function and route instead -- the same
    relationship ``browse_reactions`` has to ``search_reactions``
    (``app/services/scientific_read/reactions.py``).

    Downstream of "which candidate network ids" this shares every
    filter predicate (:func:`_apply_identity_filters`,
    :func:`_apply_evidence_filters`, :func:`_apply_envelope_filters`,
    :func:`_apply_method_basis_software_filters`) and the whole
    review-visibility / sort / materialization pipeline with
    :func:`search_networks` via :func:`_run_network_query`, so a browse
    record and a search record are byte-identical in shape
    (:class:`~app.schemas.reads.scientific_network.ScientificNetworkRecord`).
    :class:`NetworkBrowseRequest` keeps every filter
    :class:`NetworkSearchRequest` has -- nothing here is narrower than
    search except the absence of the "at least one filter" gate.

    Unlike ``level_of_theory``, a ``Network`` row is not usage-derived:
    there is no ``EXISTS`` gate requiring attached species/reactions, so
    with no filter supplied the candidate set is every visible
    ``network`` row in the corpus -- the live archive's one network
    included.

    :param session: SQLAlchemy session.
    :param request: Parsed request model.
    :returns: ``ScientificNetworkSearchResponse`` -- same envelope shape
        ``search_networks`` returns.
    :raises ValueError: 422 for sort/include/pagination validation
        failures.
    """
    reject_client_sort(request.sort)
    offset, limit = validate_pagination(request.offset, request.limit)
    includes = validate_includes(
        request.include,
        _LEGAL_INCLUDE_TOKENS,
        "/scientific/networks/browse",
        internal_tokens=_INTERNAL_INCLUDE_TOKENS,
    )
    includes = filter_internal_ids_from_resolved(includes)

    return _run_network_query(
        session, request, includes=includes, offset=offset, limit=limit, endpoint="/scientific/networks/browse"
    )


def _run_network_query(
    session: Session,
    request: NetworkSearchRequest | NetworkBrowseRequest,
    *,
    includes: set[str],
    offset: int,
    limit: int,
    endpoint: str,
) -> ScientificNetworkSearchResponse:
    """Shared ref-resolution + candidate-query + materialization pipeline.

    Called by both :func:`search_networks` and :func:`browse_networks` --
    everything downstream of "which filters were supplied" lives here
    exactly once, so a search record and a browse record cannot drift
    apart in shape or in review-visibility handling.
    """
    paging = Paging(endpoint, request, offset=offset, limit=limit)
    # --- ref resolution -----------------------------------------------------
    network_id, short = _resolve_ref(
        session, Network, request.network_ref, "network"
    )
    if short:
        return _empty_response(request, includes, offset, limit)
    species_id, short = _resolve_ref(
        session, Species, request.species_ref, "species"
    )
    if short:
        return _empty_response(request, includes, offset, limit)
    species_entry_id, short = _resolve_ref(
        session, SpeciesEntry, request.species_entry_ref, "species_entry"
    )
    if short:
        return _empty_response(request, includes, offset, limit)
    reaction_id, short = _resolve_ref(
        session, ChemReaction, request.reaction_ref, "reaction"
    )
    if short:
        return _empty_response(request, includes, offset, limit)
    reaction_entry_id, short = _resolve_ref(
        session, ReactionEntry, request.reaction_entry_ref, "reaction_entry"
    )
    if short:
        return _empty_response(request, includes, offset, limit)
    well_species_entry_id, short = _resolve_ref(
        session, SpeciesEntry, request.well_species_entry_ref, "species_entry"
    )
    if short:
        return _empty_response(request, includes, offset, limit)

    # --- candidate query ----------------------------------------------------
    stmt = select(Network.id, Network.created_at)
    stmt = _apply_identity_filters(
        stmt,
        network_id=network_id,
        species_id=species_id,
        species_entry_id=species_entry_id,
        reaction_id=reaction_id,
        reaction_entry_id=reaction_entry_id,
        surface_key=request.surface_key,
        well_species_entry_id=well_species_entry_id,
    )
    stmt = _apply_evidence_filters(stmt, request)
    stmt = _apply_envelope_filters(stmt, request)
    stmt = _apply_method_basis_software_filters(stmt, request)

    rows = session.execute(stmt).all()
    candidate_ids = [row.id for row in rows]
    created_at_by_id = {row.id: row.created_at for row in rows}
    if not candidate_ids:
        return _empty_response(request, includes, offset, limit)

    badges = fetch_review_badges(
        session,
        record_type=SubmissionRecordType.network,
        record_ids=candidate_ids,
    )
    visible = visible_statuses(
        min_review_status=request.min_review_status,
        include_rejected=request.include_rejected,
        include_deprecated=request.include_deprecated,
    )
    record_hidden_by_default(
        hidden_by_default_from_statuses(
            (badges[cid].status for cid in candidate_ids),
            include_rejected=request.include_rejected,
            include_deprecated=request.include_deprecated,
            min_review_status=request.min_review_status,
        )
    )
    visible_ids = [cid for cid in candidate_ids if badges[cid].status in visible]
    if not visible_ids:
        return _empty_response(request, includes, offset, limit)

    visible_ids = paging.snapshot(visible_ids, id_of=lambda cid: cid)
    summary = review_summary(badges[cid] for cid in visible_ids)
    page = paging.window(
        visible_ids,
        key_of=lambda cid: (
            REVIEW_RANK[badges[cid].status],
            -created_at_by_id[cid].timestamp(),
            -cid,
        ),
    )
    total = page.total
    page_ids = page.items
    records = _materialize_records(session, page_ids, badges, includes)

    return ScientificNetworkSearchResponse(
        request=RequestEcho(
            filter=_request_filter_echo(request),
            sort=_DEFAULT_SORT_ECHO,
            include=sorted(includes),
        ),
        review_summary=summary,
        records=records,
        pagination=build_pagination(
            offset=offset, limit=limit, returned=len(records), total=total, page=page
        ),
        **page.envelope(),
    )


# ---------------------------------------------------------------------------
# Filter rule + ref resolution
# ---------------------------------------------------------------------------


def _enforce_at_least_one_filter(request: NetworkSearchRequest) -> None:
    for name in _MEANINGFUL_FILTER_FIELDS:
        value = getattr(request, name)
        if value is None:
            continue
        return
    raise ValueError(
        "missing_filter: at least one of "
        f"{sorted(_MEANINGFUL_FILTER_FIELDS)!r} must be supplied to "
        "/scientific/networks/search."
    )


def _resolve_ref(
    session: Session,
    model_cls: type,
    ref: str | None,
    kind_label: str,
) -> tuple[int | None, bool]:
    if ref is None:
        return None, False
    resolved = resolve_filter_ref(
        session, model_cls, ref, kind_label=kind_label
    )
    if resolved is None:
        return None, True
    return resolved, False


# ---------------------------------------------------------------------------
# WHERE-clause builders
# ---------------------------------------------------------------------------


def _apply_identity_filters(
    stmt,
    *,
    network_id: int | None,
    species_id: int | None,
    species_entry_id: int | None,
    reaction_id: int | None,
    reaction_entry_id: int | None,
    surface_key: str | None = None,
    well_species_entry_id: int | None = None,
):
    if network_id is not None:
        stmt = stmt.where(Network.id == network_id)
    if surface_key is not None:
        stmt = stmt.where(Network.surface_key == surface_key)
    if well_species_entry_id is not None:
        stmt = stmt.where(
            exists()
            .where(NetworkState.network_id == Network.id)
            .where(NetworkState.kind == NetworkStateKind.well)
            .where(NetworkStateParticipant.state_id == NetworkState.id)
            .where(NetworkStateParticipant.species_entry_id == well_species_entry_id)
        )
    if species_entry_id is not None:
        stmt = stmt.where(
            exists().where(
                and_(
                    NetworkSpecies.network_id == Network.id,
                    NetworkSpecies.species_entry_id == species_entry_id,
                )
            )
        )
    elif species_id is not None:
        stmt = stmt.where(
            exists()
            .where(NetworkSpecies.network_id == Network.id)
            .where(
                NetworkSpecies.species_entry_id.in_(
                    select(SpeciesEntry.id).where(
                        SpeciesEntry.species_id == species_id
                    )
                )
            )
        )
    if reaction_entry_id is not None:
        stmt = stmt.where(
            exists().where(
                and_(
                    NetworkReaction.network_id == Network.id,
                    NetworkReaction.reaction_entry_id == reaction_entry_id,
                )
            )
        )
    elif reaction_id is not None:
        stmt = stmt.where(
            exists()
            .where(NetworkReaction.network_id == Network.id)
            .where(
                NetworkReaction.reaction_entry_id.in_(
                    select(ReactionEntry.id).where(
                        ReactionEntry.reaction_id == reaction_id
                    )
                )
            )
        )
    return stmt


def _visible_solves(stmt):
    """Restrict a query that ranges over ``NetworkSolve`` to the solves the read profile shows.

    Every evidence and envelope filter below asks about the network's solves and their fits. A filter that matched on a
    hidden solve would be an existence oracle (``has_plog=true`` finding the one network whose only PLOG fit is hidden),
    so each looks at the solves the profile shows.
    """
    return where_visible(stmt, review_floor_predicate(NetworkSolve.id, SubmissionRecordType.network_solve))


def _apply_evidence_filters(stmt, request: NetworkSearchRequest | NetworkBrowseRequest):
    if request.has_species is not None:
        ex = exists().where(NetworkSpecies.network_id == Network.id)
        stmt = stmt.where(ex if request.has_species else ~ex)
    if request.has_reactions is not None:
        ex = exists().where(NetworkReaction.network_id == Network.id)
        stmt = stmt.where(ex if request.has_reactions else ~ex)
    if request.has_states is not None:
        ex = exists().where(NetworkState.network_id == Network.id)
        stmt = stmt.where(ex if request.has_states else ~ex)
    if request.has_channels is not None:
        ex = exists().where(NetworkChannel.network_id == Network.id)
        stmt = stmt.where(ex if request.has_channels else ~ex)
    if request.has_solves is not None:
        ex = _visible_solves(exists().where(NetworkSolve.network_id == Network.id))
        stmt = stmt.where(ex if request.has_solves else ~ex)
    if request.has_kinetics is not None:
        ex = _visible_solves(
            select(NetworkKinetics.id)
            .join(NetworkSolve, NetworkSolve.id == NetworkKinetics.solve_id)
            .where(NetworkSolve.network_id == Network.id)
        ).exists()
        stmt = stmt.where(ex if request.has_kinetics else ~ex)
    for want, model_kind in (
        (request.has_chebyshev, NetworkKineticsModelKind.chebyshev),
        (request.has_plog, NetworkKineticsModelKind.plog),
        (request.has_point_kinetics, NetworkKineticsModelKind.tabulated),
    ):
        if want is None:
            continue
        ex = _visible_solves(
            select(NetworkKinetics.id)
            .join(NetworkSolve, NetworkSolve.id == NetworkKinetics.solve_id)
            .where(
                and_(
                    NetworkSolve.network_id == Network.id,
                    NetworkKinetics.model_kind == model_kind,
                )
            )
        ).exists()
        stmt = stmt.where(ex if want else ~ex)
    return stmt


def _apply_envelope_filters(stmt, request: NetworkSearchRequest | NetworkBrowseRequest):
    """Filter networks whose solve-level T/P envelope at least touches
    the requested range (overlap semantics).

    A network matches `temperature_min=X` iff at least one of its
    solves has `tmax_k >= X`; symmetrically for `temperature_max`.
    Same for pressure_min/pressure_max. This is the cheapest useful
    semantic and matches how kinetics search elsewhere handles
    bounded ranges. Only the solves the read profile shows are asked.
    """
    if request.temperature_min is not None:
        stmt = stmt.where(
            _visible_solves(
                exists().where(
                    and_(
                        NetworkSolve.network_id == Network.id,
                        NetworkSolve.tmax_k.is_not(None),
                        NetworkSolve.tmax_k >= request.temperature_min,
                    )
                )
            )
        )
    if request.temperature_max is not None:
        stmt = stmt.where(
            _visible_solves(
                exists().where(
                    and_(
                        NetworkSolve.network_id == Network.id,
                        NetworkSolve.tmin_k.is_not(None),
                        NetworkSolve.tmin_k <= request.temperature_max,
                    )
                )
            )
        )
    if request.pressure_min is not None:
        stmt = stmt.where(
            _visible_solves(
                exists().where(
                    and_(
                        NetworkSolve.network_id == Network.id,
                        NetworkSolve.pmax_bar.is_not(None),
                        NetworkSolve.pmax_bar >= request.pressure_min,
                    )
                )
            )
        )
    if request.pressure_max is not None:
        stmt = stmt.where(
            _visible_solves(
                exists().where(
                    and_(
                        NetworkSolve.network_id == Network.id,
                        NetworkSolve.pmin_bar.is_not(None),
                        NetworkSolve.pmin_bar <= request.pressure_max,
                    )
                )
            )
        )
    return stmt


def _apply_method_basis_software_filters(
    stmt, request: NetworkSearchRequest | NetworkBrowseRequest
):
    """Match networks whose solve source-calc graph carries at least
    one calculation matching the supplied provenance."""
    method_or_basis = request.method is not None or request.basis is not None
    sw_filter = (
        request.software is not None or request.software_version is not None
    )
    wf_filter = (
        request.workflow_tool is not None
        or request.workflow_tool_version is not None
    )
    if not (method_or_basis or sw_filter or wf_filter):
        return stmt

    sub = (
        select(Calculation.id)
        .join(
            NetworkSolveSourceCalculation,
            NetworkSolveSourceCalculation.calculation_id == Calculation.id,
        )
        .join(
            NetworkSolve,
            NetworkSolve.id == NetworkSolveSourceCalculation.solve_id,
        )
        .where(NetworkSolve.network_id == Network.id)
    )
    sub = _visible_solves(sub)
    sub = where_visible(sub, linked_evidence_predicate(Calculation.id, SubmissionRecordType.calculation))
    if method_or_basis:
        sub = sub.join(LevelOfTheory, LevelOfTheory.id == Calculation.lot_id)
        if request.method is not None:
            sub = sub.where(method_matches(request.method))
        if request.basis is not None:
            sub = sub.where(basis_matches(request.basis))
    if sw_filter:
        sub = sub.join(
            SoftwareRelease,
            SoftwareRelease.id == Calculation.software_release_id,
        ).join(Software, Software.id == SoftwareRelease.software_id)
        if request.software is not None:
            sub = sub.where(software_name_clause(request.software))
        if request.software_version is not None:
            sub = sub.where(
                SoftwareRelease.version == request.software_version
            )
    if wf_filter:
        sub = sub.join(
            WorkflowToolRelease,
            WorkflowToolRelease.id == Calculation.workflow_tool_release_id,
        ).join(
            WorkflowTool,
            WorkflowTool.id == WorkflowToolRelease.workflow_tool_id,
        )
        if request.workflow_tool is not None:
            sub = sub.where(workflow_tool_name_clause(request.workflow_tool))
        if request.workflow_tool_version is not None:
            sub = sub.where(
                WorkflowToolRelease.version == request.workflow_tool_version
            )
    return stmt.where(sub.exists())


# ---------------------------------------------------------------------------
# Materialization + helpers
# ---------------------------------------------------------------------------


def _materialize_records(
    session: Session,
    page_ids: list[int],
    badges: dict[int, RecordReviewBadge],
    includes: set[str],
) -> list[ScientificNetworkRecord]:
    if not page_ids:
        return []
    rows = session.scalars(
        select(Network).where(Network.id.in_(page_ids))
    ).all()
    by_id = {r.id: r for r in rows}
    out: list[ScientificNetworkRecord] = []
    for cid in page_ids:
        n = by_id.get(cid)
        if n is None:  # pragma: no cover — race with delete
            continue
        out.append(
            build_network_record(
                session, n=n, badge=badges[cid], includes=includes
            )
        )
    return out


def _empty_response(
    request: NetworkSearchRequest | NetworkBrowseRequest,
    includes: set[str],
    offset: int,
    limit: int,
) -> ScientificNetworkSearchResponse:
    return ScientificNetworkSearchResponse(
        request=RequestEcho(
            filter=_request_filter_echo(request),
            sort=_DEFAULT_SORT_ECHO,
            include=sorted(includes),
        ),
        review_summary=review_summary([]),
        records=[],
        pagination=build_pagination(
            offset=offset, limit=limit, returned=0, total=0
        ),
    )


def _request_filter_echo(
    request: NetworkSearchRequest | NetworkBrowseRequest,
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in (*_MEANINGFUL_FILTER_FIELDS, "include_rejected", "include_deprecated", "min_review_status"):
        value = getattr(request, name)
        if value is None:
            continue
        out[name] = value.value if hasattr(value, "value") else value
    return out


__all__ = ["browse_networks", "search_networks"]
