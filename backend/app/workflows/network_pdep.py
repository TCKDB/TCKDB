"""Workflow orchestration for pressure-dependent network uploads.

Pipeline (single transaction):
1. Resolve species (local key → species_entry)
2. Process conformers (geometry + opt calc + conformer group/observation)
3. Process species-level additional calculations (sp, freq — with geometry_key
   lookups that anchor each calculation to the matching conformer observation)
3b. Process species-level transport (if provided)
4. Resolve micro reactions (local key → reaction_entry)
5. Process transition states (TS → TS entry → geometry → calcs)
6. Create network + states + channels + flat membership + reaction links
7. Create solve (with source_calculations using calc key→id map, plus
   fitted per-channel k(T,P) network kinetics referenced by state-key pair)
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from tckdb_schemas.bundle_source_rules import anchored_calculations_by_conformer_key
from tckdb_schemas.network_channel_kind import W_NETWORK_CHANNEL_KIND_MISMATCH, derive_channel_kind
from tckdb_schemas.upload_warning import UploadWarning

from app.api.error_contract import CodedValueError
from app.chemistry.geometry import parse_xyz
from app.db.models.calculation import (
    Calculation,
    CalculationInputGeometry,
    CalculationOutputGeometry,
)
from app.db.models.common import (
    CalculationGeometryRole,
    CalculationType,
    EnergyCorrectionConvention,
    MoleculeKind,
    NetworkChannelKind,
    NetworkSpeciesRole,
    NetworkStateKind,
    PressureUnit,
    SubmissionRecordType,
    TemperatureUnit,
)
from app.db.models.geometry import Geometry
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
    NetworkSolveEnergyTransfer,
    NetworkSolveSourceCalculation,
    NetworkSolveStateEnergy,
    NetworkSolveStateEnergySource,
    NetworkState,
    NetworkStateParticipant,
)
from app.db.models.species import ConformerObservation
from app.db.models.transition_state import (
    TransitionState,
    TransitionStateEntry,
)
from app.schemas.fragments.geometry import GeometryPayload
from app.schemas.workflows.network_pdep_upload import (
    CalculationIn,
    NetworkPDepUploadRequest,
    calculation_in_to_with_results_payload,
)
from app.schemas.workflows.reaction_upload import (
    ReactionParticipantUpload,
    ReactionUploadRequest,
)
from app.services.artifact_persistence import persist_artifact
from app.services.calc_isotopes import assert_isotopes
from app.services.calculation_artifact_reading import read_uploaded_calculation_artifacts
from app.services.calculation_geometry_composition import (
    assert_calculation_geometry_composition,
)
from app.services.calculation_resolution import (
    resolve_and_persist_calculation_with_results,
    resolve_workflow_tool_release_ref,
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
from app.services.deposit_warnings import attribute_warnings, note_anchor, note_calculation_keys
from app.services.geometry_resolution import resolve_geometry_payload
from app.services.literature_resolution import resolve_or_create_literature
from app.services.local_key_resolution import (
    resolve_calculation_key,
    resolve_geometry_key,
    resolve_micro_reaction_key,
    resolve_network_channel_key,
    resolve_network_state_key,
    resolve_species_key,
    resolve_transition_state_key,
)
from app.services.monatomic import natoms_are_all_one
from app.services.network_declaration_resolution import (
    attach_fit,
    persist_network_declarations,
    resolve_determinations,
)
from app.services.network_energy_sources import (
    COMPOSED_CONVENTIONS,
    ParticipantSource,
    StateEnergyToCompare,
    assert_barrier_source_owner,
    assert_network_energy_source_type,
    assert_network_role_source_owner,
    assert_network_source_role_type,
    assert_state_energy_source_owner,
    assert_state_participant_source_owner,
    assert_state_zpe_source_type,
    collect_state_energy_source_warnings,
    collect_zpe_source_absent_warnings,
    compare_state_energy_sums,
    refuse_source_species_outside_state,
)
from app.services.network_fit_error import persist_fit_errors
from app.services.network_solve_links import persist_solve_channel_treatments, persist_solve_transport_links
from app.services.network_surface import StateSurface, SurfaceUndetermined, state_surface
from app.services.provenance_warnings import (
    collect_network_energy_transfer_warnings,
    collect_network_solve_completeness_warnings,
    collect_network_solve_kind_warnings,
)
from app.services.reaction_atom_map import persist_reaction_atom_map
from app.services.reaction_resolution import (
    validate_transition_state_composition,
)
from app.services.record_review import (
    RecordRef,
    ReviewPolicy,
    apply_review_policy,
)
from app.services.software_resolution import resolve_software_release_ref
from app.services.species_resolution import resolve_species_entry
from app.services.transition_state_validation import (
    persist_transition_state_validation_evidence,
)
from app.services.transport_resolution import resolve_and_create_transport
from app.services.wavefunction_reliability_warnings import collect_wavefunction_reliability_warnings
from app.workflows.computed_species import _persist_statmech_block
from app.workflows.reaction import persist_reaction_upload

#: How the atom-map absence warning ends on this path.
#:
#: The generic remedy tells a depositor to supply ``atom_map``. The
#: pressure-dependent network bundle has no such field, so saying that here
#: would send them looking for something that does not exist — a warning that
#: cannot be acted on is the kind nobody reads, and a warning nobody reads
#: leaves the corpus splitting between mapped and unmapped
#: records for no reason. The honest statement is that this path cannot record
#: a map yet and which path can.
#:
#: Adding ``atom_map`` to the PDep bundle is the real fix. It is a wire-contract
#: change — new schema surface in ``tckdb_schemas``, a per-micro-reaction map
#: rather than the single per-bundle one the computed-reaction path takes, and
#: every client mirror — and is deliberately not folded into the change that
#: made the gap visible.
_PDEP_ABSENCE_DEPOSIT_PATH = "pdep_bundle"


def _energy_geometry_ids(session: Session, calculation: Calculation) -> frozenset[int]:
    """The geometries a calculation's energy (or ZPE) is at, as this route records them.

    An ``opt``'s energy is at its final output geometry. An ``sp`` or ``freq`` is at its input
    geometry; on this route a calculation's ``geometry_key`` is recorded as its ``final`` output
    geometry (``_persist_calculation``), so an sp or freq with no input geometry row is at that one.
    Both are the geometry the producer declared for that very calculation: nothing is taken from
    another calculation. ``_energy_geometry_ids`` in ``app.services.transition_state_validation``
    is the input-only counterpart used by the transition-state energy check; keep the two in step.
    """
    final = select(CalculationOutputGeometry.geometry_id).where(
        CalculationOutputGeometry.calculation_id == calculation.id,
        CalculationOutputGeometry.role == CalculationGeometryRole.final,
    )
    if calculation.type != CalculationType.opt:
        inputs = session.scalars(
            select(CalculationInputGeometry.geometry_id).where(
                CalculationInputGeometry.calculation_id == calculation.id
            )
        ).all()
        if inputs:
            return frozenset(inputs)
    return frozenset(session.scalars(final).all())


def _geometry_facts(session: Session, calculation: Calculation) -> tuple[frozenset[int], bool]:
    """The geometries a calculation's energy is at, and whether that geometry is a single atom."""
    geometry_ids = _energy_geometry_ids(session, calculation)
    natoms = session.scalars(select(Geometry.natoms).where(Geometry.id.in_(geometry_ids))).all() if geometry_ids else []
    return geometry_ids, natoms_are_all_one(natoms)


def _participant_source(
    session: Session,
    *,
    species_key: str,
    stoichiometry: int,
    calculation: Calculation | None,
    zpe_calculation: Calculation | None,
    looks_up_geometry: bool,
) -> ParticipantSource:
    """A participant with the geometry facts the ``electronic_plus_zpe`` sum pairs its ZPE by."""
    if calculation is None or not looks_up_geometry:
        return ParticipantSource(species_key, stoichiometry, calculation, zpe_calculation)
    electronic_geometry, is_atom = _geometry_facts(session, calculation)
    zpe_geometry = _energy_geometry_ids(session, zpe_calculation) if zpe_calculation is not None else None
    return ParticipantSource(
        species_key,
        stoichiometry,
        calculation,
        zpe_calculation,
        electronic_geometry_ids=electronic_geometry,
        zpe_geometry_ids=zpe_geometry,
        is_atom=is_atom,
    )


