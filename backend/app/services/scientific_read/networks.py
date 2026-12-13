"""Service implementation for the scientific Network / PDep read surface.

One detail surface here; search ships in a sibling module:

- ``GET /scientific/networks/{ref_or_id}`` — one network record.

The Network surface is record-grained at the ``network`` row. Child
tables (``network_species`` / ``network_reaction`` / ``network_state`` /
``network_channel`` / ``network_solve`` / ``network_kinetics``) are
exposed only as bounded embedded summaries under include tokens.
``NetworkSolve`` and ``NetworkKinetics`` also have public refs and live
standalone detail endpoints; this service builds their compact projections
only when they are embedded in a network response.

Network kinetics coefficient payloads (Chebyshev coefficient matrix,
PLOG rows, point triples) are deliberately not inlined under
``include=kinetics``; the summary projection surfaces shape metadata
(``chebyshev_shape``, ``plog_entry_count``, ``point_count``). A
live ``/scientific/network-kinetics/{ref}`` endpoint surfaces the full
payloads under explicit, bounded include tokens.
"""

from __future__ import annotations

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session

from app.api.config import settings
from app.api.errors import not_found
from app.db.models.calculation import Calculation
from app.db.models.common import (
    NetworkKineticsModelKind,
    RecordReviewStatus,
    SubmissionRecordType,
)
from app.db.models.kinetics import Kinetics
from app.db.models.level_of_theory import LevelOfTheory
from app.db.models.literature import Literature
from app.db.models.network import Network, NetworkReaction, NetworkSpecies
from app.db.models.network_pdep import (
    NetworkChannel,
    NetworkChannelMicroReaction,
    NetworkKinetics,
    NetworkKineticsChebyshev,
    NetworkKineticsPlog,
    NetworkKineticsPoint,
    NetworkSolve,
    NetworkSolveBathGas,
    NetworkSolveChannelBarrier,
    NetworkSolveChannelTreatment,
    NetworkSolveEnergyTransfer,
    NetworkSolveSourceCalculation,
    NetworkSolveStateEnergy,
    NetworkSolveStateEnergySource,
    NetworkSolveTransport,
    NetworkState,
    NetworkStateParticipant,
)
from app.db.models.reaction import ChemReaction, ReactionEntry
from app.db.models.record_review import RecordReview
from app.db.models.software import Software, SoftwareRelease
from app.db.models.species import Species, SpeciesEntry
from app.db.models.transition_state import TransitionStateEntry
from app.db.models.transport import Transport
from app.db.models.workflow import WorkflowTool, WorkflowToolRelease
from app.schemas.reads.scientific_common import (
    LevelOfTheorySummary,
    LiteratureSummary,
    RecordReviewBadge,
    SoftwareReleaseSummary,
    WorkflowToolReleaseSummary,
)
from app.schemas.reads.scientific_network import (
    AvailableNetworkSections,
    AvailableNetworkSolveSections,
    NetworkChannelMicroreactionSummary,
    NetworkChannelSummary,
    NetworkContextSummary,
    NetworkCoreBlock,
    NetworkEvidenceSummary,
    NetworkKineticsSummary,
    NetworkReactionSummary,
    NetworkReviewEntry,
    NetworkSolveBathGasSummary,
    NetworkSolveChannelBarrierSummary,
    NetworkSolveChannelTreatmentSummary,
    NetworkSolveCollisionParameterSummary,
    NetworkSolveCoreBlock,
    NetworkSolveEnergyTransferSummary,
    NetworkSolveEvidenceSummary,
    NetworkSolveStateEnergySourceSummary,
    NetworkSolveStateEnergySummary,
    NetworkSolveSummary,
    NetworkSourceCalculationSummary,
    NetworkSpeciesSummary,
    NetworkStateSummary,
    RequestEcho,
    ScientificNetworkDetailResponse,
    ScientificNetworkRecord,
    ScientificNetworkSolveDetailResponse,
    ScientificNetworkSolveRecord,
)
from app.services.deposit_warnings import deposit_warning_envelope
from app.services.scientific_read import reference_tier
from app.services.scientific_read.catalogue_names import catalogue_names
from app.services.scientific_read.common import (
    attach_rests_on,
    cited_input_predicate,
    fetch_review_badges,
    ids_withheld_as_evidence,
    linked_evidence_predicate,
    review_summary,
    shown_predicate,
    validate_includes,
    where_visible,
)
from app.services.scientific_read.composite_binding import (
    composite_scheme_summaries,
)
from app.services.scientific_read.handles import (
    resolve_network_handle,
    resolve_network_solve_handle,
)
from app.services.scientific_read.internal_ids import (
    filter_internal_ids_from_resolved,
)
from app.services.scientific_read.network_channel_chemistry import (
    build_network_state_composition,
)
from app.services.scientific_read.network_declarations import solve_declarations, solve_determinations
from app.services.scientific_read.species_identity import (
    ENTRY_FACET_COLUMNS,
    STEREO_DISPLAY,
    entry_facets_of,
    species_entry_label_for,
)

_LEGAL_INCLUDE_TOKENS: set[str] = {
    "species",
    "reactions",
    "states",
    "channels",
    "solves",
    "kinetics",
    "source_calculations",
    "review",
    "internal_ids",
    "all",
}
_INTERNAL_INCLUDE_TOKENS: set[str] = {"internal_ids"}


# ---------------------------------------------------------------------------
# Detail
# ---------------------------------------------------------------------------


def get_network(
    session: Session,
    *,
    network_handle: str,
    include: list[str] | None = None,
) -> ScientificNetworkDetailResponse:
    """Resolve a network handle and return its scientific projection."""
    includes = validate_includes(
        include or [],
        _LEGAL_INCLUDE_TOKENS,
        "/scientific/networks/{network_ref_or_id}",
        internal_tokens=_INTERNAL_INCLUDE_TOKENS,
    )
    includes = filter_internal_ids_from_resolved(includes)

    network_id = resolve_network_handle(session, network_handle)
    n = session.get(Network, network_id)
    if n is None:  # pragma: no cover — defended by resolver 404
        raise not_found("network", row_id=network_id, code="handle_not_found")

    badge = _load_review_badge(session, n.id)
    record = build_network_record(
        session, n=n, badge=badge, includes=includes, detail=True
    )
    return ScientificNetworkDetailResponse(
        request=RequestEcho(include=sorted(includes)),
        review_summary=review_summary([badge]),
        record=record,
        **deposit_warning_envelope(session, SubmissionRecordType.network, {n.id: n.public_ref}),
    )


# ---------------------------------------------------------------------------
# Shared per-record builder (reused by search)
# ---------------------------------------------------------------------------


