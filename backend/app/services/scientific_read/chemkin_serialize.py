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
so an exported mechanism stays traceable back to the database. A species
with no NASA-7 thermo the card can state has no entry in any of the files,
and a rate the files cannot hold is not written; each is a gap. Which
records those are is decided by :mod:`app.services.scientific_read.mechanism_plan`,
for every mechanism format alike.

Naming: a species is named by its formula, with a numeric disambiguator; names are unique within one export. A
NASA-7 card gives the name 18 columns, so the ``public_ref`` naming policy and any longer name are refused.
"""
from __future__ import annotations

from collections import Counter

from app.api.error_contract import CodedValueError
from app.db.models.common import KineticsModelKind
from app.services.export_license import LicenseTally, comment_lines, marker, reference_header, reference_marker
from app.services.kinetics_plog_terms import plog_terms_of
from app.services.scientific_read.export import ExportGap, ExportRecordSet

# The names marked unused are shared helpers other modules and tests import from here.
from app.services.scientific_read.mechanism_plan import (
    _FALLOFF_KINDS,
    _KJ_PER_MOL_TO_CAL_PER_MOL,  # noqa: F401
    CODE_EXPORT_CHEMKIN_NAMING_POLICY,
    CODE_EXPORT_CHEMKIN_SPECIES_NAME_TOO_LONG,
    CODE_EXPORT_NO_REACTION_DIRECTION,
    MechanismExport,
    MechanismOptions,
    RatePlan,
    SpeciesPlan,
    _a_to_mol_cm_s,
    _assign_names,  # noqa: F401
    _composition,  # noqa: F401
    _convert_ea,
    _elements,  # noqa: F401
    _flatten_cheb,  # noqa: F401
    _formula,  # noqa: F401
    _geometry_index,  # noqa: F401
    _sanitize_name,  # noqa: F401
    _species_structure_comment,
    canonical_energy_unit,
    chebyshev_rows_mol_cm_s,
    element_counts,
    is_simple_third_body,
    plan_rates,
    plan_species,
    plan_species_transport,
    refuse_export_without_reaction_line,
    scalar_a_mol_cm_s,
    structure_comment,
    thermo_chemkin_incompatibilities,
    transport_not_written,
)

#: Energy unit -> its word in the ``REACTIONS`` line.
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


def _full(value: float) -> str:
    """A number in E notation with seventeen significant figures: the stored value, digit for digit."""
    return f"{value:.16E}"


#: Columns a NASA-7 card gives the species name.
NAME_COLUMNS = 18


def _refuse_names_the_card_cannot_hold(species: SpeciesPlan) -> None:
    """Refuse an export with a species name longer than the name field of a NASA-7 card.

    :raises CodedValueError: ``export_chemkin_species_name_too_long`` (422).
    """
    refs = [
        sr.species_entry.public_ref
        for sr in species.species
        if len(species.names[sr.species_entry.id]) > NAME_COLUMNS
    ]
    if not refs:
        return
    raise CodedValueError(
        CODE_EXPORT_CHEMKIN_SPECIES_NAME_TOO_LONG,
        f"A CHEMKIN species name is limited to {NAME_COLUMNS} characters, and the name of {len(refs)} species of "
        "this export is longer: " + ", ".join(refs) + ". Leave the species out, or use the Cantera YAML export.",
        context={"limit": NAME_COLUMNS, "species": refs},
        message_prefix=False,
    )


#: A NASA-7 card states the composition in four fields of a two-letter symbol and a three-character count.
_CARD_ELEMENT_FIELDS = 4


def _fits_the_card_fields(counts: dict[str, int]) -> bool:
    """Whether a composition fits the fixed element fields of the first line of a NASA-7 card."""
    return len(counts) <= _CARD_ELEMENT_FIELDS and all(
        len(symbol) <= 2 and len(str(count)) <= 3 for symbol, count in counts.items()
    )


def chemkin_thermo_incompatibilities(selected) -> list[str]:
    """Reasons a selected thermo cannot be written as a CHEMKIN NASA-7 card; empty when it can."""
    return thermo_chemkin_incompatibilities(selected.thermo, selected.nasa)


def _chemkin_thermo_reasons(sr, selected, comp) -> list[str]:
    return chemkin_thermo_incompatibilities(selected)


# ---------------------------------------------------------------------------
# therm.dat
# ---------------------------------------------------------------------------


def _nasa_card(name: str, comp: Counter | dict[str, int], selected) -> list[str]:
    """Build the 4-line NASA-7 thermo card for one species.

    Coefficient ordering follows the CHEMKIN convention: coefficients 1-7
    are the high-temperature interval, 8-14 the low-temperature interval.
    TCKDB's authoritative convention (``tckdb_schemas.thermo.ThermoNASABase``
    and the read serialization) is ``a1..a7`` = LOW-temperature, ``b1..b7``
    = HIGH-temperature. Hence CHEMKIN high block ← ``b*``; low block ← ``a*``.

    A composition of more than four elements (the charge, written as electrons ``E``, counts as one) or with a
    count of more than three digits does not fit the fixed fields. It is written in CHEMKIN's extended form: the
    first line ends with ``&`` and the next line lists every element and its count.
    """
    nasa = selected.nasa
    reasons = thermo_chemkin_incompatibilities(selected.thermo, nasa)
    if reasons:
        raise ValueError("; ".join(reasons))
    t_low, t_high, t_mid = nasa.t_low, nasa.t_high, nasa.t_mid

    # Element field: up to four "AA###" groups in cols 25-44; the charge is the electron count, ``E``.
    extended = not _fits_the_card_fields(dict(comp))
    elem_field = "" if extended else "".join(f"{symbol:<2}{count:>3d}" for symbol, count in comp.items())

    line1 = (
        f"{name:<18}"
        f"{'':6}"  # date cols 19-24
        f"{elem_field:<20}"  # cols 25-44
        f"G"  # phase col 45
        f"{t_low:>10.3f}{t_high:>10.3f}{t_mid:>8.2f}"
        f"{'':6}"  # cols 74-79
        f"1"
    )
    first = [line1]
    if extended:
        first = [line1 + "&", " ".join(f"{symbol} {count}" for symbol, count in comp.items())]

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
    return [*first, line2, line3, line4]


def _build_therm_dat(species: SpeciesPlan, tally: LicenseTally) -> str:
    """``therm.dat``; ``tally`` takes the licence of every thermo record it holds."""
    lines = ["THERMO ALL", "   300.000  1000.000  5000.000"]
    marked = 0
    for sr in species.species:
        se_id = sr.species_entry.id
        name = species.names[se_id]
        selected = species.thermo[se_id]
        tally.add(selected.license, selected.thermo.public_ref)
        marked += selected.reference is not None
        lines.append(
            f"! {name}  {_species_structure_comment(sr)}  ref={sr.species.public_ref}{marker(selected.license)}"
            f"{reference_marker(selected.reference)}"
        )
        counts = element_counts(sr, species.compositions[se_id], ordered=False)
        lines.extend(_nasa_card(name, counts, selected))
    lines.append("END")
    return "\n".join([*comment_lines(tally), *reference_header(marked), *lines]) + "\n"


# ---------------------------------------------------------------------------
# chem.inp
# ---------------------------------------------------------------------------


def _reaction_equation(rate: RatePlan, names_by_ref: dict[str, str]) -> str:
    """The equation of a rate: written from the side it consumes, with the record's own arrow when it states one."""
    k = rate.kinetics
    lhs = " + ".join(names_by_ref[ref] for ref in rate.sides.consumes)
    rhs = " + ".join(names_by_ref[ref] for ref in rate.sides.produces)
    # Two mutually-exclusive third-body forms. A *simple* third-body reaction
    # (generic ``+M`` collider, no falloff) carries a BARE ``+ M`` on both sides,
    # which raises the concentration order by one. Falloff and Chebyshev (pressure
    # dependent) carry the parenthesized ``(+M)`` form instead.
    if is_simple_third_body(k):
        lhs, rhs = f"{lhs} + M", f"{rhs} + M"
    elif k.model_kind in _FALLOFF_KINDS or k.model_kind is KineticsModelKind.chebyshev:
        lhs, rhs = f"{lhs} (+M)", f"{rhs} (+M)"
    return f"{lhs} {'<=>' if rate.reversible else '=>'} {rhs}"


