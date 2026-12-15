"""Code-defined rubrics for the deterministic trust evaluator.

This module is intentionally small: a check-runner library plus the
first MVP rubric, ``computed_calculation``. Each rubric is a tuple
of :class:`EvidenceCheckSpec` rows whose ``runner`` is a pure function
over an already-loaded :class:`~app.db.models.calculation.Calculation`
graph.

Adding more rubrics (kinetics, thermo, statmech, transport, experimental)
should follow the same shape:

* declare a runner per check,
* assemble them into a :class:`EvidenceRubric`,
* register the rubric in :data:`RUBRICS` (at the foot of this module), under its
  stable name and its integer version, and route its record type to that name in
  :data:`RUBRIC_NAME_FOR_RECORD_TYPE`.

The registry is a :class:`~app.versioning.VersionRegistry`: a rubric is looked up by
``(name, version)``, ``version=None`` means the current one, and an unknown pair is
refused (:class:`~app.versioning.UnknownVersion`).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Optional

from app.db.models.calculation import Calculation
from app.db.models.common import (
    CalculationDependencyRole,
    CalculationType,
    CaptureModel,
    EnergyCorrectionSchemeKind,
    KineticsCalculationRole,
    KineticsModelKind,
    PstPrefactorSource,
    RateTreatment,
    ReactionRole,
    ScientificOriginKind,
    StatmechCalculationRole,
    StatmechTreatmentKind,
    ThermoCalculationRole,
    TransitionStateEntryStatus,
    TransportCalculationRole,
    ValidationStatus,
)
from app.db.models.energy_correction import EnergyCorrectionScheme
from app.db.models.kinetics import Kinetics
from app.db.models.statmech import Statmech
from app.db.models.thermo import Thermo
from app.db.models.transition_state import TransitionStateEntry
from app.db.models.transport import Transport
from app.services.evidence_basis import MIN_PATH_POINTS
from app.services.monatomic import natoms_are_all_one
from app.services.trust.models import (
    EvidenceCheckKind,
    EvidenceCheckSpec,
    EvidenceOutcome,
    EvidenceRubric,
    HardFailReason,
    TransitionStateScopedAssessmentOutcome,
    TransitionStateScopedAssessmentStatus,
    TransitionStateTrustContext,
    frequency_result_designates_its_reaction_coordinate,
)
from app.versioning import VersionRegistry

_TYPES_WITH_OUTPUT_GEOMETRY: frozenset[CalculationType] = frozenset(
    {CalculationType.opt, CalculationType.irc, CalculationType.path_search}
)
"""Calculation types expected to produce an output geometry.

``conf`` and ``sp`` calcs do not produce a separate output geometry (except the
``sp`` primary of a one-atom conformer, which carries the atom as its final
geometry -- see ``attach_calculation_output_geometries``; not expected of it
here, so the check stays not_applicable); ``freq`` reads back the input
geometry; ``scan`` produces a sample, not a single output.
"""

_TYPES_REQUIRING_GEOMETRY_VALIDATION: frozenset[CalculationType] = frozenset(
    {CalculationType.opt}
)
"""Calculation types where geometry validation is expected to be applicable.

The expected set is "opt or ts"; TS-ness is encoded via ownership
(``transition_state_entry_id``) rather than its own ``CalculationType``,
so we trigger geometry-validation checks for any ``opt`` calc regardless
of whether the owner is a species or a transition state.
"""

_TYPES_EXPECTED_TO_HAVE_PARENTS: frozenset[CalculationType] = frozenset(
    {
        CalculationType.freq,
        CalculationType.sp,
        CalculationType.irc,
        CalculationType.scan,
    }
)
"""Calculation types where an upstream parent calculation (opt → freq, opt → sp, …)
is expected. Used by ``calculation_dependencies_present_when_expected``.
"""


def _bool_outcome(passed: bool) -> EvidenceOutcome:
    """Return ``passed`` or ``missing`` from a boolean predicate."""
    return EvidenceOutcome.passed if passed else EvidenceOutcome.missing


def _check_calculation_has_owner(calc: Calculation) -> EvidenceOutcome:
    """Return passed when exactly one owner FK is populated.

    The DB ``one_owner`` constraint enforces this; the check restates
    it as positive evidence so the report explicitly lists "owner
    present" instead of silently assuming it.
    """
    has_species = calc.species_entry_id is not None
    has_ts = calc.transition_state_entry_id is not None
    return _bool_outcome(has_species ^ has_ts)


def _check_calculation_type_present(calc: Calculation) -> EvidenceOutcome:
    """Return passed when ``calculation.type`` is set."""
    return _bool_outcome(calc.type is not None)


def _check_level_of_theory_present(calc: Calculation) -> EvidenceOutcome:
    """Return passed when the calc resolves to a level_of_theory row."""
    return _bool_outcome(calc.lot_id is not None)


def _check_software_release_present(calc: Calculation) -> EvidenceOutcome:
    """Return passed when the calc resolves to a software_release row."""
    return _bool_outcome(calc.software_release_id is not None)


def _check_workflow_tool_release_present(calc: Calculation) -> EvidenceOutcome:
    """Return passed when the calc resolves to a workflow_tool_release row."""
    return _bool_outcome(calc.workflow_tool_release_id is not None)


def _check_input_geometry_present(calc: Calculation) -> EvidenceOutcome:
    """Return passed when at least one input geometry is linked."""
    return _bool_outcome(len(calc.input_geometries) >= 1)


def _check_output_geometry_present(calc: Calculation) -> EvidenceOutcome:
    """Return passed when an output geometry is present for geometry-producing types.

    Not applicable for ``sp``, ``freq``, ``scan``, ``conf`` calculations,
    because this check applies only when the calc
    type produces a geometry.
    """
    if calc.type not in _TYPES_WITH_OUTPUT_GEOMETRY:
        return EvidenceOutcome.not_applicable
    return _bool_outcome(len(calc.output_geometries) >= 1)


_RESULT_BLOCK_BY_TYPE: dict[CalculationType, str] = {
    CalculationType.sp: "sp_result",
    CalculationType.opt: "opt_result",
    CalculationType.freq: "freq_result",
    CalculationType.irc: "irc_result",
    CalculationType.scan: "scan_result",
    CalculationType.path_search: "path_search_result",
    CalculationType.composite: "composite_result",
}


def _check_result_block_present(calc: Calculation) -> EvidenceOutcome:
    """Return passed when the appropriate ``calc_*_result`` row is attached.

    ``conf`` calculations have no dedicated result block; the check
    returns ``not_applicable`` for that type rather than silently
    failing.
    """
    attr_name = _RESULT_BLOCK_BY_TYPE.get(calc.type)
    if attr_name is None:
        return EvidenceOutcome.not_applicable
    return _bool_outcome(getattr(calc, attr_name) is not None)


def calculation_hard_fail_reason(calc: Calculation) -> Optional[HardFailReason]:
    """The structural failure recorded against ``calc``, or ``None``.

    The one reason is broken custody: the latest integrity observation of an artifact is a break. The events table is
    append-only, so a restored object reads as a later ``verified`` observation and clears the failure. An automated
    geometry-validation ``fail`` is not a hard fail; it stays a ``warning`` outcome on the geometry checks.
    """
    if any(
        artifact.integrity_events and artifact.integrity_events[-1].finding.is_break
        for artifact in calc.artifacts
    ):
        return HardFailReason.artifact_integrity_failed
    return None


def _check_geometry_validation_present(calc: Calculation) -> EvidenceOutcome:
    """Return passed when geometry-validation evidence is attached for opt calcs.

    Not applicable for non-opt calculation types (§9.5).
    """
    if calc.type not in _TYPES_REQUIRING_GEOMETRY_VALIDATION:
        return EvidenceOutcome.not_applicable
    return _bool_outcome(calc.geometry_validation is not None)


def _check_geometry_validation_passed_or_warning(calc: Calculation) -> EvidenceOutcome:
    """Return passed/warning/not_applicable based on geometry-validation status.

    A ``warning`` row and a ``fail`` row both produce a warning outcome
    (advisory only, zero weight): ``fail`` is an automated heuristic
    mismatch, a curator-attention signal, not a hard fail (rubric v2).
    """
    if calc.geometry_validation is None:
        return EvidenceOutcome.not_applicable
    status = calc.geometry_validation.validation_status
    if status is ValidationStatus.passed:
        return EvidenceOutcome.passed
    # ``fail`` is an automated, heuristic mismatch: advisory (zero weight), visible, never a hard fail.
    return EvidenceOutcome.warning


def _check_scf_stability_present_if_claimed(calc: Calculation) -> EvidenceOutcome:
    """Return passed when SCF stability evidence is attached.

    Absence of a ``calc_scf_stability`` row means "not checked", per
    the model docstring — which counts as ``not_applicable``
    rather than ``missing``. Producers that *do* attach a row get
    credit for the explicit declaration.
    """
    if calc.scf_stability is None:
        return EvidenceOutcome.not_applicable
    return EvidenceOutcome.passed


def _check_artifacts_present(calc: Calculation) -> EvidenceOutcome:
    """Return passed when at least one calculation_artifact is attached.

    **This check does not verify the bytes, and must not.** It asserts a
    claim about the *depositor* — this calculation retained its evidence
    — and that claim is satisfied by the row. Whether the stored object
    still hashes to its digest is a claim about *TCKDB*, and the two are
    deliberately kept apart:

    * A rubric runner is contractually pure and free of I/O; the
      evaluator's determinism depends on it. Fetching from the object
      store here would make a trust grade a function of the network, so
      the same record would score differently on two consecutive reads.
    * Blending them would make TCKDB's own storage failure
      indistinguishable from a contributor who never uploaded a log. An
      operational fault would be reported as depositor incompleteness,
      and the corpus-level statistic "how many calculations retained
      their logs" would quietly track object-store health.

    Byte-level custody is answered instead by
    :attr:`~app.services.trust.models.HardFailReason.artifact_integrity_failed`,
    which reads recorded ``artifact_integrity_event`` rows — a database
    fact, evaluated in the same transaction as everything else here.
    """
    return _bool_outcome(len(calc.artifacts) >= 1)


def _check_parameters_parsed(calc: Calculation) -> EvidenceOutcome:
    """Return passed when ESS execution parameters are attached.

    Either an EAV row in ``calculation_parameter`` OR a populated
    ``parameters_json`` snapshot counts as "parameters parsed",
    matching the three-layer provenance design (vocab / EAV rows /
    JSONB snapshot).
    """
    if calc.parameters and len(calc.parameters) >= 1:
        return EvidenceOutcome.passed
    if calc.parameters_json:
        return EvidenceOutcome.passed
    return EvidenceOutcome.missing


def _calculation_is_single_atom(calc: Calculation) -> bool:
    """Whether every geometry this calculation ran on or reported is one atom.

    An atom has no geometry to optimise, so its single point has no ``opt``
    to depend on and no ``opt`` to be linked from a record. False when
    the calculation declares no geometry: absence is not evidence of an atom.
    """
    geometries = [
        link.geometry
        for link in (*calc.input_geometries, *calc.output_geometries)
    ]
    return natoms_are_all_one(geom.natoms for geom in geometries)


def _check_calculation_dependencies_present(calc: Calculation) -> EvidenceOutcome:
    """Return passed when an expected upstream parent dependency exists.

    Applies only to types where a parent is expected (freq depends on
    opt, sp depends on opt, …). ``opt`` and ``conf`` are not_applicable
    because they typically have no parent in this schema. So is the
    ``sp`` of a single atom: there is no optimisation for it to depend on.
    """
    if calc.type not in _TYPES_EXPECTED_TO_HAVE_PARENTS:
        return EvidenceOutcome.not_applicable
    if (
        calc.type is CalculationType.sp
        and not calc.child_dependencies
        and _calculation_is_single_atom(calc)
    ):
        return EvidenceOutcome.not_applicable
    # child_dependencies = rows where THIS calc is the child (i.e. has parents).
    return _bool_outcome(len(calc.child_dependencies) >= 1)


_ARRHENIUS_MODEL_KINDS: frozenset[KineticsModelKind] = frozenset(
    {
        KineticsModelKind.arrhenius,
        KineticsModelKind.modified_arrhenius,
    }
)

_KINETICS_STRONG_SOURCE_ROLES: frozenset[KineticsCalculationRole] = frozenset(
    {
        KineticsCalculationRole.reactant_energy,
        KineticsCalculationRole.product_energy,
        KineticsCalculationRole.ts_energy,
        KineticsCalculationRole.freq,
    }
)

_THERMO_STRONG_SOURCE_ROLES: frozenset[ThermoCalculationRole] = frozenset(
    {
        ThermoCalculationRole.opt,
        ThermoCalculationRole.freq,
        ThermoCalculationRole.sp,
        ThermoCalculationRole.composite,
    }
)

_NASA_COEFFICIENT_FIELDS: tuple[str, ...] = (
    "a1",
    "a2",
    "a3",
    "a4",
    "a5",
    "a6",
    "a7",
    "b1",
    "b2",
    "b3",
    "b4",
    "b5",
    "b6",
    "b7",
)


def _kinetics_sources_by_role(
    kinetics: Kinetics, role: KineticsCalculationRole
) -> list:
    """Return kinetics source-calculation links for ``role``."""
    return [link for link in kinetics.source_calculations if link.role is role]


def _kinetics_source_calculations(kinetics: Kinetics) -> list[Calculation]:
    """Return non-null linked source calculations for ``kinetics``."""
    return [
        link.calculation
        for link in kinetics.source_calculations
        if link.calculation is not None
    ]


def _reaction_participant_count(kinetics: Kinetics, role: ReactionRole) -> int:
    """Return the number of loaded reaction-entry structure participants by role."""
    reaction_entry = kinetics.reaction_entry
    if reaction_entry is None:
        return 0
    return sum(
        1
        for participant in reaction_entry.structure_participants
        if participant.role is role
    )


def _check_kinetics_reaction_entry_present(kinetics: Kinetics) -> EvidenceOutcome:
    """Return passed when the kinetics row is attached to a reaction_entry."""
    return _bool_outcome(
        kinetics.reaction_entry_id is not None and kinetics.reaction_entry is not None
    )


def _check_kinetics_model_present(kinetics: Kinetics) -> EvidenceOutcome:
    """Return passed when the kinetics model kind is set."""
    return _bool_outcome(kinetics.model_kind is not None)


def _check_arrhenius_parameters_complete(kinetics: Kinetics) -> EvidenceOutcome:
    """Return passed when Arrhenius-family scalar parameters are complete."""
    if kinetics.model_kind not in _ARRHENIUS_MODEL_KINDS:
        return EvidenceOutcome.not_applicable
    return _bool_outcome(
        kinetics.a is not None
        and kinetics.a_units is not None
        and kinetics.n is not None
        and kinetics.ea_kj_mol is not None
    )


def _check_arrhenius_units_present(kinetics: Kinetics) -> EvidenceOutcome:
    """Return passed when Arrhenius A units are populated for Arrhenius models."""
    if kinetics.model_kind not in _ARRHENIUS_MODEL_KINDS:
        return EvidenceOutcome.not_applicable
    return _bool_outcome(kinetics.a_units is not None)


def _check_temperature_range_present(kinetics: Kinetics) -> EvidenceOutcome:
    """Return passed when both temperature bounds are populated."""
    return _bool_outcome(kinetics.tmin_k is not None and kinetics.tmax_k is not None)


def _check_temperature_range_valid(kinetics: Kinetics) -> EvidenceOutcome:
    """Return passed when the populated temperature range is physically plausible.

    This graded (``optional``) check is the *only* owner of the upper
    temperature bound. The cap is an expectation, not a
    definition: shock-tube, detonation, plasma, and re-entry chemistry
    legitimately exceed it, so exceeding it lowers evidence completeness and is
    reported as a ``missing`` outcome in ``checks`` — it never hard-fails the
    record. The evaluator's ``invalid_temperature_range`` hard fail asserts
    only the definitional ``0 < tmin_k < tmax_k``.
    """
    if kinetics.tmin_k is None or kinetics.tmax_k is None:
        return EvidenceOutcome.not_applicable
    return _bool_outcome(0 < kinetics.tmin_k < kinetics.tmax_k <= 10_000)


def _check_source_calculations_present(kinetics: Kinetics) -> EvidenceOutcome:
    """Return passed when at least one kinetics_source_calculation row is linked."""
    return _bool_outcome(len(kinetics.source_calculations) >= 1)


def _is_barrierless(kinetics: Kinetics) -> bool:
    """Whether the record is a rate with no saddle point: it states a barrierless treatment."""
    return kinetics.barrierless_treatment is not None


def _check_ts_energy_source_present(kinetics: Kinetics) -> EvidenceOutcome:
    """Return passed when a TS energy source calculation is linked; a rate with no saddle point has none to link."""
    if _is_barrierless(kinetics):
        return EvidenceOutcome.not_applicable
    return _bool_outcome(
        len(_kinetics_sources_by_role(kinetics, KineticsCalculationRole.ts_energy)) >= 1
    )


def _check_reactant_energy_sources_present(kinetics: Kinetics) -> EvidenceOutcome:
    """Return passed when reactant-energy sources cover the loaded reactants."""
    expected = _reaction_participant_count(kinetics, ReactionRole.reactant)
    if expected == 0:
        return EvidenceOutcome.not_applicable
    actual = len(
        _kinetics_sources_by_role(kinetics, KineticsCalculationRole.reactant_energy)
    )
    return _bool_outcome(actual >= expected)


def _check_product_energy_sources_present(kinetics: Kinetics) -> EvidenceOutcome:
    """Return passed when product-energy sources cover the loaded products."""
    expected = _reaction_participant_count(kinetics, ReactionRole.product)
    if expected == 0:
        return EvidenceOutcome.not_applicable
    actual = len(
        _kinetics_sources_by_role(kinetics, KineticsCalculationRole.product_energy)
    )
    return _bool_outcome(actual >= expected)


def _check_frequency_source_present(kinetics: Kinetics) -> EvidenceOutcome:
    """Return passed when a frequency source calculation is linked; not applicable with no saddle point."""
    if _is_barrierless(kinetics):
        return EvidenceOutcome.not_applicable
    return _bool_outcome(
        len(_kinetics_sources_by_role(kinetics, KineticsCalculationRole.freq)) >= 1
    )


def _check_master_equation_or_fit_source_present_if_applicable(
    kinetics: Kinetics,
) -> EvidenceOutcome:
    """Return passed for explicit master-equation or fit-source evidence.

    The current schema has only Arrhenius-family model kinds, so there is no
    deterministic way to infer that a master-equation or fit-source link is
    required. When either role is present, credit the evidence; otherwise skip.
    """
    has_source = any(
        link.role
        in {
            KineticsCalculationRole.master_equation,
            KineticsCalculationRole.fit_source,
        }
        for link in kinetics.source_calculations
    )
    return EvidenceOutcome.passed if has_source else EvidenceOutcome.not_applicable


def _check_source_calculation_lot_present(kinetics: Kinetics) -> EvidenceOutcome:
    """Return passed when all linked source calculations have a level of theory."""
    calcs = _kinetics_source_calculations(kinetics)
    if not calcs:
        return EvidenceOutcome.missing
    return _bool_outcome(all(calc.lot_id is not None for calc in calcs))


def _check_source_calculation_software_present(kinetics: Kinetics) -> EvidenceOutcome:
    """Return passed when all linked source calculations have software release metadata."""
    calcs = _kinetics_source_calculations(kinetics)
    if not calcs:
        return EvidenceOutcome.missing
    return _bool_outcome(all(calc.software_release_id is not None for calc in calcs))


def _check_workflow_tool_release_present_for_source_calculations(
    kinetics: Kinetics,
) -> EvidenceOutcome:
    """Return passed when kinetics or at least one source calc carries workflow-tool metadata."""
    if kinetics.workflow_tool_release_id is not None:
        return EvidenceOutcome.passed
    return _bool_outcome(
        any(
            calc.workflow_tool_release_id is not None
            for calc in _kinetics_source_calculations(kinetics)
        )
    )


def _check_source_calculation_artifacts_present(kinetics: Kinetics) -> EvidenceOutcome:
    """Return passed when at least one linked source calculation retains artifacts."""
    return _bool_outcome(
        any(
            len(calc.artifacts) >= 1 for calc in _kinetics_source_calculations(kinetics)
        )
    )


def _check_source_calculation_result_blocks_present(
    kinetics: Kinetics,
) -> EvidenceOutcome:
    """Return passed when every linked source calculation has its expected result block."""
    calcs = _kinetics_source_calculations(kinetics)
    if not calcs:
        return EvidenceOutcome.missing
    return _bool_outcome(
        all(
            _check_result_block_present(calc) is EvidenceOutcome.passed
            for calc in calcs
        )
    )


# Edges whose child ran on the parent opt's geometry.
_GEOMETRY_PARENT_ROLES: frozenset[CalculationDependencyRole] = frozenset(
    {
        CalculationDependencyRole.single_point_on,
        CalculationDependencyRole.freq_on,
    }
)


# The one edge a scan's geometry is judged through.
_SCAN_GEOMETRY_PARENT_ROLES: frozenset[CalculationDependencyRole] = frozenset(
    {CalculationDependencyRole.scan_parent}
)


def _geometry_parents(
    calc: Calculation,
    roles: frozenset[CalculationDependencyRole] = _GEOMETRY_PARENT_ROLES,
) -> list[Calculation]:
    """The parents of ``calc``'s own edges with a role in ``roles``."""
    return [
        dep.parent_calculation
        for dep in calc.child_dependencies
        if dep.dependency_role in roles
    ]


