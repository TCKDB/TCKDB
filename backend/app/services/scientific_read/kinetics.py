"""Service implementation for /api/v1/scientific/reaction-entries/{id}/kinetics.

Provenance keys are always present; TS-chain fields are populated
only for TS-backed records. Evidence completeness uses the L1 kinetics
checklist; TS-related predicates are ``False`` (not missing) for non-TS-backed
records and never gate validity. A record with a barrierless treatment has no
saddle point, so its checklist carries no TS-related predicate at all; a
scanned variational rate carries a path-point predicate instead.
"""

from __future__ import annotations

import logging
import math
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, aliased, selectinload
from tckdb_schemas.kinetics_declarations import (
    StoredKineticsApplicabilityDeclaration,
    StoredKineticsProtocolDeclaration,
)

from app.api.errors import not_found
from app.db.models.calculation import (
    Calculation,
    CalculationArtifact,
    CalculationDependency,
    CalculationGeometryValidation,
    CalculationInputGeometry,
    CalculationOutputGeometry,
    CalculationSCFStability,
)
from app.db.models.common import (
    CalculationDependencyRole,
    CalculationType,
    CoreTreatment,
    KineticsCalculationRole,
    KineticsDegeneracyConvention,
    KineticsModelKind,
    KineticsRepresentationRole,
    PnoTruncation,
    PressureContext,
    RateTreatment,
    RecordReviewStatus,
    RelativisticHamiltonian,
    RiApproximation,
    SCFStabilityStatus,
    SpinTreatment,
    SubmissionRecordType,
    ValidationStatus,
)
from app.db.models.kinetics import (
    Kinetics,
    KineticsArrheniusEntry,
    KineticsBarrierlessTreatment,
    KineticsBathGas,
    KineticsDetermination,
    KineticsInterpretationAssignment,
    KineticsSourceCalculation,
    KineticsTunnelingApplication,
)
from app.db.models.level_of_theory import LevelOfTheory
from app.db.models.literature import Literature
from app.db.models.network import Network
from app.db.models.network_pdep import NetworkChannel, NetworkKinetics
from app.db.models.reaction import ReactionEntry
from app.db.models.software import Software, SoftwareRelease
from app.db.models.species import ConformerAssignmentScheme, ConformerGroup, ConformerSelection, Species
from app.db.models.statmech import Statmech
from app.db.models.transition_state import TransitionState, TransitionStateEntry
from app.db.models.workflow import WorkflowTool, WorkflowToolRelease
from app.schemas.reads._method_family import echo_source_provenance
from app.schemas.reads.scientific_common import (
    CompositeEnergyVerification,
    CompositeSchemeSummary,
    EvidenceCompletenessBreakdown,
    LevelOfTheorySummary,
    LiteratureSummary,
    PathSearchSummary,
    SCFStabilitySummary,
    ScientificLevelsSummary,
    SelectionPolicy,
    SoftwareReleaseSummary,
    ValidationSummary,
    WorkflowToolReleaseSummary,
    browse_order,
    simple_selection_sort_key,
)
from app.schemas.reads.scientific_kinetics import (
    ArrheniusParameters,
    BarrierlessFileBlock,
    BarrierlessPathPointBlock,
    BarrierlessTreatmentBlock,
    ChebyshevBlock,
    FalloffBlock,
    KineticsBathGasBlock,
    KineticsDeterminationBlock,
    KineticsDeterminationTargetBlock,
    KineticsInterpretationAssignmentBlock,
    KineticsProvenance,
    KineticsReadRequest,
    KineticsRecord,
    KineticsTunnelingApplicationBlock,
    KineticsUncertainty,
    MultiArrheniusTerm,
    PlogEntryBlock,
    PlogTermBlock,
    PressureCoverage,
    ReactionPathDegeneracy,
    RequestEcho,
    ScientificReactionKineticsResponse,
    ThirdBodyEfficiencyBlock,
)
from app.services.calculation_levels import RoleCalcInfo, derive_levels, level_suppliers
from app.services.composite_verification import verify_composite_calculations
from app.services.deposit_warnings import deposit_warning_envelope
from app.services.evidence_basis import MIN_PATH_POINTS
from app.services.kinetics_plog_terms import plog_pressure_window, plog_terms_of
from app.services.reaction_orientation import rate_orientations
from app.services.scientific_read import reference_tier
from app.services.scientific_read.catalogue_names import catalogue_names
from app.services.scientific_read.common import (
    attach_rests_on,
    build_pagination,
    detail_visible_statuses,
    fetch_review_badges,
    ids_withheld_as_evidence,
    linked_evidence_predicate,
    reject_client_sort,
    review_summary,
    shown_in_list,
    shown_predicate,
    temperature_coverage,
    validate_includes,
    validate_pagination,
    validate_temperature_range,
    visible_statuses,
    where_visible,
    without_withdrawn,
)
from app.services.scientific_read.composite_annotations import (
    legacy_composite_shape,
    record_composite_verification,
)
from app.services.scientific_read.composite_binding import (
    composite_scheme_summaries,
)
from app.services.scientific_read.declared_levels import load_declared_energy_summaries
from app.services.scientific_read.handles import (
    NO_MATCH,
    reconcile_level_of_theory_pair,
)
from app.services.scientific_read.hidden_by_default import (
    hidden_by_default_from_badges,
    record_hidden_by_default,
)
from app.services.scientific_read.internal_ids import (
    filter_internal_ids_from_resolved,
)
from app.services.scientific_read.keyset import Paging
from app.services.scientific_read.reference_tier import count_reference_from_badges
from app.services.scientific_read.role_settings import level_software, make_level_plan
from app.services.scientific_read.supersession import fetch_supersession_notices
from app.services.scientific_read.trust_floor import evaluate_shown_kinetics
from app.services.selection_filters import filter_by_provenance, source_provenance_kwargs
from app.services.trust import (
    TrustFragment,
    build_trust_fragment,
)

logger = logging.getLogger(__name__)

_LEGAL_INCLUDE_TOKENS: set[str] = {
    "provenance",
    "calculations",
    "transition_states",
    "path_search",
    "irc",
    "review",
    "artifacts",
    "internal_ids",
    "all",
    "trust",
    "assessments",
    "interpretations",
}
_INTERNAL_INCLUDE_TOKENS: set[str] = {"internal_ids", "assessments"}


def _reaction_path_degeneracy(kinetics: Kinetics) -> ReactionPathDegeneracy | None:
    """Return explicit rate/degeneracy semantics without inferring legacy data."""
    if kinetics.degeneracy is None:
        return None
    includes: bool | None = None
    apply: bool | None = None
    if kinetics.degeneracy_convention is KineticsDegeneracyConvention.already_applied:
        includes, apply = True, False
    elif kinetics.degeneracy_convention is KineticsDegeneracyConvention.not_applied:
        includes, apply = False, True
    return ReactionPathDegeneracy(
        value=kinetics.degeneracy,
        convention=kinetics.degeneracy_convention,
        reported_rate_coefficient_includes_degeneracy=includes,
        apply_to_rate_coefficient=apply,
    )


_TRUST_EAGER_LOADS = (
    selectinload(Kinetics.barrierless_treatment),
    selectinload(Kinetics.artifacts),
    selectinload(Kinetics.reaction_entry).selectinload(
        ReactionEntry.structure_participants
    ),
    selectinload(Kinetics.source_calculations)
    .selectinload(KineticsSourceCalculation.calculation)
    .selectinload(Calculation.lot),
    selectinload(Kinetics.source_calculations)
    .selectinload(KineticsSourceCalculation.calculation)
    .selectinload(Calculation.software_release),
    selectinload(Kinetics.source_calculations)
    .selectinload(KineticsSourceCalculation.calculation)
    .selectinload(Calculation.workflow_tool_release),
    selectinload(Kinetics.source_calculations)
    .selectinload(KineticsSourceCalculation.calculation)
    .selectinload(Calculation.artifacts),
    selectinload(Kinetics.source_calculations)
    .selectinload(KineticsSourceCalculation.calculation)
    .selectinload(Calculation.sp_result),
    selectinload(Kinetics.source_calculations)
    .selectinload(KineticsSourceCalculation.calculation)
    .selectinload(Calculation.opt_result),
    selectinload(Kinetics.source_calculations)
    .selectinload(KineticsSourceCalculation.calculation)
    .selectinload(Calculation.freq_result),
    selectinload(Kinetics.source_calculations)
    .selectinload(KineticsSourceCalculation.calculation)
    .selectinload(Calculation.scan_result),
    selectinload(Kinetics.source_calculations)
    .selectinload(KineticsSourceCalculation.calculation)
    .selectinload(Calculation.irc_result),
    selectinload(Kinetics.source_calculations)
    .selectinload(KineticsSourceCalculation.calculation)
    .selectinload(Calculation.path_search_result),
    selectinload(Kinetics.source_calculations)
    .selectinload(KineticsSourceCalculation.calculation)
    .selectinload(Calculation.geometry_validation),
    selectinload(Kinetics.source_calculations)
    .selectinload(KineticsSourceCalculation.calculation)
    .selectinload(Calculation.scf_stability),
    selectinload(Kinetics.source_calculations)
    .selectinload(KineticsSourceCalculation.calculation)
    .selectinload(Calculation.child_dependencies)
    .selectinload(CalculationDependency.parent_calculation)
    .selectinload(Calculation.geometry_validation),
    selectinload(Kinetics.source_calculations)
    .selectinload(KineticsSourceCalculation.calculation)
    .selectinload(Calculation.input_geometries)
    .selectinload(CalculationInputGeometry.geometry),
    selectinload(Kinetics.source_calculations)
    .selectinload(KineticsSourceCalculation.calculation)
    .selectinload(Calculation.output_geometries)
    .selectinload(CalculationOutputGeometry.geometry),
)

# Public seam for consumers that must load the same evidence graph before
# calling ``evaluate_loaded_kinetics``.
KINETICS_TRUST_EAGER_LOADS = _TRUST_EAGER_LOADS

# Pressure-dependent / third-body child collections are part of every
# kinetics record; eager-load them on the base
# query to avoid an N+1 over plog/chebyshev/falloff/third-body children.
_PDEP_EAGER_LOADS = (
    selectinload(Kinetics.barrierless_treatment).selectinload(KineticsBarrierlessTreatment.high_pressure_kinetics),
    selectinload(Kinetics.artifacts),
    selectinload(Kinetics.plog_entries),
    selectinload(Kinetics.chebyshev),
    selectinload(Kinetics.falloff),
    selectinload(Kinetics.third_body_efficiencies),
    selectinload(Kinetics.bath_gases).selectinload(KineticsBathGas.species_entry),
)

_DEFAULT_SORT_ECHO = browse_order("review_rank", "created_at", "id")

# Priority order for picking the one source calculation a record DISPLAYS as its primary. It decides no filter:
# ``level_of_theory_*`` and ``software`` match when ANY linked source calculation matches.
_PRIMARY_CALC_ROLE_PRIORITY = (
    KineticsCalculationRole.ts_energy,
    KineticsCalculationRole.fit_source,
    KineticsCalculationRole.freq,
)


