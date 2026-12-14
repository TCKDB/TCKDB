"""Cantera YAML mechanism serializer.

Writes one ``mechanism.yaml`` from the plan of :mod:`app.services.scientific_read.mechanism_plan`, the same plan
the CHEMKIN serializer writes from: one ideal-gas phase, its species (composition, NASA-7 or NASA-9 thermo,
Lennard-Jones gas transport) and its reactions (elementary, three-body, falloff, pressure-dependent Arrhenius and
Chebyshev rates), in the field names of the Cantera YAML input reference.

Rate parameters are written in mol, cm, s and the requested activation-energy unit, declared in the ``units``
block; pressures are written in bar. Numbers are written with every digit of the stored value.

Which species and rates are written, withheld and listed is decided by the shared plan, for every mechanism
format alike; this module adds only the thermo blocks Cantera YAML holds (NASA-7 and NASA-9) and the text.
"""

from __future__ import annotations

import json
import math
import re
from itertools import pairwise

from app.db.models.common import KineticsModelKind
from app.services.data_license import merge_licenses
from app.services.export_license import LicenseTally, license_text, marker, reference_marker, reference_text
from app.services.kinetics_plog_terms import plog_terms_of
from app.services.scientific_read.export import ExportGap, ExportRecordSet
from app.services.scientific_read.mechanism_plan import (
    _FALLOFF_KINDS,
    MechanismExport,
    MechanismOptions,
    RatePlan,
    TransportPlan,
    _a_to_mol_cm_s,
    _convert_ea,
    _species_structure_comment,
    canonical_energy_unit,
    chebyshev_rows_mol_cm_s,
    is_simple_third_body,
    nasa7_incompatibility,
    plan_rates,
    plan_species,
    plan_species_transport,
    scalar_a_mol_cm_s,
    thermo_state_incompatibilities,
    transport_not_written,
)

#: The mechanism file of a Cantera export.
CANTERA_FILE = "mechanism.yaml"

#: POST-body options for Cantera export.
CanteraOptions = MechanismOptions

#: The Cantera ``mechanism.yaml`` and its manifest facts.
CanteraExport = MechanismExport

#: Energy unit -> its name in the Cantera ``units`` block.
_ACTIVATION_ENERGY_UNITS = {
    "cal/mol": "cal/mol",
    "kcal/mol": "kcal/mol",
    "j/mol": "J/mol",
    "kj/mol": "kJ/mol",
    "k": "K",
}

_GEOMETRY = {0: "atom", 1: "linear", 2: "nonlinear"}

_PLAIN_KEY = re.compile(r"[A-Za-z][A-Za-z0-9]*\Z")
_YAML_WORDS = {"yes", "no", "true", "false", "on", "off", "null"}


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


def _cantera_thermo_reasons(sr, selected, comp) -> list[str]:
    return thermo_cantera_incompatibilities(selected)


def thermo_cantera_incompatibilities(selected) -> list[str]:
    """Reasons a selected thermo cannot be written as a gas, 1 atm NASA-7 or NASA-9 species entry."""
    reasons = thermo_state_incompatibilities(selected.thermo)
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
    lines.append(f"    note: {_text('linearity=' + planned.geometry_source + reference_marker(planned.reference))}")
    return lines


# ---------------------------------------------------------------------------
# Reactions
# ---------------------------------------------------------------------------


def _arrhenius(a: float, n: float | None, ea_kj_mol: float | None, options: MechanismOptions) -> str:
    ea = _convert_ea(ea_kj_mol, options.energy_units) or 0.0
    return f"A: {_num(a)}, b: {_num(n if n is not None else 0.0)}, Ea: {_num(ea)}"


def _equation(rate: RatePlan, names_by_ref: dict[str, str]) -> str:
    """The equation of a rate: written from the side it consumes, with the third body its form takes."""
    k = rate.kinetics
    lhs = " + ".join(names_by_ref[ref] for ref in rate.sides.consumes)
    rhs = " + ".join(names_by_ref[ref] for ref in rate.sides.produces)
    if is_simple_third_body(k):
        lhs, rhs = f"{lhs} + M", f"{rhs} + M"
    elif k.model_kind in _FALLOFF_KINDS:
        lhs, rhs = f"{lhs} (+M)", f"{rhs} (+M)"
    return f"{lhs} {'<=>' if rate.reversible else '=>'} {rhs}"


