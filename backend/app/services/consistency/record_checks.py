"""Single-record scientific checks the server runs itself, and what each one stores.

A deposit and an evidence recheck call :func:`run_record_checks` for the records they touched. Each check runs in
its own SAVEPOINT; one that fails is stored as ``not_run`` with a code and never raises, so a check can never fail a
deposit. The result is appended with the check's outcome and code on the ``record_machine_review`` row, and a run whose
inputs are the ones the latest row was made from appends nothing.

Only the checks whose own reading is a plain yes or no are run here: the wide basin, the isotope identity, the Gibbs
point identity, the comparison of a formation enthalpy at 0 K with the one at 298.15 K, and the comparison of a computed
formation enthalpy and rate with the other calculation-backed values of its entry. The checks that report residuals without a tolerance, and those that need an explicit mapping or outside
data, are run on request only.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload
from tckdb_schemas.fragments.version import VersionRef

from app.db.models.calculation import Calculation, CalculationInputGeometry, CalculationOutputGeometry
from app.db.models.common import ScientificCheckOutcome, SubmissionRecordType
from app.db.models.geometry import Geometry
from app.db.models.kinetics import Kinetics
from app.db.models.species import ConformerGroup, SpeciesEntry
from app.db.models.statmech import Statmech
from app.db.models.thermo import Thermo, ThermoSourceCalculation
from app.services.consistency import formation_0k, gibbs, isotope_identity, kinetics_outlier, thermo_outlier, wide_basin
from app.services.consistency.core import RUNNER_LOGIC_VERSION, AdvisoryResult, latest_recorded, record_result
from app.services.consistency.engine import ConfigurationError
from app.services.machine_review.context_hash import MachineReviewEvidenceContext, build_machine_review_context_hash
from app.services.machine_review.persistence import create_record_machine_review_row
from app.services.machine_review.query import (
    SCIENTIFIC_CHECK_PROVIDER,
    MachineReviewRecordFamily,
    get_latest_record_machine_review_row,
)
from app.services.machine_review.read_model import RecordMachineReview
from app.services.machine_review.recipe import active_rubric
from app.services.machine_review.schemas import MachineReviewStatus
from app.services.trust.rubrics import (
    FORMATION_0K_298K_CONSISTENCY,
    GIBBS_SELF_CONSISTENCY,
    ISOTOPE_IDENTITY_CONSISTENCY,
    KINETICS_OUTLIER_COMPARISON,
    THERMO_OUTLIER_COMPARISON,
    WIDE_BASIN_CONSISTENCY,
)

logger = logging.getLogger(__name__)

O = ScientificCheckOutcome  # noqa: E741
T = SubmissionRecordType

Outcome = tuple[ScientificCheckOutcome, str]


@dataclass(frozen=True)
class RecordCheck:
    """One check that applies to one record type: its runner name, the record it reads and how it compares it."""

    runner: str
    model: type
    rubric: Any
    #: Resolved on the module at call time, so the comparison a test or a later version replaces is the one that runs.
    compare: Callable[[Any], AdvisoryResult]
    #: Loader options for the relationships the comparison reads, so its cost is a fixed number of statements.
    options: tuple[Any, ...] = ()


_ISOTOPE_LOAD = (
    selectinload(SpeciesEntry.calculations).options(
        selectinload(Calculation.input_geometries)
        .selectinload(CalculationInputGeometry.geometry)
        .selectinload(Geometry.atoms),
        selectinload(Calculation.output_geometries)
        .selectinload(CalculationOutputGeometry.geometry)
        .selectinload(Geometry.atoms),
    ),
)

_THERMO_OUTLIER_LOAD = (selectinload(Thermo.source_calculations).selectinload(ThermoSourceCalculation.calculation),)

_FORMATION_0K_LOAD = (
    selectinload(Thermo.species_entry).selectinload(SpeciesEntry.species),
    selectinload(Thermo.statmech).options(
        selectinload(Statmech.source_calculations),
        selectinload(Statmech.electronic_levels),
        selectinload(Statmech.torsions),
        selectinload(Statmech.model_declaration),
        selectinload(Statmech.frequency_scale_factor),
    ),
)

_KINETICS_OUTLIER_LOAD = (
    selectinload(Kinetics.source_calculations),
    selectinload(Kinetics.plog_entries),
    selectinload(Kinetics.arrhenius_entries),
)


RECORD_CHECKS: dict[SubmissionRecordType, tuple[RecordCheck, ...]] = {
    T.thermo: (
        RecordCheck(gibbs.RUNNER, Thermo, GIBBS_SELF_CONSISTENCY, lambda record: gibbs.compare_gibbs(record)),
        RecordCheck(
            thermo_outlier.RUNNER,
            Thermo,
            THERMO_OUTLIER_COMPARISON,
            lambda record: thermo_outlier.compare_thermo_outlier(record),
            _THERMO_OUTLIER_LOAD,
        ),
        RecordCheck(
            formation_0k.RUNNER,
            Thermo,
            FORMATION_0K_298K_CONSISTENCY,
            lambda record: formation_0k.compare_formation_0k(record),
            _FORMATION_0K_LOAD,
        ),
    ),
    T.kinetics: (
        RecordCheck(
            kinetics_outlier.RUNNER,
            Kinetics,
            KINETICS_OUTLIER_COMPARISON,
            lambda record: kinetics_outlier.compare_kinetics_outlier(record),
            _KINETICS_OUTLIER_LOAD,
        ),
    ),
    T.species_entry: (
        RecordCheck(
            isotope_identity.RUNNER,
            SpeciesEntry,
            ISOTOPE_IDENTITY_CONSISTENCY,
            lambda record: isotope_identity.compare_isotope_identity(record),
            _ISOTOPE_LOAD,
        ),
    ),
    T.conformer_group: (
        RecordCheck(
            wide_basin.RUNNER,
            ConformerGroup,
            WIDE_BASIN_CONSISTENCY,
            lambda record: wide_basin.compare_wide_basin(record),
        ),
    ),
}

#: The runner names of every check run here.
CHECK_RUNNERS: frozenset[str] = frozenset(check.runner for checks in RECORD_CHECKS.values() for check in checks)

#: Reason token to outcome and code, for the checks whose reason names the result.
_REASONS: dict[str, dict[str, Outcome]] = {
    wide_basin.RUNNER: {
        wide_basin.WIDE_BASIN: (O.finding, "wide_basin"),
        wide_basin.ALL_DEFINING_MEMBERS_WITHIN_TOLERANCE: (O.passed, "all_defining_members_within_tolerance"),
        wide_basin.NO_DEFINING_MEMBER_NOT_JUDGED: (O.not_judged, "no_defining_member_not_judged"),
    },
    isotope_identity.RUNNER: {
        isotope_identity.GEOMETRY_DECLARES_ISOTOPE_ENTRY_IS_PROTIUM: (
            O.finding,
            "geometry_declares_isotope_entry_is_protium",
        ),
        isotope_identity.NO_CONFLICT_FOUND: (O.passed, "no_conflict_found"),
        isotope_identity.ENTRY_NOT_PROTIUM: (O.not_judged, "entry_declares_isotopes_not_judged"),
    },
    thermo_outlier.RUNNER: {
        thermo_outlier.H298_DIFFERS: (O.finding, thermo_outlier.H298_DIFFERS),
        thermo_outlier.H298_WITHIN_TOLERANCE: (O.passed, thermo_outlier.H298_WITHIN_TOLERANCE),
        thermo_outlier.NO_OTHER_VALUE: (O.not_judged, thermo_outlier.NO_OTHER_VALUE),
        thermo_outlier.RECORD_NOT_CALCULATION_BACKED: (O.not_judged, thermo_outlier.RECORD_NOT_CALCULATION_BACKED),
        thermo_outlier.RECORD_WITHOUT_H298: (O.not_judged, thermo_outlier.RECORD_WITHOUT_H298),
        thermo_outlier.REFERENCE_NOT_STATED: (O.not_judged, thermo_outlier.REFERENCE_NOT_STATED),
        thermo_outlier.TARGET_NOT_STATED: (O.not_judged, thermo_outlier.TARGET_NOT_STATED),
    },
    formation_0k.RUNNER: {
        formation_0k.DISAGREE: (O.finding, formation_0k.DISAGREE),
        formation_0k.AGREE: (O.passed, formation_0k.AGREE),
        formation_0k.H298_ABSENT: (O.not_judged, formation_0k.H298_ABSENT),
        formation_0k.H0_ABSENT: (O.not_judged, formation_0k.H0_ABSENT),
        formation_0k.OUT_OF_SCOPE: (O.not_judged, formation_0k.OUT_OF_SCOPE),
        formation_0k.REFERENCE_NOT_STATED: (O.not_judged, formation_0k.REFERENCE_NOT_STATED),
        formation_0k.PHASE_NOT_GAS: (O.not_judged, formation_0k.PHASE_NOT_GAS),
        formation_0k.ELEMENT_OUTSIDE_TABLE: (O.not_judged, formation_0k.ELEMENT_OUTSIDE_TABLE),
        formation_0k.STATMECH_NOT_CITED: (O.not_judged, formation_0k.STATMECH_NOT_CITED),
        formation_0k.INCREMENT_UNAVAILABLE: (O.not_judged, formation_0k.INCREMENT_UNAVAILABLE),
    },
    kinetics_outlier.RUNNER: {
        kinetics_outlier.RATE_DIFFERS: (O.finding, kinetics_outlier.RATE_DIFFERS),
        kinetics_outlier.RATE_WITHIN_FACTOR: (O.passed, kinetics_outlier.RATE_WITHIN_FACTOR),
        kinetics_outlier.NO_OTHER_RATE: (O.not_judged, kinetics_outlier.NO_OTHER_RATE),
        kinetics_outlier.NO_SHARED_TEMPERATURE: (O.not_judged, kinetics_outlier.NO_SHARED_TEMPERATURE),
        kinetics_outlier.RATE_NOT_EVALUABLE: (O.not_judged, kinetics_outlier.RATE_NOT_EVALUABLE),
        kinetics_outlier.RECORD_NOT_CALCULATION_BACKED: (O.not_judged, kinetics_outlier.RECORD_NOT_CALCULATION_BACKED),
    },
}

#: The runners whose stored result is a summary finding with the figures beside it.
_SUMMARISED = frozenset({thermo_outlier.RUNNER, kinetics_outlier.RUNNER, formation_0k.RUNNER})

#: A finding outranks agreement, and agreement outranks a record that was not judged.
_RANK = {O.finding: 0, O.passed: 1, O.not_judged: 2}


def _gibbs_outcome(payloads: list[Mapping[str, Any]]) -> Outcome:
    if any(p.get("reason") == gibbs.NO_STORED_GIBBS_VALUES for p in payloads):
        return O.not_judged, "no_stored_gibbs_values"
    # Only the point source is an identity; every other source reports a residual and no verdict.
    flags = [p.get("within_float_precision") for p in payloads if p.get("source") == "point"]
    if any(flag is False for flag in flags):
        return O.finding, "gibbs_point_identity_broken"
    # A pass needs every stored point judged; one that could not be compared leaves the record not judged.
    if flags and all(flag is True for flag in flags):
        return O.passed, "gibbs_point_identity_holds"
    return O.not_judged, "gibbs_point_identity_not_assessable"


def _isotope_outcome(payload: Mapping[str, Any]) -> Outcome:
    # No geometry examined means nothing was compared, which is not agreement.
    if payload["reason"] == isotope_identity.NO_CONFLICT_FOUND and not payload.get("geometries_examined"):
        return O.not_judged, "no_geometry_not_judged"
    return _REASONS[isotope_identity.RUNNER][payload["reason"]]


def outcome_of(runner: str, payloads: Iterable[Mapping[str, Any]]) -> Outcome:
    """The outcome and code a check's findings (decoded payloads) amount to."""
    payloads = list(payloads)
    if runner == gibbs.RUNNER:
        return _gibbs_outcome(payloads)
    table = _REASONS[runner]
    if runner in _SUMMARISED:
        (summary,) = [p for p in payloads if p.get("part") == "summary"]
        return table[summary["reason"]]
    outcomes = [_isotope_outcome(payload) if runner == isotope_identity.RUNNER else table[payload["reason"]]
                for payload in payloads]
    if not outcomes:
        raise ValueError(f"{runner} stated no finding")
    return min(outcomes, key=lambda found: _RANK[found[0]])