def _source_geometry_opts(
    calcs: Iterable[Calculation], *, follow_scan_parent: bool = False
) -> list[Calculation | None]:
    """For each source that can carry geometry validation, the same-species opt it ran on, else None.

    A source resolves to itself when it is an opt, else to the parent of its own freq_on or single_point_on
    edge; with ``follow_scan_parent`` a scan resolves to the parent of its own scan_parent edge instead.
    Transition-state-owned, single-atom and composite sources, and sources on a composite parent,
    cannot be validated by construction and are left out.
    """
    resolved: list[Calculation | None] = []
    for calc in calcs:
        if (
            calc.transition_state_entry_id is not None
            or calc.type is CalculationType.composite
            or _calculation_is_single_atom(calc)
        ):
            continue
        parent_roles = (
            _SCAN_GEOMETRY_PARENT_ROLES
            if follow_scan_parent and calc.type is CalculationType.scan
            else _GEOMETRY_PARENT_ROLES
        )
        parents = _geometry_parents(calc, parent_roles)
        if any(parent.type is CalculationType.composite for parent in parents):
            continue
        if calc.type is CalculationType.opt:
            resolved.append(calc)
            continue
        resolved.append(
            next(
                (
                    parent
                    for parent in parents
                    if parent.type is CalculationType.opt
                    and parent.transition_state_entry_id is None
                    and parent.species_entry_id == calc.species_entry_id
                ),
                None,
            )
        )
    return resolved


def _source_geometry_present(opts: list[Calculation | None]) -> EvidenceOutcome:
    """Return passed when every checkable source rests on an opt that carries geometry validation."""
    # A checkable source that reaches no opt counts as missing, so withholding a parent never raises the score.
    if not opts:
        return EvidenceOutcome.not_applicable
    return _bool_outcome(
        all(opt is not None and opt.geometry_validation is not None for opt in opts)
    )


def _source_geometry_not_failed(opts: list[Calculation | None]) -> EvidenceOutcome:
    """Return passed/warning based on geometry-validation status of the opts the source calcs ran on."""
    validations = [
        opt.geometry_validation
        for opt in opts
        if opt is not None and opt.geometry_validation is not None
    ]
    if not validations:
        return EvidenceOutcome.not_applicable
    if any(
        validation.validation_status
        in (ValidationStatus.warning, ValidationStatus.fail)
        for validation in validations
    ):
        # ``fail`` is an automated heuristic mismatch: advisory, never a hard fail (rubric v2).
        return EvidenceOutcome.warning
    return EvidenceOutcome.passed


def _kinetics_geometry_opts(kinetics: Kinetics) -> list[Calculation | None]:
    return _source_geometry_opts(
        link.calculation
        for link in kinetics.source_calculations
        if link.role in _KINETICS_STRONG_SOURCE_ROLES and link.calculation is not None
    )


def _check_geometry_validation_present_for_source_calculations(
    kinetics: Kinetics,
) -> EvidenceOutcome:
    """Return passed when every checkable strong source rests on an opt that carries geometry validation."""
    return _source_geometry_present(_kinetics_geometry_opts(kinetics))


def _check_geometry_validation_not_failed_for_source_calculations(
    kinetics: Kinetics,
) -> EvidenceOutcome:
    """Return passed/warning based on geometry-validation status of the opts the source calcs ran on."""
    return _source_geometry_not_failed(_kinetics_geometry_opts(kinetics))


def _check_irc_evidence_present(kinetics: Kinetics) -> EvidenceOutcome:
    """Return passed when explicit IRC evidence is linked or present on a source calc; not applicable with no saddle point."""
    if _is_barrierless(kinetics):
        return EvidenceOutcome.not_applicable
    if _kinetics_sources_by_role(kinetics, KineticsCalculationRole.irc):
        return EvidenceOutcome.passed
    return _bool_outcome(
        any(
            calc.irc_result is not None
            for calc in _kinetics_source_calculations(kinetics)
        )
    )


def _check_path_search_evidence_present(kinetics: Kinetics) -> EvidenceOutcome:
    """Return passed when a linked source calculation has path-search evidence; not applicable with no saddle point."""
    if _is_barrierless(kinetics):
        return EvidenceOutcome.not_applicable
    return _bool_outcome(
        any(
            calc.path_search_result is not None
            for calc in _kinetics_source_calculations(kinetics)
        )
    )


def _is_path_point(kinetics: Kinetics, link: object) -> bool:
    """Whether a source link is a point of the path: a frequency calculation of the adduct, alone on its side."""
    calc = link.calculation
    if link.role is not KineticsCalculationRole.reaction_path_point or calc is None:
        return False
    if calc.type is not CalculationType.freq or calc.species_entry_id is None:
        return False
    participants = kinetics.reaction_entry.structure_participants
    for participant in participants:
        if participant.species_entry_id != calc.species_entry_id:
            continue
        own = sum(1 for other in participants if other.role is participant.role)
        opposite = sum(1 for other in participants if other.role is not participant.role)
        return own == 1 and opposite > 1
    return False


def _barrierless_requirements_met(kinetics: Kinetics) -> bool:
    """Whether the loaded treatment, files and links hold what its method needs (the evidence basis's rule)."""
    treatment = kinetics.barrierless_treatment
    kinds = {artifact.kind.value for artifact in kinetics.artifacts}
    method = treatment.method
    if method is RateTreatment.vrc_tst:
        return (
            {"mess_input", "vrc_flux"} <= kinds
            and treatment.sampling_level_of_theory_id is not None
            and treatment.dynamical_correction_factor is not None
            and (treatment.correction_level_of_theory_id is not None or treatment.correction_none is True)
        )
    if method is RateTreatment.variational_tst_scan:
        points = {link.path_ordinal for link in kinetics.source_calculations if _is_path_point(kinetics, link)}
        return len(points) >= MIN_PATH_POINTS and treatment.path_coordinate_atom_1 is not None
    if method is RateTreatment.phase_space_theory:
        return (
            treatment.pst_potential_prefactor_au is not None and treatment.pst_potential_exponent is not None
        )
    if method is RateTreatment.capture:
        return (
            treatment.capture_model is not None
            and treatment.capture_polarizability_angstrom3 is not None
            and (treatment.capture_model is CaptureModel.langevin or treatment.capture_dipole_debye is not None)
        )
    return treatment.high_pressure_kinetics_id is not None


def _check_barrierless_method_requirements_met(kinetics: Kinetics) -> EvidenceOutcome:
    """Return passed when a rate with no saddle point has what its method needs; not applicable otherwise.

    A cited high-pressure-limit rate counts as present here; whether it is itself backed is the evidence basis's
    judgement, and approval waits for it.
    """
    if not _is_barrierless(kinetics):
        return EvidenceOutcome.not_applicable
    return _bool_outcome(_barrierless_requirements_met(kinetics))


def _check_barrierless_rate_rests_on_sampled_potential(kinetics: Kinetics) -> EvidenceOutcome:
    """Return warning when the rate rests on a model potential, not on a sampled or scanned one.

    Phase space theory and capture use a model potential. VRC-TST samples the surface and a scanned variational rate
    follows a computed path. An inverse Laplace transform uses no potential of its own: it takes its cited rate's.
    """
    if not _is_barrierless(kinetics):
        return EvidenceOutcome.not_applicable
    method = kinetics.barrierless_treatment.method
    if method is RateTreatment.inverse_laplace_transform:
        return EvidenceOutcome.not_applicable
    if method in (RateTreatment.phase_space_theory, RateTreatment.capture):
        return EvidenceOutcome.warning
    return EvidenceOutcome.passed


def _check_barrierless_potential_prefactor_estimated(kinetics: Kinetics) -> EvidenceOutcome:
    """Return warning when a phase-space-theory rate states its potential prefactor as estimated.

    A computed or literature prefactor passes; a rate of another method has none.
    """
    if not _is_barrierless(kinetics):
        return EvidenceOutcome.not_applicable
    treatment = kinetics.barrierless_treatment
    if treatment.method is not RateTreatment.phase_space_theory:
        return EvidenceOutcome.not_applicable
    return (
        EvidenceOutcome.warning
        if treatment.pst_prefactor_source is PstPrefactorSource.estimated
        else EvidenceOutcome.passed
    )


def _check_uncertainty_present(kinetics: Kinetics) -> EvidenceOutcome:
    """Return passed when at least one kinetics uncertainty field is populated."""
    has_a_uncertainty = (
        kinetics.a_uncertainty is not None and kinetics.a_uncertainty_kind is not None
    )
    return _bool_outcome(
        has_a_uncertainty
        or kinetics.n_uncertainty is not None
        or kinetics.ea_uncertainty_kj_mol is not None
    )


def _check_tunneling_metadata_present_if_claimed(kinetics: Kinetics) -> EvidenceOutcome:
    """Return passed when a declared tunneling model has a non-empty identifier."""
    if kinetics.tunneling_model is None:
        return EvidenceOutcome.not_applicable
    return _bool_outcome(bool(kinetics.tunneling_model.strip()))


def _thermo_sources_by_role(thermo: Thermo, role: ThermoCalculationRole) -> list:
    """Return thermo source-calculation links for ``role``."""
    return [link for link in thermo.source_calculations if link.role is role]


def _thermo_source_calculations(thermo: Thermo) -> list[Calculation]:
    """Return non-null linked source calculations for ``thermo``."""
    return [
        link.calculation
        for link in thermo.source_calculations
        if link.calculation is not None
    ]


def _thermo_source_calculations_for_roles(
    thermo: Thermo, roles: frozenset[ThermoCalculationRole]
) -> list[Calculation]:
    """Return non-null source calculations whose link role is in ``roles``."""
    return [
        link.calculation
        for link in thermo.source_calculations
        if link.role in roles and link.calculation is not None
    ]


def _thermo_has_scalar_representation(thermo: Thermo) -> bool:
    """Return True when scalar H298 and/or S298 values are populated."""
    return thermo.h298_kj_mol is not None or thermo.s298_j_mol_k is not None


def _thermo_has_nasa_representation(thermo: Thermo) -> bool:
    """Return True when a NASA row with all coefficient fields is attached."""
    nasa = thermo.nasa
    if nasa is None:
        return False
    return all(getattr(nasa, field) is not None for field in _NASA_COEFFICIENT_FIELDS)


def _thermo_has_point_representation(thermo: Thermo) -> bool:
    """Return True when at least one tabulated point carries a thermo value."""
    return any(
        point.cp_j_mol_k is not None
        or point.h_kj_mol is not None
        or point.s_j_mol_k is not None
        or point.g_kj_mol is not None
        for point in thermo.points
    )


def _thermo_has_nasa9_representation(thermo: Thermo) -> bool:
    """Return True when at least one NASA-9 polynomial interval is attached."""
    return bool(thermo.nasa9_intervals)


def _thermo_has_wilhoit_representation(thermo: Thermo) -> bool:
    """Return True when a Wilhoit heat-capacity form is attached."""
    return thermo.wilhoit is not None


def _thermo_has_any_representation(thermo: Thermo) -> bool:
    """Return True when scalar, NASA-7, point, NASA-9, or Wilhoit evidence exists."""
    return (
        _thermo_has_scalar_representation(thermo)
        or _thermo_has_nasa_representation(thermo)
        or _thermo_has_point_representation(thermo)
        or _thermo_has_nasa9_representation(thermo)
        or _thermo_has_wilhoit_representation(thermo)
    )


def _thermo_range_is_present(thermo: Thermo) -> bool:
    """Return True when a top-level, NASA-7, or NASA-9 temperature range exists.

    Wilhoit is a continuous form with no intrinsic piecewise range, so it only
    contributes a range via the top-level ``tmin_k``/``tmax_k`` bounds.
    """
    if thermo.tmin_k is not None or thermo.tmax_k is not None:
        return True
    if _thermo_has_nasa9_representation(thermo):
        return True
    nasa = thermo.nasa
    if nasa is None:
        return False
    return nasa.t_low is not None or nasa.t_mid is not None or nasa.t_high is not None


# Upper sanity bound for thermochemical temperature ranges. Set at the NASA
# Glenn (Gordon & McBride) maximum of 20,000 K: canonical NASA-9 fits use a
# 6,000-20,000 K high-temperature interval.
#
# This bound is an *expectation*, not a definition, so it lives only
# in this graded rubric. Exceeding it lowers evidence completeness; it never
# hard-fails. The evaluator asserts only the definitional 0 < low < high.
_MAX_THERMO_TEMPERATURE_K = 20_000


def _thermo_range_is_valid(thermo: Thermo) -> bool:
    """Return True when all populated thermo temperature ranges are plausible.

    "Plausible" includes the graded upper bound; see
    ``_MAX_THERMO_TEMPERATURE_K``. Definitional validity (positive, ordered) is
    asserted separately by the evaluator's hard-fail path.
    """
    if thermo.tmin_k is not None or thermo.tmax_k is not None:
        if thermo.tmin_k is None or thermo.tmax_k is None:
            return False
        if not (0 < thermo.tmin_k < thermo.tmax_k <= _MAX_THERMO_TEMPERATURE_K):
            return False

    for interval in thermo.nasa9_intervals:
        if not (
            0 < interval.t_min_k < interval.t_max_k <= _MAX_THERMO_TEMPERATURE_K
        ):
            return False

    nasa = thermo.nasa
    if nasa is None:
        return True
    if nasa.t_low is None and nasa.t_mid is None and nasa.t_high is None:
        return True
    if nasa.t_low is None or nasa.t_mid is None or nasa.t_high is None:
        return False
    return 0 < nasa.t_low < nasa.t_mid < nasa.t_high <= _MAX_THERMO_TEMPERATURE_K


