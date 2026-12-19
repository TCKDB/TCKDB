"""The optimisation check: for one geometry optimisation, what the stored rows say about how it ended and what it started from.

The reviewer is given this for every opt calculation it is offered, so it judges from facts and does not guess at them.
Every number and the verdict are computed here, from rows already in the database; the model reads them and computes
nothing. The check holds:

- ``n_steps`` and ``converged`` exactly as ``calc_opt_result`` stores them; a value that was never recorded is ``null``
  and is named in ``unknown_because``, never defaulted.
- the RMSD between the input and the output geometry, in Angstrom, and where it came from (``rmsd_source``): the stored
  ``calc_geometry_validation`` row when it was computed for the same geometry pair the check selects, otherwise a Kabsch
  RMSD (:func:`app.chemistry.torsion_fingerprint.kabsch_rmsd`, the function that computes the stored number) over the
  stored atoms in file order. The validation row is written once, at upload, so it can describe an input geometry that a
  later artifact extraction replaced; a pair that differs is not trusted.
- the threshold the ``large_change`` verdict used and where it came from (``threshold_source``): the stored validation
  threshold when there is one, else :data:`LARGE_CHANGE_DEFAULT_RMSD_ANGSTROM`.
- ``input_from``: the calculation that produced the input geometry, when it can be named: the ``optimized_from`` parent,
  or else another calculation of this review that output the same (deduplicated) geometry row, an opt calculation before any other type. A calculation that is not
  one of the offered refs is named by ``public_ref`` only, so it cannot be cited as a finding's ``record_ref``.
- ``verdict``: one of :data:`OPTIMIZATION_VERDICTS`, decided by :func:`classify_optimization`.

A declared input geometry that is the very row of the output is a placeholder: the producer had no second structure to
declare. Nothing was compared, so ``rmsd_angstrom`` and ``rmsd_source`` are ``null``, ``input_is_output`` is ``true``, and
the verdict is ``unknown`` (``input_is_output``) unless the optimisation did not converge: a step count alone cannot show
that the input was already optimised.

A starting geometry that TCKDB read from the calculation's own input file or log (source ``extracted_from_artifact``)
and that is the output row is not a placeholder: the starting geometry read from the file is the stored output geometry.
It is compared like any other input, with an RMSD of 0, so a converged optimisation of at most
:data:`ALREADY_OPTIMIZED_MAX_STEPS` steps is an ``already_optimized_start``. A longer converged run whose start equals its
stored output is ``unknown`` (``start_equals_output_after_steps``): the stored output is the likelier error.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import case, select
from sqlalchemy.orm import Session

from app.chemistry.torsion_fingerprint import kabsch_rmsd
from app.db.models.calculation import (
    Calculation,
    CalculationDependency,
    CalculationGeometryValidation,
    CalculationOptResult,
    CalculationOutputGeometry,
)
from app.db.models.common import (
    CalculationDependencyRole,
    CalculationGeometryRole,
    CalculationInputGeometrySource,
    CalculationType,
)
from app.db.models.geometry import GeometryAtom
from app.db.models.level_of_theory import LevelOfTheory
from app.services.geometry_validation import (
    DEFAULT_RMSD_WARNING_THRESHOLD,
    _select_input_geometry,
    _select_output_geometry,
)
from app.services.machine_review.agent.context_pack import level_label
from app.services.machine_review.agent.reference_enthalpy import _is_id

STATUS_OK = "ok"
STATUS_NOT_AVAILABLE = "not_available"

#: An optimiser started at a stationary point converges on its first or second gradient, so more steps than this means
#: it did real work.
ALREADY_OPTIMIZED_MAX_STEPS = 2

#: Reprinting a converged structure moves atoms by less than this (Angstrom); any real relaxation moves them more.
ALREADY_OPTIMIZED_MAX_RMSD_ANGSTROM = 0.01

#: The RMSD (Angstrom) above which an optimisation counts as a large change when no threshold was stored: the value
#: geometry validation applies to the rows it writes, so the two never disagree.
LARGE_CHANGE_DEFAULT_RMSD_ANGSTROM = DEFAULT_RMSD_WARNING_THRESHOLD

VERDICT_NOT_CONVERGED = "not_converged"
VERDICT_LARGE_CHANGE = "large_change"
VERDICT_ALREADY_OPTIMIZED_START = "already_optimized_start"
VERDICT_OK = "ok"
VERDICT_UNKNOWN = "unknown"

#: The verdict codes, in the order of precedence ``classify_optimization`` applies them (``unknown`` last).
OPTIMIZATION_VERDICTS = (
    VERDICT_NOT_CONVERGED,
    VERDICT_LARGE_CHANGE,
    VERDICT_ALREADY_OPTIMIZED_START,
    VERDICT_OK,
    VERDICT_UNKNOWN,
)

#: Reasons a verdict is ``unknown`` (``unknown_because``).
REASON_N_STEPS = "n_steps_not_recorded"
REASON_CONVERGENCE = "convergence_not_recorded"
REASON_NO_INPUT = "no_input_geometry"
REASON_NO_OUTPUT = "no_output_geometry"
REASON_ATOMS_DIFFER = "atoms_differ"
REASON_ATOMS_NOT_STORED = "atoms_not_stored"
REASON_INPUT_IS_OUTPUT = "input_is_output"
REASON_RMSD = "rmsd_not_available"
REASON_START_EQUALS_OUTPUT = "start_equals_output_after_steps"

_RMSD_DIGITS = 4


def classify_optimization(
    *,
    n_steps: int | None,
    converged: bool | None,
    rmsd_angstrom: float | None,
    large_change_threshold_angstrom: float,
    rmsd_unknown_reason: str | None = None,
    input_is_output: bool = False,
    start_read_equals_output: bool = False,
) -> tuple[str, list[str]]:
    """``(verdict, unknown_because)`` for one optimisation; ``unknown_because`` is empty unless the verdict is ``unknown``.

    Precedence: ``not_converged``, then ``large_change`` (RMSD known and above the threshold), then
    ``already_optimized_start`` (converged in at most :data:`ALREADY_OPTIMIZED_MAX_STEPS` steps, with an RMSD of at
    most :data:`ALREADY_OPTIMIZED_MAX_RMSD_ANGSTROM`; a job that never recorded convergence could have died after its
    first gradient, so it does not count), then ``ok`` (converged, with a step count and an RMSD), else ``unknown``.
    ``rmsd_unknown_reason`` says why the RMSD is missing. With ``input_is_output`` the RMSD is a placeholder and is
    treated as missing. With ``start_read_equals_output`` (the start read from the calculation's own file is the stored
    output row), a converged run of more than :data:`ALREADY_OPTIMIZED_MAX_STEPS` steps is ``unknown``
    (``start_equals_output_after_steps``): an optimiser that moved for several steps does not end where it began, so
    the stored output is more likely wrong than the zero change.
    """
    if input_is_output:
        rmsd_angstrom, rmsd_unknown_reason = None, REASON_INPUT_IS_OUTPUT
    if converged is False:
        return VERDICT_NOT_CONVERGED, []
    if rmsd_angstrom is not None and rmsd_angstrom > large_change_threshold_angstrom:
        return VERDICT_LARGE_CHANGE, []
    if (
        converged is True
        and n_steps is not None
        and n_steps <= ALREADY_OPTIMIZED_MAX_STEPS
        and rmsd_angstrom is not None
        and rmsd_angstrom <= ALREADY_OPTIMIZED_MAX_RMSD_ANGSTROM
    ):
        return VERDICT_ALREADY_OPTIMIZED_START, []
    if start_read_equals_output and converged is True and n_steps is not None and n_steps > ALREADY_OPTIMIZED_MAX_STEPS:
        return VERDICT_UNKNOWN, [REASON_START_EQUALS_OUTPUT]
    if converged is True and n_steps is not None and rmsd_angstrom is not None:
        return VERDICT_OK, []
    because: list[str] = []
    if n_steps is None:
        because.append(REASON_N_STEPS)
    if converged is None:
        because.append(REASON_CONVERGENCE)
    if rmsd_angstrom is None:
        because.append(rmsd_unknown_reason or REASON_RMSD)
    return VERDICT_UNKNOWN, because


def _unavailable(reason: str) -> tuple[str, dict[str, Any]]:
    return STATUS_NOT_AVAILABLE, {"error": STATUS_NOT_AVAILABLE, "reason": reason}


def _atoms(session: Session, geometry_id: int) -> tuple[list[str], list[list[float]]]:
    rows = session.execute(
        select(GeometryAtom.element, GeometryAtom.x, GeometryAtom.y, GeometryAtom.z)
        .where(GeometryAtom.geometry_id == geometry_id)
        .order_by(GeometryAtom.atom_index)
    ).all()
    return [row[0] for row in rows], [[row[1], row[2], row[3]] for row in rows]


def _computed_rmsd(session: Session, input_id: int, output_id: int) -> tuple[float | None, str | None]:
    """``(rmsd, None)`` over the stored atoms of the two geometries, or ``(None, reason)``."""
    input_elements, input_coords = _atoms(session, input_id)
    output_elements, output_coords = _atoms(session, output_id)
    if not input_elements or not output_elements:
        return None, REASON_ATOMS_NOT_STORED
    if input_elements != output_elements:
        return None, REASON_ATOMS_DIFFER
    return kabsch_rmsd(input_coords, output_coords), None


def _input_source(
    session: Session,
    calculation: Calculation,
    input_geometry_id: int | None,
    offered: frozenset[tuple[str, str]],
) -> dict[str, Any] | None:
    """The calculation that produced the input geometry, or ``None`` when none can be named."""
    link = "optimized_from"
    source_id = session.scalar(
        select(CalculationDependency.parent_calculation_id).where(
            CalculationDependency.child_calculation_id == calculation.id,
            CalculationDependency.dependency_role == CalculationDependencyRole.optimized_from,
        )
    )
    if source_id is None and input_geometry_id is not None:
        candidates = {int(ref) for kind, ref in offered if kind == "calculation" and _is_id(ref)} - {calculation.id}
        if candidates:
            source_id = session.scalar(
                select(CalculationOutputGeometry.calculation_id)
                .join(Calculation, Calculation.id == CalculationOutputGeometry.calculation_id)
                .where(
                    CalculationOutputGeometry.geometry_id == input_geometry_id,
                    CalculationOutputGeometry.calculation_id.in_(candidates),
                )
                .order_by(
                    case((Calculation.type == CalculationType.opt, 0), else_=1),
                    case((CalculationOutputGeometry.role == CalculationGeometryRole.final, 0), else_=1),
                    CalculationOutputGeometry.calculation_id,
                )
                .limit(1)
            )
            link = "output_geometry"
    source = session.get(Calculation, source_id) if source_id is not None else None
    if source is None:
        return None
    lot = session.get(LevelOfTheory, source.lot_id) if source.lot_id is not None else None
    result: dict[str, Any] = {"public_ref": source.public_ref}
    if ("calculation", str(source.id)) in offered:
        result.update(record_type="calculation", record_ref=str(source.id))
    result.update(
        type=source.type.value,
        level=level_label(lot) if lot is not None else None,
        same_level=(source.lot_id == calculation.lot_id) if source.lot_id is not None and calculation.lot_id is not None else None,
        link=link,
    )
    return result


def optimization_check_payload(
    session: Session, calculation_id: int, offered: frozenset[tuple[str, str]]
) -> tuple[str, dict[str, Any]]:
    """``(status, payload)`` for one optimisation; ``status`` is ``ok`` or ``not_available``.

    A ``not_available`` payload is ``{"error", "reason"}``; the reason is ``record_not_found`` or ``not_an_optimization``.
    """
    calculation = session.get(Calculation, calculation_id)
    if calculation is None:
        return _unavailable("record_not_found")
    if calculation.type is not CalculationType.opt:
        return _unavailable("not_an_optimization")
    result = session.get(CalculationOptResult, calculation.id)
    validation = session.get(CalculationGeometryValidation, calculation.id)
    input_link = _select_input_geometry(session, calculation.id)
    output_link = _select_output_geometry(session, calculation.id)
    input_id = input_link.geometry_id if input_link is not None else None
    output_id = output_link.geometry_id if output_link is not None else None
    n_steps = result.n_steps if result is not None else None
    converged = result.converged if result is not None else None

    threshold, threshold_source = LARGE_CHANGE_DEFAULT_RMSD_ANGSTROM, "default"
    if validation is not None and validation.rmsd_warning_threshold is not None:
        threshold, threshold_source = validation.rmsd_warning_threshold, "geometry_validation"

    rmsd: float | None = None
    rmsd_source: str | None = None
    reason: str | None = None
    # Only a declared input that is the output row is a placeholder. A start TCKDB read from the calculation's own
    # artifact and found to equal the output is a measured zero change, so it takes the ordinary RMSD path below.
    input_is_output = (
        input_id is not None
        and input_id == output_id
        and input_link.source is not CalculationInputGeometrySource.extracted_from_artifact
    )
    if input_id is None:
        reason = REASON_NO_INPUT
    elif output_id is None:
        reason = REASON_NO_OUTPUT
    elif input_is_output:
        reason = REASON_INPUT_IS_OUTPUT
    elif (
        validation is not None
        and validation.rmsd is not None
        and validation.input_geometry_id == input_id
        and validation.output_geometry_id == output_id
    ):
        rmsd, rmsd_source = validation.rmsd, "geometry_validation"
    else:
        rmsd, reason = _computed_rmsd(session, input_id, output_id)
        rmsd_source = "computed" if rmsd is not None else None

    verdict, because = classify_optimization(
        n_steps=n_steps,
        converged=converged,
        rmsd_angstrom=rmsd,
        large_change_threshold_angstrom=threshold,
        rmsd_unknown_reason=reason,
        input_is_output=input_is_output,
        start_read_equals_output=input_id is not None and input_id == output_id and not input_is_output,
    )
    return STATUS_OK, {
        "record_type": "calculation",
        "record_ref": str(calculation.id),
        "public_ref": calculation.public_ref,
        "verdict": verdict,
        "unknown_because": because,
        "n_steps": n_steps,
        "converged": converged,
        "rmsd_angstrom": round(rmsd, _RMSD_DIGITS) if rmsd is not None else None,
        "rmsd_source": rmsd_source,
        "input_is_output": input_is_output,
        "large_change_threshold_angstrom": threshold,
        "threshold_source": threshold_source,
        "input_geometry_source": input_link.source.value if input_link is not None else None,
        "input_from": _input_source(session, calculation, input_id, offered),
    }


def optimization_check_targets(session: Session, offered: frozenset[tuple[str, str]]) -> tuple[tuple[str, str], ...]:
    """The offered calculations that are optimisations, in id order; a ref that is not an id or names no row is skipped."""
    ids = {int(ref) for kind, ref in offered if kind == "calculation" and _is_id(ref)}
    if not ids:
        return ()
    found = session.scalars(
        select(Calculation.id).where(Calculation.id.in_(ids), Calculation.type == CalculationType.opt).order_by(Calculation.id)
    )
    return tuple(("calculation", str(calculation_id)) for calculation_id in found)


def make_optimization_check_provider(
    session_factory: Callable[[], Session], offered: frozenset[tuple[str, str]]
) -> Callable[[str, str], tuple[str, dict[str, Any]]]:
    """The provider a :class:`~app.services.machine_review.agent.tools.ToolRegistry` calls for ``optimization_check``.

    Each call opens one short read session and rolls it back before returning, so no session is held across a model call.
    """

    def provide(record_type: str, record_ref: str) -> tuple[str, dict[str, Any]]:
        if record_type != "calculation" or not _is_id(record_ref):
            return _unavailable("record_not_found")
        with session_factory() as session:
            try:
                return optimization_check_payload(session, int(record_ref), offered)
            finally:
                session.rollback()

    return provide


__all__ = [
    "ALREADY_OPTIMIZED_MAX_RMSD_ANGSTROM",
    "ALREADY_OPTIMIZED_MAX_STEPS",
    "LARGE_CHANGE_DEFAULT_RMSD_ANGSTROM",
    "OPTIMIZATION_VERDICTS",
    "STATUS_NOT_AVAILABLE",
    "STATUS_OK",
    "classify_optimization",
    "make_optimization_check_provider",
    "optimization_check_payload",
    "optimization_check_targets",
]
