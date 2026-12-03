"""CHEMKIN mechanism serializer.

The exact inverse of a CHEMKIN importer: takes an :class:`ExportRecordSet`
produced by :mod:`app.services.scientific_read.export` and reduced to at most
one record per species or reaction by ``resolve_single_records`` (CHEMKIN cannot
represent multiple candidates per record, and the exporter never picks one: the
request names them or is refused) and emits the three canonical mechanism files:

* ``chem.inp``  — ELEMENTS / SPECIES / REACTIONS with Arrhenius, falloff
  (LOW/TROE/SRI), third-body efficiencies, PLOG, and Chebyshev blocks.
* ``therm.dat`` — NASA-7 14-coefficient thermo cards.
* ``tran.dat``  — transport (geometry index, epsilon/kB, sigma, dipole,
  polarizability, rotational relaxation).

A reaction line is written from the side its rate consumes: a ``reverse`` record is the reverse line. A record that
states no direction is written as no line and reported as a ``kinetics_direction`` gap. The arrow is the record's own
``reversible``; a record that states none is written ``<=>`` and reported as a ``kinetics_reversible`` gap.

Every species carries a ``!``-comment with its SMILES + TCKDB public ref
so an exported mechanism stays traceable back to the database. Anything
that cannot be represented (a species with only points/scalar thermo and
no NASA block, an unparseable structure) is reported as a gap rather than
emitted as a broken block.

Naming: species need short mechanism names. The default policy derives a
formula-based name with a numeric disambiguator; ``public_ref`` uses the
(sanitized) TCKDB ref. Names are guaranteed unique within one export.
"""
from __future__ import annotations

from collections import Counter

from app.db.models.common import KineticsModelKind
from app.services.scientific_read.export import (
    ExportGap,
    ExportRecordSet,
    ReactionExportRecord,
    SelectedKinetics,
)

# The names marked unused are shared helpers other modules and tests import from here.
from app.services.scientific_read.mechanism_plan import (
    _FALLOFF_KINDS,
    _KJ_PER_MOL_TO_CAL_PER_MOL,  # noqa: F401
    CODE_EXPORT_NO_REACTION_DIRECTION,
    MechanismExport,
    MechanismOptions,
    _a_to_mol_cm_s,
    _assign_names,
    _composition,  # noqa: F401
    _convert_ea,
    _elements,
    _flatten_cheb,
    _formula,  # noqa: F401
    _geometry_index,  # noqa: F401
    _rate_sides,
    _sanitize_name,  # noqa: F401
    _species_structure_comment,
    plan_rates,
    plan_thermo,
    plan_transport,
    rate_is_reversible,
    refuse_export_without_reaction_line,
    scalar_a_mol_cm_s,
    species_compositions,
    structure_comment,
    thermo_chemkin_incompatibilities,
    transport_not_written,
)

_EA_UNIT_HEADERS = {
    "cal/mol": "CAL/MOLE",
    "kcal/mol": "KCAL/MOLE",
    "j/mol": "JOULES/MOLE",
    "kj/mol": "KJOULES/MOLE",
    "k": "KELVINS",
}

#: POST-body options for CHEMKIN export.
ChemkinOptions = MechanismOptions

#: The CHEMKIN files (``chem.inp``, ``therm.dat``, ``tran.dat`` when it has a line) and their manifest facts.
ChemkinExport = MechanismExport


def _num(value: float) -> str:
    """A rate-block number in E notation with nine significant figures, the precision of the NASA cards."""
    return f"{value:.8E}"


def _chemkin_thermo_reasons(selected) -> list[str]:
    return thermo_chemkin_incompatibilities(selected.thermo, selected.nasa)


# ---------------------------------------------------------------------------
# therm.dat
# ---------------------------------------------------------------------------