def _check_thermo_species_entry_present(thermo: Thermo) -> EvidenceOutcome:
    """Return passed when the thermo row is attached to a species_entry."""
    return _bool_outcome(
        thermo.species_entry_id is not None and thermo.species_entry is not None
    )


def _check_thermo_origin_is_computed(thermo: Thermo) -> EvidenceOutcome:
    """Return passed when the thermo record declares computed origin."""
    return _bool_outcome(thermo.scientific_origin is ScientificOriginKind.computed)


def _check_thermo_model_present(thermo: Thermo) -> EvidenceOutcome:
    """Return passed when a deterministic thermo representation implies a model."""
    return _bool_outcome(_thermo_has_any_representation(thermo))


def _check_scalar_thermo_present(thermo: Thermo) -> EvidenceOutcome:
    """Return passed for scalar H298/S298 evidence, otherwise N/A if another model exists."""
    if _thermo_has_scalar_representation(thermo):
        return EvidenceOutcome.passed
    if _thermo_has_any_representation(thermo):
        return EvidenceOutcome.not_applicable
    return EvidenceOutcome.missing


def _check_nasa_coefficients_present(thermo: Thermo) -> EvidenceOutcome:
    """Return passed when an attached NASA row has complete coefficient blocks."""
    if thermo.nasa is None:
        return (
            EvidenceOutcome.not_applicable
            if _thermo_has_any_representation(thermo)
            else EvidenceOutcome.missing
        )
    return _bool_outcome(_thermo_has_nasa_representation(thermo))


def _check_thermo_points_present(thermo: Thermo) -> EvidenceOutcome:
    """Return passed when attached thermo points carry at least one value."""
    if thermo.points:
        return _bool_outcome(_thermo_has_point_representation(thermo))
    return (
        EvidenceOutcome.not_applicable
        if _thermo_has_any_representation(thermo)
        else EvidenceOutcome.missing
    )


def _check_at_least_one_thermo_representation_present(
    thermo: Thermo,
) -> EvidenceOutcome:
    """Return passed when scalar, NASA-7, point, NASA-9, or Wilhoit evidence exists."""
    return _bool_outcome(_thermo_has_any_representation(thermo))


def _check_temperature_range_present_if_applicable(thermo: Thermo) -> EvidenceOutcome:
    """Return passed for range-bearing thermo representations when bounds exist.

    NASA-7, NASA-9, and top-level bounds carry an intrinsic temperature range;
    Wilhoit and pure-scalar/point records without top-level bounds do not, so the
    check is not applicable for them.
    """
    if (
        thermo.nasa is None
        and not _thermo_has_nasa9_representation(thermo)
        and thermo.tmin_k is None
        and thermo.tmax_k is None
    ):
        return EvidenceOutcome.not_applicable
    return _bool_outcome(_thermo_range_is_present(thermo))


def _check_thermo_temperature_range_valid(thermo: Thermo) -> EvidenceOutcome:
    """Return passed when a populated thermo temperature range is valid."""
    if not _thermo_range_is_present(thermo):
        return EvidenceOutcome.not_applicable
    return _bool_outcome(_thermo_range_is_valid(thermo))


def _check_thermo_source_calculations_present(thermo: Thermo) -> EvidenceOutcome:
    """Return passed when at least one thermo_source_calculation row is linked."""
    return _bool_outcome(len(thermo.source_calculations) >= 1)


def _check_opt_source_present(thermo: Thermo) -> EvidenceOutcome:
    """Return passed when an opt source calculation is linked.

    Not applicable when every linked source calculation is a single atom's:
    an atom has no optimisation to link.
    """
    if _thermo_sources_by_role(thermo, ThermoCalculationRole.opt):
        return EvidenceOutcome.passed
    sources = _thermo_source_calculations(thermo)
    if sources and all(_calculation_is_single_atom(calc) for calc in sources):
        return EvidenceOutcome.not_applicable
    return EvidenceOutcome.missing


def _check_freq_source_present(thermo: Thermo) -> EvidenceOutcome:
    """Return passed when a frequency source calculation is linked."""
    return _bool_outcome(
        len(_thermo_sources_by_role(thermo, ThermoCalculationRole.freq)) >= 1
    )


def _check_sp_or_composite_source_present_if_applicable(
    thermo: Thermo,
) -> EvidenceOutcome:
    """Return passed when SP/composite source evidence is linked.

    The current schema cannot distinguish pure empirical/scalar import paths from
    SP-derived computed thermo. Treat the check as applicable for computed rows.
    """
    return _bool_outcome(
        len(_thermo_sources_by_role(thermo, ThermoCalculationRole.sp))
        + len(_thermo_sources_by_role(thermo, ThermoCalculationRole.composite))
        >= 1
    )


def _check_thermo_source_calculation_lot_present(thermo: Thermo) -> EvidenceOutcome:
    """Return passed when all linked source calculations have a level of theory."""
    calcs = _thermo_source_calculations(thermo)
    if not calcs:
        return EvidenceOutcome.missing
    return _bool_outcome(all(calc.lot_id is not None for calc in calcs))


def _check_thermo_source_calculation_software_present(
    thermo: Thermo,
) -> EvidenceOutcome:
    """Return passed when all linked source calculations have software metadata."""
    calcs = _thermo_source_calculations(thermo)
    if not calcs:
        return EvidenceOutcome.missing
    return _bool_outcome(all(calc.software_release_id is not None for calc in calcs))


def _check_thermo_source_calculation_workflow_tool_present(
    thermo: Thermo,
) -> EvidenceOutcome:
    """Return passed when thermo or one source calc carries workflow-tool metadata."""
    if thermo.workflow_tool_release_id is not None:
        return EvidenceOutcome.passed
    return _bool_outcome(
        any(
            calc.workflow_tool_release_id is not None
            for calc in _thermo_source_calculations(thermo)
        )
    )


def _check_thermo_source_calculation_artifacts_present(
    thermo: Thermo,
) -> EvidenceOutcome:
    """Return passed when at least one linked source calculation retains artifacts."""
    return _bool_outcome(
        any(len(calc.artifacts) >= 1 for calc in _thermo_source_calculations(thermo))
    )


def _check_thermo_source_calculation_result_blocks_present(
    thermo: Thermo,
) -> EvidenceOutcome:
    """Return passed when every linked source calculation has its expected result block."""
    calcs = _thermo_source_calculations(thermo)
    if not calcs:
        return EvidenceOutcome.missing
    return _bool_outcome(
        all(
            _check_result_block_present(calc) is EvidenceOutcome.passed
            for calc in calcs
        )
    )


def _check_source_calculation_has_non_hard_failed_evidence(
    thermo: Thermo,
) -> EvidenceOutcome:
    """Return passed when linked source calculations avoid deterministic hard-fail signals."""
    calcs = _thermo_source_calculations(thermo)
    if not calcs:
        return EvidenceOutcome.missing
    return _bool_outcome(
        all(
            calculation_hard_fail_reason(calc) is None
            for calc in calcs
        )
    )


def _thermo_geometry_opts(thermo: Thermo) -> list[Calculation | None]:
    return _source_geometry_opts(
        _thermo_source_calculations_for_roles(thermo, _THERMO_STRONG_SOURCE_ROLES)
    )


def _check_thermo_geometry_validation_present_for_source_calculations(
    thermo: Thermo,
) -> EvidenceOutcome:
    """Return passed when every checkable strong source rests on an opt that carries geometry validation."""
    return _source_geometry_present(_thermo_geometry_opts(thermo))


def _check_thermo_geometry_validation_not_failed_for_source_calculations(
    thermo: Thermo,
) -> EvidenceOutcome:
    """Return passed/warning based on geometry-validation status of the opts the source calcs ran on."""
    return _source_geometry_not_failed(_thermo_geometry_opts(thermo))


def _check_statmech_present(thermo: Thermo) -> EvidenceOutcome:
    """Skip statmech linkage until a thermo-to-statmech relationship exists."""
    return EvidenceOutcome.not_applicable


def _check_frequency_scale_factor_present_if_applicable(
    thermo: Thermo,
) -> EvidenceOutcome:
    """Require a frequency scale factor only when a frequency source is linked.

    The current thermo schema has no direct scale-factor relationship, so the
    linked frequency role makes this check applicable but currently missing.
    """
    if not _thermo_sources_by_role(thermo, ThermoCalculationRole.freq):
        return EvidenceOutcome.not_applicable
    return EvidenceOutcome.missing


def _check_thermo_uncertainty_present(thermo: Thermo) -> EvidenceOutcome:
    """Return passed when at least one scalar uncertainty field is populated."""
    return _bool_outcome(
        thermo.h298_uncertainty_kj_mol is not None
        or thermo.s298_uncertainty_j_mol_k is not None
    )


# Kinds whose parameters are the output of a program's own build-level
# numerics (integration grid, SCF thresholds, basis-set definition) and are
# therefore release-specific. ``atom_hf`` / ``atom_thermal`` / ``soc`` are
# physical or reference constants -- not a program's output -- so the software axis does not
# apply to them, and neither does ``isodesmic`` / ``other``, which this
# rubric does not attempt to classify.
_SOFTWARE_SCOPED_CORRECTION_SCHEME_KINDS: frozenset[EnergyCorrectionSchemeKind] = (
    frozenset(
        {
            EnergyCorrectionSchemeKind.atom_energy,
            EnergyCorrectionSchemeKind.bac_petersson,
            EnergyCorrectionSchemeKind.bac_melius,
        }
    )
)


def _thermo_cited_correction_schemes(thermo: Thermo) -> list[EnergyCorrectionScheme]:
    """Return the distinct correction schemes cited by ``thermo``, if any.

    ``applied_energy_correction`` targets a species entry
    (``target_species_entry_id``), not a specific thermo row -- a
    correction is applied at the species level and every thermo record for
    that species entry shares it. Rows sourced from a frequency scale factor rather than a
    correction scheme (``scheme_id IS NULL``) are excluded: this rubric
    axis is about scheme self-documentation, not frequency scaling.
    """
    schemes_by_id: dict[int, EnergyCorrectionScheme] = {}
    for applied in thermo.applied_energy_corrections:
        scheme = applied.scheme
        if scheme is not None:
            schemes_by_id[scheme.id] = scheme
    return list(schemes_by_id.values())


def _thermo_software_scoped_correction_schemes(
    thermo: Thermo,
) -> list[EnergyCorrectionScheme]:
    """Return cited schemes whose kind is software-scoped (see above)."""
    return [
        scheme
        for scheme in _thermo_cited_correction_schemes(thermo)
        if scheme.kind in _SOFTWARE_SCOPED_CORRECTION_SCHEME_KINDS
    ]


def _check_correction_scheme_software_release_present(
    thermo: Thermo,
) -> EvidenceOutcome:
    """A cited software-scoped correction scheme should carry its software release.

    A different axis from the existing source-calculation checks above:
    those ask whether a correction was *applied* to the record at all;
    this asks whether the *cited scheme itself* documents which program
    release computed its parameters. ``not_applicable`` -- never a vacuous pass -- when the record
    cites no scheme, or cites only constant-kind schemes for which the
    software axis does not apply.
    """
    schemes = _thermo_software_scoped_correction_schemes(thermo)
    if not schemes:
        return EvidenceOutcome.not_applicable
    return _bool_outcome(
        all(scheme.software_release_id is not None for scheme in schemes)
    )


def _check_correction_scheme_literature_present(thermo: Thermo) -> EvidenceOutcome:
    """A cited software-scoped correction scheme should carry its literature citation.

    Same applicability rule as
    :func:`_check_correction_scheme_software_release_present`:
    ``not_applicable`` when the record cites no scheme, or cites only
    constant-kind schemes.
    """
    schemes = _thermo_software_scoped_correction_schemes(thermo)
    if not schemes:
        return EvidenceOutcome.not_applicable
    return _bool_outcome(
        all(scheme.source_literature_id is not None for scheme in schemes)
    )


def _check_thermo_not_rejected_or_deprecated_if_applicable(
    thermo: Thermo,
) -> EvidenceOutcome:
    """Skip curator status checks until thermo-level review/deprecation is modeled."""
    return EvidenceOutcome.not_applicable


_STATMECH_STRONG_SOURCE_ROLES: frozenset[StatmechCalculationRole] = frozenset(
    {
        StatmechCalculationRole.opt,
        StatmechCalculationRole.freq,
        StatmechCalculationRole.scan,
    }
)

_TORSION_BEARING_STATMECH_TREATMENTS: frozenset[StatmechTreatmentKind] = frozenset(
    {
        StatmechTreatmentKind.rrho_1d,
        StatmechTreatmentKind.rrho_nd,
        StatmechTreatmentKind.rrho_1d_nd,
    }
)


def _statmech_sources_by_role(
    statmech: Statmech, role: StatmechCalculationRole
) -> list:
    """Return statmech source-calculation links for ``role``."""
    return [link for link in statmech.source_calculations if link.role is role]


def _statmech_source_calculations(statmech: Statmech) -> list[Calculation]:
    """Return non-null linked source calculations for ``statmech``."""
    return [
        link.calculation
        for link in statmech.source_calculations
        if link.calculation is not None
    ]


def _statmech_source_calculations_for_roles(
    statmech: Statmech, roles: frozenset[StatmechCalculationRole]
) -> list[Calculation]:
    """Return non-null source calculations whose link role is in ``roles``."""
    return [
        link.calculation
        for link in statmech.source_calculations
        if link.role in roles and link.calculation is not None
    ]


def _statmech_has_torsion_treatment(statmech: Statmech) -> bool:
    """Return True when a rotor-aware treatment or a torsion the producer did not reject implies internal rotors."""
    return statmech.statmech_treatment in _TORSION_BEARING_STATMECH_TREATMENTS or any(
        torsion.invalidated_reason is None for torsion in statmech.torsions
    )


def _check_statmech_species_entry_present(statmech: Statmech) -> EvidenceOutcome:
    """Return passed when the statmech row is attached to a species_entry."""
    return _bool_outcome(
        statmech.species_entry_id is not None and statmech.species_entry is not None
    )


def _check_statmech_transition_state_entry_present(statmech: Statmech) -> EvidenceOutcome:
    """Return passed when the statmech row is attached to a transition_state_entry."""
    return _bool_outcome(
        statmech.transition_state_entry_id is not None
        and statmech.transition_state_entry is not None
    )


def _check_statmech_origin_is_computed(statmech: Statmech) -> EvidenceOutcome:
    """Return passed when the statmech record declares computed origin."""
    return _bool_outcome(statmech.scientific_origin is ScientificOriginKind.computed)


def _check_statmech_treatment_present(statmech: Statmech) -> EvidenceOutcome:
    """Return passed when the statmech treatment kind is set."""
    return _bool_outcome(statmech.statmech_treatment is not None)


def _check_rigid_rotor_kind_present(statmech: Statmech) -> EvidenceOutcome:
    """Return passed when rigid-rotor treatment is declared."""
    return _bool_outcome(statmech.rigid_rotor_kind is not None)


def _check_external_symmetry_present(statmech: Statmech) -> EvidenceOutcome:
    """Return passed when external symmetry is recorded and valid."""
    return _bool_outcome(
        statmech.external_symmetry is not None and statmech.external_symmetry >= 1
    )


def _check_point_group_present(statmech: Statmech) -> EvidenceOutcome:
    """Return passed when point group metadata is recorded."""
    return _bool_outcome(bool(statmech.point_group))


def _check_is_linear_present(statmech: Statmech) -> EvidenceOutcome:
    """Return passed when molecular linearity is explicitly recorded."""
    return _bool_outcome(statmech.is_linear is not None)


def _check_statmech_frequency_scale_factor_present_if_applicable(
    statmech: Statmech,
) -> EvidenceOutcome:
    """Require a frequency scale factor only when frequency evidence is linked."""
    if not _statmech_sources_by_role(statmech, StatmechCalculationRole.freq):
        return EvidenceOutcome.not_applicable
    return _bool_outcome(statmech.frequency_scale_factor_id is not None)


def _check_uses_projected_frequencies_recorded(
    statmech: Statmech,
) -> EvidenceOutcome:
    """Return passed when projected-frequency handling is explicitly recorded."""
    return _bool_outcome(statmech.uses_projected_frequencies is not None)


def _check_statmech_source_calculations_present(
    statmech: Statmech,
) -> EvidenceOutcome:
    """Return passed when at least one statmech_source_calculation row is linked."""
    return _bool_outcome(len(statmech.source_calculations) >= 1)


def _check_statmech_opt_source_present(statmech: Statmech) -> EvidenceOutcome:
    """Return passed when an opt source calculation is linked.

    Not applicable when every linked source calculation is a single atom's:
    an atom has no optimisation to link.
    """
    if _statmech_sources_by_role(statmech, StatmechCalculationRole.opt):
        return EvidenceOutcome.passed
    sources = _statmech_source_calculations(statmech)
    if sources and all(_calculation_is_single_atom(calc) for calc in sources):
        return EvidenceOutcome.not_applicable
    return EvidenceOutcome.missing


def _check_statmech_freq_source_present(statmech: Statmech) -> EvidenceOutcome:
    """Return passed when a frequency source calculation is linked."""
    return _bool_outcome(
        len(_statmech_sources_by_role(statmech, StatmechCalculationRole.freq)) >= 1
    )


