"""Bundle workflow for ``POST /api/v1/uploads/computed-species``.

Self-contained: identity + conformers + per-conformer calcs + artifacts +
optional thermo, persisted in one SQL transaction with bundle-level
artifact compensation. Local string keys are the only cross-references
inside the bundle — there are no DB FK ids in the request payload.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy.orm import Session
from tckdb_schemas.hessian_method_assumption import (
    calculation_deck_method,
    calculation_echo_method,
    calculation_numfreq_energy_implied,
    calculation_reported_method,
)
from tckdb_schemas.thermo_declarations import ThermoTargetDeclaration
from tckdb_schemas.upload_warning import UploadWarning

from app.chemistry.geometry import parse_xyz
from app.chemistry.species import structure_smiles
from app.db.models.calculation import Calculation
from app.db.models.common import (
    CalculationType,
    ScientificOriginKind,
    SubmissionRecordType,
)
from app.db.models.species import ConformerGroup, ConformerObservation
from app.db.models.statmech import (
    Statmech,
    StatmechElectronicLevel,
    StatmechSourceCalculation,
    StatmechTorsion,
    StatmechTorsionDefinition,
)
from app.db.models.thermo import Thermo
from app.db.models.transport import Transport
from app.schemas.entities.thermo import ThermoSourceCalculationCreate
from app.schemas.fragments.calculation import (
    CalculationWithResultsPayload,
    SCFStabilityPayload,
)
from app.schemas.fragments.geometry import GeometryPayload
from app.schemas.fragments.refs import WorkflowToolReleaseRef
from app.schemas.workflows.computed_species_upload import (
    CalculationInBundle,
    ComputedSpeciesUploadRequest,
    ConformerInBundle,
    StatmechInBundle,
    ThermoInBundle,
)
from app.schemas.workflows.thermo_upload import ThermoUploadRequest
from app.services.artifact_persistence import (
    _compensate_stored_objects,
    persist_artifact_batch,
    validate_and_decode_all_artifacts,
)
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
    assert_role_consistency,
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
    _DEPENDENCY_ROLE_FOR_TYPE,
    _INVERTED_DEPENDENCY_ROLE_FOR_TYPE,
    add_dependency_edge_idempotent,
    assert_dependency_role_type_compatible,
    attach_calculation_input_geometries,
    attach_calculation_output_geometries,
    collect_converged_opt_energy_warnings,
    dependency_role_type_compatible,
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
from app.services.conformer_resolution import (
    collect_wide_basin_warnings,
    current_conformer_group_targets,
    primary_structure,
    resolve_conformer_group,
    settle_conformer_basin,
)
from app.services.deposit_warnings import (
    attribute_warnings,
    note_anchor,
    note_calculation_keys,
    note_preferred_scope_anchor,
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
from app.services.literature_resolution import resolve_or_create_literature
from app.services.local_key_resolution import resolve_calculation_key
from app.services.monatomic import statmech_subject_is_polyatomic
from app.services.output_log_coverage import try_output_log_coverage_warning
from app.services.provenance_warnings import (
    collect_provenance_warnings,
    collect_statmech_content_warnings,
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
)
from app.services.structure_determination_resolution import DeterminationOwner, persist_structure_determinations
from app.services.thermo_declaration_resolution import (
    ResolvedThermoDeclarations,
    assert_thermo_declaration,
    resolve_thermo_declarations,
)
from app.services.thermo_resolution import persist_thermo, resolve_thermo_upload
from app.services.wavefunction_reliability_warnings import collect_wavefunction_reliability_warnings
from app.workflows.thermo import assert_enthalpy_reference, assert_thermo_role_matches_calculation_type
from app.workflows.transport import persist_bundle_transport

#: How a computed-species bundle declares a name in the conformer
#: namespace, phrased as the object of the remedy sentence in
#: ``resolve_applied_correction_source_key``.
_BUNDLE_CONFORMER_KEY_REMEDY = (
    "Every conformer in this bundle carries a required 'key'; "
    "'source_conformer_key' must match one of them."
)

#: The same, for the calculation namespace. A correction's source key is
#: one repair whichever kind of name it uses, so it keeps
#: ``resolve_applied_correction_source_key`` and its published code
#: rather than the bundle-wide ``calculation_key_undeclared``; only the
#: remedy sentence changes.
_BUNDLE_CALCULATION_KEY_REMEDY = (
    "Every calculation in this bundle carries a required 'key'; "
    "'source_calculation_key' must match one of them."
)


# ---------------------------------------------------------------------------
# Outcome dataclasses
# ---------------------------------------------------------------------------


@dataclass
class ConformerUploadOutcomeInBundle:
    conformer_in_bundle: ConformerInBundle
    observation: ConformerObservation
    group_id: int
    primary_calculation: Calculation
    additional_calculations: list[Calculation] = field(default_factory=list)


@dataclass
class ComputedSpeciesUploadOutcome:
    species_entry_id: int
    conformers: list[ConformerUploadOutcomeInBundle]
    thermo: Thermo | None
    statmech: Statmech | None = None
    transport: Transport | None = None
    #: Non-blocking warnings raised while persisting inline artifacts —
    #: currently single-point energy reconciliation (fill/mismatch). The
    #: route merges these into the upload response.
    warnings: list[UploadWarning] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _to_calc_with_results_payload(
    calc_in: CalculationInBundle,
) -> CalculationWithResultsPayload:
    """Build the existing primitive payload from a bundle calc block.

    Drops bundle-only fields (``key``, ``depends_on``, ``artifacts``) and
    forwards everything else — including the inline ``literature``
    fragment, which the shared payload carries in place of a raw
    ``literature_id`` — so the existing
    ``resolve_and_persist_calculation_with_results`` service can be reused
    unchanged. The citation is resolved there, once, rather than here.
    """
    payload = CalculationWithResultsPayload(
        type=calc_in.type,
        software_release=calc_in.software_release,
        workflow_tool_release=calc_in.workflow_tool_release,
        level_of_theory=calc_in.level_of_theory,
        literature=calc_in.literature,
        execution_environment=calc_in.execution_environment,
        actual_protocol_declaration=calc_in.actual_protocol_declaration,
        opt_result=calc_in.opt_result,
        freq_result=calc_in.freq_result,
        sp_result=calc_in.sp_result,
        composite_result=calc_in.composite_result,

        sp_energy_components=list(calc_in.sp_energy_components),
        irc_result=calc_in.irc_result,
        path_search_result=calc_in.path_search_result,
        wavefunction_diagnostic=calc_in.wavefunction_diagnostic,
        spin_diagnostic=calc_in.spin_diagnostic,
        scf_stability=(
            None
            if calc_in.scf_stability is None
            else SCFStabilityPayload(
                **calc_in.scf_stability.model_dump(
                    exclude={"source_calculation_key"}
                )
            )
        ),
        hessian=calc_in.hessian,
        input_geometries=calc_in.input_geometries,
        output_geometries=calc_in.output_geometries,
        parameters=calc_in.parameters,
        parameters_json=calc_in.parameters_json,
        parameters_parser=calc_in.parameters_parser,
        parameters_extracted_at=calc_in.parameters_extracted_at,
        constraints=calc_in.constraints,
    )
    # The inline input deck and output log are not part of the shared payload;
    # carry what the deck states and the log reports about the Hessian method
    # so persistence stores the tau that validation judged.
    payload._deck_hessian_method = calculation_deck_method(calc_in)
    payload._reported_hessian_method = calculation_reported_method(calc_in)
    payload._echo_hessian_method = calculation_echo_method(calc_in)
    payload._numfreq_energy_implied = calculation_numfreq_energy_implied(calc_in)
    return payload


def _build_synthetic_thermo_upload_request(
    thermo_in: ThermoInBundle,
    *,
    species_entry_payload,
    thermodynamic_target: ThermoTargetDeclaration,
    default_workflow_tool_release: WorkflowToolReleaseRef | None = None,
) -> ThermoUploadRequest:
    """Construct a ``ThermoUploadRequest`` from the bundle's thermo block.

    ``thermodynamic_target`` is the block's target in standalone form: a
    ``single_conformer`` target names its resolved group by public ref.

    The bundle's ``ThermoInBundle`` shape is intentionally a strict
    subset of ``ThermoUploadRequest`` (no inline ``calculations`` /
    ``source_calculations``) — those resolve from the bundle's calc-key
    namespace separately. The synthetic request is fed to
    ``resolve_thermo_upload`` to pick up provenance resolution for free.

    ``default_workflow_tool_release`` is the bundle root's value, applied
    only where the thermo block itself names none.
    """
    return ThermoUploadRequest(
        species_entry=species_entry_payload,
        scientific_origin=thermo_in.scientific_origin,
        literature=thermo_in.literature,
        software_release=thermo_in.software_release,
        workflow_tool_release=(
            thermo_in.workflow_tool_release or default_workflow_tool_release
        ),
        phase=thermo_in.phase,
        reference_pressure_bar=thermo_in.reference_pressure_bar,
        enthalpy_reference_kind=thermo_in.enthalpy_reference_kind,
        enthalpy_formation_0k_kj_mol=thermo_in.enthalpy_formation_0k_kj_mol,
        enthalpy_formation_0k_uncertainty_kj_mol=thermo_in.enthalpy_formation_0k_uncertainty_kj_mol,
        h298_kj_mol=thermo_in.h298_kj_mol,
        s298_j_mol_k=thermo_in.s298_j_mol_k,
        h298_uncertainty_kj_mol=thermo_in.h298_uncertainty_kj_mol,
        s298_uncertainty_j_mol_k=thermo_in.s298_uncertainty_j_mol_k,
        tmin_k=thermo_in.tmin_k,
        tmax_k=thermo_in.tmax_k,
        note=thermo_in.note,
        points=thermo_in.points,
        nasa=thermo_in.nasa,
        thermodynamic_target=thermodynamic_target,
        calculations=[],
        source_calculations=[],
        applied_energy_corrections=[],
    )


def _standalone_thermo_target(
    session: Session, declarations: ResolvedThermoDeclarations
) -> ThermoTargetDeclaration:
    """A resolved target as a standalone upload states it: the group by public ref, never by key."""
    group_ref = (
        session.get(ConformerGroup, declarations.target_conformer_group_id).public_ref
        if declarations.target_conformer_group_id is not None
        else None
    )
    return ThermoTargetDeclaration(
        kind=declarations.thermodynamic_target_kind.value,
        declared_by=declarations.thermodynamic_target_declared_by.value,
        conformer_group_ref=group_ref,
    )


# ---------------------------------------------------------------------------
# Main workflow
# ---------------------------------------------------------------------------


def persist_computed_species_upload(
    session: Session,
    request: ComputedSpeciesUploadRequest,
    *,
    created_by: int | None = None,
    review_policy: ReviewPolicy | None = ReviewPolicy(),
) -> ComputedSpeciesUploadOutcome:
    """Persist a complete computed-species bundle.

    Order:
      1. Pass 1 — decode + validate every artifact across the bundle
         in memory, before any DB or S3 write.
      2. Resolve the species entry.
      3. Per conformer: resolve geometry + conformer group + create the
         observation row.
      4. Per conformer: persist the primary calculation (type=opt) and
         any additional calculations; auto-edges to primary fire as
         usual via ``resolve_and_persist_calculation_with_results`` /
         ``persist_additional_calculations``-equivalent logic.
      5. Resolve every ``depends_on`` edge by local key; insert
         non-duplicate ``CalculationDependency`` rows.
      6. Persist artifacts per calc using ``persist_artifact_batch`` and
         accumulate stored shas across the whole bundle for cross-step
         compensation.
      7. If ``thermo`` provided: build the synthetic ThermoUploadRequest,
         resolve and splice in resolved source calc links, persist.
      8. If ``thermo.applied_energy_corrections`` non-empty: resolve each
         ``source_calculation_key`` and persist the applied row.
      9. Final ``session.flush()``.
    """
    # Pass 1: decode + validate artifacts before any DB or S3 write.
    all_artifacts = []
    for conf in request.conformers:
        all_artifacts.extend(conf.primary_calculation.artifacts)
        for calc_in in conf.additional_calculations:
            all_artifacts.extend(calc_in.artifacts)
    validate_and_decode_all_artifacts(all_artifacts)

    # Step 2: resolve the species entry.
    species_entry = resolve_species_entry(
        session,
        request.species_entry,
        created_by=created_by,
        # The first conformer's geometry supplies 3D stereo perception; every
        # conformer's geometry is cross-checked against the isotope labels
        # declared in the SMILES.
        geometry=(request.conformers[0].geometry if request.conformers else None),
        additional_geometries=[conf.geometry for conf in request.conformers[1:]],
    )

    # Step 3: per conformer, resolve geometry + group + observation.
    conformer_outcomes: list[ConformerUploadOutcomeInBundle] = []
    filed_structures: list[tuple[ConformerObservation, object, str]] = []
    for conf_in in request.conformers:
        geometry = resolve_geometry_payload(session, conf_in.geometry)

        structure = primary_structure(conf_in.primary_calculation, conf_in.geometry.xyz_text)
        parsed = parse_xyz(GeometryPayload(xyz_text=structure.xyz_text))
        conformer_group, fingerprint, scheme = resolve_conformer_group(
            session,
            species_entry,
            created_by=created_by,
            smiles=request.species_entry.smiles,
            xyz_atoms=parsed.atoms,
            defining=structure.defining,
        )
        observation = ConformerObservation(
            conformer_group_id=conformer_group.id,
            scientific_origin=ScientificOriginKind.computed,
            note=conf_in.note,
            created_by=created_by,
            assignment_scheme_id=scheme.id if scheme is not None else None,
            torsion_fingerprint_json=fingerprint.to_dict()
            if fingerprint is not None
            else None,
        )
        session.add(observation)
        session.flush()
        settle_conformer_basin(session, observation, fingerprint, smiles=request.species_entry.smiles)
        filed_structures.append((observation, fingerprint, f"conformers[{conf_in.key!r}].geometry"))

        # Step 4: primary opt + additionals. We replicate the
        # /uploads/conformers anchor-and-link logic here because the
        # bundle wraps multiple conformers in one transaction.
        primary_calc = resolve_and_persist_calculation_with_results(
            session,
            _to_calc_with_results_payload(conf_in.primary_calculation),
            species_entry_id=species_entry.id,
            created_by=created_by,
            as_primary=True,
        )
        primary_calc.conformer_observation_id = observation.id
        # Producer-explicit output_geometries take precedence. Otherwise
        # the narrowed fallback only fires for opt (the one calc type
        # whose converged output IS the conformer geometry); freq, sp,
        # and all other types now produce zero output_geometry rows
        # unless the producer declares them explicitly. Bundle's primary
        # calc is type=opt, so this fallback fires for the primary slot,
        # except for a one-atom conformer, whose primary may be an
        # sp; ``is_single_atom_primary`` gives that sp the same final
        # output link, so the atom's geometry is still reachable from the
        # conformer.
        attach_calculation_output_geometries(
            session,
            calc=primary_calc,
            explicit_output_geometries=conf_in.primary_calculation.output_geometries,
            fallback_geometry_id=geometry.id,
            is_single_atom_primary=geometry.natoms == 1,
            is_conformer_primary=True,
            context=(
                f"calculation '{conf_in.primary_calculation.key}' "
                f"(type='{primary_calc.type.value}')"
            ),
        )
        # Producer-explicit input_geometries take precedence; otherwise
        # the freq/sp fallback links the conformer geometry. opt skips
        # the fallback (its real input is the pre-opt xyz, not the
        # conformer geometry) and only gets a row when the producer
        # declares one.
        attach_calculation_input_geometries(
            session,
            calc=primary_calc,
            explicit_input_geometries=conf_in.primary_calculation.input_geometries,
            fallback_geometry_id=geometry.id,
            context=(
                f"calculation '{conf_in.primary_calculation.key}' "
                f"(type='{primary_calc.type.value}')"
            ),
        )

        # FOLLOW-UP: the additional-calc anchor logic below
        # (output-geometry link + auto-edge to primary opt) duplicates
        # ``app.services.calculation_resolution.persist_additional_calculations``.
        # Inline here because the bundle needs to thread observation_id
        # and run before its own ``session.flush()``, which the existing
        # service does internally and would force a different ordering.
        # Refactor target: extract a shared "attach-additional" helper
        # that takes ``observation_id`` and returns the row without
        # flushing, then have both the bundle and the primitive
        # ``/uploads/conformers`` workflows call it. Tracked separately;
        # acceptable as v0 inline duplication.
        additional_calcs: list[Calculation] = []
        for additional_in in conf_in.additional_calculations:
            child_calc = resolve_and_persist_calculation_with_results(
                session,
                _to_calc_with_results_payload(additional_in),
                species_entry_id=species_entry.id,
                created_by=created_by,
            )
            child_calc.conformer_observation_id = observation.id

            # Producer-explicit output_geometries take precedence. The
            # fallback only fires for opt; freq, sp, and all other types
            # produce zero output_geometry rows unless the producer
            # declares them explicitly.
            attach_calculation_output_geometries(
                session,
                calc=child_calc,
                explicit_output_geometries=additional_in.output_geometries,
                fallback_geometry_id=geometry.id,
                context=(
                    f"calculation '{additional_in.key}' "
                    f"(type='{additional_in.type.value}')"
                ),
            )

            # Producer-explicit input_geometries take precedence; the
            # fallback links the conformer geometry only for freq/sp.
            attach_calculation_input_geometries(
                session,
                calc=child_calc,
                explicit_input_geometries=additional_in.input_geometries,
                fallback_geometry_id=geometry.id,
                stated_geometry_id=geometry.id,
                stated_geometry_label="the geometry of the conformer it belongs to",
                context=(
                    f"calculation '{additional_in.key}' "
                    f"(type='{additional_in.type.value}')"
                ),
            )

            # Persist scan_result for type=scan calcs after the calc row
            # exists. The schema layer guarantees scan_result is only
            # present for type=scan; the primary calc is type=opt by
            # construction so scan only ever rides as an additional.
            if (
                additional_in.type == CalculationType.scan
                and additional_in.scan_result is not None
            ):
                persist_calculation_scan(
                    session, child_calc.id, additional_in.scan_result
                )

            # Auto-edge to primary opt when the additional type maps to
            # a known dependency role (mirrors persist_additional_calculations).
            dep_role = _DEPENDENCY_ROLE_FOR_TYPE.get(additional_in.type)
            # The guard fires for a one-atom conformer with an ``sp`` primary:
            # ``ConformerInBundle.validate_primary_is_opt`` admits
            # that shape, and the atom has no ``opt`` for a ``single_point_on``
            # edge to name. The additional calculation is stored and anchored
            # to the observation; only the inferred edge is skipped, and no
            # ``dependency_edge_not_inferred`` warning is raised, because the
            # edge does not exist to be missed. Any edge the producer names
            # itself goes through ``depends_on`` below.
            if dep_role is not None and dependency_role_type_compatible(
                primary_calc, dep_role
            ):
                add_dependency_edge_idempotent(
                    session,
                    parent_calculation_id=primary_calc.id,
                    child_calculation_id=child_calc.id,
                    dependency_role=dep_role,
                    context=(
                        f"auto-dependency for calculation '{additional_in.key}' "
                        f"(role='{dep_role.value}')"
                    ),
                )

            # Inverted-edge case: path_search TS-guess is the parent of
            # the primary opt (optimized_from), not the other way around.
            inverted_role = _INVERTED_DEPENDENCY_ROLE_FOR_TYPE.get(
                additional_in.type
            )
            # Guard cannot fire today: the child is always ``path_search``,
            # which ``optimized_from`` always accepts. Kept as defence in depth.
            if inverted_role is not None and dependency_role_type_compatible(
                child_calc, inverted_role
            ):
                add_dependency_edge_idempotent(
                    session,
                    parent_calculation_id=child_calc.id,
                    child_calculation_id=primary_calc.id,
                    dependency_role=inverted_role,
                    context=(
                        f"auto-dependency for calculation '{additional_in.key}' "
                        f"(role='{inverted_role.value}', inverted)"
                    ),
                )

            additional_calcs.append(child_calc)

        session.flush()

        # Geometry-identity validation. Best-effort: opt calcs
        # only, skips when output geometry / SMILES is unavailable, and
        # never aborts the upload. A failed/warned result is recorded as
        # evidence; it does NOT gate persistence of the calculation.
        run_and_persist_geometry_validation(
            session,
            primary_calc,
            species_smiles=structure_smiles(request.species_entry),
        )
        for child_calc in additional_calcs:
            run_and_persist_geometry_validation(
                session,
                child_calc,
                species_smiles=structure_smiles(request.species_entry),
            )

        conformer_outcomes.append(
            ConformerUploadOutcomeInBundle(
                conformer_in_bundle=conf_in,
                observation=observation,
                group_id=conformer_group.id,
                primary_calculation=primary_calc,
                additional_calculations=additional_calcs,
            )
        )

    # Build the local-key → row maps for cross-references. Conformer keys
    # are required and unique across the bundle
    # (``validate_unique_conformer_keys``), so this is a total namespace:
    # every conformer a depositor can name is in it, and nothing else is.
    conformer_keys_to_observation_id: dict[str, int] = {
        outcome.conformer_in_bundle.key: outcome.observation.id
        for outcome in conformer_outcomes
    }
    # The same total namespace, to each conformer's group: a thermo target
    # that names a conformer by key resolves to the group it was assigned to.
    # Read off the observation, not the group captured when it was filed: a later
    # conformer of this bundle can link two basins and merge the younger into the
    # older, and the observation is where the survivor shows.
    conformer_keys_to_group_id: dict[str, int] = {
        outcome.conformer_in_bundle.key: outcome.observation.conformer_group_id
        for outcome in conformer_outcomes
    }
    calc_keys_to_id: dict[str, Calculation] = {}
    for outcome in conformer_outcomes:
        calc_keys_to_id[outcome.conformer_in_bundle.primary_calculation.key] = (
            outcome.primary_calculation
        )
        for additional_in, calc_row in zip(
            outcome.conformer_in_bundle.additional_calculations,
            outcome.additional_calculations,
            strict=True,
        ):
            calc_keys_to_id[additional_in.key] = calc_row

    # Non-blocking gaps surfaced on the upload response: single-point
    # energy reconciliation, absent statmech evidence, and absent
    # provenance on the scientific products this bundle carries.
    upload_warnings: list[UploadWarning] = []
    upload_warnings.extend(collect_wide_basin_warnings(session, filed_structures))

    # An ``scf_stability`` block may name the job that measured it. Every
    # calculation exists now, so a key pointing at one declared later in the
    # payload resolves too.
    link_scf_stability_sources(
        session,
        (
            (calc_in.key, calc_in.scf_stability)
            for outcome in conformer_outcomes
            for calc_in in (
                outcome.conformer_in_bundle.primary_calculation,
                *outcome.conformer_in_bundle.additional_calculations,
            )
        ),
        calc_keys_to_id,
        warnings=upload_warnings,
    )

    # Structure determinations pin this bundle's own calculations by their (bundle-global) local key. Every
    # calculation and its geometries exist, and each is anchored to its conformer's observation, so a basin claim
    # can be checked against the observation it is about.
    for outcome in conformer_outcomes:
        if outcome.conformer_in_bundle.structure_determinations:
            persist_structure_determinations(
                session,
                list(outcome.conformer_in_bundle.structure_determinations),
                owner=DeterminationOwner(
                    species_entry_id=species_entry.id, conformer_observation_id=outcome.observation.id
                ),
                calculations_by_key=calc_keys_to_id,
                created_by=created_by,
            )

    # Step 5: explicit dependency edges. The idempotent helper handles
    # both same-transaction and already-persisted duplicates, and rejects
    # role mismatches with a clear 422.
    for outcome in conformer_outcomes:
        for child_in, child_calc in (
            (
                outcome.conformer_in_bundle.primary_calculation,
                outcome.primary_calculation,
            ),
            *zip(
                outcome.conformer_in_bundle.additional_calculations,
                outcome.additional_calculations,
                strict=True,
            ),
        ):
            for dep in child_in.depends_on:
                parent_calc = resolve_calculation_key(
                    dep.parent_calculation_key,
                    calc_keys_to_id,
                    field=(
                        f"calculations[{child_in.key!r}].depends_on."
                        f"parent_calculation_key"
                    ),
                )
                context = (
                    f"calculation '{child_in.key}'.depends_on "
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

    session.flush()

    # Step 6: artifacts. Cross-batch compensation tracks all stored
    # shas across all calcs in the bundle so a post-step-6 failure can
    # delete them.
    bundle_stored_shas: list[str] = []

    # Provenance-presence warnings, the same ones /uploads/thermo and
    # /uploads/statmech return. A depositor using the bundle route — which
    # is the route workflow-tool adapters use — must get the same refusal and
    # annotation, so the record is not silently less complete than the
    # identical field-by-field deposit.
    #
    # This bundle is one species, so ``thermo.``/``statmech.`` already
    # names its subject unambiguously and matches the real payload path.
    # The reaction bundle, which carries many species, prefixes with the
    # species key instead.
    #
    # ``collect_provenance_warnings`` documents that callers pass the
    # *effective* value rather than the raw field, which is now the
    # bundle-level fallback where the block itself is silent — warning
    # about provenance that was in fact recorded is the same lie in the
    # other direction.
    if request.thermo is not None:
        upload_warnings.extend(
            collect_provenance_warnings(
                scientific_origin=request.thermo.scientific_origin,
                software_release=request.thermo.software_release,
                workflow_tool_release=(
                    request.thermo.workflow_tool_release
                    or request.workflow_tool_release
                ),
                literature=request.thermo.literature,
                field_prefix="thermo.",
            )
        )
    if request.statmech is not None:
        upload_warnings.extend(
            collect_provenance_warnings(
                scientific_origin=request.statmech.scientific_origin,
                software_release=request.statmech.software_release,
                workflow_tool_release=(
                    request.statmech.workflow_tool_release
                    or request.workflow_tool_release
                ),
                literature=request.statmech.literature,
                freq_scale_factor=request.statmech.freq_scale_factor,
                field_prefix="statmech.",
            )
        )
    if request.transport is not None:
        upload_warnings.extend(
            collect_provenance_warnings(
                scientific_origin=request.transport.scientific_origin,
                software_release=request.transport.software_release,
                workflow_tool_release=(
                    request.transport.workflow_tool_release
                    or request.workflow_tool_release
                ),
                literature=request.transport.literature,
                field_prefix="transport.",
            )
        )
    try:
        for outcome in conformer_outcomes:
            for calc_in, calc_row in (
                (
                    outcome.conformer_in_bundle.primary_calculation,
                    outcome.primary_calculation,
                ),
                *zip(
                    outcome.conformer_in_bundle.additional_calculations,
                    outcome.additional_calculations,
                    strict=True,
                ),
            ):
                if not calc_in.artifacts:
                    continue
                rows = persist_artifact_batch(
                    session,
                    calculation_id=calc_row.id,
                    artifacts=calc_in.artifacts,
                    created_by=created_by,
                )
                bundle_stored_shas.extend(r.sha256 for r in rows if r.sha256)
                # Opportunistic per-artifact extraction, both best-effort —
                # never abort the bundle. Input artifacts yield parameter
                # rows; output logs reconcile the single-point energy
                # against the tool's reported value (fill/mismatch), the
                # same as the standalone artifacts route.
                with attribute_warnings(session, upload_warnings, record=(SubmissionRecordType.calculation, calc_row.id)):
                    for art_in in inputs_first(calc_in.artifacts):
                        try_extract_parameters_from_artifact_upload(
                            session, calc_row, art_in, warnings=upload_warnings
                        )
                        sp_warning = try_reconcile_sp_energy_from_output_upload(
                            session, calc_row, art_in
                        )
                        if sp_warning is not None:
                            upload_warnings.append(sp_warning)
                        # Output logs also state the charge and spin
                        # multiplicity the run actually used; a contradiction
                        # with the declared identity is flagged for review.
                        upload_warnings.extend(
                            try_reconcile_charge_multiplicity_from_output_upload(
                                calc_row, art_in
                            )
                        )
                        # Input geometries for this calc were attached in an
                        # earlier pass, so the Hessian can bind to them here.
                        hessian_warning = try_extract_hessian_from_artifact_upload(
                            session,
                            calc_row,
                            art_in,
                            field=f"calculations[{calc_in.key!r}].artifacts",
                            written_by=created_by,
                        )
                        if hessian_warning is not None:
                            upload_warnings.append(hessian_warning)
                        # Fill-when-absent-or-degenerate: an opt calc's own
                        # input deck / log yields its true starting geometry
                        # when none is on file yet, or the one on file only
                        # duplicates the output.
                        try_extract_input_geometry_from_artifact_upload(
                            session, calc_row, art_in
                        )
                    # Output logs also carry the program's version banner; a
                    # version the declared release lacked re-points the
                    # calculation. Once per calculation, so every log
                    # is compared with the declared release.
                    software_warning = try_reconcile_software_from_output_uploads(
                        session, calc_row, calc_in.artifacts
                    )
                    if software_warning is not None:
                        upload_warnings.append(software_warning)
                    # One warning per calculation for what its output logs left unread.
                    coverage_warning = try_output_log_coverage_warning(
                        session, calc_row, calc_in.artifacts, field=f"calculations[{calc_in.key!r}].artifacts"
                    )
                    if coverage_warning is not None:
                        upload_warnings.append(coverage_warning)

        # An assembled composite's inputs are written, and its total checked,
        # now that every calculation exists, every ``depends_on`` edge is wired
        # and every artifact has had the chance to fill a single-point energy
        # the payload left out. Before the review policy, which
        # can freeze them.
        upload_warnings.extend(
            finalize_composite_inputs(
                session,
                [calc.id for calc in calc_keys_to_id.values()],
                calculations_by_key=calc_keys_to_id,
            )
        )

        thermo_row, thermo_aec_ids = _persist_thermo_block(
            session,
            request,
            species_entry_id=species_entry.id,
            calc_keys_to_id=calc_keys_to_id,
            conformer_keys_to_observation_id=conformer_keys_to_observation_id,
            conformer_keys_to_group_id=conformer_keys_to_group_id,
            default_workflow_tool_release=request.workflow_tool_release,
            created_by=created_by,
            warnings=upload_warnings,
        )

        statmech_row = _persist_statmech_block(
            session,
            request.statmech,
            species_entry_id=species_entry.id,
            calc_keys_to_id=calc_keys_to_id,
            default_workflow_tool_release=request.workflow_tool_release,
            created_by=created_by,
            warnings=upload_warnings,
            subject_xyz_texts=[c.geometry.xyz_text for c in request.conformers],
            subject_smiles=structure_smiles(request.species_entry),
        )

        transport_row = (
            persist_bundle_transport(
                session,
                request.transport,
                species_entry_id=species_entry.id,
                calculations_by_key=calc_keys_to_id,
                default_workflow_tool_release=request.workflow_tool_release,
                created_by=created_by,
                warnings_out=upload_warnings,
                field_prefix="transport",
            )
            if request.transport is not None
            else None
        )

        # Link a bundle-created COMPUTED thermo to the statmech it was
        # derived from (same species entry). Without this, the read layer
        # falls back to min(statmech_id) when a species entry has multiple
        # statmech rows. Only computed thermo is linked; experimental,
        # literature, or group-additivity thermo keeps statmech_id NULL.
        if (
            thermo_row is not None
            and statmech_row is not None
            and thermo_row.statmech_id is None
            and thermo_row.scientific_origin == ScientificOriginKind.computed
        ):
            thermo_row.statmech_id = statmech_row.id
            session.flush()

        top_level_aec_ids = _persist_top_level_applied_corrections(
            session,
            request,
            species_entry_id=species_entry.id,
            calc_keys_to_id=calc_keys_to_id,
            conformer_keys_to_observation_id=conformer_keys_to_observation_id,
            created_by=created_by,
            warnings=upload_warnings,
        )

        # One-atom species: is the electronic partition function and the
        # spin-orbit energy actually there?
        upload_warnings.extend(
            collect_bundle_atomic_warnings(
                species_entry=request.species_entry,
                xyz_texts=[c.geometry.xyz_text for c in request.conformers],
                statmech=request.statmech,
                thermo=request.thermo,
                corrections=[
                    *request.applied_energy_corrections,
                    *(
                        request.thermo.applied_energy_corrections
                        if request.thermo is not None
                        else []
                    ),
                ],
                statmech_field="statmech",
                energy_field="applied_energy_corrections",
            )
        )

        session.flush()
    except Exception:
        # SQL rollback is the route's job; clean up cross-batch S3
        # leakage here so a failure mid-bundle does not leave orphan
        # bytes behind.
        _compensate_stored_objects(bundle_stored_shas)
        raise

    review_targets: list[RecordRef] = [
        RecordRef(SubmissionRecordType.species_entry, species_entry.id),
    ]
    for outcome in conformer_outcomes:
        review_targets.append(
            RecordRef(SubmissionRecordType.conformer_group, outcome.group_id)
        )
        review_targets.append(
            RecordRef(
                SubmissionRecordType.conformer_observation,
                outcome.observation.id,
            )
        )
        review_targets.append(
            RecordRef(
                SubmissionRecordType.calculation,
                outcome.primary_calculation.id,
            )
        )
        review_targets.extend(
            RecordRef(SubmissionRecordType.calculation, c.id)
            for c in outcome.additional_calculations
        )
    if thermo_row is not None:
        review_targets.append(
            RecordRef(SubmissionRecordType.thermo, thermo_row.id)
        )
    if statmech_row is not None:
        review_targets.append(
            RecordRef(SubmissionRecordType.statmech, statmech_row.id)
        )
    if transport_row is not None:
        review_targets.append(
            RecordRef(SubmissionRecordType.transport, transport_row.id)
        )
    review_targets.extend(
        RecordRef(SubmissionRecordType.applied_energy_correction, aec_id)
        for aec_id in (*thermo_aec_ids, *top_level_aec_ids)
    )
    note_calculation_keys(session, {key: calc.id for key, calc in calc_keys_to_id.items()})
    for outcome in conformer_outcomes:
        note_anchor(
            session,
            f"conformers[{outcome.conformer_in_bundle.key!r}]",
            SubmissionRecordType.conformer_observation,
            outcome.observation.id,
            scope="",
        )
    if thermo_row is not None:
        note_anchor(session, "thermo", SubmissionRecordType.thermo, thermo_row.id, scope="")
    if statmech_row is not None:
        note_anchor(session, "statmech", SubmissionRecordType.statmech, statmech_row.id, scope="")
    if transport_row is not None:
        note_anchor(session, "transport", SubmissionRecordType.transport, transport_row.id, scope="")
    note_preferred_scope_anchor(session, "applied_energy_corrections", "")
    apply_review_policy(
        session,
        targets=current_conformer_group_targets(session, review_targets),
        policy=review_policy,
        created_by=created_by,
    )

    # Evaluated last, once every calculation *and* every inline artifact
    # in the bundle (step 6, above) is flushed — an opt and its sibling
    # sp, or an opt and its own artifact, can arrive as two calcs in the
    # same bundle and both must already be visible here.
    bundle_calc_ids: list[int] = []
    for outcome in conformer_outcomes:
        bundle_calc_ids.append(outcome.primary_calculation.id)
        bundle_calc_ids.extend(c.id for c in outcome.additional_calculations)
    upload_warnings.extend(
        collect_converged_opt_energy_warnings(session, bundle_calc_ids)
    )
    upload_warnings.extend(
        collect_named_composite_deposit_warnings(session, bundle_calc_ids)
    )
    upload_warnings.extend(collect_scan_coordinate_warnings(session, bundle_calc_ids))
    upload_warnings.extend(collect_wavefunction_reliability_warnings(session, bundle_calc_ids))

    return ComputedSpeciesUploadOutcome(
        species_entry_id=species_entry.id,
        conformers=conformer_outcomes,
        thermo=thermo_row,
        statmech=statmech_row,
        transport=transport_row,
        warnings=upload_warnings,
    )


def _persist_thermo_block(
    session: Session,
    request: ComputedSpeciesUploadRequest,
    *,
    species_entry_id: int,
    calc_keys_to_id: dict[str, Calculation],
    conformer_keys_to_observation_id: dict[str, int],
    conformer_keys_to_group_id: dict[str, int] | None = None,
    default_workflow_tool_release: WorkflowToolReleaseRef | None = None,
    created_by: int | None,
    warnings: list[UploadWarning] | None = None,
) -> tuple[Thermo | None, list[int]]:
    """Persist optional thermo + nested AECs.

    Returns ``(thermo_row | None, applied_correction_ids)`` so the caller
    can record review state for both the thermo row and each AEC row.

    ``default_workflow_tool_release`` is the bundle-level fallback used
    when the thermo block names no workflow tool of its own.

    ``warnings``, when supplied, is where each nested applied
    correction's *newly created* scheme's non-blocking provenance
    warnings (missing citation, missing software, ambiguous uncited
    sibling — see ``collect_energy_correction_scheme_provenance_warnings``)
    land, the same accumulator every other bundle-level warning source
    already appends to.
    """
    if request.thermo is None:
        return None, []

    thermo_in = request.thermo
    assert_enthalpy_reference(thermo_in)
    # Before any row is written: a self-contradicting target or protocol.
    assert_thermo_declaration(thermo_in)

    # Resolve source_calculations by local key with role/type checks.
    resolved_sources: list[ThermoSourceCalculationCreate] = []
    role_links: list[RoleLink] = []
    for index, sc in enumerate(thermo_in.source_calculations):
        calc_row = resolve_calculation_key(
            sc.calculation_key,
            calc_keys_to_id,
            field=f"thermo.source_calculations[{index}].calculation_key",
        )
        assert_calculation_owned_by(
            calc_row,
            code=W_THERMO_SOURCE_CALCULATION_OWNER_MISMATCH,
            target="thermo",
            context=(
                f"thermo.source_calculations calculation_key="
                f"'{sc.calculation_key}'"
            ),
            species_entry_id=species_entry_id,
        )
        assert_thermo_role_matches_calculation_type(
            calc_row,
            role=sc.role,
            context=(
                f"thermo.source_calculations calculation_key="
                f"'{sc.calculation_key}'"
            ),
        )
        resolved_sources.append(
            ThermoSourceCalculationCreate(
                calculation_id=calc_row.id,
                role=sc.role,
            )
        )
        role_links.append(RoleLink(sc.role.value, calc_row))

    declared_energy_lot = (
        resolve_level_of_theory_ref(session, thermo_in.energy_level_of_theory)
        if thermo_in.energy_level_of_theory is not None
        else None
    )
    # R2'/R3'/Coverage/R4' (app.services.calculation_levels), entirely
    # before ``persist_thermo`` creates the row below.
    assert_role_consistency(
        role_links,
        declared_energy_lot,
        duplicate_code=W_THERMO_ROLE_DUPLICATE,
        geometry_mismatch_code=W_THERMO_SP_GEOMETRY_MISMATCH,
        requires_sp_code=W_THERMO_ENERGY_LEVEL_REQUIRES_SP,
        contradiction_code=W_THERMO_ENERGY_LEVEL_CONTRADICTION,
        ambiguous_code=W_THERMO_ENERGY_LEVEL_AMBIGUOUS,
        sp_and_composite_code=W_THERMO_ENERGY_SP_AND_COMPOSITE_LINKED,
        subject="thermo",
        warnings=warnings,
    )

    # The target's conformer and the protocol's supporting calculations are
    # named by this bundle's local keys; resolve them to rows of this species
    # entry before the thermo row exists.
    declarations = resolve_thermo_declarations(
        session,
        thermo_in,
        species_entry_id=species_entry_id,
        conformer_group_ids_by_key=conformer_keys_to_group_id,
        calculations_by_key=calc_keys_to_id,
        field_prefix="thermo.",
    )

    synthetic = _build_synthetic_thermo_upload_request(
        thermo_in,
        species_entry_payload=request.species_entry,
        thermodynamic_target=_standalone_thermo_target(session, declarations),
        default_workflow_tool_release=default_workflow_tool_release,
    )
    thermo_create = resolve_thermo_upload(
        session,
        synthetic,
        species_entry_id=species_entry_id,
        warnings_out=warnings,
        literature_field_prefix="thermo.literature.",
    )
    thermo_create = thermo_create.model_copy(
        update={
            "source_calculations": resolved_sources,
            "thermodynamic_target_kind": declarations.thermodynamic_target_kind,
            "thermodynamic_target_declared_by": declarations.thermodynamic_target_declared_by,
            "target_conformer_group_id": declarations.target_conformer_group_id,
            "protocol_declaration": declarations.protocol_declaration,
            # Stored as declared, after ``assert_role_consistency`` above.
            "energy_level_of_theory_id": (
                declared_energy_lot.id if declared_energy_lot is not None else None
            ),
        }
    )
    thermo_row = persist_thermo(session, thermo_create, created_by=created_by)

    # Step 8: applied energy corrections — resolve each
    # source_calculation_key by the bundle's global namespace, validate
    # owner-consistency, and persist.
    applied_correction_ids: list[int] = []
    for i, ac in enumerate(thermo_in.applied_energy_corrections):
        source_calc_id: int | None = None
        if ac.source_calculation_key is not None:
            calc_row = resolve_applied_correction_source_key(
                ac.source_calculation_key,
                calc_keys_to_id,
                field=(
                    f"thermo.applied_energy_corrections[{i}]."
                    f"source_calculation_key"
                ),
                declares=_BUNDLE_CALCULATION_KEY_REMEDY,
            )
            assert_calculation_owned_by(
                calc_row,
                code=W_APPLIED_CORRECTION_SOURCE_CALCULATION_OWNER_MISMATCH,
                target="applied energy correction",
                context=(
                    f"thermo.applied_energy_corrections[{i}]."
                    f"source_calculation_key='{ac.source_calculation_key}'"
                ),
                species_entry_id=species_entry_id,
            )
            source_calc_id = calc_row.id

        source_conf_id = resolve_applied_correction_source_key(
            ac.source_conformer_key,
            conformer_keys_to_observation_id,
            field=(
                f"thermo.applied_energy_corrections[{i}]."
                f"source_conformer_key"
            ),
            declares=_BUNDLE_CONFORMER_KEY_REMEDY,
        )

        assert_bac_total_has_required_components(
            session,
            ac,
            field=f"thermo.applied_energy_corrections[{i}]",
            target_species_entry_id=species_entry_id,
        )
        applied = create_applied_energy_correction(
            session,
            ac,
            target_species_entry_id=species_entry_id,
            source_conformer_observation_id=source_conf_id,
            source_calculation_id=source_calc_id,
            created_by=created_by,
            field=f"thermo.applied_energy_corrections[{i}]",
            warnings_out=warnings,
        )
        applied_correction_ids.append(applied.id)

    return thermo_row, applied_correction_ids


def _persist_top_level_applied_corrections(
    session: Session,
    request: ComputedSpeciesUploadRequest,
    *,
    species_entry_id: int,
    calc_keys_to_id: dict[str, Calculation],
    conformer_keys_to_observation_id: dict[str, int],
    created_by: int | None,
    warnings: list[UploadWarning] | None = None,
) -> list[int]:
    """Persist bundle-level applied energy corrections (AEC/BAC).

    Top-level applied corrections target the bundle's species entry.
    Each ``source_calculation_key`` is resolved against the bundle's
    global calc-key namespace and verified to belong to the same
    species entry; each ``source_conformer_key`` is resolved against the
    bundle's conformer keys. The row + optional component breakdown are
    written via the shared ``create_applied_energy_correction`` service.

    Returns the list of created AEC ids so the caller can record review
    state for each one. ``warnings`` mirrors ``_persist_thermo_block``'s
    parameter of the same name.
    """
    if not request.applied_energy_corrections:
        return []

    applied_correction_ids: list[int] = []
    for i, ac in enumerate(request.applied_energy_corrections):
        source_calc_id: int | None = None
        if ac.source_calculation_key is not None:
            calc_row = resolve_applied_correction_source_key(
                ac.source_calculation_key,
                calc_keys_to_id,
                field=(
                    f"applied_energy_corrections[{i}]."
                    f"source_calculation_key"
                ),
                declares=_BUNDLE_CALCULATION_KEY_REMEDY,
            )
            assert_calculation_owned_by(
                calc_row,
                code=W_APPLIED_CORRECTION_SOURCE_CALCULATION_OWNER_MISMATCH,
                target="applied energy correction",
                context=(
                    f"applied_energy_corrections[{i}]."
                    f"source_calculation_key='{ac.source_calculation_key}'"
                ),
                species_entry_id=species_entry_id,
            )
            source_calc_id = calc_row.id

        source_conf_id = resolve_applied_correction_source_key(
            ac.source_conformer_key,
            conformer_keys_to_observation_id,
            field=f"applied_energy_corrections[{i}].source_conformer_key",
            declares=_BUNDLE_CONFORMER_KEY_REMEDY,
        )

        assert_bac_total_has_required_components(
            session,
            ac,
            field=f"applied_energy_corrections[{i}]",
            target_species_entry_id=species_entry_id,
        )
        applied = create_applied_energy_correction(
            session,
            ac,
            target_species_entry_id=species_entry_id,
            source_conformer_observation_id=source_conf_id,
            source_calculation_id=source_calc_id,
            created_by=created_by,
            field=f"applied_energy_corrections[{i}]",
            warnings_out=warnings,
        )
        applied_correction_ids.append(applied.id)
    return applied_correction_ids


def _persist_statmech_block(
    session: Session,
    statmech: StatmechInBundle | None,
    *,
    species_entry_id: int | None = None,
    transition_state_entry_id: int | None = None,
    calc_keys_to_id: dict[str, Calculation],
    default_workflow_tool_release: WorkflowToolReleaseRef | None = None,
    created_by: int | None,
    warnings: list[UploadWarning] | None = None,
    literature_field_prefix: str = "statmech.literature.",
    subject_xyz_texts: Sequence[str] = (),
    subject_smiles: str | None = None,
    content_warning_field: str = "statmech",
    defer_model_declaration: bool = False,
) -> Statmech | None:
    """Persist an optional statmech block for exactly one species or TS subject.

    Shared seam consumed by both the computed-species bundle workflow and
    the pressure-dependent network workflow. The frequency scale factor is
    resolved through the unified ``resolve_or_create_freq_scale_factor_ref``
    and linked through ``statmech.frequency_scale_factor_id``. Source
    calculations are resolved against the caller's global calc-key namespace
    and written as ``StatmechSourceCalculation`` rows; an applied
    energy-correction row is never produced for FSF here.
    """
    if statmech is None:
        return None
    if (species_entry_id is None) == (transition_state_entry_id is None):
        raise ValueError("statmech persistence requires exactly one species or transition-state subject.")

    s: StatmechInBundle = statmech

    literature = (
        resolve_or_create_literature(
            session,
            s.literature,
            warnings_out=warnings,
            field_prefix=literature_field_prefix,
        )
        if s.literature is not None
        else None
    )
    software_release = (
        resolve_software_release_ref(session, s.software_release)
        if s.software_release is not None
        else None
    )
    # The statmech block's own value wins; the caller's bundle-level
    # default fills in only where the block stays silent.
    statmech_workflow_tool_ref = (
        s.workflow_tool_release or default_workflow_tool_release
    )
    workflow_tool_release = (
        resolve_workflow_tool_release_ref(session, statmech_workflow_tool_ref)
        if statmech_workflow_tool_ref is not None
        else None
    )

    fsf_id: int | None = None
    if s.freq_scale_factor is not None:
        fsf = resolve_or_create_freq_scale_factor_ref(
            session,
            s.freq_scale_factor,
            created_by=created_by,
            warnings_out=warnings,
        )
        fsf_id = fsf.id

    declared_energy_lot = (
        resolve_level_of_theory_ref(session, s.energy_level_of_theory)
        if s.energy_level_of_theory is not None
        else None
    )

    # Resolve every source-calculation link -- role/type compatibility and
    # R2'/R3'/Coverage/R4' (app.services.calculation_levels) -- entirely
    # BEFORE the ``Statmech`` row exists, the same discipline
    # ``resolve_or_create_statmech`` follows and for the same reason: a
    # check that raises after the row is created leaves a flushed row a
    # test (or, mid-transaction, anything else in the same request) can
    # see before the eventual rollback discards it.
    resolved_sources: list[tuple[object, int]] = []
    role_links: list[RoleLink] = []
    for index, sc in enumerate(s.source_calculations):
        calc_row = resolve_calculation_key(
            sc.calculation_key,
            calc_keys_to_id,
            field=f"statmech.source_calculations[{index}].calculation_key",
        )
        assert_calculation_owned_by(
            calc_row,
            code=W_STATMECH_SOURCE_CALCULATION_OWNER_MISMATCH,
            target="statmech",
            context=(
                f"statmech.source_calculations calculation_key="
                f"'{sc.calculation_key}'"
            ),
            species_entry_id=species_entry_id,
            transition_state_entry_id=transition_state_entry_id,
        )
        # A declared role must match the type of the job it names. Shared
        # with the conformer and standalone paths through the statmech
        # resolution service so all three refuse alike.
        assert_statmech_role_compatible(
            calc_row,
            role=sc.role,
            context=(
                f"statmech.source_calculations.calculation_key="
                f"'{sc.calculation_key}'"
            ),
        )
        resolved_sources.append((sc.role, calc_row.id))
        role_links.append(RoleLink(sc.role.value, calc_row))

    assert_role_consistency(
        role_links,
        declared_energy_lot,
        duplicate_code=W_STATMECH_ROLE_DUPLICATE,
        geometry_mismatch_code=W_STATMECH_SP_GEOMETRY_MISMATCH,
        requires_sp_code=W_STATMECH_ENERGY_LEVEL_REQUIRES_SP,
        contradiction_code=W_STATMECH_ENERGY_LEVEL_CONTRADICTION,
        ambiguous_code=W_STATMECH_ENERGY_LEVEL_AMBIGUOUS,
        sp_and_composite_code=W_STATMECH_ENERGY_SP_AND_COMPOSITE_LINKED,
        subject="statmech",
        warnings=warnings,
    )

    statmech = Statmech(
        species_entry_id=species_entry_id,
        transition_state_entry_id=transition_state_entry_id,
        scientific_origin=s.scientific_origin,
        # Stored as declared, after ``assert_role_consistency`` above.
        energy_level_of_theory_id=(
            declared_energy_lot.id if declared_energy_lot is not None else None
        ),
        literature_id=literature.id if literature is not None else None,
        software_release_id=(
            software_release.id if software_release is not None else None
        ),
        workflow_tool_release_id=(
            workflow_tool_release.id if workflow_tool_release is not None else None
        ),
        external_symmetry=s.external_symmetry,
        optical_isomers=s.optical_isomers,
        point_group=s.point_group,
        is_linear=s.is_linear,
        rigid_rotor_kind=s.rigid_rotor_kind,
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

    for level in s.electronic_levels:
        session.add(
            StatmechElectronicLevel(
                statmech_id=statmech.id,
                level_index=level.level_index,
                energy_cm1=level.energy_cm1,
                degeneracy=level.degeneracy,
            )
        )

    if warnings is not None:
        warnings.extend(
            collect_statmech_content_warnings(
                scientific_origin=s.scientific_origin,
                source_calculation_roles={item.role.value for item in s.source_calculations},
                is_polyatomic=(
                    # A transition state is never a single atom.
                    transition_state_entry_id is not None
                    or statmech_subject_is_polyatomic(
                        s, xyz_texts=subject_xyz_texts, smiles=subject_smiles
                    )
                ),
                field=content_warning_field,
            )
        )

    # Every source-calculation link was already resolved, role/type- and
    # role-consistency-checked above, before this row existed.
    for role, calc_id in resolved_sources:
        session.add(
            StatmechSourceCalculation(
                statmech_id=statmech.id,
                calculation_id=calc_id,
                role=role,
            )
        )

    for torsion_index, torsion_in in enumerate(s.torsions):
        scan_calc_id: int | None = None
        if torsion_in.source_scan_calculation_key is not None:
            scan_calc_row = resolve_calculation_key(
                torsion_in.source_scan_calculation_key,
                calc_keys_to_id,
                field=(
                    f"statmech.torsions[{torsion_index}]."
                    f"source_scan_calculation_key"
                ),
            )
            assert_calculation_owned_by(
                scan_calc_row,
                code=W_STATMECH_TORSION_SCAN_CALCULATION_OWNER_MISMATCH,
                target="statmech torsion",
                context=(
                    f"statmech.torsions source_scan_calculation_key="
                    f"'{torsion_in.source_scan_calculation_key}'"
                ),
                species_entry_id=species_entry_id,
                transition_state_entry_id=transition_state_entry_id,
            )
            scan_calc_id = scan_calc_row.id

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

    if not defer_model_declaration:
        persist_statmech_model_declaration(
            session,
            statmech,
            s.model_declaration,
            calculations_by_key=calc_keys_to_id,
            created_by=created_by,
            warnings_out=warnings,
        )

    if warnings is not None:
        warnings.extend(
            collect_frequency_scale_factor_software_mismatch_warnings(
                session, [statmech.id]
            )
        )

    return statmech
