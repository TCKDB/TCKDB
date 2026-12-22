"""Workflow orchestrator for the computed reaction upload.

Processes one complete Arkane-style kinetics run in a single transaction:
species → conformers → calculations → reaction → TS → thermo → kinetics fits.

Follows the same key-resolution pattern as the network PDep workflow.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session
from tckdb_schemas.bundle_source_rules import (
    anchored_calculations_by_conformer_key,
    minimum_rule_exempt_calculation_keys,
    minimum_rule_exempt_conformer_keys,
)
from tckdb_schemas.upload_warning import UploadWarning

from app.chemistry.geometry import parse_xyz
from app.chemistry.species import structure_smiles
from app.chemistry.units import convert_ea_to_kj_mol
from app.db.models.calculation import Calculation
from app.db.models.common import (
    CalculationType,
    KineticsCalculationRole,
    KineticsDegeneracyConvention,
    ReactionRole,
    ScientificOriginKind,
    SubmissionRecordType,
)
from app.db.models.kinetics import Kinetics, KineticsSourceCalculation
from app.db.models.reaction import ReactionEntry, ReactionEntryStructureParticipant
from app.db.models.species import ConformerObservation
from app.db.models.statmech import (
    Statmech,
    StatmechElectronicLevel,
    StatmechSourceCalculation,
    StatmechTorsion,
    StatmechTorsionDefinition,
)
from app.db.models.structure_determination import StructureDetermination
from app.db.models.thermo import (
    Thermo,
    ThermoNASA,
    ThermoPoint,
    ThermoSourceCalculation,
)
from app.db.models.transition_state import TransitionState, TransitionStateEntry
from app.schemas.fragments.geometry import GeometryPayload
from app.schemas.workflows.computed_reaction_upload import (
    ComputedReactionCalculationIn,
    ComputedReactionUploadRequest,
    calculation_in_to_with_results_payload,
)
from app.services.artifact_persistence import persist_artifact
from app.services.atomic_electronic_warnings import collect_bundle_atomic_warnings
from app.services.calculation_levels import (
    W_STATMECH_ENERGY_LEVEL_AMBIGUOUS,
    W_STATMECH_ENERGY_LEVEL_CONTRADICTION,
    W_STATMECH_ENERGY_LEVEL_REQUIRES_SP,
    W_STATMECH_ENERGY_SP_AND_COMPOSITE_LINKED,
    W_STATMECH_ROLE_DUPLICATE,
    W_STATMECH_SP_GEOMETRY_MISMATCH,
    W_THERMO_ENERGY_LEVEL_AMBIGUOUS,
    W_THERMO_ENERGY_LEVEL_CONTRADICTION,
    W_THERMO_ENERGY_LEVEL_REQUIRES_SP,
    W_THERMO_ENERGY_SP_AND_COMPOSITE_LINKED,
    W_THERMO_ROLE_DUPLICATE,
    W_THERMO_SP_GEOMETRY_MISMATCH,
    RoleLink,
    assert_kinetics_energy_level_consistency,
    assert_role_consistency,
    kinetics_one_electron_hf_substitutions,
    one_electron_hf_warnings,
)
from app.services.calculation_ownership import (
    W_APPLIED_CORRECTION_SOURCE_CALCULATION_OWNER_MISMATCH,
    W_STATMECH_SOURCE_CALCULATION_OWNER_MISMATCH,
    W_STATMECH_TORSION_SCAN_CALCULATION_OWNER_MISMATCH,
    W_THERMO_SOURCE_CALCULATION_OWNER_MISMATCH,
    assert_calculation_owned_by,
)
from app.services.calculation_parameter_extraction import (
    inputs_first,
    try_extract_parameters_from_artifact_upload,
)
from app.services.calculation_resolution import (
    add_dependency_edge_idempotent,
    assert_dependency_role_type_compatible,
    attach_calculation_input_geometries,
    attach_calculation_output_geometries,
    collect_converged_opt_energy_warnings,
    resolve_and_persist_calculation_with_results,
    resolve_level_of_theory_ref,
    resolve_software_release_ref,
    resolve_workflow_tool_release_ref,
)
from app.services.calculation_scan_resolution import persist_calculation_scan
from app.services.charge_multiplicity_extraction import (
    try_reconcile_charge_multiplicity_from_output_upload,
)
from app.services.composite_input_resolution import finalize_composite_inputs
from app.services.composite_result_resolution import collect_named_composite_deposit_warnings
from app.services.conformer_anchoring import (
    anchor_species_calculation_to_observation,
)
from app.services.conformer_resolution import (
    collect_wide_basin_warnings,
    current_conformer_group_targets,
    primary_structure,
    resolve_conformer_group,
    settle_conformer_basin,
)
from app.services.deposit_warnings import (
    note_anchor,
    note_calculation_keys,
    note_preferred_scope_anchor,
    note_warning_subject,
)
from app.services.energy_correction_resolution import (
    assert_bac_total_has_required_components,
    create_applied_energy_correction,
    resolve_applied_correction_source_key,
    resolve_or_create_freq_scale_factor_ref,
)
from app.services.geometry_resolution import resolve_geometry_payload
from app.services.geometry_validation import run_and_persist_geometry_validation
from app.services.hessian_extraction import (
    try_extract_hessian_from_artifact_upload,
)
from app.services.input_geometry_extraction import (
    try_extract_input_geometry_from_artifact_upload,
)
from app.services.kinetics_barrierless import barrierless_warnings, persist_barrierless_treatment
from app.services.kinetics_bath_gas import persist_kinetics_bath_gas
from app.services.kinetics_declaration_resolution import (
    assert_kinetics_declaration_columns,
    resolve_kinetics_declarations,
)
from app.services.kinetics_resolution import (
    assert_kinetics_source_role_compatible,
    resolve_network_kinetics_ref,
)
from app.services.literature_resolution import resolve_or_create_literature
from app.services.local_key_resolution import (
    resolve_calculation_key,
    resolve_geometry_key,
    resolve_species_key,
)
from app.services.monatomic import statmech_subject_is_polyatomic
from app.services.output_log_coverage import try_output_log_coverage_warning
from app.services.output_log_ending import judge_output_logs, output_log_ending_warnings
from app.services.point_group_extraction import try_note_point_group_from_output_upload
from app.services.provenance_warnings import (
    NOT_APPLICABLE,
    collect_provenance_warnings,
    collect_statmech_content_warnings,
)
from app.services.reaction_atom_map import (
    ResolvedAtomMapParticipant,
    persist_reaction_atom_map,
)
from app.services.reaction_resolution import (
    compress_species_stoichiometry,
    reaction_family_columns,
    refuse_null_reaction_entry,
    resolve_chem_reaction,
    validate_transition_state_composition,
)
from app.services.record_review import (
    RecordRef,
    ReviewPolicy,
    apply_review_policy,
)
from app.services.scan_coordinate_conformance import collect_scan_coordinate_warnings
from app.services.scf_stability_sources import link_scf_stability_sources
from app.services.software_banner_extraction import (
    try_reconcile_software_from_output_uploads,
)
from app.services.sp_energy_extraction import (
    try_reconcile_sp_energy_from_output_upload,
)
from app.services.species_resolution import resolve_species_entry
from app.services.statmech_declaration_resolution import persist_statmech_model_declaration
from app.services.statmech_resolution import (
    assert_statmech_role_compatible,
    collect_frequency_scale_factor_software_mismatch_warnings,
    collect_statmech_external_symmetry_warnings,
)
from app.services.structure_determination_resolution import DeterminationOwner, persist_structure_determinations
from app.services.thermo_declaration_resolution import (
    assert_thermo_declaration,
    assert_thermo_declaration_columns,
    resolve_thermo_declarations,
    thermo_declaration_warnings,
)
from app.services.transition_state_validation import (
    persist_transition_state_validation_evidence,
)
from app.services.upload_reconciliation import term_symbol_warnings
from app.services.wavefunction_reliability_warnings import collect_wavefunction_reliability_warnings
from app.workflows.computed_species import _persist_statmech_block
from app.workflows.kinetics import (
    persist_interpretation_assignments,
    persist_tunneling_application,
    resolve_interpretation_assignments,
)
from app.workflows.thermo import assert_enthalpy_reference, assert_thermo_role_matches_calculation_type
from app.workflows.transport import persist_bundle_transport

#: How a computed-reaction bundle declares a name in the calculation
#: namespace, phrased as the object of the remedy sentence in
#: ``resolve_applied_correction_source_key``. A correction's source key
#: keeps that function's published code whichever kind of name it
#: carries; only the remedy sentence changes.
_BUNDLE_CALCULATION_KEY_REMEDY = (
    "Every calculation in this bundle carries a required 'key'; "
    "'source_calculation_key' must match one of them. The namespace "
    "spans every species and the transition state, so a key that "
    "resolves may still be refused for ownership."
)


def _calculation_rows(session: Session, calculation_key_to_id: dict[str, int]) -> dict[str, Calculation]:
    """The bundle's calculations by local key, as rows (a determination reads their geometry links)."""
    return {key: session.get(Calculation, calc_id) for key, calc_id in calculation_key_to_id.items()}  # type: ignore[misc]


def _persist_calculation(session: Session, calc_in: ComputedReactionCalculationIn, **kwargs: Any) -> Calculation:
    """:func:`_persist_calculation_unattributed`, plus: every warning it appended is about the calculation it built."""
    sink = kwargs.get("sp_energy_warnings")
    before = len(sink) if sink is not None else 0
    calculation = _persist_calculation_unattributed(session, calc_in, **kwargs)
    if sink is not None:
        for warning in sink[before:]:
            note_warning_subject(session, warning, SubmissionRecordType.calculation, calculation.id)
    return calculation


