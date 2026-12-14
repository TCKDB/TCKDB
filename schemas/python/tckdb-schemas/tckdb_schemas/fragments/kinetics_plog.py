"""The PLOG and ``multi_plog`` evaluator, and the check that a ``multi_plog`` total is finite.

PLOG: a table of modified-Arrhenius expressions, each at one fitted pressure. ``k(T)`` at another pressure is read
from the two bracketing pressures, linearly in ``log10 k`` against ``log10 P``; entries sharing a pressure are summed
first (the CHEMKIN ``DUPLICATE`` convention). Outside the table's pressures the nearest expression is used unchanged
and the point is flagged ``in_range=False``. ``multi_plog`` is the sum of complete PLOG tables, one per term.

:func:`multi_plog_total_refusal` is the check the server applies to a ``multi_plog`` record before storing it.
Producers can import it to check a record before sending it.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from tckdb_schemas.coded_error import CodedValidationError
from tckdb_schemas.fragments.kinetics_arrhenius import (
    A_UNIT_FACTORS,
    UNSTATED_RANGE_WINDOW_K,
    W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE,
    ArrheniusTerm,
    _token,
    _value,
    arrhenius_sum_k,
    temperature_grid,
)

__all__ = [
    "EvaluatedKPoint",
    "KineticsEvaluationError",
    "PlogEntry",
    "evaluate_multi_plog",
    "evaluate_plog",
    "multi_plog_total_refusal",
]


class KineticsEvaluationError(ValueError):
    """A fit cannot be evaluated as stored (no entries, a non-finite bound, a sum with no positive rate)."""


@dataclass(frozen=True)
class PlogEntry:
    """One PLOG entry as plain floats.

    :param pressure_bar: Fitted pressure, bar.
    :param a: Pre-exponential factor, in the unit the fit states.
    :param n: Temperature exponent.
    :param ea_kj_mol: Activation energy, kJ/mol.
    :param a_units: The unit the entry states, if any; entries sharing a pressure that disagree are not summed.
    """

    pressure_bar: float
    a: float
    n: float
    ea_kj_mol: float
    a_units: str | None = None


@dataclass(frozen=True)
class EvaluatedKPoint:
    """One evaluated ``(T, P)`` point.

    :param k: The rate coefficient, in the unit the fit states; units are never converted.
    :param in_range: ``True`` only when both axes are inside the fit's own bounds. The pressure axis is judged against
        the table's fitted pressures, the temperature axis against ``tmin_k`` and ``tmax_k`` when both are given.
    """

    temperature_k: float
    pressure_bar: float
    k: float
    in_range: bool


def evaluate_plog(
    temperature_k: float,
    pressure_bar: float,
    *,
    entries: Sequence[PlogEntry],
    tmin_k: float | None = None,
    tmax_k: float | None = None,
) -> EvaluatedKPoint:
    """Evaluate a PLOG fit at one ``(T, P)`` point.

    The two fitted pressures around ``pressure_bar`` are evaluated with :func:`arrhenius_sum_k` and interpolated
    linearly in ``log10 k`` against ``log10 P``; entries at one pressure are summed first.

    :raises KineticsEvaluationError: no entries; a non-finite or non-positive temperature, pressure or entry
        pressure; entries at one pressure that state different ``a_units``; or a bracket whose summed rate is not
        above zero and finite (a ``DUPLICATE`` set with a negative term can be), which cannot be interpolated.
    """
    if not entries:
        raise KineticsEvaluationError("PLOG entry list is empty; the fit has no pressure-keyed Arrhenius entries.")
    if not math.isfinite(temperature_k) or not (temperature_k > 0):
        raise KineticsEvaluationError(f"temperature_k must be a finite positive number, got {temperature_k!r}")
    if not math.isfinite(pressure_bar) or not (pressure_bar > 0):
        raise KineticsEvaluationError(f"pressure_bar must be a finite positive number, got {pressure_bar!r}")

    by_pressure: dict[float, list[PlogEntry]] = defaultdict(list)
    for entry in entries:
        if not (entry.pressure_bar > 0):
            raise KineticsEvaluationError(f"PLOG entry pressure_bar must be > 0, got {entry.pressure_bar!r}")
        by_pressure[entry.pressure_bar].append(entry)
    fitted_pressures = sorted(by_pressure)

    def k_at_fitted_pressure(p: float) -> float:
        group = by_pressure[p]
        units = {e.a_units for e in group if e.a_units is not None}
        if len(units) > 1:
            raise KineticsEvaluationError(
                f"PLOG entries at pressure_bar={p!r} disagree on a_units ({sorted(units)!r}); "
                "refusing to sum them as if they shared one unit."
            )
        return arrhenius_sum_k(temperature_k, [ArrheniusTerm(e.a, e.n, e.ea_kj_mol) for e in group])

    def positive_finite_k(k: float, *, where: str) -> float:
        if not math.isfinite(k) or not (k > 0):
            raise KineticsEvaluationError(
                f"PLOG evaluation produced a non-positive or non-finite rate coefficient ({k!r}) {where}; "
                "a sum with a negative term can be below zero in part of the range, and cannot be interpolated."
            )
        return k

    p_min, p_max = fitted_pressures[0], fitted_pressures[-1]
    in_range_pressure = p_min <= pressure_bar <= p_max
    in_range_temperature = True
    if tmin_k is not None and tmax_k is not None:
        in_range_temperature = tmin_k <= temperature_k <= tmax_k
    in_range = in_range_pressure and in_range_temperature

    if pressure_bar <= p_min:
        k = positive_finite_k(k_at_fitted_pressure(p_min), where=f"at pressure_bar={p_min!r}")
    elif pressure_bar >= p_max:
        k = positive_finite_k(k_at_fitted_pressure(p_max), where=f"at pressure_bar={p_max!r}")
    else:
        lower = max(p for p in fitted_pressures if p <= pressure_bar)
        upper = min(p for p in fitted_pressures if p >= pressure_bar)
        if lower == upper:
            k = positive_finite_k(k_at_fitted_pressure(lower), where=f"at pressure_bar={lower!r}")
        else:
            k_lower = positive_finite_k(k_at_fitted_pressure(lower), where=f"at the lower bracket ({lower!r} bar)")
            k_upper = positive_finite_k(k_at_fitted_pressure(upper), where=f"at the upper bracket ({upper!r} bar)")
            log_p = math.log10(pressure_bar)
            log_lower, log_upper = math.log10(lower), math.log10(upper)
            fraction = (log_p - log_lower) / (log_upper - log_lower)
            log_k = math.log10(k_lower) + fraction * (math.log10(k_upper) - math.log10(k_lower))
            k = 10.0**log_k

    return EvaluatedKPoint(temperature_k=temperature_k, pressure_bar=pressure_bar, k=k, in_range=in_range)


def evaluate_multi_plog(
    temperature_k: float,
    pressure_bar: float,
    *,
    terms: Sequence[Sequence[PlogEntry]],
    tmin_k: float | None = None,
    tmax_k: float | None = None,
) -> EvaluatedKPoint:
    """Evaluate a ``multi_plog`` record at one ``(T, P)`` point: the sum of each term's own PLOG value.

    Every term is a complete PLOG table on its own pressure grid, evaluated by :func:`evaluate_plog`; the results are
    added, as CHEMKIN and Cantera read a PLOG reaction written once per term and marked ``DUPLICATE``.
    ``in_range`` is ``True`` only when the point is in range of every term.

    :raises KineticsEvaluationError: no terms, an empty term, or any error of a term's own evaluation.
    """
    if not terms:
        raise KineticsEvaluationError("multi_plog has no terms to evaluate.")
    points = [
        evaluate_plog(temperature_k, pressure_bar, entries=term, tmin_k=tmin_k, tmax_k=tmax_k) for term in terms
    ]
    return EvaluatedKPoint(
        temperature_k=temperature_k,
        pressure_bar=pressure_bar,
        k=sum(point.k for point in points),
        in_range=all(point.in_range for point in points),
    )


def multi_plog_total_refusal(
    plog_terms: Sequence[Sequence[Any]],
    *,
    default_units: Any = None,
    tmin_k: float | None,
    tmax_k: float | None,
) -> CodedValidationError | None:
    """Return the refusal if the total of a ``multi_plog`` record is not finite at a fitted pressure, else ``None``.

    Each pressure group of each term is judged on its own elsewhere; the total can still overflow. It is read with
    :func:`evaluate_multi_plog` at every fitted pressure and every point of the stated range, or of
    :data:`UNSTATED_RANGE_WINDOW_K` when either bound is missing. A point where a term has no rate is left to that
    sum's own judgement.

    :param plog_terms: The terms, each a list of payload mappings or models with ``pressure_bar``, ``a``,
        ``a_units``, ``n`` and ``ea_kj_mol``.
    :param default_units: The record's unit of ``A``; the unit of the first entry of the first term scales every term.
    """
    if not plog_terms:
        return None
    units = _token(_value(plog_terms[0][0], "a_units") or default_units)
    factor = 1.0 if units is None else A_UNIT_FACTORS[units][1]
    tables = [
        [
            PlogEntry(
                _value(e, "pressure_bar"),
                _value(e, "a") * factor,
                _value(e, "n") or 0.0,
                _value(e, "ea_kj_mol") or 0.0,
            )
            for e in table
        ]
        for table in plog_terms
    ]
    stated = tmin_k is not None and tmax_k is not None
    if tmin_k is not None and tmax_k is not None:
        low, high = min(tmin_k, tmax_k), max(tmin_k, tmax_k)
    else:
        low, high = UNSTATED_RANGE_WINDOW_K
    for pressure in sorted({e.pressure_bar for table in tables for e in table}):
        for temperature in temperature_grid(low, high):
            try:
                k = evaluate_multi_plog(temperature, pressure, terms=tables).k
            except KineticsEvaluationError:
                continue
            if not math.isfinite(k):
                return CodedValidationError(
                    W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE,
                    f"The total of plog_terms at {pressure} bar is not finite at {temperature:.6g} K "
                    f"(k = {k!r}); a summed rate must be finite and above zero at every temperature of "
                    f"{'its stated range ' if stated else ''}{low:g} to {high:g} K.",
                    context={
                        "field": "plog_terms",
                        "pressure_bar": pressure,
                        "temperature_k": temperature,
                        "k": str(k),
                        "reason": "not_finite",
                        "range": "stated" if stated else "window",
                        "tmin_k": low,
                        "tmax_k": high,
                    },
                )
    return None
