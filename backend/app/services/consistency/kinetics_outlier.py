"""A computed rate coefficient against the other calculation-backed rates of the same reaction entry.

The comparison value at each temperature is the median of ln k over the other rates that cover it. A rate is flagged
there when it is further from that median than a factor F(T) = max(3, exp(8000 / (R T))). Every factor is stored and
the tolerance only decides whether it is reported as a finding. The check never ranks, hides, selects or changes a rate.

Temperatures are the fixed grid below, inside the fit range of the record and of the rate it is compared with. Two rates
are compared only at the same pressure: a high-pressure limit with a high-pressure limit, a rate with no stated pressure
with another, and a pressure-dependent fit with another at an equal pressure; a ``multi_plog`` fit only at the
pressures every one of its terms was fitted at, where its rate is an exact sum. A falloff or Chebyshev fit, a rate that
is a component of a larger one, a rate whose direction or reaction order differs, or a degeneracy convention that is not
stated is not compared. A peer whose rate cannot be evaluated at a grid temperature is left out there and listed as skipped;
only the record's own rate that cannot be evaluated leaves it not judged.

What is stored is numbers, codes and public refs. The stored result is a summary finding, one finding per compared
point and one per rate left out with its reason; :func:`assemble` joins them again.
"""

from __future__ import annotations

import json
import math
import statistics
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import object_session, selectinload
from tckdb_schemas.fragments.kinetics_arrhenius import A_UNIT_FACTORS, ArrheniusTerm, arrhenius_sum_k

from app.chemistry.arrhenius import GAS_CONSTANT_J_MOL_K
from app.db.models.common import (
    KineticsDegeneracyConvention,
    KineticsModelKind,
    KineticsRepresentationRole,
    PressureContext,
    RecordReviewStatus,
    ScientificOriginKind,
    SubmissionRecordType,
)
from app.db.models.kinetics import Kinetics
from app.db.models.record_review import RecordReview
from app.services.consistency.core import KINETICS_HASH_EXCLUDED_COLUMNS, AdvisoryResult, encoded, finding, snapshot
from app.services.kinetics_plog_terms import plog_terms_of
from app.services.trust.rubrics import KINETICS_OUTLIER_COMPARISON

RUNNER = "kinetics_outlier_comparison"

RATE_DIFFERS = "rate_differs_from_other_calculations"
RATE_WITHIN_FACTOR = "rate_within_factor_of_other_calculations"
NO_OTHER_RATE = "no_other_comparable_rate"
NO_SHARED_TEMPERATURE = "no_shared_temperature"
RATE_NOT_EVALUABLE = "rate_not_evaluable_not_judged"
RECORD_NOT_CALCULATION_BACKED = "record_not_calculation_backed_not_judged"
PEER_NOT_EVALUABLE = "peer_rate_not_evaluable_at_temperature"

SUMMARY, POINT, SKIPPED = "summary", "point", "skipped"

#: K. Compared at the grid temperatures inside both fit ranges.
GRID_K: tuple[float, ...] = (300.0, 400.0, 500.0, 600.0, 800.0, 1000.0, 1500.0, 2000.0)

# Tolerances: TCKDB paper SI, outlier check.
FACTOR_FLOOR = 3.0
FACTOR_ENERGY_J_MOL = 8000.0

MAX_LISTED_POINTS = 30
MAX_LISTED_SKIPPED = 10
_MAX_LISTED_PEERS = 10

_COMPARED_MODELS = frozenset(
    {
        KineticsModelKind.arrhenius,
        KineticsModelKind.modified_arrhenius,
        KineticsModelKind.multi_arrhenius,
        KineticsModelKind.plog,
        KineticsModelKind.multi_plog,
    }
)

_LIMIT, _UNSTATED, _PRESSURE = "limit", "unstated", "pressure"
_PressureKey = tuple[str, float | None]


def tolerance_factor(temperature_k: float) -> float:
    """F(T): the factor a rate may differ from the others by at this temperature before it is flagged."""
    return max(FACTOR_FLOOR, math.exp(FACTOR_ENERGY_J_MOL / (GAS_CONSTANT_J_MOL_K * temperature_k)))


class _NotEvaluable(Exception):
    """A rate that cannot be evaluated, with the token that says why."""


@dataclass(frozen=True)
class _Fit:
    rate: Kinetics
    ref: str
    order: int
    tmin_k: float
    tmax_k: float
    curves: dict[_PressureKey, tuple[ArrheniusTerm, ...]] = field(default_factory=dict)

    def ln_k(self, key: _PressureKey, temperature_k: float) -> float:
        value = arrhenius_sum_k(temperature_k, self.curves[key])
        # A rate below the smallest normal float underflows in any other consumer, so it is not compared.
        if not math.isfinite(value) or value < sys.float_info.min:
            raise _NotEvaluable("rate_not_positive_or_out_of_range")
        return math.log(value)


