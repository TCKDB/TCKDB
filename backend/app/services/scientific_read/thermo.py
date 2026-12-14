"""Service implementation for /api/v1/scientific/species-entries/{id}/thermo.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload
from tckdb_schemas.thermo_declarations import StoredThermoProtocolDeclaration

from app.api.errors import not_found
from app.db.models.calculation import (
    Calculation,
    CalculationDependency,
    CalculationFreqResult,
    CalculationGeometryValidation,
    CalculationInputGeometry,
    CalculationOutputGeometry,
    CalculationSCFStability,
)
from app.db.models.common import (
    CalculationType,
    RecordReviewStatus,
    SCFStabilityStatus,
    StatmechCalculationRole,
    SubmissionRecordType,
    ThermoCalculationRole,
    ThermoModelKind,
    ValidationStatus,
)
from app.db.models.energy_correction import AppliedEnergyCorrection
from app.db.models.group_additivity import (
    AppliedGroupAdditivity,
    GroupAdditivityScheme,
)
from app.db.models.level_of_theory import LevelOfTheory
from app.db.models.software import Software, SoftwareRelease
from app.db.models.species import ConformerGroup, ConformerObservation, SpeciesEntry
from app.db.models.statmech import Statmech, StatmechSourceCalculation
from app.db.models.thermo import (
    Thermo,
    ThermoNASA,
    ThermoNASA9Interval,
    ThermoPoint,
    ThermoSourceCalculation,
    ThermoWilhoit,
)
from app.db.models.workflow import WorkflowTool, WorkflowToolRelease
from app.schemas.reads._method_family import echo_source_provenance
from app.schemas.reads.scientific_common import (
    CalculationEvidenceSummary,
    CompositeEnergyVerification,
    EvidenceCompletenessBreakdown,
    LevelOfTheorySummary,
    ScientificLevelsSummary,
    SelectionPolicy,
    SoftwareReleaseSummary,
    WorkflowToolReleaseSummary,
    browse_order,
    simple_selection_sort_key,
)
from app.schemas.reads.scientific_thermo import (
    GroupAdditivityBlock,
    GroupAdditivityComponentBlock,
    RequestEcho,
    ScientificSpeciesThermoResponse,
    ThermoModelKindQuery,
    ThermoNASA9IntervalBlock,
    ThermoNASABlock,
    ThermoPointBlock,
    ThermoProvenance,
    ThermoReadRequest,
    ThermoRecord,
    ThermoTargetBlock,
    ThermoWilhoitBlock,
)
from app.services.calculation_levels import (
    RoleCalcInfo,
    derive_levels,
    level_suppliers,
    withhold_levels_from_calculations,
)
from app.services.composite_verification import verify_composite_calculations
from app.services.deposit_warnings import deposit_warning_envelope
from app.services.scientific_read import reference_tier
from app.services.scientific_read.catalogue_names import catalogue_names
from app.services.scientific_read.common import (
    attach_rests_on,
    build_pagination,
    fetch_review_badges,
    ids_withheld_as_evidence,
    reject_client_sort,
    review_summary,
    shown_in_list,
    temperature_coverage,
    validate_includes,
    validate_pagination,
    validate_temperature_range,
    visible_statuses,
    without_withdrawn,
)
from app.services.scientific_read.composite_annotations import (
    legacy_composite_shape,
    record_composite_verification,
)
from app.services.scientific_read.composite_binding import (
    composite_scheme_summaries,
)
from app.services.scientific_read.composite_recipe import (
    CompositeRoleFacts,
    composite_role_facts,
    composite_role_info,
    recipe_lot_ids,
)
from app.services.scientific_read.declared_levels import (
    load_declared_energy_summaries,
)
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
from app.services.scientific_read.role_settings import (
    LevelPlan,
    attach_calculation_settings,
    level_software,
    make_level_plan,
)
from app.services.scientific_read.supersession import fetch_supersession_notices
from app.services.scientific_read.trust_floor import evaluate_shown_thermo
from app.services.selection_filters import filter_by_provenance, source_provenance_kwargs
from app.services.trust import (
    TrustFragment,
    build_trust_fragment,
)

_LEGAL_INCLUDE_TOKENS: set[str] = {
    "provenance",
    "calculations",
    "statmech",
    "review",
    "artifacts",
    "internal_ids",
    "all",
    "trust",
    "assessments",
    "calculation_settings",
}
_INTERNAL_INCLUDE_TOKENS: set[str] = {"internal_ids", "assessments"}
_TRUST_EAGER_LOADS = (
    selectinload(Thermo.species_entry),
    selectinload(Thermo.nasa),
    selectinload(Thermo.points),
    selectinload(Thermo.nasa9_intervals),
    selectinload(Thermo.wilhoit),
    selectinload(Thermo.source_calculations)
    .selectinload(ThermoSourceCalculation.calculation)
    .selectinload(Calculation.lot),
    selectinload(Thermo.source_calculations)
    .selectinload(ThermoSourceCalculation.calculation)
    .selectinload(Calculation.software_release),
    selectinload(Thermo.source_calculations)
    .selectinload(ThermoSourceCalculation.calculation)
    .selectinload(Calculation.workflow_tool_release),
    selectinload(Thermo.source_calculations)
    .selectinload(ThermoSourceCalculation.calculation)
    .selectinload(Calculation.artifacts),
    selectinload(Thermo.source_calculations)
    .selectinload(ThermoSourceCalculation.calculation)
    .selectinload(Calculation.sp_result),
    selectinload(Thermo.source_calculations)
    .selectinload(ThermoSourceCalculation.calculation)
    .selectinload(Calculation.opt_result),
    selectinload(Thermo.source_calculations)
    .selectinload(ThermoSourceCalculation.calculation)
    .selectinload(Calculation.freq_result),
    selectinload(Thermo.source_calculations)
    .selectinload(ThermoSourceCalculation.calculation)
    .selectinload(Calculation.scan_result),
    selectinload(Thermo.source_calculations)
    .selectinload(ThermoSourceCalculation.calculation)
    .selectinload(Calculation.irc_result),
    selectinload(Thermo.source_calculations)
    .selectinload(ThermoSourceCalculation.calculation)
    .selectinload(Calculation.path_search_result),
    selectinload(Thermo.source_calculations)
    .selectinload(ThermoSourceCalculation.calculation)
    .selectinload(Calculation.geometry_validation),
    selectinload(Thermo.source_calculations)
    .selectinload(ThermoSourceCalculation.calculation)
    .selectinload(Calculation.scf_stability),
    selectinload(Thermo.source_calculations)
    .selectinload(ThermoSourceCalculation.calculation)
    .selectinload(Calculation.input_geometries)
    .selectinload(CalculationInputGeometry.geometry),
    selectinload(Thermo.source_calculations)
    .selectinload(ThermoSourceCalculation.calculation)
    .selectinload(Calculation.output_geometries)
    .selectinload(CalculationOutputGeometry.geometry),
    selectinload(Thermo.source_calculations)
    .selectinload(ThermoSourceCalculation.calculation)
    .selectinload(Calculation.child_dependencies)
    .selectinload(CalculationDependency.parent_calculation)
    .selectinload(Calculation.geometry_validation),
    selectinload(Thermo.applied_energy_corrections).selectinload(
        AppliedEnergyCorrection.scheme
    ),
)

# Public seam for consumers that must load the same evidence graph before
# calling ``evaluate_loaded_thermo``.
THERMO_TRUST_EAGER_LOADS = _TRUST_EAGER_LOADS

_DEFAULT_SORT_ECHO = browse_order("review_rank", "created_at", "id")

# Priority order for links that are not a typed composite: sp → composite →
# freq → opt → any. It picks the one calculation a record DISPLAYS as its
# ``primary_calculation``; it decides no filter (``level_of_theory_*`` and
# ``software`` match any linked calculation). A calculation of *type* ``composite`` ranks above all of
# these (``_primary_calc_id`` takes it first), which is R1's energy order
# (``app.services.calculation_levels.derive_levels``: composite > sp > opt,
# the ``composite`` entry here is only the legacy shape,
# a calculation of another type linked under that role, which keeps the place it
# always had. ``freq`` sits before ``opt`` as ever: R1's energy chain has no
# ``freq`` in it and this picker also chooses the record's software.
_PRIMARY_CALC_ROLE_PRIORITY = (
    ThermoCalculationRole.sp,
    ThermoCalculationRole.composite,
    ThermoCalculationRole.freq,
    ThermoCalculationRole.opt,
)

logger = logging.getLogger(__name__)


def get_species_thermo(
    session: Session,
    *,
    species_entry_id: int,
    request: ThermoReadRequest,
    with_sources: bool = False,
    withdrawn_ids: set[int] | None = None,
) -> ScientificSpeciesThermoResponse:
    """Return thermo records for a species entry, sorted per spec L3.

    The species_entry_id path parameter is strictly ``species_entry.id``;
    ``species.id`` is rejected with 404. Sort: review_rank ASC, created_at
    DESC, id DESC (the order the exports list records in).
    ``coverage_temperature_min_k`` / ``coverage_temperature_max_k`` do not filter and do not affect
    the order: they only fill each record's ``temperature_coverage`` field.
    Every matching record is returned; the read never picks one.
    Client-supplied sort= rejected (v0).

    :raises NotFoundError: 404 when species_entry_id is unknown.
    :raises ValueError: 422 for sort/include/pagination/temperature validation.
    """
    reject_client_sort(request.sort)
    offset, limit = validate_pagination(request.offset, request.limit)
    includes = validate_includes(
        request.include,
        _LEGAL_INCLUDE_TOKENS,
        "/scientific/species-entries/{id}/thermo",
        internal_tokens=_INTERNAL_INCLUDE_TOKENS | {"trust"},
    )
    includes = filter_internal_ids_from_resolved(includes)
    validate_temperature_range(
        request.coverage_temperature_min_k, request.coverage_temperature_max_k,
        min_name="coverage_temperature_min_k",
        max_name="coverage_temperature_max_k",
    )
    paging = Paging(
        "/scientific/species-entries/{id}/thermo",
        request,
        offset=offset,
        limit=limit,
        scope_extra={"species_entry_id": species_entry_id},
    )

    species_entry = session.get(SpeciesEntry, species_entry_id)
    if species_entry is None:
        raise not_found("species_entry", row_id=species_entry_id)
    species_entry_ref = species_entry.public_ref

    # Reconcile level_of_theory_id + level_of_theory_ref into a
    # single integer id. Unknown ref returns NO_MATCH → empty response.
    lot_id_or_match = reconcile_level_of_theory_pair(
        session,
        id_value=request.level_of_theory_id,
        ref_value=request.level_of_theory_ref,
    )
    if lot_id_or_match is NO_MATCH:
        return _empty_response(
            species_entry_id, species_entry_ref, request, includes, offset, limit
        )
    effective_lot_id: int | None = lot_id_or_match  # type: ignore[assignment]

    stmt = select(Thermo).where(Thermo.species_entry_id == species_entry_id)
    if request.scientific_origin is not None:
        stmt = stmt.where(Thermo.scientific_origin == request.scientific_origin)
    if "trust" in includes:
        stmt = stmt.options(*_TRUST_EAGER_LOADS)
    thermo_rows = list(session.scalars(stmt).all())
    if not thermo_rows:
        return _empty_response(species_entry_id, species_entry_ref, request, includes, offset, limit)

    sources_by_thermo = _load_sources(session, [t.id for t in thermo_rows])
    nasa_by_thermo = _load_nasa(session, [t.id for t in thermo_rows])
    nasa9_by_thermo = _load_nasa9(session, [t.id for t in thermo_rows])
    wilhoit_by_thermo = _load_wilhoit(session, [t.id for t in thermo_rows])
    points_by_thermo = _load_points(session, [t.id for t in thermo_rows])
    ga_by_thermo = _load_group_additivity(session, [t.id for t in thermo_rows])
    # Only the statmechs the thermo rows are LINKED to by ``thermo.statmech_id``
    # are loaded. Never an entry-wide pick: a thermo shows the statmech
    # and calculations it links to, nothing else. A record with no link has no
    # statmech provenance and no statmech evidence.
    linked_statmech_ids = {
        t.statmech_id for t in thermo_rows if t.statmech_id is not None
    }
    statmech_refs = _load_statmech_refs(session, linked_statmech_ids)
    statmech_sources_by_id = _load_statmech_sources_grouped(session, linked_statmech_ids)

    # Determine model_kind per record from the stored thermo.model_kind
    # (falling back to child-row inference for legacy NULL rows) and filter.
    classified: list[tuple[Thermo, ThermoModelKindQuery]] = []
    for t in thermo_rows:
        kind = _classify_model_kind(
            t,
            has_nasa=t.id in nasa_by_thermo,
            has_nasa9=bool(nasa9_by_thermo.get(t.id)),
            has_wilhoit=t.id in wilhoit_by_thermo,
            has_points=bool(points_by_thermo.get(t.id)),
        )
        if request.model_kind is not None and kind != request.model_kind:
            continue
        classified.append((t, kind))
    if not classified:
        return _empty_response(species_entry_id, species_entry_ref, request, includes, offset, limit)

    # One source calculation has to match every supplied provenance field at once (level of theory, software, method,
    # basis, workflow tool, method family, DFT rung): a record never matches through two different calculations. Under
    # ``curated`` a source calculation that is rejected or deprecated contributes nothing to a match (the shared helper
    # subtracts only the evidence the profile withholds), and a not-reviewed one does match. The
    # record's own link to a withheld calculation stays a fact of the record (the ref guard withholds the ref); what
    # the calculation ran at or in is a fact about the withheld calculation. There is no "primary" calculation for a
    # filter.
    provenance = source_provenance_kwargs(request, level_of_theory_id=effective_lot_id)
    if provenance:
        kept = filter_by_provenance(
            session,
            {t.id: {sc.calculation_id for sc in sources_by_thermo.get(t.id, [])} for t, _ in classified},
            **provenance,
        )
        classified = [(t, kind) for t, kind in classified if t.id in kept]
    if not classified:
        return _empty_response(species_entry_id, species_entry_ref, request, includes, offset, limit)

    # Review badges + visibility.
    badges = fetch_review_badges(
        session,
        record_type=SubmissionRecordType.thermo,
        record_ids=[t.id for t, _ in classified],
    )
    visible = visible_statuses(
        min_review_status=request.min_review_status,
        include_rejected=request.include_rejected,
        include_deprecated=request.include_deprecated,
    )
    record_hidden_by_default(
        hidden_by_default_from_badges(
            badges,
            [t.id for t, _ in classified],
            record_type=SubmissionRecordType.thermo,
            include_rejected=request.include_rejected,
            include_deprecated=request.include_deprecated,
            min_review_status=request.min_review_status,
        ),
        scope=("thermo", species_entry_id),
    )
    count_reference_from_badges(
        badges,
        [t.id for t, _ in classified],
        record_type=SubmissionRecordType.thermo,
        include_rejected=request.include_rejected,
        include_deprecated=request.include_deprecated,
        min_review_status=request.min_review_status,
        scope=("thermo", species_entry_id),
    )
    classified = [(t, kind) for t, kind in classified if shown_in_list(badges[t.id], visible, SubmissionRecordType.thermo)]
    classified = without_withdrawn(
        session, SubmissionRecordType.thermo, classified, id_of=lambda pair: pair[0].id, known=withdrawn_ids
    )
    classified = paging.snapshot(classified, id_of=lambda pair: pair[0].id)
    if not classified:
        return _empty_response(species_entry_id, species_entry_ref, request, includes, offset, limit)

    # Correction notices. Resolved for the whole visible candidate set in two
    # queries, exactly as the badges above are — never one chain walk per
    # record. Unconditional: a client must not have to ask whether the number
    # it is about to cite has been replaced.
    supersessions = fetch_supersession_notices(
        session,
        record_type=SubmissionRecordType.thermo,
        record_ids=[t.id for t, _ in classified],
    )

    # Pre-fetch validation/SCF data for ALL relevant source calcs: include the linked
    # statmechs' source calcs in the lookup set so
    # the statmech-derived roles inside ``_build_provenance`` / ``_evidence_breakdown`` can
    # render LoT, software, geom-validation, and SCF stability for them.
    all_source_calc_ids = {
        sc.calculation_id
        for srcs in sources_by_thermo.values()
        for sc in srcs
    } | {
        sc.calculation_id
        for srcs in statmech_sources_by_id.values()
        for sc in srcs
    }
    # Evidence rule: a source calculation the profile WITHHOLDS (rejected or deprecated under ``curated``) is not
    # counted, supplies no level and is not the primary; an unreviewed one is shown with its badge. One lookup for the
    # page, none without a floor. The LISTS that name calculations keep every link; the ref guard removes the withheld.
    withheld_calc_ids = ids_withheld_as_evidence(
        session, record_type=SubmissionRecordType.calculation, record_ids=all_source_calc_ids
    )
    # A linked statmech the rule withholds contributes nothing to the record: no flag, no level, no primary calculation.
    withheld_statmech_ids = ids_withheld_as_evidence(
        session,
        record_type=SubmissionRecordType.statmech,
        record_ids={t.statmech_id for t, _ in classified if t.statmech_id is not None},
    )
    geom_vals = _geometry_validations(session, all_source_calc_ids)
    scf_vals = _scf_stabilities(session, all_source_calc_ids)
    calc_meta = _calc_lot_meta(session, all_source_calc_ids)
    calc_refs = _calc_refs(session, all_source_calc_ids)
    # Which of those calcs carry frequency results -- R1's "an opt with no
    # separate freq link but that itself has frequencies" case. Bulk, same
    # id set as calc_meta above, so this never grows the query count with
    # the number of records.
    freq_calc_ids = _calc_ids_with_freq_result(session, all_source_calc_ids)
    # calc_meta keyed the other way round -- by lot_id rather than calc_id
    # -- so ``derive_levels``'s bare lot ids can be turned back into a full
    # LevelOfTheorySummary with no further query. Built once per request,
    # not per record. A lot_id shared by several calcs (opt and sp at the
    # same level, say) collides harmlessly: every calc at that lot_id
    # carries identical method/basis/dispersion/solvent fields.
    calc_meta_by_lot_id = {
        meta["lot_id"]: meta
        for meta in calc_meta.values()
        if meta["lot_id"] is not None
    }
    # What each composite-role calculation says about the geometry and
    # frequency levels: bulk, same id set as calc_meta. The
    # recipe levels are levels no calculation of this request need be at, so
    # their summaries are loaded here rather than found in calc_meta_by_lot_id.
    composite_calc_ids = {
        sc.calculation_id
        for srcs in (*sources_by_thermo.values(), *statmech_sources_by_id.values())
        for sc in srcs
        if sc.role.value == "composite"
        and sc.calculation_id in calc_meta
        and calc_meta[sc.calculation_id]["type"] == CalculationType.composite
    }
    composite_facts = composite_role_facts(
        session, {cid: calc_meta[cid]["lot_id"] for cid in composite_calc_ids}
    )
    # How far each linked composite energy has been checked: derived
    # now from the stored inputs / recorded log checks, in bulk for the whole request.
    composite_verifications = verify_composite_calculations(session, composite_calc_ids)
    recipe_level_summaries = load_declared_energy_summaries(
        session, recipe_lot_ids(composite_facts.values())
    )
    # The conformer this thermo record traces to, resolved one hop past
    # the primary calculation. Loaded for every calc the primary picker
    # can possibly land on (same id set as calc_meta/calc_refs above).
    conformer_links = _conformer_links(session, all_source_calc_ids)

    # Thermo's OWN software/workflow-tool provenance: bulk-load
    # by the thermo rows' own FKs, completely independent of any calc's
    # software. A record with neither FK set surfaces both as null — never
    # backfilled from a calculation.
    thermo_software_release_ids = {
        t.software_release_id for t in thermo_rows if t.software_release_id is not None
    }
    thermo_workflow_tool_release_ids = {
        t.workflow_tool_release_id
        for t in thermo_rows
        if t.workflow_tool_release_id is not None
    }
    thermo_software_summaries = _load_software_release_summaries(
        session, thermo_software_release_ids
    )
    thermo_workflow_tool_summaries = _load_workflow_tool_release_summaries(
        session, thermo_workflow_tool_release_ids
    )

    # The declared energy level: the thermo's own stored declaration,
    # else its linked statmech's, the same inheritance the derived levels
    # use. Bulk-loaded for the whole page.
    statmech_declared_lot_ids = dict(
        session.execute(
            select(Statmech.id, Statmech.energy_level_of_theory_id).where(
                Statmech.id.in_(linked_statmech_ids)
            )
        ).all()
    )
    declared_energy_summaries = load_declared_energy_summaries(
        session,
        [t.energy_level_of_theory_id for t, _ in classified]
        + list(statmech_declared_lot_ids.values()),
    )

    # Public refs of the conformer groups declared as targets, for the page.
    target_group_ids = {
        t.target_conformer_group_id
        for t, _ in classified
        if t.target_conformer_group_id is not None
    }
    target_group_refs: dict[int, str] = {}
    if target_group_ids:
        target_group_refs = dict(
            session.execute(
                select(ConformerGroup.id, ConformerGroup.public_ref).where(
                    ConformerGroup.id.in_(target_group_ids)
                )
            ).tuples().all()
        )

    records: list[ThermoRecord] = []
    for t, model_kind in classified:
        sources = sources_by_thermo.get(t.id, [])

        # Per-record statmech: ONLY the record's own ``statmech_id`` link.
        # No entry-wide fallback; an unlinked record has no statmech sources.
        record_statmech_id = t.statmech_id
        record_statmech_sources = (
            statmech_sources_by_id.get(record_statmech_id, [])
            if record_statmech_id is not None and record_statmech_id not in withheld_statmech_ids
            else []
        )
        statmech_shown = record_statmech_id is not None and record_statmech_id not in withheld_statmech_ids

        # Determine the "effective" temperature range for coverage. Precedence
        # (mirroring how a NASA-7 block already wins over row-level bounds):
        #   NASA-7 block t_low/t_high
        #     -> NASA-9 per-interval span (min t_min_k .. max t_max_k)
        #     -> Wilhoit bounds (none exist -> falls through)
        #     -> row-level Thermo.tmin_k / Thermo.tmax_k (may be NULL).
        # A nasa9-only / wilhoit record often has NULL row-level bounds because
        # a NASA-9 fit's real span lives in its per-interval bounds; deriving
        # from the child rows keeps the reported coverage honest for those records.
        # Scalar records with no range produce covers=False whenever a bound
        # was requested (handled by the temperature_coverage helper).
        nasa_block = nasa_by_thermo.get(t.id)
        if nasa_block is not None:
            record_min = nasa_block.t_low
            record_max = nasa_block.t_high
        else:
            record_min, record_max = _fallback_temperature_range(
                row_min=t.tmin_k,
                row_max=t.tmax_k,
                nasa9_intervals=nasa9_by_thermo.get(t.id),
            )

        coverage = temperature_coverage(
            requested_min=request.coverage_temperature_min_k,
            requested_max=request.coverage_temperature_max_k,
            record_min=record_min,
            record_max=record_max,
        )

        # Evidence completeness (thermo flavor, max=8).
        evidence = _evidence_breakdown(
            thermo=t,
            sources=sources,
            has_statmech_link=statmech_shown,
            statmech_sources=record_statmech_sources,
            withheld_calc_ids=withheld_calc_ids,
            nasa_present=nasa_block is not None,
            points_count=len(points_by_thermo.get(t.id, [])),
            has_nasa9=bool(nasa9_by_thermo.get(t.id)),
            has_wilhoit=t.id in wilhoit_by_thermo,
            geom_vals=geom_vals,
            scf_vals=scf_vals,
        )

        # Build provenance.
        provenance = _build_provenance(
            sources=sources,
            calc_meta=calc_meta,
            calc_refs=calc_refs,
            statmech_id=record_statmech_id,
            statmech_refs=statmech_refs,
            statmech_sources=record_statmech_sources,
            thermo_software=(
                thermo_software_summaries.get(t.software_release_id)
                if t.software_release_id is not None
                else None
            ),
            thermo_workflow_tool=(
                thermo_workflow_tool_summaries.get(t.workflow_tool_release_id)
                if t.workflow_tool_release_id is not None
                else None
            ),
            conformer_links=conformer_links,
            withheld_calc_ids=withheld_calc_ids,
        )
        # Derived levels: the record's own source calculations, then
        # (per role) the statmech it is LINKED to by ``thermo.statmech_id``.
        # An unlinked thermo with no source calculations has no levels (null).
        own_statmech_sources = record_statmech_sources
        levels, level_plan = _build_levels_thermo(
            sources=sources,
            statmech_sources=own_statmech_sources,
            calc_meta=calc_meta,
            calc_meta_by_lot_id=calc_meta_by_lot_id,
            freq_calc_ids=freq_calc_ids,
            composite_facts=composite_facts,
            recipe_level_summaries=recipe_level_summaries,
            composite_verifications=composite_verifications,
            withheld_calc_ids=withheld_calc_ids,
        )
        declared_lot_id = (
            t.energy_level_of_theory_id
            if t.energy_level_of_theory_id is not None
            # Only through the record's OWN statmech link.
            else (statmech_declared_lot_ids.get(t.statmech_id) if statmech_shown else None)
        )
        if declared_lot_id is not None:
            levels = levels.model_copy(
                update={
                    "declared_energy": declared_energy_summaries.get(declared_lot_id)
                }
            )

        # A stored protocol that no longer validates (written outside the upload path) must
        # not take the whole listing down: serve the record, mark the protocol unreadable.
        protocol = None
        protocol_unreadable = False
        if t.protocol_declaration is not None:
            try:
                protocol = StoredThermoProtocolDeclaration.model_validate(t.protocol_declaration)
            except ValidationError:
                protocol_unreadable = True
                logger.warning(
                    "thermo %s stores a protocol declaration that fails validation; served as unreadable",
                    t.public_ref,
                )

        record = ThermoRecord(
            thermo_id=t.id,
            thermo_ref=t.public_ref,
            created_at=t.created_at,
            scientific_origin=t.scientific_origin,
            model_kind=model_kind,
            review=badges[t.id],
            supersession=supersessions.get(t.id),
            phase=t.phase,
            reference_pressure_bar=t.reference_pressure_bar,
            enthalpy_reference_kind=t.enthalpy_reference_kind,
            thermodynamic_target=(
                ThermoTargetBlock(
                    kind=t.thermodynamic_target_kind,
                    declared_by=t.thermodynamic_target_declared_by,
                    conformer_group_ref=target_group_refs.get(t.target_conformer_group_id),
                )
                if t.thermodynamic_target_kind is not None
                else None
            ),
            protocol=protocol,
            protocol_unreadable=protocol_unreadable,
            enthalpy_formation_0k_kj_mol=t.enthalpy_formation_0k_kj_mol,
            enthalpy_formation_0k_uncertainty_kj_mol=t.enthalpy_formation_0k_uncertainty_kj_mol,
            h298_kj_mol=t.h298_kj_mol,
            s298_j_mol_k=t.s298_j_mol_k,
            h298_uncertainty_kj_mol=t.h298_uncertainty_kj_mol,
            s298_uncertainty_j_mol_k=t.s298_uncertainty_j_mol_k,
            # nasa / nasa9 / wilhoit / points are four independent
            # representations a single thermo record may carry at once
            # (e.g. a NASA-7 fit derived from a stored Cp(T) point series).
            # ``model_kind`` is a single-valued *label* — which fit
            # classifies the record — and must not gate which *data* ships;
            # each block is served whenever its own child rows exist,
            # independently of what model_kind was classified as.
            nasa=_build_nasa_block(nasa_block) if nasa_block is not None else None,
            nasa9=(
                _build_nasa9_blocks(nasa9_by_thermo[t.id])
                if nasa9_by_thermo.get(t.id)
                else None
            ),
            wilhoit=(
                _build_wilhoit_block(wilhoit_by_thermo[t.id])
                if t.id in wilhoit_by_thermo
                else None
            ),
            points=(
                [
                    ThermoPointBlock(
                        temperature_k=p.temperature_k,
                        cp_j_mol_k=p.cp_j_mol_k,
                        h_kj_mol=p.h_kj_mol,
                        s_j_mol_k=p.s_j_mol_k,
                        g_kj_mol=p.g_kj_mol,
                    )
                    for p in points_by_thermo.get(t.id, [])
                ]
                if points_by_thermo.get(t.id)
                else None
            ),
            temperature_coverage=coverage,
            evidence_completeness=evidence,
            provenance=provenance,
            levels=levels,
            group_additivity=_build_group_additivity_block(ga_by_thermo.get(t.id)),
            trust=(
                build_thermo_trust_fragment(
                    t,
                    review_status=badges[t.id].status,
                )
                if "trust" in includes
                else None
            ),
        )
        record._level_plan = level_plan
        records.append(record)

    summary = review_summary(badges[t.id] for t, _ in classified)

    # L3 thermo sort: review status, then newest, then id -- the same order the native, CHEMKIN and ML
    # exports list records in, so the read and an export cannot list different records first (display order,
    # never a preference; nothing is picked).
    #
    # Deliberately NOT in the key:
    #   * ``evidence_completeness.score``: six of its eight predicates are
    #     calculation / statmech traceability, so an experimental record can
    #     score at most 2/8. It stays a displayed field, not a ranking input.
    #   * temperature coverage: ``coverage_temperature_min_k`` / ``coverage_temperature_max_k`` are
    #     not filters; they only fill each record's ``temperature_coverage``
    #     field. Ranking is by review status, then newest: a scalar record
    #     (e.g. an experimental 298 K value) carries no range, so ranking by
    #     coverage would count it as "not covering" and sink it below every
    #     fitted record whatever its review status. Coverage is reported per
    #     record; callers who need a record spanning a window should read it
    #     from the response.
    created_at = {t.id: t.created_at for t, _ in classified}
    review_status_by_id = {t.id: badges[t.id].status for t, _ in classified}

    page = paging.window(
        records,
        key_of=lambda rec: simple_selection_sort_key(
            rec.thermo_id,
            policy=SelectionPolicy.default,
            review_status_by_id=review_status_by_id,
            created_at_by_id=created_at,
        ),
    )
    returned = page.items
    if with_sources:
        attach_rests_on(session, SubmissionRecordType.thermo, {rec.thermo_id: rec.review for rec in returned})
    # The settings behind each level, for the returned page and for nothing else: a fixed number of statements.
    if "calculation_settings" in includes:
        attach_calculation_settings(session, returned)

    return ScientificSpeciesThermoResponse(
        request=RequestEcho(
            filter=_filter_echo(request),
            sort=_DEFAULT_SORT_ECHO,
            include=sorted(includes),
            check_inputs=request.check_inputs,
        ),
        species_entry_id=species_entry_id,
        species_entry_ref=species_entry_ref,
        review_summary=summary,
        records=returned,
        **deposit_warning_envelope(
            session,
            SubmissionRecordType.thermo,
            {r.thermo_id: r.thermo_ref for r in returned},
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


def build_thermo_trust_fragment(
    thermo: Thermo,
    review_status: RecordReviewStatus | None = None,
) -> TrustFragment:
    """Build the read-layer trust fragment for a thermo record."""
    evaluation = evaluate_shown_thermo(thermo)
    return build_trust_fragment(evaluation, review_status=review_status)


# ---------------------------------------------------------------------------
# Loaders
# ---------------------------------------------------------------------------


def _load_sources(
    session: Session, thermo_ids: list[int]
) -> dict[int, list[ThermoSourceCalculation]]:
    if not thermo_ids:
        return {}
    rows = session.scalars(
        select(ThermoSourceCalculation).where(
            ThermoSourceCalculation.thermo_id.in_(thermo_ids)
        )
    ).all()
    grouped: dict[int, list[ThermoSourceCalculation]] = {tid: [] for tid in thermo_ids}
    for sc in rows:
        grouped[sc.thermo_id].append(sc)
    return grouped


def _load_nasa(
    session: Session, thermo_ids: list[int]
) -> dict[int, ThermoNASA]:
    if not thermo_ids:
        return {}
    rows = session.scalars(
        select(ThermoNASA).where(ThermoNASA.thermo_id.in_(thermo_ids))
    ).all()
    return {n.thermo_id: n for n in rows}


def _load_points(
    session: Session, thermo_ids: list[int]
) -> dict[int, list[ThermoPoint]]:
    if not thermo_ids:
        return {}
    # Explicit ORDER BY: this is a bare ``select(ThermoPoint)``, not access
    # through the ``Thermo.points`` relationship attribute, so the
    # relationship's ``order_by="ThermoPoint.temperature_k"`` does NOT apply
    # here — a query with no ORDER BY has unspecified row order. Points now
    # ship on every record with data (not just ``model_kind == points``), so
    # a graph plotting them needs a real, asserted-ascending order rather
    # than an incidental one.
    rows = session.scalars(
        select(ThermoPoint)
        .where(ThermoPoint.thermo_id.in_(thermo_ids))
        .order_by(ThermoPoint.temperature_k)
    ).all()
    grouped: dict[int, list[ThermoPoint]] = {tid: [] for tid in thermo_ids}
    for p in rows:
        grouped[p.thermo_id].append(p)
    return grouped


def _load_nasa9(
    session: Session, thermo_ids: list[int]
) -> dict[int, list[ThermoNASA9Interval]]:
    if not thermo_ids:
        return {}
    rows = session.scalars(
        select(ThermoNASA9Interval)
        .where(ThermoNASA9Interval.thermo_id.in_(thermo_ids))
        .order_by(ThermoNASA9Interval.interval_index)
    ).all()
    grouped: dict[int, list[ThermoNASA9Interval]] = {tid: [] for tid in thermo_ids}
    for iv in rows:
        grouped[iv.thermo_id].append(iv)
    return grouped


def _load_wilhoit(
    session: Session, thermo_ids: list[int]
) -> dict[int, ThermoWilhoit]:
    if not thermo_ids:
        return {}
    rows = session.scalars(
        select(ThermoWilhoit).where(ThermoWilhoit.thermo_id.in_(thermo_ids))
    ).all()
    return {w.thermo_id: w for w in rows}


def _load_group_additivity(
    session: Session, thermo_ids: list[int]
) -> dict[int, AppliedGroupAdditivity]:
    """Load the applied GA breakdown (scheme + components) per thermo id.

    At most one ``applied_group_additivity`` row exists per thermo
    (``thermo_id`` UNIQUE), so the result maps each thermo id to a single
    row. Only estimated thermo records have one; others are absent from the
    map and surface ``group_additivity=null`` in the read.
    """
    if not thermo_ids:
        return {}
    rows = session.scalars(
        select(AppliedGroupAdditivity)
        .where(AppliedGroupAdditivity.thermo_id.in_(thermo_ids))
        .options(
            selectinload(AppliedGroupAdditivity.scheme),
            selectinload(AppliedGroupAdditivity.components),
        )
    ).all()
    return {row.thermo_id: row for row in rows if row.thermo_id is not None}


def _build_group_additivity_block(
    applied: AppliedGroupAdditivity | None,
) -> GroupAdditivityBlock | None:
    """Build the read-layer GA block, or ``None`` when no breakdown exists."""
    if applied is None:
        return None
    scheme: GroupAdditivityScheme = applied.scheme
    components = sorted(applied.components, key=lambda c: c.id)
    return GroupAdditivityBlock(
        scheme_id=scheme.id,
        scheme_ref=scheme.public_ref,
        scheme_name=scheme.name,
        scheme_version=scheme.version,
        code_commit=scheme.code_commit,
        note=applied.note,
        components=[
            GroupAdditivityComponentBlock(
                component_kind=c.component_kind,
                group_label=c.group_label,
                count=c.count,
                h298_contribution_kj_mol=c.h298_contribution_kj_mol,
                s298_contribution_j_mol_k=c.s298_contribution_j_mol_k,
                cp298_contribution_j_mol_k=c.cp298_contribution_j_mol_k,
            )
            for c in components
        ],
    )


def _load_statmech_sources_grouped(
    session: Session, statmech_ids: set[int]
) -> dict[int, list[StatmechSourceCalculation]]:
    """Load source-calculation links for many statmech ids in one query.

    Each thermo record resolves its statmech basis PER RECORD from its own
    ``thermo.statmech_id``; the caller borrows the freq / SP / opt source
    calcs from that exact statmech (never an entry-wide pick; a record with
    no link borrows nothing). This helper fetches the
    ``StatmechSourceCalculation`` rows for the requested statmech ids in a
    single grouped ``SELECT`` and buckets them by ``statmech_id``.

    Every requested id is present in the returned mapping, keyed to a list
    that is empty when that statmech has no source-calc links, so callers can
    index without a missing-key check (preserving the prior per-id behavior).
    Rows within each id's list are ordered by ``(role, calculation_id)`` so
    downstream role-priority / evidence resolution is reproducible.
    """
    grouped: dict[int, list[StatmechSourceCalculation]] = {sid: [] for sid in statmech_ids}
    if not statmech_ids:
        return grouped
    rows = session.scalars(
        select(StatmechSourceCalculation)
        .where(StatmechSourceCalculation.statmech_id.in_(statmech_ids))
        .order_by(
            StatmechSourceCalculation.role,
            StatmechSourceCalculation.calculation_id,
        )
    ).all()
    for row in rows:
        grouped[row.statmech_id].append(row)
    return grouped


def _statmech_calc_id_for_role(
    statmech_sources: list[StatmechSourceCalculation],
    role: StatmechCalculationRole,
) -> int | None:
    """Return the first statmech-source calc id matching *role*, or ``None``."""
    for sc in statmech_sources:
        if sc.role == role:
            return sc.calculation_id
    return None


def _statmech_primary_calc_id(
    statmech_sources: list[StatmechSourceCalculation],
) -> int | None:
    """Pick a primary calculation id from statmech sources using the same
    role priority the thermo service uses (sp → composite → freq → opt).
    """
    for sc in statmech_sources:
        if _is_composite_link(sc):
            return sc.calculation_id
    for role in (
        StatmechCalculationRole.sp,
        StatmechCalculationRole.composite,
        StatmechCalculationRole.freq,
        StatmechCalculationRole.opt,
    ):
        calc_id = _statmech_calc_id_for_role(statmech_sources, role)
        if calc_id is not None:
            return calc_id
    if statmech_sources:
        return statmech_sources[0].calculation_id
    return None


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


def _calc_lot_meta(session: Session, calc_ids: set[int]) -> dict[int, dict]:
    if not calc_ids:
        return {}
    rows = session.execute(
        select(
            Calculation.id,
            Calculation.type,
            Calculation.lot_id,
            LevelOfTheory.public_ref,
            LevelOfTheory.method,
            LevelOfTheory.basis,
            LevelOfTheory.dispersion,
            LevelOfTheory.solvent,
            Calculation.software_release_id,
            SoftwareRelease.public_ref,
            Software.name,
            SoftwareRelease.version,
            CalculationGeometryValidation.validation_status,
            CalculationSCFStability.status,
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
        .join(
            CalculationGeometryValidation,
            CalculationGeometryValidation.calculation_id == Calculation.id,
            isouter=True,
        )
        .join(
            CalculationSCFStability,
            CalculationSCFStability.calculation_id == Calculation.id,
            isouter=True,
        )
        .where(Calculation.id.in_(calc_ids))
    ).all()
    schemes = composite_scheme_summaries(session, [row[2] for row in rows])
    names = catalogue_names(session)
    return {
        row[0]: {
            "type": row[1],
            "lot_id": row[2],
            "lot_ref": row[3],
            "lot_method": row[4],
            "lot_basis": row[5],
            "lot_method_name": names.method_name(row[4]),
            "lot_basis_name": names.basis_name(row[5]),
            "lot_dispersion": row[6],
            "lot_solvent": row[7],
            "composite_scheme": schemes.get(row[2]),
            "software_release_id": row[8],
            "software_release_ref": row[9],
            "software_name": row[10],
            "software_version": row[11],
            "geometry_validation": row[12],
            "scf_stability": row[13],
            "lot_core_treatment": row[14],
            "lot_aux_basis": row[15],
            "lot_cabs_basis": row[16],
            "lot_solvent_model": row[17],
            "lot_spin_treatment": row[18],
            "lot_relativistic_hamiltonian": row[19],
            "lot_pno_truncation": row[20],
            "lot_ri_approximation": row[21],
        }
        for row in rows
    }


def _calc_refs(session: Session, calc_ids: set[int]) -> dict[int, str]:
    """Bulk-load {calculation_id: public_ref} for a set of calc ids."""
    if not calc_ids:
        return {}
    rows = session.execute(
        select(Calculation.id, Calculation.public_ref).where(
            Calculation.id.in_(calc_ids)
        )
    ).all()
    return dict(rows)


def _load_statmech_refs(
    session: Session, statmech_ids: set[int]
) -> dict[int, str]:
    if not statmech_ids:
        return {}
    rows = session.execute(
        select(Statmech.id, Statmech.public_ref).where(
            Statmech.id.in_(statmech_ids)
        )
    ).all()
    return dict(rows)


def _load_software_release_summaries(
    session: Session, software_release_ids: set[int]
) -> dict[int, SoftwareReleaseSummary]:
    """Bulk-project ``software_release`` rows for the thermo's OWN FK.

    Distinct from ``_calc_lot_meta``, which projects a *calculation's*
    software. This loader is keyed by ``thermo.software_release_id``
    values and feeds ``ThermoProvenance.software_release``.
    """
    if not software_release_ids:
        return {}
    rows = session.execute(
        select(
            SoftwareRelease.id,
            SoftwareRelease.public_ref,
            Software.name,
            SoftwareRelease.version,
        )
        .join(Software, Software.id == SoftwareRelease.software_id)
        .where(SoftwareRelease.id.in_(software_release_ids))
    ).all()
    return {
        row[0]: SoftwareReleaseSummary(
            software_release_id=row[0],
            software_release_ref=row[1],
            software=row[2] or "",
            version=row[3],
        )
        for row in rows
    }


def _load_workflow_tool_release_summaries(
    session: Session, workflow_tool_release_ids: set[int]
) -> dict[int, WorkflowToolReleaseSummary]:
    """Bulk-project ``workflow_tool_release`` rows for the thermo's OWN FK.

    Feeds ``ThermoProvenance.workflow_tool_release`` (e.g. ARC 1.1.0, or the mechanism a CHEMKIN import names).
    """
    if not workflow_tool_release_ids:
        return {}
    rows = session.execute(
        select(
            WorkflowToolRelease.id,
            WorkflowToolRelease.public_ref,
            WorkflowTool.name,
            WorkflowToolRelease.version,
        )
        .join(WorkflowTool, WorkflowTool.id == WorkflowToolRelease.workflow_tool_id)
        .where(WorkflowToolRelease.id.in_(workflow_tool_release_ids))
    ).all()
    return {
        row[0]: WorkflowToolReleaseSummary(
            workflow_tool_release_id=row[0],
            workflow_tool_release_ref=row[1],
            workflow_tool=row[2],
            version=row[3],
        )
        for row in rows
    }


def _conformer_links(
    session: Session, calc_ids: set[int]
) -> dict[int, tuple[int, str, int, str]]:
    """Bulk-load {calculation_id: (obs_id, obs_ref, group_id, group_ref)}.

    Walks the only path from a calculation to a conformer basin:
    ``calculation.conformer_observation_id -> conformer_observation ->
    conformer_group`` (``conformer_observation_id`` is the load-bearing
    anchor; DAG dependency edges are opportunistic and not used here).
    Only calcs with a non-null ``conformer_observation_id`` appear in the
    result — a calc with none is simply absent, not mapped to ``None``.
    """
    if not calc_ids:
        return {}
    rows = session.execute(
        select(
            Calculation.id,
            ConformerObservation.id,
            ConformerObservation.public_ref,
            ConformerGroup.id,
            ConformerGroup.public_ref,
        )
        .join(
            ConformerObservation,
            ConformerObservation.id == Calculation.conformer_observation_id,
        )
        .join(
            ConformerGroup,
            ConformerGroup.id == ConformerObservation.conformer_group_id,
        )
        .where(Calculation.id.in_(calc_ids))
    ).all()
    return {row[0]: (row[1], row[2], row[3], row[4]) for row in rows}


# ---------------------------------------------------------------------------
# Inference helpers
# ---------------------------------------------------------------------------


def _fallback_temperature_range(
    *,
    row_min: float | None,
    row_max: float | None,
    nasa9_intervals: list[ThermoNASA9Interval] | None,
) -> tuple[float | None, float | None]:
    """Effective temperature range for a record with no NASA-7 block.

    Used only for the non-NASA-7 branch of the coverage computation; the
    NASA-7 branch is unchanged. A NASA-9 fit's real temperature span lives in
    its per-interval ``t_min_k`` / ``t_max_k`` bounds (both NOT NULL), so when
    interval rows exist their combined min/max span is used in preference to
    the row-level ``thermo.tmin_k`` / ``tmax_k``, which the uploader may leave
    NULL. ``ThermoWilhoit`` carries no temperature bounds, so wilhoit records
    (and scalar / tabulated records) fall through to the row-level bounds,
    which may themselves be NULL.
    """
    if nasa9_intervals:
        return (
            min(iv.t_min_k for iv in nasa9_intervals),
            max(iv.t_max_k for iv in nasa9_intervals),
        )
    return row_min, row_max


def _is_composite_link(sc: Any) -> bool:
    """A source link whose role is ``composite`` *and* whose calculation is one."""
    calculation = getattr(sc, "calculation", None)
    return (
        sc.role.value == "composite"
        and calculation is not None
        and calculation.type == CalculationType.composite
    )


def _primary_calc_id(sources: list[ThermoSourceCalculation]) -> int | None:
    # A calculation of type ``composite`` is the record's energy and so comes first
    # (R1). A calculation of another type linked under the role
    # ``composite`` is the legacy shape and keeps its old place in the priority.
    for sc in sources:
        if _is_composite_link(sc):
            return sc.calculation_id
    for role in _PRIMARY_CALC_ROLE_PRIORITY:
        for sc in sources:
            if sc.role == role:
                return sc.calculation_id
    return sources[0].calculation_id if sources else None


def _build_provenance(
    *,
    sources: list[ThermoSourceCalculation],
    calc_meta: dict[int, dict],
    calc_refs: dict[int, str],
    statmech_id: int | None,
    statmech_refs: dict[int, str],
    statmech_sources: list[StatmechSourceCalculation],
    thermo_software: SoftwareReleaseSummary | None,
    thermo_workflow_tool: WorkflowToolReleaseSummary | None,
    conformer_links: Mapping[int, tuple[int | None, str | None, int | None, str | None]],
    withheld_calc_ids: Collection[int] = frozenset(),
) -> ThermoProvenance:
    """Build a ``ThermoProvenance`` block for one thermo record.

    When the thermo's own
    ``ThermoSourceCalculation`` rows are empty or do not cover a role,
    fall back to the record's resolved statmech ``StatmechSourceCalculation``
    rows for that role. Explicit thermo sources always win. This makes
    computed-thermo provenance reflect the freq / SP / LoT / software
    that live on the statmech the thermo derives from, instead of
    coming back uniformly ``null``.

    ``statmech_id`` is the record's own ``thermo.statmech_id`` FK, or None
    when it has none (never an entry-wide pick). ``statmech_sources``
    are that same statmech's source calcs (empty when unlinked) — so the
    surfaced ``statmech_ref`` and the statmech-derived source calcs always
    come from the one statmech the record actually links to.

    ``thermo_software`` / ``thermo_workflow_tool`` are the record's OWN
    software/tool provenance, already resolved by the caller from
    ``thermo.software_release_id`` / ``thermo.workflow_tool_release_id``
    (bulk-loaded — never touched here, never substituted with the
    calculation's). The two must never be
    conflated, in either direction.

    ``conformer_links`` maps calculation id -> conformer link tuple (see
    ``_conformer_links``). The conformer this thermo record traces to is
    resolved from the SAME primary calculation used for
    ``primary_calculation`` / ``level_of_theory`` above — not an
    independent pick — so a record with no resolvable primary calculation
    (population B: no source calcs at all) reports no conformer either.

    Slots are picked from EVERY link, never from a profile-filtered subset: which calculation is the
    primary / freq / sp must not depend on the profile, or a withheld pick would let the picker fall through
    to a different, shown calculation. A ref the profile withholds is removed afterwards, at the response
    boundary (``ref_guard``), which only ever empties a slot. The primary's own level and software are facts
    about that calculation: when it is withheld they are null with it, never read from another.
    """
    primary_calc_id_v = _primary_calc_id(sources)
    # Fall back to a statmech-derived primary when thermo declared none.
    if primary_calc_id_v is None:
        primary_calc_id_v = _statmech_primary_calc_id(statmech_sources)
    primary_meta = calc_meta.get(primary_calc_id_v) if primary_calc_id_v else None
    if primary_calc_id_v in withheld_calc_ids:
        primary_meta = None

    primary_calc_summary: CalculationEvidenceSummary | None = None
    primary_lot: LevelOfTheorySummary | None = None

    if primary_meta is not None:
        primary_lot = _lot_summary(primary_meta)
    if primary_meta is not None:
        gv = primary_meta["geometry_validation"]
        scf = primary_meta["scf_stability"]
        primary_calc_summary = CalculationEvidenceSummary(
            calculation_id=primary_calc_id_v,
            calculation_ref=calc_refs.get(primary_calc_id_v),
            calculation_type=primary_meta["type"].value,
            converged=None,
            geometry_validation_status=gv.value if gv is not None else "not_present",
            scf_stability_status=scf.value if scf is not None else "not_present",
            level_of_theory=_lot_summary(primary_meta),
            software=_sw_summary(primary_meta),
        )

    freq_calc_id = _calc_id_for_role(sources, ThermoCalculationRole.freq)
    if freq_calc_id is None:
        freq_calc_id = _statmech_calc_id_for_role(
            statmech_sources, StatmechCalculationRole.freq
        )
    sp_calc_id = _calc_id_for_role(sources, ThermoCalculationRole.sp)
    if sp_calc_id is None:
        sp_calc_id = _statmech_calc_id_for_role(
            statmech_sources, StatmechCalculationRole.sp
        )


    conformer_link = (
        conformer_links.get(primary_calc_id_v)
        if primary_calc_id_v is not None and primary_calc_id_v not in withheld_calc_ids
        else None
    )
    if conformer_link is not None:
        conf_obs_id, conf_obs_ref, conf_group_id, conf_group_ref = conformer_link
    else:
        conf_obs_id = conf_obs_ref = conf_group_id = conf_group_ref = None

    # ``statmech_id`` is the thermo's own FK (None when unlinked). The
    # surfaced ref and the statmech-derived source calcs above therefore come
    # from the exact statmech this record links to.
    return ThermoProvenance(
        primary_calculation=primary_calc_summary,
        level_of_theory=primary_lot,
        software_release=thermo_software,
        workflow_tool_release=thermo_workflow_tool,
        statmech_id=statmech_id,
        statmech_ref=statmech_refs.get(statmech_id) if statmech_id is not None else None,
        freq_calculation_id=freq_calc_id,
        freq_calculation_ref=calc_refs.get(freq_calc_id) if freq_calc_id is not None else None,
        sp_calculation_id=sp_calc_id,
        sp_calculation_ref=calc_refs.get(sp_calc_id) if sp_calc_id is not None else None,
        conformer_observation_id=conf_obs_id,
        conformer_observation_ref=conf_obs_ref,
        conformer_group_id=conf_group_id,
        conformer_group_ref=conf_group_ref,
    )


def _calc_id_for_role(
    sources: list[ThermoSourceCalculation], role: ThermoCalculationRole
) -> int | None:
    for sc in sources:
        if sc.role == role:
            return sc.calculation_id
    return None


def _lot_summary(meta: dict) -> LevelOfTheorySummary | None:
    lot_id = meta["lot_id"]
    if lot_id is None:
        return None
    return LevelOfTheorySummary(
        level_of_theory_id=lot_id,
        level_of_theory_ref=meta["lot_ref"],
        method=meta["lot_method"] or "",
        basis=meta["lot_basis"],
        method_name=meta["lot_method_name"],
        basis_name=meta["lot_basis_name"],
        dispersion=meta["lot_dispersion"],
        solvent=meta["lot_solvent"],
        core_treatment=meta["lot_core_treatment"],
        aux_basis=meta["lot_aux_basis"],
        cabs_basis=meta["lot_cabs_basis"],
        solvent_model=meta["lot_solvent_model"],
        spin_treatment=meta["lot_spin_treatment"],
        relativistic_hamiltonian=meta["lot_relativistic_hamiltonian"],
        pno_truncation=meta["lot_pno_truncation"],
        ri_approximation=meta["lot_ri_approximation"],
        composite_scheme=meta.get("composite_scheme"),
    )


#: Roles :func:`derive_levels` (R1) knows about. Mirrors the identically
#: named constant in ``app.services.scientific_read.statmech`` -- kept as
#: two copies rather than a shared import because each is scoped to its
#: own module's role-collection helper and a shared constant here would
#: only save one line while adding a cross-module dependency for it.
_LEVELS_ROLES = ("opt", "freq", "sp", "composite", "imported")


def _calc_ids_by_role(
    rows: list[ThermoSourceCalculation] | list[StatmechSourceCalculation],
) -> dict[str, list[int]]:
    """Role -> every linked calculation id, lowest first, restricted to the
    R1 roles. Every id, not only the lowest -- ``derive_levels`` needs the
    full set to detect (and report as ``"ambiguous"``) linked ``sp``s that
    disagree on level of theory."""
    by_role: dict[str, list[int]] = {}
    for row in rows:
        role = row.role.value
        if role in _LEVELS_ROLES:
            by_role.setdefault(role, []).append(row.calculation_id)
    for ids in by_role.values():
        ids.sort()
    return by_role


def _thermo_role_calc_id_lists(
    sources: list[ThermoSourceCalculation],
    statmech_sources: list[StatmechSourceCalculation],
) -> dict[str, list[int]]:
    """Role -> calc id list for R1, thermo's own links winning per role.

    Mirrors the fallback style ``_build_provenance`` already uses for its
    ``freq_calculation_id`` / ``sp_calculation_id`` fields (thermo's own
    ``ThermoSourceCalculation`` wins; the statmech basis fills in any role
    thermo does not cover) -- R6's "inherit the statmech's levels" in the
    common case where a computed thermo declares none of its own. "Wins"
    is per role and all-or-nothing: if thermo links any calculation under
    a role, its list for that role replaces the statmech basis's entirely
    (never merged), the same way the single-calc-id version did.
    """
    role_calc_ids = _calc_ids_by_role(statmech_sources)
    role_calc_ids.update(_calc_ids_by_role(sources))
    return role_calc_ids


def _lot_summary_from_id(
    calc_meta_by_lot_id: dict[int, dict],
    lot_id: int | None,
    fallback: dict[int, LevelOfTheorySummary] | None = None,
) -> LevelOfTheorySummary | None:
    if lot_id is None:
        return None
    meta = calc_meta_by_lot_id.get(lot_id)
    if meta is not None:
        return _lot_summary(meta)
    # A level no linked calculation ran at (a composite recipe's internal level).
    return (fallback or {}).get(lot_id)


def _build_levels_thermo(
    *,
    sources: list[ThermoSourceCalculation],
    statmech_sources: list[StatmechSourceCalculation],
    calc_meta: dict[int, dict],
    calc_meta_by_lot_id: dict[int, dict],
    freq_calc_ids: set[int],
    composite_facts: dict[int, CompositeRoleFacts],
    recipe_level_summaries: dict[int, LevelOfTheorySummary],
    composite_verifications: dict[int, CompositeEnergyVerification],
    withheld_calc_ids: Collection[int] = frozenset(),
) -> tuple[ScientificLevelsSummary, LevelPlan]:
    """R1 for one thermo record: derive its geometry/frequency/energy levels.

    The derivation reads every link. A level whose supplying calculations are all in ``withheld_calc_ids`` (the evidence
    rule: rejected or deprecated under ``curated``) is then nulled with its source, never re-derived from what is
    left.

    Delegates the actual priority decision to
    :func:`app.services.calculation_levels.derive_levels` -- the same
    function ``scientific_read.statmech._build_levels`` calls -- so the
    two products cannot silently disagree about what "the energy level"
    means. Only the *lookup* differs: this module already has a bulk
    calc-metadata dict in hand (``calc_meta`` / ``calc_meta_by_lot_id``),
    so it turns the derived lot ids back into full
    :class:`LevelOfTheorySummary` objects without a further query.
    """
    role_calc_ids = _thermo_role_calc_id_lists(sources, statmech_sources)

    def is_composite(cid: int) -> bool:
        return calc_meta[cid]["type"] == CalculationType.composite

    def linked(role: str) -> list[tuple[int, RoleCalcInfo]]:
        if role == "composite":
            # Only a calculation of type ``composite`` is a composite energy;
            # the legacy shape is read through ``legacy_linked``.
            return [
                (
                    cid,
                    composite_role_info(
                        calc_meta[cid]["lot_id"], cid in freq_calc_ids, composite_facts.get(cid)
                    ),
                )
                for cid in role_calc_ids.get(role, [])
                if cid in calc_meta and is_composite(cid)
            ]
        return [
            (cid, RoleCalcInfo(lot_id=calc_meta[cid]["lot_id"], carries_frequencies=cid in freq_calc_ids))
            for cid in role_calc_ids.get(role, [])
            if cid in calc_meta
        ]

    legacy_linked = [
        (cid, RoleCalcInfo(lot_id=calc_meta[cid]["lot_id"], carries_frequencies=cid in freq_calc_ids))
        for cid in role_calc_ids.get("composite", [])
        if cid in calc_meta and not is_composite(cid)
    ]
    roles = {
        "opts": linked("opt"),
        "freqs": linked("freq"),
        "sps": linked("sp"),
        "composites": linked("composite"),
        "importeds": linked("imported"),
        "legacy_composites": legacy_linked,
    }
    derived = derive_levels(
        opts=[info for _, info in roles["opts"]],
        freqs=[info for _, info in roles["freqs"]],
        sps=[info for _, info in roles["sps"]],
        composites=[info for _, info in roles["composites"]],
        importeds=[info for _, info in roles["importeds"]],
        legacy_composites=[info for _, info in roles["legacy_composites"]],
    )
    plan = make_level_plan(level_suppliers(derived, **roles), withheld_calc_ids)
    derived = withhold_levels_from_calculations(derived, withheld=withheld_calc_ids, **roles)
    shown_composite_ids = [
        cid for cid in role_calc_ids.get("composite", []) if cid in calc_meta and is_composite(cid) and cid not in withheld_calc_ids
    ]
    geometry = _lot_summary_from_id(calc_meta_by_lot_id, derived.geometry_lot_id, recipe_level_summaries)
    frequency = _lot_summary_from_id(calc_meta_by_lot_id, derived.frequency_lot_id, recipe_level_summaries)
    energy = _lot_summary_from_id(calc_meta_by_lot_id, derived.energy_lot_id)
    software = level_software(
        plan,
        {
            cid: _sw_summary(calc_meta[cid])
            for _, supplier_ids in plan.suppliers.values()
            for cid in supplier_ids
            if cid in calc_meta
        },
        shown={level for level, summary in (("geometry", geometry), ("frequency", frequency), ("energy", energy)) if summary},
    )
    levels = ScientificLevelsSummary(
        geometry=geometry,
        frequency=frequency,
        energy=energy,
        energy_source=derived.energy_source,
        geometry_source=derived.geometry_source,
        frequency_source=derived.frequency_source,
        geometry_software_release=software["geometry"],
        frequency_software_release=software["frequency"],
        energy_software_release=software["energy"],
        composite_energy_verification=record_composite_verification(
            energy_source=derived.energy_source,
            typed_composite_ids=shown_composite_ids,
            verifications=composite_verifications,
        ),
        legacy_composite_shape=legacy_composite_shape(
            composite_role_on_non_composite=any(
                cid in calc_meta and not is_composite(cid) and cid not in withheld_calc_ids
                for cid in role_calc_ids.get("composite", [])
            ),
            geometry=geometry,
            geometry_source=derived.geometry_source,
            frequency=frequency,
            frequency_source=derived.frequency_source,
            energy=energy,
            energy_source=derived.energy_source,
        ),
    )
    return levels, plan


def _calc_ids_with_freq_result(session: Session, calc_ids: set[int]) -> set[int]:
    """Which of *calc_ids* have a ``calc_freq_result`` row.

    R1's "opt carries frequencies" test: an optimisation and its
    frequencies were sometimes computed in a single combined job, so the
    calculation linked under the 'opt' role may itself have frequency
    results even with no separate 'freq' link.
    """
    if not calc_ids:
        return set()
    return set(
        session.scalars(
            select(CalculationFreqResult.calculation_id).where(
                CalculationFreqResult.calculation_id.in_(calc_ids)
            )
        ).all()
    )


def _sw_summary(meta: dict) -> SoftwareReleaseSummary | None:
    sr_id = meta["software_release_id"]
    if sr_id is None:
        return None
    return SoftwareReleaseSummary(
        software_release_id=sr_id,
        software_release_ref=meta["software_release_ref"],
        software=meta["software_name"] or "",
        version=meta["software_version"],
    )


def _evidence_breakdown(
    *,
    thermo: Thermo,
    sources: list[ThermoSourceCalculation],
    has_statmech_link: bool,
    statmech_sources: list[StatmechSourceCalculation],
    nasa_present: bool,
    points_count: int,
    has_nasa9: bool = False,
    has_wilhoit: bool = False,
    geom_vals: dict[int, ValidationStatus],
    scf_vals: dict[int, SCFStabilityStatus],
    withheld_calc_ids: Collection[int] = frozenset(),
) -> EvidenceCompletenessBreakdown:
    """Thermo L1 checklist, max=8.

    For computed thermo
    that derives from a statmech without denormalized thermo-source
    rows, count the statmech's freq / SP / opt source calculations
    toward the checklist. Direct thermo source-calculation rows still
    win when present; the rows of the statmech the record is LINKED to
    (``thermo.statmech_id``) fill the roles it lacks. A record with no
    link counts only its own sources and ``has_statmech_source`` is false
    (never borrow). The predicate names and ``max`` are unchanged.
    """
    # Evidence rule: the role targets are chosen from EVERY link, then a withheld target is dropped; a role is
    # never filled from another link because the first was withheld. The role flags count the links that are shown.
    shown_sources = [sc for sc in sources if sc.calculation_id not in withheld_calc_ids]
    shown_statmech_sources = [sc for sc in statmech_sources if sc.calculation_id not in withheld_calc_ids]
    statmech_roles = {sc.role for sc in shown_statmech_sources}
    has_sources = len(shown_sources) > 0 or len(shown_statmech_sources) > 0
    has_statmech = has_statmech_link

    source_roles = {sc.role for sc in shown_sources}
    has_freq_evidence = (
        ThermoCalculationRole.freq in source_roles
        or StatmechCalculationRole.freq in statmech_roles
    )
    has_sp_or_energy_evidence = (
        ThermoCalculationRole.sp in source_roles
        or ThermoCalculationRole.composite in source_roles
        or StatmechCalculationRole.sp in statmech_roles
        or StatmechCalculationRole.composite in statmech_roles
    )
    has_temperature_dependent_model = (
        nasa_present or has_nasa9 or has_wilhoit or points_count >= 2
    )

    has_uncertainty = any(
        v is not None
        for v in (thermo.h298_uncertainty_kj_mol, thermo.s298_uncertainty_j_mol_k)
    )

    # Geometry validation: target = opt source calc, falling back to the
    # statmech's opt source if thermo declared none.
    opt_calc_id = _calc_id_for_role(sources, ThermoCalculationRole.opt)
    if opt_calc_id is None:
        opt_calc_id = _statmech_calc_id_for_role(
            statmech_sources, StatmechCalculationRole.opt
        )
    has_geom_val = False
    if opt_calc_id is not None and opt_calc_id not in withheld_calc_ids:
        gv = geom_vals.get(opt_calc_id)
        has_geom_val = gv in {ValidationStatus.passed, ValidationStatus.warning}

    # SCF stability: target = sp source calc (else the linked statmech's sp).
    sp_calc_id = _calc_id_for_role(sources, ThermoCalculationRole.sp)
    if sp_calc_id is None:
        sp_calc_id = _statmech_calc_id_for_role(
            statmech_sources, StatmechCalculationRole.sp
        )
    has_scf = False
    if sp_calc_id is not None and sp_calc_id not in withheld_calc_ids:
        s = scf_vals.get(sp_calc_id)
        has_scf = s in {SCFStabilityStatus.stable, SCFStabilityStatus.stabilized}

    checklist = {
        "has_source_calculations": has_sources,
        "has_statmech_source": has_statmech,
        "has_frequency_evidence": has_freq_evidence,
        "has_sp_or_energy_evidence": has_sp_or_energy_evidence,
        "has_temperature_dependent_model": has_temperature_dependent_model,
        "has_uncertainty": has_uncertainty,
        "has_geometry_validation": has_geom_val,
        "has_scf_stability": has_scf,
    }
    return EvidenceCompletenessBreakdown(
        score=sum(checklist.values()),
        max=len(checklist),
        checklist=checklist,
    )


_STORED_KIND_TO_QUERY: dict[ThermoModelKind, ThermoModelKindQuery] = {
    ThermoModelKind.nasa7: ThermoModelKindQuery.nasa,
    ThermoModelKind.nasa9: ThermoModelKindQuery.nasa9,
    ThermoModelKind.wilhoit: ThermoModelKindQuery.wilhoit,
    ThermoModelKind.tabulated: ThermoModelKindQuery.points,
    ThermoModelKind.scalar: ThermoModelKindQuery.scalar,
}


def _classify_model_kind(
    thermo: Thermo,
    *,
    has_nasa: bool,
    has_nasa9: bool,
    has_wilhoit: bool,
    has_points: bool,
) -> ThermoModelKindQuery:
    """Map the stored ``thermo.model_kind`` to the read query enum.

    When ``thermo.model_kind`` is set it wins (nasa7→nasa, nasa9→nasa9,
    wilhoit→wilhoit, tabulated→points, scalar→scalar). When it is NULL —
    legacy rows the backfill could not classify — fall back to deriving the
    kind from which child rows exist.
    """
    if thermo.model_kind is not None:
        return _STORED_KIND_TO_QUERY[thermo.model_kind]
    if has_nasa:
        return ThermoModelKindQuery.nasa
    if has_nasa9:
        return ThermoModelKindQuery.nasa9
    if has_wilhoit:
        return ThermoModelKindQuery.wilhoit
    if has_points:
        return ThermoModelKindQuery.points
    return ThermoModelKindQuery.scalar


def _build_nasa9_blocks(
    intervals: list[ThermoNASA9Interval],
) -> list[ThermoNASA9IntervalBlock]:
    return [
        ThermoNASA9IntervalBlock(
            interval_index=iv.interval_index,
            t_min_k=iv.t_min_k,
            t_max_k=iv.t_max_k,
            a1=iv.a1,
            a2=iv.a2,
            a3=iv.a3,
            a4=iv.a4,
            a5=iv.a5,
            a6=iv.a6,
            a7=iv.a7,
            a8=iv.a8,
            a9=iv.a9,
        )
        for iv in intervals
    ]


def _build_wilhoit_block(wilhoit: ThermoWilhoit) -> ThermoWilhoitBlock:
    return ThermoWilhoitBlock(
        cp0_j_mol_k=wilhoit.cp0_j_mol_k,
        cp_inf_j_mol_k=wilhoit.cp_inf_j_mol_k,
        b_k=wilhoit.b_k,
        a0=wilhoit.a0,
        a1=wilhoit.a1,
        a2=wilhoit.a2,
        a3=wilhoit.a3,
        h0_kj_mol=wilhoit.h0_kj_mol,
        s0_j_mol_k=wilhoit.s0_j_mol_k,
    )


def _build_nasa_block(nasa: ThermoNASA) -> ThermoNASABlock:
    return ThermoNASABlock(
        t_low=nasa.t_low,
        t_mid=nasa.t_mid,
        t_high=nasa.t_high,
        low_temperature_coefficients=[
            nasa.a1, nasa.a2, nasa.a3, nasa.a4, nasa.a5, nasa.a6, nasa.a7
        ],
        high_temperature_coefficients=[
            nasa.b1, nasa.b2, nasa.b3, nasa.b4, nasa.b5, nasa.b6, nasa.b7
        ],
    )


# ---------------------------------------------------------------------------
# Echo + empty
# ---------------------------------------------------------------------------


def _filter_echo(request: ThermoReadRequest) -> dict[str, object]:
    echo: dict[str, object] = {}
    if request.coverage_temperature_min_k is not None:
        echo["coverage_temperature_min_k"] = request.coverage_temperature_min_k
    if request.coverage_temperature_max_k is not None:
        echo["coverage_temperature_max_k"] = request.coverage_temperature_max_k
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
    species_entry_id: int,
    species_entry_ref: str,
    request: ThermoReadRequest,
    includes: set[str],
    offset: int,
    limit: int,
) -> ScientificSpeciesThermoResponse:
    reference_tier.ensure_reference_count(SubmissionRecordType.thermo)
    return ScientificSpeciesThermoResponse(
        request=RequestEcho(
            filter=_filter_echo(request),
            sort=_DEFAULT_SORT_ECHO,
            include=sorted(includes),
        ),
        species_entry_id=species_entry_id,
        species_entry_ref=species_entry_ref,
        review_summary=review_summary([]),
        records=[],
        pagination=build_pagination(
            offset=offset, limit=limit, returned=0, total=0
        ),
    )