def _nasa_card(name: str, comp: Counter, selected) -> list[str]:
    """Build the 4-line NASA-7 thermo card for one species.

    Coefficient ordering follows the CHEMKIN convention: coefficients 1-7
    are the high-temperature interval, 8-14 the low-temperature interval.
    TCKDB's authoritative convention (``tckdb_schemas.thermo.ThermoNASABase``
    and the read serialization) is ``a1..a7`` = LOW-temperature, ``b1..b7``
    = HIGH-temperature. Hence CHEMKIN high block ← ``b*``; low block ← ``a*``.
    """
    nasa = selected.nasa
    reasons = thermo_chemkin_incompatibilities(selected.thermo, nasa)
    if reasons:
        raise ValueError("; ".join(reasons))
    t_low, t_high, t_mid = nasa.t_low, nasa.t_high, nasa.t_mid

    # Element field: up to four "AA###" groups in cols 25-44.
    elem_field = ""
    for el in list(comp.items())[:4]:
        elem_field += f"{el[0][:2]:<2}{el[1]:>3d}"
    elem_field = elem_field.ljust(20)

    line1 = (
        f"{name:<18}"
        f"{'':6}"  # date cols 19-24
        f"{elem_field}"  # cols 25-44
        f"G"  # phase col 45
        f"{t_low:>10.3f}{t_high:>10.3f}{t_mid:>8.2f}"
        f"{'':6}"  # cols 74-79
        f"1"
    )

    high = [nasa.b1, nasa.b2, nasa.b3, nasa.b4, nasa.b5, nasa.b6, nasa.b7]
    low = [nasa.a1, nasa.a2, nasa.a3, nasa.a4, nasa.a5, nasa.a6, nasa.a7]
    coeffs = high + low

    def fmt(values: list[float]) -> str:
        return "".join(f"{v:>15.8E}" for v in values)

    # Coefficients occupy cols 1-75; the card-index digit must land in col 80
    # (``line[79]``) with the intervening cols 76-79 blank. Cantera's
    # ``parse_nasa7_section`` groups the four card lines *only* when
    # ``len(line) >= 80 and line[79] == marker`` for markers 1/2/3/4 — a marker
    # at any earlier column leaves the card ungrouped and the species with "no
    # thermo data". Pad each coefficient line to exactly 80 columns.
    line2 = f"{fmt(coeffs[0:5]):<75}    2"
    line3 = f"{fmt(coeffs[5:10]):<75}    3"
    line4 = f"{fmt(coeffs[10:14]):<75}    4"
    return [line1, line2, line3, line4]


def _build_therm_dat(
    record_set: ExportRecordSet,
    names: dict[int, str],
    compositions: dict[int, Counter | None],
    gaps: list[ExportGap],
) -> str:
    written = plan_thermo(
        record_set.species_records, compositions, gaps, thermo_reasons=_chemkin_thermo_reasons
    )
    lines = ["THERMO ALL", "   300.000  1000.000  5000.000"]
    for sr in record_set.species_records:
        se_id = sr.species_entry.id
        if se_id not in written:
            continue
        lines.append(
            f"! {names[se_id]}  {_species_structure_comment(sr)}  ref={sr.species.public_ref}"
        )
        lines.extend(_nasa_card(names[se_id], compositions[se_id], written[se_id]))
    lines.append("END")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# chem.inp
# ---------------------------------------------------------------------------


def _reaction_equation(
    rr: ReactionExportRecord,
    k,
    names_by_ref: dict[str, str],
    *,
    third_body: bool,
    simple_third_body: bool = False,
) -> str:
    """The equation of the rate ``k``: written from the side it consumes, with the record's own arrow when it states one."""

    def side(refs: tuple) -> str:
        toks = [names_by_ref.get(r, r) for r in refs]
        joined = " + ".join(toks) if toks else "M"
        return joined

    sides = _rate_sides(rr, k)
    assert sides is not None  # a record with no one-way direction is a gap, never a line
    arrow = "<=>" if rate_is_reversible(rr, k) else "=>"
    lhs = side(sides.consumes)
    rhs = side(sides.produces)
    # Two mutually-exclusive third-body forms. A *simple* third-body reaction
    # (generic ``+M`` collider, no falloff) carries a BARE ``+ M`` on both sides,
    # which raises the concentration order by one. Falloff / Chebyshev (pressure
    # dependent) carry the parenthesized ``(+M)`` form instead.
    if simple_third_body:
        lhs += " + M"
        rhs += " + M"
    elif third_body:
        lhs += " (+M)"
        rhs += " (+M)"
    return f"{lhs} {arrow} {rhs}"