def _convention_factor(rate: Kinetics) -> float:
    convention = rate.degeneracy_convention
    if convention is KineticsDegeneracyConvention.already_applied:
        return 1.0
    if convention is KineticsDegeneracyConvention.not_applied:
        if rate.degeneracy is None or not math.isfinite(rate.degeneracy) or rate.degeneracy <= 0:
            raise _NotEvaluable("degeneracy_not_stated")
        return float(rate.degeneracy)
    raise _NotEvaluable("degeneracy_convention_unknown")


def _term(a, units, n, ea, t0, degeneracy, *, summed: bool) -> tuple[int, ArrheniusTerm]:
    """The term in cm3, mol, s. A lone expression needs a finite A above zero; a term of a sum may have either sign."""
    if units is None:
        raise _NotEvaluable("units_not_stated")
    if a is None or not math.isfinite(a) or (a <= 0 and not summed):
        raise _NotEvaluable("rate_not_stated")
    order, to_cm3_mol_s = A_UNIT_FACTORS[getattr(units, "value", units)]
    return order, ArrheniusTerm(a * to_cm3_mol_s * degeneracy, n or 0.0, ea or 0.0, t0)


def _pressure_key(rate: Kinetics) -> _PressureKey:
    context = rate.pressure_context
    if context is None:
        return (_UNSTATED, None)
    if context is PressureContext.high_p_limit:
        return (_LIMIT, None)
    if rate.pressure_bar is None:
        raise _NotEvaluable("pressure_not_stated")
    return (_PRESSURE, float(rate.pressure_bar))


def _fit(rate: Kinetics) -> _Fit:
    """The rate as terms per pressure, or the reason it cannot be read."""
    if rate.representation_role is KineticsRepresentationRole.additive_component:
        raise _NotEvaluable("additive_component")
    if rate.model_kind not in _COMPARED_MODELS:
        raise _NotEvaluable("representation_not_compared")
    degeneracy = _convention_factor(rate)
    if rate.tmin_k is None or rate.tmax_k is None:
        raise _NotEvaluable("temperature_range_not_stated")
    orders: set[int] = set()
    curves: dict[_PressureKey, tuple[ArrheniusTerm, ...]] = {}
    if rate.model_kind is KineticsModelKind.plog:
        by_pressure: dict[float, list[ArrheniusTerm]] = {}
        for entry in rate.plog_entries:
            order, term = _term(
                entry.a, entry.a_units or rate.a_units, entry.n, entry.ea_kj_mol, 1.0, degeneracy, summed=True
            )
            orders.add(order)
            by_pressure.setdefault(float(entry.pressure_bar), []).append(term)
        curves = {(_PRESSURE, bar): tuple(terms) for bar, terms in by_pressure.items()}
    elif rate.model_kind is KineticsModelKind.multi_plog:
        # Only a pressure every term was fitted at has an exact rate: there it is the sum of each term's Arrhenius entries.
        tables: list[dict[float, list[ArrheniusTerm]]] = []
        for _, entries in plog_terms_of(rate.plog_entries):
            table: dict[float, list[ArrheniusTerm]] = {}
            for entry in entries:
                order, term = _term(
                    entry.a, entry.a_units or rate.a_units, entry.n, entry.ea_kj_mol, 1.0, degeneracy, summed=True
                )
                orders.add(order)
                table.setdefault(float(entry.pressure_bar), []).append(term)
            tables.append(table)
        shared = set.intersection(*(set(table) for table in tables)) if tables else set()
        curves = {(_PRESSURE, bar): tuple(t for table in tables for t in table[bar]) for bar in sorted(shared)}
        if not curves and len(orders) == 1:
            raise _NotEvaluable("terms_share_no_pressure")
    elif rate.model_kind is KineticsModelKind.multi_arrhenius:
        terms = []
        for entry in sorted(rate.arrhenius_entries, key=lambda e: e.entry_index):
            order, term = _term(
                entry.a, entry.a_units or rate.a_units, entry.n, entry.ea_kj_mol, 1.0, degeneracy, summed=True
            )
            orders.add(order)
            terms.append(term)
        curves = {_pressure_key(rate): tuple(terms)} if terms else {}
    else:
        order, term = _term(rate.a, rate.a_units, rate.n, rate.ea_kj_mol, rate.t0_k, degeneracy, summed=False)
        orders.add(order)
        curves = {_pressure_key(rate): (term,)}
    if len(orders) > 1:
        raise _NotEvaluable("units_differ_within_rate")
    if not curves:
        raise _NotEvaluable("rate_not_stated")
    return _Fit(rate, rate.public_ref, orders.pop(), float(rate.tmin_k), float(rate.tmax_k), curves)