def _check_statmech_sp_or_composite_source_present(
    statmech: Statmech,
) -> EvidenceOutcome:
    """Return passed when SP/composite supporting source evidence is linked."""
    return _bool_outcome(
        len(_statmech_sources_by_role(statmech, StatmechCalculationRole.sp))
        + len(_statmech_sources_by_role(statmech, StatmechCalculationRole.composite))
        >= 1
    )


def _check_scan_source_present_if_torsions_present(
    statmech: Statmech,
) -> EvidenceOutcome:
    """Return passed when statmech that treats internal rotors has scan source evidence."""
    if not _statmech_has_torsion_treatment(statmech):
        return EvidenceOutcome.not_applicable
    has_scan_link = (
        len(_statmech_sources_by_role(statmech, StatmechCalculationRole.scan)) >= 1
    )
    has_torsion_scan = any(
        torsion.source_scan_calculation_id is not None for torsion in statmech.torsions
    )
    return _bool_outcome(has_scan_link or has_torsion_scan)


def _check_statmech_source_calculation_lot_present(
    statmech: Statmech,
) -> EvidenceOutcome:
    """Return passed when all linked source calculations have a level of theory."""
    calcs = _statmech_source_calculations(statmech)
    if not calcs:
        return EvidenceOutcome.missing
    return _bool_outcome(all(calc.lot_id is not None for calc in calcs))


def _check_statmech_source_calculation_software_present(
    statmech: Statmech,
) -> EvidenceOutcome:
    """Return passed when all linked source calculations have software metadata."""
    calcs = _statmech_source_calculations(statmech)
    if not calcs:
        return EvidenceOutcome.missing
    return _bool_outcome(all(calc.software_release_id is not None for calc in calcs))


def _check_statmech_source_calculation_workflow_tool_present(
    statmech: Statmech,
) -> EvidenceOutcome:
    """Return passed when statmech or one source calc carries workflow-tool metadata."""
    if statmech.workflow_tool_release_id is not None:
        return EvidenceOutcome.passed
    return _bool_outcome(
        any(
            calc.workflow_tool_release_id is not None
            for calc in _statmech_source_calculations(statmech)
        )
    )


def _check_statmech_source_calculation_artifacts_present(
    statmech: Statmech,
) -> EvidenceOutcome:
    """Return passed when at least one linked source calculation retains artifacts."""
    return _bool_outcome(
        any(
            len(calc.artifacts) >= 1 for calc in _statmech_source_calculations(statmech)
        )
    )


def _check_statmech_source_calculation_result_blocks_present(
    statmech: Statmech,
) -> EvidenceOutcome:
    """Return passed when every linked source calculation has its expected result block."""
    calcs = _statmech_source_calculations(statmech)
    if not calcs:
        return EvidenceOutcome.missing
    return _bool_outcome(
        all(
            _check_result_block_present(calc) is EvidenceOutcome.passed
            for calc in calcs
        )
    )


def _check_statmech_source_calculation_has_non_hard_failed_evidence(
    statmech: Statmech,
) -> EvidenceOutcome:
    """Return passed when linked source calculations avoid deterministic hard-fail signals."""
    calcs = _statmech_source_calculations(statmech)
    if not calcs:
        return EvidenceOutcome.missing
    return _bool_outcome(
        all(
            calculation_hard_fail_reason(calc) is None
            for calc in calcs
        )
    )


def _statmech_is_ts_owned(statmech: Statmech) -> bool:
    """Whether a transition-state entry, not a species entry, owns the record."""
    return statmech.species_entry_id is None and statmech.transition_state_entry_id is not None


def _statmech_geometry_opts(statmech: Statmech) -> list[Calculation | None]:
    calcs = _statmech_source_calculations_for_roles(statmech, _STATMECH_STRONG_SOURCE_ROLES)
    # A transition-state-owned record judges each source on itself.
    if _statmech_is_ts_owned(statmech):
        return [*calcs]
    return _source_geometry_opts(calcs, follow_scan_parent=True)


def _check_statmech_geometry_validation_present_for_source_calculations(
    statmech: Statmech,
) -> EvidenceOutcome:
    """Return passed when every checkable strong source rests on an opt that carries geometry validation."""
    return _source_geometry_present(_statmech_geometry_opts(statmech))


def _check_statmech_geometry_validation_not_failed_for_source_calculations(
    statmech: Statmech,
) -> EvidenceOutcome:
    """Return passed/warning based on geometry-validation status of the opts the source calcs ran on."""
    return _source_geometry_not_failed(_statmech_geometry_opts(statmech))


def _check_torsions_recorded_if_hindered_rotor_treatment(
    statmech: Statmech,
) -> EvidenceOutcome:
    """Return passed when torsion-bearing treatments include torsion rows."""
    if statmech.statmech_treatment not in _TORSION_BEARING_STATMECH_TREATMENTS:
        return EvidenceOutcome.not_applicable
    return _bool_outcome(len(statmech.torsions) >= 1)


def _check_torsion_definitions_present(statmech: Statmech) -> EvidenceOutcome:
    """Return passed when recorded torsions include at least one coordinate."""
    if not _statmech_has_torsion_treatment(statmech):
        return EvidenceOutcome.not_applicable
    return _bool_outcome(
        len(statmech.torsions) >= 1
        and all(len(torsion.coordinates) >= 1 for torsion in statmech.torsions)
    )


def _check_torsion_symmetry_recorded(statmech: Statmech) -> EvidenceOutcome:
    """Return passed when recorded torsions include valid symmetry numbers."""
    if not _statmech_has_torsion_treatment(statmech):
        return EvidenceOutcome.not_applicable
    return _bool_outcome(
        len(statmech.torsions) >= 1
        and all(
            torsion.symmetry_number is not None and torsion.symmetry_number >= 1
            for torsion in statmech.torsions
        )
    )


def _check_statmech_not_rejected_or_deprecated_if_applicable(
    statmech: Statmech,
) -> EvidenceOutcome:
    """Skip curator status checks until statmech-level review/deprecation is modeled."""
    return EvidenceOutcome.not_applicable


_TRANSPORT_STRONG_SOURCE_ROLES: frozenset[TransportCalculationRole] = frozenset(
    {
        TransportCalculationRole.full_transport,
        TransportCalculationRole.dipole,
        TransportCalculationRole.polarizability,
        TransportCalculationRole.supporting_geometry,
    }
)


def _transport_sources_by_role(
    transport: Transport, role: TransportCalculationRole
) -> list:
    """Return transport source-calculation links for ``role``."""
    return [link for link in transport.source_calculations if link.role is role]


def _transport_source_calculations(transport: Transport) -> list[Calculation]:
    """Return non-null linked source calculations for ``transport``."""
    return [
        link.calculation
        for link in transport.source_calculations
        if link.calculation is not None
    ]


def _transport_source_calculations_for_roles(
    transport: Transport, roles: frozenset[TransportCalculationRole]
) -> list[Calculation]:
    """Return non-null source calculations whose link role is in ``roles``."""
    return [
        link.calculation
        for link in transport.source_calculations
        if link.role in roles and link.calculation is not None
    ]


def _transport_has_lj_pair(transport: Transport) -> bool:
    """Return True when both Lennard-Jones parameters are populated."""
    return transport.sigma_angstrom is not None and transport.epsilon_over_k_k is not None


def _transport_has_partial_lj_pair(transport: Transport) -> bool:
    """Return True when exactly one Lennard-Jones parameter is populated."""
    return (transport.sigma_angstrom is None) != (transport.epsilon_over_k_k is None)


def _transport_has_any_property(transport: Transport) -> bool:
    """Return True when at least one structured transport property is populated."""
    return (
        transport.sigma_angstrom is not None
        or transport.epsilon_over_k_k is not None
        or transport.dipole_debye is not None
        or transport.polarizability_angstrom3 is not None
        or transport.rotational_relaxation is not None
    )


def _check_transport_species_entry_present(transport: Transport) -> EvidenceOutcome:
    """Return passed when the transport row is attached to a species_entry."""
    return _bool_outcome(
        transport.species_entry_id is not None and transport.species_entry is not None
    )


def _check_transport_origin_is_computed(transport: Transport) -> EvidenceOutcome:
    """Return passed when the transport record declares computed origin."""
    return _bool_outcome(transport.scientific_origin is ScientificOriginKind.computed)


def _check_lj_pair_present_if_applicable(transport: Transport) -> EvidenceOutcome:
    """Return passed when an LJ representation is complete, or skip for non-LJ rows."""
    if _transport_has_lj_pair(transport):
        return EvidenceOutcome.passed
    if _transport_has_partial_lj_pair(transport):
        return EvidenceOutcome.missing
    return EvidenceOutcome.not_applicable


def _check_sigma_present(transport: Transport) -> EvidenceOutcome:
    """Return passed when sigma is populated for an LJ representation."""
    if transport.epsilon_over_k_k is None and transport.sigma_angstrom is None:
        return EvidenceOutcome.not_applicable
    return _bool_outcome(transport.sigma_angstrom is not None)


def _check_epsilon_present(transport: Transport) -> EvidenceOutcome:
    """Return passed when epsilon/k is populated for an LJ representation."""
    if transport.epsilon_over_k_k is None and transport.sigma_angstrom is None:
        return EvidenceOutcome.not_applicable
    return _bool_outcome(transport.epsilon_over_k_k is not None)


def _check_sigma_epsilon_pair_consistent(transport: Transport) -> EvidenceOutcome:
    """Return passed when sigma and epsilon are both present or both absent."""
    return _bool_outcome(not _transport_has_partial_lj_pair(transport))


def _check_dipole_present(transport: Transport) -> EvidenceOutcome:
    """Return passed when dipole evidence is populated, otherwise skip if absent."""
    return (
        EvidenceOutcome.passed
        if transport.dipole_debye is not None
        else EvidenceOutcome.not_applicable
    )


def _check_polarizability_present(transport: Transport) -> EvidenceOutcome:
    """Return passed when polarizability evidence is populated, otherwise skip if absent."""
    return (
        EvidenceOutcome.passed
        if transport.polarizability_angstrom3 is not None
        else EvidenceOutcome.not_applicable
    )


def _check_rotational_relaxation_present(transport: Transport) -> EvidenceOutcome:
    """Return passed when rotational-relaxation evidence is populated, otherwise skip if absent."""
    return (
        EvidenceOutcome.passed
        if transport.rotational_relaxation is not None
        else EvidenceOutcome.not_applicable
    )


def _check_transport_property_present(transport: Transport) -> EvidenceOutcome:
    """Return passed when at least one structured transport property exists."""
    return _bool_outcome(_transport_has_any_property(transport))


def _check_transport_model_present(transport: Transport) -> EvidenceOutcome:
    """Return passed when a structured transport representation exists."""
    return _bool_outcome(_transport_has_any_property(transport))


def _check_transport_source_calculations_present(
    transport: Transport,
) -> EvidenceOutcome:
    """Return passed when at least one transport_source_calculation row is linked."""
    return _bool_outcome(len(transport.source_calculations) >= 1)


def _check_full_transport_source_present(transport: Transport) -> EvidenceOutcome:
    """Return passed when a full-transport source calculation is linked."""
    return _bool_outcome(
        len(
            _transport_sources_by_role(
                transport, TransportCalculationRole.full_transport
            )
        )
        >= 1
    )


def _check_dipole_source_present_if_dipole_present(
    transport: Transport,
) -> EvidenceOutcome:
    """Return passed when populated dipole evidence has a dipole source role."""
    if transport.dipole_debye is None:
        return EvidenceOutcome.not_applicable
    return _bool_outcome(
        len(_transport_sources_by_role(transport, TransportCalculationRole.dipole))
        >= 1
    )


def _check_polarizability_source_present_if_polarizability_present(
    transport: Transport,
) -> EvidenceOutcome:
    """Return passed when populated polarizability evidence has a polarizability source role."""
    if transport.polarizability_angstrom3 is None:
        return EvidenceOutcome.not_applicable
    return _bool_outcome(
        len(
            _transport_sources_by_role(
                transport, TransportCalculationRole.polarizability
            )
        )
        >= 1
    )


def _check_supporting_geometry_source_present(
    transport: Transport,
) -> EvidenceOutcome:
    """Return passed when a supporting-geometry source calculation is linked."""
    return _bool_outcome(
        len(
            _transport_sources_by_role(
                transport, TransportCalculationRole.supporting_geometry
            )
        )
        >= 1
    )


def _check_transport_source_calculation_lot_present(
    transport: Transport,
) -> EvidenceOutcome:
    """Return passed when all linked source calculations have a level of theory."""
    calcs = _transport_source_calculations(transport)
    if not calcs:
        return EvidenceOutcome.missing
    return _bool_outcome(all(calc.lot_id is not None for calc in calcs))


def _check_transport_source_calculation_software_present(
    transport: Transport,
) -> EvidenceOutcome:
    """Return passed when all linked source calculations have software metadata."""
    calcs = _transport_source_calculations(transport)
    if not calcs:
        return EvidenceOutcome.missing
    return _bool_outcome(all(calc.software_release_id is not None for calc in calcs))


def _check_transport_source_calculation_workflow_tool_present(
    transport: Transport,
) -> EvidenceOutcome:
    """Return passed when transport or one source calc carries workflow-tool metadata."""
    if transport.workflow_tool_release_id is not None:
        return EvidenceOutcome.passed
    return _bool_outcome(
        any(
            calc.workflow_tool_release_id is not None
            for calc in _transport_source_calculations(transport)
        )
    )


def _check_transport_source_calculation_artifacts_present(
    transport: Transport,
) -> EvidenceOutcome:
    """Return passed when at least one linked source calculation retains artifacts."""
    return _bool_outcome(
        any(len(calc.artifacts) >= 1 for calc in _transport_source_calculations(transport))
    )


def _check_transport_source_calculation_result_blocks_present(
    transport: Transport,
) -> EvidenceOutcome:
    """Return passed when every linked source calculation has its expected result block."""
    calcs = _transport_source_calculations(transport)
    if not calcs:
        return EvidenceOutcome.missing
    return _bool_outcome(
        all(
            _check_result_block_present(calc) is EvidenceOutcome.passed
            for calc in calcs
        )
    )


def _check_transport_source_calculation_has_non_hard_failed_evidence(
    transport: Transport,
) -> EvidenceOutcome:
    """Return passed when linked source calculations avoid deterministic hard-fail signals."""
    calcs = _transport_source_calculations(transport)
    if not calcs:
        return EvidenceOutcome.missing
    return _bool_outcome(
        all(
            calculation_hard_fail_reason(calc) is None
            for calc in calcs
        )
    )


def _transport_geometry_opts(transport: Transport) -> list[Calculation | None]:
    return _source_geometry_opts(
        _transport_source_calculations_for_roles(transport, _TRANSPORT_STRONG_SOURCE_ROLES)
    )


def _check_transport_geometry_validation_present_for_source_calculations(
    transport: Transport,
) -> EvidenceOutcome:
    """Return passed when every checkable strong source rests on an opt that carries geometry validation."""
    return _source_geometry_present(_transport_geometry_opts(transport))


def _check_transport_geometry_validation_not_failed_for_source_calculations(
    transport: Transport,
) -> EvidenceOutcome:
    """Return passed/warning based on geometry-validation status of the opts the source calcs ran on."""
    return _source_geometry_not_failed(_transport_geometry_opts(transport))


def _check_transport_not_rejected_or_deprecated_if_applicable(
    transport: Transport,
) -> EvidenceOutcome:
    """Skip curator status checks until transport-level review/deprecation is modeled."""
    return EvidenceOutcome.not_applicable


# Rubric versions are not bumped for a change that only moves a check between
# passed/missing/not_applicable (three checks are not_applicable for a
# one-atom calculation): trust is computed on read, and the machine-review
# context_hash already folds in the per-check sets (context_adapter.py).
# Contract of the computed rubrics: an automated geometry-validation ``fail`` is advisory (a ``warning`` outcome on the
# geometry checks), not a hard fail, and the "non hard failed evidence" checks read the source calculation's own hard
# fail (broken artifact custody). A machine review stamped under a different version of a rubric reads stale and is
# re-planned, never rewritten.
COMPUTED_CALCULATION: EvidenceRubric = EvidenceRubric(
    name="computed_calculation",
    version=2,
    record_type="calculation",
    checks=(
        EvidenceCheckSpec(
            name="calculation_has_owner",
            kind=EvidenceCheckKind.required,
            explain="Calculation must be owned by exactly one species_entry or transition_state_entry.",
            runner=_check_calculation_has_owner,
        ),
        EvidenceCheckSpec(
            name="calculation_type_present",
            kind=EvidenceCheckKind.required,
            explain="Calculation.type must be set.",
            runner=_check_calculation_type_present,
        ),
        EvidenceCheckSpec(
            name="level_of_theory_present",
            kind=EvidenceCheckKind.required,
            explain="Calculation must resolve to a level_of_theory row.",
            runner=_check_level_of_theory_present,
        ),
        EvidenceCheckSpec(
            name="software_release_present",
            kind=EvidenceCheckKind.optional,
            explain="Calculation should declare which software_release produced it.",
            runner=_check_software_release_present,
        ),
        EvidenceCheckSpec(
            name="workflow_tool_release_present",
            kind=EvidenceCheckKind.optional,
            explain="Calculation should declare which workflow_tool_release orchestrated it.",
            runner=_check_workflow_tool_release_present,
        ),
        EvidenceCheckSpec(
            name="input_geometry_present",
            kind=EvidenceCheckKind.required,
            explain="At least one input geometry must be linked.",
            runner=_check_input_geometry_present,
        ),
        EvidenceCheckSpec(
            name="output_geometry_present",
            kind=EvidenceCheckKind.optional,
            explain="Geometry-producing calculation types should record an output geometry.",
            runner=_check_output_geometry_present,
        ),
        EvidenceCheckSpec(
            name="result_block_present",
            kind=EvidenceCheckKind.required,
            explain="Calculation must have the result block matching its type (sp/opt/freq/irc/scan/path_search).",
            runner=_check_result_block_present,
        ),
        EvidenceCheckSpec(
            name="geometry_validation_present",
            kind=EvidenceCheckKind.optional,
            explain="Opt calculations should carry geometry-validation evidence.",
            runner=_check_geometry_validation_present,
        ),
        EvidenceCheckSpec(
            name="geometry_validation_passed_or_warning",
            kind=EvidenceCheckKind.warning,
            explain="Geometry validation status is warning (advisory).",
            runner=_check_geometry_validation_passed_or_warning,
        ),
        EvidenceCheckSpec(
            name="scf_stability_present_if_claimed",
            kind=EvidenceCheckKind.optional,
            explain="SCF stability evidence should be attached when claimed.",
            runner=_check_scf_stability_present_if_claimed,
        ),
        EvidenceCheckSpec(
            name="artifacts_present",
            kind=EvidenceCheckKind.optional,
            explain="At least one calculation_artifact (log, input, ...) should be retained.",
            runner=_check_artifacts_present,
        ),
        EvidenceCheckSpec(
            name="parameters_parsed",
            kind=EvidenceCheckKind.optional,
            explain="ESS execution parameters should be parsed (EAV rows or JSONB snapshot).",
            runner=_check_parameters_parsed,
        ),
        EvidenceCheckSpec(
            name="calculation_dependencies_present_when_expected",
            kind=EvidenceCheckKind.optional,
            explain="Calculations derived from another step (freq/sp/irc/scan) should record their upstream parent.",
            runner=_check_calculation_dependencies_present,
        ),
    ),
)


