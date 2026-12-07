"""Measure each fit of a determination against its tabulated k(T,P) and keep what was measured.

A table and the fits of one determination are representations of one coefficient, so a fit's error is a comparison
inside the determination. The error is computed here from the stored values, never taken from a depositor: a fit
needs a table of its determination, both of them a complete representation of it (a term of a sum or an overlapping
part is not the whole rate the table holds), a unit it can be put in the table's units by, axes in bar and kelvin, a
stated temperature range when it is a PLOG fit, and at least
:data:`~app.chemistry.network_fit_error.MIN_POINTS_IN_RANGE` table points inside its range. A fit that fails one of
these is stored as deposited and the upload says so; nothing is refused. A fit error the depositor stated in the
solve's ``representation_validation`` evidence is kept as stated and compared with the computed one.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy.orm import Session
from tckdb_schemas.upload_warning import UploadWarning

from app.chemistry.network_fit_error import (
    MIN_POINTS_IN_RANGE,
    STATED_ERROR_TOLERANCE,
    FitBounds,
    FitError,
    FitErrorNotComputed,
    TablePoint,
    compare_fit_to_table,
    computed_error_over,
)
from app.chemistry.network_kinetics_eval import PlogEntry, evaluate_chebyshev, evaluate_plog
from app.chemistry.units import _A_UNITS_BY_ORDER
from app.db.models.common import ArrheniusAUnits, NetworkKineticsModelKind, NetworkRepresentationRole, PressureUnit
from app.db.models.network_pdep import NetworkKinetics, NetworkKineticsFitError
from app.services.scientific_read.mechanism_plan import _a_to_mol_cm_s

__all__ = [
    "W_NETWORK_FIT_ERROR_DISAGREES_WITH_STATED",
    "W_NETWORK_FIT_ERROR_NOT_COMPUTED",
    "persist_fit_errors",
]

#: A fit was not measured against the table of its determination.
W_NETWORK_FIT_ERROR_NOT_COMPUTED = "network_fit_error_not_computed"
#: A fit error the depositor stated differs materially from the one TCKDB computed.
W_NETWORK_FIT_ERROR_DISAGREES_WITH_STATED = "network_fit_error_disagrees_with_stated"

_STATED_KIND = "representation_validation"


class _Unusable(Exception):
    """A fit that cannot be compared with the table, and why (a warning reason token)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _order_of(units: ArrheniusAUnits) -> int:
    return next(order for order, members in _A_UNITS_BY_ORDER.items() if units in members)


def _units_of(fit: Any) -> ArrheniusAUnits:
    """The one unit a fit's rates are in."""
    stated = {fit.rate_units} - {None}
    if fit.plog is not None:
        stated |= {entry.a_units for entry in fit.plog.entries} - {None}
    if len(stated) != 1:
        raise _Unusable("rate_units_unusable")
    return next(iter(stated))


def _evaluator(fit: Any) -> tuple[Callable[[float, float], float], FitBounds]:
    """The fit's rate as a function of temperature and pressure, and the range it is stated for."""
    if (fit.pressure_units is not None and fit.pressure_units != PressureUnit.bar) or (
        fit.temperature_units is not None and fit.temperature_units.value != "kelvin"
    ):
        raise _Unusable("axis_units_not_bar_kelvin")
    if fit.model_kind == NetworkKineticsModelKind.chebyshev:
        matrix, stores_log10 = fit.chebyshev.coefficients, fit.stores_log10_k

        def chebyshev(temperature_k: float, pressure_bar: float) -> float:
            return evaluate_chebyshev(
                temperature_k,
                pressure_bar,
                coefficients=matrix,
                tmin_k=fit.tmin_k,
                tmax_k=fit.tmax_k,
                pmin_bar=fit.pmin_bar,
                pmax_bar=fit.pmax_bar,
                stores_log10_k=stores_log10,
            ).k

        return chebyshev, FitBounds(fit.tmin_k, fit.tmax_k, fit.pmin_bar, fit.pmax_bar)
    if fit.tmin_k is None or fit.tmax_k is None:
        raise _Unusable("temperature_validity_not_declared")
    entries = [
        PlogEntry(
            pressure_bar=e.pressure_bar,
            a=e.a,
            n=e.n,
            ea_kj_mol=e.ea_kj_mol,
            a_units=e.a_units.value if e.a_units is not None else None,
        )
        for e in fit.plog.entries
    ]
    anchors = [e.pressure_bar for e in entries]
    # A PLOG fit holds between its own pressures, and inside any bounds it states beyond them.
    low = max(min(anchors), fit.pmin_bar) if fit.pmin_bar is not None else min(anchors)
    high = min(max(anchors), fit.pmax_bar) if fit.pmax_bar is not None else max(anchors)

    def plog(temperature_k: float, pressure_bar: float) -> float:
        return evaluate_plog(temperature_k, pressure_bar, entries=entries, tmin_k=fit.tmin_k, tmax_k=fit.tmax_k).k

    return plog, FitBounds(fit.tmin_k, fit.tmax_k, low, high)


