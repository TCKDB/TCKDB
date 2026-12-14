"""The sign rules on an Arrhenius pre-exponential factor and on a sum of expressions, shared by every model.

For one expression ``k(T) = A (T/T0)^n exp(-Ea/RT)`` has the sign of ``A``, so a lone expression with ``A <= 0`` is
zero or negative at every temperature: a failed fit or a unit or sign slip, never a rate constant. A term of a sum
(two or more terms at one evaluation point) may have either finite sign, because only the sum is a rate;
:func:`arrhenius_a_refusal` judges the lone expression and a non-finite ``A`` on every term.

:func:`judge_arrhenius_sum` judges the sum: it evaluates it at both ends of the stated range and at about 200 points
uniform in ``1/T`` between them, and a point passes only if ``k`` is finite and above zero. Producers can import these
functions to check a value before sending it: :func:`kinetics_sum_groups` builds the groups of a rate from the
payload as it will be sent, :func:`judge_arrhenius_sums` judges them, and :func:`ea_to_kj_mol` converts an activation
energy the way the server does.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as _dataclass_field
from typing import Any

from tckdb_schemas.coded_error import CodedValidationError

#: A lone expression has ``a <= 0``, or any term has a non-finite ``a``.
W_KINETICS_ARRHENIUS_A_NOT_POSITIVE = "kinetics_arrhenius_a_not_positive"
#: A sum of expressions is not finite and above zero at a temperature it is judged at.
W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE = "kinetics_arrhenius_sum_not_positive"
#: The terms of one sum do not share one unit of ``A``.
W_KINETICS_ARRHENIUS_SUM_UNITS_DIFFER = "kinetics_arrhenius_sum_units_differ"
#: A sum with no stated range is not above zero over part of the fixed window.
W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE_IN_WINDOW = "kinetics_arrhenius_sum_not_positive_in_window"
#: A sum falls below a thousandth of its positive terms at an evaluated point.
W_KINETICS_ARRHENIUS_SUM_NEAR_CANCELLATION = "kinetics_arrhenius_sum_near_cancellation"

#: K. Where a sum with no stated range is judged.
UNSTATED_RANGE_WINDOW_K: tuple[float, float] = (300.0, 3000.0)
#: Both endpoints and the points between them, uniform in ``1/T``.
GRID_POINTS = 201
#: A sum below this fraction of its positive terms is near cancellation.
NEAR_CANCELLATION_RATIO = 1e-3
#: J mol-1 K-1.
GAS_CONSTANT_J_MOL_K = 8.314462618

_LN_MAX_FLOAT = math.log(1.7976931348623157e308)
_AVOGADRO = 6.02214076e23

#: Reaction order and the factor taking an ``A`` in each unit to cm3, mol, s.
A_UNIT_FACTORS: dict[str, tuple[int, float]] = {
    "per_s": (1, 1.0),
    "cm3_mol_s": (2, 1.0),
    "cm3_molecule_s": (2, _AVOGADRO),
    "m3_mol_s": (2, 1e6),
    "cm6_mol2_s": (3, 1.0),
    "cm6_molecule2_s": (3, _AVOGADRO**2),
    "m6_mol2_s": (3, 1e12),
}

NOT_STATED = "not_stated"

#: J per cal, the thermochemical calorie.
CAL_TO_J = 4.184

#: The factor taking an activation energy in each unit to kJ/mol.
EA_TO_KJ_MOL: dict[str, float] = {
    "kj_mol": 1.0,
    "j_mol": 1e-3,
    "cal_mol": CAL_TO_J * 1e-3,
    "kcal_mol": CAL_TO_J,
}

__all__ = [
    "A_UNIT_FACTORS",
    "CAL_TO_J",
    "EA_TO_KJ_MOL",
    "GAS_CONSTANT_J_MOL_K",
    "GRID_POINTS",
    "NEAR_CANCELLATION_RATIO",
    "NOT_STATED",
    "UNSTATED_RANGE_WINDOW_K",
    "W_KINETICS_ARRHENIUS_A_NOT_POSITIVE",
    "W_KINETICS_ARRHENIUS_SUM_NEAR_CANCELLATION",
    "W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE",
    "W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE_IN_WINDOW",
    "W_KINETICS_ARRHENIUS_SUM_UNITS_DIFFER",
    "ArrheniusSumGroup",
    "ArrheniusSumJudgement",
    "ArrheniusTerm",
    "arrhenius_a_refusal",
    "arrhenius_entries_sum_group",
    "arrhenius_sum_k",
    "ea_to_kj_mol",
    "effective_units_refusal",
    "judge_arrhenius_sum",
    "judge_arrhenius_sums",
    "kinetics_sum_groups",
    "plog_sum_groups",
    "plog_terms_sum_groups",
    "summed_arrhenius_a_refusal",
    "temperature_grid",
]


def arrhenius_a_refusal(a: float | None, *, field: str, alone: bool) -> CodedValidationError | None:
    """Return the refusal for ``a``, or ``None`` if it is acceptable.

    :param a: The pre-exponential factor; ``None`` is not stated and never refused.
    :param field: Path of the value in the payload, named in the refusal.
    :param alone: Whether ``a`` is a single expression (needs ``a > 0``) or one term of a sum.

    A non-finite ``a`` is carried in the context as its string form (``'nan'``, ``'inf'``) so the error body stays JSON.
    """
    if a is None:
        return None
    finite = math.isfinite(a)
    if finite and (a > 0 or not alone):
        return None
    return CodedValidationError(
        W_KINETICS_ARRHENIUS_A_NOT_POSITIVE,
        f"{field} is {a!r}: a lone Arrhenius expression needs a finite A greater than zero, "
        "and a term of a sum needs a finite A of either sign.",
        context={
            "field": field,
            "a": a if finite else str(a),
            "expression": "single" if alone else "term_of_sum",
            "reason": "not_positive" if finite else "not_finite",
        },
    )


def summed_arrhenius_a_refusal(terms: Iterable[tuple[Hashable, str, float | None]]) -> CodedValidationError | None:
    """Return the first refusal over ``(evaluation point, field, a)`` terms, in input order.

    Terms sharing an evaluation point (a PLOG pressure, or one key for every term of a
    sum-of-Arrhenius rate) are a sum; a point with one term is a single expression.
    """
    listed = list(terms)
    size: dict[Hashable, int] = {}
    for point, _, a in listed:
        if a is not None:
            size[point] = size.get(point, 0) + 1
    for point, field, a in listed:
        refusal = arrhenius_a_refusal(a, field=field, alone=size.get(point, 0) == 1)
        if refusal is not None:
            return refusal
    return None


# ---------------------------------------------------------------------------
# The sum
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ArrheniusTerm:
    """One term ``a (T/t0_k)^n exp(-ea_kj_mol / RT)``, with ``a`` already in one unit shared by the whole sum."""

    a: float
    n: float = 0.0
    ea_kj_mol: float = 0.0
    t0_k: float = 1.0


@dataclass(frozen=True)
class ArrheniusSumGroup:
    """The terms of one sum, with the unit each states (``None`` for a term that states none).

    :param field: Path of the terms in the payload, named in a refusal.
    :param pressure_bar: The PLOG pressure the terms share, or ``None`` for a sum of Arrhenius terms.
    """

    field: str
    terms: tuple[ArrheniusTerm, ...]
    units: tuple[str | None, ...] = ()
    pressure_bar: float | None = None


@dataclass(frozen=True)
class ArrheniusSumJudgement:
    """The refusal (or ``None``) and the warnings, each a ``(code, context)`` pair, for one or more sums."""

    refusal: CodedValidationError | None = None
    warnings: tuple[tuple[str, dict], ...] = _dataclass_field(default_factory=tuple)


def temperature_grid(tmin_k: float, tmax_k: float, points: int = GRID_POINTS) -> tuple[float, ...]:
    """``points`` temperatures from ``tmin_k`` to ``tmax_k`` inclusive, equally spaced in ``1/T``.

    A range of one temperature returns that temperature once.
    """
    low, high = sorted((tmin_k, tmax_k))
    if low == high or points < 2:
        return (low,)
    inv_low, inv_high = 1.0 / high, 1.0 / low
    step = (inv_high - inv_low) / (points - 1)
    grid = [1.0 / (inv_high - i * step) for i in range(points)]
    grid[0], grid[-1] = low, high
    return tuple(grid)


def _ln_magnitude(term: ArrheniusTerm, temperature_k: float) -> float:
    return (
        math.log(abs(term.a))
        + term.n * math.log(temperature_k / term.t0_k)
        - term.ea_kj_mol * 1000.0 / (GAS_CONSTANT_J_MOL_K * temperature_k)
    )


def arrhenius_sum_k(temperature_k: float, terms: Sequence[ArrheniusTerm]) -> float:
    """The sum of the terms at ``temperature_k``. Never raises: the result can be zero, negative, ``inf`` or ``nan``."""
    total = 0.0
    for term in terms:
        if term.a == 0:
            continue
        if not math.isfinite(term.a):
            total += term.a
            continue
        ln_k = _ln_magnitude(term, temperature_k)
        magnitude = math.inf if ln_k >= _LN_MAX_FLOAT else math.exp(ln_k)
        total += math.copysign(magnitude, term.a)
    return total


def _log_sum_exp(values: list[float]) -> float:
    if not values:
        return -math.inf
    top = max(values)
    return top + math.log(sum(math.exp(v - top) for v in values))


def _point(temperature_k: float, terms: Sequence[ArrheniusTerm]) -> tuple[str, float]:
    """``(state, ratio)`` at one temperature: ``ok``, ``not_positive`` or ``not_finite``, and k over its positive terms.

    Judged on the logarithms of the terms, so a sum is neither refused because a positive term underflows nor
    crashes because one overflows.
    """
    positive: list[float] = []
    negative: list[float] = []
    for term in terms:
        if term.a == 0:
            continue
        if not math.isfinite(term.a):
            return "not_finite", math.nan
        ln_k = _ln_magnitude(term, temperature_k)
        (positive if term.a > 0 else negative).append(ln_k)
    if any(math.isnan(v) or v == math.inf for v in positive + negative):
        return "not_finite", math.nan
    ln_positive, ln_negative = _log_sum_exp(positive), _log_sum_exp(negative)
    if max(ln_positive, ln_negative) >= _LN_MAX_FLOAT:
        return "not_finite", math.nan
    if not ln_positive > ln_negative:
        return "not_positive", 0.0
    return "ok", -math.expm1(ln_negative - ln_positive)


def _json_number(value: float) -> float | str:
    return value if math.isfinite(value) else str(value)


def _refusal(
    state: str,
    temperature_k: float,
    terms: Sequence[ArrheniusTerm],
    *,
    field: str,
    pressure_bar: float | None,
    stated: bool,
    tmin_k: float,
    tmax_k: float,
) -> CodedValidationError:
    k = arrhenius_sum_k(temperature_k, terms)
    context: dict = {"field": field}
    if pressure_bar is not None:
        context["pressure_bar"] = pressure_bar
    context.update(
        {
            "temperature_k": temperature_k,
            "k": _json_number(k),
            "reason": state,
            "range": "stated" if stated else "window",
            "tmin_k": tmin_k,
            "tmax_k": tmax_k,
        }
    )
    where = f"{field} at {pressure_bar} bar" if pressure_bar is not None else field
    span = f"its stated range {tmin_k:g} to {tmax_k:g} K" if stated else f"{tmin_k:g} to {tmax_k:g} K"
    what = "is not finite" if state == "not_finite" else "is not above zero"
    return CodedValidationError(
        W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE,
        f"The sum of the terms of {where} {what} at {temperature_k:.6g} K (k = {k!r}); a summed rate must be "
        f"finite and above zero at every temperature of {span}.",
        context=context,
    )


def _intervals(temperatures: Sequence[float], failing: Sequence[bool]) -> list[list[float]]:
    """Each run of failing points widened to its passing neighbours, so it brackets the crossing; clamped at the ends.

    Bounds are rounded outward to 0.1 K, so a rounded bound never falls inside the run.
    """
    runs: list[list[float]] = []
    last_index = len(temperatures) - 1
    index = 0
    while index <= last_index:
        if not failing[index]:
            index += 1
            continue
        end = index
        while end < last_index and failing[end + 1]:
            end += 1
        low, high = temperatures[max(index - 1, 0)], temperatures[min(end + 1, last_index)]
        runs.append([math.floor(low * 10) / 10, math.ceil(high * 10) / 10])
        index = end + 1
    return runs


def judge_arrhenius_sum(
    terms: Sequence[ArrheniusTerm],
    *,
    tmin_k: float | None,
    tmax_k: float | None,
    field: str,
    pressure_bar: float | None = None,
) -> ArrheniusSumJudgement:
    """Judge one sum of terms, all in one unit, over the stated range or the fixed window.

    With both bounds stated, the sum is evaluated at both ends and at :data:`GRID_POINTS` points uniform in ``1/T``;
    the first point where it is not finite and above zero refuses the sum, with no tolerance. With either bound
    missing, the sum is evaluated on :data:`UNSTATED_RANGE_WINDOW_K`: it is refused when it is not finite anywhere in
    the window or not above zero at every point of it, and stored with a warning naming the window and the
    temperature intervals where it is not above zero when that holds at only some points. A sum that is above zero
    at every point but falls below :data:`NEAR_CANCELLATION_RATIO` of its positive terms at one earns a warning, never
    a refusal. A range is never invented.

    :param field: Path of the terms in the payload, named in a refusal.
    :param pressure_bar: The PLOG pressure of the terms, named in a refusal; ``None`` for a sum of Arrhenius terms.
    """
    stated = tmin_k is not None and tmax_k is not None
    if tmin_k is not None and tmax_k is not None:
        low, high = min(tmin_k, tmax_k), max(tmin_k, tmax_k)
    else:
        low, high = UNSTATED_RANGE_WINDOW_K
    grid = temperature_grid(low, high)
    states = [_point(t, terms) for t in grid]

    def refuse(index: int, state: str) -> ArrheniusSumJudgement:
        return ArrheniusSumJudgement(
            refusal=_refusal(
                state,
                grid[index],
                terms,
                field=field,
                pressure_bar=pressure_bar,
                stated=stated,
                tmin_k=low,
                tmax_k=high,
            )
        )

    if stated:
        for index, (state, _) in enumerate(states):
            if state != "ok":
                return refuse(index, state)
    else:
        for index, (state, _) in enumerate(states):
            if state == "not_finite":
                return refuse(index, state)
        if all(state == "not_positive" for state, _ in states):
            return refuse(0, "not_positive")
    warnings: list[tuple[str, dict]] = []
    failing = [state != "ok" for state, _ in states]
    if any(failing):
        context = {"window_tmin_k": low, "window_tmax_k": high, "intervals": _intervals(grid, failing)}
        if pressure_bar is not None:
            context["pressure_bar"] = pressure_bar
        warnings.append((W_KINETICS_ARRHENIUS_SUM_NOT_POSITIVE_IN_WINDOW, context))
    else:
        index = min(range(len(grid)), key=lambda i: states[i][1])
        ratio = states[index][1]
        if ratio < NEAR_CANCELLATION_RATIO:
            context = {
                "temperature_k": grid[index],
                "ratio": ratio,
                "threshold": NEAR_CANCELLATION_RATIO,
                "tmin_k": low,
                "tmax_k": high,
            }
            if pressure_bar is not None:
                context["pressure_bar"] = pressure_bar
            warnings.append((W_KINETICS_ARRHENIUS_SUM_NEAR_CANCELLATION, context))
    return ArrheniusSumJudgement(warnings=tuple(warnings))


def effective_units_refusal(
    units: Iterable[object | None], *, field: str, pressure_bar: float | None = None
) -> CodedValidationError | None:
    """Return the refusal if the terms of one sum do not share one unit of ``A``.

    :param units: The unit each term states, enum members or their string values; ``None`` is a term that states none
        and counts as a value of its own, since a number of a known unit cannot be summed with one of an unknown unit.
    """
    tokens = [NOT_STATED if u is None else str(getattr(u, "value", u)) for u in units]
    distinct = sorted(set(tokens))
    if len(distinct) < 2:
        return None
    context: dict = {"field": field}
    if pressure_bar is not None:
        context["pressure_bar"] = pressure_bar
    context["units"] = distinct
    where = f"{field} at {pressure_bar} bar" if pressure_bar is not None else field
    return CodedValidationError(
        W_KINETICS_ARRHENIUS_SUM_UNITS_DIFFER,
        f"The terms of {where} state different units of A ({', '.join(distinct)}); the terms of one sum are in "
        "one unit.",
        context=context,
    )


def judge_arrhenius_sums(
    groups: Sequence[ArrheniusSumGroup], *, tmin_k: float | None, tmax_k: float | None
) -> ArrheniusSumJudgement:
    """Judge every group: the units of every group first, then each sum, in input order.

    The first refusal is returned; otherwise the warnings of every group, in input order.
    """
    for group in groups:
        refusal = effective_units_refusal(group.units, field=group.field, pressure_bar=group.pressure_bar)
        if refusal is not None:
            return ArrheniusSumJudgement(refusal=refusal)
    warnings: list[tuple[str, dict]] = []
    for group in groups:
        judged = judge_arrhenius_sum(
            group.terms, tmin_k=tmin_k, tmax_k=tmax_k, field=group.field, pressure_bar=group.pressure_bar
        )
        if judged.refusal is not None:
            return judged
        warnings.extend(judged.warnings)
    return ArrheniusSumJudgement(warnings=tuple(warnings))


# ---------------------------------------------------------------------------
# Building the groups of a rate
# ---------------------------------------------------------------------------


def ea_to_kj_mol(value: float, units: Any) -> float:
    """``value`` in kJ/mol, given its unit as a token (``'kcal_mol'``) or an enum member carrying one.

    :raises ValueError: for a unit that is not one of :data:`EA_TO_KJ_MOL`.
    """
    token = str(getattr(units, "value", units))
    try:
        return value * EA_TO_KJ_MOL[token]
    except KeyError:
        raise ValueError(f"Unknown activation energy unit {token!r}; expected one of {sorted(EA_TO_KJ_MOL)}.") from None


def entry_value(entry: Any, name: str) -> Any:
    """Field ``name`` of a payload mapping or a model; ``None`` when absent."""
    return entry.get(name) if isinstance(entry, Mapping) else getattr(entry, name, None)


def unit_token(units: Any) -> str | None:
    """A unit as its string token: an enum member's value, a string as is, ``None`` for no unit."""
    return None if units is None else str(getattr(units, "value", units))


