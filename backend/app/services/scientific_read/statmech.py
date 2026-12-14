"""Service implementations for the scientific statmech read surface.

One detail surface today; search ships in a sibling module:

- ``GET /scientific/statmech/{ref_or_id}`` — one statmech record.

Statmech rows attach at the **species_entry** level (direct FK), not
at the conformer level. Frequencies live on ``calc_freq_result`` of
the source freq calculation(s), not on the statmech row itself —
``include=frequencies`` therefore surfaces a list of source freq
calculation refs plus the resolved scaling factor; full mode arrays
remain behind ``GET /scientific/calculations/{ref}``.
"""

from __future__ import annotations

from sqlalchemy import and_, exists, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.api.errors import not_found
from app.db.models.calculation import (
    Calculation,
    CalculationDependency,
    CalculationFreqResult,
    CalculationHessian,
    CalculationInputGeometry,
    CalculationOutputGeometry,
)
from app.db.models.common import (
    CalculationType,
    RecordReviewStatus,
    StatmechCalculationRole,
    SubmissionRecordType,
)
from app.db.models.energy_correction import FrequencyScaleFactor
from app.db.models.level_of_theory import LevelOfTheory
from app.db.models.literature import Literature
from app.db.models.reaction import ReactionEntry
from app.db.models.record_review import RecordReview
from app.db.models.software import Software, SoftwareRelease
from app.db.models.species import ConformerGroup, Species, SpeciesEntry
from app.db.models.statmech import (
    Statmech,
    StatmechElectronicLevel,
    StatmechSourceCalculation,
    StatmechTorsion,
    StatmechTorsionDefinition,
)
from app.db.models.transition_state import TransitionState, TransitionStateEntry
from app.db.models.workflow import WorkflowTool, WorkflowToolRelease
from app.schemas.reads.scientific_common import (
    LevelOfTheorySummary,
    LiteratureSummary,
    RecordReviewBadge,
    ScientificLevelsSummary,
    SoftwareReleaseSummary,
    SupersessionNotice,
    WorkflowToolReleaseSummary,
)
from app.schemas.reads.scientific_statmech import (
    AvailableStatmechSections,
    RequestEcho,
    ScientificStatmechDetailResponse,
    ScientificStatmechRecord,
    StatmechConformerContextItem,
    StatmechCoreBlock,
    StatmechCurvatureWitness,
    StatmechElectronicLevelSummary,
    StatmechEvidenceSummary,
    StatmechFrequenciesSummary,
    StatmechFrequencyScaleFactorSummary,
    StatmechReviewEntry,
    StatmechSourceCalculationSummary,
    StatmechSpeciesContext,
    StatmechTorsionCoordinateSummary,
    StatmechTorsionSummary,
    StatmechTransitionStateContext,
)
from app.services.calculation_levels import (
    RoleCalcInfo,
    derive_levels,
    level_suppliers,
    withhold_levels_from_calculations,
)
from app.services.composite_verification import verify_composite_calculations
from app.services.deposit_warnings import deposit_warning_envelope
from app.services.scientific_read.catalogue_names import catalogue_names
from app.services.scientific_read.common import (
    attach_rests_on,
    evidence_withheld_predicate,
    fetch_review_badges,
    review_summary,
    validate_includes,
)
from app.services.scientific_read.composite_annotations import (
    legacy_composite_shape,
    record_composite_verification,
)
from app.services.scientific_read.composite_binding import (
    composite_scheme_summaries,
    composite_scheme_summary,
)
from app.services.scientific_read.composite_recipe import (
    composite_role_facts,
    composite_role_info,
)
from app.services.scientific_read.declared_levels import (
    load_declared_energy_summaries,
)
from app.services.scientific_read.handles import resolve_statmech_handle
from app.services.scientific_read.internal_ids import (
    filter_internal_ids_from_resolved,
)
from app.services.scientific_read.role_settings import (
    LevelPlan,
    attach_calculation_settings,
    level_software,
    make_level_plan,
)
from app.services.scientific_read.species_identity import (
    ENTRY_FACET_COLUMNS,
    STEREO_DISPLAY,
    entry_facets_of,
    species_entry_label_for,
)
from app.services.scientific_read.supersession import fetch_supersession_notices
from app.services.scientific_read.trust_floor import evaluate_shown_statmech
from app.services.trust import (
    TrustFragment,
    build_trust_fragment,
)

# ---------------------------------------------------------------------------
# Include policy
# ---------------------------------------------------------------------------


# Public include tokens shared by every scientific statmech surface —
# detail, species-entry subresource and search alike.
#
# ``trust`` is legal on the search surface too: the search materializer
# applies ``_TRUST_EAGER_LOADS`` to the page query, so the 19-entry chain the
# evaluator walks is paid once per page and never once per record.
_LEGAL_INCLUDE_TOKENS: set[str] = {
    "source_calculations",
    "torsions",
    "electronic_levels",
    "frequencies",
    "conformers",
    "review",
    "calculation_settings",
    "internal_ids",
    "assessments",
    "trust",
    "all",
}
# ``trust`` is internal-tokenized like ``internal_ids`` and ``assessments``:
# ``include=all`` never expands to it, so no caller buys the evidence graph
# by convenience. It has to be asked for by name.
_INTERNAL_INCLUDE_TOKENS: set[str] = {"internal_ids", "assessments", "trust"}