def build_network_record(
    session: Session,
    *,
    n: Network,
    badge: RecordReviewBadge,
    includes: set[str],
    detail: bool = False,
) -> ScientificNetworkRecord:
    """Project one Network row into the public scientific record shape.

    ``detail`` is True for the network's own detail read. Its solves (and the counts, envelope and kinetics flags that rest
    on them) are then embedded records of a served page: under ``curated`` they are shown badged unless rejected or
    deprecated, and the counts agree with the list the page returns. A search row keeps the record floor.
    """
    # --- bulk-load counts + envelope -------------------------------------
    species_count = _count(
        session, NetworkSpecies, NetworkSpecies.network_id == n.id
    )
    reaction_count = _count(
        session, NetworkReaction, NetworkReaction.network_id == n.id
    )
    state_count = _count(
        session, NetworkState, NetworkState.network_id == n.id
    )
    channel_count = _count(
        session, NetworkChannel, NetworkChannel.network_id == n.id
    )
    # Counts, the envelope and the kinetics flags rest on the solves the page shows (the evidence rule
    # on a served detail, the record floor on a search row).
    solve_rows = session.scalars(
        where_visible(
            select(NetworkSolve).where(NetworkSolve.network_id == n.id),
            shown_predicate(NetworkSolve.id, SubmissionRecordType.network_solve, detail=detail),
        ).order_by(NetworkSolve.id.asc())
    ).all()
    solve_count = len(solve_rows)
    solve_ids = [s.id for s in solve_rows]
    if reference_tier.wall_active(SubmissionRecordType.network_solve):
        # The solves the wall leaves out of these counts, for the request echo; they are listed by the network-solves search.
        reference_tier.record_reference_count(
            reference_tier.reference_count_sql(
                session,
                record_type=SubmissionRecordType.network_solve,
                ids=select(NetworkSolve.id).where(NetworkSolve.network_id == n.id),
                statuses=reference_tier.count_statuses(include_rejected=False, include_deprecated=False),
            ),
            scope=("network", n.id),
        )
    kinetics_count = (
        int(
            session.scalar(
                select(func.count())
                .select_from(NetworkKinetics)
                .where(NetworkKinetics.solve_id.in_(solve_ids))
            )
            or 0
        )
        if solve_ids
        else 0
    )
    source_calculation_count = (
        int(
            session.scalar(
                where_visible(
                    select(func.count())
                    .select_from(NetworkSolveSourceCalculation)
                    .where(NetworkSolveSourceCalculation.solve_id.in_(solve_ids)),
                    linked_evidence_predicate(
                        NetworkSolveSourceCalculation.calculation_id, SubmissionRecordType.calculation
                    ),
                )
            )
            or 0
        )
        if solve_ids
        else 0
    )

    has_cheb, has_plog, has_point = _kinetics_kind_presence(
        session, solve_ids
    )

    # Solve-level T/P envelope union (cheap MIN/MAX aggregate).
    if solve_rows:
        tmins = [s.tmin_k for s in solve_rows if s.tmin_k is not None]
        tmaxs = [s.tmax_k for s in solve_rows if s.tmax_k is not None]
        pmins = [s.pmin_bar for s in solve_rows if s.pmin_bar is not None]
        pmaxs = [s.pmax_bar for s in solve_rows if s.pmax_bar is not None]
        solve_tmin = min(tmins) if tmins else None
        solve_tmax = max(tmaxs) if tmaxs else None
        solve_pmin = min(pmins) if pmins else None
        solve_pmax = max(pmaxs) if pmaxs else None
    else:
        solve_tmin = solve_tmax = solve_pmin = solve_pmax = None

    evidence = NetworkEvidenceSummary(
        species_count=species_count,
        reaction_count=reaction_count,
        state_count=state_count,
        channel_count=channel_count,
        solve_count=solve_count,
        kinetics_count=kinetics_count,
        source_calculation_count=source_calculation_count,
        has_chebyshev=has_cheb,
        has_plog=has_plog,
        has_point_kinetics=has_point,
    )
    available = AvailableNetworkSections(
        has_species=species_count > 0,
        has_reactions=reaction_count > 0,
        has_states=state_count > 0,
        has_channels=channel_count > 0,
        has_solves=solve_count > 0,
        has_kinetics=kinetics_count > 0,
        has_source_calculations=source_calculation_count > 0,
        has_review=_exists_review_for(
            session, SubmissionRecordType.network, n.id
        ),
    )

    core = NetworkCoreBlock(
        network_id=n.id,
        network_ref=n.public_ref,
        name=n.name,
        description=n.description,
        surface_key=n.surface_key,
        solve_temperature_min_k=solve_tmin,
        solve_temperature_max_k=solve_tmax,
        solve_pressure_min_bar=solve_pmin,
        solve_pressure_max_bar=solve_pmax,
        created_at=n.created_at,
        review=badge,
    )

    sw_summary = _build_software_summary(session, n.software_release_id)
    wf_summary = _build_workflow_summary(session, n.workflow_tool_release_id)
    lit_summary = _build_literature_summary(session, n.literature_id)

    # --- conditional include blocks --------------------------------------
    species_block: list[NetworkSpeciesSummary] | None = None
    if "species" in includes:
        species_block = _build_species(session, n.id)

    reactions_block: list[NetworkReactionSummary] | None = None
    if "reactions" in includes:
        reactions_block = _build_reactions(session, n.id)

    states_block: list[NetworkStateSummary] | None = None
    if "states" in includes:
        states_block = _build_states(session, n.id)

    channels_block: list[NetworkChannelSummary] | None = None
    if "channels" in includes:
        channels_block = _build_channels(session, n.id, detail=detail)

    solves_block: list[NetworkSolveSummary] | None = None
    if "solves" in includes:
        solves_block = _build_solves(session, solve_rows)

    kinetics_block: list[NetworkKineticsSummary] | None = None
    if "kinetics" in includes:
        kinetics_block = _build_kinetics(session, solve_ids)

    sources_block: list[NetworkSourceCalculationSummary] | None = None
    if "source_calculations" in includes:
        sources_block = _build_source_calculations(session, solve_rows)

    review_block: list[NetworkReviewEntry] | None = None
    if "review" in includes:
        review_block = _build_review_history(session, n.id)

    return ScientificNetworkRecord(
        network=core,
        software_release=sw_summary,
        workflow_tool_release=wf_summary,
        literature=lit_summary,
        evidence_summary=evidence,
        available_sections=available,
        species=species_block,
        reactions=reactions_block,
        states=states_block,
        channels=channels_block,
        solves=solves_block,
        kinetics=kinetics_block,
        source_calculations=sources_block,
        review_history=review_block,
    )


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _count(session: Session, model_cls, where) -> int:
    return int(
        session.scalar(
            select(func.count()).select_from(model_cls).where(where)
        )
        or 0
    )


def _exists_review_for(
    session: Session, record_type: SubmissionRecordType, record_id: int
) -> bool:
    return bool(
        session.scalar(
            select(
                exists().where(
                    and_(
                        RecordReview.record_type == record_type,
                        RecordReview.record_id == record_id,
                    )
                )
            )
        )
    )


def _kinetics_kind_presence(
    session: Session, solve_ids: list[int]
) -> tuple[bool, bool, bool]:
    if not solve_ids:
        return False, False, False
    rows = session.execute(
        select(NetworkKinetics.model_kind, func.count(NetworkKinetics.id))
        .where(NetworkKinetics.solve_id.in_(solve_ids))
        .group_by(NetworkKinetics.model_kind)
    ).all()
    by_kind = {r[0]: r[1] for r in rows}
    return (
        by_kind.get(NetworkKineticsModelKind.chebyshev, 0) > 0,
        by_kind.get(NetworkKineticsModelKind.plog, 0) > 0,
        by_kind.get(NetworkKineticsModelKind.tabulated, 0) > 0,
    )


# ---------------------------------------------------------------------------
# Provenance summaries
# ---------------------------------------------------------------------------


def _build_software_summary(
    session: Session, software_release_id: int | None
) -> SoftwareReleaseSummary | None:
    if software_release_id is None:
        return None
    row = session.execute(
        select(
            SoftwareRelease.id,
            SoftwareRelease.public_ref,
            SoftwareRelease.version,
            Software.name,
        )
        .join(Software, Software.id == SoftwareRelease.software_id)
        .where(SoftwareRelease.id == software_release_id)
    ).one_or_none()
    if row is None:
        return None
    return SoftwareReleaseSummary(
        software_release_id=row.id,
        software_release_ref=row.public_ref,
        software=row.name,
        version=row.version,
    )


def _build_workflow_summary(
    session: Session, workflow_tool_release_id: int | None
) -> WorkflowToolReleaseSummary | None:
    if workflow_tool_release_id is None:
        return None
    row = session.execute(
        select(
            WorkflowToolRelease.id,
            WorkflowToolRelease.public_ref,
            WorkflowToolRelease.version,
            WorkflowTool.name,
        )
        .join(
            WorkflowTool,
            WorkflowTool.id == WorkflowToolRelease.workflow_tool_id,
        )
        .where(WorkflowToolRelease.id == workflow_tool_release_id)
    ).one_or_none()
    if row is None:
        return None
    return WorkflowToolReleaseSummary(
        workflow_tool_release_id=row.id,
        workflow_tool_release_ref=row.public_ref,
        workflow_tool=row.name,
        version=row.version,
    )