def _group(
    field: str,
    entries: Sequence[Any],
    ea_of: Callable[[Any], float | None],
    default_units: Any,
    pressure_bar: float | None = None,
) -> ArrheniusSumGroup:
    tokens = [unit_token(entry_value(e, "a_units") or default_units) for e in entries]
    terms = tuple(
        ArrheniusTerm(
            entry_value(e, "a") * (1.0 if t is None else A_UNIT_FACTORS[t][1]),
            entry_value(e, "n") or 0.0,
            ea_of(e) or 0.0,
        )
        for e, t in zip(entries, tokens, strict=True)
    )
    return ArrheniusSumGroup(field, terms, tuple(tokens), pressure_bar)


def _reported_ea_kj_mol(entry: Any) -> float | None:
    value, units = entry_value(entry, "reported_ea"), entry_value(entry, "reported_ea_units")
    return None if value is None or units is None else ea_to_kj_mol(value, units)


def _ea_kj_mol(entry: Any) -> float | None:
    return entry_value(entry, "ea_kj_mol")


def arrhenius_entries_sum_group(
    entries: Sequence[Any], *, default_units: Any = None, field: str = "arrhenius_entries"
) -> ArrheniusSumGroup | None:
    """The terms of a ``multi_arrhenius`` record as one sum, or ``None`` when there are none.

    :param entries: Payload mappings or models with ``a``, ``a_units``, ``n``, ``reported_ea`` and
        ``reported_ea_units``. A term that states no ``reported_ea`` and unit has an activation energy of zero.
    :param default_units: The record's unit of ``A``, taken by a term that states none (token or enum member).
    """
    if not entries:
        return None
    return _group(field, entries, _reported_ea_kj_mol, default_units)