# Kept as the name the detail and species-entry subresource surfaces cite.
# The two sets are now identical because ``trust`` is legal everywhere; the
# alias survives so its importers keep reading as statements about *their*
# surface rather than about a set they happen to share.
_DETAIL_LEGAL_INCLUDE_TOKENS: set[str] = _LEGAL_INCLUDE_TOKENS
_TRUST_EAGER_LOADS = (
    selectinload(Statmech.species_entry),
    # The owner-scoped rubric for a transition-state-owned record reads this relationship
    # (``transition_state_entry_present``); without the load it is a lazy query per row.
    selectinload(Statmech.transition_state_entry),
    selectinload(Statmech.frequency_scale_factor),
    selectinload(Statmech.torsions).selectinload(StatmechTorsion.coordinates),
    selectinload(Statmech.torsions)
    .selectinload(StatmechTorsion.source_scan_calculation)
    .selectinload(Calculation.artifacts),
    selectinload(Statmech.torsions)
    .selectinload(StatmechTorsion.source_scan_calculation)
    .selectinload(Calculation.geometry_validation),
    selectinload(Statmech.torsions)
    .selectinload(StatmechTorsion.source_scan_calculation)
    .selectinload(Calculation.scan_result),
    selectinload(Statmech.source_calculations)
    .selectinload(StatmechSourceCalculation.calculation)
    .selectinload(Calculation.lot),
    selectinload(Statmech.source_calculations)
    .selectinload(StatmechSourceCalculation.calculation)
    .selectinload(Calculation.software_release),
    selectinload(Statmech.source_calculations)
    .selectinload(StatmechSourceCalculation.calculation)
    .selectinload(Calculation.workflow_tool_release),
    selectinload(Statmech.source_calculations)
    .selectinload(StatmechSourceCalculation.calculation)
    .selectinload(Calculation.artifacts),
    selectinload(Statmech.source_calculations)
    .selectinload(StatmechSourceCalculation.calculation)
    .selectinload(Calculation.geometry_validation),
    selectinload(Statmech.source_calculations)
    .selectinload(StatmechSourceCalculation.calculation)
    .selectinload(Calculation.scf_stability),
    selectinload(Statmech.source_calculations)
    .selectinload(StatmechSourceCalculation.calculation)
    .selectinload(Calculation.sp_result),
    selectinload(Statmech.source_calculations)
    .selectinload(StatmechSourceCalculation.calculation)
    .selectinload(Calculation.opt_result),
    selectinload(Statmech.source_calculations)
    .selectinload(StatmechSourceCalculation.calculation)
    .selectinload(Calculation.freq_result),
    selectinload(Statmech.source_calculations)
    .selectinload(StatmechSourceCalculation.calculation)
    .selectinload(Calculation.irc_result),
    selectinload(Statmech.source_calculations)
    .selectinload(StatmechSourceCalculation.calculation)
    .selectinload(Calculation.scan_result),
    selectinload(Statmech.source_calculations)
    .selectinload(StatmechSourceCalculation.calculation)
    .selectinload(Calculation.path_search_result),
    selectinload(Statmech.source_calculations)
    .selectinload(StatmechSourceCalculation.calculation)
    .selectinload(Calculation.child_dependencies)
    .selectinload(CalculationDependency.parent_calculation)
    .selectinload(Calculation.geometry_validation),
    # The opt-source check asks whether a calculation is a single atom's: its
    # geometries' atom counts, loaded per page, not per record.
    selectinload(Statmech.source_calculations)
    .selectinload(StatmechSourceCalculation.calculation)
    .selectinload(Calculation.input_geometries)
    .selectinload(CalculationInputGeometry.geometry),
    selectinload(Statmech.source_calculations)
    .selectinload(StatmechSourceCalculation.calculation)
    .selectinload(Calculation.output_geometries)
    .selectinload(CalculationOutputGeometry.geometry),
)

# Public seam for consumers that must load the same evidence graph before
# calling ``evaluate_loaded_statmech``.
STATMECH_TRUST_EAGER_LOADS = _TRUST_EAGER_LOADS


# ---------------------------------------------------------------------------
# Detail
# ---------------------------------------------------------------------------


def get_statmech(
    session: Session,
    *,
    statmech_handle: str,
    include: list[str] | None = None,
    with_sources: bool = False,
) -> ScientificStatmechDetailResponse:
    """Resolve a statmech handle and return its scientific projection.

    Path-handle semantics match the rest of the scientific surface:

    - Integer string: SELECT by id.
    - Public ref ``sm_…``: SELECT by ``public_ref``.
    - Wrong prefix: 422 ``handle_type_mismatch``.
    - Malformed: 422 ``invalid_handle``.
    - Missing row: 404.

    Default response carries the statmech core block + species
    context + optional frequency-scale-factor / software / workflow /
    literature provenance pointers + bounded evidence and
    available_sections summaries. Heavy include blocks
    (``source_calculations`` / ``torsions`` / ``electronic_levels`` /
    ``frequencies`` / ``conformers`` / ``review``) populate only when
    the caller opts in.
    """
    includes = validate_includes(
        include or [],
        _DETAIL_LEGAL_INCLUDE_TOKENS,
        "/scientific/statmech/{statmech_ref_or_id}",
        internal_tokens=_INTERNAL_INCLUDE_TOKENS | {"trust"},
    )
    includes = filter_internal_ids_from_resolved(includes)

    sm_id = resolve_statmech_handle(session, statmech_handle)
    if "trust" in includes:
        sm = session.scalars(
            select(Statmech)
            .where(Statmech.id == sm_id)
            .options(*_TRUST_EAGER_LOADS)
        ).one_or_none()
    else:
        sm = session.get(Statmech, sm_id)
    if sm is None:  # pragma: no cover — defended by resolver 404
        raise not_found("statmech", row_id=sm_id, code="handle_not_found")

    badge = _load_review_badge(session, sm.id, with_sources=with_sources)
    # Unconditional correction notice: a reader who cited this statmech must
    # be told it was replaced without having to ask.
    supersessions = fetch_supersession_notices(
        session,
        record_type=SubmissionRecordType.statmech,
        record_ids=[sm.id],
    )
    record = build_statmech_record(
        session,
        sm=sm,
        badge=badge,
        includes=includes,
        supersession=supersessions.get(sm.id),
    )
    if "calculation_settings" in includes:
        attach_calculation_settings(session, [record])

    return ScientificStatmechDetailResponse(
        request=RequestEcho(include=sorted(includes)),
        review_summary=review_summary([badge]),
        record=record,
        **deposit_warning_envelope(
            session, SubmissionRecordType.statmech, {sm.id: sm.public_ref}
        ),
    )


