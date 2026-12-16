from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy.orm import Session
from tckdb_schemas.bundle_source_rules import is_constrained_primary

from app.chemistry.geometry import parse_xyz
from app.db.models.common import CalculationType, SubmissionRecordType
from app.db.models.species import ConformerObservation
from app.schemas.fragments.geometry import GeometryPayload
from app.schemas.upload_warning import UploadWarning
from app.schemas.workflows.conformer_upload import ConformerUploadRequest
from app.services.calculation_resolution import (
    attach_calculation_input_geometries,
    attach_calculation_output_geometries,
    collect_converged_opt_energy_warnings,
    persist_additional_calculations,
    resolve_and_persist_calculation_with_results,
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
from app.services.deposit_warnings import note_anchor
from app.services.energy_correction_resolution import (
    assert_bac_total_has_required_components,
    create_applied_energy_correction,
    resolve_applied_correction_source_key,
)
from app.services.geometry_resolution import resolve_geometry_payload
from app.services.record_review import (
    RecordRef,
    ReviewPolicy,
    apply_review_policy,
)
from app.services.scan_coordinate_conformance import collect_scan_coordinate_warnings
from app.services.species_resolution import resolve_species_entry
from app.services.statmech_resolution import (
    collect_frequency_scale_factor_software_mismatch_warnings,
    resolve_or_create_statmech,
)
from app.services.structure_determination_resolution import DeterminationOwner, persist_structure_determinations
from app.services.transport_resolution import resolve_and_create_transport
from app.services.wavefunction_reliability_warnings import collect_wavefunction_reliability_warnings


@dataclass(frozen=True)
class ConformerUploadCalculationRef:
    """Internal handle to a calculation created by the conformer workflow.

    The route maps each ref onto the API's ``CalculationUploadRef``
    Pydantic model. ``request_index`` is left ``None`` for the primary
    calculation and populated with the original
    ``additional_calculations[]`` index for additional refs.
    """

    calculation_id: int
    type: CalculationType
    role: Literal["primary", "additional"]
    request_index: int | None = None


@dataclass
class ConformerUploadOutcome:
    """Structured return value of :func:`persist_conformer_upload`.

    Carries the freshly-created ``ConformerObservation`` plus structured
    refs to every ``Calculation`` row produced by the workflow so that
    callers (route handler, async worker) can return calc IDs to clients
    for second-phase artifact upload.
    """

    observation: ConformerObservation
    primary_calculation: ConformerUploadCalculationRef
    additional_calculations: list[ConformerUploadCalculationRef] = field(
        default_factory=list
    )
    #: Non-blocking warnings raised while persisting this conformer's
    #: calculations -- currently only the converged-opt-energy guard;
    #: see :func:`collect_converged_opt_energy_warnings`.
    warnings: list[UploadWarning] = field(default_factory=list)


def persist_conformer_upload(
    session: Session,
    request: ConformerUploadRequest,
    *,
    created_by: int | None = None,
    review_policy: ReviewPolicy | None = ReviewPolicy(),
) -> ConformerUploadOutcome:
    """Persist a complete conformer upload workflow.

    :param session: Active SQLAlchemy session.
    :param request: Upload-facing conformer payload.
    :param created_by: Optional application user id for newly created rows.
    :returns: :class:`ConformerUploadOutcome` carrying the new observation
        row and structured refs for every calculation created by the
        workflow. The upload always creates a new observation row; only
        the basin-level group may be reused.
    :raises ValueError:
        If species identity or geometry parsing fails during upload resolution.
    :raises CodedValueError:
        If an applied energy correction names a source key this request
        never declared, or a statmech source link declares a role the
        calculation it names cannot play.
    """

    species_entry = resolve_species_entry(
        session, request.species_entry, created_by=created_by,
        geometry=request.geometry,
    )
    geometry = resolve_geometry_payload(session, request.geometry)

    calculation = resolve_and_persist_calculation_with_results(
        session,
        request.calculation,
        species_entry_id=species_entry.id,
        created_by=created_by,
        as_primary=True,
        # an optimisation that states constraints stops at a constrained point, so a frequency it carries is not
        # judged against the species minimum
        minimum_rule_applies=not is_constrained_primary(request.calculation),
    )

    # Producer-explicit output_geometries take precedence. Otherwise the
    # narrowed fallback only fires for opt (the one calc type whose
    # converged output IS the conformer geometry); freq, sp, and all
    # other types now produce zero output_geometry rows unless the
    # producer declares them explicitly.
    attach_calculation_output_geometries(
        session,
        calc=calculation,
        explicit_output_geometries=request.calculation.output_geometries,
        fallback_geometry_id=geometry.id,
        # No row id: the caller sent one primary calculation and the type
        # is enough to name it. Its ``calculation.id`` is an internal
        # handle they cannot act on, and this label is copied verbatim
        # into a 422 body.
        context=f"primary calculation (type='{calculation.type.value}')",
        # A one-atom conformer's sp primary carries the atom as its final
        # geometry, as on the bundle routes.
        is_single_atom_primary=geometry.natoms == 1,
        # A named composite method's own optimisation produced the geometry.
        is_conformer_primary=True,
    )
    # Producer-explicit input_geometries take precedence; otherwise the
    # freq/sp fallback links the conformer geometry. opt skips the
    # fallback (its real input is the pre-opt xyz, not the conformer
    # geometry) and only gets a row when the producer declares one.
    attach_calculation_input_geometries(
        session,
        calc=calculation,
        explicit_input_geometries=request.calculation.input_geometries,
        fallback_geometry_id=geometry.id,
        stated_geometry_id=geometry.id,
        stated_geometry_label="the geometry of the conformer it belongs to",
        # No row id: the caller sent one primary calculation and the type
        # is enough to name it. Its ``calculation.id`` is an internal
        # handle they cannot act on, and this label is copied verbatim
        # into a 422 body.
        context=f"primary calculation (type='{calculation.type.value}')",
    )

    additional_calcs = []
    edge_warnings: list[UploadWarning] = []
    if request.additional_calculations:
        additional_calcs = persist_additional_calculations(
            session,
            primary_calc=calculation,
            additional_uploads=request.additional_calculations,
            geometry_id=geometry.id,
            species_entry_id=species_entry.id,
            created_by=created_by,
            warnings=edge_warnings,
        )

    # Parse XYZ for torsion fingerprinting
    structure = primary_structure(request.calculation, request.geometry.xyz_text)
    parsed = parse_xyz(GeometryPayload(xyz_text=structure.xyz_text))
    smiles = request.species_entry.smiles

    conformer_group, fingerprint, scheme = resolve_conformer_group(
        session,
        species_entry,
        created_by=created_by,
        smiles=smiles,
        xyz_atoms=parsed.atoms,
        defining=structure.defining,
        constrained=structure.constrained,
    )
    observation = ConformerObservation(
        conformer_group_id=conformer_group.id,
        scientific_origin=request.scientific_origin,
        note=request.note,
        created_by=created_by,
        assignment_scheme_id=scheme.id if scheme is not None else None,
        torsion_fingerprint_json=fingerprint.to_dict() if fingerprint is not None else None,
    )
    session.add(observation)
    session.flush()
    settle_conformer_basin(session, observation, fingerprint, smiles=smiles)
    basin_warnings = collect_wide_basin_warnings(session, [(observation, fingerprint, "geometry")])

    # Anchor ALL calculations (primary + additional) to this conformer
    # observation so the structure context is unambiguous.
    calculation.conformer_observation_id = observation.id
    for child_calc in additional_calcs:
        child_calc.conformer_observation_id = observation.id

    # The nested statmech block names its supporting calculations by the
    # local ``key`` this request put on them, so build that namespace from
    # the rows just persisted. The schema layer has already refused any
    # key that was never declared.
    calculations_by_key: dict[str, int] = {}
    for payload_calc, calc_row in [
        (request.calculation, calculation),
        *zip(request.additional_calculations, additional_calcs, strict=True),
    ]:
        if payload_calc.key is not None:
            calculations_by_key[payload_calc.key] = calc_row.id

    provenance_warnings: list[UploadWarning] = []

    statmech_row = None
    if request.statmech is not None:
        statmech_row = resolve_or_create_statmech(
            session,
            request.statmech,
            species_entry_id=species_entry.id,
            uploaded_calculation_id=calculation.id,
            calculations_by_key=calculations_by_key,
            created_by=created_by,
            warnings_out=provenance_warnings,
            own_conformer_group_id=observation.conformer_group_id,
        )

    transport_row = None
    if request.transport is not None:
        transport_row = resolve_and_create_transport(
            session,
            request.transport,
            species_entry_id=species_entry.id,
            created_by=created_by,
            warnings_out=provenance_warnings,
        )

    # The name this request gives the conformer it is depositing, which
    # is a name chosen to be one: ``conformer_key``, the conformer
    # namespace's counterpart to the ``key`` this request already puts on
    # its calculations, and to the required ``key`` every
    # ``ConformerInBundle`` carries.
    #
    # It is not ``label``: a label is a human tag that also feeds
    # conformer-group matching, so renaming it for grouping reasons
    # would silently break a correction reference, and a depositor with no
    # label could not point at their own conformer at all. A reference
    # key answers only to references.
    conformers_by_key: dict[str, int] = (
        {request.conformer_key: observation.id}
        if request.conformer_key is not None
        else {}
    )

    applied_corrections: list = []
    for index, correction_payload in enumerate(request.applied_energy_corrections):
        # Resolve local string keys against the namespaces this request
        # actually declared. Testing a key for `is not None` alone would
        # resolve any string at all to the primary
        # observation/calculation, and a typo would attach the correction to
        # something the depositor never named. The calc-key namespace is
        # the one the statmech block already points at.
        source_conf_id = resolve_applied_correction_source_key(
            correction_payload.source_conformer_key,
            conformers_by_key,
            field=(
                f"applied_energy_corrections[{index}].source_conformer_key"
            ),
            declares=(
                "Put a matching 'conformer_key' on the request. It is "
                "deliberately not 'label' -- a label also drives "
                "conformer-group matching, so a reference to it breaks "
                "when the label is changed for grouping reasons."
            ),
        )
        source_calc_id = resolve_applied_correction_source_key(
            correction_payload.source_calculation_key,
            calculations_by_key,
            field=(
                f"applied_energy_corrections[{index}].source_calculation_key"
            ),
            declares=(
                "Put a matching 'key' on 'calculation' or on one of "
                "'additional_calculations'."
            ),
        )
        assert_bac_total_has_required_components(
            session,
            correction_payload,
            field=f"applied_energy_corrections[{index}]",
            target_species_entry_id=species_entry.id,
        )
        applied_corrections.append(
            create_applied_energy_correction(
                session,
                correction_payload,
                target_species_entry_id=species_entry.id,
                source_conformer_observation_id=source_conf_id,
                source_calculation_id=source_calc_id,
                created_by=created_by,
                field=f"applied_energy_corrections[{index}]",
                warnings_out=provenance_warnings,
            )
        )

    session.flush()

    # Structure determinations pin this request's own calculations by their local key. Every calculation and
    # its geometries exist and are flushed by now, and the observation a basin claim is about was just created.
    if request.structure_determinations:
        persist_structure_determinations(
            session,
            list(request.structure_determinations),
            owner=DeterminationOwner(
                species_entry_id=species_entry.id, conformer_observation_id=observation.id
            ),
            calculations_by_key={
                payload_calc.key: calc_row
                for payload_calc, calc_row in [
                    (request.calculation, calculation),
                    *zip(request.additional_calculations, additional_calcs, strict=True),
                ]
                if payload_calc.key is not None
            },
            created_by=created_by,
        )

    # An assembled composite's inputs are written, and its total checked, now that
    # every calculation it may name exists. Before the review
    # policy: a policy that accepts the composite freezes its inputs.
    composite_input_warnings = finalize_composite_inputs(
        session,
        [calculation.id, *(c.id for c in additional_calcs)],
    )

    review_targets: list[RecordRef] = [
        RecordRef(SubmissionRecordType.species_entry, species_entry.id),
        RecordRef(SubmissionRecordType.conformer_group, conformer_group.id),
        RecordRef(SubmissionRecordType.conformer_observation, observation.id),
        RecordRef(SubmissionRecordType.calculation, calculation.id),
    ]
    review_targets.extend(
        RecordRef(SubmissionRecordType.calculation, c.id) for c in additional_calcs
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
        RecordRef(SubmissionRecordType.applied_energy_correction, aec.id)
        for aec in applied_corrections
    )
    note_anchor(session, "", SubmissionRecordType.conformer_observation, observation.id)
    if statmech_row is not None:
        note_anchor(session, "statmech", SubmissionRecordType.statmech, statmech_row.id)
    note_anchor(session, "calculation", SubmissionRecordType.calculation, calculation.id)
    note_anchor(session, "calculations[0]", SubmissionRecordType.calculation, calculation.id)
    for position, child in enumerate(additional_calcs):
        note_anchor(session, f"additional_calculations[{position}]", SubmissionRecordType.calculation, child.id)
        # ``calculations[i]`` counts the primary first, then the additional ones.
        note_anchor(session, f"calculations[{position + 1}]", SubmissionRecordType.calculation, child.id)
    apply_review_policy(
        session,
        targets=current_conformer_group_targets(session, review_targets),
        policy=review_policy,
        created_by=created_by,
    )

    # Evaluated last, once every calculation this request touched (primary
    # + additional) is flushed, so a single-point calculation deposited
    # later in the same ``additional_calculations`` list already counts.
    energy_warnings = collect_converged_opt_energy_warnings(
        session,
        [calculation.id, *(c.id for c in additional_calcs)],
    )
    energy_warnings.extend(composite_input_warnings)
    energy_warnings.extend(
        collect_named_composite_deposit_warnings(
            session,
            [calculation.id, *(c.id for c in additional_calcs)],
        )
    )
    energy_warnings.extend(
        collect_scan_coordinate_warnings(
            session,
            [calculation.id, *(c.id for c in additional_calcs)],
        )
    )
    energy_warnings.extend(
        collect_wavefunction_reliability_warnings(
            session,
            [calculation.id, *(c.id for c in additional_calcs)],
        )
    )
    if statmech_row is not None:
        energy_warnings.extend(
            collect_frequency_scale_factor_software_mismatch_warnings(
                session, [statmech_row.id]
            )
        )
    energy_warnings.extend(provenance_warnings)
    energy_warnings.extend(edge_warnings)
    energy_warnings.extend(basin_warnings)

    return ConformerUploadOutcome(
        observation=observation,
        primary_calculation=ConformerUploadCalculationRef(
            calculation_id=calculation.id,
            type=calculation.type,
            role="primary",
            request_index=None,
        ),
        additional_calculations=[
            ConformerUploadCalculationRef(
                calculation_id=child.id,
                type=child.type,
                role="additional",
                request_index=i,
            )
            for i, child in enumerate(additional_calcs)
        ],
        warnings=energy_warnings,
    )