COMPUTED_KINETICS: EvidenceRubric = EvidenceRubric(
    name="computed_kinetics",
    version=3,
    record_type="kinetics",
    checks=(
        EvidenceCheckSpec(
            name="reaction_entry_present",
            kind=EvidenceCheckKind.required,
            explain="Kinetics must be attached to a reaction_entry.",
            runner=_check_kinetics_reaction_entry_present,
        ),
        EvidenceCheckSpec(
            name="kinetics_model_present",
            kind=EvidenceCheckKind.required,
            explain="Kinetics.model_kind must be set.",
            runner=_check_kinetics_model_present,
        ),
        EvidenceCheckSpec(
            name="arrhenius_parameters_complete",
            kind=EvidenceCheckKind.required,
            explain="Arrhenius-family kinetics should include A, A units, n, and Ea.",
            runner=_check_arrhenius_parameters_complete,
        ),
        EvidenceCheckSpec(
            name="arrhenius_units_present",
            kind=EvidenceCheckKind.optional,
            explain="Arrhenius A units should be populated for Arrhenius-family kinetics.",
            runner=_check_arrhenius_units_present,
        ),
        EvidenceCheckSpec(
            name="temperature_range_present",
            kind=EvidenceCheckKind.optional,
            explain="Both tmin_k and tmax_k should be populated.",
            runner=_check_temperature_range_present,
        ),
        EvidenceCheckSpec(
            name="temperature_range_valid",
            kind=EvidenceCheckKind.optional,
            # Sole owner of the upper-bound *expectation* for kinetics: the
            # evaluator hard-fails only the definitional 0 < tmin_k < tmax_k.
            explain="Temperature range should satisfy 0 < tmin_k < tmax_k <= 10000.",
            runner=_check_temperature_range_valid,
        ),
        EvidenceCheckSpec(
            name="source_calculations_present",
            kind=EvidenceCheckKind.required,
            explain="At least one kinetics_source_calculation row should support computed kinetics.",
            runner=_check_source_calculations_present,
        ),
        EvidenceCheckSpec(
            name="ts_energy_source_present",
            kind=EvidenceCheckKind.optional,
            explain="Computed TST kinetics should link a TS energy source calculation.",
            runner=_check_ts_energy_source_present,
        ),
        EvidenceCheckSpec(
            name="reactant_energy_sources_present",
            kind=EvidenceCheckKind.optional,
            explain="Reactant energy source calculations should cover all loaded reactants.",
            runner=_check_reactant_energy_sources_present,
        ),
        EvidenceCheckSpec(
            name="product_energy_sources_present",
            kind=EvidenceCheckKind.optional,
            explain="Product energy source calculations should cover all loaded products.",
            runner=_check_product_energy_sources_present,
        ),
        EvidenceCheckSpec(
            name="frequency_source_present",
            kind=EvidenceCheckKind.optional,
            explain="Frequency source calculations should be linked when available.",
            runner=_check_frequency_source_present,
        ),
        EvidenceCheckSpec(
            name="master_equation_or_fit_source_present_if_applicable",
            kind=EvidenceCheckKind.optional,
            explain="Explicit master-equation or fit-source roles count when present.",
            runner=_check_master_equation_or_fit_source_present_if_applicable,
        ),
        EvidenceCheckSpec(
            name="source_calculation_lot_present",
            kind=EvidenceCheckKind.required,
            explain="All linked source calculations should resolve to level_of_theory.",
            runner=_check_source_calculation_lot_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_software_present",
            kind=EvidenceCheckKind.optional,
            explain="All linked source calculations should declare software_release.",
            runner=_check_source_calculation_software_present,
        ),
        EvidenceCheckSpec(
            name="workflow_tool_release_present",
            kind=EvidenceCheckKind.optional,
            explain="Kinetics or at least one source calc should declare workflow-tool release metadata.",
            runner=_check_workflow_tool_release_present_for_source_calculations,
        ),
        EvidenceCheckSpec(
            name="source_calculation_artifacts_present",
            kind=EvidenceCheckKind.optional,
            explain="At least one linked source calculation should retain an artifact.",
            runner=_check_source_calculation_artifacts_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_result_blocks_present",
            kind=EvidenceCheckKind.optional,
            explain="Linked source calculations should have their expected result blocks.",
            runner=_check_source_calculation_result_blocks_present,
        ),
        EvidenceCheckSpec(
            name="geometry_validation_present_for_source_calculations",
            kind=EvidenceCheckKind.optional,
            explain=(
                "Each energy or frequency source owned by a species should rest on an optimization that "
                "carries geometry validation: the source itself when it is an opt, else the opt named by "
                "its freq_on or single_point_on edge. Sources owned by a transition state, single-atom "
                "sources and composite geometries are left out; not applicable when none is left. A "
                "source that reaches no opt counts as missing."
            ),
            runner=_check_geometry_validation_present_for_source_calculations,
        ),
        EvidenceCheckSpec(
            name="geometry_validation_not_failed_for_source_calculations",
            kind=EvidenceCheckKind.warning,
            explain=(
                "Geometry validation of the optimizations the source calculations ran on is warning (advisory)."
            ),
            runner=_check_geometry_validation_not_failed_for_source_calculations,
        ),
        EvidenceCheckSpec(
            name="barrierless_method_requirements_met",
            kind=EvidenceCheckKind.optional,
            explain=(
                "A rate with no saddle point should hold what its method needs: for VRC-TST the MESS input, "
                "the flux file and the stated levels and factor; for a scanned variational rate the scan; for "
                "phase space theory and capture the model parameters; for an inverse Laplace transform a cited "
                "high-pressure-limit rate. Not applicable to a rate through a saddle point."
            ),
            runner=_check_barrierless_method_requirements_met,
        ),
        EvidenceCheckSpec(
            name="barrierless_rate_rests_on_sampled_potential",
            kind=EvidenceCheckKind.warning,
            explain=(
                "Phase space theory and capture rest on a model potential rather than a sampled or scanned one. "
                "Advisory: it does not hold the record back. Not applicable to an inverse Laplace transform or a "
                "rate through a saddle point."
            ),
            runner=_check_barrierless_rate_rests_on_sampled_potential,
        ),
        EvidenceCheckSpec(
            name="barrierless_rate_rests_on_estimated_potential",
            kind=EvidenceCheckKind.warning,
            explain=(
                "A phase-space-theory rate whose potential prefactor is stated as estimated (not computed or taken "
                "from the literature) rests on an estimated model potential. Advisory: it does not hold the record "
                "back. Not applicable to another method or a rate through a saddle point."
            ),
            runner=_check_barrierless_potential_prefactor_estimated,
        ),
        EvidenceCheckSpec(
            name="irc_evidence_present",
            kind=EvidenceCheckKind.optional,
            explain="IRC evidence should be linked when available.",
            runner=_check_irc_evidence_present,
        ),
        EvidenceCheckSpec(
            name="path_search_evidence_present",
            kind=EvidenceCheckKind.optional,
            explain="Path-search evidence should be linked when available.",
            runner=_check_path_search_evidence_present,
        ),
        EvidenceCheckSpec(
            name="uncertainty_present",
            kind=EvidenceCheckKind.optional,
            explain="At least one uncertainty field should be populated.",
            runner=_check_uncertainty_present,
        ),
        EvidenceCheckSpec(
            name="tunneling_metadata_present_if_claimed",
            kind=EvidenceCheckKind.optional,
            explain="A claimed tunneling model should have a non-empty identifier.",
            runner=_check_tunneling_metadata_present_if_claimed,
        ),
    ),
)


COMPUTED_THERMO: EvidenceRubric = EvidenceRubric(
    name="computed_thermo",
    version=2,
    record_type="thermo",
    checks=(
        EvidenceCheckSpec(
            name="species_entry_present",
            kind=EvidenceCheckKind.required,
            explain="Thermo must be attached to a species_entry.",
            runner=_check_thermo_species_entry_present,
        ),
        EvidenceCheckSpec(
            name="thermo_origin_is_computed",
            kind=EvidenceCheckKind.required,
            explain="Thermo.scientific_origin should be computed for this rubric.",
            runner=_check_thermo_origin_is_computed,
        ),
        EvidenceCheckSpec(
            name="thermo_model_present",
            kind=EvidenceCheckKind.required,
            explain="Thermo should expose scalar, NASA-7, NASA-9, Wilhoit, or tabulated-point model evidence.",
            runner=_check_thermo_model_present,
        ),
        EvidenceCheckSpec(
            name="scalar_thermo_present",
            kind=EvidenceCheckKind.optional,
            explain="Scalar H298 or S298 values should be populated when using scalar thermo.",
            runner=_check_scalar_thermo_present,
        ),
        EvidenceCheckSpec(
            name="nasa_coefficients_present",
            kind=EvidenceCheckKind.optional,
            explain="NASA thermo should include a complete coefficient block.",
            runner=_check_nasa_coefficients_present,
        ),
        EvidenceCheckSpec(
            name="thermo_points_present",
            kind=EvidenceCheckKind.optional,
            explain="Tabulated thermo should include at least one point with a thermo value.",
            runner=_check_thermo_points_present,
        ),
        EvidenceCheckSpec(
            name="at_least_one_thermo_representation_present",
            kind=EvidenceCheckKind.required,
            explain="Thermo must have scalar, NASA-7, NASA-9, Wilhoit, or tabulated-point evidence.",
            runner=_check_at_least_one_thermo_representation_present,
        ),
        EvidenceCheckSpec(
            name="temperature_range_present_if_applicable",
            kind=EvidenceCheckKind.optional,
            explain="Range-bearing thermo should declare temperature bounds.",
            runner=_check_temperature_range_present_if_applicable,
        ),
        EvidenceCheckSpec(
            name="temperature_range_valid",
            kind=EvidenceCheckKind.optional,
            # Sole owner of the upper-bound *expectation* for thermo: the
            # evaluator hard-fails only the definitional 0 < low < high.
            explain="Temperature ranges should satisfy 0 < low < high <= 20000.",
            runner=_check_thermo_temperature_range_valid,
        ),
        EvidenceCheckSpec(
            name="source_calculations_present",
            kind=EvidenceCheckKind.required,
            explain="At least one thermo_source_calculation row should support computed thermo.",
            runner=_check_thermo_source_calculations_present,
        ),
        EvidenceCheckSpec(
            name="opt_source_present",
            kind=EvidenceCheckKind.optional,
            explain="Computed thermo should link an optimization source calculation when available.",
            runner=_check_opt_source_present,
        ),
        EvidenceCheckSpec(
            name="freq_source_present",
            kind=EvidenceCheckKind.optional,
            explain="Computed thermo should link a frequency source calculation when available.",
            runner=_check_freq_source_present,
        ),
        EvidenceCheckSpec(
            name="sp_or_composite_source_present_if_applicable",
            kind=EvidenceCheckKind.optional,
            explain="Computed thermo should link single-point or composite energy evidence when applicable.",
            runner=_check_sp_or_composite_source_present_if_applicable,
        ),
        EvidenceCheckSpec(
            name="source_calculation_lot_present",
            kind=EvidenceCheckKind.required,
            explain="All linked source calculations should resolve to level_of_theory.",
            runner=_check_thermo_source_calculation_lot_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_software_present",
            kind=EvidenceCheckKind.optional,
            explain="All linked source calculations should declare software_release.",
            runner=_check_thermo_source_calculation_software_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_workflow_tool_present",
            kind=EvidenceCheckKind.optional,
            explain="Thermo or at least one source calc should declare workflow-tool release metadata.",
            runner=_check_thermo_source_calculation_workflow_tool_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_artifacts_present",
            kind=EvidenceCheckKind.optional,
            explain="At least one linked source calculation should retain an artifact.",
            runner=_check_thermo_source_calculation_artifacts_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_result_blocks_present",
            kind=EvidenceCheckKind.optional,
            explain="Linked source calculations should have their expected result blocks.",
            runner=_check_thermo_source_calculation_result_blocks_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_has_non_hard_failed_evidence",
            kind=EvidenceCheckKind.optional,
            explain="Linked source calculations should avoid deterministic hard-fail signals.",
            runner=_check_source_calculation_has_non_hard_failed_evidence,
        ),
        EvidenceCheckSpec(
            name="geometry_validation_present_for_source_calculations",
            kind=EvidenceCheckKind.optional,
            explain=(
                "Each opt, freq or sp source owned by a species should rest on an optimization that carries geometry "
                "validation: the source itself when it is an opt, else the opt named by its freq_on or "
                "single_point_on edge. Sources owned by a transition state, single-atom sources and composite "
                "geometries are left out; not applicable when none is left. A source that reaches no opt counts "
                "as missing."
            ),
            runner=_check_thermo_geometry_validation_present_for_source_calculations,
        ),
        EvidenceCheckSpec(
            name="geometry_validation_not_failed_for_source_calculations",
            kind=EvidenceCheckKind.warning,
            explain=(
                "Geometry validation of the optimizations the source calculations ran on is warning (advisory)."
            ),
            runner=_check_thermo_geometry_validation_not_failed_for_source_calculations,
        ),
        EvidenceCheckSpec(
            name="statmech_present",
            kind=EvidenceCheckKind.optional,
            explain="Linked statmech evidence is expected when schema support exists.",
            runner=_check_statmech_present,
        ),
        EvidenceCheckSpec(
            name="frequency_scale_factor_present_if_applicable",
            kind=EvidenceCheckKind.optional,
            explain="Frequency-derived thermo should record its frequency scale factor when schema support exists.",
            runner=_check_frequency_scale_factor_present_if_applicable,
        ),
        EvidenceCheckSpec(
            name="uncertainty_present",
            kind=EvidenceCheckKind.optional,
            explain="At least one thermo uncertainty field should be populated.",
            runner=_check_thermo_uncertainty_present,
        ),
        EvidenceCheckSpec(
            name="correction_scheme_software_release_present",
            kind=EvidenceCheckKind.optional,
            explain=(
                "A cited software-scoped correction scheme (atom_energy, "
                "bac_petersson, bac_melius) should declare which software "
                "release computed its parameters."
            ),
            runner=_check_correction_scheme_software_release_present,
        ),
        EvidenceCheckSpec(
            name="correction_scheme_literature_present",
            kind=EvidenceCheckKind.optional,
            explain=(
                "A cited software-scoped correction scheme should cite the "
                "literature its parameters come from."
            ),
            runner=_check_correction_scheme_literature_present,
        ),
        EvidenceCheckSpec(
            name="thermo_not_rejected_or_deprecated_if_applicable",
            kind=EvidenceCheckKind.optional,
            explain="Thermo rejection/deprecation checks apply once modeled.",
            runner=_check_thermo_not_rejected_or_deprecated_if_applicable,
        ),
    ),
)