def _calculation_row(session: Session, calculation_id: int) -> Calculation:
    calculation = session.get(Calculation, calculation_id)
    assert calculation is not None  # just resolved from this upload's own map
    return calculation


def _resolve_energy_source(
    session: Session,
    key: str | None,
    calculation_key_to_id: dict[str, int],
    *,
    field: str,
    correction_convention: EnergyCorrectionConvention,
    assert_owner: Callable[[Calculation], None],
) -> int | None:
    """Resolve a state or barrier energy's source; check its type and owner.

    The type and the owning subject are read off the persisted
    row, never off the payload, so this holds for a request built without wire
    validation as well. ``assert_owner`` is the subject check for the energy
    being stated, run after the type check.
    """
    if not key:
        return None
    calculation_id = resolve_calculation_key(key, calculation_key_to_id, field=field)
    calculation = _calculation_row(session, calculation_id)
    assert_network_energy_source_type(
        calculation,
        correction_convention,
        field=field,
    )
    assert_owner(calculation)
    return calculation_id


def _state_owner_check(
    state_species_entry_ids: set[int], *, state_key: str, field: str
) -> Callable[[Calculation], None]:
    """The subject check for one state's energy source."""

    def check(calculation: Calculation) -> None:
        assert_state_energy_source_owner(
            calculation, state_species_entry_ids, state_key=state_key, field=field
        )

    return check


def _barrier_owner_check(
    transition_state_entry_id: int, *, transition_state_key: str, field: str
) -> Callable[[Calculation], None]:
    """The subject check for one channel barrier's energy source."""

    def check(calculation: Calculation) -> None:
        assert_barrier_source_owner(
            calculation,
            transition_state_entry_id,
            transition_state_key=transition_state_key,
            field=field,
        )

    return check


#: Two states of one network resolve to the same participants.
W_NETWORK_STATE_DUPLICATE_COMPOSITION = "network_state_duplicate_composition"


#: One state names the same species entry twice (two species keys that resolve to one entry).
W_NETWORK_STATE_DUPLICATE_PARTICIPANT = "network_state_duplicate_participant"

#: The states of one network do not all have the same summed composition and charge.
W_NETWORK_STATE_SURFACE_MISMATCH = "network_state_surface_mismatch"

#: A state holds a pseudo species or no atoms, so it has no surface key.
W_NETWORK_STATE_SURFACE_UNDETERMINED = "network_state_surface_undetermined"

#: A state of kind ``well`` is not exactly one species with coefficient 1.
W_NETWORK_WELL_NOT_SINGLE_SPECIES = "network_well_not_single_species"