def _build_literature_summary(
    session: Session, literature_id: int | None
) -> LiteratureSummary | None:
    if literature_id is None:
        return None
    lit = session.get(Literature, literature_id)
    if lit is None:
        return None
    return LiteratureSummary.from_row(lit)


# ---------------------------------------------------------------------------
# Include block builders
# ---------------------------------------------------------------------------


def _build_species(
    session: Session, network_id: int
) -> list[NetworkSpeciesSummary]:
    rows = session.execute(
        select(
            NetworkSpecies.species_entry_id,
            SpeciesEntry.public_ref.label("entry_ref"),
            Species.id.label("species_id"),
            Species.public_ref.label("species_ref"),
            Species.smiles,
            Species.inchi_key,
            NetworkSpecies.role,
            STEREO_DISPLAY.label("stereo_display"),
            SpeciesEntry.electronic_state_kind,
            SpeciesEntry.electronic_state_label,
            SpeciesEntry.term_symbol,
            SpeciesEntry.isotope_key,
            *ENTRY_FACET_COLUMNS,
        )
        .join(
            SpeciesEntry,
            SpeciesEntry.id == NetworkSpecies.species_entry_id,
        )
        .join(Species, Species.id == SpeciesEntry.species_id)
        .where(NetworkSpecies.network_id == network_id)
        .order_by(NetworkSpecies.role.asc(), NetworkSpecies.species_entry_id.asc())
    ).all()
    return [
        NetworkSpeciesSummary(
            species_entry_id=r.species_entry_id,
            species_entry_ref=r.entry_ref,
            species_entry_label=species_entry_label_for(r),
            **entry_facets_of(r),
            species_ref=r.species_ref,
            role=r.role,
            canonical_smiles=r.smiles,
            inchi_key=r.inchi_key,
        )
        for r in rows
    ]


def _build_reactions(
    session: Session, network_id: int
) -> list[NetworkReactionSummary]:
    rows = session.execute(
        select(
            ReactionEntry.id.label("entry_id"),
            ReactionEntry.public_ref.label("entry_ref"),
            ChemReaction.id.label("reaction_id"),
            ChemReaction.public_ref.label("reaction_ref"),
        )
        .join(
            NetworkReaction,
            NetworkReaction.reaction_entry_id == ReactionEntry.id,
        )
        .join(ChemReaction, ChemReaction.id == ReactionEntry.reaction_id)
        .where(NetworkReaction.network_id == network_id)
        .order_by(ReactionEntry.id.asc())
    ).all()
    return [
        NetworkReactionSummary(
            reaction_entry_id=r.entry_id,
            reaction_entry_ref=r.entry_ref,
            reaction_id=r.reaction_id,
            reaction_ref=r.reaction_ref,
        )
        for r in rows
    ]


def _build_states(
    session: Session, network_id: int
) -> list[NetworkStateSummary]:
    rows = session.scalars(
        select(NetworkState)
        .where(NetworkState.network_id == network_id)
        .order_by(NetworkState.id.asc())
    ).all()
    if not rows:
        return []
    counts_by_state = dict(
        session.execute(
            select(
                NetworkStateParticipant.state_id,
                func.count(NetworkStateParticipant.species_entry_id),
            )
            .where(
                NetworkStateParticipant.state_id.in_([s.id for s in rows])
            )
            .group_by(NetworkStateParticipant.state_id)
        ).all()
    )
    return [
        NetworkStateSummary(
            network_state_id=s.id,
            composition_hash=s.composition_hash,
            kind=s.kind,
            label=s.label,
            participant_count=int(counts_by_state.get(s.id, 0)),
            composition=build_network_state_composition(
                session,
                state_id=s.id,
                cap=max(1, int(settings.public_max_limit)),
                participant_count_total=int(counts_by_state.get(s.id, 0)),
            ),
        )
        for s in rows
    ]


def _build_channels(
    session: Session, network_id: int, *, detail: bool = False
) -> list[NetworkChannelSummary]:
    rows = session.scalars(
        select(NetworkChannel)
        .where(NetworkChannel.network_id == network_id)
        .order_by(NetworkChannel.id.asc())
    ).all()
    if not rows:
        return []
    # Outer-joined: a barrierless/variational path has no transition state
    # entry, and dropping those rows would silently hide a real pathway.
    microreaction_rows = session.execute(
        select(
            NetworkChannelMicroReaction.channel_id,
            ReactionEntry.public_ref.label("reaction_entry_ref"),
            TransitionStateEntry.public_ref.label("transition_state_entry_ref"),
        )
        .join(
            ReactionEntry,
            ReactionEntry.id == NetworkChannelMicroReaction.reaction_entry_id,
        )
        .outerjoin(
            TransitionStateEntry,
            TransitionStateEntry.id
            == NetworkChannelMicroReaction.transition_state_entry_id,
        )
        .where(NetworkChannelMicroReaction.channel_id.in_([r.id for r in rows]))
        .order_by(
            NetworkChannelMicroReaction.channel_id.asc(),
            NetworkChannelMicroReaction.reaction_entry_id.asc(),
            NetworkChannelMicroReaction.transition_state_entry_id.asc(),
        )
    ).all()
    microreactions_by_channel: dict[int, list[NetworkChannelMicroreactionSummary]] = {}
    for row in microreaction_rows:
        microreactions_by_channel.setdefault(row.channel_id, []).append(
            NetworkChannelMicroreactionSummary(
                reaction_entry_ref=row.reaction_entry_ref,
                transition_state_entry_ref=row.transition_state_entry_ref,
                path_kind=(
                    "saddle_point"
                    if row.transition_state_entry_ref is not None
                    else "barrierless"
                ),
            )
        )
    state_ids = {r.source_state_id for r in rows} | {
        r.sink_state_id for r in rows
    }
    state_hash_by_id = dict(
        session.execute(
            select(NetworkState.id, NetworkState.composition_hash).where(
                NetworkState.id.in_(state_ids)
            )
        ).all()
    )
    kinetics_by_channel = {
        cid: True
        for (cid,) in session.execute(
            where_visible(
                select(NetworkKinetics.channel_id).where(NetworkKinetics.channel_id.in_([r.id for r in rows])),
                shown_predicate(NetworkKinetics.solve_id, SubmissionRecordType.network_solve, detail=detail),
            ).distinct()
        ).all()
    }
    return [
        NetworkChannelSummary(
            network_channel_id=r.id,
            channel_key=r.channel_key,
            kind=r.kind,
            mechanism=r.mechanism,
            source_state_id=r.source_state_id,
            sink_state_id=r.sink_state_id,
            source_state_composition_hash=state_hash_by_id.get(
                r.source_state_id, ""
            ),
            sink_state_composition_hash=state_hash_by_id.get(
                r.sink_state_id, ""
            ),
            has_kinetics=bool(kinetics_by_channel.get(r.id, False)),
            microreactions=microreactions_by_channel.get(r.id, []),
        )
        for r in rows
    ]