def outcome_of_result(result: AdvisoryResult) -> Outcome | None:
    """The outcome of a finished comparison, or None for a check that states none."""
    if result.runner not in CHECK_RUNNERS:
        return None
    return outcome_of(result.runner, (json.loads(f.message) for f in result.findings))


def _failure_code(exc: Exception) -> str:
    if isinstance(exc, ConfigurationError):
        return "check_engine_unavailable"
    if isinstance(exc, ValueError):
        return "check_refused_input"
    return "check_failed"


def _store_not_run(session: Session, check: RecordCheck, record_id: int, record_ref: str, code: str) -> None:
    """Append the ``not_run`` row; a failure to write it is logged and swallowed."""
    try:
        with session.begin_nested():
            rubric = active_rubric(check.rubric)
            digest = build_machine_review_context_hash(
                MachineReviewEvidenceContext(
                    record_type=check.model.__tablename__,
                    record_ref=record_ref,
                    rubric_name=rubric.name,
                    rubric_version=rubric.version,
                    notes=(f"not_run:{code}",),
                )
            )
            latest = _latest_for(session, check, record_id)
            if latest is not None and latest.context_hash == digest.context_hash:
                return
            reviewed_at = datetime.now(timezone.utc).replace(tzinfo=None)
            create_record_machine_review_row(
                session,
                record_type=check.model.__tablename__,
                record_id=record_id,
                review=RecordMachineReview(
                    record_type=check.model.__tablename__,
                    record_ref=record_ref,
                    status=MachineReviewStatus.machine_review_failed,
                    model=check.runner,
                    provider=SCIENTIFIC_CHECK_PROVIDER,
                    reviewed_at=reviewed_at,
                ),
                context_digest=digest,
                prompt=VersionRef(name=check.runner, version=RUNNER_LOGIC_VERSION),
                rubric=rubric,
                check_outcome=O.not_run,
                check_code=code,
            )
    except Exception:
        logger.exception("the %s check of %s could not store that it did not run", check.runner, record_ref)