# ---------------------------------------------------------------------------
# Shared per-record builder (reused by search)
# ---------------------------------------------------------------------------


def build_statmech_record(
    session: Session,
    *,
    sm: Statmech,
    badge: RecordReviewBadge,
    includes: set[str],
    supersession: SupersessionNotice | None = None,
) -> ScientificStatmechRecord:
    """Project one Statmech row into the public scientific record shape.

    Exported so the statmech search service can produce records with
    the same shape as the detail endpoint. Caller passes the resolved
    include set (after `validate_includes` and the internal-ids policy).
    """
    # A statmech row has exactly one subject. Attributing a TS-owned record to
    # an empty species stand-in fabricated a species context that does not
    # exist; leave ``species`` genuinely None and describe the TS instead.
    species_context = (
        _build_species_context(session, sm.species_entry_id)
        if sm.species_entry_id is not None
        else None
    )
    transition_state_context = (
        _build_transition_state_context(session, sm.transition_state_entry_id)
        if sm.transition_state_entry_id is not None
        else None
    )
    fsf_summary = _build_fsf_summary(session, sm.frequency_scale_factor_id)
    fsf_value = fsf_summary.value if fsf_summary is not None else None

    sw_summary = _build_software_summary(session, sm.software_release_id)
    wf_summary = _build_workflow_summary(session, sm.workflow_tool_release_id)
    lit_summary = _build_literature_summary(session, sm.literature_id)

    source_rows, withheld_source_calc_ids = _load_source_rows(session, sm.id)
    torsion_rows, withheld_scan_calc_ids = _load_torsion_rows(session, sm.id)
    # Evidence rule: the counts, flags and levels below describe the source calculations the profile SHOWS. An
    # unreviewed one is shown, with its badge; a rejected or deprecated one (under ``curated``) is withheld, so it is not
    # counted and supplies no level. The blocks that name calculations keep every row: the ref guard removes the withheld.
    shown_source_rows = [r for r in source_rows if r.calculation_id not in withheld_source_calc_ids]
    electronic_level_rows = _load_electronic_level_rows(session, sm.id)
    # Conformer groups hang off a species entry, so a TS-owned statmech has no
    # conformer context by construction — asking with a NULL id would always
    # have returned false anyway, but stating it makes the intent explicit.
    has_conformer_context = sm.species_entry_id is not None and bool(
        session.scalar(
            select(
                exists().where(
                    ConformerGroup.species_entry_id == sm.species_entry_id
                )
            )
        )
    )

    evidence = _build_evidence_summary(
        source_rows=shown_source_rows,
        torsion_rows=torsion_rows,
        withheld_scan_calc_ids=withheld_scan_calc_ids,
        has_frequency_scale_factor=fsf_summary is not None,
        has_conformer_context=has_conformer_context,
        sp_from_optimization=_sp_role_is_an_optimization(session, shown_source_rows),
    )
    levels, level_plan = _build_levels(
        session, source_rows, sm.energy_level_of_theory_id, withheld_calculation_ids=withheld_source_calc_ids
    )
    available = AvailableStatmechSections(
        has_source_calculations=bool(shown_source_rows),
        has_torsions=bool(torsion_rows),
        has_electronic_levels=bool(electronic_level_rows),
        has_frequencies=any(
            r.role == StatmechCalculationRole.freq for r in shown_source_rows
        ),
        has_conformers=has_conformer_context,
        has_review=_exists_review_for(
            session, SubmissionRecordType.statmech, sm.id
        ),
    )

    core = StatmechCoreBlock(
        statmech_id=sm.id,
        statmech_ref=sm.public_ref,
        scientific_origin=sm.scientific_origin,
        statmech_treatment=sm.statmech_treatment,
        rigid_rotor_kind=sm.rigid_rotor_kind,
        point_group=sm.point_group,
        external_symmetry=sm.external_symmetry,
        is_linear=sm.is_linear,
        uses_projected_frequencies=sm.uses_projected_frequencies,
        optical_isomers=sm.optical_isomers,
        rotational_constant_a_cm1=sm.rotational_constant_a_cm1,
        rotational_constant_b_cm1=sm.rotational_constant_b_cm1,
        rotational_constant_c_cm1=sm.rotational_constant_c_cm1,
        frequency_scale_factor_value=fsf_value,
        note=sm.note,
        created_at=sm.created_at,
        review=badge,
    )

    # Blocks that name a linked calculation carry the calculation's own ref; under a review floor the boundary
    # guard (``ref_guard``) withholds a ref the profile hides, by its pointer rules. Nothing here consults the profile.
    source_block: list[StatmechSourceCalculationSummary] | None = None
    if "source_calculations" in includes:
        source_block = _build_source_calculations(session, source_rows)

    torsions_block: list[StatmechTorsionSummary] | None = None
    if "torsions" in includes:
        torsions_block = _build_torsions(session, torsion_rows)

    electronic_levels_block: list[StatmechElectronicLevelSummary] | None = None
    if "electronic_levels" in includes:
        electronic_levels_block = _build_electronic_levels(electronic_level_rows)

    frequencies_block: StatmechFrequenciesSummary | None = None
    if "frequencies" in includes:
        frequencies_block = _build_frequencies_summary(session, source_rows, fsf_value=fsf_value)

    conformers_block: list[StatmechConformerContextItem] | None = None
    if "conformers" in includes:
        conformers_block = (
            _build_conformer_context(session, sm.species_entry_id)
            if sm.species_entry_id is not None
            else []
        )

    review_block: list[StatmechReviewEntry] | None = None
    if "review" in includes:
        review_block = _build_review_history(session, sm.id)

    trust_block: TrustFragment | None = None
    if "trust" in includes:
        trust_block = build_statmech_trust_fragment(
            sm,
            review_status=badge.status,
        )

    record = ScientificStatmechRecord(
        statmech=core,
        supersession=supersession,
        species=species_context,
        transition_state=transition_state_context,
        frequency_scale_factor=fsf_summary,
        software_release=sw_summary,
        workflow_tool_release=wf_summary,
        literature=lit_summary,
        evidence_summary=evidence,
        available_sections=available,
        levels=levels,
        source_calculations=source_block,
        torsions=torsions_block,
        electronic_levels=electronic_levels_block,
        frequencies=frequencies_block,
        conformers=conformers_block,
        review_history=review_block,
        trust=trust_block,
    )
    # The settings behind each level are resolved for the page, not per record: the caller attaches them
    # (:func:`attach_calculation_settings`) after the records are built, in a fixed number of statements.
    record._level_plan = level_plan
    return record