def _build_solves(
    session: Session, solve_rows: list[NetworkSolve]
) -> list[NetworkSolveSummary]:
    if not solve_rows:
        return []
    solve_ids = [s.id for s in solve_rows]
    badges = fetch_review_badges(
        session,
        record_type=SubmissionRecordType.network_solve,
        record_ids=solve_ids,
    )
    bath_rows = session.execute(
        select(
            NetworkSolveBathGas.solve_id,
            NetworkSolveBathGas.species_entry_id,
            SpeciesEntry.public_ref,
            NetworkSolveBathGas.mole_fraction,
        )
        .join(
            SpeciesEntry,
            SpeciesEntry.id == NetworkSolveBathGas.species_entry_id,
        )
        .where(NetworkSolveBathGas.solve_id.in_(solve_ids))
        .order_by(
            NetworkSolveBathGas.solve_id.asc(),
            NetworkSolveBathGas.species_entry_id.asc(),
        )
    ).all()
    baths_by_solve: dict[int, list[NetworkSolveBathGasSummary]] = {}
    for r in bath_rows:
        baths_by_solve.setdefault(r.solve_id, []).append(
            NetworkSolveBathGasSummary(
                species_entry_id=r.species_entry_id,
                species_entry_ref=r.public_ref,
                mole_fraction=r.mole_fraction,
            )
        )
    et_counts = dict(
        session.execute(
            select(
                NetworkSolveEnergyTransfer.solve_id,
                func.count(NetworkSolveEnergyTransfer.id),
            )
            .where(NetworkSolveEnergyTransfer.solve_id.in_(solve_ids))
            .group_by(NetworkSolveEnergyTransfer.solve_id)
        ).all()
    )
    src_counts = dict(
        session.execute(
            where_visible(
                select(
                    NetworkSolveSourceCalculation.solve_id,
                    func.count(),
                ).where(NetworkSolveSourceCalculation.solve_id.in_(solve_ids)),
                linked_evidence_predicate(NetworkSolveSourceCalculation.calculation_id, SubmissionRecordType.calculation),
            ).group_by(NetworkSolveSourceCalculation.solve_id)
        ).all()
    )
    out: list[NetworkSolveSummary] = []
    for s in solve_rows:
        baths = baths_by_solve.get(s.id, [])
        out.append(
            NetworkSolveSummary(
                network_solve_id=s.id,
                network_solve_ref=s.public_ref,
                kind=s.kind,
                me_method=s.me_method,
                interpolation_model=s.interpolation_model,
                grain_size_cm_inv=s.grain_size_cm_inv,
                grain_count=s.grain_count,
                emax_kj_mol=s.emax_kj_mol,
                tmin_k=s.tmin_k,
                tmax_k=s.tmax_k,
                pmin_bar=s.pmin_bar,
                pmax_bar=s.pmax_bar,
                note=s.note,
                created_at=s.created_at,
                review=badges.get(
                    s.id,
                    RecordReviewBadge(status=RecordReviewStatus.not_reviewed),
                ),
                bath_gases=baths,
                bath_gas_count=len(baths),
                energy_transfer_count=int(et_counts.get(s.id, 0)),
                source_calculation_count=int(src_counts.get(s.id, 0)),
            )
        )
    return out


def _build_kinetics(
    session: Session, solve_ids: list[int]
) -> list[NetworkKineticsSummary]:
    if not solve_ids:
        return []
    rows = session.scalars(
        select(NetworkKinetics)
        .where(NetworkKinetics.solve_id.in_(solve_ids))
        .order_by(NetworkKinetics.id.asc())
    ).all()
    if not rows:
        return []
    kinetics_ids = [r.id for r in rows]
    channel_ids = {r.channel_id for r in rows}
    channel_state_hashes = _channel_state_hashes(session, channel_ids)
    # Solve ref + origin lookup. ``kind`` rides along on the query that was
    # already fetching the ref, so a consumer reading rates off the network
    # surface can tell a derived one from a transcribed one without also
    # requesting ``include=solves``.
    solve_rows = session.execute(
        select(NetworkSolve.id, NetworkSolve.public_ref, NetworkSolve.kind).where(
            NetworkSolve.id.in_(solve_ids)
        )
    ).all()
    solve_ref_by_id = {row.id: row.public_ref for row in solve_rows}
    solve_kind_by_id = {row.id: row.kind for row in solve_rows}
    # Cheb shapes.
    cheb_rows = session.execute(
        select(
            NetworkKineticsChebyshev.network_kinetics_id,
            NetworkKineticsChebyshev.n_temperature,
            NetworkKineticsChebyshev.n_pressure,
        ).where(
            NetworkKineticsChebyshev.network_kinetics_id.in_(kinetics_ids)
        )
    ).all()
    cheb_by_kid: dict[int, tuple[int, int]] = {
        r[0]: (r[1], r[2]) for r in cheb_rows
    }
    # plog counts.
    plog_counts = dict(
        session.execute(
            select(
                NetworkKineticsPlog.network_kinetics_id,
                func.count(),
            )
            .where(
                NetworkKineticsPlog.network_kinetics_id.in_(kinetics_ids)
            )
            .group_by(NetworkKineticsPlog.network_kinetics_id)
        ).all()
    )
    point_counts = dict(
        session.execute(
            select(
                NetworkKineticsPoint.network_kinetics_id,
                func.count(),
            )
            .where(
                NetworkKineticsPoint.network_kinetics_id.in_(kinetics_ids)
            )
            .group_by(NetworkKineticsPoint.network_kinetics_id)
        ).all()
    )
    out: list[NetworkKineticsSummary] = []
    for r in rows:
        src, sink = channel_state_hashes.get(
            r.channel_id, ("", "")
        )
        cheb_shape = None
        if r.id in cheb_by_kid:
            n_t, n_p = cheb_by_kid[r.id]
            cheb_shape = f"{n_t}x{n_p}"
        out.append(
            NetworkKineticsSummary(
                network_kinetics_id=r.id,
                network_channel_id=r.channel_id,
                network_solve_id=r.solve_id,
                network_solve_ref=solve_ref_by_id.get(r.solve_id),
                # Subscript, not ``.get(..., computed)``: these kinetics rows
                # were selected *by* ``solve_id.in_(solve_ids)``, so the key is
                # always present. A default here could only ever fabricate a
                # provenance claim out of a lookup miss that cannot happen
                network_solve_kind=solve_kind_by_id[r.solve_id],
                channel_source_composition_hash=src,
                channel_sink_composition_hash=sink,
                model_kind=r.model_kind,
                tmin_k=r.tmin_k,
                tmax_k=r.tmax_k,
                pmin_bar=r.pmin_bar,
                pmax_bar=r.pmax_bar,
                plog_entry_count=int(plog_counts.get(r.id, 0)) or None,
                point_count=int(point_counts.get(r.id, 0)) or None,
                chebyshev_shape=cheb_shape,
            )
        )
    return out


def _channel_state_hashes(
    session: Session, channel_ids: set[int]
) -> dict[int, tuple[str, str]]:
    if not channel_ids:
        return {}
    rows = session.execute(
        select(NetworkChannel).where(NetworkChannel.id.in_(channel_ids))
    ).scalars().all()
    state_ids = {r.source_state_id for r in rows} | {
        r.sink_state_id for r in rows
    }
    state_hash_by_id = dict(
        session.execute(
            select(NetworkState.id, NetworkState.composition_hash).where(
                NetworkState.id.in_(state_ids)
            )
        ).all()
    )
    return {
        r.id: (
            state_hash_by_id.get(r.source_state_id, ""),
            state_hash_by_id.get(r.sink_state_id, ""),
        )
        for r in rows
    }


