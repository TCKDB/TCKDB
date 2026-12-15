"""Deterministic evaluator entrypoints for the trust layer.

The evaluator is a pure function over already-loaded ORM rows. It:

1. Selects the rubric for the record type.
2. Detects discrete structural hard-fail signals first (calc missing,
   calc rejected, geometry validation failed). When a hard-fail
   signal fires, the evaluator still runs every check so the report
   is complete, but forces the badge to
   :attr:`EvidenceBadge.hard_failed` and populates
   :attr:`EvidenceEvaluation.hard_fail_reason`.
3. Runs every :class:`EvidenceCheckSpec.runner` against the record,
   collecting :class:`EvidenceCheckResult` rows.
4. Computes the deterministic completeness ratio and maps it to a
   badge via :func:`label_from_completeness`.

The evaluator does not mutate scientific records and does not require
any LLM provider, API key, or external network. It is safe to call
from inside a read serializer and from offline batch jobs alike.
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.db.models.calculation import (
    Calculation,
    CalculationDependency,
    CalculationInputGeometry,
    CalculationOutputGeometry,
)
from app.db.models.common import (
    KineticsCalculationRole,
    ReactionRole,
    StatmechCalculationRole,
    ThermoCalculationRole,
    TransitionStateEntryStatus,
    TransportCalculationRole,
)
from app.db.models.energy_correction import AppliedEnergyCorrection
from app.db.models.kinetics import Kinetics, KineticsSourceCalculation
from app.db.models.reaction import ReactionEntry
from app.db.models.statmech import (
    Statmech,
    StatmechSourceCalculation,
    StatmechTorsion,
)
from app.db.models.thermo import Thermo, ThermoSourceCalculation
from app.db.models.transition_state import TransitionState, TransitionStateEntry
from app.db.models.transport import Transport, TransportSourceCalculation
from app.services.trust.models import (
    EvidenceBadge,
    EvidenceCheckKind,
    EvidenceCheckResult,
    EvidenceEvaluation,
    EvidenceOutcome,
    EvidenceRubric,
    HardFailReason,
    TransitionStateTrustContext,
    label_from_completeness,
)
from app.services.trust.rubrics import (
    RUBRICS,
    _ts_source_calculations,
    calculation_hard_fail_reason,
    get_rubric_for_record_type,
    statmech_rubric_for,
)
from app.services.trust.ts_scoped import scoped_ts_context

#: Rubric names the structural checks branch on (the owner-scoped statmech pair).
_STATMECH_RUBRIC = "computed_statmech"
_TS_STATMECH_RUBRIC = "computed_ts_statmech"


def select_rubric(record_type: str) -> Optional[EvidenceRubric]:
    """Return the active rubric for ``record_type``, or ``None`` if none defined.

    Thin wrapper around :func:`get_rubric_for_record_type` so callers
    in unrelated modules can import a single namespace.
    """
    return get_rubric_for_record_type(record_type)


def _detect_calculation_hard_fail(calc: Calculation) -> Optional[HardFailReason]:
    """Return a hard-fail reason for ``calc`` if a structural failure is present."""
    return calculation_hard_fail_reason(calc)


# Temperature bounds are checked by two predicates, not one, because ``tmin ==
# tmax`` means different things depending on what the pair describes.
#
# Neither predicate carries an upper bound. ``0 < tmin`` and the ordering are
# definitional, but a cap such as ``tmax <= 10_000`` is an expectation, and a wrong
# one. Shock-tube, detonation, plasma and re-entry chemistry legitimately exceed any cap
# we could name, and ``hard_failed`` is a public quality signal, so a cap would mark
# correct high-temperature science as structurally broken. The cap survives
# as the graded ``temperature_range_valid`` check in
# :mod:`app.services.trust.rubrics` (``EvidenceCheckKind.optional``), which lowers
# completeness and explains itself as a ``missing`` outcome in ``checks`` without
# ever labelling a record ``hard_failed``.

def validity_range_is_definitionally_invalid(tmin_k: float, tmax_k: float) -> bool:
    """Return True when a *validity range* is definitionally invalid.

    A validity range says where a datum applies. ``tmin == tmax`` is legitimate
    and common: a rate coefficient measured or computed at a single temperature
    (``k(298 K)``) has a one-point range, and TCKDB accepts experimental records
    (:class:`ScientificOriginKind.experimental`) where that is the normal shape.

    So the only definitional violations are a non-positive temperature and an
    inverted range. This matches the upload schema (``tmin_k <= tmax_k``) and the
    database (``ck_*_tmin_le_tmax``), which both already permit equality — before
    this split the read tier was the sole dissenter and would have labelled a
    single-temperature datum ``hard_failed``.
    """
    return not (0 < tmin_k <= tmax_k)


def fitting_interval_is_definitionally_invalid(t_low: float, t_high: float) -> bool:
    """Return True when a *polynomial fitting interval* is definitionally invalid.

    A fitting interval is the domain a polynomial piece is fitted over, so it
    must have width: a NASA-7 segment or NASA-9 interval spanning ``[T, T]``
    covers no temperatures and cannot be evaluated as a piece. Equality is
    degenerate here, which is exactly why it is legitimate for a validity range
    and not for this.
    """
    return not (0 < t_low < t_high)


KINETICS_REQUIRED_SOURCE_ROLES: frozenset[KineticsCalculationRole] = frozenset(
    {
        KineticsCalculationRole.reactant_energy,
        KineticsCalculationRole.product_energy,
        KineticsCalculationRole.ts_energy,
        KineticsCalculationRole.freq,
        KineticsCalculationRole.reaction_path_scan,
        KineticsCalculationRole.reaction_path_point,
    }
)


def _detect_kinetics_hard_fail(kinetics: Kinetics) -> Optional[HardFailReason]:
    """Return a hard-fail reason for ``kinetics`` if a structural failure is present."""
    reaction_entry = kinetics.reaction_entry
    if reaction_entry is None:
        return HardFailReason.missing_required_identity

    has_reactant = any(
        participant.role is ReactionRole.reactant
        for participant in reaction_entry.structure_participants
    )
    has_product = any(
        participant.role is ReactionRole.product
        for participant in reaction_entry.structure_participants
    )
    if not (has_reactant and has_product):
        return HardFailReason.missing_required_identity

    if kinetics.tmin_k is not None and kinetics.tmax_k is not None:
        if validity_range_is_definitionally_invalid(
            kinetics.tmin_k, kinetics.tmax_k
        ):
            return HardFailReason.invalid_temperature_range

    for link in kinetics.source_calculations:
        if link.role not in KINETICS_REQUIRED_SOURCE_ROLES:
            continue
        calc = link.calculation
        if calc is not None and _detect_calculation_hard_fail(calc) is not None:
            return HardFailReason.source_calculation_hard_failed_for_required_role

    return None


THERMO_REQUIRED_SOURCE_ROLES: frozenset[ThermoCalculationRole] = frozenset(
    {
        ThermoCalculationRole.opt,
        ThermoCalculationRole.freq,
    }
)

STATMECH_REQUIRED_SOURCE_ROLES: frozenset[StatmechCalculationRole] = frozenset(
    {
        StatmechCalculationRole.opt,
        StatmechCalculationRole.freq,
    }
)

def _thermo_has_representation(thermo: Thermo) -> bool:
    """Return True when scalar, NASA-7, point, NASA-9, or Wilhoit evidence exists."""
    if thermo.h298_kj_mol is not None or thermo.s298_j_mol_k is not None:
        return True
    if thermo.nasa is not None:
        coefficient_fields = (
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
        if all(getattr(thermo.nasa, field) is not None for field in coefficient_fields):
            return True
    if thermo.nasa9_intervals:
        return True
    if thermo.wilhoit is not None:
        return True
    return any(
        point.cp_j_mol_k is not None
        or point.h_kj_mol is not None
        or point.s_j_mol_k is not None
        or point.g_kj_mol is not None
        for point in thermo.points
    )


def _thermo_temperature_range_invalid(thermo: Thermo) -> bool:
    """Return True when any populated thermo temperature range is invalid.

    "Invalid" means *definitionally* invalid — non-positive, or out of order.
    A hot range is not invalid; the upper bound is a graded expectation, not a
    hard fail. See :func:`validity_range_is_definitionally_invalid` and
    :func:`fitting_interval_is_definitionally_invalid`.

    NASA-9 interval bounds (NOT NULL) are validated alongside the top-level and
    NASA-7 ranges. Wilhoit has no intrinsic piecewise range, so it only
    contributes via the top-level ``tmin_k``/``tmax_k`` bounds.
    """
    if thermo.tmin_k is not None or thermo.tmax_k is not None:
        if thermo.tmin_k is None or thermo.tmax_k is None:
            return True
        if validity_range_is_definitionally_invalid(thermo.tmin_k, thermo.tmax_k):
            return True

    for interval in thermo.nasa9_intervals:
        if fitting_interval_is_definitionally_invalid(
            interval.t_min_k, interval.t_max_k
        ):
            return True

    nasa = thermo.nasa
    if nasa is None:
        return False
    if nasa.t_low is None and nasa.t_mid is None and nasa.t_high is None:
        return False
    if nasa.t_low is None or nasa.t_mid is None or nasa.t_high is None:
        return True
    # NASA-7 additionally requires the mid-point to lie strictly inside.
    return fitting_interval_is_definitionally_invalid(
        nasa.t_low, nasa.t_mid
    ) or fitting_interval_is_definitionally_invalid(nasa.t_mid, nasa.t_high)


def _detect_thermo_hard_fail(thermo: Thermo) -> Optional[HardFailReason]:
    """Return a hard-fail reason for ``thermo`` if a structural failure is present."""
    if thermo.species_entry_id is None or thermo.species_entry is None:
        return HardFailReason.species_entry_missing

    if not _thermo_has_representation(thermo):
        return HardFailReason.no_thermo_representation_present

    if _thermo_temperature_range_invalid(thermo):
        return HardFailReason.invalid_temperature_range

    for link in thermo.source_calculations:
        if link.role not in THERMO_REQUIRED_SOURCE_ROLES:
            continue
        calc = link.calculation
        if calc is not None and _detect_calculation_hard_fail(calc) is not None:
            return HardFailReason.source_calculation_hard_failed_for_required_role

    return None


def _statmech_has_torsions_or_torsion_treatment(statmech: Statmech) -> bool:
    """Return True when a torsion the producer did not reject, or a rotor-aware treatment, implies scan evidence."""
    treatment = statmech.statmech_treatment
    treatment_value = getattr(treatment, "value", treatment)
    return any(torsion.invalidated_reason is None for torsion in statmech.torsions) or (
        isinstance(treatment_value, str)
        and ("1d" in treatment_value or "nd" in treatment_value)
    )


def _statmech_subject_hard_fail(
    statmech: Statmech, rubric: EvidenceRubric
) -> Optional[HardFailReason]:
    """Return the missing-owner reason for ``statmech`` under the rubric that is grading it.

    The subject is the one thing the two statmech rubrics disagree about: the species rubric
    needs a species entry, the transition-state rubric a transition-state entry. Everything
    after it in :func:`_detect_statmech_hard_fail` is shared.
    """
    # Keyed on the rubric's name, not its object: a later version of the same owner-scoped rubric
    # must keep the transition-state owner check, or the defect this rubric fixes comes back.
    if rubric.name == _TS_STATMECH_RUBRIC:
        if statmech.transition_state_entry_id is None or statmech.transition_state_entry is None:
            return HardFailReason.transition_state_entry_missing
        return None
    if statmech.species_entry_id is None or statmech.species_entry is None:
        return HardFailReason.species_entry_missing
    return None


def _detect_statmech_hard_fail(
    statmech: Statmech, rubric: EvidenceRubric | None = None
) -> Optional[HardFailReason]:
    """Return a hard-fail reason for ``statmech`` if a structural failure is present.

    ``rubric`` only decides which owner the record must have; every other structural check
    (external symmetry, torsion dimension, required-role source calculations) is shared.
    """
    if rubric is None:
        rubric = RUBRICS.get(_STATMECH_RUBRIC)
    subject_failure = _statmech_subject_hard_fail(statmech, rubric)
    if subject_failure is not None:
        return subject_failure

    if statmech.external_symmetry is not None and statmech.external_symmetry < 1:
        return HardFailReason.invalid_external_symmetry

    if any(torsion.dimension < 1 for torsion in statmech.torsions):
        return HardFailReason.invalid_torsion_dimension

    required_roles = set(STATMECH_REQUIRED_SOURCE_ROLES)
    if _statmech_has_torsions_or_torsion_treatment(statmech):
        required_roles.add(StatmechCalculationRole.scan)

    for link in statmech.source_calculations:
        if link.role not in required_roles:
            continue
        calc = link.calculation
        if calc is not None and _detect_calculation_hard_fail(calc) is not None:
            return HardFailReason.source_calculation_hard_failed_for_required_role

    for torsion in statmech.torsions:
        if torsion.invalidated_reason is not None:
            continue
        calc = torsion.source_scan_calculation
        if calc is not None and _detect_calculation_hard_fail(calc) is not None:
            return HardFailReason.source_calculation_hard_failed_for_required_role

    return None


def _transport_has_property(transport: Transport) -> bool:
    """Return True when at least one structured transport property is populated."""
    return (
        transport.sigma_angstrom is not None
        or transport.epsilon_over_k_k is not None
        or transport.dipole_debye is not None
        or transport.polarizability_angstrom3 is not None
        or transport.rotational_relaxation is not None
    )


def _transport_has_invalid_lj_pair(transport: Transport) -> bool:
    """Return True when exactly one LJ pair field is populated."""
    return (transport.sigma_angstrom is None) != (transport.epsilon_over_k_k is None)


def _transport_hard_fail_source_roles(
    transport: Transport,
) -> frozenset[TransportCalculationRole]:
    """Return source roles whose linked calculation failure should hard-fail."""
    roles = {TransportCalculationRole.full_transport}
    if transport.dipole_debye is not None:
        roles.add(TransportCalculationRole.dipole)
    if transport.polarizability_angstrom3 is not None:
        roles.add(TransportCalculationRole.polarizability)
    if _transport_has_property(transport):
        roles.add(TransportCalculationRole.supporting_geometry)
    return frozenset(roles)


def _detect_transport_hard_fail(transport: Transport) -> Optional[HardFailReason]:
    """Return a hard-fail reason for ``transport`` if a structural failure is present."""
    if transport.species_entry_id is None or transport.species_entry is None:
        return HardFailReason.species_entry_missing

    if not _transport_has_property(transport):
        return HardFailReason.no_transport_property_present

    if _transport_has_invalid_lj_pair(transport):
        return HardFailReason.invalid_lj_pair

    required_roles = _transport_hard_fail_source_roles(transport)
    for link in transport.source_calculations:
        if link.role not in required_roles:
            continue
        calc = link.calculation
        if calc is not None and _detect_calculation_hard_fail(calc) is not None:
            return HardFailReason.source_calculation_hard_failed_for_required_role

    return None


def _aggregate_results(
    rubric: EvidenceRubric,
    check_results: tuple[EvidenceCheckResult, ...],
) -> tuple[
    dict[str, EvidenceOutcome],
    int,
    int,
    float,
    bool,
]:
    """Map each check to its outcome and compute the completeness ratio.

    Returns ``(checks, passed_count, possible_count, completeness,
    all_required_passed)``.

    ``checks`` is keyed by check name and valued by the outcome that
    check produced, in the order ``check_results`` arrives — which is
    :attr:`EvidenceRubric.checks` order, because every entrypoint builds
    ``check_results`` by iterating the rubric. That ordering is part of
    the public contract (see :class:`EvidenceEvaluation`), so this
    function must never sort or regroup.

    A warning-kind check is recorded only when it actually fires. It
    carries zero weight either way, and recording a non-fired one as
    ``passed`` would put a name in the map that ``passed_count`` does
    not count.
    """
    checks: dict[str, EvidenceOutcome] = {}

    passed_count = 0
    missing_count = 0
    passed_weight = 0
    possible_weight = 0
    all_required_passed = True

    for result in check_results:
        if result.outcome is EvidenceOutcome.not_applicable:
            checks[result.name] = EvidenceOutcome.not_applicable
            continue
        if result.kind is EvidenceCheckKind.warning:
            if result.outcome is EvidenceOutcome.warning:
                checks[result.name] = EvidenceOutcome.warning
            continue
        # required / optional
        possible_weight += result.weight
        if result.outcome is EvidenceOutcome.passed:
            checks[result.name] = EvidenceOutcome.passed
            passed_count += 1
            passed_weight += result.weight
        elif result.outcome is EvidenceOutcome.warning:
            # required/optional checks should not return warning, but
            # be defensive: treat as a soft pass for now and record the warning.
            checks[result.name] = EvidenceOutcome.warning
            possible_weight -= result.weight  # do not count toward ratio
        else:
            checks[result.name] = EvidenceOutcome.missing
            missing_count += 1
            if result.kind is EvidenceCheckKind.required:
                all_required_passed = False

    completeness = passed_weight / possible_weight if possible_weight > 0 else 0.0
    completeness = round(completeness, 4)

    return (
        checks,
        passed_count,
        passed_count + missing_count,
        completeness,
        all_required_passed,
    )


def _all_not_applicable(rubric: EvidenceRubric) -> dict[str, EvidenceOutcome]:
    """Return the check map for an evaluation that ran no check at all.

    Used by the structural hard-fail shortcuts: the record the rubric
    would have graded is absent, so every check is unanswerable rather
    than failed.
    """
    return {spec.name: EvidenceOutcome.not_applicable for spec in rubric.checks}


def _empty_evaluation_for_missing_calculation(
    calculation_id: Optional[int],
    rubric: EvidenceRubric,
) -> EvidenceEvaluation:
    """Return a structured ``hard_failed`` evaluation for a missing calculation.

    The evaluator never raises on a missing record — it returns a
    structured hard-fail so the read API can surface "no such record"
    as a trust signal instead of a 5xx.
    """
    return EvidenceEvaluation(
        record_type=rubric.record_type,
        record_id=calculation_id,
        rubric=rubric.name,
        rubric_version=rubric.version,
        label=EvidenceBadge.hard_failed,
        checks=_all_not_applicable(rubric),
        passed_count=0,
        possible_count=0,
        evidence_completeness=0.0,
        is_certified=False,
        hard_fail_reason=HardFailReason.calculation_missing,
        check_results=(),
    )


def _empty_evaluation_for_missing_kinetics(
    kinetics_id: Optional[int],
    rubric: EvidenceRubric,
) -> EvidenceEvaluation:
    """Return a structured ``hard_failed`` evaluation for a missing kinetics row."""
    return EvidenceEvaluation(
        record_type=rubric.record_type,
        record_id=kinetics_id,
        rubric=rubric.name,
        rubric_version=rubric.version,
        label=EvidenceBadge.hard_failed,
        checks=_all_not_applicable(rubric),
        passed_count=0,
        possible_count=0,
        evidence_completeness=0.0,
        is_certified=False,
        hard_fail_reason=HardFailReason.kinetics_missing,
        check_results=(),
    )


def _empty_evaluation_for_missing_thermo(
    thermo_id: Optional[int],
    rubric: EvidenceRubric,
) -> EvidenceEvaluation:
    """Return a structured ``hard_failed`` evaluation for a missing thermo row."""
    return EvidenceEvaluation(
        record_type=rubric.record_type,
        record_id=thermo_id,
        rubric=rubric.name,
        rubric_version=rubric.version,
        label=EvidenceBadge.hard_failed,
        checks=_all_not_applicable(rubric),
        passed_count=0,
        possible_count=0,
        evidence_completeness=0.0,
        is_certified=False,
        hard_fail_reason=HardFailReason.thermo_missing,
        check_results=(),
    )


def _empty_evaluation_for_missing_statmech(
    statmech_id: Optional[int],
    rubric: EvidenceRubric,
) -> EvidenceEvaluation:
    """Return a structured ``hard_failed`` evaluation for a missing statmech row."""
    return EvidenceEvaluation(
        record_type=rubric.record_type,
        record_id=statmech_id,
        rubric=rubric.name,
        rubric_version=rubric.version,
        label=EvidenceBadge.hard_failed,
        checks=_all_not_applicable(rubric),
        passed_count=0,
        possible_count=0,
        evidence_completeness=0.0,
        is_certified=False,
        hard_fail_reason=HardFailReason.statmech_missing,
        check_results=(),
    )


def _empty_evaluation_for_missing_transition_state_entry(
    ts_entry_id: Optional[int],
    rubric: EvidenceRubric,
    reason: HardFailReason = HardFailReason.transition_state_entry_missing,
) -> EvidenceEvaluation:
    """Return a structured ``hard_failed`` evaluation for a missing TS entry."""
    return EvidenceEvaluation(
        record_type=rubric.record_type,
        record_id=ts_entry_id,
        rubric=rubric.name,
        rubric_version=rubric.version,
        label=EvidenceBadge.hard_failed,
        checks=_all_not_applicable(rubric),
        passed_count=0,
        possible_count=0,
        evidence_completeness=0.0,
        is_certified=False,
        hard_fail_reason=reason,
        check_results=(),
    )


def _detect_transition_state_entry_hard_fail(
    ts_entry: TransitionStateEntry,
) -> Optional[HardFailReason]:
    """Return a hard-fail reason for ``ts_entry`` if a structural failure is present.

    Mirrors §6.1 of the TS rubric spec. The set is intentionally narrow —
    only discrete, evidenced structural failures qualify. Missing IRC,
    missing path-search, missing SP, missing review, and missing
    SMILES/mol must NOT hard-fail here.
    """
    if ts_entry.transition_state_id is None or ts_entry.transition_state is None:
        return HardFailReason.transition_state_parent_missing

    parent = ts_entry.transition_state
    if parent.reaction_entry_id is None or parent.reaction_entry is None:
        return HardFailReason.reaction_entry_missing

    if ts_entry.status is TransitionStateEntryStatus.rejected:
        return HardFailReason.ts_entry_status_rejected

    if ts_entry.multiplicity is not None and ts_entry.multiplicity < 1:
        return HardFailReason.multiplicity_invalid

    source = _ts_source_calculations(ts_entry)

    # An automated geometry-validation failure on a source calculation is not a hard fail from rubric v3 on: it is a
    # heuristic observation (see ``_detect_calculation_hard_fail``) and stays a ``warning`` on
    # ``geometry_validation_not_failed_for_source_calculations``.

    # If every source calc is itself a hard fail at the calculation rubric
    # level, the TS entry inherits a hard fail.
    if source and all(
        _detect_calculation_hard_fail(calc) is not None for calc in source
    ):
        return HardFailReason.all_source_calculations_hard_failed

    # The badge issues NO stationary-point verdict from rubric v3 on (it no longer hard-fails on a frequency result, and it
    # certifies nothing either). A saddle claim is about a *declared target*: the geometry it evaluates, the role bundle
    # that supports it, the surface, a usable source and the owner's persisted treatment of extra modes. The
    # badge has none of those, only "some frequency result is attached", and both ways of reading that were wrong:
    #
    # * "the representative (latest) result decides" lets a bad rerun on another geometry condemn a coherent older
    #   bundle, and lets an unusable newer result hide a genuine disproof;
    # * "every attached result must contradict" lets a rejected or unrelated older one-mode result rescue a record whose
    #   own bundle is disproved, and ignores curvature stored on optimisation and composite jobs.
    #
    # The scoped judgement is the task-aware structure assessment (``structure_selection.assessment``), which pins the
    # geometry, ignores unusable and other-geometry results, reads opt/composite characterisation on its output
    # geometry, keeps a same-target disagreement unresolved and applies authorized adjudications. It answers at
    # ``POST /scientific/transition-state-entries/{ref}/evidence/select``. The graded checks below still report what was
    # recorded (count, designation, structural flag), which is presence, not certification. The two HardFailReason
    # members for the old rule remain so stored version-2 results parse; they are no longer produced.

    return None


def _empty_evaluation_for_missing_transport(
    transport_id: Optional[int],
    rubric: EvidenceRubric,
) -> EvidenceEvaluation:
    """Return a structured ``hard_failed`` evaluation for a missing transport row."""
    return EvidenceEvaluation(
        record_type=rubric.record_type,
        record_id=transport_id,
        rubric=rubric.name,
        rubric_version=rubric.version,
        label=EvidenceBadge.hard_failed,
        checks=_all_not_applicable(rubric),
        passed_count=0,
        possible_count=0,
        evidence_completeness=0.0,
        is_certified=False,
        hard_fail_reason=HardFailReason.transport_missing,
        check_results=(),
    )


def evaluate_loaded_calculation(
    calculation: Calculation | None,
) -> EvidenceEvaluation:
    """Evaluate deterministic evidence completeness for a loaded calculation.

    This entrypoint is pure over the ORM object graph it receives: it
    does not perform a lookup and the check runners must not issue
    their own queries. Callers are responsible for eager-loading the
    relationships required by ``computed_calculation``.
    """
    rubric = RUBRICS.get("computed_calculation")
    if calculation is None:
        return _empty_evaluation_for_missing_calculation(None, rubric)

    hard_fail = _detect_calculation_hard_fail(calculation)

    check_results: list[EvidenceCheckResult] = []
    for spec in rubric.checks:
        outcome = spec.runner(calculation)
        check_results.append(
            EvidenceCheckResult(
                name=spec.name,
                outcome=outcome,
                kind=spec.kind,
                weight=spec.weight,
                explain=spec.explain,
            )
        )

    results_tuple = tuple(check_results)
    (
        checks,
        passed_count,
        possible_count,
        completeness,
        all_required_passed,
    ) = _aggregate_results(rubric, results_tuple)

    if hard_fail is not None:
        label = EvidenceBadge.hard_failed
    else:
        label = label_from_completeness(
            completeness,
            all_required_passed=all_required_passed,
        )

    return EvidenceEvaluation(
        record_type=rubric.record_type,
        record_id=calculation.id,
        rubric=rubric.name,
        rubric_version=rubric.version,
        label=label,
        checks=checks,
        passed_count=passed_count,
        possible_count=possible_count,
        evidence_completeness=completeness,
        is_certified=False,
        hard_fail_reason=hard_fail,
        check_results=results_tuple,
    )


def evaluate_loaded_kinetics(
    kinetics: Kinetics | None,
) -> EvidenceEvaluation:
    """Evaluate deterministic evidence completeness for a loaded kinetics record.

    This entrypoint is pure over the ORM object graph it receives: it
    does not perform a lookup and the check runners must not issue
    their own queries. Callers are responsible for eager-loading the
    relationships required by ``computed_kinetics``.
    """
    rubric = RUBRICS.get("computed_kinetics")
    if kinetics is None:
        return _empty_evaluation_for_missing_kinetics(None, rubric)

    hard_fail = _detect_kinetics_hard_fail(kinetics)

    check_results: list[EvidenceCheckResult] = []
    for spec in rubric.checks:
        outcome = spec.runner(kinetics)
        check_results.append(
            EvidenceCheckResult(
                name=spec.name,
                outcome=outcome,
                kind=spec.kind,
                weight=spec.weight,
                explain=spec.explain,
            )
        )

    results_tuple = tuple(check_results)
    (
        checks,
        passed_count,
        possible_count,
        completeness,
        all_required_passed,
    ) = _aggregate_results(rubric, results_tuple)

    if hard_fail is not None:
        label = EvidenceBadge.hard_failed
    else:
        label = label_from_completeness(
            completeness,
            all_required_passed=all_required_passed,
        )

    return EvidenceEvaluation(
        record_type=rubric.record_type,
        record_id=kinetics.id,
        rubric=rubric.name,
        rubric_version=rubric.version,
        label=label,
        checks=checks,
        passed_count=passed_count,
        possible_count=possible_count,
        evidence_completeness=completeness,
        is_certified=False,
        hard_fail_reason=hard_fail,
        check_results=results_tuple,
    )


def evaluate_loaded_thermo(
    thermo: Thermo | None,
) -> EvidenceEvaluation:
    """Evaluate deterministic evidence completeness for a loaded thermo record.

    This entrypoint is pure over the ORM object graph it receives: it
    does not perform a lookup and the check runners must not issue
    their own queries. Callers are responsible for eager-loading the
    relationships required by ``computed_thermo``.
    """
    rubric = RUBRICS.get("computed_thermo")
    if thermo is None:
        return _empty_evaluation_for_missing_thermo(None, rubric)

    hard_fail = _detect_thermo_hard_fail(thermo)

    check_results: list[EvidenceCheckResult] = []
    for spec in rubric.checks:
        outcome = spec.runner(thermo)
        check_results.append(
            EvidenceCheckResult(
                name=spec.name,
                outcome=outcome,
                kind=spec.kind,
                weight=spec.weight,
                explain=spec.explain,
            )
        )

    results_tuple = tuple(check_results)
    (
        checks,
        passed_count,
        possible_count,
        completeness,
        all_required_passed,
    ) = _aggregate_results(rubric, results_tuple)

    if hard_fail is not None:
        label = EvidenceBadge.hard_failed
    else:
        label = label_from_completeness(
            completeness,
            all_required_passed=all_required_passed,
        )

    return EvidenceEvaluation(
        record_type=rubric.record_type,
        record_id=thermo.id,
        rubric=rubric.name,
        rubric_version=rubric.version,
        label=label,
        checks=checks,
        passed_count=passed_count,
        possible_count=possible_count,
        evidence_completeness=completeness,
        is_certified=False,
        hard_fail_reason=hard_fail,
        check_results=results_tuple,
    )


def evaluate_loaded_statmech(
    statmech: Statmech | None,
) -> EvidenceEvaluation:
    """Evaluate deterministic evidence completeness for a loaded statmech record.

    The rubric is chosen by the record's owner (:func:`statmech_rubric_for`): a
    species-owned record is graded by ``computed_statmech``, a transition-state-owned
    one by ``computed_ts_statmech``.

    This entrypoint is pure over the ORM object graph it receives: it
    does not perform a lookup and the check runners must not issue
    their own queries. Callers are responsible for eager-loading the
    relationships required by the record's computed statmech rubric
    (the owning species entry or transition-state entry among them).
    """
    if statmech is None:
        return _empty_evaluation_for_missing_statmech(None, RUBRICS.get("computed_statmech"))
    return evaluate_loaded_statmech_under(statmech, RUBRICS.get(statmech_rubric_for(statmech)))


def evaluate_loaded_statmech_under(
    statmech: Statmech,
    rubric: EvidenceRubric,
) -> EvidenceEvaluation:
    """Evaluate ``statmech`` under an explicitly named statmech rubric.

    :func:`evaluate_loaded_statmech` is this with the owner's rubric. Naming the rubric lets
    a test reconstruct a review stored under the other rubric (the stale-assessment mechanism
    compares what a review was made under with what is current). Nothing on a read path
    should call this directly.
    """
    hard_fail = _detect_statmech_hard_fail(statmech, rubric)

    check_results: list[EvidenceCheckResult] = []
    for spec in rubric.checks:
        outcome = spec.runner(statmech)
        check_results.append(
            EvidenceCheckResult(
                name=spec.name,
                outcome=outcome,
                kind=spec.kind,
                weight=spec.weight,
                explain=spec.explain,
            )
        )

    results_tuple = tuple(check_results)
    (
        checks,
        passed_count,
        possible_count,
        completeness,
        all_required_passed,
    ) = _aggregate_results(rubric, results_tuple)

    if hard_fail is not None:
        label = EvidenceBadge.hard_failed
    else:
        label = label_from_completeness(
            completeness,
            all_required_passed=all_required_passed,
        )

    return EvidenceEvaluation(
        record_type=rubric.record_type,
        record_id=statmech.id,
        rubric=rubric.name,
        rubric_version=rubric.version,
        label=label,
        checks=checks,
        passed_count=passed_count,
        possible_count=possible_count,
        evidence_completeness=completeness,
        is_certified=False,
        hard_fail_reason=hard_fail,
        check_results=results_tuple,
    )


def evaluate_loaded_transport(
    transport: Transport | None,
) -> EvidenceEvaluation:
    """Evaluate deterministic evidence completeness for a loaded transport record.

    This entrypoint is pure over the ORM object graph it receives: it
    does not perform a lookup and the check runners must not issue
    their own queries. Callers are responsible for eager-loading the
    relationships required by ``computed_transport``.
    """
    rubric = RUBRICS.get("computed_transport")
    if transport is None:
        return _empty_evaluation_for_missing_transport(None, rubric)

    hard_fail = _detect_transport_hard_fail(transport)

    check_results: list[EvidenceCheckResult] = []
    for spec in rubric.checks:
        outcome = spec.runner(transport)
        check_results.append(
            EvidenceCheckResult(
                name=spec.name,
                outcome=outcome,
                kind=spec.kind,
                weight=spec.weight,
                explain=spec.explain,
            )
        )

    results_tuple = tuple(check_results)
    (
        checks,
        passed_count,
        possible_count,
        completeness,
        all_required_passed,
    ) = _aggregate_results(rubric, results_tuple)

    if hard_fail is not None:
        label = EvidenceBadge.hard_failed
    else:
        label = label_from_completeness(
            completeness,
            all_required_passed=all_required_passed,
        )

    return EvidenceEvaluation(
        record_type=rubric.record_type,
        record_id=transport.id,
        rubric=rubric.name,
        rubric_version=rubric.version,
        label=label,
        checks=checks,
        passed_count=passed_count,
        possible_count=possible_count,
        evidence_completeness=completeness,
        is_certified=False,
        hard_fail_reason=hard_fail,
        check_results=results_tuple,
    )


def evaluate_loaded_transition_state_entry(
    transition_state_entry: TransitionStateEntry | None,
    *,
    context: TransitionStateTrustContext,
) -> EvidenceEvaluation:
    """Evaluate deterministic evidence completeness for a loaded TS entry.

    Pure over the ORM object graph it receives — no queries are issued
    from inside this function or any check runner. Callers (typically the
    read serializer or the session/id wrapper below) are responsible for
    eager-loading the relationships required by
    ``computed_transition_state``: the parent ``TransitionState`` and
    its ``ReactionEntry`` (and that entry's ``ChemReaction``), the
    directly-attached ``calculations`` with their result blocks,
    ``geometry_validation``, ``artifacts``, ``parent_dependencies`` /
    ``child_dependencies`` (both directions), and the linked calcs along
    each dependency edge.

    ``context`` is required and has no default: it carries the scoped structure assessment and the declared
    curvature pins the rubric reads, computed by the caller because runners never query. A caller that has no
    assessment to offer passes :func:`app.services.trust.ts_scoped.not_assessed_on_lists_context`, which says so out
    loud; it cannot fall back to the unscoped answer by omission.
    """
    rubric = RUBRICS.get("computed_transition_state")
    if transition_state_entry is None:
        return _empty_evaluation_for_missing_transition_state_entry(None, rubric)

    hard_fail = _detect_transition_state_entry_hard_fail(transition_state_entry)

    check_results: list[EvidenceCheckResult] = []
    for spec in rubric.checks:
        outcome = spec.runner(transition_state_entry, context)
        check_results.append(
            EvidenceCheckResult(
                name=spec.name,
                outcome=outcome,
                kind=spec.kind,
                weight=spec.weight,
                explain=spec.explain,
            )
        )

    results_tuple = tuple(check_results)
    (
        checks,
        passed_count,
        possible_count,
        completeness,
        all_required_passed,
    ) = _aggregate_results(rubric, results_tuple)

    if hard_fail is not None:
        label = EvidenceBadge.hard_failed
    else:
        label = label_from_completeness(
            completeness,
            all_required_passed=all_required_passed,
        )

    return EvidenceEvaluation(
        record_type=rubric.record_type,
        record_id=transition_state_entry.id,
        rubric=rubric.name,
        rubric_version=rubric.version,
        label=label,
        checks=checks,
        passed_count=passed_count,
        possible_count=possible_count,
        evidence_completeness=completeness,
        is_certified=False,
        hard_fail_reason=hard_fail,
        check_results=results_tuple,
    )


def evaluate_computed_calculation(
    session: Session,
    calculation_id: int,
) -> EvidenceEvaluation:
    """Evaluate deterministic evidence completeness for one computed calculation.

    Backward-compatible session/id wrapper around
    :func:`evaluate_loaded_calculation`. The wrapper performs the one
    explicit lookup required by the legacy API; read serializers that
    already have a loaded calculation should call
    :func:`evaluate_loaded_calculation` directly.
    """
    calculation: Optional[Calculation] = session.get(Calculation, calculation_id)
    if calculation is None:
        return _empty_evaluation_for_missing_calculation(
            calculation_id, RUBRICS.get("computed_calculation")
        )
    return evaluate_loaded_calculation(calculation)


def evaluate_computed_kinetics(
    session: Session,
    kinetics_id: int,
) -> EvidenceEvaluation:
    """Evaluate deterministic evidence completeness for one computed kinetics row."""
    statement = (
        select(Kinetics)
        .where(Kinetics.id == kinetics_id)
        .options(
            selectinload(Kinetics.barrierless_treatment),
            selectinload(Kinetics.artifacts),
            selectinload(Kinetics.reaction_entry).selectinload(
                ReactionEntry.structure_participants
            ),
            selectinload(Kinetics.source_calculations)
            .selectinload(KineticsSourceCalculation.calculation)
            .selectinload(Calculation.artifacts),
            selectinload(Kinetics.source_calculations)
            .selectinload(KineticsSourceCalculation.calculation)
            .selectinload(Calculation.geometry_validation),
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
            .selectinload(Calculation.irc_result),
            selectinload(Kinetics.source_calculations)
            .selectinload(KineticsSourceCalculation.calculation)
            .selectinload(Calculation.scan_result),
            selectinload(Kinetics.source_calculations)
            .selectinload(KineticsSourceCalculation.calculation)
            .selectinload(Calculation.path_search_result),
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
    )
    kinetics = session.scalars(statement).one_or_none()
    if kinetics is None:
        return _empty_evaluation_for_missing_kinetics(kinetics_id, RUBRICS.get("computed_kinetics"))
    return evaluate_loaded_kinetics(kinetics)


def evaluate_computed_thermo(
    session: Session,
    thermo_id: int,
) -> EvidenceEvaluation:
    """Evaluate deterministic evidence completeness for one computed thermo row."""
    statement = (
        select(Thermo)
        .where(Thermo.id == thermo_id)
        .options(
            selectinload(Thermo.species_entry),
            selectinload(Thermo.nasa),
            selectinload(Thermo.points),
            selectinload(Thermo.nasa9_intervals),
            selectinload(Thermo.wilhoit),
            selectinload(Thermo.source_calculations)
            .selectinload(ThermoSourceCalculation.calculation)
            .selectinload(Calculation.artifacts),
            selectinload(Thermo.source_calculations)
            .selectinload(ThermoSourceCalculation.calculation)
            .selectinload(Calculation.geometry_validation),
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
            .selectinload(Calculation.irc_result),
            selectinload(Thermo.source_calculations)
            .selectinload(ThermoSourceCalculation.calculation)
            .selectinload(Calculation.scan_result),
            selectinload(Thermo.source_calculations)
            .selectinload(ThermoSourceCalculation.calculation)
            .selectinload(Calculation.path_search_result),
            selectinload(Thermo.source_calculations)
            .selectinload(ThermoSourceCalculation.calculation)
            .selectinload(Calculation.child_dependencies)
            .selectinload(CalculationDependency.parent_calculation)
            .selectinload(Calculation.geometry_validation),
            selectinload(Thermo.source_calculations)
            .selectinload(ThermoSourceCalculation.calculation)
            .selectinload(Calculation.input_geometries)
            .selectinload(CalculationInputGeometry.geometry),
            selectinload(Thermo.source_calculations)
            .selectinload(ThermoSourceCalculation.calculation)
            .selectinload(Calculation.output_geometries)
            .selectinload(CalculationOutputGeometry.geometry),
            selectinload(Thermo.applied_energy_corrections).selectinload(
                AppliedEnergyCorrection.scheme
            ),
        )
    )
    thermo = session.scalars(statement).one_or_none()
    if thermo is None:
        return _empty_evaluation_for_missing_thermo(thermo_id, RUBRICS.get("computed_thermo"))
    return evaluate_loaded_thermo(thermo)


def evaluate_computed_statmech(
    session: Session,
    statmech_id: int,
) -> EvidenceEvaluation:
    """Evaluate deterministic evidence completeness for one computed statmech row."""
    statement = (
        select(Statmech)
        .where(Statmech.id == statmech_id)
        .options(
            selectinload(Statmech.species_entry),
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
            .selectinload(Calculation.artifacts),
            selectinload(Statmech.source_calculations)
            .selectinload(StatmechSourceCalculation.calculation)
            .selectinload(Calculation.geometry_validation),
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
            selectinload(Statmech.source_calculations)
            .selectinload(StatmechSourceCalculation.calculation)
            .selectinload(Calculation.input_geometries)
            .selectinload(CalculationInputGeometry.geometry),
            selectinload(Statmech.source_calculations)
            .selectinload(StatmechSourceCalculation.calculation)
            .selectinload(Calculation.output_geometries)
            .selectinload(CalculationOutputGeometry.geometry),
        )
    )
    statmech = session.scalars(statement).one_or_none()
    if statmech is None:
        return _empty_evaluation_for_missing_statmech(statmech_id, RUBRICS.get("computed_statmech"))
    return evaluate_loaded_statmech(statmech)


def evaluate_computed_transport(
    session: Session,
    transport_id: int,
) -> EvidenceEvaluation:
    """Evaluate deterministic evidence completeness for one computed transport row."""
    statement = (
        select(Transport)
        .where(Transport.id == transport_id)
        .options(
            selectinload(Transport.species_entry),
            selectinload(Transport.source_calculations)
            .selectinload(TransportSourceCalculation.calculation)
            .selectinload(Calculation.artifacts),
            selectinload(Transport.source_calculations)
            .selectinload(TransportSourceCalculation.calculation)
            .selectinload(Calculation.geometry_validation),
            selectinload(Transport.source_calculations)
            .selectinload(TransportSourceCalculation.calculation)
            .selectinload(Calculation.sp_result),
            selectinload(Transport.source_calculations)
            .selectinload(TransportSourceCalculation.calculation)
            .selectinload(Calculation.opt_result),
            selectinload(Transport.source_calculations)
            .selectinload(TransportSourceCalculation.calculation)
            .selectinload(Calculation.freq_result),
            selectinload(Transport.source_calculations)
            .selectinload(TransportSourceCalculation.calculation)
            .selectinload(Calculation.irc_result),
            selectinload(Transport.source_calculations)
            .selectinload(TransportSourceCalculation.calculation)
            .selectinload(Calculation.scan_result),
            selectinload(Transport.source_calculations)
            .selectinload(TransportSourceCalculation.calculation)
            .selectinload(Calculation.path_search_result),
            selectinload(Transport.source_calculations)
            .selectinload(TransportSourceCalculation.calculation)
            .selectinload(Calculation.child_dependencies)
            .selectinload(CalculationDependency.parent_calculation)
            .selectinload(Calculation.geometry_validation),
            selectinload(Transport.source_calculations)
            .selectinload(TransportSourceCalculation.calculation)
            .selectinload(Calculation.input_geometries)
            .selectinload(CalculationInputGeometry.geometry),
            selectinload(Transport.source_calculations)
            .selectinload(TransportSourceCalculation.calculation)
            .selectinload(Calculation.output_geometries)
            .selectinload(CalculationOutputGeometry.geometry),
        )
    )
    transport = session.scalars(statement).one_or_none()
    if transport is None:
        return _empty_evaluation_for_missing_transport(
            transport_id, RUBRICS.get("computed_transport")
        )
    return evaluate_loaded_transport(transport)


def evaluate_computed_transition_state_entry(
    session: Session,
    transition_state_entry_id: int,
) -> EvidenceEvaluation:
    """Evaluate deterministic evidence completeness for one TS entry.

    Session/id wrapper around :func:`evaluate_loaded_transition_state_entry`.
    The wrapper eager-loads the graph the rubric inspects so the loaded
    evaluator and its check runners issue no further queries. Read
    serializers that already have a loaded TS entry should call the
    loaded evaluator directly to avoid the duplicate query.
    """
    statement = (
        select(TransitionStateEntry)
        .where(TransitionStateEntry.id == transition_state_entry_id)
        .options(
            selectinload(TransitionStateEntry.transition_state)
            .selectinload(TransitionState.reaction_entry)
            .selectinload(ReactionEntry.reaction),
            selectinload(TransitionStateEntry.calculations).selectinload(
                Calculation.artifacts
            ),
            selectinload(TransitionStateEntry.calculations).selectinload(
                Calculation.geometry_validation
            ),
            selectinload(TransitionStateEntry.calculations).selectinload(
                Calculation.sp_result
            ),
            selectinload(TransitionStateEntry.calculations).selectinload(
                Calculation.opt_result
            ),
            selectinload(TransitionStateEntry.calculations).selectinload(
                Calculation.freq_result
            ),
            selectinload(TransitionStateEntry.calculations).selectinload(
                Calculation.irc_result
            ),
            selectinload(TransitionStateEntry.calculations).selectinload(
                Calculation.scan_result
            ),
            selectinload(TransitionStateEntry.calculations).selectinload(
                Calculation.path_search_result
            ),
            selectinload(TransitionStateEntry.calculations)
            .selectinload(Calculation.parent_dependencies)
            .selectinload(CalculationDependency.child_calculation)
            .selectinload(Calculation.artifacts),
            selectinload(TransitionStateEntry.calculations)
            .selectinload(Calculation.parent_dependencies)
            .selectinload(CalculationDependency.child_calculation)
            .selectinload(Calculation.geometry_validation),
            selectinload(TransitionStateEntry.calculations)
            .selectinload(Calculation.parent_dependencies)
            .selectinload(CalculationDependency.child_calculation)
            .selectinload(Calculation.sp_result),
            selectinload(TransitionStateEntry.calculations)
            .selectinload(Calculation.parent_dependencies)
            .selectinload(CalculationDependency.child_calculation)
            .selectinload(Calculation.opt_result),
            selectinload(TransitionStateEntry.calculations)
            .selectinload(Calculation.parent_dependencies)
            .selectinload(CalculationDependency.child_calculation)
            .selectinload(Calculation.freq_result),
            selectinload(TransitionStateEntry.calculations)
            .selectinload(Calculation.parent_dependencies)
            .selectinload(CalculationDependency.child_calculation)
            .selectinload(Calculation.irc_result),
            selectinload(TransitionStateEntry.calculations)
            .selectinload(Calculation.parent_dependencies)
            .selectinload(CalculationDependency.child_calculation)
            .selectinload(Calculation.path_search_result),
            selectinload(TransitionStateEntry.calculations)
            .selectinload(Calculation.child_dependencies)
            .selectinload(CalculationDependency.parent_calculation)
            .selectinload(Calculation.artifacts),
            selectinload(TransitionStateEntry.calculations)
            .selectinload(Calculation.child_dependencies)
            .selectinload(CalculationDependency.parent_calculation)
            .selectinload(Calculation.geometry_validation),
            selectinload(TransitionStateEntry.calculations)
            .selectinload(Calculation.child_dependencies)
            .selectinload(CalculationDependency.parent_calculation)
            .selectinload(Calculation.sp_result),
            selectinload(TransitionStateEntry.calculations)
            .selectinload(Calculation.child_dependencies)
            .selectinload(CalculationDependency.parent_calculation)
            .selectinload(Calculation.opt_result),
            selectinload(TransitionStateEntry.calculations)
            .selectinload(Calculation.child_dependencies)
            .selectinload(CalculationDependency.parent_calculation)
            .selectinload(Calculation.freq_result),
            selectinload(TransitionStateEntry.calculations)
            .selectinload(Calculation.child_dependencies)
            .selectinload(CalculationDependency.parent_calculation)
            .selectinload(Calculation.scan_result),
            selectinload(TransitionStateEntry.calculations)
            .selectinload(Calculation.child_dependencies)
            .selectinload(CalculationDependency.parent_calculation)
            .selectinload(Calculation.path_search_result),
        )
    )
    ts_entry = session.scalars(statement).one_or_none()
    if ts_entry is None:
        return _empty_evaluation_for_missing_transition_state_entry(
            transition_state_entry_id, RUBRICS.get("computed_transition_state")
        )
    return evaluate_loaded_transition_state_entry(ts_entry, context=scoped_ts_context(session, ts_entry))