def build_statmech_trust_fragment(
    statmech: Statmech,
    review_status: RecordReviewStatus | None = None,
) -> TrustFragment:
    """Build the read-layer trust fragment for a statmech record."""
    evaluation = evaluate_shown_statmech(statmech)
    return build_trust_fragment(evaluation, review_status=review_status)


# ---------------------------------------------------------------------------
# Loaders
# ---------------------------------------------------------------------------


def _load_source_rows(
    session: Session, statmech_id: int
) -> tuple[list[StatmechSourceCalculation], set[int]]:
    """The record's source-calculation links, and the ids of the calculations among them the evidence rule withholds.

    The verdict is read in the same statement as the rows (``SELECT link, <withheld>``), so a page of records costs no
    statement per record for it. Without a review floor the second element is empty.
    """
    withheld = evidence_withheld_predicate(StatmechSourceCalculation.calculation_id, SubmissionRecordType.calculation)
    columns = [StatmechSourceCalculation] + ([withheld.label("withheld")] if withheld is not None else [])
    rows = session.execute(
        select(*columns)
        .where(StatmechSourceCalculation.statmech_id == statmech_id)
        .order_by(
            StatmechSourceCalculation.role.asc(),
            StatmechSourceCalculation.calculation_id.asc(),
        )
    ).all()
    links = [row[0] for row in rows]
    withheld_ids = {row[0].calculation_id for row in rows if withheld is not None and row[1]}
    return links, withheld_ids


def _load_torsion_rows(
    session: Session, statmech_id: int
) -> tuple[list[StatmechTorsion], set[int]]:
    """The record's torsions, and the ids of the scan calculations among them the evidence rule withholds."""
    withheld = evidence_withheld_predicate(StatmechTorsion.source_scan_calculation_id, SubmissionRecordType.calculation)
    columns = [StatmechTorsion] + ([withheld.label("withheld")] if withheld is not None else [])
    rows = session.execute(
        select(*columns)
        .where(StatmechTorsion.statmech_id == statmech_id)
        .order_by(StatmechTorsion.torsion_index.asc())
    ).all()
    torsions = [row[0] for row in rows]
    withheld_ids = {
        row[0].source_scan_calculation_id
        for row in rows
        if withheld is not None and row[1] and row[0].source_scan_calculation_id is not None
    }
    return torsions, withheld_ids


def _load_electronic_level_rows(
    session: Session, statmech_id: int
) -> list[StatmechElectronicLevel]:
    return session.scalars(
        select(StatmechElectronicLevel)
        .where(StatmechElectronicLevel.statmech_id == statmech_id)
        .order_by(StatmechElectronicLevel.level_index.asc())
    ).all()


_LEVELS_ROLES = ("opt", "freq", "sp", "composite", "imported")