def _build_source_calculations(
    session: Session, solve_rows: list[NetworkSolve]
) -> list[NetworkSourceCalculationSummary]:
    if not solve_rows:
        return []
    solve_ids = [s.id for s in solve_rows]
    solve_ref_by_id = {s.id: s.public_ref for s in solve_rows}
    rows = session.scalars(
        select(NetworkSolveSourceCalculation)
        .where(NetworkSolveSourceCalculation.solve_id.in_(solve_ids))
        .order_by(
            NetworkSolveSourceCalculation.solve_id.asc(),
            NetworkSolveSourceCalculation.role.asc(),
            NetworkSolveSourceCalculation.calculation_id.asc(),
        )
    ).all()
    if not rows:
        return []
    calc_ids = list({r.calculation_id for r in rows})
    calcs = session.scalars(
        select(Calculation).where(Calculation.id.in_(calc_ids))
    ).all()
    calc_by_id = {c.id: c for c in calcs}
    lot_by_id = _bulk_lot_summaries(
        session, {c.lot_id for c in calcs if c.lot_id is not None}
    )
    sw_by_id = _bulk_software_summaries(
        session,
        {c.software_release_id for c in calcs if c.software_release_id is not None},
    )
    wf_by_id = _bulk_workflow_summaries(
        session,
        {
            c.workflow_tool_release_id
            for c in calcs
            if c.workflow_tool_release_id is not None
        },
    )
    out: list[NetworkSourceCalculationSummary] = []
    for r in rows:
        calc = calc_by_id.get(r.calculation_id)
        if calc is None:  # pragma: no cover — race with delete
            continue
        out.append(
            NetworkSourceCalculationSummary(
                role=r.role,
                network_solve_id=r.solve_id,
                network_solve_ref=solve_ref_by_id.get(r.solve_id, ""),
                calculation_id=calc.id,
                calculation_ref=calc.public_ref,
                calculation_type=calc.type,
                level_of_theory=lot_by_id.get(calc.lot_id),
                software_release=sw_by_id.get(calc.software_release_id),
                workflow_tool_release=wf_by_id.get(
                    calc.workflow_tool_release_id
                ),
            )
        )
    return out


def _bulk_lot_summaries(
    session: Session, lot_ids: set[int]
) -> dict[int, LevelOfTheorySummary]:
    if not lot_ids:
        return {}
    rows = session.scalars(
        select(LevelOfTheory).where(LevelOfTheory.id.in_(lot_ids))
    ).all()
    schemes = composite_scheme_summaries(session, lot_ids)
    return {
        lot.id: LevelOfTheorySummary(
            level_of_theory_id=lot.id,
            level_of_theory_ref=lot.public_ref,
            method=lot.method,
            basis=lot.basis,
            method_name=catalogue_names(session).method_name(lot.method),
            basis_name=catalogue_names(session).basis_name(lot.basis),
            dispersion=lot.dispersion,
            solvent=lot.solvent,
            spin_treatment=lot.spin_treatment,
            core_treatment=lot.core_treatment,
            relativistic_hamiltonian=lot.relativistic_hamiltonian,
            pno_truncation=lot.pno_truncation,
            ri_approximation=lot.ri_approximation,
            aux_basis=lot.aux_basis,
            cabs_basis=lot.cabs_basis,
            solvent_model=lot.solvent_model,
            composite_scheme=schemes.get(lot.id),
        )
        for lot in rows
    }


def _bulk_software_summaries(
    session: Session, release_ids: set[int]
) -> dict[int, SoftwareReleaseSummary]:
    if not release_ids:
        return {}
    rows = session.execute(
        select(
            SoftwareRelease.id,
            SoftwareRelease.public_ref,
            SoftwareRelease.version,
            Software.name,
        )
        .join(Software, Software.id == SoftwareRelease.software_id)
        .where(SoftwareRelease.id.in_(release_ids))
    ).all()
    return {
        row.id: SoftwareReleaseSummary(
            software_release_id=row.id,
            software_release_ref=row.public_ref,
            software=row.name,
            version=row.version,
        )
        for row in rows
    }


def _bulk_workflow_summaries(
    session: Session, release_ids: set[int]
) -> dict[int, WorkflowToolReleaseSummary]:
    if not release_ids:
        return {}
    rows = session.execute(
        select(
            WorkflowToolRelease.id,
            WorkflowToolRelease.public_ref,
            WorkflowToolRelease.version,
            WorkflowTool.name,
        )
        .join(
            WorkflowTool,
            WorkflowTool.id == WorkflowToolRelease.workflow_tool_id,
        )
        .where(WorkflowToolRelease.id.in_(release_ids))
    ).all()
    return {
        row.id: WorkflowToolReleaseSummary(
            workflow_tool_release_id=row.id,
            workflow_tool_release_ref=row.public_ref,
            workflow_tool=row.name,
            version=row.version,
        )
        for row in rows
    }


# ---------------------------------------------------------------------------
# Review history + badge
# ---------------------------------------------------------------------------


def _build_review_history(
    session: Session, network_id: int
) -> list[NetworkReviewEntry]:
    rows = session.scalars(
        select(RecordReview)
        .where(
            RecordReview.record_type == SubmissionRecordType.network,
            RecordReview.record_id == network_id,
        )
        .order_by(RecordReview.reviewed_at.asc().nulls_last())
    ).all()
    return [
        NetworkReviewEntry(
            status=(
                row.status.value
                if hasattr(row.status, "value")
                else str(row.status)
            ),
            reviewed_at=row.reviewed_at,
            reviewed_by=row.reviewed_by,
            note=row.note,
        )
        for row in rows
    ]


def _load_review_badge(session: Session, network_id: int) -> RecordReviewBadge:
    badges = fetch_review_badges(
        session,
        record_type=SubmissionRecordType.network,
        record_ids=[network_id],
    )
    return badges.get(
        network_id, RecordReviewBadge(status=RecordReviewStatus.not_reviewed)
    )


__all__ = [
    "_INTERNAL_INCLUDE_TOKENS",
    "_LEGAL_INCLUDE_TOKENS",
    "_SOLVE_INTERNAL_INCLUDE_TOKENS",
    "_SOLVE_LEGAL_INCLUDE_TOKENS",
    "build_network_record",
    "build_network_solve_record",
    "get_network",
    "get_network_solve",
]


# ---------------------------------------------------------------------------
# Network-solve standalone detail
# ---------------------------------------------------------------------------


_SOLVE_LEGAL_INCLUDE_TOKENS: set[str] = {
    "bath_gas",
    "energy_transfer",
    "state_energies",
    "channel_barriers",
    "collision_parameters",
    "channel_treatments",
    "source_calculations",
    "kinetics",
    "review",
    "internal_ids",
    "all",
}
_SOLVE_INTERNAL_INCLUDE_TOKENS: set[str] = {"internal_ids"}


def get_network_solve(
    session: Session,
    *,
    network_solve_handle: str,
    include: list[str] | None = None,
    with_sources: bool = False,
) -> ScientificNetworkSolveDetailResponse:
    """Resolve a network-solve handle and return its scientific projection.

    Path-handle semantics match the rest of the scientific read API:

    - Integer string: SELECT by id.
    - Public ref ``nsolve_…``: SELECT by ``public_ref``.
    - Wrong prefix: 422 ``handle_type_mismatch``.
    - Malformed: 422 ``invalid_handle``.
    - Missing row: 404.

    Default response carries the solve core block + parent-network
    context + bounded evidence / available_sections summaries.
    Optional includes (``bath_gas`` / ``energy_transfer`` /
    ``source_calculations`` / ``kinetics`` / ``review``) expand the
    response. Kinetics under ``include=kinetics`` carries only shape
    metadata (chebyshev_shape / plog_entry_count / point_count) —
    coefficient payloads remain deferred until a
    ``/scientific/network-kinetics/{ref}`` endpoint ships.
    """
    includes = validate_includes(
        include or [],
        _SOLVE_LEGAL_INCLUDE_TOKENS,
        "/scientific/network-solves/{network_solve_ref_or_id}",
        internal_tokens=_SOLVE_INTERNAL_INCLUDE_TOKENS,
    )
    includes = filter_internal_ids_from_resolved(includes)

    solve_id = resolve_network_solve_handle(session, network_solve_handle)
    s = session.get(NetworkSolve, solve_id)
    if s is None:  # pragma: no cover — defended by resolver 404
        raise not_found("network_solve", row_id=solve_id, code="handle_not_found")

    badge = _load_solve_review_badge(session, s.id, with_sources=with_sources)
    record = build_network_solve_record(
        session, s=s, badge=badge, includes=includes, detail=True
    )
    return ScientificNetworkSolveDetailResponse(
        request=RequestEcho(include=sorted(includes)),
        review_summary=review_summary([badge]),
        record=record,
        **deposit_warning_envelope(
            session, SubmissionRecordType.network_solve, {s.id: s.public_ref}
        ),
    )