def _by_pressure(entries: Iterable[Any]) -> dict[float, list[Any]]:
    grouped: dict[float, list[Any]] = {}
    for entry in entries:
        grouped.setdefault(entry_value(entry, "pressure_bar"), []).append(entry)
    return grouped


def plog_sum_groups(
    entries: Iterable[Any], *, default_units: Any = None, field: str = "plog_entries"
) -> list[ArrheniusSumGroup]:
    """The entries of each PLOG pressure as one sum, in the order the pressures first appear.

    :param entries: Payload mappings or models with ``pressure_bar``, ``a``, ``a_units``, ``n`` and ``ea_kj_mol``.
    :param default_units: The unit of ``A`` taken by an entry that states none.
    :param field: Path of the entries in the payload, named in a refusal.
    """
    return [
        _group(field, group, _ea_kj_mol, default_units, pressure)
        for pressure, group in _by_pressure(entries).items()
    ]


def plog_terms_sum_groups(
    terms: Iterable[Iterable[Any]], *, default_units: Any = None, field: str = "plog_terms"
) -> list[ArrheniusSumGroup]:
    """The PLOG pressure groups of each term of a ``multi_plog`` record, named ``plog_terms[t]``.

    Entries of two terms at one pressure are not a sum: each term is its own table.
    """
    groups: list[ArrheniusSumGroup] = []
    for t, term in enumerate(terms):
        groups.extend(plog_sum_groups(term, default_units=default_units, field=f"{field}[{t}]"))
    return groups


def kinetics_sum_groups(record: Any) -> list[ArrheniusSumGroup]:
    """Every sum of a kinetics record, ready for :func:`judge_arrhenius_sums`.

    :param record: The payload (a mapping) or model with ``model_kind``, ``a_units``, ``arrhenius_entries``,
        ``plog_entries`` and ``plog_terms``. The terms of a ``multi_arrhenius`` record are one sum, each PLOG pressure
        of ``plog_entries`` is one, and each PLOG pressure of each term of ``plog_terms`` is one.

    A term that states no ``a_units`` takes the record's. ``a`` is taken to one unit, ``n`` and the activation energy
    default to zero, and ``T0`` is 1 K.
    """
    default_units = entry_value(record, "a_units")
    groups: list[ArrheniusSumGroup] = []
    if unit_token(entry_value(record, "model_kind")) == "multi_arrhenius":
        group = arrhenius_entries_sum_group(entry_value(record, "arrhenius_entries") or (), default_units=default_units)
        if group is not None:
            groups.append(group)
    groups.extend(plog_sum_groups(entry_value(record, "plog_entries") or (), default_units=default_units))
    groups.extend(plog_terms_sum_groups(entry_value(record, "plog_terms") or (), default_units=default_units))
    return groups