def _pressure_coverage(
    kinetics: Kinetics,
    requested_pressure_bar: float,
) -> PressureCoverage | None:
    """Return applicability metadata, or ``None`` when incompatible.

    A finite request does not match a high-pressure-limit rate or an
    indeterminate pressure-dependent record.
    """
    if kinetics.pressure_context == PressureContext.high_p_limit:
        return None

    if kinetics.pressure_context == PressureContext.apparent_at_pressure:
        if kinetics.pressure_bar is None or not math.isclose(
            kinetics.pressure_bar,
            requested_pressure_bar,
            rel_tol=1.0e-9,
            abs_tol=1.0e-12,
        ):
            return None
        return PressureCoverage(
            requested_pressure_bar=requested_pressure_bar,
            basis="exact_pressure",
            record_pressure_bar=kinetics.pressure_bar,
        )

    if kinetics.model_kind in (KineticsModelKind.plog, KineticsModelKind.multi_plog):
        window = plog_pressure_window(kinetics.plog_entries)
        if window is None:
            return None
        pmin, pmax = window
        if not pmin <= requested_pressure_bar <= pmax:
            return None
        return PressureCoverage(
            requested_pressure_bar=requested_pressure_bar,
            basis="bounded_pressure_surface",
            record_pressure_min_bar=pmin,
            record_pressure_max_bar=pmax,
        )

    if kinetics.model_kind == KineticsModelKind.chebyshev:
        surface = kinetics.chebyshev
        if (
            surface is None
            or surface.pmin_bar is None
            or surface.pmax_bar is None
            or not surface.pmin_bar <= requested_pressure_bar <= surface.pmax_bar
        ):
            return None
        return PressureCoverage(
            requested_pressure_bar=requested_pressure_bar,
            basis="bounded_pressure_surface",
            record_pressure_min_bar=surface.pmin_bar,
            record_pressure_max_bar=surface.pmax_bar,
        )

    if kinetics.model_kind in {
        KineticsModelKind.lindemann,
        KineticsModelKind.troe,
        KineticsModelKind.sri,
    }:
        if kinetics.falloff is None:
            return None
        return PressureCoverage(
            requested_pressure_bar=requested_pressure_bar,
            basis="pressure_dependent_model",
        )

    if kinetics.is_third_body:
        return PressureCoverage(
            requested_pressure_bar=requested_pressure_bar,
            basis="pressure_dependent_model",
        )

    if kinetics.pressure_context == PressureContext.pressure_dependent:
        return None

    return PressureCoverage(
        requested_pressure_bar=requested_pressure_bar,
        basis="pressure_independent",
    )