def build_network_solve_record(
    session: Session,
    *,
    s: NetworkSolve,
    badge: RecordReviewBadge,
    includes: set[str],
    detail: bool = False,
) -> ScientificNetworkSolveRecord:
    """Project one NetworkSolve row into the public scientific record shape.

    ``detail`` is True for the solve's own detail read. Under ``curated`` the transition-state entries it names (its channel
    barriers) are then embedded records of a served detail and follow the evidence rule: shown with their badge unless
    rejected or deprecated. A search row (``detail=False``) counts the barriers of
    the entries the record floor lists, as a list does.
    """
    barrier_entries_shown = _barrier_entry_visible(detail=detail)
    parent = session.get(Network, s.network_id)
    # The owner block is always built here; under ``profile=curated`` the ref guard blanks it when the
    # network is hidden (``NetworkContextSummary`` is a registered pointer and the field is nullable).
    network_ctx = NetworkContextSummary(
        network_id=parent.id if parent is not None else None,
        network_ref=parent.public_ref if parent is not None else "",
        name=parent.name if parent is not None else None,
        description=parent.description if parent is not None else None,
        surface_key=parent.surface_key if parent is not None else None,
    )

    # Cheap counts for evidence + available_sections.
    bath_gas_count = _count(
        session,
        NetworkSolveBathGas,
        NetworkSolveBathGas.solve_id == s.id,
    )
    energy_transfer_count = _count(
        session,
        NetworkSolveEnergyTransfer,
        NetworkSolveEnergyTransfer.solve_id == s.id,
    )
    state_energy_count = _count(
        session,
        NetworkSolveStateEnergy,
        NetworkSolveStateEnergy.solve_id == s.id,
    )
    channel_barrier_count = int(
        session.scalar(
            select(func.count())
            .select_from(NetworkSolveChannelBarrier)
            .where(NetworkSolveChannelBarrier.solve_id == s.id)
            .where(barrier_entries_shown)
        )
        or 0
    )
    collision_parameter_count = int(
        session.scalar(_collision_parameter_rows(s.id, select(func.count()))) or 0
    )
    channel_treatment_count = int(
        session.scalar(_channel_treatment_rows(s.id, select(func.count()), detail=detail)) or 0
    )
    source_calculation_count = int(
        session.scalar(
            where_visible(
                select(func.count())
                .select_from(NetworkSolveSourceCalculation)
                .where(NetworkSolveSourceCalculation.solve_id == s.id),
                linked_evidence_predicate(NetworkSolveSourceCalculation.calculation_id, SubmissionRecordType.calculation),
            )
        )
        or 0
    )
    kinetics_count = _count(
        session,
        NetworkKinetics,
        NetworkKinetics.solve_id == s.id,
    )
    has_cheb, has_plog, has_point = _kinetics_kind_presence(session, [s.id])

    core = NetworkSolveCoreBlock(
        network_solve_id=s.id,
        network_solve_ref=s.public_ref,
        kind=s.kind,
        me_method=s.me_method,
        interpolation_model=s.interpolation_model,
        grain_size_cm_inv=s.grain_size_cm_inv,
        grain_count=s.grain_count,
        emax_kj_mol=s.emax_kj_mol,
        tmin_k=s.tmin_k,
        tmax_k=s.tmax_k,
        pmin_bar=s.pmin_bar,
        pmax_bar=s.pmax_bar,
        **solve_declarations(session, s),
        determinations=solve_determinations(session, s.id),
        note=s.note,
        created_at=s.created_at,
        review=badge,
    )

    sw_summary = _build_software_summary(session, s.software_release_id)
    wf_summary = _build_workflow_summary(session, s.workflow_tool_release_id)
    lit_summary = _build_literature_summary(session, s.literature_id)

    evidence = NetworkSolveEvidenceSummary(
        bath_gas_count=bath_gas_count,
        energy_transfer_count=energy_transfer_count,
        state_energy_count=state_energy_count,
        source_calculation_count=source_calculation_count,
        kinetics_count=kinetics_count,
        has_chebyshev=has_cheb,
        has_plog=has_plog,
        has_point_kinetics=has_point,
    )
    available = AvailableNetworkSolveSections(
        has_bath_gas=bath_gas_count > 0,
        has_energy_transfer=energy_transfer_count > 0,
        has_state_energies=state_energy_count > 0,
        has_channel_barriers=channel_barrier_count > 0,
        has_collision_parameters=collision_parameter_count > 0,
        has_channel_treatments=channel_treatment_count > 0,
        has_source_calculations=source_calculation_count > 0,
        has_kinetics=kinetics_count > 0,
        has_review=_exists_review_for(
            session, SubmissionRecordType.network_solve, s.id
        ),
    )

    bath_gas_block: list[NetworkSolveBathGasSummary] | None = None
    if "bath_gas" in includes:
        bath_gas_block = _build_bath_gas_for_solve(session, s.id)

    et_block: list[NetworkSolveEnergyTransferSummary] | None = None
    if "energy_transfer" in includes:
        et_block = _build_energy_transfer_for_solve(session, s.id)

    state_energy_block: list[NetworkSolveStateEnergySummary] | None = None
    if "state_energies" in includes:
        state_energy_block = _build_state_energies_for_solve(session, s.id)

    channel_barrier_block: list[NetworkSolveChannelBarrierSummary] | None = None
    if "channel_barriers" in includes:
        channel_barrier_block = _build_channel_barriers_for_solve(session, s.id, detail=detail)

    collision_block: list[NetworkSolveCollisionParameterSummary] | None = None
    if "collision_parameters" in includes:
        collision_block = _build_collision_parameters_for_solve(session, s.id)

    treatment_block: list[NetworkSolveChannelTreatmentSummary] | None = None
    if "channel_treatments" in includes:
        treatment_block = _build_channel_treatments_for_solve(session, s.id, detail=detail)

    sources_block: list[NetworkSourceCalculationSummary] | None = None
    if "source_calculations" in includes:
        sources_block = _build_source_calculations(session, [s])

    kinetics_block: list[NetworkKineticsSummary] | None = None
    if "kinetics" in includes:
        kinetics_block = _build_kinetics(session, [s.id])

    review_block: list[NetworkReviewEntry] | None = None
    if "review" in includes:
        review_block = _build_solve_review_history(session, s.id)

    return ScientificNetworkSolveRecord(
        network_solve=core,
        network=network_ctx,
        software_release=sw_summary,
        workflow_tool_release=wf_summary,
        literature=lit_summary,
        evidence_summary=evidence,
        available_sections=available,
        bath_gas=bath_gas_block,
        energy_transfer=et_block,
        state_energies=state_energy_block,
        channel_barriers=channel_barrier_block,
        collision_parameters=collision_block,
        channel_treatments=treatment_block,
        source_calculations=sources_block,
        kinetics=kinetics_block,
        review_history=review_block,
    )


def _build_bath_gas_for_solve(
    session: Session, solve_id: int
) -> list[NetworkSolveBathGasSummary]:
    rows = session.execute(
        select(
            NetworkSolveBathGas.species_entry_id,
            SpeciesEntry.public_ref,
            NetworkSolveBathGas.mole_fraction,
        )
        .join(
            SpeciesEntry,
            SpeciesEntry.id == NetworkSolveBathGas.species_entry_id,
        )
        .where(NetworkSolveBathGas.solve_id == solve_id)
        .order_by(
            NetworkSolveBathGas.species_entry_id.asc(),
        )
    ).all()
    return [
        NetworkSolveBathGasSummary(
            species_entry_id=r.species_entry_id,
            species_entry_ref=r.public_ref,
            mole_fraction=r.mole_fraction,
        )
        for r in rows
    ]