def _efficiency_line(k, collider_names: dict[int, str]) -> str | None:
    """The ``<collider>/eff/ ...`` third-body efficiency line for a kinetics
    record, or ``None`` when the record carries no explicit efficiencies."""
    if not k.third_body_efficiencies:
        return None
    effs = " ".join(
        f"{collider_names.get(tb.collider_species_id, str(tb.collider_species_id))}/{_num(tb.efficiency)}/"
        for tb in k.third_body_efficiencies
    )
    return f"    {effs}" if effs else None


def _kinetics_lines(
    rr: ReactionExportRecord,
    sk: SelectedKinetics,
    names_by_ref: dict[str, str],
    collider_names: dict[int, str],
    options: ChemkinOptions,
) -> list[list[str]]:
    """Emit the CHEMKIN reaction block(s) for one kinetics record.

    Returns a list of *blocks*, each block being the lines of ONE CHEMKIN
    reaction: its main Arrhenius line plus any LOW/TROE/SRI/PLOG/CHEB/efficiency
    auxiliary lines. Almost every kinetics form yields a single block. A
    ``multi_arrhenius`` (sum-of-Arrhenius, i.e. a Chemkin ``DUPLICATE`` channel)
    yields one block *per Arrhenius term* — the same equation written once per
    term — because CHEMKIN represents ``k = Σ_i A_i T^{n_i} exp(−Ea_i/RT)`` as
    the reaction repeated, each copy marked ``DUPLICATE``. The assembly loop
    marks each block with ``DUPLICATE`` when its equation collides (which, for a
    multi-term record, is always).
    """
    k = sk.kinetics
    is_falloff = k.model_kind in _FALLOFF_KINDS
    is_chebyshev = k.model_kind is KineticsModelKind.chebyshev
    is_multi_arrhenius = k.model_kind is KineticsModelKind.multi_arrhenius
    # A *simple* third-body reaction (generic ``+M`` collider, no falloff/PDep):
    # the ``[M]`` term raises the main-line concentration order by one, so the
    # stored A is already at order+1 and the equation must carry a bare ``+ M``.
    is_simple_third_body = (
        bool(k.is_third_body) and not is_falloff and not is_chebyshev
    )
    has_third_body = (
        bool(k.third_body_efficiencies) or is_falloff or bool(k.is_third_body)
    )
    # A Chebyshev reaction is pressure-dependent and CHEMKIN requires it to be
    # written in the ``(+M)`` third-body form, exactly like falloff.
    eq = _reaction_equation(
        rr,
        k,
        names_by_ref,
        third_body=is_falloff or is_chebyshev,
        simple_third_body=is_simple_third_body,
    )

    if is_multi_arrhenius:
        # Sum-of-Arrhenius: the scalar a/n/ea are NULL by design; the terms live
        # in ``arrhenius_entries``. Emit one Arrhenius main-line block per term
        # (ordered by entry_index via the relationship's order_by). Each becomes
        # its own DUPLICATE-marked CHEMKIN reaction in the assembly loop. CHEMKIN
        # attaches auxiliary data per (duplicate) reaction, so when the record is
        # also a third-body reaction its efficiency line rides on EVERY term
        # block — otherwise the deposited colliders silently vanish and Cantera
        # loads the reaction with default (=1.0) efficiencies.
        eff_line = _efficiency_line(k, collider_names) if has_third_body else None
        blocks: list[list[str]] = []
        for entry in k.arrhenius_entries:
            a = _a_to_mol_cm_s(entry.a, entry.a_units or k.a_units)
            n = entry.n if entry.n is not None else 0.0
            ea = _convert_ea(entry.ea_kj_mol, options.energy_units)
            a_str = _num(a) if a is not None else "0.0"
            ea_str = _num(ea) if ea is not None else "0.0"
            block = [f"{eq}   {a_str} {_num(n)} {ea_str}"]
            if eff_line is not None:
                block.append(eff_line)
            blocks.append(block)
        return blocks

    if is_chebyshev:
        # k(T,P) lives entirely in the CHEB block; the main-line Arrhenius is a
        # required CHEMKIN placeholder (RMG convention: 1.0 0 0), not a stored
        # rate. Emit the placeholder so the file re-parses without inventing a
        # rate constant.
        lines = [f"{eq}   1.0000E+00 0.000 0.0000"]
    else:
        # CHEMKIN's line is A * T**n * exp(-Ea/RT) with no reference
        # temperature. A row stored at T0 != 1 K (k = A (T/T0)**n ...) is
        # written as the identical rate A / T0**n at 1 K; for a falloff
        # record this line is the high-pressure limit, which is the part T0
        # applies to.
        a = scalar_a_mol_cm_s(k)
        n = k.n if k.n is not None else 0.0
        ea = _convert_ea(k.ea_kj_mol, options.energy_units)
        a_str = _num(a) if a is not None else "0.0"
        ea_str = _num(ea) if ea is not None else "0.0"
        lines = [f"{eq}   {a_str} {_num(n)} {ea_str}"]

    if is_falloff and k.falloff is not None:
        fo = k.falloff
        low_a = _a_to_mol_cm_s(fo.low_a, fo.low_a_units or k.a_units)
        low_n = fo.low_n if fo.low_n is not None else 0.0
        low_ea = _convert_ea(fo.low_ea_kj_mol, options.energy_units) or 0.0
        low_a_str = _num(low_a) if low_a is not None else "0.0"
        lines.append(f"    LOW / {low_a_str} {_num(low_n)} {_num(low_ea)} /")
        if k.model_kind is KineticsModelKind.troe and fo.troe_alpha is not None:
            troe = [fo.troe_alpha, fo.troe_t3, fo.troe_t1]
            if fo.troe_t2 is not None:
                troe.append(fo.troe_t2)
            lines.append(
                "    TROE / "
                + " ".join(_num(v) for v in troe if v is not None)
                + " /"
            )
        elif k.model_kind is KineticsModelKind.sri and fo.sri_a is not None:
            sri = [fo.sri_a, fo.sri_b, fo.sri_c]
            if fo.sri_d is not None:
                sri.append(fo.sri_d)
            if fo.sri_e is not None:
                sri.append(fo.sri_e)
            lines.append(
                "    SRI / "
                + " ".join(_num(v) for v in sri if v is not None)
                + " /"
            )

    if has_third_body:
        eff_line = _efficiency_line(k, collider_names)
        if eff_line is not None:
            lines.append(eff_line)

    if k.model_kind is KineticsModelKind.plog and k.plog_entries:
        for pe in k.plog_entries:
            pa = _a_to_mol_cm_s(pe.a, pe.a_units or k.a_units)
            pn = pe.n if pe.n is not None else 0.0
            pea = _convert_ea(pe.ea_kj_mol, options.energy_units) or 0.0
            pa_str = _num(pa) if pa is not None else "0.0"
            # pressure in atm for PLOG (CHEMKIN convention); stored in bar.
            p_atm = pe.pressure_bar / 1.01325
            lines.append(
                f"    PLOG / {_num(p_atm)} {pa_str} {_num(pn)} {_num(pea)} /"
            )

    if k.model_kind is KineticsModelKind.chebyshev and k.chebyshev is not None:
        cb = k.chebyshev
        if cb.tmin_k is not None and cb.tmax_k is not None:
            lines.append(f"    TCHEB / {_num(cb.tmin_k)} {_num(cb.tmax_k)} /")
        if cb.pmin_bar is not None and cb.pmax_bar is not None:
            lines.append(
                f"    PCHEB / {_num(cb.pmin_bar / 1.01325)} {_num(cb.pmax_bar / 1.01325)} /"
            )
        flat = _flatten_cheb(cb.coefficients)
        lines.append(
            f"    CHEB / {cb.n_temperature} {cb.n_pressure} "
            + " ".join(_num(v) for v in flat)
            + " /"
        )
    return [lines]