def get_reaction_kinetics(
    session: Session,
    *,
    reaction_entry_id: int,
    request: KineticsReadRequest,
    detail: bool = False,
    with_sources: bool = False,
    withdrawn_ids: set[int] | None = None,
) -> ScientificReactionKineticsResponse:
    """Return kinetics records for a reaction entry, sorted by review status, then newest.

    ``detail`` is True when a served detail embeds these records (``/reaction-entries/{id}/full``): under ``curated``
    they are then shown with their badge unless rejected or deprecated, and
    so are the transition-state entries they name. The list route itself
    (``detail=False``) keeps the approved record floor.

    Order: review_rank ASC, created_at DESC, id DESC (the order the exports
    list records in). Coverage and evidence are reported per
    record but do not order them; ``coverage_temperature_min_k`` /
    ``coverage_temperature_max_k`` do not filter, they only fill ``temperature_coverage``.
    Every matching record is returned; the read never picks one.

    Filters apply shallow. Provenance keys are always present, with
    null TS-chain fields for non-TS-backed records. TS-related
    evidence checklist items are ``False`` for non-TS-backed records but do
    not gate visibility or order. A barrierless record's checklist leaves the
    TS-related items out, and a scanned variational rate gains a path-point item.

    :param session: SQLAlchemy session.
    :param reaction_entry_id: ``reaction_entry.id`` (not ``chem_reaction.id``).
    :param request: Parsed request model.
    :returns: ``ScientificReactionKineticsResponse`` Pydantic model.
    :raises NotFoundError: 404 when reaction_entry_id is unknown.
    :raises ValueError: 422 for sort/include/pagination/temperature validation.
    """
    reject_client_sort(request.sort)
    offset, limit = validate_pagination(request.offset, request.limit)
    paging = Paging(
        "/scientific/reaction-entries/{id}/kinetics",
        request,
        offset=offset,
        limit=limit,
        scope_extra={"reaction_entry_id": reaction_entry_id},
    )
    includes = validate_includes(
        request.include,
        _LEGAL_INCLUDE_TOKENS,
        "/scientific/reaction-entries/{id}/kinetics",
        internal_tokens=_INTERNAL_INCLUDE_TOKENS | {"trust"},
    )
    includes = filter_internal_ids_from_resolved(includes)
    validate_temperature_range(
        request.coverage_temperature_min_k,
        request.coverage_temperature_max_k,
        min_name="coverage_temperature_min_k",
        max_name="coverage_temperature_max_k",
    )

    entry = session.get(ReactionEntry, reaction_entry_id)
    if entry is None:
        raise not_found("reaction_entry", row_id=reaction_entry_id)
    reaction_entry_ref = entry.public_ref

    # Reconcile level_of_theory_id + level_of_theory_ref.
    lot_id_or_match = reconcile_level_of_theory_pair(
        session,
        id_value=request.level_of_theory_id,
        ref_value=request.level_of_theory_ref,
    )
    if lot_id_or_match is NO_MATCH:
        return _empty_response(
            reaction_entry_id, reaction_entry_ref, request, includes, offset, limit
        )
    effective_lot_id: int | None = lot_id_or_match  # type: ignore[assignment]

    # Load kinetics rows for this entry, applying simple column filters.
    stmt = select(Kinetics).where(Kinetics.reaction_entry_id == reaction_entry_id)
    stmt = stmt.options(*_PDEP_EAGER_LOADS)
    if "trust" in includes:
        stmt = stmt.options(*_TRUST_EAGER_LOADS)
    if request.model_kind is not None:
        stmt = stmt.where(Kinetics.model_kind == request.model_kind)
    if request.scientific_origin is not None:
        stmt = stmt.where(Kinetics.scientific_origin == request.scientific_origin)
    kinetics_rows: list[Kinetics] = list(session.scalars(stmt).all())

    if not kinetics_rows:
        return _empty_response(reaction_entry_id, reaction_entry_ref, request, includes, offset, limit)

    pressure_coverages: dict[int, PressureCoverage] = {}
    if request.pressure_bar is not None:
        for kinetics in kinetics_rows:
            coverage = _pressure_coverage(kinetics, request.pressure_bar)
            if coverage is not None:
                pressure_coverages[kinetics.id] = coverage
        kinetics_rows = [
            kinetics
            for kinetics in kinetics_rows
            if kinetics.id in pressure_coverages
        ]
    if not kinetics_rows:
        return _empty_response(reaction_entry_id, reaction_entry_ref, request, includes, offset, limit)

    # Bulk-load source calculations and dependent provenance.
    sources_by_kinetics = _load_source_calculations(
        session, [k.id for k in kinetics_rows]
    )
    # One source calculation has to match every supplied provenance field at once (level of theory, software, method,
    # basis, workflow tool, method family, DFT rung): a record never matches through two different calculations.
    # Evidence rule: a source calculation the profile withholds (rejected or deprecated under curated) contributes nothing to a match; an unreviewed one does. The record's own
    # LINK to it stays a fact of the record (the ref guard withholds the ref); what the calculation was run at is a fact
    # about the hidden record. There is no "primary" calculation for a filter.
    provenance = source_provenance_kwargs(request, level_of_theory_id=effective_lot_id)
    if provenance:
        kept = filter_by_provenance(
            session,
            {k.id: {sc.calculation_id for sc in sources_by_kinetics.get(k.id, [])} for k in kinetics_rows},
            **provenance,
        )
        kinetics_rows = [k for k in kinetics_rows if k.id in kept]
    if not kinetics_rows:
        return _empty_response(reaction_entry_id, reaction_entry_ref, request, includes, offset, limit)
    # What the evidence rule withholds among the remaining records' source calculations (one lookup, none without a floor).
    withheld_source_calc_ids = ids_withheld_as_evidence(
        session,
        record_type=SubmissionRecordType.calculation,
        record_ids={sc.calculation_id for k in kinetics_rows for sc in sources_by_kinetics.get(k.id, [])},
    )

    # Review badges + visibility filtering.
    badges = fetch_review_badges(
        session,
        record_type=SubmissionRecordType.kinetics,
        record_ids=[k.id for k in kinetics_rows],
    )
    visible = (detail_visible_statuses if detail else visible_statuses)(
        min_review_status=request.min_review_status,
        include_rejected=request.include_rejected,
        include_deprecated=request.include_deprecated,
    )
    record_hidden_by_default(
        hidden_by_default_from_badges(
            badges,
            [k.id for k in kinetics_rows],
            record_type=SubmissionRecordType.kinetics,
            include_rejected=request.include_rejected,
            include_deprecated=request.include_deprecated,
            min_review_status=request.min_review_status,
        ),
        scope=("kinetics", reaction_entry_id),
    )
    count_reference_from_badges(
        badges,
        [k.id for k in kinetics_rows],
        record_type=SubmissionRecordType.kinetics,
        include_rejected=request.include_rejected,
        include_deprecated=request.include_deprecated,
        min_review_status=request.min_review_status,
        scope=("kinetics", reaction_entry_id),
    )
    kinetics_rows = [k for k in kinetics_rows if shown_in_list(badges[k.id], visible, SubmissionRecordType.kinetics)]
    if not detail:
        kinetics_rows = without_withdrawn(
            session, SubmissionRecordType.kinetics, kinetics_rows, id_of=lambda k: k.id, known=withdrawn_ids
        )
    kinetics_rows = paging.snapshot(kinetics_rows, id_of=lambda k: k.id)
    if not kinetics_rows:
        return _empty_response(reaction_entry_id, reaction_entry_ref, request, includes, offset, limit)

    # Correction notices. Two queries for the whole visible candidate set,
    # exactly as the badges above are — never one chain walk per record.
    # Unconditional: a client must not have to ask whether the rate constant
    # it is about to cite has been replaced.
    supersessions = fetch_supersession_notices(
        session,
        record_type=SubmissionRecordType.kinetics,
        record_ids=[k.id for k in kinetics_rows],
    )

    # Bulk-load TS data for the entry to determine has_transition_state and
    # path-search/IRC chain reachability.
    ts_entry_ids = _ts_entry_ids_for_reaction(session, reaction_entry_id, detail=detail)
    ts_calc_types = _ts_calc_types_for_entries(session, ts_entry_ids)

    # Bulk-load source-calculation metadata used by provenance + checklist.
    all_source_calc_ids = {
        sc.calculation_id for srcs in sources_by_kinetics.values() for sc in srcs
    }
    calc_meta = _calc_metadata(session, all_source_calc_ids)
    # How far each cited composite energy has been checked: derived now,
    # in bulk for the whole entry.
    composite_verifications = verify_composite_calculations(
        session,
        [cid for cid, meta in calc_meta.items() if meta.type == CalculationType.composite],
    )
    geometry_validations = _geometry_validations(session, all_source_calc_ids)
    scf_stabilities = _scf_stabilities(session, all_source_calc_ids)
    calc_refs = _calc_refs(session, all_source_calc_ids)
    ts_entry_refs = _ts_entry_refs(session, ts_entry_ids)

    # Bulk-load lit / software / workflow tool referenced directly by the
    # kinetics rows.
    lit_summaries = _literature_summaries(
        session, {k.literature_id for k in kinetics_rows if k.literature_id}
    )
    sw_summaries = _software_release_summaries(
        session,
        {k.software_release_id for k in kinetics_rows if k.software_release_id},
    )
    wt_summaries = _workflow_tool_release_summaries(
        session,
        {
            k.workflow_tool_release_id
            for k in kinetics_rows
            if k.workflow_tool_release_id
        },
    )

    # Sum-of-Arrhenius terms + network-bridge public refs.
    arrhenius_terms = _arrhenius_terms(
        session,
        [
            k.id
            for k in kinetics_rows
            if k.model_kind == KineticsModelKind.multi_arrhenius
        ],
    )
    network_kinetics_refs = _network_kinetics_refs(
        session,
        {k.network_kinetics_id for k in kinetics_rows if k.network_kinetics_id},
    )

    determination_blocks = _determination_blocks(
        session, {k.determination_id for k in kinetics_rows if k.determination_id}
    )
    orientations = rate_orientations(session, kinetics_rows)

    # Resolve third-body collider species → public refs (batched to
    # avoid an N+1 over the eager-loaded third_body_efficiencies children).
    collider_refs = _species_refs(
        session,
        {
            tb.collider_species_id
            for k in kinetics_rows
            for tb in k.third_body_efficiencies
        },
    )

    # The depositor's declared energy level, bulk-loaded for the page. Only the record's
    # own stored declaration: never filled from a linked calculation or a sibling record.
    declared_energy_summaries = load_declared_energy_summaries(
        session,
        [
            level_id
            for k in kinetics_rows
            for level_id in (
                k.energy_level_of_theory_id,
                *(
                    (k.barrierless_treatment.sampling_level_of_theory_id, k.barrierless_treatment.correction_level_of_theory_id)
                    if k.barrierless_treatment is not None
                    else ()
                ),
            )
        ],
    )

    # Pass 1: build every record's provenance eagerly. This is needed
    # before ``levels`` can be computed for *any* record: a record rarely
    # cites an opt-typed calculation as a kinetics source (see
    # ``_build_kinetics_levels``'s docstring), so resolving ``geometry``
    # requires walking the ``freq_on``/``single_point_on`` parent-opt
    # dependency edge from whichever freq/sp *was* cited -- and that walk
    # is bulk-resolved once for every kinetics row below, not per record.
    provenance_by_kinetics: dict[int, KineticsProvenance] = {
        k.id: _build_provenance(
            kinetics=k,
            sources=sources_by_kinetics.get(k.id, []),
            calc_meta=calc_meta,
            calc_refs=calc_refs,
            ts_entry_refs=ts_entry_refs,
            geometry_validations=geometry_validations,
            scf_stabilities=scf_stabilities,
            lit_summaries=lit_summaries,
            sw_summaries=sw_summaries,
            wt_summaries=wt_summaries,
            network_kinetics_refs=network_kinetics_refs,
            hidden_calc_ids=withheld_source_calc_ids,
        )
        for k in kinetics_rows
    }

    cited_freq_ids = {
        p.ts_freq_calculation_id
        for p in provenance_by_kinetics.values()
        if p.ts_freq_calculation_id is not None
    }
    cited_sp_ids = {
        p.ts_sp_calculation_id
        for p in provenance_by_kinetics.values()
        if p.ts_sp_calculation_id is not None
    }
    opt_via_dependency = _resolve_ts_opt_via_dependency(
        session, freq_calc_ids=cited_freq_ids, sp_calc_ids=cited_sp_ids
    )
    # The resolved opt ids are new to ``calc_meta`` -- they were reached
    # via a dependency edge, never cited as a kinetics source calculation,
    # so the earlier bulk load (scoped to ``all_source_calc_ids``) never
    # saw them.
    missing_opt_meta_ids = set(opt_via_dependency.values()) - calc_meta.keys()
    if missing_opt_meta_ids:
        calc_meta.update(_calc_metadata(session, missing_opt_meta_ids))
    withheld_opt_ids = ids_withheld_as_evidence(
        session, record_type=SubmissionRecordType.calculation, record_ids=set(opt_via_dependency.values())
    )
    withheld_level_calc_ids = withheld_source_calc_ids | withheld_opt_ids

    # Pass 2: build per-record output.
    records: list[KineticsRecord] = []
    for k in kinetics_rows:
        sources = sources_by_kinetics.get(k.id, [])
        provenance = provenance_by_kinetics[k.id]

        coverage = temperature_coverage(
            requested_min=request.coverage_temperature_min_k,
            requested_max=request.coverage_temperature_max_k,
            record_min=k.tmin_k,
            record_max=k.tmax_k,
        )

        ts_opt_calc_id = provenance.ts_opt_calculation_id
        ts_sp_calc_id = provenance.ts_sp_calculation_id
        ts_freq_calc_id = provenance.ts_freq_calculation_id
        # NOTE: ts_freq_calc_id is not fed into the evidence breakdown
        # below (a known gap).
        # It IS fed into ``levels`` (see _build_kinetics_levels).

        # ``ts_opt_calc_id`` (a direct citation) is ``None`` unless a loose role
        # cites the rate's own optimisation — see ``_build_kinetics_levels``'s
        # docstring — so ``levels`` otherwise resolves the opt one hop further via
        # whichever of the cited freq/sp calculations has a recorded parent-opt
        # edge, preferring the freq-derived opt when both are present.
        levels_opt_calc_id = ts_opt_calc_id
        if levels_opt_calc_id is None and ts_freq_calc_id is not None:
            levels_opt_calc_id = opt_via_dependency.get(ts_freq_calc_id)
        if levels_opt_calc_id is None and ts_sp_calc_id is not None:
            levels_opt_calc_id = opt_via_dependency.get(ts_sp_calc_id)

        levels = _build_kinetics_levels(
            ts_opt_calc_id=levels_opt_calc_id,
            ts_freq_calc_id=ts_freq_calc_id,
            ts_energy_calc_ids=_ts_energy_calcs([(sc.role, sc.calculation_id) for sc in sources], calc_meta),
            calc_meta=calc_meta,
            composite_verifications=composite_verifications,
            withheld=withheld_level_calc_ids,
        )
        levels = _without_levels_from_withheld_calculations(
            levels,
            withheld=withheld_level_calc_ids,
            opt_calc_id=levels_opt_calc_id,
            freq_calc_id=ts_freq_calc_id,
            sp_calc_id=ts_sp_calc_id,
        )

        evidence = _evidence_breakdown(
            kinetics=k,
            sources=[sc for sc in sources if sc.calculation_id not in withheld_source_calc_ids],
            withheld_calc_ids=withheld_source_calc_ids,
            ts_entry_ids=ts_entry_ids,
            ts_calc_types=ts_calc_types,
            geometry_validations=geometry_validations,
            scf_stabilities=scf_stabilities,
            ts_opt_calc_id=ts_opt_calc_id,
            ts_sp_calc_id=ts_sp_calc_id,
        )

        declarations = _declaration_blocks(k, determination_blocks)

        records.append(
            KineticsRecord(
                kinetics_id=k.id,
                kinetics_ref=k.public_ref,
                created_at=k.created_at,
                scientific_origin=k.scientific_origin,
                model_kind=k.model_kind,
                direction=k.direction,
                rate_orientation=orientations[k.id],
                reversible=k.reversible,
                determination=declarations.determination,
                applicability=declarations.applicability,
                protocol=declarations.protocol,
                declaration_unreadable=declarations.unreadable,
                review=badges[k.id],
                supersession=supersessions.get(k.id),
                parameters=ArrheniusParameters(
                    A=k.a,
                    A_units=k.a_units,
                    n=k.n,
                    Ea_kj_mol=k.ea_kj_mol,
                    T0_k=k.t0_k,
                ),
                multi_arrhenius=arrhenius_terms.get(k.id),
                tunneling_model=k.tunneling_model,
                is_third_body=k.is_third_body,
                pressure_context=k.pressure_context,
                pressure_bar=k.pressure_bar,
                pressure_coverage=pressure_coverages.get(k.id),
                reaction_path_degeneracy=_reaction_path_degeneracy(k),
                interpretation_assignments=(
                    _interpretation_blocks(session, k.id)
                    if "interpretations" in includes else None
                ),
                tunneling_application=(
                    _tunneling_block(session, k.id)
                    if "interpretations" in includes else None
                ),
                plog_entries=_plog_blocks(k),
                plog_terms=_plog_term_blocks(k),
                chebyshev=_chebyshev_block(k),
                falloff=_falloff_block(k),
                third_body_efficiencies=_third_body_blocks(k, collider_refs),
                bath_gas=_bath_gas_blocks(k),
                barrierless=_barrierless_block(k, declared_energy_summaries, withheld_source_calc_ids),
                uncertainty=KineticsUncertainty(
                    A_uncertainty=k.a_uncertainty,
                    A_uncertainty_kind=k.a_uncertainty_kind,
                    n_uncertainty=k.n_uncertainty,
                    Ea_uncertainty_kj_mol=k.ea_uncertainty_kj_mol,
                ),
                temperature_coverage=coverage,
                evidence_completeness=evidence,
                levels=_with_declared_energy(levels, k, declared_energy_summaries),
                provenance=provenance,
                trust=(
                    build_kinetics_trust_fragment(
                        k,
                        review_status=badges[k.id].status,
                    )
                    if "trust" in includes
                    else None
                ),
            )
        )

    summary = review_summary(badges[k.id] for k in kinetics_rows)

    # Sort: review status, then newest,
    # then id -- the same order the exports list records in, so the read and
    # an export list the same record first. ``evidence_completeness`` and
    # ``temperature_coverage`` stay on each record as displayed fields but are
    # not ranking inputs: the checklist is mostly TS / calculation
    # traceability (an experimental record scores low by construction), and a
    # record with no range counts as "not covering" whenever a bound is
    # requested. ``coverage_temperature_min_k`` / ``coverage_temperature_max_k`` are not filters.
    created_at = {k.id: k.created_at for k in kinetics_rows}
    review_status_by_id = {k.id: badges[k.id].status for k in kinetics_rows}

    page = paging.window(
        records,
        key_of=lambda rec: simple_selection_sort_key(
            rec.kinetics_id,
            policy=SelectionPolicy.default,
            review_status_by_id=review_status_by_id,
            created_at_by_id=created_at,
        ),
    )
    returned = page.items
    if with_sources:
        attach_rests_on(session, SubmissionRecordType.kinetics, {rec.kinetics_id: rec.review for rec in returned})

    return ScientificReactionKineticsResponse(
        request=RequestEcho(
            filter=_filter_echo(request),
            sort=_DEFAULT_SORT_ECHO,
            include=sorted(includes),
            check_inputs=request.check_inputs,
        ),
        reaction_entry_id=reaction_entry_id,
        reaction_entry_ref=reaction_entry_ref,
        review_summary=summary,
        records=returned,
        **deposit_warning_envelope(
            session,
            SubmissionRecordType.kinetics,
            {r.kinetics_id: r.kinetics_ref for r in returned},
        ),
        pagination=build_pagination(
            offset=offset,
            limit=limit,
            returned=len(returned),
            total=page.total,
            page=page,
        ),
        **page.envelope(),
    )


def build_kinetics_trust_fragment(
    kinetics: Kinetics,
    review_status: RecordReviewStatus | None = None,
) -> TrustFragment:
    """Build the read-layer trust fragment for a kinetics record."""
    evaluation = evaluate_shown_kinetics(kinetics)
    return build_trust_fragment(evaluation, review_status=review_status)