def _build_energy_transfer_for_solve(
    session: Session, solve_id: int
) -> list[NetworkSolveEnergyTransferSummary]:
    rows = session.execute(
        select(
            NetworkSolveEnergyTransfer,
            NetworkState.composition_hash.label("state_composition_hash"),
            SpeciesEntry.public_ref.label("collider_species_entry_ref"),
        )
        .outerjoin(
            NetworkState,
            NetworkState.id == NetworkSolveEnergyTransfer.state_id,
        )
        .outerjoin(
            SpeciesEntry,
            SpeciesEntry.id == NetworkSolveEnergyTransfer.collider_species_entry_id,
        )
        .where(NetworkSolveEnergyTransfer.solve_id == solve_id)
        .order_by(NetworkSolveEnergyTransfer.id.asc())
    ).all()
    return [
        NetworkSolveEnergyTransferSummary(
            energy_transfer_id=row.NetworkSolveEnergyTransfer.id,
            scope=row.NetworkSolveEnergyTransfer.scope,
            state_composition_hash=row.state_composition_hash,
            collider_species_entry_ref=row.collider_species_entry_ref,
            model=row.NetworkSolveEnergyTransfer.model,
            alpha0_cm_inv=row.NetworkSolveEnergyTransfer.alpha0_cm_inv,
            t_exponent=row.NetworkSolveEnergyTransfer.t_exponent,
            t_ref_k=row.NetworkSolveEnergyTransfer.t_ref_k,
            note=row.NetworkSolveEnergyTransfer.note,
            scientific_origin=row.NetworkSolveEnergyTransfer.scientific_origin,
            literature=_build_literature_summary(session, row.NetworkSolveEnergyTransfer.literature_id),
        )
        for row in rows
    ]


def _build_state_energies_for_solve(
    session: Session, solve_id: int
) -> list[NetworkSolveStateEnergySummary]:
    rows = session.execute(
        select(NetworkSolveStateEnergy, NetworkState.composition_hash.label("state_composition_hash"))
        .join(NetworkState, NetworkState.id == NetworkSolveStateEnergy.state_id)
        .where(NetworkSolveStateEnergy.solve_id == solve_id)
        .order_by(NetworkState.composition_hash.asc())
    ).all()
    state_ids = [row.NetworkSolveStateEnergy.state_id for row in rows]

    # Every participant of each state: the denominator of ``partial_sources``, and the
    # species ref a source is listed under.
    participants_by_state: dict[int, dict[int, tuple[str, int]]] = {}
    if state_ids:
        for participant in session.execute(
            select(
                NetworkStateParticipant.state_id,
                NetworkStateParticipant.species_entry_id,
                NetworkStateParticipant.stoichiometry,
                SpeciesEntry.public_ref,
            )
            .join(SpeciesEntry, SpeciesEntry.id == NetworkStateParticipant.species_entry_id)
            .where(NetworkStateParticipant.state_id.in_(state_ids))
        ).all():
            participants_by_state.setdefault(participant.state_id, {})[
                participant.species_entry_id
            ] = (participant.public_ref, participant.stoichiometry)

    source_rows = session.execute(
        select(
            NetworkSolveStateEnergySource.state_id,
            NetworkSolveStateEnergySource.species_entry_id,
            NetworkSolveStateEnergySource.calculation_id,
            NetworkSolveStateEnergySource.zpe_calculation_id,
        )
        .where(NetworkSolveStateEnergySource.solve_id == solve_id)
        .order_by(
            NetworkSolveStateEnergySource.state_id,
            NetworkSolveStateEnergySource.species_entry_id,
        )
    ).all()

    # Calculations are read by id and judged by the evidence rule on those ids, never joined to ``record_review``: a join
    # condition holding the review test lets the planner build every visible calculation first. The older single slot is
    # masked here too, not left to the guard, which would leave ``partial_sources: true`` beside ``sources: []``.
    calculation_ids = {
        calculation_id
        for calculation_id in (
            *(row.NetworkSolveStateEnergy.source_calculation_id for row in rows),
            *(source.calculation_id for source in source_rows),
            *(source.zpe_calculation_id for source in source_rows),
        )
        if calculation_id is not None
    }
    shown_calculations: dict[int, tuple[str, int | None]] = {}
    if calculation_ids:
        withheld = ids_withheld_as_evidence(
            session, record_type=SubmissionRecordType.calculation, record_ids=calculation_ids
        )
        shown_calculations = {
            calculation.id: (calculation.public_ref, calculation.species_entry_id)
            for calculation in session.execute(
                select(Calculation.id, Calculation.public_ref, Calculation.species_entry_id).where(
                    Calculation.id.in_(calculation_ids - withheld)
                )
            )
        }

    listed_by_state: dict[int, list[tuple[int, str, str | None]]] = {}
    for source in source_rows:
        if source.calculation_id not in shown_calculations:
            continue
        zpe_ref = None
        if source.zpe_calculation_id in shown_calculations:
            zpe_ref = shown_calculations[source.zpe_calculation_id][0]
        if source.zpe_calculation_id is not None and zpe_ref is None:
            # The zero-point calculation is withheld: the source is withheld whole (a source without its zero-point
            # calculation would read as one that cited none).
            continue
        listed_by_state.setdefault(source.state_id, []).append(
            (source.species_entry_id, shown_calculations[source.calculation_id][0], zpe_ref)
        )

    summaries: list[NetworkSolveStateEnergySummary] = []
    for row in rows:
        energy = row.NetworkSolveStateEnergy
        source_calculation_ref, source_species_entry_id = shown_calculations.get(
            energy.source_calculation_id, (None, None)
        )
        participants = participants_by_state.get(energy.state_id, {})
        sources: list[NetworkSolveStateEnergySourceSummary] = []
        covered: set[int] = set()
        for species_entry_id, calculation_ref, zpe_calculation_ref in listed_by_state.get(energy.state_id, []):
            ref, stoichiometry = participants[species_entry_id]
            covered.add(species_entry_id)
            sources.append(
                NetworkSolveStateEnergySourceSummary(
                    species_entry_ref=ref,
                    stoichiometry=stoichiometry,
                    calculation_ref=calculation_ref,
                    zpe_calculation_ref=zpe_calculation_ref,
                )
            )
        if not sources and source_calculation_ref is not None:
            # The older single slot: it covers the participant whose calculation it is, and
            # nothing else. Read back as stored, never completed from another row.
            owner = source_species_entry_id
            if owner in participants:
                ref, stoichiometry = participants[owner]
                covered.add(owner)
                sources.append(
                    NetworkSolveStateEnergySourceSummary(
                        species_entry_ref=ref,
                        stoichiometry=stoichiometry,
                        calculation_ref=source_calculation_ref,
                    )
                )
            else:
                sources.append(NetworkSolveStateEnergySourceSummary(calculation_ref=source_calculation_ref))
        summaries.append(
            NetworkSolveStateEnergySummary(
                state_composition_hash=row.state_composition_hash,
                energy_kj_mol=energy.energy_kj_mol,
                energy_zero_convention=energy.energy_zero_convention,
                correction_convention=energy.correction_convention,
                convention_note=energy.convention_note,
                source_calculation_ref=source_calculation_ref,
                sources=sources,
                partial_sources=bool(sources) and len(covered) < len(participants),
                source_sum_comparison=energy.source_sum_comparison,
                source_sum_not_compared_reason=energy.source_sum_not_compared_reason,
                energy_precision_kj_mol=energy.energy_precision_kj_mol,
                zpe_scale_factor=energy.zpe_scale_factor,
            )
        )
    return summaries


def _barrier_entry_visible(*, detail: bool):
    """The channel-barrier rows whose transition-state entry is shown: the record floor for a list row, the evidence rule
    for the barriers embedded in a served solve detail."""
    visible = shown_predicate(
        NetworkSolveChannelBarrier.transition_state_entry_id, SubmissionRecordType.transition_state_entry, detail=detail
    )
    return True if visible is None else visible