def _rate_note(rate: RatePlan, names_by_entry_id: dict[int, str]) -> str:
    """Traceability and the stated conditions Cantera has no rate field for."""
    k = rate.kinetics
    parts = [f"ref={rate.record.reaction_entry.public_ref}", f"kinetics={k.public_ref}"]
    if marker(rate.selected.license):
        parts.append(marker(rate.selected.license).strip())
    if rate.selected.reference is not None:
        parts.append(reference_marker(rate.selected.reference).strip())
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
            f"  type: {'three-body' if is_simple_third_body(k) else 'elementary'}",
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
                *(f"  - {_row(row)}" for row in chebyshev_rows_mol_cm_s(k)),
                *tail,
            ]
        ]

    if kind in (KineticsModelKind.plog, KineticsModelKind.multi_plog):
        # A multi_plog record is one entry per term; each term is its own table and the entries are summed by the
        # ``duplicate`` mark the caller puts on every one.
        tables = (
            [entries for _, entries in plog_terms_of(k.plog_entries)]
            if kind is KineticsModelKind.multi_plog
            else [k.plog_entries]
        )
        return [
            [
                *head,
                "  type: pressure-dependent-Arrhenius",
                "  rate-constants:",
                *(
                    f"  - {{P: {_num(entry.pressure_bar)} bar, "
                    f"{_arrhenius(_a_to_mol_cm_s(entry.a, entry.a_units or k.a_units), entry.n, entry.ea_kj_mol, options)}}}"
                    for entry in table
                ),
                *tail,
            ]
            for table in tables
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
    energy_unit = _ACTIVATION_ENERGY_UNITS[canonical_energy_unit(options.energy_units)]
    gaps: list[ExportGap] = list(record_set.gaps)
    plan = plan_species(record_set, gaps, naming_policy=options.naming_policy, thermo_reasons=_cantera_thermo_reasons)
    species, names, thermo = plan.species, plan.names, plan.thermo
    names_by_ref, colliders = plan.names_by_ref, plan.colliders

    rates, reactions_with_kinetics, planned_reaction_lines = plan_rates(record_set, gaps, plan)
    transports = plan_species_transport(
        record_set, plan, gaps, requested=options.include_transport, unit="transport entry"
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

    elements = [e.capitalize() for e in plan.elements()]

    tally = LicenseTally()
    for sr in species:
        tally.add(thermo[sr.species_entry.id].license, thermo[sr.species_entry.id].thermo.public_ref)
        if sr.species_entry.id in transports:
            written = transports[sr.species_entry.id]
            tally.add(written.license, written.transport.public_ref)
    for rate in rates:
        tally.add(rate.selected.license, rate.kinetics.public_ref)

    marked = (
        sum(thermo[sr.species_entry.id].reference is not None for sr in species)
        + sum(t.reference is not None for t in transports.values())
        + sum(rate.selected.reference is not None for rate in rates)
    )
    description = [*license_text(tally), *(["", *reference_text(marked)] if marked and tally.counts else reference_text(marked))]
    lines = [
        "generator: TCKDB",
        f"units: {{length: cm, time: s, quantity: mol, activation-energy: {energy_unit}}}",
        *(["description: |", *(f"  {line}".rstrip() for line in description)] if description else []),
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
        composition = {symbol.capitalize(): count for symbol, count in plan.element_counts(sr).items()}
        lines.append(f"- name: {_text(names[se_id])}")
        lines.append("  composition: {" + ", ".join(f"{_key(e)}: {n}" for e, n in composition.items()) + "}")
        lines.extend(_thermo_lines(thermo[se_id]))
        if se_id in transports:
            lines.extend(_transport_lines(transports[se_id]))
        held = [thermo[se_id].license, transports[se_id].license if se_id in transports else None]
        lines.append(
            f"  note: {_text(_species_structure_comment(sr) + ' ref=' + sr.species.public_ref + marker(merge_licenses(x for x in held if x is not None)) + reference_marker(thermo[se_id].reference))}"
        )
    reaction_lines = 0
    if rates:
        lines += ["", "reactions:"]
        for rate in rates:
            entries = _reaction_entries(rate, names_by_ref, colliders, names, options)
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
        species=plan.selected,
        species_entries=len(species),
        license_counts=tally.counts,
        license_notices=tally.notices,
        licenses=tally.by_ref,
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