def _interpretation_blocks(session: Session, kinetics_id: int) -> list[KineticsInterpretationAssignmentBlock]:
    rows = session.execute(
        select(
            KineticsInterpretationAssignment,
            Statmech.public_ref,
            TransitionStateEntry.public_ref,
            ConformerGroup.public_ref,
            ConformerSelection.selection_kind,
            ConformerAssignmentScheme.public_ref,
        )
        .join(Statmech, Statmech.id == KineticsInterpretationAssignment.statmech_id)
        .outerjoin(
            TransitionStateEntry,
            TransitionStateEntry.id == KineticsInterpretationAssignment.transition_state_entry_id,
        )
        .outerjoin(ConformerSelection, ConformerSelection.id == KineticsInterpretationAssignment.conformer_selection_id)
        .outerjoin(ConformerGroup, ConformerGroup.id == ConformerSelection.conformer_group_id)
        .outerjoin(ConformerAssignmentScheme, ConformerAssignmentScheme.id == ConformerSelection.assignment_scheme_id)
        .where(KineticsInterpretationAssignment.kinetics_id == kinetics_id)
        # ``subject_key`` is the tiebreaker, not decoration. The model states
        # that "a role alone is not unique for bimolecular or higher-molecularity
        # reactions", so ordering by role alone leaves two ``product`` rows tied
        # and lets the same GET return these blocks in different orders between
        # requests. Together the two columns are the primary key, so this is
        # total. ``_third_body_blocks`` documents the same requirement.
        .order_by(
            KineticsInterpretationAssignment.role,
            KineticsInterpretationAssignment.subject_key,
        )
    ).all()
    return [
        KineticsInterpretationAssignmentBlock(
            role=row[0].role, subject_key=row[0].subject_key, statmech_ref=row[1], transition_state_entry_ref=row[2],
            conformer_group_ref=row[3],
            conformer_selection_kind=(row[4].value if row[4] is not None else None),
            assignment_scheme_ref=row[5],
            ensemble_policy=row[0].ensemble_policy,
            standard_state_convention=row[0].standard_state_convention,
            degeneracy_interpretation=row[0].degeneracy_interpretation,
            convention_note=row[0].convention_note,
        )
        for row in rows
    ]


def _tunneling_block(session: Session, kinetics_id: int) -> KineticsTunnelingApplicationBlock | None:
    # Two artifacts hang off this row (the result and, for SCT, the path
    # integral) and each needs its own aliased artifact→calculation join.
    # Joining only the result artifact left every SCT field permanently null
    # even though the write path had persisted the id.
    result_artifact = aliased(CalculationArtifact)
    result_calculation = aliased(Calculation)
    sct_artifact = aliased(CalculationArtifact)
    sct_calculation = aliased(Calculation)
    source_calculation = aliased(Calculation)
    row = session.execute(
        select(
            KineticsTunnelingApplication,
            TransitionStateEntry.public_ref,
            result_calculation.public_ref,
            result_artifact.sha256,
            sct_calculation.public_ref,
            sct_artifact.sha256,
            source_calculation.public_ref,
        )
        .join(TransitionStateEntry, TransitionStateEntry.id == KineticsTunnelingApplication.transition_state_entry_id)
        .outerjoin(result_artifact, result_artifact.id == KineticsTunnelingApplication.result_artifact_id)
        .outerjoin(result_calculation, result_calculation.id == result_artifact.calculation_id)
        .outerjoin(sct_artifact, sct_artifact.id == KineticsTunnelingApplication.sct_path_integral_artifact_id)
        .outerjoin(sct_calculation, sct_calculation.id == sct_artifact.calculation_id)
        .outerjoin(source_calculation, source_calculation.id == KineticsTunnelingApplication.source_calculation_id)
        .where(KineticsTunnelingApplication.kinetics_id == kinetics_id)
    ).one_or_none()
    if row is None:
        return None
    (
        application,
        ts_ref,
        artifact_calculation_ref,
        artifact_sha256,
        sct_calculation_ref,
        sct_sha256,
        source_calculation_ref,
    ) = row
    return KineticsTunnelingApplicationBlock(
        model=application.model,
        model_identifier=application.model_identifier,
        transition_state_entry_ref=ts_ref,
        source_calculation_ref=source_calculation_ref,
        imaginary_frequency_cm1=application.imaginary_frequency_cm1,
        frequency_sign_convention=application.frequency_sign_convention,
        reactant_energy_kj_mol=application.reactant_energy_kj_mol,
        product_energy_kj_mol=application.product_energy_kj_mol,
        forward_barrier_kj_mol=application.forward_barrier_kj_mol,
        reverse_barrier_kj_mol=application.reverse_barrier_kj_mol,
        energy_zero_convention=application.energy_zero_convention,
        energy_correction_convention=application.energy_correction_convention,
        convention_note=application.convention_note,
        result_artifact_calculation_ref=artifact_calculation_ref,
        result_artifact_sha256=artifact_sha256,
        sct_path_integral_artifact_calculation_ref=sct_calculation_ref,
        sct_path_integral_artifact_sha256=sct_sha256,
    )


# ---------------------------------------------------------------------------
# Provenance + checklist
# ---------------------------------------------------------------------------


def _build_provenance(
    *,
    kinetics: Kinetics,
    sources: list[KineticsSourceCalculation],
    calc_meta: dict[int, "_CalcMeta"],
    calc_refs: dict[int, str],
    ts_entry_refs: dict[int, str],
    geometry_validations: dict[int, ValidationStatus],
    scf_stabilities: dict[int, SCFStabilityStatus],
    lit_summaries: dict[int, LiteratureSummary],
    sw_summaries: dict[int, SoftwareReleaseSummary],
    wt_summaries: dict[int, WorkflowToolReleaseSummary],
    network_kinetics_refs: dict[int, str],
    hidden_calc_ids: set[int] | None = None,
) -> KineticsProvenance:
    """Assemble a KineticsProvenance — every key always present, ``None`` if absent."""
    # The slots below describe the rate's transition state, chosen over every citation (a withheld one is dropped
    # afterwards, never replaced by a sibling).
    cited = [(sc.role, sc.calculation_id) for sc in sources]
    subject_ts = _rate_ts_entry_id(cited, calc_meta)
    ts_opt_calc_id = _ts_calc_of_type(cited, calc_meta, CalculationType.opt, ts_entry_id=subject_ts)
    ts_freq_calc_id = _ts_calc_of_type(
        cited, calc_meta, CalculationType.freq, ts_entry_id=subject_ts, own_role=KineticsCalculationRole.freq
    )
    ts_sp_calc_id = _ts_energy_calc(cited, calc_meta)

    path_search_calc = _ts_calc_of_type(cited, calc_meta, CalculationType.path_search, ts_entry_id=subject_ts)
    path_search_summary: PathSearchSummary | None = None
    if path_search_calc is not None:
        meta = calc_meta[path_search_calc]
        path_search_summary = PathSearchSummary(
            calculation_id=path_search_calc,
            calculation_ref=calc_refs.get(path_search_calc),
            method=_extract_path_method(meta),
            converged=None,  # not stored on Calculation directly
        )

    irc_calc = _ts_calc_of_type(
        cited, calc_meta, CalculationType.irc, ts_entry_id=subject_ts, own_role=KineticsCalculationRole.irc
    )
    irc_summary = (
        {
            "calculation_id": irc_calc,
            "calculation_ref": calc_refs.get(irc_calc),
            "type": "irc",
        }
        if irc_calc is not None
        else None
    )

    # The transition-state entry is traced through a source calculation the rule shows: a withheld source names none. The entry
    # is a record: ``ts_entry_refs`` holds only those that clear the record floor, so one that does not is named nowhere (and no
    # other entry is put in its place).
    transition_state_entry_id = _rate_ts_entry_id(
        [(sc.role, sc.calculation_id) for sc in sources if sc.calculation_id not in (hidden_calc_ids or ())],
        calc_meta,
    )

    primary_calc_id = _primary_calc_id(sources)
    if primary_calc_id in (hidden_calc_ids or ()):
        # What the withheld primary calculation ran at is a fact about that record; no other source is put in its place.
        primary_calc_id = None
    primary_lot = (
        _lot_summary_for_calc(calc_meta.get(primary_calc_id))
        if primary_calc_id is not None
        else None
    )
    primary_sw = (
        _software_summary_for_calc(calc_meta.get(primary_calc_id))
        if primary_calc_id is not None
        else None
    )

    geometry_validation: ValidationSummary | None = None
    if ts_opt_calc_id is not None:
        status = geometry_validations.get(ts_opt_calc_id)
        if status is not None:
            geometry_validation = ValidationSummary(
                status=status.value,
                calculation_id=ts_opt_calc_id,
                calculation_ref=calc_refs.get(ts_opt_calc_id),
            )
        else:
            geometry_validation = ValidationSummary(
                status="not_present",
                calculation_id=ts_opt_calc_id,
                calculation_ref=calc_refs.get(ts_opt_calc_id),
            )

    scf_stability: SCFStabilitySummary | None = None
    scf_target = ts_sp_calc_id if ts_sp_calc_id is not None else ts_opt_calc_id
    if scf_target is not None:
        status_scf = scf_stabilities.get(scf_target)
        if status_scf is not None:
            scf_stability = SCFStabilitySummary(
                status=status_scf.value,
                calculation_id=scf_target,
                calculation_ref=calc_refs.get(scf_target),
            )
        else:
            scf_stability = SCFStabilitySummary(
                status="not_present",
                calculation_id=scf_target,
                calculation_ref=calc_refs.get(scf_target),
            )

    return KineticsProvenance(
        transition_state_entry_id=transition_state_entry_id,
        transition_state_entry_ref=(
            ts_entry_refs.get(transition_state_entry_id)
            if transition_state_entry_id is not None
            else None
        ),
        ts_opt_calculation_id=ts_opt_calc_id,
        ts_opt_calculation_ref=calc_refs.get(ts_opt_calc_id) if ts_opt_calc_id is not None else None,
        ts_freq_calculation_id=ts_freq_calc_id,
        ts_freq_calculation_ref=calc_refs.get(ts_freq_calc_id) if ts_freq_calc_id is not None else None,
        ts_sp_calculation_id=ts_sp_calc_id,
        ts_sp_calculation_ref=calc_refs.get(ts_sp_calc_id) if ts_sp_calc_id is not None else None,
        path_search=path_search_summary,
        irc=irc_summary,
        primary_level_of_theory=primary_lot,
        primary_software=primary_sw,
        geometry_validation=geometry_validation,
        scf_stability=scf_stability,
        literature=lit_summaries.get(kinetics.literature_id) if kinetics.literature_id else None,
        software_release=(
            sw_summaries.get(kinetics.software_release_id)
            if kinetics.software_release_id
            else None
        ),
        workflow_tool_release=(
            wt_summaries.get(kinetics.workflow_tool_release_id)
            if kinetics.workflow_tool_release_id
            else None
        ),
        network_kinetics_id=kinetics.network_kinetics_id,
        network_kinetics_ref=(
            network_kinetics_refs.get(kinetics.network_kinetics_id)
            if kinetics.network_kinetics_id
            else None
        ),
    )