COMPUTED_STATMECH: EvidenceRubric = EvidenceRubric(
    name="computed_statmech",
    version=2,
    record_type="statmech",
    checks=(
        EvidenceCheckSpec(
            name="species_entry_present",
            kind=EvidenceCheckKind.required,
            explain="Statmech must be attached to a species_entry.",
            runner=_check_statmech_species_entry_present,
        ),
        EvidenceCheckSpec(
            name="statmech_origin_is_computed",
            kind=EvidenceCheckKind.required,
            explain="Statmech.scientific_origin should be computed for this rubric.",
            runner=_check_statmech_origin_is_computed,
        ),
        EvidenceCheckSpec(
            name="statmech_treatment_present",
            kind=EvidenceCheckKind.required,
            explain="Statmech treatment kind should be recorded.",
            runner=_check_statmech_treatment_present,
        ),
        EvidenceCheckSpec(
            name="rigid_rotor_kind_present",
            kind=EvidenceCheckKind.required,
            explain="Rigid rotor treatment should be recorded.",
            runner=_check_rigid_rotor_kind_present,
        ),
        EvidenceCheckSpec(
            name="external_symmetry_present",
            kind=EvidenceCheckKind.optional,
            explain="External symmetry number should be recorded.",
            runner=_check_external_symmetry_present,
        ),
        EvidenceCheckSpec(
            name="point_group_present",
            kind=EvidenceCheckKind.optional,
            explain="Point group should be recorded when known.",
            runner=_check_point_group_present,
        ),
        EvidenceCheckSpec(
            name="is_linear_present",
            kind=EvidenceCheckKind.optional,
            explain="Linearity should be explicitly recorded.",
            runner=_check_is_linear_present,
        ),
        EvidenceCheckSpec(
            name="frequency_scale_factor_present_if_applicable",
            kind=EvidenceCheckKind.optional,
            explain="Frequency-derived statmech should record a frequency scale factor.",
            runner=_check_statmech_frequency_scale_factor_present_if_applicable,
        ),
        EvidenceCheckSpec(
            name="uses_projected_frequencies_recorded",
            kind=EvidenceCheckKind.optional,
            explain="Projected-frequency handling should be explicitly recorded.",
            runner=_check_uses_projected_frequencies_recorded,
        ),
        EvidenceCheckSpec(
            name="source_calculations_present",
            kind=EvidenceCheckKind.required,
            explain="At least one statmech_source_calculation row should support computed statmech.",
            runner=_check_statmech_source_calculations_present,
        ),
        EvidenceCheckSpec(
            name="opt_source_present",
            kind=EvidenceCheckKind.optional,
            explain="Computed statmech should link an optimization source calculation when available.",
            runner=_check_statmech_opt_source_present,
        ),
        EvidenceCheckSpec(
            name="freq_source_present",
            kind=EvidenceCheckKind.optional,
            explain="Computed statmech should link a frequency source calculation when available.",
            runner=_check_statmech_freq_source_present,
        ),
        EvidenceCheckSpec(
            name="sp_or_composite_source_present",
            kind=EvidenceCheckKind.optional,
            explain="Computed statmech may link single-point or composite supporting evidence.",
            runner=_check_statmech_sp_or_composite_source_present,
        ),
        EvidenceCheckSpec(
            name="scan_source_present_if_torsions_present",
            kind=EvidenceCheckKind.optional,
            explain=(
                "Statmech that treats internal rotors (a rotor-aware treatment, or a torsion the producer did not "
                "reject) should link scan source evidence."
            ),
            runner=_check_scan_source_present_if_torsions_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_lot_present",
            kind=EvidenceCheckKind.required,
            explain="All linked source calculations should resolve to level_of_theory.",
            runner=_check_statmech_source_calculation_lot_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_software_present",
            kind=EvidenceCheckKind.optional,
            explain="All linked source calculations should declare software_release.",
            runner=_check_statmech_source_calculation_software_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_workflow_tool_present",
            kind=EvidenceCheckKind.optional,
            explain="Statmech or at least one source calc should declare workflow-tool release metadata.",
            runner=_check_statmech_source_calculation_workflow_tool_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_artifacts_present",
            kind=EvidenceCheckKind.optional,
            explain="At least one linked source calculation should retain an artifact.",
            runner=_check_statmech_source_calculation_artifacts_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_result_blocks_present",
            kind=EvidenceCheckKind.optional,
            explain="Linked source calculations should have their expected result blocks.",
            runner=_check_statmech_source_calculation_result_blocks_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_has_non_hard_failed_evidence",
            kind=EvidenceCheckKind.optional,
            explain="Linked source calculations should avoid deterministic hard-fail signals.",
            runner=_check_statmech_source_calculation_has_non_hard_failed_evidence,
        ),
        EvidenceCheckSpec(
            name="geometry_validation_present_for_source_calculations",
            kind=EvidenceCheckKind.optional,
            explain=(
                "A record owned by a transition state judges each source on itself. For a record owned by a species, "
                "each opt, freq or scan source should rest on an optimization that carries geometry "
                "validation: the source itself when it is an opt, else the opt named by its freq_on or "
                "single_point_on edge. Sources owned by a transition state, single-atom sources and composite "
                "geometries are left out; not applicable when none is left. A source that reaches no opt counts "
                "as missing. A scan source is judged on the optimization named by its scan_parent edge, using "
                "that optimization's validation rather than one of the scan's own; a scan with no scan_parent "
                "edge counts as missing."
            ),
            runner=_check_statmech_geometry_validation_present_for_source_calculations,
        ),
        EvidenceCheckSpec(
            name="geometry_validation_not_failed_for_source_calculations",
            kind=EvidenceCheckKind.warning,
            explain=(
                "Geometry validation of the optimizations the source calculations ran on, or of a scan's "
                "scan_parent optimization, is warning (advisory). "
                "A record owned by a transition state judges each source on itself."
            ),
            runner=_check_statmech_geometry_validation_not_failed_for_source_calculations,
        ),
        EvidenceCheckSpec(
            name="torsions_recorded_if_hindered_rotor_treatment",
            kind=EvidenceCheckKind.optional,
            explain="Hindered-rotor/statmech torsion treatments should include torsion rows.",
            runner=_check_torsions_recorded_if_hindered_rotor_treatment,
        ),
        EvidenceCheckSpec(
            name="torsion_definitions_present",
            kind=EvidenceCheckKind.optional,
            explain="Recorded torsions should include torsion coordinate definitions.",
            runner=_check_torsion_definitions_present,
        ),
        EvidenceCheckSpec(
            name="torsion_symmetry_recorded",
            kind=EvidenceCheckKind.optional,
            explain="Recorded torsions should include symmetry numbers.",
            runner=_check_torsion_symmetry_recorded,
        ),
        EvidenceCheckSpec(
            name="statmech_not_rejected_or_deprecated_if_applicable",
            kind=EvidenceCheckKind.optional,
            explain="Statmech rejection/deprecation checks apply once modeled.",
            runner=_check_statmech_not_rejected_or_deprecated_if_applicable,
        ),
    ),
)


COMPUTED_TRANSPORT: EvidenceRubric = EvidenceRubric(
    name="computed_transport",
    version=2,
    record_type="transport",
    checks=(
        EvidenceCheckSpec(
            name="species_entry_present",
            kind=EvidenceCheckKind.required,
            explain="Transport must be attached to a species_entry.",
            runner=_check_transport_species_entry_present,
        ),
        EvidenceCheckSpec(
            name="transport_origin_is_computed",
            kind=EvidenceCheckKind.required,
            explain="Transport.scientific_origin should be computed for this rubric.",
            runner=_check_transport_origin_is_computed,
        ),
        EvidenceCheckSpec(
            name="transport_model_present",
            kind=EvidenceCheckKind.required,
            explain="Transport should expose at least one structured property representation.",
            runner=_check_transport_model_present,
        ),
        EvidenceCheckSpec(
            name="lj_pair_present_if_applicable",
            kind=EvidenceCheckKind.optional,
            explain="Lennard-Jones transport should include both sigma and epsilon/k.",
            runner=_check_lj_pair_present_if_applicable,
        ),
        EvidenceCheckSpec(
            name="sigma_present",
            kind=EvidenceCheckKind.optional,
            explain="Lennard-Jones transport should include sigma.",
            runner=_check_sigma_present,
        ),
        EvidenceCheckSpec(
            name="epsilon_present",
            kind=EvidenceCheckKind.optional,
            explain="Lennard-Jones transport should include epsilon/k.",
            runner=_check_epsilon_present,
        ),
        EvidenceCheckSpec(
            name="sigma_epsilon_pair_consistent",
            kind=EvidenceCheckKind.required,
            explain="sigma_angstrom and epsilon_over_k_k must be both present or both absent.",
            runner=_check_sigma_epsilon_pair_consistent,
        ),
        EvidenceCheckSpec(
            name="dipole_present",
            kind=EvidenceCheckKind.optional,
            explain="Dipole evidence should be populated when this representation is present.",
            runner=_check_dipole_present,
        ),
        EvidenceCheckSpec(
            name="polarizability_present",
            kind=EvidenceCheckKind.optional,
            explain="Polarizability evidence should be populated when this representation is present.",
            runner=_check_polarizability_present,
        ),
        EvidenceCheckSpec(
            name="rotational_relaxation_present",
            kind=EvidenceCheckKind.optional,
            explain="Rotational-relaxation evidence should be populated when present.",
            runner=_check_rotational_relaxation_present,
        ),
        EvidenceCheckSpec(
            name="transport_property_present",
            kind=EvidenceCheckKind.required,
            explain="At least one transport property must be populated.",
            runner=_check_transport_property_present,
        ),
        EvidenceCheckSpec(
            name="source_calculations_present",
            kind=EvidenceCheckKind.optional,
            explain="At least one transport_source_calculation row should support computed transport.",
            runner=_check_transport_source_calculations_present,
        ),
        EvidenceCheckSpec(
            name="full_transport_source_present",
            kind=EvidenceCheckKind.optional,
            explain="Computed transport should link a full-transport source calculation when available.",
            runner=_check_full_transport_source_present,
        ),
        EvidenceCheckSpec(
            name="dipole_source_present_if_dipole_present",
            kind=EvidenceCheckKind.optional,
            explain="Computed dipole transport evidence should link a dipole source calculation.",
            runner=_check_dipole_source_present_if_dipole_present,
        ),
        EvidenceCheckSpec(
            name="polarizability_source_present_if_polarizability_present",
            kind=EvidenceCheckKind.optional,
            explain="Computed polarizability transport evidence should link a polarizability source calculation.",
            runner=_check_polarizability_source_present_if_polarizability_present,
        ),
        EvidenceCheckSpec(
            name="supporting_geometry_source_present",
            kind=EvidenceCheckKind.optional,
            explain="Computed transport should link supporting-geometry evidence when available.",
            runner=_check_supporting_geometry_source_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_lot_present",
            kind=EvidenceCheckKind.optional,
            explain="All linked source calculations should resolve to level_of_theory.",
            runner=_check_transport_source_calculation_lot_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_software_present",
            kind=EvidenceCheckKind.optional,
            explain="All linked source calculations should declare software_release.",
            runner=_check_transport_source_calculation_software_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_workflow_tool_present",
            kind=EvidenceCheckKind.optional,
            explain="Transport or at least one source calc should declare workflow-tool release metadata.",
            runner=_check_transport_source_calculation_workflow_tool_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_artifacts_present",
            kind=EvidenceCheckKind.optional,
            explain="At least one linked source calculation should retain an artifact.",
            runner=_check_transport_source_calculation_artifacts_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_result_blocks_present",
            kind=EvidenceCheckKind.optional,
            explain="Linked source calculations should have their expected result blocks.",
            runner=_check_transport_source_calculation_result_blocks_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_has_non_hard_failed_evidence",
            kind=EvidenceCheckKind.optional,
            explain="Linked source calculations should avoid deterministic hard-fail signals.",
            runner=_check_transport_source_calculation_has_non_hard_failed_evidence,
        ),
        EvidenceCheckSpec(
            name="geometry_validation_present_for_source_calculations",
            kind=EvidenceCheckKind.optional,
            explain=(
                "Each full-transport, dipole, polarizability or supporting-geometry source owned by a species should "
                "rest on an optimization that carries geometry "
                "validation: the source itself when it is an opt, else the opt named by its freq_on or "
                "single_point_on edge. Sources owned by a transition state, single-atom sources and composite "
                "geometries are left out; not applicable when none is left. A source that reaches no opt counts "
                "as missing."
            ),
            runner=_check_transport_geometry_validation_present_for_source_calculations,
        ),
        EvidenceCheckSpec(
            name="geometry_validation_not_failed_for_source_calculations",
            kind=EvidenceCheckKind.warning,
            explain=(
                "Geometry validation of the optimizations the source calculations ran on is warning (advisory)."
            ),
            runner=_check_transport_geometry_validation_not_failed_for_source_calculations,
        ),
        EvidenceCheckSpec(
            name="transport_not_rejected_or_deprecated_if_applicable",
            kind=EvidenceCheckKind.optional,
            explain="Transport rejection/deprecation checks apply once modeled.",
            runner=_check_transport_not_rejected_or_deprecated_if_applicable,
        ),
    ),
)


_TS_VALIDATED_STATUSES: frozenset[TransitionStateEntryStatus] = frozenset(
    {TransitionStateEntryStatus.optimized, TransitionStateEntryStatus.validated}
)

# These two sets are keyed by which side of the ``calculation_dependency``
# edge the TS-owned calc sits on -- NOT by an "upstream means before,
# downstream means after" intuition, which is what produced the
# scan_parent inversion bug this comment block replaced. The authority
# for which side is which is ``_DEPENDENCY_ROLE_TO_PARENT_TYPE`` in
# ``app/services/calculation_resolution.py``; a unit test in
# ``tests/services/test_trust_evaluator_transition_state.py`` asserts
# these sets agree with it for every role so the two cannot silently
# drift apart again.

_TS_CALC_IS_CHILD_ROLES: frozenset[CalculationDependencyRole] = frozenset(
    {
        CalculationDependencyRole.optimized_from,
        CalculationDependencyRole.composite_input,
    }
)
"""Roles where the TS-owned calc is the CHILD of the dependency edge, so
the PARENT (reached via ``calc.child_dependencies[*].parent_calculation``)
should be pulled into the source set: ``optimized_from`` (a ``path_search``
(NEB/GSM/...) that produced the TS guess which the TS opt was then optimized
from) and ``composite_input`` (the single points an assembled composite at the
TS was built from: they are the evidence for its energy)."""

_TS_CALC_IS_PARENT_ROLES: frozenset[CalculationDependencyRole] = frozenset(
    {
        CalculationDependencyRole.freq_on,
        CalculationDependencyRole.single_point_on,
        CalculationDependencyRole.irc_start,
        CalculationDependencyRole.irc_followup,
        CalculationDependencyRole.scan_parent,
    }
)
"""Roles where the TS-owned calc is the PARENT of the dependency edge, so
the CHILD (reached via ``calc.parent_dependencies[*].child_calculation``)
should be pulled into the source set: freq/sp/irc computed on the TS
geometry, and a scan run from the TS-optimized geometry (``scan_parent``
names the edge from the scan's point of view -- "this scan's parent" --
not "the parent is a scan"; per
``_DEPENDENCY_ROLE_TO_PARENT_TYPE`` its parent type is always ``opt``).
Note ``irc_followup``'s parent-side calc is the TS-owned **irc** reached
via ``irc_start``, not the TS opt directly -- but it is still the parent
side of that edge, so the same bucket applies."""


def _ts_source_calculations(ts_entry: TransitionStateEntry) -> list[Calculation]:
    """Return the deduplicated source-calculation set for a TS entry.

    Discovery is deterministic and pure over already-loaded relationships:
      1. Every ``calculation`` directly attached via
         ``calculation.transition_state_entry_id``.
      2. One dependency hop in both directions, restricted to the roles
         listed in :data:`_TS_CALC_IS_CHILD_ROLES` and
         :data:`_TS_CALC_IS_PARENT_ROLES`.
    Order is stable: directly-attached calcs first (insertion order, which
    SQLAlchemy preserves from the loaded relationship), then any
    dependency-discovered calcs in the order they are first encountered.
    """
    source: dict[int, Calculation] = {}
    direct = list(ts_entry.calculations)
    for calc in direct:
        source.setdefault(calc.id, calc)
    for calc in direct:
        # child_dependencies = rows where this calc is the *child*; the
        # parent_calculation is the one we want when the TS-owned calc is
        # the child for this role, e.g. optimized_from (path_search parent).
        for dep in calc.child_dependencies:
            if dep.dependency_role in _TS_CALC_IS_CHILD_ROLES:
                parent = dep.parent_calculation
                if parent is not None:
                    source.setdefault(parent.id, parent)
        # parent_dependencies = rows where this calc is the *parent*; the
        # child_calculation is the one we want when the TS-owned calc is
        # the parent for this role, e.g. freq_on, single_point_on,
        # irc_start, irc_followup, scan_parent (scan child of the TS opt).
        for dep in calc.parent_dependencies:
            if dep.dependency_role in _TS_CALC_IS_PARENT_ROLES:
                child = dep.child_calculation
                if child is not None:
                    source.setdefault(child.id, child)
    return list(source.values())


def _ts_source_calc_ids(ts_entry: TransitionStateEntry) -> frozenset[int]:
    """Return the deduplicated id set of source calcs for a TS entry."""
    return frozenset(calc.id for calc in _ts_source_calculations(ts_entry))


def _ts_source_dependencies_present(ts_entry: TransitionStateEntry) -> bool:
    """Return True when at least one dependency edge spans the source set."""
    source_ids = _ts_source_calc_ids(ts_entry)
    if not source_ids:
        return False
    for calc in ts_entry.calculations:
        for dep in calc.parent_dependencies:
            if (
                dep.child_calculation is not None
                and dep.child_calculation.id in source_ids
            ):
                return True
        for dep in calc.child_dependencies:
            if (
                dep.parent_calculation is not None
                and dep.parent_calculation.id in source_ids
            ):
                return True
    return False