def _persist_calculation_unattributed(
    session: Session,
    calc_in: ComputedReactionCalculationIn,
    *,
    species_entry_id: int | None = None,
    transition_state_entry_id: int | None = None,
    geometry_id: int | None = None,
    geometry_key_map: dict[str, int],
    created_by: int | None = None,
    sp_energy_warnings: list[UploadWarning] | None = None,
    is_single_atom_primary: bool = False,
    is_conformer_primary: bool = False,
    as_primary: bool = False,
    minimum_rule_applies: bool = True,
) -> Calculation:
    """Persist one bundle-local calculation through the shared calculation seam.

    ``is_single_atom_primary`` marks the primary calculation of a conformer
    whose geometry is one atom; see
    :func:`~app.services.calculation_resolution.attach_calculation_output_geometries`.

    Routes provenance resolution, typed-result persistence, and parameter
    persistence through ``resolve_and_persist_calculation_with_results``.
    Bundle-specific concerns (local-key geometry resolution + fallback
    geometry attachment + artifact persistence) remain here as
    orchestration.

    Producer-declared ``input_geometries`` and ``output_geometries`` on
    ``calc_in`` flow through the shared payload to the persistence seam,
    which writes the corresponding rows. The fallback semantics follow
    the shared service's contract:

    * ``input_geometries`` empty → fallback links the resolved geometry
      for ``freq``/``sp`` calc types only.
    * ``output_geometries`` empty → fallback links the resolved geometry
      with role ``final`` for ``opt`` calc type only.

    The resolved fallback geometry is the calc's ``geometry_key`` (when
    present, looked up in ``geometry_key_map``) or the explicit
    ``geometry_id`` (used for primary opt calcs whose conformer geometry
    is not yet in the key map).
    """

    # The calculation's citation arrives as an inline literature fragment
    # (it used to arrive as a raw ``literature_id``, which only a client
    # that had already queried this database could supply). It is carried
    # through unresolved: the shared payload now takes the fragment too, so
    # ``resolve_and_persist_calculation_with_results`` resolves it once,
    # rather than each workflow resolving it for itself.
    shared_payload = calculation_in_to_with_results_payload(calc_in)
    calculation = resolve_and_persist_calculation_with_results(
        session,
        shared_payload,
        species_entry_id=species_entry_id,
        transition_state_entry_id=transition_state_entry_id,
        created_by=created_by,
        as_primary=as_primary or is_conformer_primary,
        minimum_rule_applies=minimum_rule_applies,
    )

    # Saved in the order the producer listed them; only the reading below is reordered (decks first), because a
    # log is read against the decks the calculation already has.
    artifact_rows = [
        persist_artifact(
            session,
            calculation_id=calculation.id,
            artifact_in=artifact_in,
            created_by=created_by,
        )
        for artifact_in in calc_in.artifacts
    ]
    # The parameter reader deduplicates against the list it is given, so it gets this calculation's own: a log read
    # on a second calculation earns that calculation its own warning, as on every other route.
    read_warnings: list[UploadWarning] | None = [] if sp_energy_warnings is not None else None
    for artifact_in in inputs_first(calc_in.artifacts):
        # Opportunistic per-artifact extraction, both best-effort — never
        # abort the bundle. Input artifacts yield parameter rows; output
        # logs reconcile the single-point energy against the tool's
        # reported value (fill/mismatch), the same as the artifacts route.
        try_extract_parameters_from_artifact_upload(
            session,
            calculation,
            artifact_in,
            warnings=read_warnings,
            field=f"calculations[{calc_in.key!r}].artifacts",
        )
        sp_warning = try_reconcile_sp_energy_from_output_upload(
            session, calculation, artifact_in
        )
        if sp_warning is not None and sp_energy_warnings is not None:
            sp_energy_warnings.append(sp_warning)
        # Output logs also state the charge and spin multiplicity the run
        # actually used; a contradiction with the declared identity is
        # flagged for review. (``sp_energy_warnings`` is the shared
        # per-artifact warning accumulator, not single-point-energy only.)
        if sp_energy_warnings is not None:
            sp_energy_warnings.extend(
                try_reconcile_charge_multiplicity_from_output_upload(
                    calculation, artifact_in
                )
            )
        try_note_point_group_from_output_upload(session, calculation, artifact_in)

    if read_warnings is not None and sp_energy_warnings is not None:
        sp_energy_warnings.extend(read_warnings)

    # Output logs also carry the program's version banner; a version the
    # declared release lacked re-points the calculation. Once per
    # calculation, so every log is compared with the declared release.
    software_warning = try_reconcile_software_from_output_uploads(
        session, calculation, calc_in.artifacts
    )
    if software_warning is not None and sp_energy_warnings is not None:
        sp_energy_warnings.append(software_warning)

    resolved_geom_id = geometry_id
    if calc_in.geometry_key is not None:
        resolved_geom_id = geometry_key_map.get(calc_in.geometry_key, geometry_id)

    context = (
        f"calculation '{calc_in.key}' (type='{calc_in.type.value}')"
    )
    attach_calculation_input_geometries(
        session,
        calc=calculation,
        explicit_input_geometries=calc_in.input_geometries,
        fallback_geometry_id=resolved_geom_id,
        context=context,
        stated_geometry_id=(
            resolved_geom_id if calc_in.geometry_key is not None else None
        ),
    )
    attach_calculation_output_geometries(
        session,
        calc=calculation,
        explicit_output_geometries=calc_in.output_geometries,
        fallback_geometry_id=resolved_geom_id,
        context=context,
        is_single_atom_primary=is_single_atom_primary,
        is_conformer_primary=is_conformer_primary,
    )

    # Fill-when-absent Hessian extraction runs *after* input geometries are
    # attached (unlike the SP-energy hook above, which needs no geometry): a
    # freq log / ORCA .hess yields the Cartesian force-constant matrix, bound
    # to this calc's now-resolved input geometry.
    for artifact_in in calc_in.artifacts:
        hessian_warning = try_extract_hessian_from_artifact_upload(
            session,
            calculation,
            artifact_in,
            field=f"calculations[{calc_in.key!r}].artifacts",
            written_by=created_by,
        )
        if hessian_warning is not None and sp_energy_warnings is not None:
            sp_energy_warnings.append(hessian_warning)
        # Fill-when-absent-or-degenerate: an opt calc's own input deck / log
        # yields its true starting geometry, when none is on file yet or the
        # one on file only duplicates the output (see the module docstring).
        try_extract_input_geometry_from_artifact_upload(
            session, calculation, artifact_in
        )

    # One warning per calculation for what its output logs left unread, once every reader has run.
    if calc_in.artifacts:
        coverage_warning = try_output_log_coverage_warning(
            session, calculation, calc_in.artifacts, field=f"calculations[{calc_in.key!r}].artifacts"
        )
        if coverage_warning is not None and sp_energy_warnings is not None:
            sp_energy_warnings.append(coverage_warning)
        if sp_energy_warnings is not None:
            sp_energy_warnings.extend(
                output_log_ending_warnings(
                    judge_output_logs(session, calc_in.artifacts, artifact_rows),
                    field=f"calculations[{calc_in.key!r}].artifacts",
                )
            )

    # Persist scan_result for type=scan calcs. The schema layer guarantees
    # scan_result is only present when type=scan. Conformer/TS primaries
    # are constrained to type=opt, so scan rides only as additional calcs
    # in this workflow.
    if (
        calc_in.type == CalculationType.scan
        and calc_in.scan_result is not None
    ):
        persist_calculation_scan(session, calculation.id, calc_in.scan_result)

    return calculation


def _index_species_sp_calcs(
    request: ComputedReactionUploadRequest,
    calculation_key_to_id: dict[str, int],
) -> dict[str, list[int]]:
    """Index species-owned SP calc ids by species key.

    Used by the legacy kinetics auto-link fallback when a producer does
    not declare ``source_calculations`` explicitly. Each species's
    ``calculations`` list is scanned for ``type=sp`` entries and their
    persisted calculation ids are returned in declaration order.

    The keys read here are the bundle's *own* declarations rather than a
    cross-reference, so the map cannot miss one unless persistence
    skipped a calculation it was handed. It still goes through the coded
    seam: the failure that says a workflow lost one of its own rows is
    exactly the one that should not surface as ``KeyError``.
    """
    by_species: dict[str, list[int]] = {}
    for sp in request.species:
        sp_ids = [
            resolve_calculation_key(
                calc.key,
                calculation_key_to_id,
                field=f"species[{sp.key!r}].calculations[].key",
            )
            for calc in sp.calculations
            if calc.type == CalculationType.sp
        ]
        if sp_ids:
            by_species[sp.key] = sp_ids
    return by_species


def _collect_bundle_provenance_warnings(
    request: ComputedReactionUploadRequest,
) -> list[UploadWarning]:
    """Report provenance this bundle's products could carry and do not.

    The same warnings ``/uploads/thermo``, ``/uploads/statmech`` and
    ``/uploads/kinetics`` return, so a bundle deposit is not silently less
    complete than the identical field-by-field deposit: absence is
    incompleteness, and incompleteness is annotated rather than refused.

    Three things this has to get right that the standalone routes do not:

    **Naming the subject.** A bundle carries many species. A bare
    "missing workflow tool" on a twenty-species deposit is true and
    useless, so every warning is prefixed with the species key it
    concerns, in the ``species['ch4'].statmech.…`` form this payload's
    own validators already use for error paths.

    **Effective, not raw, values.** A per-species ``software_release``
    falls back to the bundle-level ``analysis_software_release``, and the
    workflow persists the fallback. Warning on the raw per-species field
    would name provenance that was in fact recorded.

    **Kinetics' level of theory is the fit's own declaration.**
    ``BundleKineticsIn.energy_level_of_theory`` is stored on the row as
    declared, so a computed fit that omits it is warned about, per fit
    (``kinetics[i].energy_level_of_theory``), by the same collector the
    standalone route uses.
    """
    warnings: list[UploadWarning] = []

    for sp in request.species:
        if sp.thermo is not None:
            warnings.extend(
                collect_provenance_warnings(
                    scientific_origin=sp.thermo.scientific_origin,
                    software_release=(
                        sp.thermo.software_release or request.analysis_software_release
                    ),
                    workflow_tool_release=(
                        sp.thermo.workflow_tool_release or request.workflow_tool_release
                    ),
                    literature=sp.thermo.literature,
                    field_prefix=f"species[{sp.key!r}].thermo.",
                )
            )
        warnings.extend(
            f.model_copy(update={"field": f"species[{sp.key!r}].{f.field}"})
            for f in term_symbol_warnings(sp.species_entry)
        )
        warnings.extend(
            collect_bundle_atomic_warnings(
                species_entry=sp.species_entry,
                xyz_texts=[c.geometry.xyz_text for c in sp.conformers],
                statmech=sp.statmech,
                thermo=sp.thermo,
                corrections=sp.applied_energy_corrections,
                statmech_field=f"species[{sp.key!r}].statmech",
                energy_field=f"species[{sp.key!r}].applied_energy_corrections",
            )
        )
        if sp.transport is not None:
            warnings.extend(
                collect_provenance_warnings(
                    scientific_origin=sp.transport.scientific_origin,
                    software_release=(
                        sp.transport.software_release
                        or request.analysis_software_release
                    ),
                    workflow_tool_release=(
                        sp.transport.workflow_tool_release
                        or request.workflow_tool_release
                    ),
                    literature=sp.transport.literature,
                    field_prefix=f"species[{sp.key!r}].transport.",
                )
            )
        if sp.statmech is not None:
            warnings.extend(
                collect_provenance_warnings(
                    scientific_origin=sp.statmech.scientific_origin,
                    software_release=(
                        sp.statmech.software_release
                        or request.analysis_software_release
                    ),
                    workflow_tool_release=(
                        sp.statmech.workflow_tool_release
                        or request.workflow_tool_release
                    ),
                    literature=sp.statmech.literature,
                    freq_scale_factor=sp.statmech.freq_scale_factor,
                    field_prefix=f"species[{sp.key!r}].statmech.",
                )
            )
            # (Whether the subject is an atom is decided by a geometry, then
            # ``rigid_rotor_kind``, then the identity -- not the absence of
            # rotational constants, which a polyatomic deposit can lack.)
            #
            # The species route has reported this since statmech landed
            # there; the reaction route reported nothing, so the same
            # untraceable partition function was named on one route and
            # silent on the other.
            #
            warnings.extend(
                collect_statmech_content_warnings(
                    scientific_origin=sp.statmech.scientific_origin,
                    source_calculation_roles={
                        item.role.value for item in sp.statmech.source_calculations
                    },
                    is_polyatomic=statmech_subject_is_polyatomic(
                        sp.statmech,
                        xyz_texts=[c.geometry.xyz_text for c in sp.conformers],
                        smiles=structure_smiles(sp.species_entry),
                    ),
                    field=f"species[{sp.key!r}].statmech",
                )
            )

    # The saddle point's statmech is the same kind of row as a species', and
    # is reported on the same terms. Its software falls back to the bundle's
    # analysis software, as the workflow persists it (see the statmech step).
    ts_in = request.transition_state
    if ts_in is not None and ts_in.statmech is not None:
        warnings.extend(
            collect_provenance_warnings(
                scientific_origin=ts_in.statmech.scientific_origin,
                software_release=(
                    ts_in.statmech.software_release
                    or request.analysis_software_release
                ),
                workflow_tool_release=(
                    ts_in.statmech.workflow_tool_release
                    or request.workflow_tool_release
                ),
                literature=ts_in.statmech.literature,
                freq_scale_factor=ts_in.statmech.freq_scale_factor,
                field_prefix="transition_state.statmech.",
            )
        )

    # Kinetics provenance is bundle-scoped, and the field paths say so.
    # ``BundleKineticsIn`` carries no provenance fields at all; the workflow
    # writes ``request.literature``, ``request.analysis_software_release`` and
    # ``request.workflow_tool_release`` onto every kinetics row it creates.
    # So the actionable field is the bundle root, and a path like
    # ``kinetics[0].software_release`` would name a field that does not
    # exist — ``SchemaBase`` is extra="forbid", so a depositor following
    # that advice would get a 422. Naming the subject is not lost by using
    # root paths: one bundle is one reaction, declared once at the root.
    #
    # Deduplicated because several fits share one set of root fields, and N
    # identical warnings for one missing field is noise. Iterating the fits
    # rather than testing a single origin keeps a mixed-origin bundle
    # honest: a computed fit wants software provenance, a non-computed one
    # wants a literature anchor, and a bundle carrying both should say both.
    seen: set[tuple[str, str]] = set()
    for kin in request.kinetics:
        for warning in collect_provenance_warnings(
            scientific_origin=kin.scientific_origin,
            software_release=request.analysis_software_release,
            workflow_tool_release=request.workflow_tool_release,
            literature=request.literature,
            energy_level_of_theory=NOT_APPLICABLE,
            software_release_field="analysis_software_release",
        ):
            if (warning.field, warning.code) not in seen:
                seen.add((warning.field, warning.code))
                warnings.append(warning)
    # The level of theory is the fit's own declaration, so it is named per fit.
    for kin_index, kin in enumerate(request.kinetics):
        warnings.extend(
            collect_provenance_warnings(
                scientific_origin=kin.scientific_origin,
                software_release=NOT_APPLICABLE,
                workflow_tool_release=NOT_APPLICABLE,
                literature=NOT_APPLICABLE,
                energy_level_of_theory=kin.energy_level_of_theory,
                field_prefix=f"kinetics[{kin_index}].",
            )
        )

    return warnings