def _efficiency_line(k, colliders: dict[int, list[str]]) -> str | None:
    """The ``<collider>/eff/ ...`` third-body efficiency line of a rate, or ``None`` when it states none.

    A collider is written by the name of its species entry in the ``SPECIES`` block; a species with several
    entries in the file is written once per entry.
    """
    effs = " ".join(
        f"{name}/{_num(tb.efficiency)}/"
        for tb in k.third_body_efficiencies or []
        for name in colliders[tb.collider_species_id]
    )
    return f"    {effs}" if effs else None


def _main_line(
    eq: str, a: float | None, n: float | None, ea_kj_mol: float | None, options: ChemkinOptions, *, full: bool = False
) -> str:
    """The reaction line. A value the record does not state is the bare ``0.0``; ``full`` writes A, n and Ea digit for digit."""
    fmt = _full if full else _num
    ea = _convert_ea(ea_kj_mol, options.energy_units)
    a_str = fmt(a) if a is not None else "0.0"
    ea_str = fmt(ea) if ea is not None else "0.0"
    return f"{eq}   {a_str} {fmt(n if n is not None else 0.0)} {ea_str}"


def _arrhenius(
    a: float, n: float | None, ea_kj_mol: float | None, options: ChemkinOptions, *, full: bool = False
) -> str:
    """The three Arrhenius numbers of an auxiliary line (``LOW``, ``PLOG``); ``full`` writes them digit for digit."""
    fmt = _full if full else _num
    ea = _convert_ea(ea_kj_mol, options.energy_units) or 0.0
    return f"{fmt(a)} {fmt(n if n is not None else 0.0)} {fmt(ea)}"