def _build_chem_inp(
    record_set: ExportRecordSet,
    names: dict[int, str],
    compositions: dict[int, Counter | None],
    collider_names: dict[int, str],
    options: ChemkinOptions,
    gaps: list[ExportGap],
) -> tuple[str, int, int]:
    """``chem.inp``, the reaction lines written, and the reaction records that held a kinetics record."""
    names_by_ref = {
        sr.species_entry.public_ref: names[sr.species_entry.id]
        for sr in record_set.species_records
    }
    lines: list[str] = []

    lines.append("ELEMENTS")
    lines.append(" ".join(_elements(compositions)) or " ")
    lines.append("END")
    lines.append("")

    lines.append("SPECIES")
    for sr in record_set.species_records:
        se_id = sr.species_entry.id
        lines.append(
            f"{names[se_id]}   ! {_species_structure_comment(sr)} "
            f"ref={sr.species.public_ref}"
        )
    lines.append("END")
    lines.append("")

    header = f"REACTIONS {_EA_UNIT_HEADERS.get(options.energy_units.lower(), 'CAL/MOLE')} MOLES"
    lines.append(header)

    # CHEMKIN requires that any two reactions sharing an equation each carry a
    # DUPLICATE keyword (otherwise a downstream interpreter rejects the file).
    # A ``multi_arrhenius`` record is written once per Arrhenius term, all
    # sharing one equation, so each of its own lines is marked too.
    rates, reactions_with_kinetics, _ = plan_rates(record_set, gaps)
    written = 0
    for rate in rates:
        blocks = _kinetics_lines(rate.record, rate.selected, names_by_ref, collider_names, options)
        assert len(blocks) == rate.terms
        for block in blocks:
            lines.extend(block)
            if rate.duplicate:
                lines.append("    DUPLICATE")
        written += len(blocks)
    lines.append("END")
    return "\n".join(lines) + "\n", written, reactions_with_kinetics