def _composition_hash(participants: list[tuple[int, int]]) -> str:
    """Compute a canonical SHA-256 hash for a network state composition."""
    canonical = sorted(participants)
    encoded = json.dumps(canonical, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def refuse_duplicate_state_compositions(
    states: list[Any], species_key_to_entry: dict[str, Any]
) -> None:
    """Refuse a network whose states do not all have a distinct composition.

    A state is the multiset of its participants' species *entries*, and
    ``uq_network_state_network_id`` keeps one state per (network, composition). Two states that
    resolve to the same entries (two species keys that name one entry, or one state declared
    twice) would reach the database and surface as a raw ``IntegrityError`` (HTTP 500). They
    are refused here, before any state row is written, naming the local state keys.

    :raises CodedValueError: ``network_state_duplicate_composition`` (422).
    """

    first_by_hash: dict[str, tuple[int, str]] = {}
    for state_index, state_in in enumerate(states):
        participants = [
            (
                resolve_species_key(
                    p.species_key,
                    species_key_to_entry,
                    field=f"states[{state_index}].participants[{i}].species_key",
                ).id,
                p.stoichiometry,
            )
            for i, p in enumerate(state_in.participants)
        ]
        entry_ids = [entry_id for entry_id, _ in participants]
        if len(set(entry_ids)) != len(entry_ids):
            raise CodedValueError(
                W_NETWORK_STATE_DUPLICATE_PARTICIPANT,
                f"State {state_in.key!r} lists the same species entry more than once "
                "(network_state_duplicate_participant): two of its species keys resolve to one entry. "
                "Name the species once and give its `stoichiometry`, or say what differs between the two "
                "(stereo marks, a stereo label or a geometry on the species).",
                context={"state_key": state_in.key, "state": f"states[{state_index}]"},
                message_prefix=False,
            )
        comp_hash = _composition_hash(participants)
        if comp_hash in first_by_hash:
            first_index, first_key = first_by_hash[comp_hash]
            raise CodedValueError(
                W_NETWORK_STATE_DUPLICATE_COMPOSITION,
                f"States {first_key!r} and {state_in.key!r} have the same composition "
                "(network_state_duplicate_composition): their participants resolve to the same "
                "species entries, and a network holds one state per composition. If they are "
                "meant to be different, say what differs (stereo marks, a stereo label or a "
                "geometry on the species that stand for different isomers); if not, declare the "
                "state once.",
                context={
                    "states": [f"states[{first_index}]", f"states[{state_index}]"],
                    "state_keys": [first_key, state_in.key],
                },
                message_prefix=False,
            )
        first_by_hash[comp_hash] = (state_index, state_in.key)


def refuse_well_not_single_species(states: list[Any]) -> None:
    """Refuse a network with a well that is not exactly one species with coefficient 1.

    :raises CodedValueError: ``network_well_not_single_species`` (422).
    """

    for state_in in states:
        if getattr(state_in.kind, "value", state_in.kind) != NetworkStateKind.well.value:
            continue
        coefficients = [p.stoichiometry for p in state_in.participants]
        if coefficients == [1]:
            continue
        raise CodedValueError(
            W_NETWORK_WELL_NOT_SINGLE_SPECIES,
            f"State {state_in.key!r} is a well of {sum(coefficients)} molecules in {len(coefficients)} "
            "participant(s) (network_well_not_single_species): a well is one species with coefficient 1. "
            "Declare a state of two species as `bimolecular` and of three as `termolecular`.",
            context={
                "state_key": state_in.key,
                "participant_count": len(coefficients),
                "molecule_count": sum(coefficients),
            },
            message_prefix=False,
        )


#: States a surface mismatch names: the reference state and the first states that differ from it.
_SURFACE_MISMATCH_LISTED = 10


def refuse_inconsistent_state_surface(
    states: list[Any], species_key_to_entry: dict[str, Any]
) -> str | None:
    """Return the surface key every state shares, refusing a network whose states disagree.

    A state's surface is its summed composition and charge, and its count of each labelled isotope
    (:func:`app.services.network_surface.state_surface`). ``None`` for a network with no states.

    :raises CodedValueError: ``network_state_surface_undetermined`` (422) when a state holds a pseudo species or
        no atoms; ``network_state_surface_mismatch`` (422) when two states differ in key or in isotopes.
    """

    surfaces: dict[str, StateSurface] = {}
    for state_index, state_in in enumerate(states):
        species = [
            (
                p.species_key,
                resolve_species_key(
                    p.species_key,
                    species_key_to_entry,
                    field=f"states[{state_index}].participants[{i}].species_key",
                ),
                p.stoichiometry,
            )
            for i, p in enumerate(state_in.participants)
        ]
        try:
            surfaces[state_in.key] = state_surface(
                (entry.species.kind, entry.species.smiles, entry.species.charge, stoichiometry, entry.isotope_key)
                for _, entry, stoichiometry in species
            )
        except SurfaceUndetermined as undetermined:
            if undetermined.reason == "pseudo":
                named = [key for key, entry, _ in species if entry.species.kind == MoleculeKind.pseudo]
                why = (
                    f"holds a pseudo species ({', '.join(map(repr, named))}) (network_state_surface_undetermined): "
                    "a pseudo species has no composition, so the surface the state lies on cannot be worked out. "
                    "Name the species of a network state by structure."
                )
            else:
                named = [key for key, _, _ in species]
                why = (
                    "holds no atoms (network_state_surface_undetermined), so it lies on no surface. "
                    "A state of a network is one or more molecules."
                )
            raise CodedValueError(
                W_NETWORK_STATE_SURFACE_UNDETERMINED,
                f"State {state_in.key!r} {why}",
                context={"state_key": state_in.key, "species_keys": named},
                message_prefix=False,
            ) from None
    if len(set(surfaces.values())) > 1:
        reference = Counter(surfaces.values()).most_common(1)[0][0]
        reference_key = next(key for key, surface in surfaces.items() if surface == reference)
        differing = [key for key, surface in surfaces.items() if surface != reference]
        listed = [reference_key, *differing[: _SURFACE_MISMATCH_LISTED - 1]]
        not_listed = len(differing) - (len(listed) - 1)
        isotopic = any(surfaces[key].isotopes for key in listed)
        shown = {key: surfaces[key].isotopic_key if isotopic else surfaces[key].key for key in listed}
        context: dict[str, Any] = {
            "reference_state_key": reference_key,
            "state_keys": listed,
            "surfaces": {key: surfaces[key].key for key in listed},
        }
        if isotopic:
            context["isotopic_surfaces"] = shown
        context["not_listed_count"] = not_listed
        raise CodedValueError(
            W_NETWORK_STATE_SURFACE_MISMATCH,
            "The states of this network are not on one surface (network_state_surface_mismatch): "
            + ", ".join(f"{key!r} is {surface}" for key, surface in shown.items())
            + (f", and {not_listed} more differ from {reference_key!r}" if not_listed else "")
            + ". Every state of a network has the same atoms, the same total charge and the same labelled "
            "isotopes; correct the participants or stoichiometry of the state that differs, or deposit it in "
            "its own network.",
            context=context,
            message_prefix=False,
        )
    return next(iter(surfaces.values())).key if surfaces else None


def _persist_calculation(
    session: Session,
    calc_in: CalculationIn,
    *,
    species_entry_id: int | None = None,
    transition_state_entry_id: int | None = None,
    geometry_id: int | None = None,
    geometry_key_map: dict[str, int],
    created_by: int | None = None,
    as_primary: bool = False,
    warnings: list[UploadWarning],
) -> Calculation:
    """Persist one bundle-local calculation through the shared calculation seam.

    Routes provenance resolution, typed-result persistence, and parameter
    persistence through ``resolve_and_persist_calculation_with_results`` so
    bundle uploads inherit all shared-seam behavior. Bundle-specific
    orchestration (``geometry_key`` → ``geometry_id`` lookup and the
    ``CalculationOutputGeometry`` link with role=final) stays here. The warnings
    the readers of the stored artifacts earn are appended to ``warnings``.
    """

    effective_geometry_id = geometry_id
    if calc_in.geometry_key is not None:
        # Not merely defensive. ``validate_key_references`` checks a
        # calculation's geometry_key against the payload's *global* geometry
        # namespace, while this map holds only what the workflow has resolved
        # so far -- and ``TransitionStateIn``, unlike ``NetworkSpeciesIn``,
        # has no validator narrowing a TS calculation's geometry_key to its
        # own transition state. A TS naming a later TS's geometry therefore
        # passed the schema and reached a raw subscript here.
        effective_geometry_id = resolve_geometry_key(
            calc_in.geometry_key,
            geometry_key_map,
            field=f"calculations[{calc_in.key!r}].geometry_key",
        )

    # The inline literature fragment is forwarded unresolved; the shared
    # persistence seam resolves it. This route reaches the same
    # shared model as every other upload root.
    shared_payload = calculation_in_to_with_results_payload(calc_in)
    calculation = resolve_and_persist_calculation_with_results(
        session,
        shared_payload,
        species_entry_id=species_entry_id,
        transition_state_entry_id=transition_state_entry_id,
        created_by=created_by,
        as_primary=as_primary,
    )

    if effective_geometry_id is not None:
        # ``geometry_key`` resolves against a map spanning every species and
        # every transition state in the bundle, so this is a real refusal
        # rather than a restatement: a well's calculation naming another
        # well's geometry, or a transition state's naming a participant's,
        # reaches here with the wrong atoms.
        assert_calculation_geometry_composition(
            session,
            calc=calculation,
            geometry_id=effective_geometry_id,
            field=f"calculation '{calc_in.key}': geometry_key",
        )
        assert_isotopes(
            session,
            calc=calculation,
            geometry_id=effective_geometry_id,
            field=f"calculation '{calc_in.key}': geometry_key",
        )
        session.add(
            CalculationOutputGeometry(
                calculation_id=calculation.id,
                geometry_id=effective_geometry_id,
                output_order=1,
                role=CalculationGeometryRole.final,
            )
        )

    rows = [
        persist_artifact(
            session,
            calculation_id=calculation.id,
            artifact_in=artifact_in,
            created_by=created_by,
        )
        for artifact_in in calc_in.artifacts
    ]

    if calc_in.artifacts:
        with attribute_warnings(session, warnings, record=(SubmissionRecordType.calculation, calculation.id)):
            warnings.extend(
                read_uploaded_calculation_artifacts(
                    session,
                    calculation,
                    calc_in.artifacts,
                    rows=rows,
                    field=f"calculations[{calc_in.key!r}].artifacts",
                    written_by=created_by,
                    takes_input_geometry=False,
                )
            )

    session.flush()
    return calculation


def _infer_species_role(
    state_kind: str,
    state_key: str,
    *,
    source_state_keys: set[str],
    sink_state_keys: set[str],
) -> NetworkSpeciesRole:
    """Infer a flat membership role for a species based on its state context."""
    if state_kind == "well":
        return NetworkSpeciesRole.well
    if state_key in source_state_keys and state_key not in sink_state_keys:
        return NetworkSpeciesRole.reactant
    if state_key in sink_state_keys and state_key not in source_state_keys:
        return NetworkSpeciesRole.product
    return NetworkSpeciesRole.reactant


def persist_network_pdep_upload(
    session: Session,
    request: NetworkPDepUploadRequest,
    *,
    created_by: int | None = None,
    review_policy: ReviewPolicy | None = ReviewPolicy(),
    warnings: list[UploadWarning] | None = None,
) -> Network:
    """Persist a complete pressure-dependent network upload workflow.

    Handles the full pipeline: species + conformers + calculations,
    transition states, micro reactions, network topology, and solve.

    :param warnings: Optional sink for non-blocking upload warnings (transition
        states deposited without IRC validation evidence; a network-wide
        ⟨ΔE⟩down declaration). Passed as an out-parameter so the return type
        stays the created ``Network``.
    """
    warning_sink = warnings if warnings is not None else []

    # Maps populated during resolution
    species_key_to_entry: dict[str, object] = {}
    geometry_key_to_id: dict[str, int] = {}
    calculation_key_to_id: dict[str, int] = {}
    # Parallel map of calc key → persisted Calculation ORM object, used by
    # the shared statmech seam (which resolves source calculations against
    # Calculation rows, checking species-entry ownership).
    calculation_key_to_calc: dict[str, Calculation] = {}
    reaction_key_to_entry: dict[str, object] = {}
    ts_key_to_entry: dict[str, TransitionStateEntry] = {}
    observation_id_by_geometry_key: dict[str, int] = {}
    # Conformer keys are scoped to the species that declared them, which
    # is what makes a calculation's ``conformer_key`` owner-correct by
    # construction: it can only name its own species's conformers.
    observation_id_by_conformer_key: dict[str, dict[str, int]] = {}
    # Review-row targets accumulated as records are written; used at the end
    # of the workflow to apply the caller's ReviewPolicy to all of them.
    review_targets: list[RecordRef] = []

    # ------------------------------------------------------------------
    # 1. Resolve species
    # ------------------------------------------------------------------
    for sp in request.species:
        conformer_geometries = [conf.geometry.to_payload() for conf in sp.conformers]
        species_entry = resolve_species_entry(
            session, sp.species_entry, created_by=created_by,
            # First geometry drives stereo perception; all of them are
            # isotope-checked against the declared identity.
            geometry=(conformer_geometries[0] if conformer_geometries else None),
            additional_geometries=conformer_geometries[1:],
        )
        species_key_to_entry[sp.key] = species_entry
        review_targets.append(
            RecordRef(SubmissionRecordType.species_entry, species_entry.id)
        )

    # ------------------------------------------------------------------
    # 2. Process conformers (geometry + opt calc + conformer observation)
    # ------------------------------------------------------------------
    filed_structures: list[tuple[ConformerObservation, object, str]] = []
    for sp_index, sp in enumerate(request.species):
        species_entry = resolve_species_key(
            sp.key, species_key_to_entry, field=f"species[{sp_index}].key"
        )
        anchored_calculations = anchored_calculations_by_conformer_key(sp.conformers, sp.calculations)
        for conf in sp.conformers:
            # Resolve geometry
            geom_payload = conf.geometry.to_payload()
            geometry = resolve_geometry_payload(session, geom_payload)
            geometry_key_to_id[conf.geometry.key] = geometry.id

            # Create the conformer's primary calculation: an opt, or, for a
            # one-atom geometry, the atom's sp. Unlike the two other
            # bundle routes, this seam links the conformer geometry as the
            # calculation's final output for any type, so an atom's sp
            # primary carries its geometry with no extra flag.
            calculation = _persist_calculation(
                session,
                conf.calculation,
                species_entry_id=species_entry.id,
                geometry_id=geometry.id,
                geometry_key_map=geometry_key_to_id,
                created_by=created_by,
                warnings=warning_sink,
                as_primary=True,
            )
            calculation_key_to_id[conf.calculation.key] = calculation.id
            calculation_key_to_calc[conf.calculation.key] = calculation
            review_targets.append(
                RecordRef(SubmissionRecordType.calculation, calculation.id)
            )

            # Create conformer group + observation (with torsion matching)
            structure = primary_structure(conf.calculation, conf.geometry.xyz_text, anchored_calculations[conf.key])
            parsed = parse_xyz(GeometryPayload(xyz_text=structure.xyz_text))
            conformer_group, fingerprint, scheme = resolve_conformer_group(
                session,
                species_entry,
                created_by=created_by,
                smiles=sp.species_entry.smiles,
                xyz_atoms=parsed.atoms,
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
            observation_id_by_conformer_key.setdefault(sp.key, {})[
                conf.key
            ] = observation.id
            review_targets.append(
                RecordRef(SubmissionRecordType.conformer_group, conformer_group.id)
            )
            review_targets.append(
                RecordRef(
                    SubmissionRecordType.conformer_observation, observation.id
                )
            )
            note_anchor(
                session,
                f"species[{sp.key!r}].conformers[{conf.key!r}]",
                SubmissionRecordType.conformer_observation,
                observation.id,
                scope=f"species[{sp.key!r}]",
            )

            # Anchor the calculation to this conformer observation
            calculation.conformer_observation_id = observation.id

    warning_sink.extend(collect_wide_basin_warnings(session, filed_structures))

    # ------------------------------------------------------------------
    # 3. Process species-level additional calculations (sp, freq, etc.)
    # ------------------------------------------------------------------
    for sp_index, sp in enumerate(request.species):
        species_entry = resolve_species_key(
            sp.key, species_key_to_entry, field=f"species[{sp_index}].key"
        )
        for calc_in in sp.calculations:
            calculation = _persist_calculation(
                session,
                calc_in,
                species_entry_id=species_entry.id,
                geometry_key_map=geometry_key_to_id,
                created_by=created_by,
                warnings=warning_sink,
            )
            calculation_key_to_id[calc_in.key] = calculation.id
            calculation_key_to_calc[calc_in.key] = calculation
            review_targets.append(
                RecordRef(SubmissionRecordType.calculation, calculation.id)
            )
            anchor_species_calculation_to_observation(
                calculation,
                calc_in,
                observation_id_by_conformer_key=(
                    observation_id_by_conformer_key.get(sp.key, {})
                ),
                observation_id_by_geometry_key=observation_id_by_geometry_key,
                warnings=warning_sink,
                field=f"species[{sp.key!r}].calculations[{calc_in.key!r}]",
            )

    # ------------------------------------------------------------------
    # 3b. Process species-level transport
    # ------------------------------------------------------------------
    transport_by_species_key: dict[str, Any] = {}
    for sp_index, sp in enumerate(request.species):
        if sp.transport is not None:
            transport_row = resolve_and_create_transport(
                session,
                sp.transport,
                species_entry_id=resolve_species_key(
                    sp.key,
                    species_key_to_entry,
                    field=f"species[{sp_index}].key",
                ).id,
                created_by=created_by,
            )
            transport_by_species_key[sp.key] = transport_row
            review_targets.append(
                RecordRef(SubmissionRecordType.transport, transport_row.id)
            )
            note_anchor(
                session,
                f"species[{sp_index}].transport",
                SubmissionRecordType.transport,
                transport_row.id,
                scope=f"species[{sp.key!r}]",
            )
            note_anchor(
                session,
                f"species[{sp.key!r}].transport",
                SubmissionRecordType.transport,
                transport_row.id,
                scope=f"species[{sp.key!r}]",
            )

    # ------------------------------------------------------------------
    # 3c. Process species-level statmech (reuses the bundle's shared seam)
    # ------------------------------------------------------------------
    for sp_index, sp in enumerate(request.species):
        if sp.statmech is None:
            continue
        statmech_row = _persist_statmech_block(
            session,
            sp.statmech,
            species_entry_id=resolve_species_key(
                sp.key, species_key_to_entry, field=f"species[{sp_index}].key"
            ).id,
            calc_keys_to_id=calculation_key_to_calc,
            created_by=created_by,
            warnings=warning_sink,
            literature_field_prefix=f"species[{sp_index}].statmech.literature.",
        )
        if statmech_row is not None:
            review_targets.append(
                RecordRef(SubmissionRecordType.statmech, statmech_row.id)
            )
            for statmech_path in (f"species[{sp_index}].statmech", f"species[{sp.key!r}].statmech"):
                note_anchor(
                    session,
                    statmech_path,
                    SubmissionRecordType.statmech,
                    statmech_row.id,
                    scope=f"species[{sp.key!r}]",
                )

    # ------------------------------------------------------------------
    # 4. Resolve micro reactions
    # ------------------------------------------------------------------
    for rxn_index, rxn in enumerate(request.micro_reactions):
        reaction_upload = ReactionUploadRequest(
            reaction_family=rxn.reaction_family,
            reaction_family_source_note=rxn.reaction_family_source_note,
            reaction_family_not_listed=rxn.reaction_family_not_listed,
            reactants=[
                ReactionParticipantUpload(
                    species_entry_id=resolve_species_key(
                        p.species_key,
                        species_key_to_entry,
                        field=(
                            f"micro_reactions[{rxn_index}].reactants[{i}]."
                            f"species_key"
                        ),
                    ).id,
                    note=p.note,
                )
                for i, p in enumerate(rxn.reactants)
            ],
            products=[
                ReactionParticipantUpload(
                    species_entry_id=resolve_species_key(
                        p.species_key,
                        species_key_to_entry,
                        field=(
                            f"micro_reactions[{rxn_index}].products[{i}]."
                            f"species_key"
                        ),
                    ).id,
                    note=p.note,
                )
                for i, p in enumerate(rxn.products)
            ],
        )
        reaction_entry = persist_reaction_upload(
            session,
            reaction_upload,
            created_by=created_by,
            review_policy=review_policy,
            warnings=warning_sink,
            has_transition_state=any(ts.micro_reaction_key == rxn.key for ts in request.transition_states),
        )
        reaction_key_to_entry[rxn.key] = reaction_entry

    # ------------------------------------------------------------------
    # 5. Process transition states
    # ------------------------------------------------------------------
    for ts_index, ts_in in enumerate(request.transition_states):
        reaction_entry = resolve_micro_reaction_key(
            ts_in.micro_reaction_key,
            reaction_key_to_entry,
            field=f"transition_states[{ts_index}].micro_reaction_key",
        )

        # Create TransitionState (concept level)
        ts = TransitionState(
            reaction_entry_id=reaction_entry.id,
            label=ts_in.label,
            note=ts_in.note,
            created_by=created_by,
        )
        session.add(ts)
        session.flush()

        # Create TransitionStateEntry (candidate geometry)
        ts_entry = TransitionStateEntry(
            transition_state_id=ts.id,
            charge=ts_in.charge,
            multiplicity=ts_in.multiplicity,
            created_by=created_by,
        )
        session.add(ts_entry)
        session.flush()
        ts_key_to_entry[ts_in.key] = ts_entry
        review_targets.append(
            RecordRef(SubmissionRecordType.transition_state, ts.id)
        )
        review_targets.append(
            RecordRef(SubmissionRecordType.transition_state_entry, ts_entry.id)
        )
        note_anchor(
            session,
            f"transition_states[{ts_index}]",
            SubmissionRecordType.transition_state_entry,
            ts_entry.id,
        )
        note_anchor(
            session, f"transition_states[{ts_in.key!r}]", SubmissionRecordType.transition_state_entry, ts_entry.id
        )

        # Resolve TS geometry
        ts_geom_payload = ts_in.geometry.to_payload()
        ts_geometry = resolve_geometry_payload(session, ts_geom_payload)
        geometry_key_to_id[ts_in.geometry.key] = ts_geometry.id

        # The saddle point must be made of its micro reaction's atoms, at that
        # reaction's charge (definitional, therefore blocking).
        validate_transition_state_composition(
            session,
            reaction_entry_id=reaction_entry.id,
            transition_state_charge=ts_in.charge,
            transition_state_multiplicity=ts_in.multiplicity,
            transition_state_geometry_id=ts_geometry.id,
            subject_label=ts_in.label or ts_in.key,
        )

        # Create TS opt calculation
        ts_calc = _persist_calculation(
            session,
            ts_in.calculation,
            transition_state_entry_id=ts_entry.id,
            geometry_id=ts_geometry.id,
            geometry_key_map=geometry_key_to_id,
            created_by=created_by,
            warnings=warning_sink,
            as_primary=True,
        )
        calculation_key_to_id[ts_in.calculation.key] = ts_calc.id
        calculation_key_to_calc[ts_in.calculation.key] = ts_calc
        review_targets.append(
            RecordRef(SubmissionRecordType.calculation, ts_calc.id)
        )

        # Additional TS calculations (freq, sp, irc)
        for calc_in in ts_in.calculations:
            calc = _persist_calculation(
                session,
                calc_in,
                transition_state_entry_id=ts_entry.id,
                geometry_key_map=geometry_key_to_id,
                created_by=created_by,
                warnings=warning_sink,
            )
            calculation_key_to_id[calc_in.key] = calc.id
            calculation_key_to_calc[calc_in.key] = calc
            review_targets.append(
                RecordRef(SubmissionRecordType.calculation, calc.id)
            )

        if ts_in.statmech is not None:
            ts_statmech = _persist_statmech_block(
                session,
                ts_in.statmech,
                transition_state_entry_id=ts_entry.id,
                calc_keys_to_id=calculation_key_to_calc,
                created_by=created_by,
                warnings=warning_sink,
                literature_field_prefix=(
                    f"transition_states[{ts_index}].statmech.literature."
                ),
            )
            if ts_statmech is not None:
                review_targets.append(RecordRef(SubmissionRecordType.statmech, ts_statmech.id))
                note_anchor(
                    session,
                    f"transition_states[{ts_index}].statmech",
                    SubmissionRecordType.statmech,
                    ts_statmech.id,
                )

        persist_transition_state_validation_evidence(
            session,
            ts_in.validation_evidence,
            transition_state_entry_id=ts_entry.id,
            reconstruction_calculation_ids=[
                resolve_calculation_key(
                    evidence_in.source_calculation_key,
                    calculation_key_to_id,
                    field=(
                        f"transition_states[{ts_in.key!r}]."
                        f"validation_evidence[{index}].source_calculation_key"
                    ),
                )
                # An energy_ordering record names its source calculations one
                # per energy, and the seam resolves those itself.
                if evidence_in.source_calculation_key is not None
                else None
                for index, evidence_in in enumerate(ts_in.validation_evidence)
            ],
            calculation_ids_by_key=calculation_key_to_id,
            subject_label=ts_in.key,
            field_path=f"transition_states[{ts_in.key!r}].validation_evidence",
            reaction_entry_id=reaction_entry.id,
            transition_state_geometry_id=ts_geometry.id,
            created_by=created_by,
            warnings=warning_sink,
        )

        # Atom map. A pressure-dependent network is a set of micro
        # reactions, and each saddle point here is one of them: the absence of
        # a map is exactly as invisible on this path as on any other, and the
        # absence must be loud enough that a depositor who *has* the
        # mapping notices they are being asked for it. The map itself cannot
        # be deposited here yet — see ``_PDEP_ABSENCE_DEPOSIT_PATH`` — so the call
        # passes ``None`` unconditionally and exists to report the gap.
        persist_reaction_atom_map(
            session,
            None,
            reaction_entry_id=reaction_entry.id,
            transition_state_entry_id=ts_entry.id,
            transition_state_geometry_id=ts_geometry.id,
            participants=(),
            geometry_id_by_key={},
            # Points at the saddle point, not at ``.atom_map``: this bundle has
            # no such field, and a machine-readable pointer naming one would
            # send a client that highlights ``field`` to somewhere that does
            # not exist. ``deposit_path`` carries where the map can go.
            field_path=f"transition_states[{ts_in.key!r}]",
            deposit_path=_PDEP_ABSENCE_DEPOSIT_PATH,
            created_by=created_by,
            warnings=warning_sink,
        )

    # An assembled composite's inputs are written, and its total checked, now that
    # every calculation exists.
    warning_sink.extend(
        finalize_composite_inputs(
            session,
            calculation_key_to_id.values(),
            calculations_by_key=calculation_key_to_calc,
        )
    )

    # Every calculation of the upload is flushed: an opt or sp at a named
    # composite method's level is reported once, as on every other route.
    warning_sink.extend(collect_named_composite_deposit_warnings(session, calculation_key_to_id.values()))
    warning_sink.extend(collect_wavefunction_reliability_warnings(session, calculation_key_to_id.values()))

    refuse_duplicate_state_compositions(request.states, species_key_to_entry)
    refuse_well_not_single_species(request.states)
    surface_key = refuse_inconsistent_state_surface(request.states, species_key_to_entry)

    # ------------------------------------------------------------------
    # 6. Resolve network-level provenance and create network
    # ------------------------------------------------------------------
    literature = (
        resolve_or_create_literature(
            session, request.literature, warnings_out=warning_sink
        )
        if request.literature is not None
        else None
    )
    software_release = (
        resolve_software_release_ref(session, request.software_release)
        if request.software_release is not None
        else None
    )
    workflow_tool_release = resolve_workflow_tool_release_ref(
        session, request.workflow_tool_release
    )

    network = Network(
        name=request.name,
        description=request.description,
        surface_key=surface_key,
        literature_id=literature.id if literature else None,
        software_release_id=software_release.id if software_release else None,
        workflow_tool_release_id=(
            workflow_tool_release.id if workflow_tool_release else None
        ),
        created_by=created_by,
    )
    session.add(network)
    session.flush()
    review_targets.append(RecordRef(SubmissionRecordType.network, network.id))

    # ------------------------------------------------------------------
    # 7. Create network states + participants
    # ------------------------------------------------------------------
    state_key_to_row: dict[str, NetworkState] = {}
    for state_index, state_in in enumerate(request.states):
        participants = [
            (
                resolve_species_key(
                    p.species_key,
                    species_key_to_entry,
                    field=(
                        f"states[{state_index}].participants[{i}].species_key"
                    ),
                ).id,
                p.stoichiometry,
            )
            for i, p in enumerate(state_in.participants)
        ]
        comp_hash = _composition_hash(participants)

        state = NetworkState(
            network_id=network.id,
            kind=state_in.kind,
            composition_hash=comp_hash,
            label=state_in.label,
        )
        session.add(state)
        session.flush()

        for i, p in enumerate(state_in.participants):
            session.add(
                NetworkStateParticipant(
                    state_id=state.id,
                    species_entry_id=resolve_species_key(
                        p.species_key,
                        species_key_to_entry,
                        field=(
                            f"states[{state_index}].participants[{i}]."
                            f"species_key"
                        ),
                    ).id,
                    stoichiometry=p.stoichiometry,
                )
            )

        state_key_to_row[state_in.key] = state

    session.flush()

    # ------------------------------------------------------------------
    # 8. Create channels
    # ------------------------------------------------------------------
    channel_key_to_row: dict[str, NetworkChannel] = {}
    for ch_index, ch_in in enumerate(request.channels):
        source_row = resolve_network_state_key(
            ch_in.source_state_key,
            state_key_to_row,
            field=f"channels[{ch_index}].source_state_key",
        )
        sink_row = resolve_network_state_key(
            ch_in.sink_state_key,
            state_key_to_row,
            field=f"channels[{ch_index}].sink_state_key",
        )
        # The kind is a function of the two states. The request validator already filled or checked it;
        # it is derived again here because a request built with ``model_construct`` skips validators.
        derived_kind = NetworkChannelKind(derive_channel_kind(source_row.kind, sink_row.kind).value)
        supplied_kind = None if ch_in.kind is None else NetworkChannelKind(ch_in.kind)
        if supplied_kind is not None and supplied_kind != derived_kind:
            raise CodedValueError(
                W_NETWORK_CHANNEL_KIND_MISMATCH,
                f"channel '{ch_in.key}' declares kind='{supplied_kind.value}' but its states make it "
                f"kind='{derived_kind.value}'. Omit kind to have it derived.",
                context={
                    "field": f"channels[{ch_index}].kind",
                    "channel_key": ch_in.key,
                    "supplied_kind": supplied_kind.value,
                    "derived_kind": derived_kind.value,
                },
                message_prefix=False,
            )
        channel_row = NetworkChannel(
            network_id=network.id,
            source_state_id=source_row.id,
            sink_state_id=sink_row.id,
            kind=derived_kind,
            mechanism=ch_in.mechanism,
            channel_key=ch_in.key,
        )
        session.add(channel_row)
    session.flush()
    channel_rows = session.query(NetworkChannel).filter(NetworkChannel.network_id == network.id).all()
    channel_key_to_row = {row.channel_key: row for row in channel_rows}
    for ch_index, ch_in in enumerate(request.channels):
        # Read back from the rows just inserted rather than from the payload,
        # so a channel the flush dropped is a named refusal and not a silent
        # miss.
        channel_row = resolve_network_channel_key(
            ch_in.key, channel_key_to_row, field=f"channels[{ch_index}].key"
        )
        for path_index, path in enumerate(ch_in.microreaction_paths):
            session.add(NetworkChannelMicroReaction(
                channel_id=channel_row.id,
                reaction_entry_id=resolve_micro_reaction_key(
                    path.micro_reaction_key,
                    reaction_key_to_entry,
                    field=(
                        f"channels[{ch_index}].microreaction_paths"
                        f"[{path_index}].micro_reaction_key"
                    ),
                ).id,
                transition_state_entry_id=(
                    resolve_transition_state_key(
                        path.transition_state_key,
                        ts_key_to_entry,
                        field=(
                            f"channels[{ch_index}].microreaction_paths"
                            f"[{path_index}].transition_state_key"
                        ),
                    ).id
                    if path.transition_state_key is not None
                    else None
                ),
            ))

    # ------------------------------------------------------------------
    # 9. Create flat membership (network_species + network_reaction)
    # ------------------------------------------------------------------
    source_state_keys = {ch.source_state_key for ch in request.channels}
    sink_state_keys = {ch.sink_state_key for ch in request.channels}

    seen_species_roles: set[tuple[int, NetworkSpeciesRole]] = set()
    for state_index, state_in in enumerate(request.states):
        role = _infer_species_role(
            state_in.kind,
            state_in.key,
            source_state_keys=source_state_keys,
            sink_state_keys=sink_state_keys,
        )
        for i, p in enumerate(state_in.participants):
            se_id = resolve_species_key(
                p.species_key,
                species_key_to_entry,
                field=f"states[{state_index}].participants[{i}].species_key",
            ).id
            pair = (se_id, role)
            if pair not in seen_species_roles:
                seen_species_roles.add(pair)
                session.add(
                    NetworkSpecies(
                        network_id=network.id,
                        species_entry_id=se_id,
                        role=role,
                    )
                )

    # Bath gas species
    if request.solve:
        for bg_index, bg in enumerate(request.solve.bath_gas):
            se_id = resolve_species_key(
                bg.species_key,
                species_key_to_entry,
                field=f"solve.bath_gas[{bg_index}].species_key",
            ).id
            pair = (se_id, NetworkSpeciesRole.bath_gas)
            if pair not in seen_species_roles:
                seen_species_roles.add(pair)
                session.add(
                    NetworkSpecies(
                        network_id=network.id,
                        species_entry_id=se_id,
                        role=NetworkSpeciesRole.bath_gas,
                    )
                )

    # Reaction links
    for _rxn_key, rxn_entry in reaction_key_to_entry.items():
        session.add(
            NetworkReaction(
                network_id=network.id,
                reaction_entry_id=rxn_entry.id,
            )
        )
    session.flush()

    # ------------------------------------------------------------------
    # 10. Create solve if provided
    # ------------------------------------------------------------------
    if request.solve:
        solve_in = request.solve

        solve_literature = (
            resolve_or_create_literature(
                session,
                solve_in.literature,
                warnings_out=warning_sink,
                field_prefix="solve.literature.",
            )
            if solve_in.literature is not None
            else None
        )
        solve_software = (
            resolve_software_release_ref(session, solve_in.software_release)
            if solve_in.software_release is not None
            else None
        )
        solve_workflow = resolve_workflow_tool_release_ref(
            session, solve_in.workflow_tool_release
        )

        solve = NetworkSolve(
            network_id=network.id,
            kind=solve_in.kind,
            me_method=solve_in.me_method,
            interpolation_model=solve_in.interpolation_model,
            tmin_k=solve_in.tmin_k,
            tmax_k=solve_in.tmax_k,
            pmin_bar=solve_in.pmin_bar,
            pmax_bar=solve_in.pmax_bar,
            grain_size_cm_inv=solve_in.grain_size_cm_inv,
            grain_count=solve_in.grain_count,
            emax_kj_mol=solve_in.emax_kj_mol,
            literature_id=solve_literature.id if solve_literature else None,
            software_release_id=solve_software.id if solve_software else None,
            workflow_tool_release_id=(
                solve_workflow.id if solve_workflow else None
            ),
            note=solve_in.note,
            created_by=created_by,
        )
        session.add(solve)
        session.flush()
        review_targets.append(
            RecordRef(SubmissionRecordType.network_solve, solve.id)
        )
        note_anchor(session, "solve", SubmissionRecordType.network_solve, solve.id)

        # Bath gas
        for bg_index, bg in enumerate(solve_in.bath_gas):
            session.add(
                NetworkSolveBathGas(
                    solve_id=solve.id,
                    species_entry_id=resolve_species_key(
                        bg.species_key,
                        species_key_to_entry,
                        field=f"solve.bath_gas[{bg_index}].species_key",
                    ).id,
                    mole_fraction=bg.mole_fraction,
                )
            )

        # Energy transfer. A network-wide declaration carries no state and no
        # collider by declaration; ``scope`` is what tells a later reader that
        # the NULLs are the record, not a dropped field.
        for et_index, et in enumerate(solve_in.energy_transfer):
            et_literature = (
                resolve_or_create_literature(
                    session,
                    et.literature,
                    warnings_out=warning_sink,
                    field_prefix=f"solve.energy_transfer[{et_index}].literature.",
                )
                if et.literature is not None
                else None
            )
            session.add(
                NetworkSolveEnergyTransfer(
                    solve_id=solve.id,
                    scope=et.scope,
                    state_id=(
                        resolve_network_state_key(
                            et.state_key,
                            state_key_to_row,
                            field=(
                                f"solve.energy_transfer[{et_index}].state_key"
                            ),
                        ).id
                        if et.state_key is not None
                        else None
                    ),
                    collider_species_entry_id=(
                        resolve_species_key(
                            et.collider_species_key,
                            species_key_to_entry,
                            field=(
                                f"solve.energy_transfer[{et_index}]."
                                f"collider_species_key"
                            ),
                        ).id
                        if et.collider_species_key is not None
                        else None
                    ),
                    model=et.model,
                    alpha0_cm_inv=et.alpha0_cm_inv,
                    t_exponent=et.t_exponent,
                    t_ref_k=et.t_ref_k,
                    note=et.note,
                    scientific_origin=et.scientific_origin,
                    literature_id=et_literature.id if et_literature else None,
                )
            )
        warning_sink.extend(
            collect_network_energy_transfer_warnings(solve_in)
        )
        warning_sink.extend(collect_network_solve_kind_warnings(solve_in))
        warning_sink.extend(
            collect_network_solve_completeness_warnings(solve_in, states=request.states, channels=request.channels)
        )

        # The four lookups in this block and the next were guarded only
        # inside the ``kind == 'computed'`` branch of
        # ``validate_mechanistic_channel_evidence``: the coverage rules there
        # compare the supplied state/path keys against the topology, which
        # catches an undefined key as a side effect. A ``reported`` solve
        # is exempt from those rules and so from the
        # side effect, and reaches these subscripts with whatever it writes.
        species_key_by_entry_id = {
            entry.id: key for key, entry in species_key_to_entry.items()  # type: ignore[attr-defined]
        }
        sum_inputs: list[StateEnergyToCompare] = []
        sum_rows: list[NetworkSolveStateEnergy] = []
        participant_source_rows: list[tuple[int, int, int, int | None]] = []
        for energy_index, energy_in in enumerate(solve_in.state_energies):
            energy_state = resolve_network_state_key(
                energy_in.state_key,
                state_key_to_row,
                field=f"solve.state_energies[{energy_index}].state_key",
            )
            # The state's own species and coefficients, from the persisted participant rows.
            participant_rows = session.execute(
                select(
                    NetworkStateParticipant.species_entry_id,
                    NetworkStateParticipant.stoichiometry,
                )
                .where(NetworkStateParticipant.state_id == energy_state.id)
                .order_by(NetworkStateParticipant.species_entry_id)
            ).all()
            energy_state_species = {row.species_entry_id for row in participant_rows}
            cited: dict[int, Calculation] = {}
            cited_zpe: dict[int, Calculation] = {}
            single_source_id: int | None = None
            energy_field = f"solve.state_energies[{energy_index}]"
            if energy_in.source_calculation_key and energy_in.source_calculation_keys:
                raise ValueError(
                    f"{energy_field}: send either source_calculation_key or "
                    "source_calculation_keys, not both."
                )
            if energy_in.source_calculation_keys:
                for source_index, source_in in enumerate(energy_in.source_calculation_keys):
                    source_field = f"{energy_field}.source_calculation_keys[{source_index}]"
                    source_species = resolve_species_key(
                        source_in.species_key,
                        species_key_to_entry,
                        field=f"{source_field}.species_key",
                    ).id  # type: ignore[attr-defined]
                    source_calculation = _calculation_row(
                        session,
                        resolve_calculation_key(
                            source_in.calculation_key,
                            calculation_key_to_id,
                            field=f"{source_field}.calculation_key",
                        ),
                    )
                    assert_network_energy_source_type(
                        source_calculation,
                        energy_in.correction_convention,
                        field=f"{source_field}.calculation_key",
                    )
                    if source_species not in energy_state_species:
                        refuse_source_species_outside_state(
                            source_calculation,
                            species_key=source_in.species_key,
                            state_key=energy_in.state_key,
                            field=f"{source_field}.species_key",
                        )
                    assert_state_participant_source_owner(
                        source_calculation,
                        source_species,
                        species_key=source_in.species_key,
                        state_key=energy_in.state_key,
                        field=f"{source_field}.calculation_key",
                    )
                    if source_species in cited:
                        raise ValueError(
                            f"{source_field}.species_key: the participant "
                            f"'{source_in.species_key}' is listed more than once."
                        )
                    cited[source_species] = source_calculation
                    if source_in.zpe_calculation_key is not None:
                        zpe_field = f"{source_field}.zpe_calculation_key"
                        zpe_calculation = _calculation_row(
                            session,
                            resolve_calculation_key(
                                source_in.zpe_calculation_key,
                                calculation_key_to_id,
                                field=zpe_field,
                            ),
                        )
                        assert_state_zpe_source_type(zpe_calculation, field=zpe_field)
                        assert_state_participant_source_owner(
                            zpe_calculation,
                            source_species,
                            species_key=source_in.species_key,
                            state_key=energy_in.state_key,
                            field=zpe_field,
                        )
                        cited_zpe[source_species] = zpe_calculation
            elif energy_in.source_calculation_key:
                single_source_id = _resolve_energy_source(
                    session,
                    energy_in.source_calculation_key,
                    calculation_key_to_id,
                    field=f"{energy_field}.source_calculation_key",
                    correction_convention=energy_in.correction_convention,
                    assert_owner=_state_owner_check(
                        energy_state_species,
                        state_key=energy_in.state_key,
                        field=f"{energy_field}.source_calculation_key",
                    ),
                )
                assert single_source_id is not None  # a non-empty key resolved above
                single_calculation = _calculation_row(session, single_source_id)
                # Owned by a participant (checked above): that participant is the one it covers.
                assert single_calculation.species_entry_id is not None
                cited[single_calculation.species_entry_id] = single_calculation
            if energy_in.source_calculation_keys and len(participant_rows) == 1 and len(cited) == 1:
                # A one-participant state: the list covers the whole sum, so the older single slot
                # carries it too, and a reader of ``source_calculation_ref`` keeps the source.
                single_source_id = next(iter(cited.values())).id
            energy_row = NetworkSolveStateEnergy(
                solve_id=solve.id,
                state_id=energy_state.id,
                energy_kj_mol=energy_in.energy_kj_mol,
                energy_zero_convention=energy_in.energy_zero_convention,
                correction_convention=energy_in.correction_convention,
                convention_note=energy_in.convention_note,
                source_calculation_id=single_source_id,
                energy_precision_kj_mol=energy_in.energy_precision_kj_mol,
                zpe_scale_factor=energy_in.zpe_scale_factor,
            )
            session.add(energy_row)
            sum_rows.append(energy_row)
            sum_inputs.append(
                StateEnergyToCompare(
                    index=energy_index,
                    state_key=energy_in.state_key,
                    energy_kj_mol=energy_in.energy_kj_mol,
                    energy_zero_convention=energy_in.energy_zero_convention,
                    correction_convention=energy_in.correction_convention,
                    energy_precision_kj_mol=energy_in.energy_precision_kj_mol,
                    zpe_scale_factor=energy_in.zpe_scale_factor,
                    participants=tuple(
                        _participant_source(
                            session,
                            species_key=species_key_by_entry_id.get(row.species_entry_id, "?"),
                            stoichiometry=row.stoichiometry,
                            calculation=cited.get(row.species_entry_id),
                            zpe_calculation=cited_zpe.get(row.species_entry_id),
                            looks_up_geometry=energy_in.correction_convention in COMPOSED_CONVENTIONS,
                        )
                        for row in participant_rows
                    ),
                )
            )
            if energy_in.source_calculation_keys:
                for species_entry_id, source_calculation in cited.items():
                    participant_source_rows.append(
                        (
                            energy_state.id,
                            species_entry_id,
                            source_calculation.id,
                            cited_zpe[species_entry_id].id if species_entry_id in cited_zpe else None,
                        )
                    )

        # The sum check needs every state energy of the solve (a shared zero compares states with
        # each other), so it runs once, after all are resolved. A contradiction refuses the
        # upload; every other outcome is stored on the row.
        sum_comparisons = compare_state_energy_sums(sum_inputs)
        for energy_row, comparison in zip(sum_rows, sum_comparisons, strict=True):
            energy_row.source_sum_comparison = comparison.status
            energy_row.source_sum_not_compared_reason = comparison.reason
        warning_sink.extend(collect_state_energy_source_warnings(sum_inputs, sum_comparisons))
        # Which subjects the upload gives a ``freq``, for the "composed energy with no ZPE source" warning.
        species_entries_with_freq: set[int] = set()
        ts_entries_with_freq: set[int] = set()
        for payload_calculation_id in calculation_key_to_id.values():
            payload_calculation = _calculation_row(session, payload_calculation_id)
            if payload_calculation.type != CalculationType.freq:
                continue
            if payload_calculation.species_entry_id is not None:
                species_entries_with_freq.add(payload_calculation.species_entry_id)
            if payload_calculation.transition_state_entry_id is not None:
                ts_entries_with_freq.add(payload_calculation.transition_state_entry_id)
        barrier_zpe_inputs: list[tuple[int, str, EnergyCorrectionConvention, Calculation | None]] = []
        session.flush()
        for state_id, species_entry_id, calculation_id, zpe_calculation_id in participant_source_rows:
            session.add(
                NetworkSolveStateEnergySource(
                    solve_id=solve.id,
                    state_id=state_id,
                    species_entry_id=species_entry_id,
                    calculation_id=calculation_id,
                    zpe_calculation_id=zpe_calculation_id,
                )
            )

        for barrier_index, barrier_in in enumerate(solve_in.channel_barriers):
            barrier_ts_entry = resolve_transition_state_key(
                barrier_in.transition_state_key,
                ts_key_to_entry,
                field=(
                    f"solve.channel_barriers[{barrier_index}]."
                    f"transition_state_key"
                ),
            )
            barrier_source_id = _resolve_energy_source(
                session,
                barrier_in.source_calculation_key,
                calculation_key_to_id,
                field=(
                    f"solve.channel_barriers[{barrier_index}]."
                    f"source_calculation_key"
                ),
                correction_convention=barrier_in.correction_convention,
                assert_owner=_barrier_owner_check(
                    barrier_ts_entry.id,
                    transition_state_key=barrier_in.transition_state_key,
                    field=(
                        f"solve.channel_barriers[{barrier_index}]."
                        f"source_calculation_key"
                    ),
                ),
            )
            barrier_zpe_inputs.append(
                (
                    barrier_index,
                    barrier_in.transition_state_key,
                    barrier_in.correction_convention,
                    _calculation_row(session, barrier_source_id) if barrier_source_id is not None else None,
                )
            )
            session.add(NetworkSolveChannelBarrier(
                solve_id=solve.id,
                channel_id=resolve_network_channel_key(
                    barrier_in.channel_key,
                    channel_key_to_row,
                    field=f"solve.channel_barriers[{barrier_index}].channel_key",
                ).id,
                reaction_entry_id=resolve_micro_reaction_key(
                    barrier_in.micro_reaction_key,
                    reaction_key_to_entry,
                    field=(
                        f"solve.channel_barriers[{barrier_index}]."
                        f"micro_reaction_key"
                    ),
                ).id,
                transition_state_entry_id=barrier_ts_entry.id,
                forward_barrier_kj_mol=barrier_in.forward_barrier_kj_mol,
                reverse_barrier_kj_mol=barrier_in.reverse_barrier_kj_mol,
                energy_zero_convention=barrier_in.energy_zero_convention,
                correction_convention=barrier_in.correction_convention,
                convention_note=barrier_in.convention_note,
                source_calculation_id=barrier_source_id,
            ))

        warning_sink.extend(
            collect_zpe_source_absent_warnings(
                sum_inputs,
                barrier_zpe_inputs,
                species_entries_with_freq=species_entries_with_freq,
                transition_state_entries_with_freq=ts_entries_with_freq,
            )
        )

        # The subjects an energy-role link may belong to: the species taking
        # part in this network's states and the transition states it declares.
        network_species_entry_ids = set(
            session.scalars(
                select(NetworkStateParticipant.species_entry_id)
                .join(
                    NetworkState,
                    NetworkState.id == NetworkStateParticipant.state_id,
                )
                .where(NetworkState.network_id == network.id)
            )
        )
        network_ts_entry_ids = {entry.id for entry in ts_key_to_entry.values()}

        persist_solve_transport_links(
            session,
            solve=solve,
            sources=solve_in.transport_sources,
            species_key_to_entry=species_key_to_entry,
            transport_by_species_key=transport_by_species_key,
            solve_species_entry_ids=network_species_entry_ids
            | {
                resolve_species_key(
                    bath.species_key, species_key_to_entry, field=f"solve.bath_gas[{bath_index}].species_key"
                ).id
                for bath_index, bath in enumerate(solve_in.bath_gas)
            },
        )
        persist_solve_channel_treatments(
            session,
            solve=solve,
            treatments=solve_in.channel_treatments,
            channel_key_to_row=channel_key_to_row,
            reaction_key_to_entry=reaction_key_to_entry,
            ts_key_to_entry=ts_key_to_entry,
        )

        # Source calculations
        for sc_index, sc in enumerate(solve_in.source_calculations):
            sc_field = f"solve.source_calculations[{sc_index}].calculation_key"
            sc_calculation_id = resolve_calculation_key(
                sc.calculation_key,
                calculation_key_to_id,
                field=sc_field,
            )
            # Re-read from the row, not from the payload: the wire schema
            # does not narrow this key by type, and a caller that reaches
            # this function without it must meet the same refusal.
            sc_calculation = _calculation_row(session, sc_calculation_id)
            assert_network_source_role_type(
                sc_calculation,
                sc.role,
                field=sc_field,
            )
            # ... and whose it is, read from the same persisted row.
            assert_network_role_source_owner(
                sc_calculation,
                sc.role,
                network_species_entry_ids=network_species_entry_ids,
                network_transition_state_entry_ids=network_ts_entry_ids,
                field=sc_field,
            )
            session.add(
                NetworkSolveSourceCalculation(
                    solve_id=solve.id,
                    calculation_id=sc_calculation_id,
                    role=sc.role,
                )
            )

        # Phenomenological k(T,P) per channel. Schema validation guarantees exactly
        # one model sub-block matching ``model_kind``.
        determinations = resolve_determinations(
            session,
            solve=solve,
            fits=list(solve_in.channel_kinetics),
            channel_key_to_row=channel_key_to_row,
            created_by=created_by,
        )
        fit_rows: list[tuple[Any, NetworkKinetics]] = []
        for nk_index, nk_in in enumerate(solve_in.channel_kinetics):
            channel_row = resolve_network_channel_key(
                nk_in.channel_key,
                channel_key_to_row,
                field=f"solve.channel_kinetics[{nk_index}].channel_key",
            )
            network_kinetics = NetworkKinetics(
                channel_id=channel_row.id,
                solve_id=solve.id,
                model_kind=nk_in.model_kind,
                tmin_k=nk_in.tmin_k,
                tmax_k=nk_in.tmax_k,
                pmin_bar=nk_in.pmin_bar,
                pmax_bar=nk_in.pmax_bar,
                rate_units=nk_in.rate_units,
                # A table's points are in bar and kelvin by their field names.
                pressure_units=PressureUnit.bar if nk_in.tabulated is not None else nk_in.pressure_units,
                temperature_units=TemperatureUnit.kelvin if nk_in.tabulated is not None else nk_in.temperature_units,
                stores_log10_k=nk_in.stores_log10_k,
                note=nk_in.note,
            )
            session.add(network_kinetics)
            fit_rows.append((nk_in, network_kinetics))
            attach_fit(nk_in, network_kinetics, determinations)
            session.flush()

            cheb_in = nk_in.chebyshev
            if cheb_in is not None:
                session.add(
                    NetworkKineticsChebyshev(
                        network_kinetics_id=network_kinetics.id,
                        n_temperature=cheb_in.n_temperature,
                        n_pressure=cheb_in.n_pressure,
                        coefficients={"coeffs": cheb_in.coefficients},
                    )
                )

            if nk_in.tabulated is not None:
                for point in nk_in.tabulated.points:
                    session.add(
                        NetworkKineticsPoint(
                            network_kinetics_id=network_kinetics.id,
                            temperature_k=point.temperature_k,
                            pressure_bar=point.pressure_bar,
                            rate_value=point.rate_value,
                        )
                    )

            # PLOG: one child row per pressure-indexed Arrhenius entry.
            # ``stores_log10_k`` stays None on the parent — PLOG carries a
            # real Arrhenius A, not a log10 fit.
            plog_in = nk_in.plog
            if plog_in is not None:
                for entry in plog_in.entries:
                    session.add(
                        NetworkKineticsPlog(
                            network_kinetics_id=network_kinetics.id,
                            pressure_bar=entry.pressure_bar,
                            entry_index=entry.entry_index,
                            a=entry.a,
                            a_units=entry.a_units,
                            n=entry.n,
                            ea_kj_mol=entry.ea_kj_mol,
                        )
                    )

        persist_network_declarations(
            session,
            solve=solve,
            solve_in=solve_in,
            state_key_to_row=state_key_to_row,
            channel_key_to_row=channel_key_to_row,
            fit_rows=fit_rows,
            determinations=determinations,
        )
        warning_sink.extend(persist_fit_errors(session, fit_rows=fit_rows, validation=solve_in.validation))
        session.flush()

    note_calculation_keys(session, calculation_key_to_id)
    note_anchor(session, "", SubmissionRecordType.network, network.id)
    apply_review_policy(
        session,
        targets=current_conformer_group_targets(session, review_targets),
        policy=review_policy,
        created_by=created_by,
    )

    return network