def _build_channel_barriers_for_solve(
    session: Session, solve_id: int, *, detail: bool = False
) -> list[NetworkSolveChannelBarrierSummary]:
    rows = session.execute(
        select(
            NetworkSolveChannelBarrier,
            NetworkChannel.channel_key,
            ReactionEntry.public_ref.label("reaction_entry_ref"),
            TransitionStateEntry.public_ref.label("transition_state_entry_ref"),
            Calculation.public_ref.label("source_calculation_ref"),
        )
        .join(NetworkChannel, NetworkChannel.id == NetworkSolveChannelBarrier.channel_id)
        .join(ReactionEntry, ReactionEntry.id == NetworkSolveChannelBarrier.reaction_entry_id)
        .join(TransitionStateEntry, TransitionStateEntry.id == NetworkSolveChannelBarrier.transition_state_entry_id)
        .outerjoin(Calculation, Calculation.id == NetworkSolveChannelBarrier.source_calculation_id)
        .where(NetworkSolveChannelBarrier.solve_id == solve_id)
        .where(_barrier_entry_visible(detail=detail))
        .order_by(NetworkChannel.channel_key, ReactionEntry.public_ref, TransitionStateEntry.public_ref)
    ).all()
    return [
        NetworkSolveChannelBarrierSummary(
            channel_key=row.channel_key,
            reaction_entry_ref=row.reaction_entry_ref,
            transition_state_entry_ref=row.transition_state_entry_ref,
            forward_barrier_kj_mol=row.NetworkSolveChannelBarrier.forward_barrier_kj_mol,
            reverse_barrier_kj_mol=row.NetworkSolveChannelBarrier.reverse_barrier_kj_mol,
            energy_zero_convention=row.NetworkSolveChannelBarrier.energy_zero_convention,
            correction_convention=row.NetworkSolveChannelBarrier.correction_convention,
            convention_note=row.NetworkSolveChannelBarrier.convention_note,
            source_calculation_ref=row.source_calculation_ref,
        )
        for row in rows
    ]


def _collision_parameter_rows(solve_id: int, stmt):
    """``stmt`` over the solve's transport links the review floor leaves visible.

    The reference-tier wall does not apply: a cited record is an input the solve was run with, listed whatever its tier.
    """
    return where_visible(
        stmt.select_from(NetworkSolveTransport).where(NetworkSolveTransport.solve_id == solve_id),
        cited_input_predicate(NetworkSolveTransport.transport_id, SubmissionRecordType.transport),
    )


def _build_collision_parameters_for_solve(
    session: Session, solve_id: int
) -> list[NetworkSolveCollisionParameterSummary]:
    rows = session.execute(
        _collision_parameter_rows(
            solve_id,
            select(
                NetworkSolveTransport.transport_id,
                SpeciesEntry.public_ref.label("species_entry_ref"),
                Transport.public_ref.label("transport_ref"),
                Transport.sigma_angstrom,
                Transport.epsilon_over_k_k,
                Transport.scientific_origin,
                Transport.literature_id,
                Transport.note,
            ),
        )
        .join(SpeciesEntry, SpeciesEntry.id == NetworkSolveTransport.species_entry_id)
        .join(Transport, Transport.id == NetworkSolveTransport.transport_id)
        .order_by(SpeciesEntry.public_ref)
    ).all()
    badges = fetch_review_badges(
        session, record_type=SubmissionRecordType.transport, record_ids=[row.transport_id for row in rows]
    )
    return [
        NetworkSolveCollisionParameterSummary(
            species_entry_ref=row.species_entry_ref,
            transport_ref=row.transport_ref,
            sigma_angstrom=row.sigma_angstrom,
            epsilon_over_k_k=row.epsilon_over_k_k,
            tier="reference" if badges[row.transport_id].reference_tier else "scientific",
            scientific_origin=row.scientific_origin,
            literature=_build_literature_summary(session, row.literature_id),
            note=row.note,
            review=badges[row.transport_id],
        )
        for row in rows
    ]


def _channel_treatment_rows(solve_id: int, stmt, *, detail: bool):
    """``stmt`` over the solve's channel treatments.

    A path's transition-state entry is shown as a channel barrier's is: the record floor for a list row, the evidence
    rule for a served solve detail. A row whose cited kinetics record is withheld stays: the path is still treated.
    """
    stmt = (
        stmt.select_from(NetworkSolveChannelTreatment)
        .join(
            NetworkChannelMicroReaction,
            NetworkChannelMicroReaction.id == NetworkSolveChannelTreatment.channel_microreaction_id,
        )
        .where(NetworkSolveChannelTreatment.solve_id == solve_id)
    )
    entry_id = NetworkChannelMicroReaction.transition_state_entry_id
    entry_shown = shown_predicate(entry_id, SubmissionRecordType.transition_state_entry, detail=detail)
    return where_visible(stmt, None if entry_shown is None else or_(entry_id.is_(None), entry_shown))


def _build_channel_treatments_for_solve(
    session: Session, solve_id: int, *, detail: bool = False
) -> list[NetworkSolveChannelTreatmentSummary]:
    rows = session.execute(
        _channel_treatment_rows(
            solve_id,
            select(
                NetworkSolveChannelTreatment.treatment,
                NetworkChannel.channel_key,
                ReactionEntry.public_ref.label("reaction_entry_ref"),
                TransitionStateEntry.public_ref.label("transition_state_entry_ref"),
                NetworkSolveChannelTreatment.high_pressure_kinetics_id,
                Kinetics.public_ref.label("high_pressure_kinetics_ref"),
            ),
            detail=detail,
        )
        .join(NetworkChannel, NetworkChannel.id == NetworkChannelMicroReaction.channel_id)
        .join(ReactionEntry, ReactionEntry.id == NetworkChannelMicroReaction.reaction_entry_id)
        .outerjoin(
            TransitionStateEntry, TransitionStateEntry.id == NetworkChannelMicroReaction.transition_state_entry_id
        )
        .outerjoin(Kinetics, Kinetics.id == NetworkSolveChannelTreatment.high_pressure_kinetics_id)
        .order_by(NetworkChannel.channel_key, ReactionEntry.public_ref, TransitionStateEntry.public_ref)
    ).all()
    # A rejected or deprecated rate reads as null on a row that is kept; judged by id, not in the join condition.
    withheld_rates = ids_withheld_as_evidence(
        session,
        record_type=SubmissionRecordType.kinetics,
        record_ids={row.high_pressure_kinetics_id for row in rows if row.high_pressure_kinetics_id is not None},
    )
    return [
        NetworkSolveChannelTreatmentSummary(
            channel_key=row.channel_key,
            reaction_entry_ref=row.reaction_entry_ref,
            transition_state_entry_ref=row.transition_state_entry_ref,
            path_kind="barrierless" if row.transition_state_entry_ref is None else "saddle_point",
            treatment=row.treatment,
            high_pressure_kinetics_ref=(
                None if row.high_pressure_kinetics_id in withheld_rates else row.high_pressure_kinetics_ref
            ),
        )
        for row in rows
    ]


def _build_solve_review_history(
    session: Session, solve_id: int
) -> list[NetworkReviewEntry]:
    rows = session.scalars(
        select(RecordReview)
        .where(
            RecordReview.record_type == SubmissionRecordType.network_solve,
            RecordReview.record_id == solve_id,
        )
        .order_by(RecordReview.reviewed_at.asc().nulls_last())
    ).all()
    return [
        NetworkReviewEntry(
            status=(
                row.status.value
                if hasattr(row.status, "value")
                else str(row.status)
            ),
            reviewed_at=row.reviewed_at,
            reviewed_by=row.reviewed_by,
            note=row.note,
        )
        for row in rows
    ]


def _load_solve_review_badge(
    session: Session, solve_id: int, *, with_sources: bool = False
) -> RecordReviewBadge:
    badges = fetch_review_badges(
        session,
        record_type=SubmissionRecordType.network_solve,
        record_ids=[solve_id],
    )
    if with_sources:
        attach_rests_on(session, SubmissionRecordType.network_solve, badges)
    return badges.get(
        solve_id, RecordReviewBadge(status=RecordReviewStatus.not_reviewed)
    )
