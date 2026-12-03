"""Cantera YAML mechanism serializer.

Writes one ``mechanism.yaml`` from the plan of :mod:`app.services.scientific_read.mechanism_plan`, the same plan
the CHEMKIN serializer writes from: one ideal-gas phase, its species (composition, NASA-7 or NASA-9 thermo,
Lennard-Jones gas transport) and its reactions (elementary, three-body, falloff, pressure-dependent Arrhenius and
Chebyshev rates), in the field names of the Cantera YAML input reference.

Rate parameters are written in mol, cm, s and the requested activation-energy unit, declared in the ``units``
block; pressures are written in bar. Numbers are written with every digit of the stored value.

A species entry in Cantera YAML is its thermo, so a species with no writable thermo is left out (its gap says
why) and so is every reaction that names it. Anything a record holds that the format has no field for is a gap or
is carried in a ``note``; nothing is replaced by a default.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from itertools import pairwise

from app.chemistry.arrhenius import arrhenius_k
from app.db.models.common import ArrheniusAUnits, KineticsModelKind
from app.services.scientific_read.export import ExportGap, ExportRecordSet, SpeciesExportRecord
from app.services.scientific_read.mechanism_plan import (
    _FALLOFF_KINDS,
    MechanismExport,
    MechanismOptions,
    RatePlan,
    RateReview,
    TransportPlan,
    _a_to_mol_cm_s,
    _assign_names,
    _convert_ea,
    _elements,
    _flatten_cheb,
    _species_structure_comment,
    nasa7_incompatibility,
    plan_rates,
    plan_thermo,
    plan_transport,
    scalar_a_mol_cm_s,
    species_compositions,
    thermo_state_incompatibilities,
    transport_not_written,
)

#: The mechanism file of a Cantera export.
CANTERA_FILE = "mechanism.yaml"

#: POST-body options for Cantera export.
CanteraOptions = MechanismOptions

#: The Cantera ``mechanism.yaml`` and its manifest facts.
CanteraExport = MechanismExport

#: Request energy-unit token -> the unit name of the Cantera ``units`` block. An unknown token is cal/mol, the
#: unit the shared conversion falls back to.
_ACTIVATION_ENERGY_UNITS = {
    "cal/mol": "cal/mol",
    "cal/mole": "cal/mol",
    "kcal/mol": "kcal/mol",
    "kcal/mole": "kcal/mol",
    "j/mol": "J/mol",
    "joules/mole": "J/mol",
    "kj/mol": "kJ/mol",
    "kjoules/mole": "kJ/mol",
    "k": "K",
    "kelvins": "K",
}

_GEOMETRY = {0: "atom", 1: "linear", 2: "nonlinear"}

#: A units in which a stored rate is already a mol, cm, s number.
_MOL_CM_S = {ArrheniusAUnits.per_s, ArrheniusAUnits.cm3_mol_s, ArrheniusAUnits.cm6_mol2_s}

_PLAIN_KEY = re.compile(r"[A-Za-z][A-Za-z0-9]*\Z")
_YAML_WORDS = {"yes", "no", "true", "false", "on", "off", "null"}

_UNITS_ASSUMED = "A units not recorded: written as the mol, cm, s value"
_CHEBYSHEV_UNITS_ASSUMED = "Chebyshev coefficient units not recorded: written as mol, cm, s values"

#: The temperatures (K) at which Cantera requires a PLOG rate to be positive at every stated pressure.
_PLOG_CHECK_TEMPERATURES = (200.0, 500.0, 1000.0, 2000.0, 5000.0, 10000.0)


# ---------------------------------------------------------------------------
# YAML scalars
# ---------------------------------------------------------------------------


def _num(value: float) -> str:
    """A float with every digit of the stored value, always readable as a YAML float."""
    text = repr(float(value))
    mantissa, exp, exponent = text.partition("e")
    if "." not in mantissa:
        mantissa += ".0"
    return f"{mantissa}{exp}{exponent}"


def _text(value: str) -> str:
    """A double-quoted YAML string."""
    return json.dumps(value)


def _key(value: str) -> str:
    """A mapping key, quoted unless it is a plain word no YAML reader takes for a boolean or null."""
    return value if _PLAIN_KEY.match(value) and value.lower() not in _YAML_WORDS else _text(value)


def _row(values) -> str:
    return "[" + ", ".join(_num(v) for v in values) + "]"


def _names(names: list[str]) -> str:
    return "[" + ", ".join(_text(n) for n in names) + "]"


# ---------------------------------------------------------------------------
# Thermo
# ---------------------------------------------------------------------------


def _thermo_model(selected) -> str | None:
    """The polynomial a selected thermo is written as: its own kind when it holds both, ``None`` when neither."""
    intervals = getattr(selected, "nasa9_intervals", None)
    if intervals and (getattr(selected, "model_kind", None) == "nasa9" or selected.nasa is None):
        return "NASA9"
    return "NASA7" if selected.nasa is not None else None


def _nasa9_incompatibility(intervals) -> str | None:
    ordered = sorted(intervals, key=lambda iv: iv.interval_index)
    for iv in ordered:
        values = [iv.t_min_k, iv.t_max_k, *(getattr(iv, f"a{i}") for i in range(1, 10))]
        if any(v is None or not math.isfinite(v) for v in values) or not iv.t_min_k < iv.t_max_k:
            return "incomplete or invalid NASA-9 bounds/coefficients"
    if any(lower.t_max_k != upper.t_min_k for lower, upper in pairwise(ordered)):
        return "NASA-9 intervals are not contiguous: Cantera holds one boundary between adjacent intervals"
    return None


def thermo_cantera_incompatibilities(selected) -> list[str]:
    """Reasons a selected thermo cannot be written as a gas, 1 atm NASA-7 or NASA-9 species entry."""
    reasons = thermo_state_incompatibilities(selected.thermo, label="Cantera export")
    model = _thermo_model(selected)
    if model is None:
        reasons.append("selected thermo has no NASA-7 or NASA-9 block (unsupported representation)")
        return reasons
    invalid = (
        nasa7_incompatibility(selected.nasa) if model == "NASA7" else _nasa9_incompatibility(selected.nasa9_intervals)
    )
    if invalid:
        reasons.append(invalid)
    return reasons


def _thermo_lines(selected) -> list[str]:
    if _thermo_model(selected) == "NASA9":
        ordered = sorted(selected.nasa9_intervals, key=lambda iv: iv.interval_index)
        bounds = [ordered[0].t_min_k, *(iv.t_max_k for iv in ordered)]
        rows = [[getattr(iv, f"a{i}") for i in range(1, 10)] for iv in ordered]
        model = "NASA9"
    else:
        nasa = selected.nasa
        bounds = [nasa.t_low, nasa.t_mid, nasa.t_high]
        # Cantera orders the ranges from low to high temperature: a1..a7 are the low range, b1..b7 the high.
        rows = [
            [nasa.a1, nasa.a2, nasa.a3, nasa.a4, nasa.a5, nasa.a6, nasa.a7],
            [nasa.b1, nasa.b2, nasa.b3, nasa.b4, nasa.b5, nasa.b6, nasa.b7],
        ]
        model = "NASA7"
    return [
        "  thermo:",
        f"    model: {model}",
        f"    temperature-ranges: {_row(bounds)}",
        "    data:",
        *(f"    - {_row(row)}" for row in rows),
    ]


# ---------------------------------------------------------------------------
# Species
# ---------------------------------------------------------------------------


def _species_composition(sr: SpeciesExportRecord, comp: Counter) -> dict[str, int]:
    """Element symbol -> count as Cantera spells it, with the charge as electrons (``E``)."""
    out = {symbol.capitalize(): comp[symbol] for symbol in _elements({0: comp})}
    charge = getattr(sr.species, "charge", 0) or 0
    if charge:
        out["E"] = -charge
    return out


def _transport_lines(planned: TransportPlan) -> list[str]:
    tr = planned.transport
    lines = [
        "  transport:",
        "    model: gas",
        f"    geometry: {_GEOMETRY[planned.geometry_index]}",
        f"    well-depth: {_num(tr.epsilon_over_k_k)}",
        f"    diameter: {_num(tr.sigma_angstrom)}",
    ]
    for field_name, stored in (
        ("dipole", tr.dipole_debye),
        ("polarizability", tr.polarizability_angstrom3),
        ("rotational-relaxation", tr.rotational_relaxation),
    ):
        if stored is not None:
            lines.append(f"    {field_name}: {_num(stored)}")
    lines.append(f"    note: {_text('linearity=' + planned.geometry_source)}")
    return lines


# ---------------------------------------------------------------------------
# Reactions
# ---------------------------------------------------------------------------


def _is_simple_third_body(k) -> bool:
    """A generic ``+ M`` collider on a rate that is not falloff, PLOG or Chebyshev."""
    return bool(k.is_third_body) and k.model_kind not in _FALLOFF_KINDS and k.model_kind not in (
        KineticsModelKind.plog,
        KineticsModelKind.chebyshev,
    )


def _chebyshev_rows(cb) -> list[list[float]] | None:
    """The ``n_temperature`` x ``n_pressure`` coefficient matrix, or ``None`` when the stored one is not that shape."""
    flat = _flatten_cheb(cb.coefficients)
    if not flat or len(flat) != cb.n_temperature * cb.n_pressure:
        return None
    return [flat[i * cb.n_pressure : (i + 1) * cb.n_pressure] for i in range(cb.n_temperature)]


def _plog_not_positive(k) -> tuple[float, float] | None:
    """The first stated pressure and checked temperature at which the summed PLOG rate is not positive."""
    by_pressure: dict[float, list] = {}
    for entry in k.plog_entries:
        by_pressure.setdefault(entry.pressure_bar, []).append(entry)
    for pressure, entries in sorted(by_pressure.items()):
        for temperature in _PLOG_CHECK_TEMPERATURES:
            total = sum(
                arrhenius_k(
                    temperature,
                    a=_a_to_mol_cm_s(entry.a, entry.a_units or k.a_units),
                    n=entry.n,
                    ea_kj_mol=entry.ea_kj_mol,
                )
                for entry in entries
            )
            if not total > 0:
                return pressure, temperature
    return None


def _review_rate(rate: RatePlan, names_by_ref: dict[str, str], colliders: dict[int, list[str]]) -> RateReview:
    """What Cantera YAML cannot hold of one rate, and what is written in place of an unstated value."""
    k = rate.kinetics
    kind = k.model_kind
    verdict = RateReview()
    reasons = verdict.reasons
    numbers: list[float | None] = []
    unit_less = False
    assumed: list[str] = []

    if not rate.sides.consumes or not rate.sides.produces:
        reasons.append("a side of the reaction has no participant")
    if any(ref not in names_by_ref for ref in (*rate.sides.consumes, *rate.sides.produces)):
        reasons.append("a participant has no species entry in the file (see its composition or thermo gap)")

    efficiencies = list(k.third_body_efficiencies or [])
    takes_efficiencies = kind in _FALLOFF_KINDS or _is_simple_third_body(k)
    if efficiencies and not takes_efficiencies:
        reasons.append("collider efficiencies on a rate with no third body cannot be expressed in Cantera YAML")
    if k.is_third_body and kind in (KineticsModelKind.plog, KineticsModelKind.chebyshev):
        reasons.append("a third-body PLOG or Chebyshev rate cannot be expressed in Cantera YAML")
    if any(not colliders.get(tb.collider_species_id) for tb in efficiencies):
        reasons.append("a third-body collider has no species entry in the file")
    numbers.extend(tb.efficiency for tb in efficiencies)

    if kind is KineticsModelKind.multi_arrhenius:
        for entry in k.arrhenius_entries:
            numbers.extend([entry.a, entry.n or 0.0, entry.ea_kj_mol or 0.0])
            unit_less = unit_less or (entry.a_units or k.a_units) is None
    elif kind is KineticsModelKind.chebyshev:
        cb = k.chebyshev
        if cb is None:
            reasons.append("Chebyshev record has no coefficient block")
        else:
            if None in (cb.tmin_k, cb.tmax_k, cb.pmin_bar, cb.pmax_bar):
                reasons.append("Chebyshev record lacks its temperature or pressure range")
            rows = _chebyshev_rows(cb)
            if rows is None:
                reasons.append("Chebyshev coefficients are not an n_temperature x n_pressure matrix")
            else:
                numbers.extend(v for row in rows for v in row)
            numbers.extend(v for v in (cb.tmin_k, cb.tmax_k, cb.pmin_bar, cb.pmax_bar) if v is not None)
        if k.a_units is None:
            assumed.append(_CHEBYSHEV_UNITS_ASSUMED)
        elif k.a_units not in _MOL_CM_S:
            reasons.append(
                "Chebyshev coefficients are stated in units other than mol, cm, s; no conversion is performed"
            )
    elif kind is KineticsModelKind.plog:
        if not k.plog_entries:
            reasons.append("PLOG record has no pressure entries")
        for entry in k.plog_entries or []:
            numbers.extend([entry.pressure_bar, entry.a, entry.n or 0.0, entry.ea_kj_mol or 0.0])
            unit_less = unit_less or (entry.a_units or k.a_units) is None
    else:
        if k.a is None:
            reasons.append("no pre-exponential factor recorded")
        else:
            numbers.extend([scalar_a_mol_cm_s(k), k.n or 0.0, k.ea_kj_mol or 0.0])
            unit_less = unit_less or k.a_units is None

    if kind in _FALLOFF_KINDS:
        fo = k.falloff
        if fo is None:
            reasons.append("falloff record has no low-pressure limit")
        else:
            numbers.extend([fo.low_a, fo.low_n or 0.0, fo.low_ea_kj_mol or 0.0])
            if fo.low_a_units is None:
                reasons.append(
                    "low-pressure A units not recorded: its unit is of another order than the high-pressure A's "
                    "and is not taken from it"
                )
            if k.a is not None and fo.low_a is not None and k.a * fo.low_a < 0:
                reasons.append(
                    "the high- and low-pressure A have opposite signs: Cantera holds a falloff rate of one sign"
                )
            if kind is KineticsModelKind.troe:
                if None in (fo.troe_alpha, fo.troe_t3, fo.troe_t1):
                    reasons.append("Troe record lacks alpha, T3 or T1")
                numbers.extend(v for v in (fo.troe_alpha, fo.troe_t3, fo.troe_t1, fo.troe_t2) if v is not None)
            if kind is KineticsModelKind.sri:
                if None in (fo.sri_a, fo.sri_b, fo.sri_c):
                    reasons.append("SRI record lacks a, b or c")
                if (fo.sri_d is None) != (fo.sri_e is None):
                    reasons.append("SRI record states only one of d and e")
                numbers.extend(v for v in (fo.sri_a, fo.sri_b, fo.sri_c, fo.sri_d, fo.sri_e) if v is not None)

    if any(v is None or not math.isfinite(v) for v in numbers):
        reasons.append("a rate parameter is missing or not finite")
    elif kind is KineticsModelKind.plog and k.plog_entries:
        failed = _plog_not_positive(k)
        if failed is not None:
            reasons.append(
                f"the PLOG rate at {_num(failed[0])} bar is not positive at {_num(failed[1])} K: Cantera refuses "
                "the reaction"
            )
    if unit_less:
        assumed.insert(0, _UNITS_ASSUMED)
    if not reasons:
        verdict.assumptions.extend(assumed)
    return verdict


def _arrhenius(a: float, n: float | None, ea_kj_mol: float | None, options: MechanismOptions) -> str:
    ea = _convert_ea(ea_kj_mol, options.energy_units) or 0.0
    return f"A: {_num(a)}, b: {_num(n if n is not None else 0.0)}, Ea: {_num(ea)}"


def _equation(rate: RatePlan, names_by_ref: dict[str, str]) -> str:
    """The equation of a rate: written from the side it consumes, with the third body its form takes."""
    k = rate.kinetics
    lhs = " + ".join(names_by_ref[ref] for ref in rate.sides.consumes)
    rhs = " + ".join(names_by_ref[ref] for ref in rate.sides.produces)
    if _is_simple_third_body(k):
        lhs, rhs = f"{lhs} + M", f"{rhs} + M"
    elif k.model_kind in _FALLOFF_KINDS:
        lhs, rhs = f"{lhs} (+M)", f"{rhs} (+M)"
    return f"{lhs} {'<=>' if rate.reversible else '=>'} {rhs}"


def _rate_note(rate: RatePlan, names_by_entry_id: dict[int, str]) -> str:
    """Traceability and the stated conditions Cantera has no rate field for."""
    k = rate.kinetics
    parts = [f"ref={rate.record.reaction_entry.public_ref}", f"kinetics={k.public_ref}"]
    if getattr(k, "tmin_k", None) is not None:
        parts.append(f"tmin_k={_num(k.tmin_k)}")
    if getattr(k, "tmax_k", None) is not None:
        parts.append(f"tmax_k={_num(k.tmax_k)}")
    context = getattr(k, "pressure_context", None)
    if context is not None:
        parts.append(f"pressure_context={getattr(context, 'value', context)}")
    if getattr(k, "pressure_bar", None) is not None:
        parts.append(f"pressure_bar={_num(k.pressure_bar)}")
    bath = [
        f"{names_by_entry_id.get(bg.species_entry_id, bg.species_entry.public_ref)}:{_num(bg.mole_fraction)}"
        for bg in getattr(k, "bath_gases", None) or []
    ]
    if bath:
        parts.append("bath_gas=" + ",".join(sorted(bath)))
    if rate.assumptions:
        parts.append("units_assumed=mol,cm,s")
    return " ".join(parts)


def _reaction_entries(
    rate: RatePlan,
    names_by_ref: dict[str, str],
    colliders: dict[int, list[str]],
    names_by_entry_id: dict[int, str],
    options: MechanismOptions,
) -> list[list[str]]:
    """The YAML entries of one rate: one, or one per term of a sum."""
    k = rate.kinetics
    kind = k.model_kind
    head = [f"- equation: {_text(_equation(rate, names_by_ref))}"]
    tail: list[str] = []
    efficiencies = sorted(
        (name, tb.efficiency)
        for tb in k.third_body_efficiencies or []
        for name in colliders[tb.collider_species_id]
    )
    if efficiencies:
        tail.append("  efficiencies: {" + ", ".join(f"{_text(n)}: {_num(e)}" for n, e in efficiencies) + "}")
    if rate.duplicate:
        tail.append("  duplicate: true")
    tail.append(f"  note: {_text(_rate_note(rate, names_by_entry_id))}")

    def elementary(a: float, n, ea_kj_mol) -> list[str]:
        lines = [
            *head,
            f"  type: {'three-body' if _is_simple_third_body(k) else 'elementary'}",
            f"  rate-constant: {{{_arrhenius(a, n, ea_kj_mol, options)}}}",
        ]
        if a < 0:
            lines.append("  negative-A: true")
        return lines + tail

    if kind is KineticsModelKind.multi_arrhenius:
        return [
            elementary(_a_to_mol_cm_s(entry.a, entry.a_units or k.a_units), entry.n, entry.ea_kj_mol)
            for entry in k.arrhenius_entries
        ]

    if kind is KineticsModelKind.chebyshev:
        cb = k.chebyshev
        return [
            [
                *head,
                "  type: Chebyshev",
                f"  temperature-range: [{_num(cb.tmin_k)}, {_num(cb.tmax_k)}]",
                f"  pressure-range: [{_num(cb.pmin_bar)} bar, {_num(cb.pmax_bar)} bar]",
                "  data:",
                *(f"  - {_row(row)}" for row in _chebyshev_rows(cb)),
                *tail,
            ]
        ]

    if kind is KineticsModelKind.plog:
        return [
            [
                *head,
                "  type: pressure-dependent-Arrhenius",
                "  rate-constants:",
                *(
                    f"  - {{P: {_num(entry.pressure_bar)} bar, "
                    f"{_arrhenius(_a_to_mol_cm_s(entry.a, entry.a_units or k.a_units), entry.n, entry.ea_kj_mol, options)}}}"
                    for entry in k.plog_entries
                ),
                *tail,
            ]
        ]

    high_a = scalar_a_mol_cm_s(k)
    if kind in _FALLOFF_KINDS:
        fo = k.falloff
        low_a = _a_to_mol_cm_s(fo.low_a, fo.low_a_units)
        lines = [
            *head,
            "  type: falloff",
            f"  high-P-rate-constant: {{{_arrhenius(high_a, k.n, k.ea_kj_mol, options)}}}",
            f"  low-P-rate-constant: {{{_arrhenius(low_a, fo.low_n, fo.low_ea_kj_mol, options)}}}",
        ]
        if kind is KineticsModelKind.troe:
            troe = [("A", fo.troe_alpha), ("T3", fo.troe_t3), ("T1", fo.troe_t1), ("T2", fo.troe_t2)]
            lines.append("  Troe: {" + ", ".join(f"{key}: {_num(v)}" for key, v in troe if v is not None) + "}")
        elif kind is KineticsModelKind.sri:
            sri = [("A", fo.sri_a), ("B", fo.sri_b), ("C", fo.sri_c), ("D", fo.sri_d), ("E", fo.sri_e)]
            lines.append("  SRI: {" + ", ".join(f"{key}: {_num(v)}" for key, v in sri if v is not None) + "}")
        if high_a < 0 or low_a < 0:
            lines.append("  negative-A: true")
        return [lines + tail]

    return [elementary(high_a, k.n, k.ea_kj_mol)]


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def serialize_cantera(record_set: ExportRecordSet, *, options: CanteraOptions | None = None) -> CanteraExport:
    """Serialize an export record set to one Cantera YAML mechanism file.

    Returns ``mechanism.yaml`` plus the combined gap list: the record set's own selection gaps, then the gaps of
    the shared plan and of what Cantera YAML cannot hold.
    """
    options = options or CanteraOptions()
    compositions = species_compositions(record_set)
    names = _assign_names(
        record_set.species_records, naming_policy=options.naming_policy, compositions=compositions
    )
    gaps: list[ExportGap] = list(record_set.gaps)

    thermo = plan_thermo(
        record_set.species_records, compositions, gaps, thermo_reasons=thermo_cantera_incompatibilities
    )
    species = [sr for sr in record_set.species_records if sr.species_entry.id in thermo]
    for sr in species:
        if getattr(sr.species_entry, "isotope_key", None):
            gaps.append(
                ExportGap(
                    kind="composition",
                    ref=sr.species_entry.public_ref,
                    detail="isotope labels are not written: the composition names the elements, not their isotopes",
                )
            )
    names_by_ref = {sr.species_entry.public_ref: names[sr.species_entry.id] for sr in species}
    names_by_entry_id = {sr.species_entry.id: names[sr.species_entry.id] for sr in species}
    colliders: dict[int, list[str]] = {}
    for sr in species:
        colliders.setdefault(sr.species.id, []).append(names[sr.species_entry.id])

    rates, reactions_with_kinetics, planned_reaction_lines = plan_rates(
        record_set, gaps, review=lambda rate: _review_rate(rate, names_by_ref, colliders)
    )
    transports = (
        plan_transport(species, compositions, gaps, unit="transport entry") if options.include_transport else {}
    )
    if options.include_transport:
        gaps.extend(
            ExportGap(
                kind="transport",
                ref=sr.species_entry.public_ref,
                detail="no species entry to carry the transport record (see its composition or thermo gap)",
            )
            for sr in record_set.species_records
            if sr.transports and sr.species_entry.id not in thermo
        )
    every_species_has_transport = bool(species) and len(transports) == len(species)
    if every_species_has_transport:
        transport = {"written": True, "phase_model": "mixture-averaged", "reason_code": None, "reason": None}
    elif transports:
        transport = {
            "written": True,
            "phase_model": None,
            "reason_code": "not_every_species_has_transport",
            "reason": (
                f"transport entries were written for {len(transports)} of {len(species)} species; the phase "
                "declares no transport model because Cantera needs transport data for every species of a phase"
            ),
        }
    else:
        transport = {
            **transport_not_written(record_set, requested=options.include_transport, what="transport entry"),
            "phase_model": None,
        }

    elements = [e.capitalize() for e in _elements({i: compositions[i] for i in names_by_entry_id})]
    if any(getattr(sr.species, "charge", 0) for sr in species):
        elements.append("E")
    energy_unit = _ACTIVATION_ENERGY_UNITS.get(options.energy_units.lower(), "cal/mol")

    lines = [
        "generator: TCKDB",
        f"units: {{length: cm, time: s, quantity: mol, activation-energy: {energy_unit}}}",
        "",
        "phases:",
        "- name: gas",
        "  thermo: ideal-gas",
        "  elements: [" + ", ".join(_key(e) for e in elements) + "]",
        f"  species: {_names([names[sr.species_entry.id] for sr in species])}",
    ]
    if rates:
        lines += ["  kinetics: gas", "  reactions: all"]
    if every_species_has_transport:
        lines.append("  transport: mixture-averaged")
    lines += ["  state: {T: 300.0, P: 1.0 atm}", "", "species:"]
    for sr in species:
        se_id = sr.species_entry.id
        composition = _species_composition(sr, compositions[se_id])
        lines.append(f"- name: {_text(names[se_id])}")
        lines.append("  composition: {" + ", ".join(f"{_key(e)}: {n}" for e, n in composition.items()) + "}")
        lines.extend(_thermo_lines(thermo[se_id]))
        if se_id in transports:
            lines.extend(_transport_lines(transports[se_id]))
        lines.append(f"  note: {_text(_species_structure_comment(sr) + ' ref=' + sr.species.public_ref)}")
    reaction_lines = 0
    if rates:
        lines += ["", "reactions:"]
        for rate in rates:
            entries = _reaction_entries(rate, names_by_ref, colliders, names_by_entry_id, options)
            assert len(entries) == rate.terms
            for entry in entries:
                lines.extend(entry)
            reaction_lines += len(entries)

    return CanteraExport(
        files={CANTERA_FILE: "\n".join(lines) + "\n"},
        gaps=gaps,
        transport=transport,
        reaction_lines=reaction_lines,
        reactions_with_kinetics=reactions_with_kinetics,
        line_noun="Cantera reaction entry",
        planned_reaction_lines=planned_reaction_lines,
        species=len(record_set.species_records),
        species_entries=len(species),
    )


def validate_cantera_mechanism(files: dict[str, str]) -> None:
    """Load an exported ``mechanism.yaml`` with :class:`cantera.Solution`, which runs Cantera's own validation.

    :raises ValueError: if Cantera refuses the file (its diagnostics attached).
    :raises RuntimeError: if Cantera is not installed (an optional dependency, present in the test environment).
    """
    try:
        from cantera import Solution
    except Exception as exc:  # pragma: no cover - cantera is a test/opt dep
        raise RuntimeError("Cantera is required to validate a Cantera export.") from exc

    import os
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, CANTERA_FILE)
        with open(path, "w") as fh:
            fh.write(files[CANTERA_FILE])
        try:
            Solution(path)
        except Exception as exc:
            raise ValueError(f"Exported Cantera mechanism failed Cantera validation: {exc}") from exc


__all__ = [
    "CANTERA_FILE",
    "CanteraExport",
    "CanteraOptions",
    "serialize_cantera",
    "thermo_cantera_incompatibilities",
    "validate_cantera_mechanism",
]