def _evidence_breakdown(
    *,
    kinetics: Kinetics,
    sources: list[KineticsSourceCalculation],
    ts_entry_ids: set[int],
    ts_calc_types: dict[int, set[CalculationType]],
    geometry_validations: dict[int, ValidationStatus],
    scf_stabilities: dict[int, SCFStabilityStatus],
    ts_opt_calc_id: int | None,
    ts_sp_calc_id: int | None,
    withheld_calc_ids: set[int] | frozenset[int] = frozenset(),
) -> EvidenceCompletenessBreakdown:
    """L1 kinetics checklist — endpoint-local, additive.

    A rate through a transition state has nine items. A barrierless rate has no saddle point, so the seven
    transition-state items are left out of its checklist (not scored false), and a scanned variational rate
    carries ``has_reaction_path_points`` in their place: at least ``MIN_PATH_POINTS`` distinct path ordinals among
    the points the read shows.
    """
    has_sources = len(sources) > 0
    has_ts_entry = bool(ts_entry_ids)

    source_roles = {sc.role for sc in sources}
    reachable_calc_types = set().union(*ts_calc_types.values()) if ts_calc_types else set()

    has_ts_opt = (
        KineticsCalculationRole.ts_energy in source_roles
        or CalculationType.opt in reachable_calc_types
    )
    has_ts_freq = (
        KineticsCalculationRole.freq in source_roles
        or CalculationType.freq in reachable_calc_types
    )
    has_ts_sp = (
        KineticsCalculationRole.ts_energy in source_roles
        or CalculationType.sp in reachable_calc_types
    )
    has_path_or_irc = (
        KineticsCalculationRole.irc in source_roles
        or CalculationType.path_search in reachable_calc_types
        or CalculationType.irc in reachable_calc_types
    )
    has_uncertainty = any(
        v is not None
        for v in (
            kinetics.a_uncertainty,
            kinetics.n_uncertainty,
            kinetics.ea_uncertainty_kj_mol,
        )
    )

    # The validation targets are chosen first, then a withheld one is dropped (never replaced by another calculation).
    has_geom_val = False
    if ts_opt_calc_id is not None and ts_opt_calc_id not in withheld_calc_ids:
        gv = geometry_validations.get(ts_opt_calc_id)
        has_geom_val = gv in {ValidationStatus.passed, ValidationStatus.warning}

    has_scf = False
    scf_target = ts_sp_calc_id if ts_sp_calc_id is not None else ts_opt_calc_id
    if scf_target is not None and scf_target not in withheld_calc_ids:
        s = scf_stabilities.get(scf_target)
        has_scf = s in {SCFStabilityStatus.stable, SCFStabilityStatus.stabilized}

    treatment = kinetics.barrierless_treatment
    if treatment is not None:
        checklist: dict[str, bool] = {"has_source_calculations": has_sources, "has_uncertainty": has_uncertainty}
        if treatment.method is RateTreatment.variational_tst_scan:
            shown_points = {sc.path_ordinal for sc in sources if sc.role is KineticsCalculationRole.reaction_path_point}
            checklist["has_reaction_path_points"] = len(shown_points) >= MIN_PATH_POINTS
        return EvidenceCompletenessBreakdown(score=sum(checklist.values()), max=len(checklist), checklist=checklist)

    checklist = {
        "has_source_calculations": has_sources,
        "has_transition_state_entry": has_ts_entry,
        "has_ts_opt_evidence": has_ts_opt,
        "has_ts_freq_evidence": has_ts_freq,
        "has_ts_sp_evidence": has_ts_sp,
        "has_path_search_or_irc_evidence": has_path_or_irc,
        "has_uncertainty": has_uncertainty,
        "has_geometry_validation": has_geom_val,
        "has_scf_stability": has_scf,
    }
    return EvidenceCompletenessBreakdown(
        score=sum(checklist.values()),
        max=len(checklist),
        checklist=checklist,
    )


# ---------------------------------------------------------------------------
# Bulk loaders / lookups
# ---------------------------------------------------------------------------


class _CalcMeta:
    """Lightweight container for calculation metadata used in provenance."""

    __slots__ = (
        "composite_scheme",
        "id",
        "lot_aux_basis",
        "lot_basis",
        "lot_basis_name",
        "lot_cabs_basis",
        "lot_core_treatment",
        "lot_dispersion",
        "lot_id",
        "lot_method",
        "lot_method_name",
        "lot_pno_truncation",
        "lot_ref",
        "lot_relativistic_hamiltonian",
        "lot_ri_approximation",
        "lot_solvent",
        "lot_solvent_model",
        "lot_spin_treatment",
        "parameters_json",
        "software_name",
        "software_release_id",
        "software_release_ref",
        "software_version",
        "transition_state_entry_id",
        "type",
    )

    def __init__(
        self,
        *,
        id: int,
        type: CalculationType,
        transition_state_entry_id: int | None,
        lot_id: int | None,
        lot_ref: str | None,
        lot_method: str | None,
        lot_basis: str | None,
        lot_dispersion: str | None,
        lot_solvent: str | None,
        software_release_id: int | None,
        software_release_ref: str | None,
        software_name: str | None,
        software_version: str | None,
        parameters_json: dict | None,
        composite_scheme: CompositeSchemeSummary | None = None,
        lot_core_treatment: CoreTreatment | None = None,
        lot_aux_basis: str | None = None,
        lot_cabs_basis: str | None = None,
        lot_solvent_model: str | None = None,
        lot_spin_treatment: SpinTreatment | None = None,
        lot_relativistic_hamiltonian: RelativisticHamiltonian | None = None,
        lot_pno_truncation: PnoTruncation | None = None,
        lot_ri_approximation: RiApproximation | None = None,
        lot_method_name: str | None = None,
        lot_basis_name: str | None = None,
    ):
        self.composite_scheme = composite_scheme
        self.id = id
        self.type = type
        self.transition_state_entry_id = transition_state_entry_id
        self.lot_id = lot_id
        self.lot_ref = lot_ref
        self.lot_method = lot_method
        self.lot_basis = lot_basis
        self.lot_method_name = lot_method_name
        self.lot_basis_name = lot_basis_name
        self.lot_dispersion = lot_dispersion
        self.lot_solvent = lot_solvent
        self.lot_core_treatment = lot_core_treatment
        self.lot_aux_basis = lot_aux_basis
        self.lot_cabs_basis = lot_cabs_basis
        self.lot_solvent_model = lot_solvent_model
        self.lot_spin_treatment = lot_spin_treatment
        self.lot_relativistic_hamiltonian = lot_relativistic_hamiltonian
        self.lot_pno_truncation = lot_pno_truncation
        self.lot_ri_approximation = lot_ri_approximation
        self.software_release_id = software_release_id
        self.software_release_ref = software_release_ref
        self.software_name = software_name
        self.software_version = software_version
        self.parameters_json = parameters_json


def _load_source_calculations(
    session: Session, kinetics_ids: list[int]
) -> dict[int, list[KineticsSourceCalculation]]:
    if not kinetics_ids:
        return {}
    rows = session.scalars(
        select(KineticsSourceCalculation)
        .where(KineticsSourceCalculation.kinetics_id.in_(kinetics_ids))
        .order_by(
            KineticsSourceCalculation.kinetics_id,
            KineticsSourceCalculation.role,
            KineticsSourceCalculation.calculation_id.desc(),
        )
    ).all()
    grouped: dict[int, list[KineticsSourceCalculation]] = {kid: [] for kid in kinetics_ids}
    for sc in rows:
        grouped[sc.kinetics_id].append(sc)
    return grouped


def _calc_metadata(
    session: Session, calc_ids: set[int]
) -> dict[int, _CalcMeta]:
    if not calc_ids:
        return {}
    rows = session.execute(
        select(
            Calculation.id,
            Calculation.type,
            Calculation.transition_state_entry_id,
            Calculation.lot_id,
            Calculation.parameters_json,
            LevelOfTheory.public_ref,
            LevelOfTheory.method,
            LevelOfTheory.basis,
            LevelOfTheory.dispersion,
            LevelOfTheory.solvent,
            Calculation.software_release_id,
            SoftwareRelease.public_ref,
            Software.name,
            SoftwareRelease.version,
            LevelOfTheory.core_treatment,
            LevelOfTheory.aux_basis,
            LevelOfTheory.cabs_basis,
            LevelOfTheory.solvent_model,
            LevelOfTheory.spin_treatment,
            LevelOfTheory.relativistic_hamiltonian,
            LevelOfTheory.pno_truncation,
            LevelOfTheory.ri_approximation,
        )
        .join(LevelOfTheory, LevelOfTheory.id == Calculation.lot_id, isouter=True)
        .join(
            SoftwareRelease,
            SoftwareRelease.id == Calculation.software_release_id,
            isouter=True,
        )
        .join(Software, Software.id == SoftwareRelease.software_id, isouter=True)
        .where(Calculation.id.in_(calc_ids))
    ).all()
    schemes = composite_scheme_summaries(session, [row[3] for row in rows])
    names = catalogue_names(session)
    return {
        row[0]: _CalcMeta(
            id=row[0],
            type=row[1],
            transition_state_entry_id=row[2],
            lot_id=row[3],
            parameters_json=row[4],
            lot_ref=row[5],
            lot_method=row[6],
            lot_basis=row[7],
            lot_method_name=names.method_name(row[6]),
            lot_basis_name=names.basis_name(row[7]),
            lot_dispersion=row[8],
            lot_solvent=row[9],
            software_release_id=row[10],
            software_release_ref=row[11],
            software_name=row[12],
            software_version=row[13],
            composite_scheme=schemes.get(row[3]),
            lot_core_treatment=row[14],
            lot_aux_basis=row[15],
            lot_cabs_basis=row[16],
            lot_solvent_model=row[17],
            lot_spin_treatment=row[18],
            lot_relativistic_hamiltonian=row[19],
            lot_pno_truncation=row[20],
            lot_ri_approximation=row[21],
        )
        for row in rows
    }


def _calc_refs(session: Session, calc_ids: set[int]) -> dict[int, str]:
    if not calc_ids:
        return {}
    rows = session.execute(
        select(Calculation.id, Calculation.public_ref).where(
            Calculation.id.in_(calc_ids)
        )
    ).all()
    return dict(rows)


def _ts_entry_refs(
    session: Session, ts_entry_ids: set[int]
) -> dict[int, str]:
    if not ts_entry_ids:
        return {}
    rows = session.execute(
        select(TransitionStateEntry.id, TransitionStateEntry.public_ref).where(
            TransitionStateEntry.id.in_(ts_entry_ids)
        )
    ).all()
    return dict(rows)


def _geometry_validations(
    session: Session, calc_ids: set[int]
) -> dict[int, ValidationStatus]:
    if not calc_ids:
        return {}
    rows = session.execute(
        select(
            CalculationGeometryValidation.calculation_id,
            CalculationGeometryValidation.validation_status,
        ).where(CalculationGeometryValidation.calculation_id.in_(calc_ids))
    ).all()
    return dict(rows)


def _scf_stabilities(
    session: Session, calc_ids: set[int]
) -> dict[int, SCFStabilityStatus]:
    if not calc_ids:
        return {}
    rows = session.execute(
        select(
            CalculationSCFStability.calculation_id,
            CalculationSCFStability.status,
        ).where(CalculationSCFStability.calculation_id.in_(calc_ids))
    ).all()
    return dict(rows)


def _ts_entry_ids_for_reaction(session: Session, reaction_entry_id: int, *, detail: bool = False) -> set[int]:
    # A transition-state ENTRY is a record: only the entries that clear the record floor count here, as in
    # ``/reactions/browse``; a served detail that embeds these records (``detail=True``) shows the entries it does not
    # withhold, badged (step 7, Q9). The calculations under a shown entry are evidence (see ``_ts_calc_types_for_entries``).
    rows = session.scalars(
        where_visible(
            select(TransitionStateEntry.id)
            .join(TransitionState, TransitionState.id == TransitionStateEntry.transition_state_id)
            .where(TransitionState.reaction_entry_id == reaction_entry_id),
            shown_predicate(TransitionStateEntry.id, SubmissionRecordType.transition_state_entry, detail=detail),
        )
    ).all()
    return set(rows)


def _ts_calc_types_for_entries(
    session: Session, ts_entry_ids: set[int]
) -> dict[int, set[CalculationType]]:
    if not ts_entry_ids:
        return {}
    rows = session.execute(
        where_visible(
            select(Calculation.transition_state_entry_id, Calculation.type).where(
                Calculation.transition_state_entry_id.in_(ts_entry_ids)
            ),
            # The evidence checklist counts the calculation types the evidence rule shows.
            linked_evidence_predicate(Calculation.id, SubmissionRecordType.calculation),
        )
    ).all()
    grouped: dict[int, set[CalculationType]] = defaultdict(set)
    for ts_entry_id, calc_type in rows:
        grouped[ts_entry_id].add(calc_type)
    return grouped


