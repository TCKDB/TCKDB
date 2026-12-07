"""The error of a fitted k(T,P) against a tabulated k(T,P) of the same determination.

Pure arithmetic over plain floats. A fit is compared with the table at the table's own points that lie inside the fit's
stated temperature and pressure range; a point outside it is not used (a fit is not asked to hold where it was not
fitted) and is counted. At each point used the residual is ``log10(k_fit / k_table)`` and the metrics are:

* ``max_log10_error``: the largest ``|log10(k_fit / k_table)|``;
* ``rms_log10_error``: the root mean square of ``log10(k_fit / k_table)``;
* ``max_relative_error``: the largest ``|k_fit / k_table - 1|``.

The three names are the ones a depositor's ``representation_validation`` evidence uses, so a stated error and a
computed one are the same quantity. Fewer than :data:`MIN_POINTS_IN_RANGE` points inside the range is not an error to
report: too few points cannot show a surface mismatch.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import NamedTuple

from app.chemistry.network_kinetics_eval import KineticsEvaluationError

#: Fewest in-range table points an error is computed from (two temperatures at three pressures).
MIN_POINTS_IN_RANGE = 6

#: A stated error and the computed one agree when their log10 values differ by at most this much (a 12% rate): wider
#: than the rounding an error is stated to, far narrower than the few-tenths errors a bad fit shows. A relative error
#: is compared as ``log10(1 + e)`` so a large one is held to the same ratio.
STATED_ERROR_TOLERANCE = 0.05

#: A bound is met to this relative tolerance, so a table grid written to a few digits is not split from its fit.
_BOUND_REL_TOL = 1e-9

#: The metric names, in the order they are stored and read.
METRICS = ("max_log10_error", "rms_log10_error", "max_relative_error")


class TablePoint(NamedTuple):
    """One tabulated rate: K, bar and the rate in the table's units."""

    temperature_k: float
    pressure_bar: float
    k: float


class Residual(NamedTuple):
    """The disagreement of the fit with the table at one in-range point."""

    temperature_k: float
    pressure_bar: float
    log10_error: float
    relative_error: float


@dataclass(frozen=True)
class FitBounds:
    """The fit's stated range. A bound it does not state excludes nothing on that side."""

    tmin_k: float | None
    tmax_k: float | None
    pmin_bar: float | None
    pmax_bar: float | None

    def contains(self, temperature_k: float, pressure_bar: float) -> bool:
        return _within(temperature_k, self.tmin_k, self.tmax_k) and _within(pressure_bar, self.pmin_bar, self.pmax_bar)


@dataclass(frozen=True)
class FitError:
    """Computed error of one fit against one table."""

    points_used: int
    points_outside_range: int
    max_log10_error: float
    rms_log10_error: float
    max_relative_error: float
    residuals: tuple[Residual, ...]

    def value(self, metric: str) -> float:
        return float(getattr(self, metric))


@dataclass(frozen=True)
class FitErrorNotComputed:
    """No error was computed, and why: ``too_few_points`` or ``fit_not_evaluable``."""

    reason: str
    points_used: int = 0
    points_outside_range: int = 0


def _within(value: float, low: float | None, high: float | None) -> bool:
    if low is not None and value < low and not math.isclose(value, low, rel_tol=_BOUND_REL_TOL):
        return False
    return not (high is not None and value > high and not math.isclose(value, high, rel_tol=_BOUND_REL_TOL))


def compare_fit_to_table(
    points: Sequence[TablePoint],
    *,
    evaluate: Callable[[float, float], float],
    bounds: FitBounds,
    scale: float = 1.0,
) -> FitError | FitErrorNotComputed:
    """The fit's error at the table points inside its range.

    :param points: The table, in the table's units.
    :param evaluate: The fit's rate at ``(temperature_k, pressure_bar)``, in the fit's units. It may raise
        :class:`KineticsEvaluationError`.
    :param bounds: The fit's stated range.
    :param scale: The factor taking a rate in the fit's units to the table's units.
    """
    inside = [point for point in points if bounds.contains(point.temperature_k, point.pressure_bar)]
    outside = len(points) - len(inside)
    if len(inside) < MIN_POINTS_IN_RANGE:
        return FitErrorNotComputed("too_few_points", points_used=len(inside), points_outside_range=outside)
    residuals: list[Residual] = []
    for point in inside:
        try:
            k_fit = evaluate(point.temperature_k, point.pressure_bar) * scale
        except KineticsEvaluationError:
            return FitErrorNotComputed("fit_not_evaluable", points_used=len(inside), points_outside_range=outside)
        if not (math.isfinite(k_fit) and k_fit > 0):
            return FitErrorNotComputed("fit_not_evaluable", points_used=len(inside), points_outside_range=outside)
        residuals.append(
            Residual(
                point.temperature_k,
                point.pressure_bar,
                math.log10(k_fit / point.k),
                abs(k_fit / point.k - 1.0),
            )
        )
    return _summarise(residuals, points_outside_range=outside)


def _summarise(residuals: Sequence[Residual], *, points_outside_range: int) -> FitError:
    logs = [r.log10_error for r in residuals]
    return FitError(
        points_used=len(residuals),
        points_outside_range=points_outside_range,
        max_log10_error=max(abs(v) for v in logs),
        rms_log10_error=math.sqrt(sum(v * v for v in logs) / len(logs)),
        max_relative_error=max(r.relative_error for r in residuals),
        residuals=tuple(residuals),
    )


def computed_error_over(
    metric: str,
    residuals: Sequence[Residual],
    domain: Mapping[str, float] | None = None,
) -> float | None:
    """The computed value of ``metric`` over the residuals inside ``domain`` (all of them when there is none).

    ``None`` when fewer than :data:`MIN_POINTS_IN_RANGE` residuals lie inside it.
    """
    chosen = [
        r
        for r in residuals
        if domain is None
        or (
            _within(r.temperature_k, domain["temperature_min_k"], domain["temperature_max_k"])
            and _within(r.pressure_bar, domain["pressure_min_bar"], domain["pressure_max_bar"])
        )
    ]
    if len(chosen) < MIN_POINTS_IN_RANGE:
        return None
    return _summarise(chosen, points_outside_range=0).value(metric)


def errors_differ(metric: str, stated: float, computed: float) -> bool:
    """Whether a stated error and a computed one of the same metric differ by more than the tolerance."""
    return abs(_comparable(metric, stated) - _comparable(metric, computed)) > STATED_ERROR_TOLERANCE


def _comparable(metric: str, value: float) -> float:
    return math.log10(1.0 + max(value, 0.0)) if metric == "max_relative_error" else value


def stated_error_disagrees(
    metric: str,
    stated: float,
    residuals: Sequence[Residual],
    *,
    domain: Mapping[str, float] | None = None,
) -> bool | None:
    """Whether a stated error differs materially from the computed one, ``None`` if they cannot be compared.

    The computed value is taken over the residuals inside ``domain`` when the depositor states the domain the error
    covers, so like is compared with like.
    """
    computed = computed_error_over(metric, residuals, domain)
    return None if computed is None else errors_differ(metric, stated, computed)