def _is_complete(payload: Any) -> bool:
    return payload.determination.representation_role.value == NetworkRepresentationRole.complete.value


def _compare(fit: Any, table: Any) -> FitError | FitErrorNotComputed:
    if not (_is_complete(fit) and _is_complete(table)):
        return FitErrorNotComputed("not_a_complete_representation")
    try:
        evaluate, bounds = _evaluator(fit)
        fit_units, table_units = _units_of(fit), table.rate_units
        if table_units is None or _order_of(fit_units) != _order_of(table_units):
            raise _Unusable("rate_units_unusable")
    except _Unusable as unusable:
        return FitErrorNotComputed(unusable.reason)
    scale = _a_to_mol_cm_s(1.0, fit_units) / _a_to_mol_cm_s(1.0, table_units)  # type: ignore[operator]
    points = [TablePoint(p.temperature_k, p.pressure_bar, p.rate_value) for p in table.tabulated.points]
    return compare_fit_to_table(points, evaluate=evaluate, bounds=bounds, scale=scale)


def _not_computed(index: int, outcome: FitErrorNotComputed) -> UploadWarning:
    context: dict[str, Any] = {"reason": outcome.reason}
    if outcome.reason in {"too_few_points", "fit_not_evaluable"}:
        context |= {
            "points_in_range": outcome.points_used,
            "points_outside_range": outcome.points_outside_range,
            "minimum": MIN_POINTS_IN_RANGE,
        }
    return UploadWarning.from_code(
        field=f"solve.channel_kinetics[{index}]", code=W_NETWORK_FIT_ERROR_NOT_COMPUTED, context=context
    )


def _stated_warnings(validation: Any, computed: Sequence[tuple[str | None, FitError]]) -> list[UploadWarning]:
    """A warning for each stated fit error that matches the computed error of none of the fits it covers."""
    warnings: list[UploadWarning] = []
    if validation is None:
        return warnings
    for index, entry in enumerate(validation.entries):
        if entry.kind.value != _STATED_KIND or entry.metric is None or entry.value is None:
            continue
        domain = entry.domain.model_dump(mode="json") if entry.domain is not None else None
        metric = entry.metric.value
        covered = [error for channel, error in computed if not entry.channel_keys or channel in entry.channel_keys]
        values = [computed_error_over(metric, error.residuals, domain) for error in covered]
        comparable = [v for v in values if v is not None]
        if not comparable:
            continue
        nearest = min(comparable, key=lambda v: abs(v - entry.value))
        if all(abs(v - entry.value) > STATED_ERROR_TOLERANCE for v in comparable):
            warnings.append(
                UploadWarning.from_code(
                    field=f"solve.validation.entries[{index}]",
                    code=W_NETWORK_FIT_ERROR_DISAGREES_WITH_STATED,
                    context={"metric": metric, "stated": entry.value, "computed": nearest},
                )
            )
    return warnings


def persist_fit_errors(
    session: Session,
    *,
    fit_rows: Sequence[tuple[Any, NetworkKinetics]],
    validation: Any,
) -> list[UploadWarning]:
    """Store the error of each fit against each table of its determination; return the warnings.

    :param fit_rows: Each ``channel_kinetics`` payload with the row written for it, in payload order.
    :param validation: The solve's ``validation`` declaration, or ``None``.
    """
    by_determination: dict[str, list[tuple[int, Any, NetworkKinetics]]] = {}
    for index, (payload, row) in enumerate(fit_rows):
        if payload.determination is not None:
            by_determination.setdefault(payload.determination.key, []).append((index, payload, row))

    warnings: list[UploadWarning] = []
    computed: list[tuple[str | None, FitError]] = []
    for members in by_determination.values():
        tables = [m for m in members if m[1].tabulated is not None]
        fits = [m for m in members if m[1].tabulated is None]
        for _, table_payload, table_row in tables:
            for fit_index, fit_payload, fit_row in fits:
                outcome = _compare(fit_payload, table_payload)
                if isinstance(outcome, FitErrorNotComputed):
                    warnings.append(_not_computed(fit_index, outcome))
                    continue
                session.add(
                    NetworkKineticsFitError(
                        fit_kinetics_id=fit_row.id,
                        table_kinetics_id=table_row.id,
                        points_used=outcome.points_used,
                        points_outside_range=outcome.points_outside_range,
                        max_log10_error=outcome.max_log10_error,
                        rms_log10_error=outcome.rms_log10_error,
                        max_relative_error=outcome.max_relative_error,
                    )
                )
                computed.append((fit_payload.channel_key, outcome))
    session.flush()
    warnings.extend(_stated_warnings(validation, computed))
    return warnings