def _resolve_ts_opt_via_dependency(
    session: Session,
    *,
    freq_calc_ids: set[int],
    sp_calc_ids: set[int],
) -> dict[int, int]:
    """Map a cited ``freq``/``sp`` calculation id -> its parent ``opt`` id.

    The dedicated roles (``ts_energy``, ``freq``) take only a single point
    or a frequency calculation, so an optimisation reaches a rate only
    through the loose ``fit_source``/``master_equation`` roles. The direct
    citation behind ``ts_opt_calculation_id`` is therefore usually ``None``
    for a TS-backed record.

    The opt is not lost, though: a cited ``freq`` or ``sp`` calculation
    was itself computed *at* an optimized geometry, and that relationship
    is recorded as a ``calculation_dependency`` edge -- ``freq_on``
    (parent ``opt`` -> child ``freq``) or ``single_point_on`` (parent
    ``opt`` -> child ``sp``) -- at upload time, independent of whether
    the depositor also happened to cite the opt directly under a kinetics
    role. This walks that one hop for every cited freq/sp calculation in
    one bulk query, returning only the child ids that actually have such
    an edge (a citation with no recorded parent stays unresolved -- the
    caller falls back to ``None``, never guesses).

    Both ``freq_on`` and ``single_point_on`` enforce at most one parent
    per child (partial unique indexes on ``calculation_dependency``), so
    each id maps to exactly one opt when present.

    The parent is also required to actually be ``CalculationType.opt`` --
    the resolver does not simply trust the edge's role name. Nothing in
    the schema constrains what type a ``freq_on``/``single_point_on``
    parent carries; the invariant is upheld only by the upload-time
    validator (``app/services/calculation_resolution.py``). Checking it
    again here means a defect or a future relaxation in that validator
    degrades this resolver to "no match" rather than silently reporting
    a non-opt calculation's level of theory as ``levels.geometry``.
    """
    child_ids = freq_calc_ids | sp_calc_ids
    if not child_ids:
        return {}
    parent = aliased(Calculation)
    rows = session.execute(
        select(
            CalculationDependency.child_calculation_id,
            CalculationDependency.parent_calculation_id,
        )
        .join(parent, parent.id == CalculationDependency.parent_calculation_id)
        .where(
            CalculationDependency.child_calculation_id.in_(child_ids),
            CalculationDependency.dependency_role.in_(
                (
                    CalculationDependencyRole.freq_on,
                    CalculationDependencyRole.single_point_on,
                )
            ),
            parent.type == CalculationType.opt,
        )
    ).all()
    return dict(rows)


def _literature_summaries(
    session: Session, lit_ids: set[int]
) -> dict[int, LiteratureSummary]:
    if not lit_ids:
        return {}
    rows = session.scalars(select(Literature).where(Literature.id.in_(lit_ids))).all()
    return {
        lit.id: LiteratureSummary.from_row(lit)
        for lit in rows
    }


def _software_release_summaries(
    session: Session, release_ids: set[int]
) -> dict[int, SoftwareReleaseSummary]:
    if not release_ids:
        return {}
    rows = session.execute(
        select(
            SoftwareRelease.id,
            SoftwareRelease.public_ref,
            Software.name,
            SoftwareRelease.version,
        )
        .join(Software, Software.id == SoftwareRelease.software_id)
        .where(SoftwareRelease.id.in_(release_ids))
    ).all()
    return {
        rid: SoftwareReleaseSummary(
            software_release_id=rid,
            software_release_ref=ref,
            software=name,
            version=version,
        )
        for rid, ref, name, version in rows
    }


def _workflow_tool_release_summaries(
    session: Session, release_ids: set[int]
) -> dict[int, WorkflowToolReleaseSummary]:
    if not release_ids:
        return {}
    rows = session.execute(
        select(
            WorkflowToolRelease.id,
            WorkflowToolRelease.public_ref,
            WorkflowTool.name,
            WorkflowToolRelease.version,
        )
        .join(WorkflowTool, WorkflowTool.id == WorkflowToolRelease.workflow_tool_id)
        .where(WorkflowToolRelease.id.in_(release_ids))
    ).all()
    return {
        rid: WorkflowToolReleaseSummary(
            workflow_tool_release_id=rid,
            workflow_tool_release_ref=ref,
            workflow_tool=name,
            version=version,
        )
        for rid, ref, name, version in rows
    }


def _arrhenius_terms(
    session: Session, kinetics_ids: list[int]
) -> dict[int, list[MultiArrheniusTerm]]:
    """Load sum-of-Arrhenius terms for ``multi_arrhenius`` records."""
    if not kinetics_ids:
        return {}
    rows = session.scalars(
        select(KineticsArrheniusEntry)
        .where(KineticsArrheniusEntry.kinetics_id.in_(kinetics_ids))
        .order_by(
            KineticsArrheniusEntry.kinetics_id,
            KineticsArrheniusEntry.entry_index,
        )
    ).all()
    grouped: dict[int, list[MultiArrheniusTerm]] = defaultdict(list)
    for row in rows:
        grouped[row.kinetics_id].append(
            MultiArrheniusTerm(
                entry_index=row.entry_index,
                A=row.a,
                A_units=row.a_units,
                n=row.n,
                Ea_kj_mol=row.ea_kj_mol,
            )
        )
    return dict(grouped)


def _network_kinetics_refs(
    session: Session, network_kinetics_ids: set[int]
) -> dict[int, str]:
    """Public refs for linked ``network_kinetics`` counterparts."""
    if not network_kinetics_ids:
        return {}
    rows = session.execute(
        select(NetworkKinetics.id, NetworkKinetics.public_ref).where(
            NetworkKinetics.id.in_(network_kinetics_ids)
        )
    ).all()
    return dict(rows)


def _species_refs(session: Session, species_ids: set[int]) -> dict[int, str]:
    """Public refs for third-body collider species."""
    if not species_ids:
        return {}
    rows = session.execute(
        select(Species.id, Species.public_ref).where(Species.id.in_(species_ids))
    ).all()
    return dict(rows)


# ---------------------------------------------------------------------------
# Pressure-dependent / third-body read blocks
# ---------------------------------------------------------------------------


def _plog_entry_block(pe) -> PlogEntryBlock:
    return PlogEntryBlock(
        entry_index=pe.entry_index,
        pressure_bar=pe.pressure_bar,
        A=pe.a,
        A_units=pe.a_units,
        n=pe.n,
        Ea_kj_mol=pe.ea_kj_mol,
    )


def _plog_blocks(kinetics: Kinetics) -> list[PlogEntryBlock] | None:
    """The one PLOG table of a plain ``plog`` record, ordered by ``entry_index`` (ORM order_by).

    ``None`` for a ``multi_plog`` record: its entries belong to terms and are read by :func:`_plog_term_blocks`.
    """
    if kinetics.model_kind == KineticsModelKind.multi_plog or not kinetics.plog_entries:
        return None
    return [_plog_entry_block(pe) for pe in kinetics.plog_entries]


def _plog_term_blocks(kinetics: Kinetics) -> list[PlogTermBlock] | None:
    """The terms of a ``multi_plog`` record by ``term_index``, each with its entries by ``entry_index``."""
    if kinetics.model_kind != KineticsModelKind.multi_plog or not kinetics.plog_entries:
        return None
    return [
        PlogTermBlock(term_index=term_index, entries=[_plog_entry_block(pe) for pe in entries])
        for term_index, entries in plog_terms_of(kinetics.plog_entries)
    ]


def _chebyshev_block(kinetics: Kinetics) -> ChebyshevBlock | None:
    """Chebyshev k(T,P) surface, or ``None`` when absent."""
    cb = kinetics.chebyshev
    if cb is None:
        return None
    return ChebyshevBlock(
        n_temperature=cb.n_temperature,
        n_pressure=cb.n_pressure,
        tmin_k=cb.tmin_k,
        tmax_k=cb.tmax_k,
        pmin_bar=cb.pmin_bar,
        pmax_bar=cb.pmax_bar,
        coefficients=cb.coefficients,
    )


def _falloff_block(kinetics: Kinetics) -> FalloffBlock | None:
    """Falloff (low-P Arrhenius + broadening), or ``None`` when absent."""
    fo = kinetics.falloff
    if fo is None:
        return None
    return FalloffBlock(
        kind=kinetics.model_kind,
        low_A=fo.low_a,
        low_A_units=fo.low_a_units,
        low_n=fo.low_n,
        low_Ea_kj_mol=fo.low_ea_kj_mol,
        troe_alpha=fo.troe_alpha,
        troe_t3=fo.troe_t3,
        troe_t1=fo.troe_t1,
        troe_t2=fo.troe_t2,
        sri_a=fo.sri_a,
        sri_b=fo.sri_b,
        sri_c=fo.sri_c,
        sri_d=fo.sri_d,
        sri_e=fo.sri_e,
    )


@dataclass(frozen=True)
class _DeclarationBlocks:
    determination: KineticsDeterminationBlock | None = None
    applicability: StoredKineticsApplicabilityDeclaration | None = None
    protocol: StoredKineticsProtocolDeclaration | None = None
    unreadable: bool = False


def _determination_blocks(
    session: Session, determination_ids: set[int]
) -> dict[int, KineticsDeterminationBlock]:
    """Public blocks of the determinations the listed records belong to, in one pass."""
    if not determination_ids:
        return {}
    rows = session.execute(
        select(
            KineticsDetermination,
            TransitionStateEntry.public_ref,
            Network.public_ref,
            NetworkChannel.channel_key,
        )
        .outerjoin(
            TransitionStateEntry,
            TransitionStateEntry.id == KineticsDetermination.target_transition_state_entry_id,
        )
        .outerjoin(
            NetworkChannel, NetworkChannel.id == KineticsDetermination.target_network_channel_id
        )
        .outerjoin(Network, Network.id == NetworkChannel.network_id)
        .where(KineticsDetermination.id.in_(determination_ids))
    ).all()
    blocks: dict[int, KineticsDeterminationBlock] = {}
    for det, ts_ref, network_ref, channel_key in rows:
        blocks[det.id] = KineticsDeterminationBlock(
            determination_ref=det.public_ref,
            key=det.determination_key,
            direction=det.direction,
            target=KineticsDeterminationTargetBlock(
                kind=det.target_kind,
                transition_state_entry_ref=ts_ref,
                network_ref=network_ref,
                channel_key=channel_key,
            ),
            # The role is the record's own; filled per record by the caller.
            representation_role=KineticsRepresentationRole.complete,
        )
    return blocks


def _declaration_blocks(
    kinetics: Kinetics, determination_blocks: dict[int, KineticsDeterminationBlock]
) -> _DeclarationBlocks:
    """The declarations of one record, read back; a stored value that no longer validates is
    reported as unreadable rather than taking the whole listing down."""
    determination = None
    if kinetics.determination_id is not None:
        shared = determination_blocks.get(kinetics.determination_id)
        if shared is not None and kinetics.representation_role is not None:
            determination = shared.model_copy(
                update={"representation_role": kinetics.representation_role}
            )
    applicability = protocol = None
    unreadable = False
    if kinetics.applicability_declaration is not None:
        try:
            applicability = StoredKineticsApplicabilityDeclaration.model_validate(
                kinetics.applicability_declaration
            )
        except ValidationError:
            unreadable = True
            logger.warning(
                "kinetics %s stores an applicability declaration that fails validation; "
                "served as unreadable",
                kinetics.public_ref,
            )
    if kinetics.protocol_declaration is not None:
        try:
            protocol = StoredKineticsProtocolDeclaration.model_validate(kinetics.protocol_declaration)
        except ValidationError:
            unreadable = True
            logger.warning(
                "kinetics %s stores a protocol declaration that fails validation; served as unreadable",
                kinetics.public_ref,
            )
    return _DeclarationBlocks(determination, applicability, protocol, unreadable)