def _build_levels(
    session: Session,
    source_rows: list[StatmechSourceCalculation],
    declared_energy_lot_id: int | None = None,
    *,
    withheld_calculation_ids: set[int] | frozenset[int] = frozenset(),
) -> tuple[ScientificLevelsSummary, LevelPlan]:
    """R1: derive geometry/frequency/energy levels from this record's links.

    The derivation reads every link. A level whose supplying calculations are all in ``withheld_calculation_ids`` (the
    evidence rule) is then nulled together with its source, never re-derived from what is left.

    ``source_rows`` is already ordered ``role.asc(), calculation_id.asc()``
    by :func:`_load_source_rows`, so appending in order already gives
    :func:`derive_levels` each role's calculations lowest-id first --
    including every linked ``sp``, so it can detect (and report as
    ``energy_source="ambiguous"``) a multi-conformer ensemble whose
    ``sp``s disagree on level of theory, a legitimate shape on the
    bundle paths.
    """
    role_calc_ids: dict[str, list[int]] = {}
    for row in source_rows:
        role = row.role.value
        if role in _LEVELS_ROLES:
            role_calc_ids.setdefault(role, []).append(row.calculation_id)
    declared = load_declared_energy_summaries(session, [declared_energy_lot_id]).get(
        declared_energy_lot_id
    )
    if not role_calc_ids:
        return (
            ScientificLevelsSummary(
                declared_energy=declared,
                geometry_software_release=None,
                frequency_software_release=None,
                energy_software_release=None,
                composite_energy_verification=None,
                legacy_composite_shape=None,
            ),
            LevelPlan(),
        )

    all_ids = {cid for ids in role_calc_ids.values() for cid in ids}
    calcs = {
        calc.id: calc
        for calc in session.scalars(
            select(Calculation)
            .where(Calculation.id.in_(all_ids))
            .options(
                selectinload(Calculation.freq_result),
                joinedload(Calculation.software_release).joinedload(SoftwareRelease.software),
            )
        ).all()
    }

    # Composite-role calculations also say where the geometry and frequency
    # levels come from when no opt / freq is linked.
    typed_composite_ids = [
        cid
        for cid in role_calc_ids.get("composite", [])
        if cid in calcs and calcs[cid].type == CalculationType.composite
    ]
    composite_facts = composite_role_facts(
        session, {cid: calcs[cid].lot_id for cid in typed_composite_ids}
    )

    def linked(role: str) -> list[tuple[int, RoleCalcInfo]]:
        if role == "composite":
            return [
                (
                    cid,
                    composite_role_info(
                        calc.lot_id,
                        calc.freq_result is not None,
                        composite_facts.get(cid),
                    ),
                )
                for cid in typed_composite_ids
                if (calc := calcs.get(cid)) is not None
            ]
        return [
            (cid, RoleCalcInfo(lot_id=calc.lot_id, carries_frequencies=calc.freq_result is not None))
            for cid in role_calc_ids.get(role, [])
            if (calc := calcs.get(cid)) is not None
        ]

    # The legacy shape: a calculation of another type linked under the role ``composite``
    # keeps the slot it had before the type existed.
    legacy_linked = [
        (cid, RoleCalcInfo(lot_id=calc.lot_id, carries_frequencies=calc.freq_result is not None))
        for cid in role_calc_ids.get("composite", [])
        if (calc := calcs.get(cid)) is not None and cid not in typed_composite_ids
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
    # Evidence rule: a level whose supplying calculations are all withheld goes, with its source (no re-derivation).
    plan = make_level_plan(level_suppliers(derived, **roles), withheld_calculation_ids)
    derived = withhold_levels_from_calculations(derived, withheld=withheld_calculation_ids, **roles)
    shown_typed_composite_ids = [cid for cid in typed_composite_ids if cid not in withheld_calculation_ids]
    geometry = _build_lot_summary(session, derived.geometry_lot_id)
    frequency = _build_lot_summary(session, derived.frequency_lot_id)
    energy = _build_lot_summary(session, derived.energy_lot_id)
    software = level_software(
        plan,
        {
            cid: (
                SoftwareReleaseSummary(
                    software_release_id=calc.software_release.id,
                    software_release_ref=calc.software_release.public_ref,
                    software=calc.software_release.software.name,
                    version=calc.software_release.version,
                )
                if calc.software_release is not None
                else None
            )
            for cid, calc in calcs.items()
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
        declared_energy=declared,
        composite_energy_verification=record_composite_verification(
            energy_source=derived.energy_source,
            typed_composite_ids=shown_typed_composite_ids,
            # Derived now from the stored inputs / recorded log checks, never read from a stored verdict.
            verifications=(
                verify_composite_calculations(session, shown_typed_composite_ids)
                if derived.energy_source == "composite"
                else {}
            ),
        ),
        legacy_composite_shape=legacy_composite_shape(
            composite_role_on_non_composite=any(
                cid in calcs and cid not in typed_composite_ids and cid not in withheld_calculation_ids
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


def _exists_review_for(
    session: Session,
    record_type: SubmissionRecordType,
    record_id: int,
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


# ---------------------------------------------------------------------------
# Species context
# ---------------------------------------------------------------------------


def _build_transition_state_context(
    session: Session, transition_state_entry_id: int
) -> StatmechTransitionStateContext | None:
    """Attribute a TS-owned statmech to the saddle point it describes."""
    row = session.execute(
        select(
            TransitionStateEntry.id.label("entry_id"),
            TransitionStateEntry.public_ref.label("entry_ref"),
            TransitionStateEntry.charge.label("charge"),
            TransitionStateEntry.multiplicity.label("multiplicity"),
            TransitionStateEntry.unmapped_smiles.label("unmapped_smiles"),
            TransitionState.id.label("transition_state_id"),
            TransitionState.public_ref.label("transition_state_ref"),
            ReactionEntry.id.label("reaction_entry_id"),
            ReactionEntry.public_ref.label("reaction_entry_ref"),
        )
        .join(
            TransitionState,
            TransitionState.id == TransitionStateEntry.transition_state_id,
        )
        .outerjoin(ReactionEntry, ReactionEntry.id == TransitionState.reaction_entry_id)
        .where(TransitionStateEntry.id == transition_state_entry_id)
    ).one_or_none()
    if row is None:  # pragma: no cover — FK guarantees existence
        return None
    return StatmechTransitionStateContext(
        transition_state_id=row.transition_state_id,
        transition_state_ref=row.transition_state_ref,
        transition_state_entry_id=row.entry_id,
        transition_state_entry_ref=row.entry_ref,
        charge=row.charge,
        multiplicity=row.multiplicity,
        unmapped_smiles=row.unmapped_smiles,
        reaction_entry_id=row.reaction_entry_id,
        reaction_entry_ref=row.reaction_entry_ref,
    )


def _build_species_context(
    session: Session, species_entry_id: int
) -> StatmechSpeciesContext:
    row = session.execute(
        select(
            SpeciesEntry.id.label("entry_id"),
            SpeciesEntry.public_ref.label("entry_ref"),
            Species.id.label("species_id"),
            Species.public_ref.label("species_ref"),
            Species.smiles.label("smiles"),
            Species.inchi_key.label("inchi_key"),
            Species.charge.label("charge"),
            Species.multiplicity.label("multiplicity"),
            # The entry's identity columns, so the context can say which
            # entry of the species this record belongs to. Selected here
            # under their own names because species_entry_label_for()
            # reads them by attribute.
            STEREO_DISPLAY.label("stereo_display"),
            SpeciesEntry.electronic_state_kind,
            SpeciesEntry.electronic_state_label,
            SpeciesEntry.term_symbol,
            SpeciesEntry.isotope_key,
            *ENTRY_FACET_COLUMNS,
        )
        .join(Species, Species.id == SpeciesEntry.species_id)
        .where(SpeciesEntry.id == species_entry_id)
    ).one_or_none()
    if row is None:  # pragma: no cover — FK guarantees existence
        return StatmechSpeciesContext(species_ref="", species_entry_ref="")
    return StatmechSpeciesContext(
        species_id=row.species_id,
        species_ref=row.species_ref,
        species_entry_id=row.entry_id,
        species_entry_ref=row.entry_ref,
        species_entry_label=species_entry_label_for(row),
        **entry_facets_of(row),
        canonical_smiles=row.smiles,
        inchi_key=row.inchi_key,
        charge=row.charge,
        multiplicity=row.multiplicity,
    )


# ---------------------------------------------------------------------------
# FSF / provenance summaries
# ---------------------------------------------------------------------------


def _build_fsf_summary(
    session: Session, frequency_scale_factor_id: int | None
) -> StatmechFrequencyScaleFactorSummary | None:
    if frequency_scale_factor_id is None:
        return None
    fsf = session.get(FrequencyScaleFactor, frequency_scale_factor_id)
    if fsf is None:
        return None
    return StatmechFrequencyScaleFactorSummary(
        frequency_scale_factor_id=fsf.id,
        frequency_scale_factor_ref=fsf.public_ref,
        value=fsf.value,
        scale_kind=(
            fsf.scale_kind.value
            if hasattr(fsf.scale_kind, "value")
            else str(fsf.scale_kind)
        ),
        level_of_theory=_build_lot_summary(session, fsf.level_of_theory_id),
        software=_build_software_summary(session, fsf.software_release_id),
        source_literature=_build_literature_summary(
            session, fsf.source_literature_id
        ),
    )


def _build_lot_summary(
    session: Session, lot_id: int | None
) -> LevelOfTheorySummary | None:
    if lot_id is None:
        return None
    lot = session.get(LevelOfTheory, lot_id)
    if lot is None:
        return None
    return LevelOfTheorySummary(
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
        composite_scheme=composite_scheme_summary(session, lot.id),
    )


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
# Source-calculation summaries (include=source_calculations)
# ---------------------------------------------------------------------------


def _build_source_calculations(
    session: Session,
    source_rows: list[StatmechSourceCalculation],
) -> list[StatmechSourceCalculationSummary]:
    if not source_rows:
        return []
    calc_ids = [r.calculation_id for r in source_rows]
    calcs = session.scalars(
        select(Calculation).where(Calculation.id.in_(calc_ids))
    ).all()
    calc_by_id = {c.id: c for c in calcs}
    badges = fetch_review_badges(
        session,
        record_type=SubmissionRecordType.calculation,
        record_ids=calc_ids,
    )
    lot_ids = {c.lot_id for c in calcs if c.lot_id is not None}
    sw_ids = {
        c.software_release_id
        for c in calcs
        if c.software_release_id is not None
    }
    wf_ids = {
        c.workflow_tool_release_id
        for c in calcs
        if c.workflow_tool_release_id is not None
    }
    lot_by_id = _bulk_lot_summaries(session, lot_ids)
    sw_by_id = _bulk_software_summaries(session, sw_ids)
    wf_by_id = _bulk_workflow_summaries(session, wf_ids)

    out: list[StatmechSourceCalculationSummary] = []
    for r in source_rows:
        calc = calc_by_id.get(r.calculation_id)
        if calc is None:  # pragma: no cover — race with delete
            continue
        out.append(
            StatmechSourceCalculationSummary(
                role=r.role,
                calculation_id=calc.id,
                calculation_ref=calc.public_ref,
                calculation_type=calc.type,
                created_at=calc.created_at,
                review=badges.get(
                    calc.id,
                    RecordReviewBadge(status=RecordReviewStatus.not_reviewed),
                ),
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
# Torsion summaries (include=torsions)
# ---------------------------------------------------------------------------


def _build_torsions(
    session: Session,
    torsion_rows: list[StatmechTorsion],
) -> list[StatmechTorsionSummary]:
    if not torsion_rows:
        return []
    torsion_ids = [t.id for t in torsion_rows]
    coord_rows = session.scalars(
        select(StatmechTorsionDefinition)
        .where(StatmechTorsionDefinition.torsion_id.in_(torsion_ids))
        .order_by(
            StatmechTorsionDefinition.torsion_id.asc(),
            StatmechTorsionDefinition.coordinate_index.asc(),
        )
    ).all()
    coords_by_torsion: dict[int, list[StatmechTorsionDefinition]] = {
        tid: [] for tid in torsion_ids
    }
    for c in coord_rows:
        coords_by_torsion.setdefault(c.torsion_id, []).append(c)

    scan_calc_ids = {
        t.source_scan_calculation_id
        for t in torsion_rows
        if t.source_scan_calculation_id is not None
    }
    scan_refs_by_id: dict[int, str] = {}
    if scan_calc_ids:
        rows = session.execute(
            select(Calculation.id, Calculation.public_ref).where(
                Calculation.id.in_(scan_calc_ids)
            )
        ).all()
        scan_refs_by_id = {row.id: row.public_ref for row in rows}

    out: list[StatmechTorsionSummary] = []
    for t in torsion_rows:
        out.append(
            StatmechTorsionSummary(
                torsion_index=t.torsion_index,
                treatment_kind=t.treatment_kind,
                symmetry_number=t.symmetry_number,
                dimension=t.dimension,
                top_description=t.top_description,
                invalidated_reason=t.invalidated_reason,
                note=t.note,
                source_scan_calculation_ref=(
                    scan_refs_by_id.get(t.source_scan_calculation_id)
                    if t.source_scan_calculation_id is not None
                    else None
                ),
                source_scan_calculation_id=t.source_scan_calculation_id,
                coordinates=[
                    StatmechTorsionCoordinateSummary(
                        coordinate_index=c.coordinate_index,
                        atom1_index=c.atom1_index,
                        atom2_index=c.atom2_index,
                        atom3_index=c.atom3_index,
                        atom4_index=c.atom4_index,
                    )
                    for c in coords_by_torsion.get(t.id, [])
                ],
            )
        )
    return out


# ---------------------------------------------------------------------------
# Electronic-level summaries (include=electronic_levels)
# ---------------------------------------------------------------------------


def _build_electronic_levels(
    rows: list[StatmechElectronicLevel],
) -> list[StatmechElectronicLevelSummary]:
    return [
        StatmechElectronicLevelSummary(
            level_index=r.level_index,
            energy_cm1=r.energy_cm1,
            degeneracy=r.degeneracy,
        )
        for r in rows
    ]


# ---------------------------------------------------------------------------
# Frequencies pointer (include=frequencies)
# ---------------------------------------------------------------------------


def _build_frequencies_summary(
    session: Session,
    source_rows: list[StatmechSourceCalculation],
    *,
    fsf_value: float | None,
) -> StatmechFrequenciesSummary:
    freq_calc_ids = [
        r.calculation_id
        for r in source_rows
        if r.role == StatmechCalculationRole.freq
    ]
    refs: list[str] = []
    if freq_calc_ids:
        rows = session.execute(
            select(Calculation.id, Calculation.public_ref)
            .where(Calculation.id.in_(freq_calc_ids))
            .order_by(Calculation.id.asc())
        ).all()
        refs = [row.public_ref for row in rows]
        ids = [row.id for row in rows]
    else:
        ids = []
    return StatmechFrequenciesSummary(
        source_freq_calculation_refs=refs,
        source_freq_calculation_ids=ids,
        curvature_witnesses=_curvature_witnesses(session, source_rows),
        frequency_scale_factor_value=fsf_value,
        note=(
            "Per-mode frequency arrays live on the source freq "
            "calculation(s); fetch the full array via "
            "/api/v1/scientific/calculations/{calculation_ref}?include=freq_modes."
        ),
    )


def _curvature_witnesses(
    session: Session, source_rows: list[StatmechSourceCalculation]
) -> list[StatmechCurvatureWitness]:
    """Linked calculations that store a frequency result or a Hessian.

    One bounded query over the record's own source calculation ids; a
    calculation the record does not link is never consulted. The same
    definition of "carries curvature" the selection inventory uses. A
    presence fact only: no witness is ranked, picked or qualified.
    """
    if not source_rows:
        return []
    role_order = {role: i for i, role in enumerate(StatmechCalculationRole)}
    calc_ids = {r.calculation_id for r in source_rows}
    rows = {
        row.id: row
        for row in session.execute(
            select(
                Calculation.id,
                Calculation.public_ref,
                Calculation.type,
                CalculationFreqResult.calculation_id.label("freq_id"),
                CalculationHessian.calculation_id.label("hessian_id"),
            )
            .outerjoin(CalculationFreqResult, CalculationFreqResult.calculation_id == Calculation.id)
            .outerjoin(CalculationHessian, CalculationHessian.calculation_id == Calculation.id)
            .where(Calculation.id.in_(calc_ids))
        ).all()
    }
    witnesses: list[StatmechCurvatureWitness] = []
    for link in sorted(source_rows, key=lambda r: (role_order[r.role], r.calculation_id)):
        row = rows.get(link.calculation_id)
        if row is None or (row.freq_id is None and row.hessian_id is None):
            continue
        witnesses.append(
            StatmechCurvatureWitness(
                calculation_ref=row.public_ref,
                role=link.role,
                calculation_type=row.type,
                has_frequency_result=row.freq_id is not None,
                has_hessian=row.hessian_id is not None,
            )
        )
    return witnesses


# ---------------------------------------------------------------------------
# Conformer-context (include=conformers)
# ---------------------------------------------------------------------------


def _build_conformer_context(
    session: Session, species_entry_id: int
) -> list[StatmechConformerContextItem]:
    stmt = (
        select(ConformerGroup)
        .where(ConformerGroup.species_entry_id == species_entry_id)
        .order_by(ConformerGroup.id.asc())
    )
    rows = session.scalars(stmt).all()
    return [
        StatmechConformerContextItem(
            conformer_group_id=cg.id,
            conformer_group_ref=cg.public_ref,
            label=cg.label,
        )
        for cg in rows
    ]


# ---------------------------------------------------------------------------
# Evidence summary
# ---------------------------------------------------------------------------


def _sp_role_is_an_optimization(
    session: Session, source_rows: list[StatmechSourceCalculation]
) -> bool:
    """Did the single-point energy come from an optimisation's final step?

    The upload layer accepts an ``opt`` calculation under the ``sp`` role,
    because an optimisation's final energy *is* the single-point value at
    the optimisation's own level of theory
    (:func:`app.services.statmech_resolution.assert_statmech_role_compatible`).
    That makes ``has_sp_calculation`` ambiguous on its own — true for a
    dedicated single point and true for a borrowed one — and the
    difference is a real provenance distinction a reader should not have
    to infer from ``include=source_calculations``.

    One bounded query, and none at all for the common case of a statmech
    with no ``sp``-role link; ``sp``-role rows number 0 or 1 in practice.
    """
    sp_ids = [
        r.calculation_id
        for r in source_rows
        if r.role is StatmechCalculationRole.sp
    ]
    if not sp_ids:
        return False
    types = session.scalars(
        select(Calculation.type).where(Calculation.id.in_(sp_ids))
    ).all()
    return any(calc_type is CalculationType.opt for calc_type in types)


def _build_evidence_summary(
    *,
    source_rows: list[StatmechSourceCalculation],
    torsion_rows: list[StatmechTorsion],
    has_frequency_scale_factor: bool,
    has_conformer_context: bool,
    sp_from_optimization: bool = False,
    withheld_scan_calc_ids: set[int] | frozenset[int] = frozenset(),
) -> StatmechEvidenceSummary:
    """The evidence checklist. ``source_rows`` are the links the evidence rule SHOWS (the caller drops the withheld)."""
    roles = {r.role for r in source_rows}
    has_rotor_scans = any(
        t.source_scan_calculation_id is not None and t.source_scan_calculation_id not in withheld_scan_calc_ids
        for t in torsion_rows
    )
    return StatmechEvidenceSummary(
        source_calculation_count=len(source_rows),
        has_opt_calculation=StatmechCalculationRole.opt in roles,
        has_freq_calculation=StatmechCalculationRole.freq in roles,
        has_sp_calculation=StatmechCalculationRole.sp in roles,
        sp_from_optimization=sp_from_optimization,
        has_rotor_scans=has_rotor_scans,
        torsion_count=len(torsion_rows),
        has_frequency_scale_factor=has_frequency_scale_factor,
        has_conformer_context=has_conformer_context,
    )


# ---------------------------------------------------------------------------
# Review history loader (include=review) + badge loader
# ---------------------------------------------------------------------------


def _build_review_history(
    session: Session, statmech_id: int
) -> list[StatmechReviewEntry]:
    rows = session.scalars(
        select(RecordReview)
        .where(
            RecordReview.record_type == SubmissionRecordType.statmech,
            RecordReview.record_id == statmech_id,
        )
        .order_by(RecordReview.reviewed_at.asc().nulls_last())
    ).all()
    return [
        StatmechReviewEntry(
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


def _load_review_badge(session: Session, statmech_id: int, *, with_sources: bool = False) -> RecordReviewBadge:
    badges = fetch_review_badges(
        session,
        record_type=SubmissionRecordType.statmech,
        record_ids=[statmech_id],
    )
    if with_sources:
        attach_rests_on(session, SubmissionRecordType.statmech, badges)
    return badges.get(
        statmech_id, RecordReviewBadge(status=RecordReviewStatus.not_reviewed)
    )


__all__ = [
    "_DETAIL_LEGAL_INCLUDE_TOKENS",
    "_INTERNAL_INCLUDE_TOKENS",
    "_LEGAL_INCLUDE_TOKENS",
    "build_statmech_record",
    "get_statmech",
]