def _kinetics_lines(rate: RatePlan, species: SpeciesPlan, options: ChemkinOptions) -> list[list[str]]:
    """The CHEMKIN reaction block(s) of one rate the plan writes.

    Returns a list of *blocks*, each block being the lines of ONE CHEMKIN
    reaction: its main Arrhenius line plus any LOW/TROE/SRI/PLOG/CHEB/efficiency
    auxiliary lines. Almost every kinetics form yields a single block. A
    ``multi_arrhenius`` (sum-of-Arrhenius, i.e. a Chemkin ``DUPLICATE`` channel)
    yields one block *per Arrhenius term* — the same equation written once per
    term — because CHEMKIN represents ``k = Σ_i A_i T^{n_i} exp(−Ea_i/RT)`` as
    the reaction repeated, each copy marked ``DUPLICATE``.
    """
    k = rate.kinetics
    kind = k.model_kind
    eq = _reaction_equation(rate, species.names_by_ref)
    # CHEMKIN attaches auxiliary data per (duplicate) reaction, so the efficiency line rides on every block.
    eff_line = _efficiency_line(k, species.colliders)
    tail = [eff_line] if eff_line is not None else []

    if kind is KineticsModelKind.multi_arrhenius:
        return [
            [
                # A term of a sum is written digit for digit: a rounded one shifts the sum.
                _main_line(
                    eq,
                    _a_to_mol_cm_s(entry.a, entry.a_units or k.a_units),
                    entry.n,
                    entry.ea_kj_mol,
                    options,
                    full=True,
                ),
                *tail,
            ]
            for entry in k.arrhenius_entries
        ]

    if kind is KineticsModelKind.chebyshev:
        # k(T,P) lives entirely in the CHEB block; the main-line Arrhenius is a
        # required CHEMKIN placeholder (RMG convention: 1.0 0 0), not a stored
        # rate. The block is written with every digit: an error in a coefficient
        # of log10 k is that error times ln 10 in k.
        cb = k.chebyshev
        flat = [v for row in chebyshev_rows_mol_cm_s(k) for v in row]
        return [
            [
                f"{eq}   1.0000E+00 0.000 0.0000",
                f"    TCHEB / {_full(cb.tmin_k)} {_full(cb.tmax_k)} /",
                f"    PCHEB / {_full(cb.pmin_bar / 1.01325)} {_full(cb.pmax_bar / 1.01325)} /",
                f"    CHEB / {cb.n_temperature} {cb.n_pressure} " + " ".join(_full(v) for v in flat) + " /",
            ]
        ]

    if kind is KineticsModelKind.multi_plog:
        # One reaction per term, each a complete PLOG table; the caller marks every one DUPLICATE, as CHEMKIN reads the
        # sum. A term is written digit for digit: a rounded entry shifts the sum.
        return [
            [
                _main_line(eq, None, None, None, options),
                *(
                    f"    PLOG / {_num(entry.pressure_bar / 1.01325)} "
                    + _arrhenius(
                        _a_to_mol_cm_s(entry.a, entry.a_units or k.a_units),
                        entry.n,
                        entry.ea_kj_mol,
                        options,
                        full=True,
                    )
                    + " /"
                    for entry in entries
                ),
            ]
            for _, entries in plog_terms_of(k.plog_entries)
        ]

    if kind is KineticsModelKind.plog:
        # The rate is the PLOG block; the main line holds the record's own A, n and Ea, which a PLOG record
        # need not state. Pressures are in atm (CHEMKIN), stored in bar.
        return [
            [
                _main_line(eq, scalar_a_mol_cm_s(k), k.n, k.ea_kj_mol, options),
                *(
                    f"    PLOG / {_num(entry.pressure_bar / 1.01325)} "
                    + _arrhenius(
                        _a_to_mol_cm_s(entry.a, entry.a_units or k.a_units),
                        entry.n,
                        entry.ea_kj_mol,
                        options,
                        full=True,
                    )
                    + " /"
                    for entry in k.plog_entries
                ),
            ]
        ]

    # CHEMKIN's line is A * T**n * exp(-Ea/RT) with no reference temperature.
    # A row stored at T0 != 1 K (k = A (T/T0)**n ...) is written as the
    # identical rate A / T0**n at 1 K; for a falloff record this line is the
    # high-pressure limit, which is the part T0 applies to.
    lines = [_main_line(eq, scalar_a_mol_cm_s(k), k.n, k.ea_kj_mol, options)]
    if kind in _FALLOFF_KINDS:
        fo = k.falloff
        low = _arrhenius(_a_to_mol_cm_s(fo.low_a, fo.low_a_units), fo.low_n, fo.low_ea_kj_mol, options)
        lines.append(f"    LOW / {low} /")
        if kind is KineticsModelKind.troe:
            troe = [fo.troe_alpha, fo.troe_t3, fo.troe_t1, fo.troe_t2]
            lines.append("    TROE / " + " ".join(_num(v) for v in troe if v is not None) + " /")
        elif kind is KineticsModelKind.sri:
            sri = [fo.sri_a, fo.sri_b, fo.sri_c, fo.sri_d, fo.sri_e]
            lines.append("    SRI / " + " ".join(_num(v) for v in sri if v is not None) + " /")
    return [lines + tail]