# ---------------------------------------------------------------------------
# tran.dat
# ---------------------------------------------------------------------------


def _build_tran_dat(
    record_set: ExportRecordSet,
    names: dict[int, str],
    compositions: dict[int, Counter | None],
    gaps: list[ExportGap],
) -> str:
    """The tran.dat text, or ``""`` when no species produced a line."""
    written = plan_transport(record_set.species_records, compositions, gaps)
    lines: list[str] = []
    for sr in record_set.species_records:
        se_id = sr.species_entry.id
        planned = written.get(se_id)
        if planned is None:
            continue
        tr = planned.transport
        dipole = tr.dipole_debye or 0.0
        polar = tr.polarizability_angstrom3 or 0.0
        zrot = tr.rotational_relaxation or 0.0
        lines.append(
            f"{names[se_id]:<16}{planned.geometry_index:>4d}"
            f"{tr.epsilon_over_k_k:>10.3f}{tr.sigma_angstrom:>10.3f}"
            f"{dipole:>10.3f}{polar:>10.3f}{zrot:>10.3f}"
            f"    ! {_species_structure_comment(sr)} ref={sr.species.public_ref}"
            f" linearity={planned.geometry_source}"
        )
    return "\n".join(lines) + "\n" if lines else ""


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def serialize_chemkin(
    record_set: ExportRecordSet,
    *,
    options: ChemkinOptions | None = None,
    collider_names: dict[int, str] | None = None,
) -> ChemkinExport:
    """Serialize an export record set to CHEMKIN files.

    Returns the three (or two, without transport) mechanism files plus the
    combined gap list (the record-set's own selection gaps, followed by any
    serialization gaps: missing NASA block, unparseable structure, missing
    LJ pair). ``collider_names`` maps third-body ``species.id`` → mechanism
    name; unmapped colliders fall back to their id.
    """
    options = options or ChemkinOptions()
    collider_names = collider_names or {}

    compositions = species_compositions(record_set)
    names = _assign_names(
        record_set.species_records,
        naming_policy=options.naming_policy,
        compositions=compositions,
    )

    # Start from the record-set gaps (no qualifying thermo/kinetics), then
    # add serialization-specific gaps as files are built.
    gaps: list[ExportGap] = list(record_set.gaps)

    therm_dat = _build_therm_dat(record_set, names, compositions, gaps)
    chem_inp, reaction_lines, reactions_with_kinetics = _build_chem_inp(
        record_set, names, compositions, collider_names, options, gaps
    )
    files: dict[str, str] = {"therm.dat": therm_dat, "chem.inp": chem_inp}
    # An empty tran.dat is not a neutral file: Cantera's ck2yaml reads it and then
    # fails the species it finds no line for. Write the file only if it has a
    # line, and say why when it does not.
    tran_text = _build_tran_dat(record_set, names, compositions, gaps) if options.include_transport else ""
    if tran_text:
        files["tran.dat"] = tran_text
        transport = {"written": True, "reason_code": None, "reason": None}
    else:
        transport = transport_not_written(record_set, requested=options.include_transport, what="tran.dat")

    return ChemkinExport(
        files=files,
        gaps=gaps,
        transport=transport,
        reaction_lines=reaction_lines,
        reactions_with_kinetics=reactions_with_kinetics,
    )