def _third_body_blocks(
    kinetics: Kinetics, collider_refs: dict[int, str]
) -> list[ThirdBodyEfficiencyBlock] | None:
    """Third-body efficiencies with the collider as a species public ref.

    The ORM relationship has no ``order_by``, so the emitted blocks are sorted
    by ``collider_ref`` for a deterministic read order across requests.
    """
    if not kinetics.third_body_efficiencies:
        return None
    blocks = [
        ThirdBodyEfficiencyBlock(
            collider_ref=collider_refs[tb.collider_species_id],
            efficiency=tb.efficiency,
        )
        for tb in kinetics.third_body_efficiencies
    ]
    blocks.sort(key=lambda b: b.collider_ref)
    return blocks


_POTENTIAL_BASIS: dict[RateTreatment, str] = {
    RateTreatment.vrc_tst: "sampled_surface",
    RateTreatment.variational_tst_scan: "scanned_path",
    RateTreatment.phase_space_theory: "model_potential",
    RateTreatment.capture: "model_potential",
    RateTreatment.inverse_laplace_transform: "inherited",
}


def _barrierless_block(
    kinetics: Kinetics,
    level_summaries: Mapping[int, LevelOfTheorySummary],
    withheld_calc_ids: set[int] | frozenset[int] = frozenset(),
) -> BarrierlessTreatmentBlock | None:
    """The stated treatment of a rate with no saddle point and its stored files; ``None`` for any other rate.

    The potential basis is derived from the method. A level of theory stands for what the depositor stated, never for
    one read off a linked calculation. A path point whose calculation the read withholds is left out.
    """
    treatment = kinetics.barrierless_treatment
    if treatment is None:
        return None
    cited = treatment.high_pressure_kinetics
    numbers = (treatment.fragment_symmetry_number_a, treatment.fragment_symmetry_number_b)
    atoms = (treatment.path_coordinate_atom_1, treatment.path_coordinate_atom_2)
    points = sorted(
        (
            BarrierlessPathPointBlock(
                ordinal=link.path_ordinal,
                coordinate_angstrom=link.path_coordinate_angstrom,
                calculation_ref=link.calculation.public_ref,
            )
            for link in kinetics.source_calculations
            if link.role is KineticsCalculationRole.reaction_path_point and link.calculation_id not in withheld_calc_ids
        ),
        key=lambda point: point.ordinal,
    )
    return BarrierlessTreatmentBlock(
        method=treatment.method,
        potential_basis=_POTENTIAL_BASIS[treatment.method],
        sampling_level_of_theory=level_summaries.get(treatment.sampling_level_of_theory_id),
        correction_level_of_theory=level_summaries.get(treatment.correction_level_of_theory_id),
        correction_none=treatment.correction_none,
        dynamical_correction_factor=treatment.dynamical_correction_factor,
        sampling_relative_error=treatment.sampling_relative_error,
        fragment_symmetry_numbers=None if None in numbers else list(numbers),
        identical_fragments=treatment.identical_fragments,
        facets_sampled=treatment.facets_sampled,
        facets_total=treatment.facets_total,
        master_equation_symmetry_factor=treatment.master_equation_symmetry_factor,
        potential_prefactor_au=treatment.pst_potential_prefactor_au,
        potential_exponent=treatment.pst_potential_exponent,
        tst_level=treatment.pst_tst_level,
        prefactor_source=treatment.pst_prefactor_source,
        path_coordinate_atom_indices=None if None in atoms else list(atoms),
        path_points=points,
        capture_model=treatment.capture_model,
        polarizability_angstrom3=treatment.capture_polarizability_angstrom3,
        dipole_debye=treatment.capture_dipole_debye,
        high_pressure_kinetics_ref=None if cited is None else cited.public_ref,
        files=[
            BarrierlessFileBlock(
                kind=a.kind, filename=a.filename, sha256=a.sha256, bytes=a.bytes, mess_barrier_label=a.mess_barrier_label
            )
            for a in kinetics.artifacts
        ],
    )


def _bath_gas_blocks(kinetics: Kinetics) -> list[KineticsBathGasBlock] | None:
    """The stated bath gas, with each component as a species-entry public ref.

    Sorted by ``species_entry_ref`` for a deterministic read order across requests.
    """
    if not kinetics.bath_gases:
        return None
    blocks = [
        KineticsBathGasBlock(species_entry_ref=bg.species_entry.public_ref, mole_fraction=bg.mole_fraction)
        for bg in kinetics.bath_gases
    ]
    blocks.sort(key=lambda b: b.species_entry_ref)
    return blocks


# ---------------------------------------------------------------------------
# Small inference helpers
# ---------------------------------------------------------------------------


def _primary_calc_id(sources: list[KineticsSourceCalculation]) -> int | None:
    for role in _PRIMARY_CALC_ROLE_PRIORITY:
        for sc in sources:
            if sc.role == role:
                return sc.calculation_id
    if sources:
        return sources[0].calculation_id
    return None


class _CalcFacts(Protocol):
    """What the choice of a rate's transition-state calculations reads of a cited calculation."""

    @property
    def type(self) -> CalculationType: ...

    @property
    def transition_state_entry_id(self) -> int | None: ...


#: ``(role, calculation id)`` of every calculation a rate cites.
_Citations = Sequence[tuple[KineticsCalculationRole, int]]

#: Position of each role in declaration order: the tie-break among roles.
_ROLE_ORDER = {role: index for index, role in enumerate(KineticsCalculationRole)}

#: The roles that name the rate's own transition state first; the others follow in declaration order.
_SUBJECT_ROLES_FIRST = (KineticsCalculationRole.ts_energy, KineticsCalculationRole.freq, KineticsCalculationRole.irc)
_SUBJECT_ROLE_RANK = {
    role: rank
    for rank, role in enumerate(
        (*_SUBJECT_ROLES_FIRST, *(r for r in KineticsCalculationRole if r not in _SUBJECT_ROLES_FIRST))
    )
}


def _rate_ts_entry_id(cited: _Citations, calc_meta: Mapping[int, _CalcFacts]) -> int | None:
    """The transition state entry the rate rests on: that of its energy, frequency or IRC citation, else of any other.

    A species-owned calculation (a reactant's, a product's, a path point's) names none. Among citations of the same role
    the newest calculation decides.
    """
    for _role, calculation_id in sorted(cited, key=lambda c: (_SUBJECT_ROLE_RANK[c[0]], -c[1])):
        meta = calc_meta.get(calculation_id)
        if meta is not None and meta.transition_state_entry_id is not None:
            return meta.transition_state_entry_id
    return None


def _ts_calc_of_type(
    cited: _Citations,
    calc_meta: Mapping[int, _CalcFacts],
    type_: CalculationType,
    *,
    ts_entry_id: int | None,
    own_role: KineticsCalculationRole | None = None,
) -> int | None:
    """The cited calculation of ``type_`` that belongs to the rate's transition state, ``None`` if none does.

    A calculation of a reactant, a product, a path point or another transition state is never taken. Of those that
    qualify, the one cited under ``own_role`` comes first, then the other roles in declaration order, then the newest
    calculation: the answer does not depend on the order the citations are read in.
    """
    if ts_entry_id is None:
        return None
    qualifying = [
        (role, calculation_id)
        for role, calculation_id in cited
        if (meta := calc_meta.get(calculation_id)) is not None
        and meta.type == type_
        and meta.transition_state_entry_id == ts_entry_id
    ]
    if not qualifying:
        return None
    return min(qualifying, key=lambda c: (c[0] != own_role, _ROLE_ORDER[c[0]], -c[1]))[1]


def _ts_energy_calcs(cited: _Citations, calc_meta: Mapping[int, _CalcFacts]) -> list[int]:
    """Every single point or composite of the rate's own transition state cited under ``ts_energy``, lowest id first.

    Taken from the ``ts_energy`` role only. The first ``sp`` found under *any* role is not taken, because a reactant's
    single point (role ``reactant_energy``) would be reported as the transition state's. An energy of another
    transition state entry is left out, as :func:`_ts_calc_of_type` leaves out its frequency or optimisation. This is
    the pool the ``levels.energy`` of a record is derived from: every energy the record cites for its transition
    state, including one the review profile withholds.
    """
    ts_entry_id = _rate_ts_entry_id(cited, calc_meta)
    return sorted(
        calculation_id
        for role, calculation_id in cited
        if role == KineticsCalculationRole.ts_energy
        and (meta := calc_meta.get(calculation_id)) is not None
        and meta.type in (CalculationType.sp, CalculationType.composite)
        and meta.transition_state_entry_id == ts_entry_id
    )


def _ts_energy_calc(cited: _Citations, calc_meta: Mapping[int, _CalcFacts]) -> int | None:
    """The calculation cited as the transition state's energy: the newest single point or composite under ``ts_energy``.

    The provenance slot (``ts_sp_calculation_id``) and the opt walk follow this one calculation; the energy level is
    derived from all of :func:`_ts_energy_calcs`.
    """
    energies = _ts_energy_calcs(cited, calc_meta)
    return energies[-1] if energies else None


def _lot_summary_for_calc(meta: _CalcMeta | None) -> LevelOfTheorySummary | None:
    if meta is None or meta.lot_id is None:
        return None
    return LevelOfTheorySummary(
        level_of_theory_id=meta.lot_id,
        level_of_theory_ref=meta.lot_ref,
        method=meta.lot_method or "",
        basis=meta.lot_basis,
        method_name=meta.lot_method_name,
        basis_name=meta.lot_basis_name,
        dispersion=meta.lot_dispersion,
        solvent=meta.lot_solvent,
        core_treatment=meta.lot_core_treatment,
        aux_basis=meta.lot_aux_basis,
        cabs_basis=meta.lot_cabs_basis,
        solvent_model=meta.lot_solvent_model,
        spin_treatment=meta.lot_spin_treatment,
        relativistic_hamiltonian=meta.lot_relativistic_hamiltonian,
        pno_truncation=meta.lot_pno_truncation,
        ri_approximation=meta.lot_ri_approximation,
        composite_scheme=meta.composite_scheme,
    )


def _with_declared_energy(
    levels: ScientificLevelsSummary,
    kinetics: Kinetics,
    summaries: Mapping[int, LevelOfTheorySummary],
) -> ScientificLevelsSummary:
    """Report the record's own stored declaration as ``declared_energy``, else leave it null."""
    if kinetics.energy_level_of_theory_id is None:
        return levels
    return levels.model_copy(
        update={"declared_energy": summaries.get(kinetics.energy_level_of_theory_id)}
    )