def _build_chem_inp(
    record_set: ExportRecordSet,
    species: SpeciesPlan,
    options: ChemkinOptions,
    gaps: list[ExportGap],
    tally: LicenseTally,
) -> tuple[str, int, int, int]:
    """``chem.inp``; the reaction lines written; the reaction records that held a kinetics record; and the lines
    there would be if every record with a direction were written."""
    lines: list[str] = []

    lines.append("ELEMENTS")
    lines.append(" ".join(species.elements()) or " ")
    lines.append("END")
    lines.append("")

    lines.append("SPECIES")
    marked = 0
    for sr in species.species:
        reference = species.thermo[sr.species_entry.id].reference
        marked += reference is not None
        lines.append(
            f"{species.names[sr.species_entry.id]}   ! {_species_structure_comment(sr)} "
            f"ref={sr.species.public_ref}{reference_marker(reference)}"
        )
    lines.append("END")
    lines.append("")

    lines.append(f"REACTIONS {_EA_UNIT_HEADERS[canonical_energy_unit(options.energy_units)]} MOLES")

    # CHEMKIN requires that any two reactions sharing an equation each carry a
    # DUPLICATE keyword (otherwise a downstream interpreter rejects the file).
    # A ``multi_arrhenius`` record is written once per Arrhenius term, all
    # sharing one equation, so each of its own lines is marked too.
    rates, reactions_with_kinetics, planned = plan_rates(record_set, gaps, species)
    written = 0
    for rate in rates:
        blocks = _kinetics_lines(rate, species, options)
        assert len(blocks) == rate.terms
        tally.add(rate.selected.license, rate.kinetics.public_ref)
        if marker(rate.selected.license) or rate.selected.reference is not None:
            marked += rate.selected.reference is not None
            lines.append(
                f"! {rate.kinetics.public_ref}{marker(rate.selected.license)}{reference_marker(rate.selected.reference)}"
            )
        for block in blocks:
            lines.extend(block)
            if rate.duplicate:
                lines.append("    DUPLICATE")
        written += len(blocks)
    lines.append("END")
    return "\n".join([*comment_lines(tally), *reference_header(marked), *lines]) + "\n", written, reactions_with_kinetics, planned


# ---------------------------------------------------------------------------
# tran.dat
# ---------------------------------------------------------------------------