def _latest_for(session: Session, check: RecordCheck, record_id: int):
    return get_latest_record_machine_review_row(
        session,
        record_type=check.model.__tablename__,
        record_id=record_id,
        family=MachineReviewRecordFamily.scientific_check,
        model=check.runner,
    )


def _run_one(session: Session, check: RecordCheck, record_id: int) -> None:
    record_ref: str | None = None
    try:
        with session.begin_nested(), session.no_autoflush:
            record = session.scalars(
                select(check.model).where(check.model.id == record_id).options(*check.options)
            ).one_or_none()
            if record is None:
                return
            record_ref = record.public_ref
            result = check.compare(record)
            outcome = outcome_of_result(result)
            latest = latest_recorded(session, result)
            if latest is not None and latest.context_hash == result.digest.context_hash:
                return
            record_result(session, result, outcome=outcome)
    except Exception as exc:
        logger.warning("the %s check of record %s did not run: %r", check.runner, record_id, exc)
        if record_ref is not None:
            _store_not_run(session, check, record_id, record_ref, _failure_code(exc))


def run_record_checks(session: Session, keys: Iterable[tuple[SubmissionRecordType, int]]) -> None:
    """Run every applicable single-record check on ``keys`` and store each result; never raises.

    A key of a record type with no check, or of a record that no longer exists, is skipped.
    """
    for record_type, record_id in sorted(set(keys), key=lambda key: (key[0].value, key[1])):
        for check in RECORD_CHECKS.get(record_type, ()):
            try:
                _run_one(session, check, record_id)
            except Exception:
                logger.exception("the %s check of record %s failed outside its own guard", check.runner, record_id)


__all__ = ["CHECK_RUNNERS", "RECORD_CHECKS", "RecordCheck", "outcome_of", "outcome_of_result", "run_record_checks"]