def _ts_representative_freq_result(ts_entry: TransitionStateEntry, context: TransitionStateTrustContext):
    """Return the deterministically-selected representative freq result.

    Selection rule: latest ``calculation.created_at`` with
    ``calculation.id DESC`` tie-break. Returns ``None`` when no freq calc
    in the source set carries a ``calc_freq_result`` row.

    When the entry declares a saddle target, the pool is first narrowed to the
    frequency calculations a declared target pins in role ``curvature`` (``context.declared_curvature_refs``), so the
    frequency-presence checks read the result the declaration points at and an unrelated newer rerun cannot fail a
    required check of a qualifying declared saddle. This stays a presence read: it chooses which result to look at, and
    never asks whether that result is eligible. When no declared pin is a frequency calculation in the shown graph (the
    entry declares nothing, the pins are other calculation types, or every pin is hidden by the read profile) the pool is
    unchanged: the latest attached result, as before.
    """
    freq_calcs = [
        calc
        for calc in _ts_source_calculations(ts_entry)
        if calc.type is CalculationType.freq and calc.freq_result is not None
    ]
    if not freq_calcs:
        return None
    pinned = [calc for calc in freq_calcs if calc.public_ref in context.declared_curvature_refs]
    pool = pinned or freq_calcs
    if pinned:
        # Several declared targets can each pin a result: the frequency-presence checks pass if ANY pinned result passes
        # the designation rule, and then that result is the representative; when none does, the newest pin is.
        passing = [
            c
            for c in pinned
            if c.freq_result is not None
            and frequency_result_designates_its_reaction_coordinate(
                c.freq_result.n_imag, c.freq_result.reaction_coordinate_mode_index
            )
        ]
        pool = passing or pinned
    chosen = max(pool, key=lambda c: (c.created_at, c.id))
    return chosen.freq_result


#: The structure-selection semantics the badge's fixed question is asked under. ``scoped_ts_context`` refuses to run
#: when the live versions differ, and a test pins the same equality, so a change to the assessor, the normaliser or
#: the decision rules forces a deliberate TS rubric version bump instead of silently changing what the badge's warning means.
#: ``administrative_key`` is the structure administrative key the badge's ``qualifying_refs`` are listed in; its version 2
#: (``under_review`` ranks equal to ``not_reviewed``) changed that order, so the rubric is at version 2.
TS_SCOPED_STRUCTURE_VERSIONS: dict[str, int] = {
    "assessment": 1,
    "normalizer": 1,
    "decision": 1,
    "administrative_key": 3,
}


def _ts_has_calc_type(
    ts_entry: TransitionStateEntry, calc_type: CalculationType
) -> bool:
    """Return True when the source set contains a calc of ``calc_type``."""
    return any(calc.type is calc_type for calc in _ts_source_calculations(ts_entry))


def _ts_has_dependency_role_link(
    ts_entry: TransitionStateEntry,
    roles: frozenset[CalculationDependencyRole],
    *,
    direction: str,
) -> bool:
    """Return True when a directly-attached calc has an edge with ``roles``.

    ``direction='downstream'`` walks ``parent_dependencies`` (TS-owned calc
    is the parent); ``direction='upstream'`` walks ``child_dependencies``
    (TS-owned calc is the child).
    """
    for calc in ts_entry.calculations:
        edges = (
            calc.parent_dependencies
            if direction == "downstream"
            else calc.child_dependencies
        )
        for dep in edges:
            if dep.dependency_role in roles:
                return True
    return False