def _build_tran_dat(
    record_set: ExportRecordSet,
    species: SpeciesPlan,
    gaps: list[ExportGap],
    tally: LicenseTally,
) -> str:
    """The tran.dat text, or ``""`` when no species produced a line; ``tally`` takes the licence of every line."""
    written = plan_species_transport(record_set, species, gaps, requested=True, unit="tran.dat line")
    lines: list[str] = []
    marked = 0
    for sr in species.species:
        se_id = sr.species_entry.id
        planned = written.get(se_id)
        if planned is None:
            continue
        tr = planned.transport
        tally.add(planned.license, tr.public_ref)
        marked += planned.reference is not None
        dipole = tr.dipole_debye or 0.0
        polar = tr.polarizability_angstrom3 or 0.0
        zrot = tr.rotational_relaxation or 0.0
        lines.append(
            f"{species.names[se_id]:<16}{planned.geometry_index:>4d}"
            f"{tr.epsilon_over_k_k:>10.3f}{tr.sigma_angstrom:>10.3f}"
            f"{dipole:>10.3f}{polar:>10.3f}{zrot:>10.3f}"
            f"    ! {_species_structure_comment(sr)} ref={sr.species.public_ref}"
            f" linearity={planned.geometry_source}{marker(planned.license)}{reference_marker(planned.reference)}"
        )
    return "\n".join([*comment_lines(tally), *reference_header(marked), *lines]) + "\n" if lines else ""


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def serialize_chemkin(record_set: ExportRecordSet, *, options: ChemkinOptions | None = None) -> ChemkinExport:
    """Serialize an export record set to CHEMKIN files.

    Returns the three (or two, without transport) mechanism files plus the
    combined gap list: the record set's own selection gaps, then the gaps of
    the shared plan.

    :raises CodedValueError: ``export_energy_unit_unknown`` for an energy unit the export does not write;
        ``export_chemkin_naming_policy_unsupported`` for the ``public_ref`` naming policy;
        ``export_chemkin_species_name_too_long`` for a species name of more than 18 characters.
    """
    options = options or ChemkinOptions()
    canonical_energy_unit(options.energy_units)
    if options.naming_policy == "public_ref":
        raise CodedValueError(
            CODE_EXPORT_CHEMKIN_NAMING_POLICY,
            f"A CHEMKIN species name is limited to {NAME_COLUMNS} characters and a public ref is longer. Use "
            "another naming_policy, or the Cantera YAML export.",
            context={"limit": NAME_COLUMNS, "naming_policy": "public_ref"},
            message_prefix=False,
        )

    # Start from the record-set gaps (no qualifying thermo/kinetics), then
    # add serialization-specific gaps as files are built.
    gaps: list[ExportGap] = list(record_set.gaps)
    species = plan_species(
        record_set, gaps, naming_policy=options.naming_policy, thermo_reasons=_chemkin_thermo_reasons
    )
    _refuse_names_the_card_cannot_hold(species)

    total = LicenseTally()
    therm_tally, chem_tally, tran_tally = LicenseTally(), LicenseTally(), LicenseTally()
    therm_dat = _build_therm_dat(species, therm_tally)
    chem_inp, reaction_lines, reactions_with_kinetics, planned_reaction_lines = _build_chem_inp(
        record_set, species, options, gaps, chem_tally
    )
    total.extend(therm_tally)
    total.extend(chem_tally)
    files: dict[str, str] = {"therm.dat": therm_dat, "chem.inp": chem_inp}
    # A tran.dat that lacks a species of the mechanism is not a neutral file: a
    # reader takes it and then fails the species it finds no line for. The file
    # is written only with a line for every species.
    tran_text = _build_tran_dat(record_set, species, gaps, tran_tally) if options.include_transport else ""
    tran_lines = sum(1 for line in tran_text.splitlines() if not line.startswith("!"))
    if tran_text and tran_lines == len(species.species):
        files["tran.dat"] = tran_text
        total.extend(tran_tally)
        transport = {"written": True, "reason_code": None, "reason": None}
    elif tran_text:
        transport = {
            "written": False,
            "reason_code": "not_every_species_has_transport",
            "reason": (
                f"no tran.dat was written because a transport line could be written for {tran_lines} of "
                f"{len(species.species)} species, and a reader needs one for every species of the mechanism "
                "(see the transport gaps)"
            ),
        }
    else:
        transport = transport_not_written(record_set, requested=options.include_transport, what="tran.dat")

    return ChemkinExport(
        files=files,
        gaps=gaps,
        transport=transport,
        reaction_lines=reaction_lines,
        reactions_with_kinetics=reactions_with_kinetics,
        planned_reaction_lines=planned_reaction_lines,
        species=species.selected,
        species_entries=len(species.species),
        license_counts=total.counts,
        license_notices=total.notices,
        licenses=total.by_ref,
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
    "chemkin_thermo_incompatibilities",
    "refuse_export_without_reaction_line",
    "serialize_chemkin",
    "structure_comment",
    "thermo_chemkin_incompatibilities",
    "validate_chemkin_mechanism",
]