def _is_calculation_backed(rate: Kinetics) -> bool:
    return rate.scientific_origin is ScientificOriginKind.computed and bool(rate.source_calculations)


def kinetics_peers(record: Kinetics) -> list[Kinetics]:
    """The other kinetics records of the record's reaction entry, with the relationships the comparison reads."""
    session = object_session(record)
    return list(
        session.scalars(
            select(Kinetics)
            .where(Kinetics.reaction_entry_id == record.reaction_entry_id, Kinetics.id != record.id)
            .options(
                selectinload(Kinetics.source_calculations),
                selectinload(Kinetics.plog_entries),
                selectinload(Kinetics.arrhenius_entries),
            )
            .order_by(Kinetics.id)
        )
    )


def _same_pressure(record_key: _PressureKey, peer_key: _PressureKey) -> bool:
    if record_key[0] != peer_key[0]:
        return False
    if record_key[0] == _PRESSURE:
        return math.isclose(record_key[1], peer_key[1], rel_tol=1e-9)
    return True


def _peer_match(own: _Fit, peer: _Fit) -> list[tuple[_PressureKey, _PressureKey]] | str:
    """The pressure keys of the record paired with the peer's, or the reason they cannot be."""
    pairs = [(a, b) for a in own.curves for b in peer.curves if _same_pressure(a, b)]
    if pairs:
        return pairs
    classes_own = {key[0] for key in own.curves}
    classes_peer = {key[0] for key in peer.curves}
    return "pressure_differs" if classes_own & classes_peer else "pressure_context_differs"


def _summary_reason_codes(points: list[dict], comparable: int) -> str:
    if comparable == 0:
        return NO_OTHER_RATE
    if not points:
        return NO_SHARED_TEMPERATURE
    return RATE_WITHIN_FACTOR if all(p["within"] for p in points) else RATE_DIFFERS


def _result(record: Kinetics, summary: dict, points: list[dict], skipped: list[tuple[str, str]], peer_refs, inputs):
    refs = [record.public_ref, record.reaction_entry.public_ref, *peer_refs[:18]]
    findings = [finding(record, {"part": SUMMARY, **summary}, refs)]
    for point in points[:MAX_LISTED_POINTS]:
        findings.append(finding(record, {"part": POINT, **point}, [record.public_ref]))
    for ref, reason in skipped[:MAX_LISTED_SKIPPED]:
        findings.append(finding(record, {"part": SKIPPED, "ref": ref, "reason": reason}, [ref]))
    return AdvisoryResult(record, RUNNER, KINETICS_OUTLIER_COMPARISON, tuple(findings), encoded(inputs))