def validate_chemkin_mechanism(files: dict[str, str]) -> None:
    """Prove an exported CHEMKIN mechanism is loadable, using Cantera's
    ``ck2yaml`` converter as the authoritative check.

    This is the ground-truth guard against handing a user a mechanism that a
    downstream interpreter (Cantera / Chemkin) would reject — most importantly
    one containing an *undeclared duplicate* reaction. It writes the exported
    files to a temporary directory, runs the strict (non-``permissive``)
    ``ck2yaml`` converter (which fails on unparsable thermo, unbalanced
    reactions, unknown species, bad kinetics blocks), and then *loads* the
    resulting YAML with :class:`cantera.Solution`.

    The second step is essential: ``ck2yaml.convert`` only translates the
    CHEMKIN text to YAML — it does **not** run Cantera's kinetics validation.
    Undeclared / unmatched ``DUPLICATE`` reactions are caught exclusively by
    ``Kinetics::checkDuplicates``, which fires when the phase is instantiated
    (the same check ``ck2yaml``'s CLI performs via its post-conversion
    ``Solution(out_name)`` pass). Without the ``Solution`` load an undeclared
    duplicate would slip through.

    :param files: the ``ChemkinExport.files`` mapping (``chem.inp`` required;
        ``therm.dat`` / ``tran.dat`` used when present).
    :raises ValueError: if the mechanism fails to convert or fails to load
        (Cantera diagnostics attached).
    :raises RuntimeError: if Cantera is not installed (it is an optional
        dependency, present in the test environment).
    """
    try:
        from cantera import Solution, ck2yaml
    except Exception as exc:  # pragma: no cover - cantera is a test/opt dep
        raise RuntimeError(
            "Cantera is required for CHEMKIN export validation "
            "(install with `mamba install -n tckdb_env -c conda-forge cantera`)."
        ) from exc

    import os
    import tempfile

    def _write(tmp: str, name: str) -> str | None:
        content = files.get(name)
        if not content:
            return None
        path = os.path.join(tmp, name)
        with open(path, "w") as fh:
            fh.write(content)
        return path

    with tempfile.TemporaryDirectory() as tmp:
        inp = _write(tmp, "chem.inp")
        if inp is None:
            raise ValueError("no chem.inp in the exported mechanism to validate")
        out_yaml = os.path.join(tmp, "mech.yaml")
        try:
            ck2yaml.convert(
                input_file=inp,
                thermo_file=_write(tmp, "therm.dat"),
                transport_file=_write(tmp, "tran.dat"),
                out_name=out_yaml,
                quiet=True,
                permissive=False,
            )
            # Instantiate the phase so Cantera runs its kinetics validation
            # (``checkDuplicates``, thermo/transport linkage). This is what
            # actually rejects an undeclared duplicate reaction.
            Solution(out_yaml)
        except Exception as exc:
            raise ValueError(
                f"Exported CHEMKIN mechanism failed Cantera validation: {exc}"
            ) from exc


__all__ = [
    "CODE_EXPORT_NO_REACTION_DIRECTION",
    "ChemkinExport",
    "ChemkinOptions",
    "refuse_export_without_reaction_line",
    "serialize_chemkin",
    "structure_comment",
    "thermo_chemkin_incompatibilities",
    "validate_chemkin_mechanism",
]