def _build_kinetics_levels(
    *,
    ts_opt_calc_id: int | None,
    ts_freq_calc_id: int | None,
    ts_energy_calc_ids: Sequence[int],
    calc_meta: dict[int, "_CalcMeta"],
    composite_verifications: Mapping[int, CompositeEnergyVerification],
    withheld: Collection[int] = frozenset(),
) -> ScientificLevelsSummary:
    """R1 kinetics mapping: ``ts_opt``/``ts_freq``/every ``ts_energy`` -> derive_levels' opt/freq/sp/composite.

    ``KineticsCalculationRole`` has no ``opt``/``freq``/``sp`` members of
    its own (``reactant_energy``/``product_energy``/``ts_energy``/
    ``freq``/``irc``/``master_equation``/``fit_source``), and
    ``_KINETICS_ROLE_COMPATIBILITY``
    (``app/services/kinetics_resolution.py``) permits only an energy
    (``sp`` or composite) under ``ts_energy`` and only ``freq`` under
    ``freq``. So
    ``ts_opt_calc_id`` here is the direct citation
    ``_build_provenance`` resolved
    (``KineticsProvenance.ts_opt_calculation_id``: the rate's own
    transition-state optimisation when ``fit_source``/``master_equation``
    cites one, else ``None``), and otherwise the caller's best-effort
    resolution one hop further, via
    :func:`_resolve_ts_opt_via_dependency`: the parent ``opt`` reached
    from the cited ``freq`` (``freq_on`` edge) or ``sp``
    (``single_point_on`` edge) through ``calculation_dependency`` --
    ``None`` when no such edge is recorded. ``ts_freq_calc_id`` remains the
    direct citation.

    Each input becomes exactly one of
    :func:`app.services.calculation_levels.derive_levels`'s roles:
    ``ts_opt_calc_id`` -> ``opts``, ``ts_freq_calc_id`` -> ``freqs``, and each of
    ``ts_energy_calc_ids`` -> ``sps`` -- or ``composites`` when that calculation's
    type is ``composite`` (a ``ts_energy`` citation may be a
    program-run composite energy, which then outranks an ``sp`` exactly as it
    does everywhere else). ``ts_energy_calc_ids`` is every energy the record cites
    for its transition state, lowest id first and withheld ones included, so a record
    whose energies stand at different levels reports ``energy=None`` with
    ``energy_source="ambiguous"``, as statmech and thermo do. Only the energy is
    ever ambiguous: the geometry and the frequency keep their one deterministic
    choice. The energy is withheld when every calculation that supplied it is in
    ``withheld`` (the evidence rule), and not before: a level a shown calculation
    also supplies stays. No ``importeds`` are fed
    (kinetics provenance has no such concept), and the
    opt-carries-frequencies fallback is never triggered here (every
    ``RoleCalcInfo`` below is built with ``carries_frequencies=False``):
    ``frequency`` answers "is there a ``ts_freq``-typed calculation cited
    on this chain", not "does *some* level happen to be available", so it
    stays ``null`` when no ``ts_freq`` is cited even though the resolved
    opt might itself carry frequency results.

    A record with no TS chain at all (e.g. an experimental or literature
    kinetics row) has all three inputs ``None`` and returns an all-``null``
    summary with ``energy_source=None``. A TS-backed record whose cited
    freq/sp has no recorded ``freq_on``/``single_point_on`` parent (an
    incomplete deposit, or a genuinely opt-less single-point-only chain)
    reports ``geometry=null`` the same way -- the dependency graph is
    consulted, not guessed.

    See :func:`get_reaction_kinetics` for where ``ts_opt_calc_id`` is
    resolved and ``tests/services/scientific_read/test_get_reaction_kinetics.py``
    (the ``levels`` / dependency-resolution tests) for the reproduction:
    a cited ``freq`` with a ``freq_on`` parent resolves ``geometry`` from
    that parent; a cited ``sp`` with a ``single_point_on`` parent does the
    same when no ``freq`` is cited; and a citation with no recorded parent
    leaves ``geometry`` ``null``.
    """

    def _info(calc_id: int | None) -> tuple[int, RoleCalcInfo] | None:
        if calc_id is None:
            return None
        meta = calc_meta.get(calc_id)
        if meta is None:
            return None
        return calc_id, RoleCalcInfo(lot_id=meta.lot_id, carries_frequencies=False)

    def _is_composite(calc_id: int) -> bool:
        meta = calc_meta.get(calc_id)
        return meta is not None and meta.type == CalculationType.composite

    opt = _info(ts_opt_calc_id)
    freq = _info(ts_freq_calc_id)
    energies = [info for calc_id in ts_energy_calc_ids if (info := _info(calc_id)) is not None]
    roles = {
        "opts": [opt] if opt is not None else [],
        "freqs": [freq] if freq is not None else [],
        "sps": [e for e in energies if not _is_composite(e[0])],
        "composites": [e for e in energies if _is_composite(e[0])],
    }
    derived = derive_levels(
        opts=[info for _, info in roles["opts"]],
        freqs=[info for _, info in roles["freqs"]],
        sps=[info for _, info in roles["sps"]],
        composites=[info for _, info in roles["composites"]],
    )

    suppliers = level_suppliers(derived, **roles)
    energy_source, energy_suppliers = suppliers["energy"]
    shown_suppliers = [calc_id for calc_id in energy_suppliers if calc_id not in withheld]
    if energy_suppliers and not shown_suppliers:
        # Every calculation that supplied the energy is withheld: the level goes, with its source, never re-derived.
        energy_source = None
    energy_meta = (
        calc_meta.get(shown_suppliers[0]) if energy_source in ("sp", "composite", "opt") and shown_suppliers else None
    )

    geometry = _lot_summary_for_calc(calc_meta.get(ts_opt_calc_id))
    frequency = _lot_summary_for_calc(calc_meta.get(ts_freq_calc_id))
    energy_summary = _lot_summary_for_calc(energy_meta)
    shown_composite_ids = [calc_id for calc_id, _ in roles["composites"] if calc_id not in withheld]
    return ScientificLevelsSummary(
        geometry=geometry,
        frequency=frequency,
        energy=energy_summary,
        energy_source=energy_source,
        geometry_source=derived.geometry_source,
        frequency_source=derived.frequency_source,
        # The program of the calculation each level was read from; no level, no program.
        geometry_software_release=(
            _software_summary_for_calc(calc_meta.get(ts_opt_calc_id)) if geometry is not None else None
        ),
        frequency_software_release=(
            _software_summary_for_calc(calc_meta.get(ts_freq_calc_id)) if frequency is not None else None
        ),
        energy_software_release=(
            level_software(
                make_level_plan({"energy": (energy_source, energy_suppliers)}, withheld),
                {calc_id: _software_summary_for_calc(calc_meta.get(calc_id)) for calc_id in energy_suppliers},
                shown={"energy"} if energy_summary is not None else (),
            )["energy"]
        ),
        composite_energy_verification=record_composite_verification(
            energy_source=energy_source,
            typed_composite_ids=shown_composite_ids,
            verifications=composite_verifications,
        ),
        # A kinetics citation never links a non-``composite`` calculation under a composite role
        # (the role does not exist here), so only the named-method-level shape can occur.
        legacy_composite_shape=legacy_composite_shape(
            composite_role_on_non_composite=False,
            geometry=geometry,
            geometry_source=derived.geometry_source,
            frequency=frequency,
            frequency_source=derived.frequency_source,
            energy=energy_summary,
            energy_source=energy_source,
        ),
    )


def _without_levels_from_withheld_calculations(
    levels: ScientificLevelsSummary,
    *,
    withheld: set[int],
    opt_calc_id: int | None,
    freq_calc_id: int | None,
    sp_calc_id: int | None,
) -> ScientificLevelsSummary:
    """Null the levels that come from a calculation the evidence rule withholds.

    A level is a fact about the calculation that supplied it. When that calculation is withheld (rejected or deprecated
    under ``curated``) the level and its source are nulled together, not re-derived from what is left: the opt's level
    is never put in the place of a withheld single point's (the substitution the guard exists to prevent). An unreviewed
    calculation is not withheld, so its level is shown. ``notation`` is computed from ``energy`` and ``geometry`` and goes
    with them. With nothing withheld the summary is returned untouched.

    The energy is not handled here: :func:`_build_kinetics_levels` withholds it by the calculations that supplied it,
    which can be any of the record's ``ts_energy`` citations, not only the chosen one.
    """
    if not withheld:
        return levels
    opt, freq, sp = (c is not None and c in withheld for c in (opt_calc_id, freq_calc_id, sp_calc_id))
    update: dict[str, object] = {}
    if (freq and levels.frequency_source == "freq") or (opt and levels.frequency_source == "opt"):
        update.update(frequency=None, frequency_source=None, frequency_software_release=None)
    if (opt and levels.geometry_source == "opt") or (sp and levels.geometry_source == "composite_recipe"):
        update.update(geometry=None, geometry_source=None, geometry_software_release=None)
    if (sp and levels.frequency_source == "composite_recipe"):
        update.update(frequency=None, frequency_source=None, frequency_software_release=None)
    if not update:
        return levels
    masked = levels.model_copy(update=update)
    # The annotation describes the levels it sits beside: recomputed from what is left, so it cannot still say that a
    # withheld calculation sat at a named-method level.
    return masked.model_copy(
        update={
            "legacy_composite_shape": legacy_composite_shape(
                composite_role_on_non_composite=False,
                geometry=masked.geometry,
                geometry_source=masked.geometry_source,
                frequency=masked.frequency,
                frequency_source=masked.frequency_source,
                energy=masked.energy,
                energy_source=masked.energy_source,
            )
        }
    )


def _software_summary_for_calc(meta: _CalcMeta | None) -> SoftwareReleaseSummary | None:
    if meta is None or meta.software_release_id is None:
        return None
    return SoftwareReleaseSummary(
        software_release_id=meta.software_release_id,
        software_release_ref=meta.software_release_ref,
        software=meta.software_name or "",
        version=meta.software_version,
    )


def _extract_path_method(meta: _CalcMeta) -> str | None:
    """Best-effort extraction of path-search method from parameters JSON.

    The schema doesn't expose method as a typed column on Calculation; if the
    caller supplied a parameters_json snapshot with a 'method' key, return it.
    """
    if meta.parameters_json is None:
        return None
    method = meta.parameters_json.get("method")
    return method if isinstance(method, str) else None


# ---------------------------------------------------------------------------
# Echo + empty response
# ---------------------------------------------------------------------------


def _filter_echo(request: KineticsReadRequest) -> dict[str, object]:
    echo: dict[str, object] = {}
    if request.coverage_temperature_min_k is not None:
        echo["coverage_temperature_min_k"] = request.coverage_temperature_min_k
    if request.coverage_temperature_max_k is not None:
        echo["coverage_temperature_max_k"] = request.coverage_temperature_max_k
    if request.pressure_bar is not None:
        echo["pressure_bar"] = request.pressure_bar
    if request.model_kind is not None:
        echo["model_kind"] = request.model_kind.value
    if request.level_of_theory_id is not None:
        echo["level_of_theory_id"] = request.level_of_theory_id
    if request.level_of_theory_ref is not None:
        echo["level_of_theory_ref"] = request.level_of_theory_ref
    if request.software is not None:
        echo["software"] = request.software
    echo_source_provenance(request, echo)
    if request.min_review_status is not None:
        echo["min_review_status"] = request.min_review_status.value
    if request.include_rejected:
        echo["include_rejected"] = True
    if request.include_deprecated:
        echo["include_deprecated"] = True
    return echo


def _empty_response(
    reaction_entry_id: int,
    reaction_entry_ref: str,
    request: KineticsReadRequest,
    includes: set[str],
    offset: int,
    limit: int,
) -> ScientificReactionKineticsResponse:
    reference_tier.ensure_reference_count(SubmissionRecordType.kinetics)
    return ScientificReactionKineticsResponse(
        request=RequestEcho(
            filter=_filter_echo(request),
            sort=_DEFAULT_SORT_ECHO,
            include=sorted(includes),
        ),
        reaction_entry_id=reaction_entry_id,
        reaction_entry_ref=reaction_entry_ref,
        review_summary=review_summary([]),
        records=[],
        pagination=build_pagination(
            offset=offset, limit=limit, returned=0, total=0
        ),
    )