def compare_kinetics_outlier(record: Kinetics) -> AdvisoryResult:
    """Pure comparison of one kinetics record's rate with the other rates of its reaction entry."""
    session = object_session(record)
    peers = kinetics_peers(record)
    statuses = (
        {
            row.record_id: row.status
            for row in session.execute(
                select(RecordReview.record_id, RecordReview.status).where(
                    RecordReview.record_type == SubmissionRecordType.kinetics,
                    RecordReview.record_id.in_([p.id for p in peers]),
                )
            )
        }
        if peers
        else {}
    )
    excluded = KINETICS_HASH_EXCLUDED_COLUMNS
    relations = ("source_calculations", "plog_entries", "arrhenius_entries")
    inputs: dict[str, Any] = {
        "target": snapshot(record, relations, exclude=excluded),
        "direction": record.direction,
        "reaction_entry": snapshot(record.reaction_entry),
        "grid_k": list(GRID_K),
        "policy": f"median-of-ln-k;factor-max-{FACTOR_FLOOR}-exp-{FACTOR_ENERGY_J_MOL}-over-RT;same-pressure;same-direction",
    }
    base: dict[str, Any] = {"unit": "cm3,mol,s", "grid_k": list(GRID_K)}

    def not_judged(reason: str, detail: str | None = None):
        summary = {**base, "reason": reason, "peer_count": 0, "skipped_count": 0}
        if detail is not None:
            summary["detail"] = detail
        return _result(record, summary, [], [], [], inputs)

    if not _is_calculation_backed(record):
        return not_judged(RECORD_NOT_CALCULATION_BACKED)
    try:
        own = _fit(record)
        if record.direction is None:
            raise _NotEvaluable("direction_not_stated")
    except _NotEvaluable as why:
        return not_judged(RATE_NOT_EVALUABLE, str(why))

    skipped: list[tuple[str, str]] = []
    candidates: list[tuple[_Fit, list[tuple[_PressureKey, _PressureKey]]]] = []
    for peer in peers:
        if statuses.get(peer.id) is RecordReviewStatus.rejected:
            skipped.append((peer.public_ref, "rejected"))
        elif not _is_calculation_backed(peer):
            skipped.append((peer.public_ref, "not_calculation_backed"))
        else:
            try:
                fit = _fit(peer)
            except _NotEvaluable as why:
                skipped.append((peer.public_ref, str(why)))
                continue
            if peer.direction is None:
                skipped.append((peer.public_ref, "direction_not_stated"))
            elif peer.direction != record.direction:
                skipped.append((peer.public_ref, "direction_differs"))
            elif peer.is_third_body != record.is_third_body:
                skipped.append((peer.public_ref, "third_body_differs"))
            elif fit.order != own.order:
                skipped.append((peer.public_ref, "reaction_order_differs"))
            else:
                matched = _peer_match(own, fit)
                if isinstance(matched, str):
                    skipped.append((peer.public_ref, matched))
                else:
                    candidates.append((fit, matched))
    inputs["peers"] = [snapshot(fit.rate, relations, exclude=excluded) for fit, _ in candidates]
    inputs["skipped"] = [list(item) for item in skipped]

    points: list[dict[str, Any]] = []
    used: set[str] = set()
    unevaluable: set[str] = set()
    try:
        for key in sorted(own.curves, key=lambda k: (k[0], k[1] or 0.0)):
            for temperature in GRID_K:
                if not own.tmin_k <= temperature <= own.tmax_k:
                    continue
                others: list[float] = []
                refs: list[str] = []
                for fit, matched in candidates:
                    if not fit.tmin_k <= temperature <= fit.tmax_k:
                        continue
                    for own_key, peer_key in matched:
                        if own_key != key:
                            continue
                        try:
                            others.append(fit.ln_k(peer_key, temperature))
                        except _NotEvaluable:
                            unevaluable.add(fit.ref)
                        else:
                            refs.append(fit.ref)
                if not others:
                    continue
                used.update(refs)
                ln_k = own.ln_k(key, temperature)
                median = statistics.median(others)
                factor_limit = tolerance_factor(temperature)
                points.append(
                    {
                        "pressure_bar": key[1] if key[0] == _PRESSURE else None,
                        "temperature_k": temperature,
                        "k": math.exp(ln_k),
                        "reference_k": math.exp(median),
                        "factor": math.exp(abs(ln_k - median)),
                        "tolerance_factor": factor_limit,
                        "peers": len(others),
                        "within": abs(ln_k - median) <= math.log(factor_limit),
                    }
                )
    except _NotEvaluable as why:
        return not_judged(RATE_NOT_EVALUABLE, str(why))

    skipped += [(fit.ref, PEER_NOT_EVALUABLE) for fit, _ in candidates if fit.ref in unevaluable]
    skipped += [(fit.ref, NO_SHARED_TEMPERATURE) for fit, _ in candidates if fit.ref not in used | unevaluable]
    peer_refs = sorted(used)
    summary = {
        **base,
        "reason": _summary_reason_codes(points, len(candidates)),
        "peer_count": len(peer_refs),
        "skipped_count": len(skipped),
        "peers": peer_refs[:_MAX_LISTED_PEERS],
        "points_compared": len(points),
        "points_flagged": sum(not p["within"] for p in points),
    }
    return _result(record, summary, points, skipped, peer_refs, inputs)


def assemble(messages: Iterable[str | dict]) -> dict[str, Any]:
    """The stored findings of one run as one mapping: the summary, with ``points`` and ``skipped`` listed beside it."""
    parts = [json.loads(m) if isinstance(m, str) else m for m in messages]
    summary = next((dict(p) for p in parts if p.get("part") == SUMMARY), {})
    summary.pop("part", None)
    summary.setdefault("peers", [])
    summary["points"] = [{k: v for k, v in p.items() if k != "part"} for p in parts if p.get("part") == POINT]
    summary["skipped"] = [{k: v for k, v in p.items() if k != "part"} for p in parts if p.get("part") == SKIPPED]
    return summary


__all__ = ["GRID_K", "RUNNER", "assemble", "compare_kinetics_outlier", "kinetics_peers", "tolerance_factor"]