def _check_ts_entry_present(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Trivially passes inside the runner (None is handled by the evaluator)."""
    return EvidenceOutcome.passed


def _check_ts_parent_present(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when the TS entry resolves to its parent TS concept."""
    return _bool_outcome(
        ts_entry.transition_state_id is not None
        and ts_entry.transition_state is not None
    )


def _check_ts_reaction_entry_present(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when the parent TS resolves to a reaction_entry."""
    parent = ts_entry.transition_state
    if parent is None:
        return EvidenceOutcome.missing
    return _bool_outcome(
        parent.reaction_entry_id is not None and parent.reaction_entry is not None
    )


def _check_ts_chem_reaction_present(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when the parent reaction_entry resolves to a chem_reaction."""
    parent = ts_entry.transition_state
    if parent is None or parent.reaction_entry is None:
        return EvidenceOutcome.missing
    reaction_entry = parent.reaction_entry
    return _bool_outcome(
        reaction_entry.reaction_id is not None and reaction_entry.reaction is not None
    )


def _check_ts_status_recorded(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when ``status`` is set (NOT NULL by schema)."""
    return _bool_outcome(ts_entry.status is not None)


def _check_ts_status_not_rejected(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when status is anything other than ``rejected``.

    Rejected entries also trigger a hard fail in the evaluator; this check
    keeps the report explicit when the hard-fail branch fires.
    """
    if ts_entry.status is None:
        return EvidenceOutcome.missing
    return _bool_outcome(ts_entry.status is not TransitionStateEntryStatus.rejected)


def _check_ts_charge_present(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when ``charge`` is populated (NOT NULL by schema)."""
    return _bool_outcome(ts_entry.charge is not None)


def _check_ts_multiplicity_present(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when ``multiplicity`` is populated (NOT NULL by schema)."""
    return _bool_outcome(ts_entry.multiplicity is not None)


def _check_ts_multiplicity_valid(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when ``multiplicity >= 1`` (mirrors the CheckConstraint)."""
    if ts_entry.multiplicity is None:
        return EvidenceOutcome.missing
    return _bool_outcome(ts_entry.multiplicity >= 1)


def _check_ts_graph_or_smiles_present(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when SMILES or a mol blob is attached on the entry."""
    return _bool_outcome(
        bool(ts_entry.unmapped_smiles) or ts_entry.mol is not None
    )


def _check_ts_supporting_calculations_present(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when at least one source calc is discoverable."""
    return _bool_outcome(len(_ts_source_calculations(ts_entry)) >= 1)


def _check_ts_optimization_present(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when an opt calc is in the source set."""
    return _bool_outcome(_ts_has_calc_type(ts_entry, CalculationType.opt))


def _check_ts_frequency_present(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when a freq calc is in the source set."""
    return _bool_outcome(_ts_has_calc_type(ts_entry, CalculationType.freq))


def _check_ts_single_point_present(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when an sp calc is in the source set."""
    return _bool_outcome(_ts_has_calc_type(ts_entry, CalculationType.sp))


def _check_ts_irc_evidence_present(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when an irc calc is in the source set.

    Missing IRC is **not** a hard fail; this check only
    records its presence as additive evidence.
    """
    return _bool_outcome(_ts_has_calc_type(ts_entry, CalculationType.irc))


def _check_ts_path_search_evidence_present(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when a path_search calc or a scan child of the TS opt
    is in the source set.

    Missing path-search is **not** a hard fail.
    """
    if _ts_has_calc_type(ts_entry, CalculationType.path_search):
        return EvidenceOutcome.passed
    # A scan run from the TS opt also counts: the TS-owned opt is the
    # *parent* of that edge (calc.parent_dependencies, role=scan_parent) --
    # not the child. See _TS_CALC_IS_PARENT_ROLES.
    if _ts_has_dependency_role_link(
        ts_entry,
        frozenset({CalculationDependencyRole.scan_parent}),
        direction="downstream",
    ):
        return EvidenceOutcome.passed
    return EvidenceOutcome.missing


def _check_ts_calculation_dependencies_present(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when at least one dependency edge spans the source set."""
    return _bool_outcome(_ts_source_dependencies_present(ts_entry))


def _check_ts_source_calculation_lot_present(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when every source calc resolves to a level_of_theory.

    This is "all-source" semantics: LoT-less source calcs
    are meaningless for TS evidence, so any missing LoT fails the check.
    """
    source = _ts_source_calculations(ts_entry)
    if not source:
        return EvidenceOutcome.missing
    return _bool_outcome(all(calc.lot_id is not None for calc in source))


def _check_ts_source_calculation_software_present(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when every source calc resolves to a software_release."""
    source = _ts_source_calculations(ts_entry)
    if not source:
        return EvidenceOutcome.missing
    return _bool_outcome(all(calc.software_release_id is not None for calc in source))


def _check_ts_source_calculation_workflow_tool_present(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when at least one source calc has a workflow_tool_release."""
    source = _ts_source_calculations(ts_entry)
    if not source:
        return EvidenceOutcome.missing
    return _bool_outcome(
        any(calc.workflow_tool_release_id is not None for calc in source)
    )


def _check_ts_source_calculation_artifacts_present(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when at least one source calc has any calculation_artifact."""
    source = _ts_source_calculations(ts_entry)
    if not source:
        return EvidenceOutcome.missing
    return _bool_outcome(any(len(calc.artifacts) >= 1 for calc in source))


def _check_ts_source_calculation_has_non_hard_failed_evidence(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when at least one source calc is not deterministically hard-failed.

    "Hard-failed" is :func:`calculation_hard_fail_reason`. The evaluator promotes the "all source calcs hard-failed"
    case to its own ``HardFailReason``.
    """
    source = _ts_source_calculations(ts_entry)
    if not source:
        return EvidenceOutcome.missing
    for calc in source:
        if calculation_hard_fail_reason(calc) is not None:
            continue
        return EvidenceOutcome.passed
    return EvidenceOutcome.missing


_TS_GEOMETRY_VALIDATION_TYPES: frozenset[CalculationType] = frozenset(
    {
        CalculationType.opt,
        CalculationType.irc,
        CalculationType.path_search,
    }
)


def _check_ts_geometry_validation_present_for_source_calculations(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when at least one geometry-bearing source calc has validation."""
    eligible = [
        calc
        for calc in _ts_source_calculations(ts_entry)
        if calc.type in _TS_GEOMETRY_VALIDATION_TYPES
    ]
    if not eligible:
        return EvidenceOutcome.not_applicable
    return _bool_outcome(any(calc.geometry_validation is not None for calc in eligible))


def _check_ts_geometry_validation_not_failed_for_source_calculations(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return warning when any source calc carries a ``warning`` or ``fail`` geometry status.

    ``fail`` (an automated heuristic mismatch) is reported as a warning too:
    it is advisory, never a hard fail.
    """
    validations = [
        calc.geometry_validation
        for calc in _ts_source_calculations(ts_entry)
        if calc.geometry_validation is not None
    ]
    if not validations:
        return EvidenceOutcome.not_applicable
    if any(
        v.validation_status in (ValidationStatus.warning, ValidationStatus.fail)
        for v in validations
    ):
        return EvidenceOutcome.warning
    return EvidenceOutcome.passed


def _check_ts_imaginary_frequency_count_recorded(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when the representative freq result records ``n_imag``."""
    freq = _ts_representative_freq_result(ts_entry, context)
    if freq is None:
        return EvidenceOutcome.not_applicable
    return _bool_outcome(freq.n_imag is not None)


def _check_ts_reaction_coordinate_designated(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when the record identifies its reaction coordinate.

    This does not re-derive ``n_imag == 1`` at read time: a record with
    three imaginary modes and a designated reaction coordinate is accepted
    at upload and must not be hard-failed here.

    The physics has exactly one owner —
    :mod:`tckdb_schemas.stationary_point`, which judged this record when
    it was deposited and whose verdict was persisted on
    ``calc_freq_result``. What is checked here is that the verdict is
    present: one imaginary mode needs no designation because there is
    nothing to disambiguate, and more than one is usable only if the
    record says which mode is the barrier.

    Status-aware policy stays at the evaluator hard-fail layer.
    """
    freq = _ts_representative_freq_result(ts_entry, context)
    if freq is None:
        return EvidenceOutcome.not_applicable
    if freq.n_imag is None:
        return EvidenceOutcome.missing
    if freq.n_imag == 0:
        return EvidenceOutcome.missing
    if freq.n_imag == 1:
        return EvidenceOutcome.passed
    return _bool_outcome(freq.reaction_coordinate_mode_index is not None)


def _check_ts_no_frequency_result_lacks_an_imaginary_mode(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return warning when any attached frequency result records no imaginary mode at all.

    The badge makes no stationary-point verdict (no hard fail, no certificate): it cannot pin the target a saddle claim is
    about. What it can do is keep a contradiction visible instead of letting the representative result's
    ``imaginary_frequency_count_recorded: passed`` stand for the whole entry. Every source result with a *recorded* count is
    read (a result whose count is null is unknown, never a contradiction, and neither rescues nor condemns); a recorded
    count of zero is a warning whether it stands alone, disagrees with another result or sits beside a newer one. ``passed``
    means only that no recorded result lacks an imaginary mode, not that the saddle is certified; the scoped judgement is
    ``POST /scientific/transition-state-entries/{ref}/evidence/select``.
    """
    counts = [
        calc.freq_result.n_imag
        for calc in _ts_source_calculations(ts_entry)
        if calc.freq_result is not None and calc.freq_result.n_imag is not None
    ]
    if not counts:
        return EvidenceOutcome.not_applicable
    return EvidenceOutcome.warning if any(n == 0 for n in counts) else EvidenceOutcome.passed


def _check_ts_no_frequency_result_has_undesignated_imaginary_modes(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return warning when any attached frequency result has several imaginary modes and no designated reaction coordinate.

    Same source set and same null rule as ``no_frequency_result_lacks_an_imaginary_mode``: every source result with a
    *recorded* count is read, a null count is unknown (it neither rescues nor condemns), and the representative result is
    not privileged, so an older or newer non-representative result stays visible. A result with two or more recorded
    imaginary modes and no ``reaction_coordinate_mode_index`` is a warning. ``passed`` means only that no recorded result
    is in that state; it certifies nothing, and a warning means that attached result needs investigation, not that the
    transition state is disproved. The required completeness check ``reaction_coordinate_designated_for_ts`` is unchanged.
    """
    recorded = False
    undesignated = False
    for calc in _ts_source_calculations(ts_entry):
        freq = calc.freq_result
        if freq is None or freq.n_imag is None:
            continue
        recorded = True
        if freq.n_imag >= 2 and freq.reaction_coordinate_mode_index is None:
            undesignated = True
    if not recorded:
        return EvidenceOutcome.not_applicable
    return EvidenceOutcome.warning if undesignated else EvidenceOutcome.passed


def _check_ts_declared_saddle_target_qualifies(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return warning when a declared saddle target does not qualify, or a declared target is contested.

    Reads only the scoped assessment the caller computed (``context.assessment``); it issues no query. It is
    ``not_applicable`` unless the entry declares a target and the assessment ran, so an entry that declares nothing, a
    list surface that does not assess, and a refusal over the selection bounds never warn: none of them is evidence
    against anything. A warning means the declared target needs investigation, not that the transition state is
    disproved; no warning certifies nothing. The answer is the structure assessment's, for the fixed question echoed in
    ``trust.structure_assessment.task``: this runner restates it and adds no judgement of its own.
    """
    assessment = context.assessment
    if assessment.status is not TransitionStateScopedAssessmentStatus.assessed:
        return EvidenceOutcome.not_applicable
    if assessment.outcome is not TransitionStateScopedAssessmentOutcome.qualified_evidence:
        return EvidenceOutcome.warning
    return EvidenceOutcome.warning if assessment.contested_target_count > 0 else EvidenceOutcome.passed


def _check_ts_extra_imaginary_modes_not_flagged(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return warning when the structural flag was recorded.

    The flag is read, never recomputed. It was written at deposit time
    by the same function that judged the payload, against the τ that the
    calculation's own execution provenance selected; re-deriving it here
    from today's τ would let a parser improvement silently re-label
    historical records.
    """
    freq = _ts_representative_freq_result(ts_entry, context)
    if freq is None or freq.imaginary_mode_structural_flag is None:
        return EvidenceOutcome.not_applicable
    if freq.imaginary_mode_structural_flag:
        return EvidenceOutcome.warning
    return EvidenceOutcome.passed


def _check_ts_imaginary_frequency_value_present(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Return passed when the representative freq result records ``imag_freq_cm1``."""
    freq = _ts_representative_freq_result(ts_entry, context)
    if freq is None:
        return EvidenceOutcome.not_applicable
    return _bool_outcome(freq.imag_freq_cm1 is not None)


def _check_ts_review_not_rejected_or_deprecated_if_applicable(
    ts_entry: TransitionStateEntry, context: TransitionStateTrustContext
) -> EvidenceOutcome:
    """Skip curator status checks until TS-entry-level review lookup is wired.

    Mirrors the equivalent ``_check_*_not_rejected_or_deprecated_if_applicable``
    runners on the thermo/statmech/transport rubrics. Wiring the
    ``record_review`` lookup is intentionally deferred to the read-API
    integration slice.
    """
    return EvidenceOutcome.not_applicable


# Contract of the baseline version. A transition state's representative frequency result is
# not asked to have exactly one imaginary mode, and that count is not
# re-derived here: the required check is
# ``reaction_coordinate_designated_for_ts``, which cites the persisted
# designation instead of recounting, beside the advisory check that surfaces the recorded structural flag. Two zero-weight
# warnings report on the frequency result, ``no_frequency_result_lacks_an_imaginary_mode`` and
# ``no_frequency_result_has_undesignated_imaginary_modes``. The scoped structure assessment is brought into the
# projection, and the zero-weight ``declared_saddle_target_qualifies`` warning is reported. The representative frequency
# result, for an entry that declares a saddle target, is the one the declaration pins. Label,
# completeness, score and ``is_certified`` never read the assessment: the assessment itself is the
# ``trust.structure_assessment`` block, and only the pinned-result rule can move a completeness number, and only for an
# entry that declares a target.
COMPUTED_TRANSITION_STATE: EvidenceRubric = EvidenceRubric(
    name="computed_transition_state",
    version=3,
    record_type="transition_state_entry",
    checks=(
        EvidenceCheckSpec(
            name="transition_state_entry_present",
            kind=EvidenceCheckKind.required,
            explain="The transition_state_entry record under evaluation is loaded.",
            runner=_check_ts_entry_present,
        ),
        EvidenceCheckSpec(
            name="transition_state_parent_present",
            kind=EvidenceCheckKind.required,
            explain="transition_state_entry must resolve to its parent transition_state.",
            runner=_check_ts_parent_present,
        ),
        EvidenceCheckSpec(
            name="reaction_entry_present",
            kind=EvidenceCheckKind.required,
            explain="Parent transition_state must resolve to a reaction_entry.",
            runner=_check_ts_reaction_entry_present,
        ),
        EvidenceCheckSpec(
            name="chem_reaction_present",
            kind=EvidenceCheckKind.optional,
            explain="Parent reaction_entry should resolve to a chem_reaction.",
            runner=_check_ts_chem_reaction_present,
        ),
        EvidenceCheckSpec(
            name="ts_status_recorded",
            kind=EvidenceCheckKind.required,
            explain="transition_state_entry.status must be set.",
            runner=_check_ts_status_recorded,
        ),
        EvidenceCheckSpec(
            name="ts_status_not_rejected",
            kind=EvidenceCheckKind.required,
            explain="transition_state_entry.status must not be rejected.",
            runner=_check_ts_status_not_rejected,
        ),
        EvidenceCheckSpec(
            name="charge_present",
            kind=EvidenceCheckKind.required,
            explain="transition_state_entry.charge must be set.",
            runner=_check_ts_charge_present,
        ),
        EvidenceCheckSpec(
            name="multiplicity_present",
            kind=EvidenceCheckKind.required,
            explain="transition_state_entry.multiplicity must be set.",
            runner=_check_ts_multiplicity_present,
        ),
        EvidenceCheckSpec(
            name="multiplicity_valid",
            kind=EvidenceCheckKind.required,
            explain="transition_state_entry.multiplicity must be >= 1.",
            runner=_check_ts_multiplicity_valid,
        ),
        EvidenceCheckSpec(
            name="ts_graph_or_smiles_present",
            kind=EvidenceCheckKind.optional,
            explain="A SMILES or mol blob should be attached to the TS entry.",
            runner=_check_ts_graph_or_smiles_present,
        ),
        EvidenceCheckSpec(
            name="supporting_calculations_present",
            kind=EvidenceCheckKind.required,
            weight=2,
            explain="At least one calculation should support this TS entry.",
            runner=_check_ts_supporting_calculations_present,
        ),
        EvidenceCheckSpec(
            name="ts_optimization_present",
            kind=EvidenceCheckKind.optional,
            explain="A TS-optimization calculation should be in the source set.",
            runner=_check_ts_optimization_present,
        ),
        EvidenceCheckSpec(
            name="ts_frequency_present",
            kind=EvidenceCheckKind.optional,
            explain="A frequency calculation should be in the source set.",
            runner=_check_ts_frequency_present,
        ),
        EvidenceCheckSpec(
            name="ts_single_point_present",
            kind=EvidenceCheckKind.optional,
            explain="A single-point calculation should be in the source set.",
            runner=_check_ts_single_point_present,
        ),
        EvidenceCheckSpec(
            # "irc_evidence_present" is a stored-evaluation key (stored
            # `record_review`/machine-review rows cite it by name), so the
            # name is fixed and only the human-facing text describes the
            # check. The runner below only checks that an IRC *calculation*
            # exists in the source set, not *validated* (pass/fail) IRC
            # evidence: `include=trust` can say `irc_evidence_present:
            # passed` on an entry whose read-model `validation.irc` says
            # "absent" (that entry carried no structured pass/fail evidence
            # record). The wording names what is actually checked.
            name="irc_evidence_present",
            kind=EvidenceCheckKind.optional,
            explain="IRC calculation present (additive only) -- this checks that an IRC calculation exists in the source set, not that structured pass/fail validation evidence was deposited.",
            runner=_check_ts_irc_evidence_present,
        ),
        EvidenceCheckSpec(
            name="path_search_evidence_present",
            kind=EvidenceCheckKind.optional,
            explain="Path-search (NEB/GSM/scan parent) evidence should be linked when available.",
            runner=_check_ts_path_search_evidence_present,
        ),
        EvidenceCheckSpec(
            name="calculation_dependencies_present",
            kind=EvidenceCheckKind.optional,
            explain="At least one calculation_dependency edge should document the source-set DAG.",
            runner=_check_ts_calculation_dependencies_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_lot_present",
            kind=EvidenceCheckKind.required,
            explain="Every source calculation must resolve to a level_of_theory.",
            runner=_check_ts_source_calculation_lot_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_software_present",
            kind=EvidenceCheckKind.optional,
            explain="Every source calculation should declare a software_release.",
            runner=_check_ts_source_calculation_software_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_workflow_tool_present",
            kind=EvidenceCheckKind.optional,
            explain="At least one source calculation should declare a workflow_tool_release.",
            runner=_check_ts_source_calculation_workflow_tool_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_artifacts_present",
            kind=EvidenceCheckKind.optional,
            explain="At least one source calculation should retain an artifact.",
            runner=_check_ts_source_calculation_artifacts_present,
        ),
        EvidenceCheckSpec(
            name="source_calculation_has_non_hard_failed_evidence",
            kind=EvidenceCheckKind.required,
            weight=2,
            explain="At least one source calculation must avoid deterministic hard-fail signals.",
            runner=_check_ts_source_calculation_has_non_hard_failed_evidence,
        ),
        EvidenceCheckSpec(
            name="geometry_validation_present_for_source_calculations",
            kind=EvidenceCheckKind.optional,
            explain="At least one opt/irc/path_search source calc should carry geometry validation.",
            runner=_check_ts_geometry_validation_present_for_source_calculations,
        ),
        EvidenceCheckSpec(
            name="geometry_validation_not_failed_for_source_calculations",
            kind=EvidenceCheckKind.warning,
            explain="Source calculation geometry validation is warning (advisory).",
            runner=_check_ts_geometry_validation_not_failed_for_source_calculations,
        ),
        EvidenceCheckSpec(
            name="imaginary_frequency_count_recorded",
            kind=EvidenceCheckKind.optional,
            explain="Representative freq result (the one a declared saddle target pins, else the newest attached) should record n_imag.",
            runner=_check_ts_imaginary_frequency_count_recorded,
        ),
        EvidenceCheckSpec(
            name="reaction_coordinate_designated_for_ts",
            kind=EvidenceCheckKind.required,
            explain=(
                "Representative freq result (the one a declared saddle target pins, "
                "else the newest attached) must identify its reaction "
                "coordinate: one imaginary mode needs no designation, more "
                "than one does."
            ),
            runner=_check_ts_reaction_coordinate_designated,
        ),
        EvidenceCheckSpec(
            name="no_frequency_result_lacks_an_imaginary_mode",
            kind=EvidenceCheckKind.warning,
            explain=(
                "No attached frequency result with a recorded count reports zero imaginary modes (advisory; the "
                "badge does not certify the saddle)."
            ),
            runner=_check_ts_no_frequency_result_lacks_an_imaginary_mode,
        ),
        EvidenceCheckSpec(
            name="no_frequency_result_has_undesignated_imaginary_modes",
            kind=EvidenceCheckKind.warning,
            explain=(
                "No attached frequency result with a recorded count reports several imaginary modes without "
                "designating which is the reaction coordinate (advisory; the badge does not certify the saddle). "
                "A warning means that attached result needs investigation, not that the transition state is disproved."
            ),
            runner=_check_ts_no_frequency_result_has_undesignated_imaginary_modes,
        ),
        EvidenceCheckSpec(
            name="declared_saddle_target_qualifies",
            kind=EvidenceCheckKind.warning,
            explain=(
                "When the entry declares a saddle target: the structure assessment's first-order saddle question, asked "
                "of the evidence alone, finds a declared target that qualifies and no contested target (advisory, zero "
                "weight). A warning means the declared target needs investigation, not that the transition state is "
                "disproved, and no warning certifies nothing. The scoped answer is `trust.structure_assessment`; it is "
                "computed on a single transition-state entry read and not on lists."
            ),
            runner=_check_ts_declared_saddle_target_qualifies,
        ),
        EvidenceCheckSpec(
            name="extra_imaginary_modes_not_flagged",
            kind=EvidenceCheckKind.warning,
            explain=(
                "Recorded structural flag: an extra imaginary mode "
                "at or above the protocol's tau (advisory)."
            ),
            runner=_check_ts_extra_imaginary_modes_not_flagged,
        ),
        EvidenceCheckSpec(
            name="imaginary_frequency_value_present",
            kind=EvidenceCheckKind.optional,
            explain="Representative freq result (the one a declared saddle target pins, else the newest attached) should record the imaginary-mode value (cm-1).",
            runner=_check_ts_imaginary_frequency_value_present,
        ),
        EvidenceCheckSpec(
            name="review_not_rejected_or_deprecated_if_applicable",
            kind=EvidenceCheckKind.required,
            explain="TS-entry review/deprecation checks apply once record_review lookup is wired.",
            runner=_check_ts_review_not_rejected_or_deprecated_if_applicable,
        ),
    ),
)


assert COMPUTED_STATMECH.checks[0].name == "species_entry_present", (
    "COMPUTED_TS_STATMECH swaps the first check of COMPUTED_STATMECH; "
    "if its checks are reordered, re-derive the TS rubric instead of slicing it"
)

COMPUTED_TS_STATMECH: EvidenceRubric = EvidenceRubric(
    name="computed_ts_statmech",
    version=2,
    record_type="statmech",
    checks=(
        EvidenceCheckSpec(
            name="transition_state_entry_present",
            kind=EvidenceCheckKind.required,
            explain="Statmech must be attached to a transition_state_entry.",
            runner=_check_statmech_transition_state_entry_present,
        ),
        *COMPUTED_STATMECH.checks[1:],
    ),
)
"""Evidence completeness for a statmech record owned by a transition-state entry.

``COMPUTED_STATMECH`` with exactly one check swapped: "attached to a
transition-state entry" replaces "attached to a species entry". Every other check
is the *same* spec object, so the two rubrics cannot drift apart. It adds no
transition-state-specific check (no imaginary-mode count, no reaction-coordinate
designation, no IRC requirement): the badge reports whether the record's
provenance fields are populated, not whether the transverse model is suitable.
That judgment belongs to the statmech selection endpoint.
"""


#: Record-type discriminator -> the name of the rubric that grades it by default.
#:
#: A routing table, not a registry: it holds names, and the rubric itself (any
#: version of it) comes from :data:`RUBRICS`. The six entries are the computed-trust
#: rubrics the evaluator runs; the advisory rubrics declared further down carry no
#: checks, are never run by a computed-trust evaluator, and are deliberately absent
#: here, because a record type maps to one grading rubric and "thermo" already means
#: ``computed_thermo``.
RUBRIC_NAME_FOR_RECORD_TYPE: dict[str, str] = {
    "calculation": COMPUTED_CALCULATION.name,
    "kinetics": COMPUTED_KINETICS.name,
    "statmech": COMPUTED_STATMECH.name,
    "thermo": COMPUTED_THERMO.name,
    "transition_state_entry": COMPUTED_TRANSITION_STATE.name,
    "transport": COMPUTED_TRANSPORT.name,
}


def get_rubric_for_record_type(record_type: str) -> Optional[EvidenceRubric]:
    """Return the current rubric for a record-type discriminator, or None.

    Returning ``None`` (rather than raising) makes "no rubric defined"
    a survivable shape — the read serializer can omit the
    ``evidence`` block for record types that do not yet have a rubric,
    rather than the API failing.
    """
    name = RUBRIC_NAME_FOR_RECORD_TYPE.get(record_type)
    if name is None:
        return None
    return RUBRICS.get(name)


OWNER_SCOPED_RUBRIC_NAMES: tuple[tuple[str, str], ...] = (
    ("statmech", COMPUTED_TS_STATMECH.name),
)
"""Rubric names that apply to one *owner kind* of a record type, outside ``RUBRIC_NAME_FOR_RECORD_TYPE``.

``RUBRIC_NAME_FOR_RECORD_TYPE`` keeps the record-type default (for statmech, the species rubric
``computed_statmech``). An entry here is selected per record by a router
(``statmech_rubric_for``), never by that table. Each entry is
``(record_type, rubric name)``. Anything that enumerates "every check a trust map can
contain" (the API vocabulary) must read this as well as the table.
"""


def statmech_rubric_for(statmech: Statmech) -> str:
    """Return the *name* of the rubric that evaluates ``statmech``, by who owns the record.

    A transition-state-owned record (``species_entry_id`` null, ``transition_state_entry_id``
    set) is graded by ``computed_ts_statmech``. Everything else, species-owned records
    and the impossible-under-the-CHECK rows with neither or both owners, keeps
    ``computed_statmech`` exactly as before. Resolve the name with ``RUBRICS.get(name)``.
    """
    if statmech.species_entry_id is None and statmech.transition_state_entry_id is not None:
        return COMPUTED_TS_STATMECH.name
    return COMPUTED_STATMECH.name


# ---------------------------------------------------------------------------
# Review-tier rubrics
# ---------------------------------------------------------------------------
#
# Everything above this point evaluates the deterministic *computed-trust*
# evidence completeness for a record (the structural tier) and is
# reachable through RUBRIC_NAME_FOR_RECORD_TYPE / get_rubric_for_record_type. The rubrics
# below are a different thing: they exist only to give the review-tier checks
# (``app.scientific_checks.external_comparison``,
# ``app.services.external_comparison.cp``, ``app.services.consistency``) a
# versioned name in the machine-review currency recipe
# (``app.services.machine_review.recipe.active_rubric``). They declare
# ``checks=()`` deliberately: no computed-trust evaluator ever runs them, so none
# is added to RUBRIC_NAME_FOR_RECORD_TYPE -- doing so would offer it to
# get_rubric_for_record_type for the "thermo" record type, colliding with
# COMPUTED_THERMO's own meaning of that key. They are registered in RUBRICS like
# every other rubric.

# Advisory-only recipes, deliberately outside RUBRIC_NAME_FOR_RECORD_TYPE.
EXTERNAL_CP_COMPARISON = EvidenceRubric(name="external_cp_comparison", version=1, record_type="thermo", checks=())
THERMO_CONSISTENCY = EvidenceRubric(name="thermo_consistency", version=1, record_type="thermo", checks=())
THERMO_KINETICS_CONSISTENCY = EvidenceRubric(
    name="thermo_kinetics_consistency", version=3, record_type="kinetics", checks=(),
)
GIBBS_SELF_CONSISTENCY = EvidenceRubric(name="gibbs_self_consistency", version=1, record_type="thermo", checks=())
HESS_CONSISTENCY = EvidenceRubric(name="hess_consistency", version=1, record_type="kinetics", checks=())
KIRCHHOFF_CONSISTENCY = EvidenceRubric(name="kirchhoff_consistency", version=1, record_type="thermo", checks=())
# A protium species entry whose calculation geometries declare a non-standard nuclide.
ISOTOPE_IDENTITY_CONSISTENCY = EvidenceRubric(
    name="isotope_identity_consistency", version=1, record_type="species_entry", checks=(),
)
# A conformer group whose optimised structures are linked end to end but are not all within tolerance of each other.
WIDE_BASIN_CONSISTENCY = EvidenceRubric(
    name="wide_basin_consistency", version=1, record_type="conformer_group", checks=(),
)
# A computed formation enthalpy against the other calculation-backed values of its species entry. Version 2: the method
# groups gain multireference (8 kJ/mol), correlated wavefunction (25) and semi-empirical (25), and a method that read as
# unclassified before is judged at its group's tolerance.
THERMO_OUTLIER_COMPARISON = EvidenceRubric(
    name="thermo_outlier_comparison", version=2, record_type="thermo", checks=(),
)
# A thermo record's formation enthalpy at 0 K against its formation enthalpy at 298.15 K.
FORMATION_0K_298K_CONSISTENCY = EvidenceRubric(
    name="formation_0k_298k_consistency", version=1, record_type="thermo", checks=(),
)
# A computed rate coefficient against the other calculation-backed rates of its reaction entry.
KINETICS_OUTLIER_COMPARISON = EvidenceRubric(
    name="kinetics_outlier_comparison", version=1, record_type="kinetics", checks=(),
)


# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------

#: Every rubric TCKDB runs or stamps, keyed by (name, version). Read by the
#: evaluators (``RUBRICS.get(name)``), the machine-review recipe and the API
#: vocabulary. ``startup_checked``: ``create_app`` validates it, so a rubric
#: registered without a current version stops the boot.
RUBRICS: VersionRegistry[EvidenceRubric] = VersionRegistry("trust_rubrics", startup_checked=True)
for _rubric in (
    COMPUTED_CALCULATION,
    COMPUTED_KINETICS,
    COMPUTED_THERMO,
    COMPUTED_STATMECH,
    COMPUTED_TS_STATMECH,
    COMPUTED_TRANSPORT,
    COMPUTED_TRANSITION_STATE,
    EXTERNAL_CP_COMPARISON,
    THERMO_CONSISTENCY,
    THERMO_KINETICS_CONSISTENCY,
    GIBBS_SELF_CONSISTENCY,
    HESS_CONSISTENCY,
    ISOTOPE_IDENTITY_CONSISTENCY,
    KIRCHHOFF_CONSISTENCY,
    WIDE_BASIN_CONSISTENCY,
    THERMO_OUTLIER_COMPARISON,
    FORMATION_0K_298K_CONSISTENCY,
    KINETICS_OUTLIER_COMPARISON,
):
    RUBRICS.register(_rubric.name, _rubric.version, _rubric, current=True)
del _rubric
RUBRICS.validate()