def _canonical_participant_positions(fit_entries, canonical_entries) -> dict[int, int]:
    """Map a fit's 1-based participant positions to the canonical entry's, matching on entry identity.

    A fit attached to the canonical reaction entry may list the same entries in another order
    (``[h, ch3]`` against ``[ch3, h]``). Anything keyed by participant position (an interpretation's
    ``reactant:1``) must follow the entry it names, not the fit's own ordering. A repeated entry maps
    deterministically: the i-th occurrence in the fit is the i-th occurrence in the canonical list.
    """
    seen: dict[int, int] = {}
    positions: dict[int, int] = {}
    for fit_index, entry in enumerate(fit_entries, start=1):
        occurrence = seen.get(entry.id, 0)
        seen[entry.id] = occurrence + 1
        matches = [i for i, c in enumerate(canonical_entries, start=1) if c.id == entry.id]
        positions[fit_index] = matches[occurrence]
    return positions


def _assignments_in_canonical_order(assignments, fit_reactants, fit_products, canonical_reactants, canonical_products):
    """The fit's interpretation assignments, re-indexed onto the canonical entry's participant order."""
    reactant_map = _canonical_participant_positions(fit_reactants, canonical_reactants)
    product_map = _canonical_participant_positions(fit_products, canonical_products)
    remapped = []
    for assignment in assignments:
        if assignment.role == "reactant":
            assignment = assignment.model_copy(update={"participant_index": reactant_map[assignment.participant_index]})
        elif assignment.role == "product":
            assignment = assignment.model_copy(update={"participant_index": product_map[assignment.participant_index]})
        remapped.append(assignment)
    return remapped


def _fit_is_for_reaction(kin, species_key_to_entry, reactant_entries, product_entries) -> bool:
    """Whether a bundle kinetics fit is for the bundle's own reaction (null-reaction evidence).

    True when the fit's reactant and product entries equal the reaction's, as multisets and in any order.
    Bundle fits are not tied to the bundle's reaction, so a fit for another reaction must not count as
    evidence that this one happens; and such a fit attaches to the canonical reaction entry.
    """
    from collections import Counter

    def ids(keys):
        return Counter(resolve_species_key(k, species_key_to_entry, field="kinetics").id for k in keys)

    mine = (Counter(e.id for e in reactant_entries), Counter(e.id for e in product_entries))
    fit = (ids(kin.reactant_keys), ids(kin.product_keys))
    # Same direction, any order. (For a same-entries reaction the two directions are one, so a "reversed" fit is
    # covered; for any other reaction a reverse-direction fit is a record of its own and keeps its own entry.)
    return fit == mine


def persist_computed_reaction_upload(
    session: Session,
    request: ComputedReactionUploadRequest,
    *,
    created_by: int | None = None,
    review_policy: ReviewPolicy | None = ReviewPolicy(),
) -> dict:
    """Persist a complete computed reaction upload in one transaction.

    Returns a summary dict with the created row IDs.
    """

    # Key → resolved object maps
    species_key_to_entry: dict[str, object] = {}
    geometry_key_to_id: dict[str, int] = {}
    calculation_key_to_id: dict[str, int] = {}
    observation_id_by_geometry_key: dict[str, int] = {}
    # Conformer keys are scoped to the species that declared them, unlike
    # calc and geometry keys which are globally unique across the bundle.
    # That scoping is what makes an applied correction's
    # ``source_conformer_key`` owner-correct by construction: a species's
    # correction can only name that species's own conformers, so there is
    # no sibling-species conformer to borrow and no separate owner check
    # to write. Uniqueness within a species is enforced by the request
    # model, so this map loses nothing.
    observation_id_by_conformer_key: dict[str, dict[str, int]] = {}
    # Review-row targets accumulated as records are written so the
    # caller's ReviewPolicy can be applied at end-of-workflow.
    review_targets: list[RecordRef] = []
    applied_correction_ids: list[int] = []
    # Single-point energy reconciliation warnings from inline output logs.
    sp_energy_warnings: list[UploadWarning] = []
    # Provenance-presence warnings for the scientific products this bundle
    # carries. Request-derived only, so they are collected up front.
    sp_energy_warnings.extend(_collect_bundle_provenance_warnings(request))

    # ------------------------------------------------------------------
    # 1. Resolve species + conformers + calculations
    # ------------------------------------------------------------------
    filed_structures: list[tuple[ConformerObservation, object, str]] = []
    for sp in request.species:
        # The first conformer's geometry drives 3D stereo label derivation;
        # every conformer's geometry is isotope-checked against the identity.
        conformer_geometries = [conf.geometry.to_payload() for conf in sp.conformers]
        species_entry = resolve_species_entry(
            session, sp.species_entry, created_by=created_by,
            geometry=(conformer_geometries[0] if conformer_geometries else None),
            additional_geometries=conformer_geometries[1:],
        )
        species_key_to_entry[sp.key] = species_entry
        review_targets.append(
            RecordRef(SubmissionRecordType.species_entry, species_entry.id)
        )

        # Species-level calculations anchored to a conformer whose primary optimisation states constraints: that
        # conformer is not at a minimum, so the minimum rule does not judge their frequencies.
        minimum_rule_exempt = minimum_rule_exempt_calculation_keys(sp.conformers, sp.calculations)
        minimum_rule_exempt_conformers = minimum_rule_exempt_conformer_keys(sp.conformers, sp.calculations)
        anchored_calculations = anchored_calculations_by_conformer_key(sp.conformers, sp.calculations)

        # Conformers
        conformers_by_key = observation_id_by_conformer_key.setdefault(sp.key, {})
        for conf in sp.conformers:
            geom_payload = conf.geometry.to_payload()
            geometry = resolve_geometry_payload(session, geom_payload)
            geometry_key_to_id[conf.geometry.key] = geometry.id

            calculation = _persist_calculation(
                session,
                conf.calculation,
                species_entry_id=species_entry.id,
                geometry_id=geometry.id,
                geometry_key_map=geometry_key_to_id,
                created_by=created_by,
                sp_energy_warnings=sp_energy_warnings,
                is_single_atom_primary=geometry.natoms == 1,
                is_conformer_primary=True,
                minimum_rule_applies=conf.key not in minimum_rule_exempt_conformers,
            )
            calculation_key_to_id[conf.calculation.key] = calculation.id
            review_targets.append(
                RecordRef(SubmissionRecordType.calculation, calculation.id)
            )

            structure = primary_structure(conf.calculation, conf.geometry.xyz_text, anchored_calculations[conf.key])
            parsed = parse_xyz(GeometryPayload(xyz_text=structure.xyz_text))
            conformer_group, fingerprint, scheme = resolve_conformer_group(
                session, species_entry, created_by=created_by,
                smiles=sp.species_entry.smiles, xyz_atoms=parsed.atoms,
                defining=structure.defining,
                constrained=structure.constrained,
            )
            observation = ConformerObservation(
                conformer_group_id=conformer_group.id,
                scientific_origin=conf.scientific_origin,
                note=conf.note,
                created_by=created_by,
                assignment_scheme_id=scheme.id if scheme else None,
                torsion_fingerprint_json=(
                    fingerprint.to_dict() if fingerprint else None
                ),
            )
            session.add(observation)
            session.flush()
            settle_conformer_basin(session, observation, fingerprint, smiles=sp.species_entry.smiles)
            filed_structures.append(
                (observation, fingerprint, f"species[{sp.key!r}].conformers[{conf.key!r}].geometry")
            )
            observation_id_by_geometry_key[conf.geometry.key] = observation.id
            conformers_by_key[conf.key] = observation.id
            note_anchor(
                session,
                f"species[{sp.key!r}].conformers[{conf.key!r}]",
                SubmissionRecordType.conformer_observation,
                observation.id,
                scope=f"species[{sp.key!r}]",
            )
            review_targets.append(
                RecordRef(SubmissionRecordType.conformer_group, conformer_group.id)
            )
            review_targets.append(
                RecordRef(
                    SubmissionRecordType.conformer_observation, observation.id
                )
            )

            # Anchor primary calc to this conformer observation
            calculation.conformer_observation_id = observation.id

        # Additional calculations (freq, sp at higher LOT)
        for calc_in in sp.calculations:
            calculation = _persist_calculation(
                session,
                calc_in,
                species_entry_id=species_entry.id,
                geometry_key_map=geometry_key_to_id,
                created_by=created_by,
                sp_energy_warnings=sp_energy_warnings,
                minimum_rule_applies=calc_in.key not in minimum_rule_exempt,
            )
            calculation_key_to_id[calc_in.key] = calculation.id
            review_targets.append(
                RecordRef(SubmissionRecordType.calculation, calculation.id)
            )

            anchor_species_calculation_to_observation(
                calculation,
                calc_in,
                observation_id_by_conformer_key=conformers_by_key,
                observation_id_by_geometry_key=observation_id_by_geometry_key,
                warnings=sp_energy_warnings,
                field=f"species[{sp.key!r}].calculations[{calc_in.key!r}]",
            )

    session.flush()
    sp_energy_warnings.extend(collect_wide_basin_warnings(session, filed_structures))

    # Structure determinations of the species conformers. Every species calculation exists, its geometries are
    # linked and the species-level ones are anchored to their observation, so a basin claim is checked against it.
    for sp in request.species:
        for conf in sp.conformers:
            if conf.structure_determinations:
                persist_structure_determinations(
                    session,
                    list(conf.structure_determinations),
                    owner=DeterminationOwner(
                        species_entry_id=resolve_species_key(
                            sp.key, species_key_to_entry, field=f"species[{sp.key!r}]"
                        ).id,  # type: ignore[attr-defined]
                        conformer_observation_id=observation_id_by_conformer_key[sp.key][conf.key],
                    ),
                    calculations_by_key=_calculation_rows(session, calculation_key_to_id),
                    created_by=created_by,
                )

    # Geometry-identity validation for species-side opt calcs.
    # Best-effort: opt only, no-ops on missing data, never aborts the
    # upload, and a failed result is persisted as evidence rather than
    # used as a gate.
    #
    # TS geometry validation is intentionally deferred. A TS does not
    # have a single canonical species graph — its connectivity sits
    # between the reactant and product graphs — so feeding it through
    # the species-isomorphism validator would systematically mis-fire
    # as a fail. A reaction-aware TS validator (checking expected
    # forming/breaking bonds against the reaction's atom map and
    # ideally IRC endpoint geometries) is the right tool, and is
    # tracked as future work. Until then, no row is written for TS.
    for sp in request.species:
        species_smiles = structure_smiles(sp.species_entry)
        species_calc_keys: list[str] = [sp.conformers[0].calculation.key] if sp.conformers else []
        for conf in sp.conformers[1:]:
            species_calc_keys.append(conf.calculation.key)
        for calc_in in sp.calculations:
            species_calc_keys.append(calc_in.key)
        for calc_key in species_calc_keys:
            calc_id = calculation_key_to_id.get(calc_key)
            if calc_id is None:
                continue
            calc_row = session.get(Calculation, calc_id)
            if calc_row is None:
                continue
            run_and_persist_geometry_validation(
                session,
                calc_row,
                species_smiles=species_smiles,
            )

    # ------------------------------------------------------------------
    # 2. Resolve reaction
    # ------------------------------------------------------------------
    reactant_entries = [
        resolve_species_key(k, species_key_to_entry, field=f"reactant_keys[{i}]")
        for i, k in enumerate(request.reactant_keys)
    ]
    product_entries = [
        resolve_species_key(k, species_key_to_entry, field=f"product_keys[{i}]")
        for i, k in enumerate(request.product_keys)
    ]

    refuse_null_reaction_entry(
        reactant_entries,
        product_entries,
        has_transition_state=request.transition_state is not None,
        # A fit is evidence for THIS reaction only if its entries are this reaction's (either direction, any
        # order); a fit for another reaction gets an entry of its own and says nothing about this one.
        has_kinetics=any(
            _fit_is_for_reaction(kin, species_key_to_entry, reactant_entries, product_entries)
            for kin in request.kinetics
        ),
    )

    chem_reaction = resolve_chem_reaction(
        session,
        reactant_stoichiometry=compress_species_stoichiometry(reactant_entries),
        product_stoichiometry=compress_species_stoichiometry(product_entries),
    )

    # We create one reaction entry for the bundle's canonical direction
    canonical_reaction_entry = ReactionEntry(
        reaction_id=chem_reaction.id,
        created_by=created_by,
        **reaction_family_columns(session, request.reaction_family, request.reaction_family_source_note),
    )
    session.add(canonical_reaction_entry)
    session.flush()
    review_targets.append(
        RecordRef(
            SubmissionRecordType.reaction_entry, canonical_reaction_entry.id
        )
    )

    # Participant rows are kept, not just added: the atom map identifies an
    # atom by the participant *molecule* it belongs to, because the same
    # species may appear twice on one side and the two copies map to different
    # saddle-point atoms.
    structure_participants: list[tuple[str, ReactionEntryStructureParticipant]] = []
    for role, keys in (
        (ReactionRole.reactant, request.reactant_keys),
        (ReactionRole.product, request.product_keys),
    ):
        for idx, key in enumerate(keys, start=1):
            participant_row = ReactionEntryStructureParticipant(
                reaction_entry_id=canonical_reaction_entry.id,
                species_entry_id=resolve_species_key(
                    key,
                    species_key_to_entry,
                    field=f"{role.value}_keys[{idx - 1}]",
                ).id,
                role=role,
                participant_index=idx,
                created_by=created_by,
            )
            session.add(participant_row)
            structure_participants.append((key, participant_row))
    session.flush()
    if request.atom_map is None:
        # With a map, ``persist_reaction_atom_map`` derives the entry once the map is stored.
        from app.services.reaction_family_storage import store_family_derivations

        store_family_derivations(session, [canonical_reaction_entry.id])

    # ------------------------------------------------------------------
    # 3. Transition state (optional)
    # ------------------------------------------------------------------
    ts_entry = None
    ts_statmech_id: int | None = None
    ts_statmech_ref: str | None = None
    if request.transition_state:
        ts_in = request.transition_state
        ts = TransitionState(
            reaction_entry_id=canonical_reaction_entry.id,
            label=ts_in.label,
            note=ts_in.note,
            created_by=created_by,
        )
        session.add(ts)
        session.flush()

        ts_entry = TransitionStateEntry(
            transition_state_id=ts.id,
            charge=ts_in.charge,
            multiplicity=ts_in.multiplicity,
            unmapped_smiles=ts_in.unmapped_smiles,
            created_by=created_by,
        )
        session.add(ts_entry)
        session.flush()
        note_anchor(session, "transition_state", SubmissionRecordType.transition_state_entry, ts_entry.id)
        note_anchor(session, "atom_map", SubmissionRecordType.transition_state_entry, ts_entry.id)
        review_targets.append(
            RecordRef(SubmissionRecordType.transition_state, ts.id)
        )
        review_targets.append(
            RecordRef(SubmissionRecordType.transition_state_entry, ts_entry.id)
        )

        ts_geom = resolve_geometry_payload(session, ts_in.geometry.to_payload())
        geometry_key_to_id[ts_in.geometry.key] = ts_geom.id

        # The saddle point must be made of this reaction's atoms, at this
        # reaction's charge. Checked for every deposit, mapped or not: an atom
        # map would catch a formula mismatch implicitly, but only where one was
        # supplied.
        validate_transition_state_composition(
            session,
            reaction_entry_id=canonical_reaction_entry.id,
            transition_state_charge=ts_in.charge,
            transition_state_multiplicity=ts_in.multiplicity,
            transition_state_smiles=ts_in.unmapped_smiles,
            transition_state_geometry_id=ts_geom.id,
            subject_label=ts_in.label or "transition state",
        )

        ts_calc = _persist_calculation(
            session,
            ts_in.calculation,
            transition_state_entry_id=ts_entry.id,
            geometry_id=ts_geom.id,
            geometry_key_map=geometry_key_to_id,
            created_by=created_by,
            sp_energy_warnings=sp_energy_warnings,
            as_primary=True,
        )
        calculation_key_to_id[ts_in.calculation.key] = ts_calc.id
        review_targets.append(
            RecordRef(SubmissionRecordType.calculation, ts_calc.id)
        )

        for calc_in in ts_in.calculations:
            calc = _persist_calculation(
                session,
                calc_in,
                transition_state_entry_id=ts_entry.id,
                geometry_key_map=geometry_key_to_id,
                created_by=created_by,
                sp_energy_warnings=sp_energy_warnings,
            )
            calculation_key_to_id[calc_in.key] = calc.id
            review_targets.append(
                RecordRef(SubmissionRecordType.calculation, calc.id)
            )

        # Statistical-mechanics interpretation of the saddle point, through
        # the same seam the computed-species and PDep routes write theirs
        # with, so every rule that governs a species' statmech (role/type
        # compatibility, the three energy levels, ownership, scale-factor
        # resolution) governs this one. The bundle-level analysis software
        # fills in only where the block names none, as it does for a species.
        if ts_in.statmech is not None:
            ts_statmech_in = ts_in.statmech
            if (
                ts_statmech_in.software_release is None
                and request.analysis_software_release is not None
            ):
                ts_statmech_in = ts_statmech_in.model_copy(
                    update={"software_release": request.analysis_software_release}
                )
            ts_statmech_row = _persist_statmech_block(
                session,
                ts_statmech_in,
                transition_state_entry_id=ts_entry.id,
                calc_keys_to_id={
                    key: session.get(Calculation, calc_id)
                    for key, calc_id in calculation_key_to_id.items()
                },
                default_workflow_tool_release=request.workflow_tool_release,
                created_by=created_by,
                warnings=sp_energy_warnings,
                literature_field_prefix="transition_state.statmech.literature.",
                content_warning_field="transition_state.statmech",
                # A ts_determination scope names a determination of this deposit, which does not exist yet.
                defer_model_declaration=True,
            )
            if ts_statmech_row is not None:
                ts_statmech_id = ts_statmech_row.id
                note_anchor(
                    session, "transition_state.statmech", SubmissionRecordType.statmech, ts_statmech_row.id
                )
                ts_statmech_ref = ts_statmech_row.public_ref
                review_targets.append(
                    RecordRef(SubmissionRecordType.statmech, ts_statmech_row.id)
                )

        # Structured evidence for this saddle point. Optional on every
        # path; the absence of IRC evidence is reported, never rejected.
        persist_transition_state_validation_evidence(
            session,
            ts_in.validation_evidence,
            transition_state_entry_id=ts_entry.id,
            reconstruction_calculation_ids=[
                resolve_calculation_key(
                    record.source_calculation_key,
                    calculation_key_to_id,
                    field=(
                        f"transition_state.validation_evidence[{index}]."
                        f"source_calculation_key"
                    ),
                )
                # An energy_ordering record names its source calculations one
                # per energy, and the seam resolves those itself.
                if record.source_calculation_key is not None
                else None
                for index, record in enumerate(ts_in.validation_evidence)
            ],
            calculation_ids_by_key=calculation_key_to_id,
            subject_label=ts_in.label or "transition state",
            field_path="transition_state.validation_evidence",
            reaction_entry_id=canonical_reaction_entry.id,
            transition_state_geometry_id=ts_geom.id,
            created_by=created_by,
            warnings=sp_energy_warnings,
        )

        # Structure determinations of the saddle point, pinned to this bundle's own calculations by key.
        determination_rows: dict[str, StructureDetermination] = {}
        if ts_in.structure_determinations:
            persisted = persist_structure_determinations(
                session,
                list(ts_in.structure_determinations),
                owner=DeterminationOwner(transition_state_entry_id=ts_entry.id),
                calculations_by_key=_calculation_rows(session, calculation_key_to_id),
                created_by=created_by,
            )
            determination_rows = {
                declaration.key: row for declaration, row in zip(ts_in.structure_determinations, persisted, strict=True)
            }
        if ts_in.statmech is not None and ts_statmech_row is not None:
            persist_statmech_model_declaration(
                session,
                ts_statmech_row,
                ts_in.statmech.model_declaration,
                calculations_by_key=_calculation_rows(session, calculation_key_to_id),
                determinations_by_key=determination_rows,
                created_by=created_by,
                warnings_out=sp_energy_warnings,
            )

    session.flush()

    # ------------------------------------------------------------------
    # 3b. Resolve producer-declared calculation_dependency edges
    #
    # All bundle calculations are now persisted, so local-key references
    # in ``depends_on`` are guaranteed to resolve. The shared idempotent
    # helper rejects self-edges, role mismatches against existing edges,
    # and per-role one-parent-per-child violations.
    # ------------------------------------------------------------------
    def _persisted_calc(calc_key: str, *, field: str) -> Calculation:
        return session.get(
            Calculation,
            resolve_calculation_key(
                calc_key, calculation_key_to_id, field=field
            ),
        )

    def _wire_depends_on(calc_in: ComputedReactionCalculationIn) -> None:
        if not calc_in.depends_on:
            return
        child_calc = _persisted_calc(
            calc_in.key, field=f"calculations[{calc_in.key!r}].key"
        )
        for dep in calc_in.depends_on:
            parent_calc = _persisted_calc(
                dep.parent_calculation_key,
                field=(
                    f"calculations[{calc_in.key!r}].depends_on."
                    f"parent_calculation_key"
                ),
            )
            context = (
                f"calculation '{calc_in.key}'.depends_on "
                f"parent='{dep.parent_calculation_key}'"
            )
            assert_dependency_role_type_compatible(
                parent_calc, dep.role, context=context
            )
            add_dependency_edge_idempotent(
                session,
                parent_calculation_id=parent_calc.id,
                child_calculation_id=child_calc.id,
                dependency_role=dep.role,
                context=context,
            )

    for sp in request.species:
        for conf in sp.conformers:
            _wire_depends_on(conf.calculation)
        for calc_in in sp.calculations:
            _wire_depends_on(calc_in)
    if request.transition_state:
        _wire_depends_on(request.transition_state.calculation)
        for calc_in in request.transition_state.calculations:
            _wire_depends_on(calc_in)

    session.flush()

    # The bundle's calculation-key namespace as rows, for the two passes that
    # need an owner check (scf_stability sources, transport sources). The
    # ``calculation_key_to_id`` map above is ids only.
    calculation_key_to_row: dict[str, Calculation] = {
        key: session.get(Calculation, calc_id)
        for key, calc_id in calculation_key_to_id.items()
    }

    # An assembled composite's inputs are written, and its total checked, now
    # that every calculation exists, every ``depends_on`` edge is wired and
    # every inline artifact has been through single-point reconciliation,
    # and before the review policy, which can freeze them.
    sp_energy_warnings.extend(
        finalize_composite_inputs(
            session,
            calculation_key_to_id.values(),
            calculations_by_key=calculation_key_to_row,
        )
    )

    # An ``scf_stability`` block may name the job that measured it. Every
    # calculation is persisted now, so a key pointing at one declared later
    # in the payload resolves too.
    _stability_carriers: list[ComputedReactionCalculationIn] = []
    for sp in request.species:
        _stability_carriers.extend(conf.calculation for conf in sp.conformers)
        _stability_carriers.extend(sp.calculations)
    if request.transition_state:
        _stability_carriers.append(request.transition_state.calculation)
        _stability_carriers.extend(request.transition_state.calculations)
    link_scf_stability_sources(
        session,
        ((calc_in.key, calc_in.scf_stability) for calc_in in _stability_carriers),
        calculation_key_to_row,
        warnings=sp_energy_warnings,
    )

    # ------------------------------------------------------------------
    # 3b-bis. Atom map
    #
    # Sits outside the transition-state branch on purpose: the map belongs
    # to the micro reaction, and the *absence* of one has to be reported
    # for a reaction that has a saddle point but no map — which is exactly
    # the case the branch above would skip. Placed here because it needs
    # the reaction entry, its participant rows, the TS entry and every
    # geometry id at once, and all of those exist by this point.
    # ------------------------------------------------------------------
    atom_map_row = persist_reaction_atom_map(
        session,
        request.atom_map,
        reaction_entry_id=canonical_reaction_entry.id,
        transition_state_entry_id=ts_entry.id if ts_entry is not None else None,
        transition_state_geometry_id=(
            resolve_geometry_key(
                request.transition_state.geometry.key,
                geometry_key_to_id,
                field="transition_state.geometry.key",
            )
            if request.transition_state is not None
            else None
        ),
        participants=[
            ResolvedAtomMapParticipant(
                side=row.role,
                species_key=species_key,
                participant_index=row.participant_index,
                structure_participant_id=row.id,
            )
            for species_key, row in structure_participants
        ],
        geometry_id_by_key=geometry_key_to_id,
        subject_label=(
            (request.transition_state.label or "transition state")
            if request.transition_state is not None
            else "transition state"
        ),
        created_by=created_by,
        warnings=sp_energy_warnings,
    )

    # ------------------------------------------------------------------
    # 3c. Applied energy corrections (species-side + TS-side)
    #
    # Generic, workflow-tool-neutral payloads: producers explicitly
    # declare AEC/BAC/SOC totals plus optional component breakdowns.
    # ``source_calculation_key`` resolves through the bundle's global
    # calc-key namespace, but each correction targets a specific entry —
    # so we additionally enforce owner-consistency:
    #
    # * species correction → source calc must be owned by THIS species
    # * TS correction → source calc must be owned by THIS TS entry
    #
    # Frequency scale factors are intentionally not modeled here; they
    # continue to flow through ``statmech.frequency_scale_factor_id``.
    # ------------------------------------------------------------------
    for sp_index, sp in enumerate(request.species):
        if not sp.applied_energy_corrections:
            continue
        species_entry = resolve_species_key(
            sp.key, species_key_to_entry, field=f"species[{sp_index}].key"
        )
        for i, ac in enumerate(sp.applied_energy_corrections):
            source_calc_id: int | None = None
            if ac.source_calculation_key is not None:
                source_calc_id = resolve_applied_correction_source_key(
                    ac.source_calculation_key,
                    calculation_key_to_id,
                    field=(
                        f"species[{sp.key!r}].applied_energy_corrections[{i}]."
                        f"source_calculation_key"
                    ),
                    declares=_BUNDLE_CALCULATION_KEY_REMEDY,
                )
                source_calc = session.get(Calculation, source_calc_id)
                assert_calculation_owned_by(
                    source_calc,
                    code=W_APPLIED_CORRECTION_SOURCE_CALCULATION_OWNER_MISMATCH,
                    target="applied energy correction",
                    context=(
                        f"species[{sp.key!r}].applied_energy_corrections[{i}]."
                        f"source_calculation_key='{ac.source_calculation_key}'"
                    ),
                    species_entry_id=species_entry.id,
                )
            source_conf_id = resolve_applied_correction_source_key(
                ac.source_conformer_key,
                observation_id_by_conformer_key.get(sp.key, {}),
                field=(
                    f"species[{sp.key!r}].applied_energy_corrections[{i}]."
                    f"source_conformer_key"
                ),
                declares=(
                    "Every conformer under this species carries a required "
                    "'key'; 'source_conformer_key' must match one of them. "
                    "A sibling species's conformer is not in scope -- a "
                    "correction targeting one species entry cannot cite "
                    "another's structure."
                ),
            )
            assert_bac_total_has_required_components(
                session,
                ac,
                field=f"species[{sp.key!r}].applied_energy_corrections[{i}]",
                target_species_entry_id=species_entry.id,
            )
            applied = create_applied_energy_correction(
                session,
                ac,
                target_species_entry_id=species_entry.id,
                source_conformer_observation_id=source_conf_id,
                source_calculation_id=source_calc_id,
                created_by=created_by,
                field=f"species[{sp.key!r}].applied_energy_corrections[{i}]",
                warnings_out=sp_energy_warnings,
            )
            applied_correction_ids.append(applied.id)

    if request.transition_state and ts_entry is not None:
        for i, ac in enumerate(
            request.transition_state.applied_energy_corrections
        ):
            source_calc_id = None
            if ac.source_calculation_key is not None:
                source_calc_id = resolve_applied_correction_source_key(
                    ac.source_calculation_key,
                    calculation_key_to_id,
                    field=(
                        f"transition_state.applied_energy_corrections[{i}]."
                        f"source_calculation_key"
                    ),
                    declares=_BUNDLE_CALCULATION_KEY_REMEDY,
                )
                source_calc = session.get(Calculation, source_calc_id)
                assert_calculation_owned_by(
                    source_calc,
                    code=W_APPLIED_CORRECTION_SOURCE_CALCULATION_OWNER_MISMATCH,
                    target="applied energy correction",
                    context=(
                        f"transition_state.applied_energy_corrections[{i}]."
                        f"source_calculation_key='{ac.source_calculation_key}'"
                    ),
                    transition_state_entry_id=ts_entry.id,
                )
            # A transition state in this bundle declares no conformers at
            # all -- it carries one geometry and its calculations, and no
            # ``ConformerObservation`` is written for it. So the namespace
            # is empty by construction, and any key names nothing. It is
            # refused rather than ignored for the same reason every other
            # source key is: a link the depositor believes they recorded
            # and did not is worse than a link they were told they cannot
            # make.
            source_conf_id = resolve_applied_correction_source_key(
                ac.source_conformer_key,
                {},
                field=(
                    f"transition_state.applied_energy_corrections[{i}]."
                    f"source_conformer_key"
                ),
                declares=(
                    "A computed-reaction bundle declares conformers only "
                    "under a species; its transition state has none, so a "
                    "TS-side correction cannot name one."
                ),
            )
            assert_bac_total_has_required_components(
                session,
                ac,
                field=f"transition_state.applied_energy_corrections[{i}]",
                target_transition_state_entry_id=ts_entry.id,
            )
            applied = create_applied_energy_correction(
                session,
                ac,
                target_transition_state_entry_id=ts_entry.id,
                source_conformer_observation_id=source_conf_id,
                source_calculation_id=source_calc_id,
                created_by=created_by,
                field=f"transition_state.applied_energy_corrections[{i}]",
                warnings_out=sp_energy_warnings,
            )
            applied_correction_ids.append(applied.id)

    session.flush()

    # ------------------------------------------------------------------
    # 4. Thermo (per species, if provided)
    # ------------------------------------------------------------------

    # Resolve bundle-level provenance once for thermo/statmech/kinetics
    # analysis_software_release = the code that computed statmech/thermo/kinetics
    #   (e.g. RMG-Py/Arkane, MESS, MultiWell) — not the ESS (Gaussian/ORCA)
    bundle_analysis_software_release = (
        resolve_software_release_ref(session, request.analysis_software_release)
        if request.analysis_software_release is not None
        else None
    )
    bundle_workflow_tool_release = resolve_workflow_tool_release_ref(
        session, request.workflow_tool_release
    )

    thermo_ids = []
    # Correlate each species' thermo with its statmech (persisted in a
    # separate loop below) so a bundle-created COMPUTED thermo can be
    # linked to the statmech it was derived from. Keyed by species
    # participant local key, which is used consistently in both loops.
    thermo_by_species_key: dict[str, Thermo] = {}
    for sp_index, sp in enumerate(request.species):
        if sp.thermo is not None:
            species_entry = resolve_species_key(
                sp.key, species_key_to_entry, field=f"species[{sp_index}].key"
            )
            t = sp.thermo
            assert_enthalpy_reference(t)
            # Before any row is written: a self-contradicting target or protocol.
            assert_thermo_declaration(t)
            if sp_energy_warnings is not None:
                sp_energy_warnings.extend(
                    thermo_declaration_warnings(t, field_prefix=f"species[{sp.key!r}].thermo.")
                )

            # Per-thermo provenance overrides the bundle-level default.
            # The bundle value describes the run; a species whose thermo
            # came out of a different code or a paper says so here, and
            # falling back only when it stays silent keeps every deposit
            # written before these fields existed reading the same way.
            thermo_software_release = (
                resolve_software_release_ref(session, t.software_release)
                if t.software_release is not None
                else bundle_analysis_software_release
            )
            thermo_workflow_tool_release = (
                resolve_workflow_tool_release_ref(session, t.workflow_tool_release)
                if t.workflow_tool_release is not None
                else bundle_workflow_tool_release
            )
            thermo_literature = (
                resolve_or_create_literature(
                    session,
                    t.literature,
                    warnings_out=sp_energy_warnings,
                    field_prefix=f"species[{sp_index}].thermo.literature.",
                )
                if t.literature is not None
                else None
            )

            # Which calculations produced this number. The schema also
            # refuses a key that names nothing in the bundle; the refusal
            # is stated here too because the schema lives in a different
            # package and the two have drifted before. Ownership is
            # checked here because this is the layer that knows which
            # species entry each key resolved to. Resolved entirely
            # before the ``Thermo`` row exists below, so R2'/R3'/Coverage/
            # R4' (app.services.calculation_levels) can raise without
            # leaving a flushed-but-unreferenced row behind.
            thermo_resolved_sources: list[tuple[object, int]] = []
            thermo_role_links: list[RoleLink] = []
            for index, sc in enumerate(t.source_calculations):
                source_calc_id = resolve_calculation_key(
                    sc.calculation_key,
                    calculation_key_to_id,
                    field=(
                        f"species[{sp.key!r}].thermo.source_calculations"
                        f"[{index}].calculation_key"
                    ),
                )
                source_calc = session.get(Calculation, source_calc_id)
                assert_calculation_owned_by(
                    source_calc,
                    code=W_THERMO_SOURCE_CALCULATION_OWNER_MISMATCH,
                    target="thermo",
                    context=(
                        f"species[{sp.key!r}].thermo.source_calculations"
                        f"[{index}].calculation_key='{sc.calculation_key}'"
                    ),
                    species_entry_id=species_entry.id,
                )
                assert_thermo_role_matches_calculation_type(
                    source_calc,
                    role=sc.role,
                    context=(
                        f"species[{sp.key!r}].thermo.source_calculations"
                        f"[{index}].calculation_key='{sc.calculation_key}'"
                    ),
                )
                thermo_resolved_sources.append((sc.role, source_calc_id))
                if source_calc is not None:
                    thermo_role_links.append(RoleLink(sc.role.value, source_calc))

            thermo_declared_energy_lot = (
                resolve_level_of_theory_ref(session, t.energy_level_of_theory)
                if t.energy_level_of_theory is not None
                else None
            )
            assert_role_consistency(
                thermo_role_links,
                thermo_declared_energy_lot,
                duplicate_code=W_THERMO_ROLE_DUPLICATE,
                geometry_mismatch_code=W_THERMO_SP_GEOMETRY_MISMATCH,
                requires_sp_code=W_THERMO_ENERGY_LEVEL_REQUIRES_SP,
                contradiction_code=W_THERMO_ENERGY_LEVEL_CONTRADICTION,
                ambiguous_code=W_THERMO_ENERGY_LEVEL_AMBIGUOUS,
                sp_and_composite_code=W_THERMO_ENERGY_SP_AND_COMPOSITE_LINKED,
                subject="thermo",
                warnings=sp_energy_warnings,
            )

            # The target's conformer and the protocol's supporting calculations
            # are named by this bundle's local keys; resolve them to rows of
            # this species entry (the conformer namespace is the species' own).
            thermo_declarations = resolve_thermo_declarations(
                session,
                t,
                species_entry_id=species_entry.id,
                # Where each conformer is NOW: a later conformer of this bundle can link two basins and
                # merge the younger into the older, so the group captured when it was filed may be stale.
                conformer_group_ids_by_key={
                    key: session.get(ConformerObservation, observation_id).conformer_group_id
                    for key, observation_id in observation_id_by_conformer_key.get(sp.key, {}).items()
                },
                calculations_by_key=calculation_key_to_id,
                field_prefix=f"species[{sp.key!r}].thermo.",
            )
            # The reaction route writes the row itself rather than through
            # ``persist_thermo``, so it runs the last-stop check on the resolved
            # columns too.
            thermo_protocol_json = assert_thermo_declaration_columns(
                session,
                species_entry_id=species_entry.id,
                thermodynamic_target_kind=thermo_declarations.thermodynamic_target_kind,
                target_conformer_group_id=thermo_declarations.target_conformer_group_id,
                protocol_declaration=thermo_declarations.protocol_declaration,
            )

            thermo = Thermo(
                species_entry_id=species_entry.id,
                scientific_origin=t.scientific_origin,
                thermodynamic_target_kind=thermo_declarations.thermodynamic_target_kind,
                thermodynamic_target_declared_by=thermo_declarations.thermodynamic_target_declared_by,
                target_conformer_group_id=thermo_declarations.target_conformer_group_id,
                protocol_declaration=thermo_protocol_json,
                # Stored as declared, after ``assert_role_consistency`` above.
                energy_level_of_theory_id=(
                    thermo_declared_energy_lot.id
                    if thermo_declared_energy_lot is not None
                    else None
                ),
                literature_id=(
                    thermo_literature.id if thermo_literature is not None else None
                ),
                software_release_id=(
                    thermo_software_release.id
                    if thermo_software_release
                    else None
                ),
                workflow_tool_release_id=(
                    thermo_workflow_tool_release.id
                    if thermo_workflow_tool_release
                    else None
                ),
                phase=t.phase,
                reference_pressure_bar=t.reference_pressure_bar,
                enthalpy_reference_kind=t.enthalpy_reference_kind,
                enthalpy_formation_0k_kj_mol=t.enthalpy_formation_0k_kj_mol,
                enthalpy_formation_0k_uncertainty_kj_mol=t.enthalpy_formation_0k_uncertainty_kj_mol,
                h298_kj_mol=t.h298_kj_mol,
                s298_j_mol_k=t.s298_j_mol_k,
                h298_uncertainty_kj_mol=t.h298_uncertainty_kj_mol,
                s298_uncertainty_j_mol_k=t.s298_uncertainty_j_mol_k,
                tmin_k=t.tmin_k,
                tmax_k=t.tmax_k,
                note=t.note,
                created_by=created_by,
            )
            session.add(thermo)
            session.flush()
            thermo_ids.append(thermo.id)
            note_anchor(
                session,
                f"species[{sp.key!r}].thermo",
                SubmissionRecordType.thermo,
                thermo.id,
                scope=f"species[{sp.key!r}]",
            )
            thermo_by_species_key[sp.key] = thermo

            # Every source-calculation link was already resolved, role/
            # type- and role-consistency-checked above, before this row
            # existed.
            for role, calc_id in thermo_resolved_sources:
                session.add(
                    ThermoSourceCalculation(
                        thermo_id=thermo.id,
                        calculation_id=calc_id,
                        role=role,
                    )
                )

            if t.nasa is not None:
                session.add(ThermoNASA(thermo_id=thermo.id, **t.nasa.model_dump()))

            for pt in t.points:
                session.add(ThermoPoint(thermo_id=thermo.id, **pt.model_dump()))

    session.flush()

    # ------------------------------------------------------------------
    # 4b. Statmech (per species, if provided)
    # ------------------------------------------------------------------
    statmech_ids = []
    for sp_index, sp in enumerate(request.species):
        if sp.statmech is not None:
            species_entry = resolve_species_key(
                sp.key, species_key_to_entry, field=f"species[{sp_index}].key"
            )
            s = sp.statmech

            fsf_id = None
            if s.freq_scale_factor is not None:
                fsf = resolve_or_create_freq_scale_factor_ref(
                    session,
                    s.freq_scale_factor,
                    created_by=created_by,
                    warnings_out=sp_energy_warnings,
                )
                fsf_id = fsf.id

            # Per-species provenance overrides the bundle-level value, the
            # same precedence thermo uses above. Falling back rather than
            # replacing keeps every bundle that already relied on the
            # bundle-level values persisting exactly what it did before.
            statmech_software_release = (
                resolve_software_release_ref(session, s.software_release)
                if s.software_release is not None
                else bundle_analysis_software_release
            )
            statmech_workflow_tool_release = (
                resolve_workflow_tool_release_ref(session, s.workflow_tool_release)
                if s.workflow_tool_release is not None
                else bundle_workflow_tool_release
            )
            statmech_literature = (
                resolve_or_create_literature(
                    session,
                    s.literature,
                    warnings_out=sp_energy_warnings,
                    field_prefix=f"species[{sp_index}].statmech.literature.",
                )
                if s.literature is not None
                else None
            )

            # Statmech → calculation links. Producer-declared by local
            # key; resolved against the bundle's global calc namespace.
            # Owner-consistency: each referenced calc must be owned by
            # THIS species entry — a TS-owned or sibling-species-owned
            # calc is rejected with 422 (mirrors the AEC ownership
            # check above). Resolved here, entirely before the
            # ``Statmech`` row exists below, so R2'/R3'/Coverage/R4'
            # (app.services.calculation_levels) can raise without
            # leaving a flushed-but-unreferenced row behind.
            statmech_declared_energy_lot = (
                resolve_level_of_theory_ref(session, s.energy_level_of_theory)
                if s.energy_level_of_theory is not None
                else None
            )
            statmech_resolved_sources: list[tuple[object, int]] = []
            statmech_role_links: list[RoleLink] = []
            for i, sc in enumerate(s.source_calculations):
                calc_id = resolve_calculation_key(
                    sc.calculation_key,
                    calculation_key_to_id,
                    field=(
                        f"species[{sp.key!r}].statmech.source_calculations"
                        f"[{i}].calculation_key"
                    ),
                )
                calc_row = session.get(Calculation, calc_id)
                assert_calculation_owned_by(
                    calc_row,
                    code=W_STATMECH_SOURCE_CALCULATION_OWNER_MISMATCH,
                    target="statmech",
                    context=(
                        f"species[{sp.key!r}].statmech.source_calculations[{i}]."
                        f"calculation_key='{sc.calculation_key}'"
                    ),
                    species_entry_id=species_entry.id,
                )
                # The fourth statmech write path (computed-reaction bundles): the same role/type rule as the other
                # three, from the same shared service.
                assert_statmech_role_compatible(
                    calc_row,
                    role=sc.role,
                    context=(
                        f"species[{sp.key!r}].statmech.source_calculations[{i}]."
                        f"calculation_key='{sc.calculation_key}'"
                    ),
                )
                statmech_resolved_sources.append((sc.role, calc_id))
                if calc_row is not None:
                    statmech_role_links.append(RoleLink(sc.role.value, calc_row))

            assert_role_consistency(
                statmech_role_links,
                statmech_declared_energy_lot,
                duplicate_code=W_STATMECH_ROLE_DUPLICATE,
                geometry_mismatch_code=W_STATMECH_SP_GEOMETRY_MISMATCH,
                requires_sp_code=W_STATMECH_ENERGY_LEVEL_REQUIRES_SP,
                contradiction_code=W_STATMECH_ENERGY_LEVEL_CONTRADICTION,
                ambiguous_code=W_STATMECH_ENERGY_LEVEL_AMBIGUOUS,
                sp_and_composite_code=W_STATMECH_ENERGY_SP_AND_COMPOSITE_LINKED,
                subject="statmech",
                warnings=sp_energy_warnings,
            )

            statmech = Statmech(
                species_entry_id=species_entry.id,
                scientific_origin=s.scientific_origin,
                # Stored as declared, after ``assert_role_consistency`` above.
                energy_level_of_theory_id=(
                    statmech_declared_energy_lot.id
                    if statmech_declared_energy_lot is not None
                    else None
                ),
                literature_id=(
                    statmech_literature.id if statmech_literature is not None else None
                ),
                software_release_id=(
                    statmech_software_release.id if statmech_software_release else None
                ),
                workflow_tool_release_id=(
                    statmech_workflow_tool_release.id
                    if statmech_workflow_tool_release
                    else None
                ),
                is_linear=s.is_linear,
                rigid_rotor_kind=s.rigid_rotor_kind,
                external_symmetry=s.external_symmetry,
                optical_isomers=s.optical_isomers,
                point_group=s.point_group,
                statmech_treatment=s.statmech_treatment,
                rotational_constant_a_cm1=s.rotational_constant_a_cm1,
                rotational_constant_b_cm1=s.rotational_constant_b_cm1,
                rotational_constant_c_cm1=s.rotational_constant_c_cm1,
                frequency_scale_factor_id=fsf_id,
                uses_projected_frequencies=s.uses_projected_frequencies,
                note=s.note,
                created_by=created_by,
            )
            session.add(statmech)
            session.flush()
            statmech_ids.append(statmech.id)
            note_anchor(
                session,
                f"species[{sp.key!r}].statmech",
                SubmissionRecordType.statmech,
                statmech.id,
                scope=f"species[{sp.key!r}]",
            )

            for level in s.electronic_levels:
                session.add(
                    StatmechElectronicLevel(
                        statmech_id=statmech.id,
                        level_index=level.level_index,
                        energy_cm1=level.energy_cm1,
                        degeneracy=level.degeneracy,
                    )
                )

            # Link this species' COMPUTED thermo (persisted above) to the
            # statmech it was derived from. Correlated by species key so
            # each participant links to its own statmech. Experimental,
            # literature, or group-additivity thermo keeps statmech_id NULL.
            linked = thermo_by_species_key.get(sp.key)
            if (
                linked is not None
                and linked.statmech_id is None
                and linked.scientific_origin == ScientificOriginKind.computed
            ):
                linked.statmech_id = statmech.id

            # Every source-calculation link was already resolved, role/
            # type- and role-consistency-checked above, before this row
            # existed.
            for role, calc_id in statmech_resolved_sources:
                session.add(
                    StatmechSourceCalculation(
                        statmech_id=statmech.id,
                        calculation_id=calc_id,
                        role=role,
                    )
                )

            for ti, torsion_in in enumerate(s.torsions):
                scan_calc_id: int | None = None
                if torsion_in.source_scan_calculation_key is not None:
                    scan_calc_id = resolve_calculation_key(
                        torsion_in.source_scan_calculation_key,
                        calculation_key_to_id,
                        field=(
                            f"species[{sp.key!r}].statmech.torsions[{ti}]."
                            f"source_scan_calculation_key"
                        ),
                    )
                    # ``calculation_key_to_id`` spans the whole bundle --
                    # every species and the transition state -- so a key
                    # resolving here says nothing about who owns what it
                    # resolved to. Without this, one species' hindered
                    # rotor can be parameterised by another species' scan
                    # and the record looks entirely well-formed. A torsion
                    # is a result and its scan is that result's
                    # provenance; a rotor potential borrowed from a
                    # different molecule is not weaker evidence, it is
                    # evidence about something else.
                    assert_calculation_owned_by(
                        session.get(Calculation, scan_calc_id),
                        code=W_STATMECH_TORSION_SCAN_CALCULATION_OWNER_MISMATCH,
                        target="statmech torsion",
                        context=(
                            f"species[{sp.key!r}].statmech.torsions[{ti}]."
                            f"source_scan_calculation_key="
                            f"'{torsion_in.source_scan_calculation_key}'"
                        ),
                        species_entry_id=species_entry.id,
                    )

                torsion = StatmechTorsion(
                    statmech_id=statmech.id,
                    torsion_index=torsion_in.torsion_index,
                    symmetry_number=torsion_in.symmetry_number,
                    treatment_kind=torsion_in.treatment_kind,
                    dimension=torsion_in.dimension,
                    top_description=torsion_in.top_description,
                    invalidated_reason=torsion_in.invalidated_reason,
                    source_scan_calculation_id=scan_calc_id,
                )
                session.add(torsion)
                if torsion_in.coordinates:
                    session.flush()
                    for coord in torsion_in.coordinates:
                        session.add(
                            StatmechTorsionDefinition(
                                torsion_id=torsion.id,
                                coordinate_index=coord.coordinate_index,
                                atom1_index=coord.atom1_index,
                                atom2_index=coord.atom2_index,
                                atom3_index=coord.atom3_index,
                                atom4_index=coord.atom4_index,
                            )
                        )

            session.flush()
            persist_statmech_model_declaration(
                session,
                statmech,
                s.model_declaration,
                calculations_by_key=calculation_key_to_id,
                created_by=created_by,
                warnings_out=sp_energy_warnings,
            )

    session.flush()

    # ------------------------------------------------------------------
    # 4c. Transport (per species, if provided)
    #
    # Same entry as the species' thermo and statmech, same provenance
    # defaults as thermo's; the row itself is made by the one shared
    # transport service.
    # ------------------------------------------------------------------
    transport_ids: list[int] = []
    transport_refs: list[str] = []
    for sp_index, sp in enumerate(request.species):
        if sp.transport is None:
            continue
        species_entry = resolve_species_key(
            sp.key, species_key_to_entry, field=f"species[{sp_index}].key"
        )
        transport_row = persist_bundle_transport(
            session,
            sp.transport,
            species_entry_id=species_entry.id,
            calculations_by_key=calculation_key_to_row,
            default_software_release=request.analysis_software_release,
            default_workflow_tool_release=request.workflow_tool_release,
            created_by=created_by,
            warnings_out=sp_energy_warnings,
            field_prefix=f"species[{sp.key!r}].transport",
        )
        transport_ids.append(transport_row.id)
        note_anchor(
            session,
            f"species[{sp.key!r}].transport",
            SubmissionRecordType.transport,
            transport_row.id,
            scope=f"species[{sp.key!r}]",
        )
        transport_refs.append(transport_row.public_ref)

    # ------------------------------------------------------------------
    # 5. Kinetics fits
    # ------------------------------------------------------------------
    canonical_reactant_keys = list(request.reactant_keys)
    canonical_product_keys = list(request.product_keys)

    kinetics_ids = []
    barrierless_records: list[tuple[int, str]] = []
    for kin_index, kin in enumerate(request.kinetics):
        # If the fit's participant ordering matches the bundle's canonical
        # direction exactly, reuse ``canonical_reaction_entry`` rather than
        # producing a duplicate row with identical participants. Reverse
        # (or otherwise reordered) fits still get their own entry: the
        # ``(reaction_entry_id, role, participant_index)`` uniqueness on
        # ``reaction_entry_structure_participant`` requires it, and the
        # direction-specific ordering is the scientific record we want
        # kinetics to point at.
        # A fit whose entries are the bundle reaction's (either direction, any order) is a rate of THIS reaction
        # and attaches to the canonical entry; only a fit for a different set of entries gets an entry of its own.
        is_canonical_direction = (
            list(kin.reactant_keys) == canonical_reactant_keys
            and list(kin.product_keys) == canonical_product_keys
        ) or _fit_is_for_reaction(kin, species_key_to_entry, reactant_entries, product_entries)

        if is_canonical_direction:
            kin_entry = canonical_reaction_entry
        else:
            kin_reactant_entries = [
                resolve_species_key(
                    k,
                    species_key_to_entry,
                    field=f"kinetics[{kin_index}].reactant_keys[{i}]",
                )
                for i, k in enumerate(kin.reactant_keys)
            ]
            kin_product_entries = [
                resolve_species_key(
                    k,
                    species_key_to_entry,
                    field=f"kinetics[{kin_index}].product_keys[{i}]",
                )
                for i, k in enumerate(kin.product_keys)
            ]

            # A bundle kinetics reaction IS a kinetics record of that reaction.
            refuse_null_reaction_entry(kin_reactant_entries, kin_product_entries, has_kinetics=True)

            kin_chem_rxn = resolve_chem_reaction(
                session,
                reactant_stoichiometry=compress_species_stoichiometry(
                    kin_reactant_entries
                ),
                product_stoichiometry=compress_species_stoichiometry(
                    kin_product_entries
                ),
            )

            # The bundle's family is of the bundle's own entry; a fit for another reaction states none.
            kin_entry = ReactionEntry(
                reaction_id=kin_chem_rxn.id, created_by=created_by
            )
            session.add(kin_entry)
            session.flush()

            for idx, key in enumerate(kin.reactant_keys, start=1):
                session.add(
                    ReactionEntryStructureParticipant(
                        reaction_entry_id=kin_entry.id,
                        species_entry_id=resolve_species_key(
                            key,
                            species_key_to_entry,
                            field=(
                                f"kinetics[{kin_index}].reactant_keys"
                                f"[{idx - 1}]"
                            ),
                        ).id,
                        role=ReactionRole.reactant,
                        participant_index=idx,
                        created_by=created_by,
                    )
                )
            for idx, key in enumerate(kin.product_keys, start=1):
                session.add(
                    ReactionEntryStructureParticipant(
                        reaction_entry_id=kin_entry.id,
                        species_entry_id=resolve_species_key(
                            key,
                            species_key_to_entry,
                            field=(
                                f"kinetics[{kin_index}].product_keys"
                                f"[{idx - 1}]"
                            ),
                        ).id,
                        role=ReactionRole.product,
                        participant_index=idx,
                        created_by=created_by,
                    )
                )
            session.flush()
            from app.services.reaction_family_storage import store_family_derivations

            store_family_derivations(session, [kin_entry.id])

        ea_kj_mol = (
            convert_ea_to_kj_mol(kin.reported_ea, kin.reported_ea_units)
            if kin.reported_ea is not None
            else None
        )
        ea_uncertainty_kj_mol = (
            convert_ea_to_kj_mol(kin.d_reported_ea, kin.reported_ea_units)
            if kin.d_reported_ea is not None
            else None
        )

        # Resolve bundle-level provenance
        literature = (
            resolve_or_create_literature(
                session, request.literature, warnings_out=sp_energy_warnings
            )
            if request.literature is not None
            else None
        )
        workflow_tool_release = resolve_workflow_tool_release_ref(
            session, request.workflow_tool_release
        )

        # Kinetics evidence the standalone route also takes. Resolved before
        # the row is written, by the same helpers, so a bundle refuses
        # exactly what ``POST /uploads/kinetics`` refuses: an unknown or
        # mis-owned statmech, transition state, calculation or network ref.
        kin_field_prefix = f"kinetics[{kin_index}]."
        kin_network_kinetics_id = resolve_network_kinetics_ref(
            session,
            kin.network_kinetics_ref,
            field=f"{kin_field_prefix}network_kinetics_ref",
        )
        fit_reactant_entries = [
            resolve_species_key(k, species_key_to_entry, field=f"kinetics[{kin_index}].reactant_keys[{i}]")
            for i, k in enumerate(kin.reactant_keys)
        ]
        fit_product_entries = [
            resolve_species_key(k, species_key_to_entry, field=f"kinetics[{kin_index}].product_keys[{i}]")
            for i, k in enumerate(kin.product_keys)
        ]
        if kin_entry is canonical_reaction_entry:
            # The fit is stored on the canonical entry, so its participant positions are the canonical entry's.
            interpretation_assignments = _assignments_in_canonical_order(
                kin.interpretation_assignments,
                fit_reactant_entries,
                fit_product_entries,
                reactant_entries,
                product_entries,
            )
            reactant_entries_for_fit, product_entries_for_fit = reactant_entries, product_entries
        else:
            interpretation_assignments = kin.interpretation_assignments
            reactant_entries_for_fit, product_entries_for_fit = fit_reactant_entries, fit_product_entries
        resolved_interpretations = resolve_interpretation_assignments(
            session,
            interpretation_assignments,
            reactant_entries=reactant_entries_for_fit,
            product_entries=product_entries_for_fit,
            created_by=created_by,
            reaction_entry=kin_entry,
            ts_scope="reaction",
            field_prefix=kin_field_prefix,
        )

        # The determination, applicability and protocol the fit declares, resolved by the
        # same service as the standalone route (here the transition state may be any entry
        # of the same graph reaction, as for the fit's own tunneling evidence).
        declarations = resolve_kinetics_declarations(
            session,
            kin,
            reaction_entry=kin_entry,
            literature_id=literature.id if literature else None,
            workflow_tool_release_id=(
                workflow_tool_release.id if workflow_tool_release else None
            ),
            network_kinetics_id=kin_network_kinetics_id,
            ts_scope="reaction",
            calculations_by_key=calculation_key_to_id,
            created_by=created_by,
            field_prefix=kin_field_prefix,
        )
        # The row is built here rather than by ``persist_kinetics``, so it takes the same
        # last-stop check on the resolved columns.
        declared_applicability, declared_protocol = assert_kinetics_declaration_columns(
            session,
            reaction_entry_id=kin_entry.id,
            direction=kin.direction,
            scientific_origin=kin.scientific_origin,
            model_kind=kin.model_kind,
            is_third_body=kin.is_third_body,
            pressure_context=kin.pressure_context,
            pressure_bar=kin.pressure_bar,
            literature_id=literature.id if literature else None,
            workflow_tool_release_id=(
                workflow_tool_release.id if workflow_tool_release else None
            ),
            network_kinetics_id=kin_network_kinetics_id,
            determination_id=declarations.determination_id,
            representation_role=declarations.representation_role,
            applicability_declaration=declarations.applicability_declaration,
            protocol_declaration=declarations.protocol_declaration,
            ts_scope="reaction",
        )

        kin_declared_energy_lot = (
            resolve_level_of_theory_ref(session, kin.energy_level_of_theory)
            if kin.energy_level_of_theory is not None
            else None
        )
        kin_energy_links: list[RoleLink] = []

        kinetics = Kinetics(
            reaction_entry_id=kin_entry.id,
            scientific_origin=kin.scientific_origin,
            model_kind=kin.model_kind,
            direction=kin.direction,
            reversible=kin.reversible,
            is_third_body=kin.is_third_body,
            determination_id=declarations.determination_id,
            representation_role=declarations.representation_role,
            applicability_declaration=declared_applicability,
            protocol_declaration=declared_protocol,
            # Stored as declared, after the consistency check below.
            energy_level_of_theory_id=(
                kin_declared_energy_lot.id if kin_declared_energy_lot is not None else None
            ),
            literature_id=literature.id if literature else None,
            software_release_id=(
                bundle_analysis_software_release.id
                if bundle_analysis_software_release
                else None
            ),
            workflow_tool_release_id=(
                workflow_tool_release.id if workflow_tool_release else None
            ),
            network_kinetics_id=kin_network_kinetics_id,
            a=kin.a,
            a_units=kin.a_units,
            n=kin.n,
            t0_k=kin.t0_k,
            ea_kj_mol=ea_kj_mol,
            a_uncertainty=kin.a_uncertainty,
            a_uncertainty_kind=kin.a_uncertainty_kind,
            n_uncertainty=kin.n_uncertainty,
            ea_uncertainty_kj_mol=ea_uncertainty_kj_mol,
            tmin_k=kin.tmin_k,
            tmax_k=kin.tmax_k,
            degeneracy=kin.degeneracy,
            degeneracy_convention=KineticsDegeneracyConvention(
                kin.degeneracy_convention.value
            ),
            tunneling_model=kin.tunneling_model,
            pressure_context=kin.pressure_context,
            pressure_bar=kin.pressure_bar,
            note=kin.note,
            created_by=created_by,
        )
        session.add(kinetics)
        session.flush()
        kinetics_ids.append(kinetics.id)
        note_anchor(session, f"kinetics[{kin_index}]", SubmissionRecordType.kinetics, kinetics.id)
        # Bundle-root provenance the workflow wrote onto every kinetics row: a gap in it is a gap in each.
        for root_field in ("workflow_tool_release", "analysis_software_release", "literature"):
            note_anchor(session, root_field, SubmissionRecordType.kinetics, kinetics.id, fan_out=True)

        persist_kinetics_bath_gas(
            session,
            kinetics,
            [
                (
                    resolve_species_key(
                        bg.species_key,
                        species_key_to_entry,
                        field=f"{kin_field_prefix}bath_gas[{bg_index}].species_key",
                    ),
                    bg.mole_fraction,
                )
                for bg_index, bg in enumerate(kin.bath_gas)
            ],
            field=f"{kin_field_prefix}bath_gas",
        )
        persist_interpretation_assignments(session, kinetics, resolved_interpretations)
        if kin.tunneling_application is not None:
            persist_tunneling_application(
                session,
                kinetics,
                kin.tunneling_application,
                reaction_entry=kin_entry,
                ts_scope="reaction",
                field_prefix=kin_field_prefix,
            )

        # Producer-controlled provenance takes precedence over the
        # legacy fallback. When ``kin.source_calculations`` is non-empty
        # we write exactly the declared rows (after role/type/owner
        # compatibility check) and skip the fallback. When it is empty
        # we run the legacy auto-link to preserve existing behavior for
        # producers that haven't migrated to declaring source calcs.
        if kin.source_calculations:
            for entry_index, entry in enumerate(kin.source_calculations):
                calc_id = resolve_calculation_key(
                    entry.calculation_key,
                    calculation_key_to_id,
                    field=(
                        f"kinetics.source_calculations[{entry_index}]."
                        f"calculation_key"
                    ),
                )
                source_calc = session.get(Calculation, calc_id)
                assert_kinetics_source_role_compatible(
                    calculation=source_calc,
                    role=entry.role,
                    calculation_key=entry.calculation_key,
                )
                session.add(
                    KineticsSourceCalculation(
                        kinetics_id=kinetics.id,
                        calculation_id=calc_id,
                        role=entry.role,
                        path_ordinal=entry.path_ordinal,
                        path_coordinate_angstrom=entry.path_coordinate_angstrom,
                    )
                )
                kin_energy_links.append(RoleLink(entry.role.value, source_calc))
        else:
            # Legacy fallback: auto-link the first species-owned SP calc
            # found for each reactant/product as reactant_energy /
            # product_energy. Producer-declared source_calculations is
            # the preferred surface; this remains for backward
            # compatibility with producers that emit no explicit links.
            sp_calcs_by_species_key = _index_species_sp_calcs(
                request, calculation_key_to_id
            )
            # H + H names the same species key twice: link a given
            # (calculation, role) once, or the primary key collides.
            already_linked: set[tuple[int, KineticsCalculationRole]] = set()
            for key, role in [
                *[
                    (k, KineticsCalculationRole.reactant_energy)
                    for k in kin.reactant_keys
                ],
                *[
                    (k, KineticsCalculationRole.product_energy)
                    for k in kin.product_keys
                ],
            ]:
                sp_calc_ids = sp_calcs_by_species_key.get(key, [])
                if sp_calc_ids and (sp_calc_ids[0], role) not in already_linked:
                    already_linked.add((sp_calc_ids[0], role))
                    session.add(
                        KineticsSourceCalculation(
                            kinetics_id=kinetics.id,
                            calculation_id=sp_calc_ids[0],
                            role=role,
                        )
                    )
                    kin_energy_links.append(
                        RoleLink(role.value, session.get(Calculation, sp_calc_ids[0]))
                    )

        if kin.barrierless is not None:
            session.flush()
            persist_barrierless_treatment(
                session,
                kinetics,
                kin.barrierless,
                reaction_id=kin_entry.reaction_id,
                created_by=created_by,
                field=f"{kin_field_prefix}barrierless",
            )
            barrierless_records.append((kinetics.id, f"{kin_field_prefix}barrierless"))

        # A declared level must not contradict the energies this record links (the
        # same check thermo and statmech apply; nothing is inferred when none is linked).
        assert_kinetics_energy_level_consistency(kin_energy_links, kin_declared_energy_lot)
        if kin_declared_energy_lot is not None:
            sp_energy_warnings.extend(
                one_electron_hf_warnings(
                    kinetics_one_electron_hf_substitutions(
                        [link.calculation for link in kin_energy_links], kin_declared_energy_lot
                    ),
                    kin_declared_energy_lot,
                    field=f"{kin_field_prefix}energy_level_of_theory",
                )
            )

    session.flush()
    sp_energy_warnings.extend(barrierless_warnings(session, barrierless_records))

    review_targets.extend(
        RecordRef(SubmissionRecordType.kinetics, kid) for kid in kinetics_ids
    )
    review_targets.extend(
        RecordRef(SubmissionRecordType.thermo, tid) for tid in thermo_ids
    )
    review_targets.extend(
        RecordRef(SubmissionRecordType.statmech, sid) for sid in statmech_ids
    )
    review_targets.extend(
        RecordRef(SubmissionRecordType.transport, tid) for tid in transport_ids
    )
    review_targets.extend(
        RecordRef(SubmissionRecordType.applied_energy_correction, aid)
        for aid in applied_correction_ids
    )
    note_calculation_keys(session, calculation_key_to_id)
    for sp in request.species:
        if sp.applied_energy_corrections:
            note_preferred_scope_anchor(
                session, f"species[{sp.key!r}].applied_energy_corrections", f"species[{sp.key!r}]"
            )
    apply_review_policy(
        session,
        targets=current_conformer_group_targets(session, review_targets),
        policy=review_policy,
        created_by=created_by,
    )

    # Evaluated last, once every calculation and every inline artifact in
    # the bundle is flushed, over every calculation the bundle touched
    # (species-owned and TS-owned alike) — an opt and its sibling sp can
    # arrive as two calcs in the same bundle and both must already be
    # visible here.
    sp_energy_warnings.extend(
        collect_converged_opt_energy_warnings(
            session, calculation_key_to_id.values()
        )
    )
    sp_energy_warnings.extend(
        collect_named_composite_deposit_warnings(
            session, calculation_key_to_id.values()
        )
    )
    sp_energy_warnings.extend(
        collect_scan_coordinate_warnings(session, calculation_key_to_id.values())
    )
    sp_energy_warnings.extend(
        collect_wavefunction_reliability_warnings(session, calculation_key_to_id.values())
    )
    sp_energy_warnings.extend(
        collect_frequency_scale_factor_software_mismatch_warnings(
            session, statmech_ids
        )
    )
    sp_energy_warnings.extend(collect_statmech_external_symmetry_warnings(session, statmech_ids))

    return {
        "reaction_entry_id": canonical_reaction_entry.id,
        "reaction_id": chem_reaction.id,
        "transition_state_entry_id": ts_entry.id if ts_entry else None,
        "atom_map_id": atom_map_row.id if atom_map_row is not None else None,
        "kinetics_ids": kinetics_ids,
        "thermo_ids": thermo_ids,
        "statmech_ids": statmech_ids,
        "transport_ids": transport_ids,
        "transport_refs": transport_refs,
        "transition_state_statmech_id": ts_statmech_id,
        "transition_state_statmech_ref": ts_statmech_ref,
        "species_entry_ids": [e.id for e in species_key_to_entry.values()],
        "species_count": len(request.species),
        # Expose the bundle-local calc-key → assigned-id map so the
        # client builder layer can plan second-phase artifact uploads
        # without re-walking the bundle. Response-only; unchanged
        # request payload.
        "calculation_keys": dict(calculation_key_to_id),
        "warnings": sp_energy_warnings,
    }
