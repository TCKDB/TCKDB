"""What a mechanism export writes, decided once for every mechanism format.

A mechanism format (CHEMKIN, Cantera YAML) holds one thermo, one transport and one kinetics record per species or
reaction. :func:`app.services.scientific_read.export.resolve_single_records` reduces an
:class:`ExportRecordSet` to that without picking; this module then decides, record by record, what is written and
what is a gap: species names and compositions, which thermo block is written, the sides and arrow of each rate,
which reactions are duplicates of one another, the transport geometry, and the counts the manifest reports.

A format supplies only what it can hold (:class:`FormatRules`) and a writer for what this module planned.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import ValidationError
from tckdb_schemas.thermo import ThermoNASACreate

from app.api.error_contract import CodedValueError
from app.chemistry.arrhenius import ArrheniusRangeError, a_at_unit_t0
from app.chemistry.stereo import unrepresented_stereo_kinds
from app.db.models.common import ArrheniusAUnits, KineticsModelKind, MoleculeKind
from app.services.reaction_orientation import Sides, effective_sides
from app.services.scientific_read.export import (
    ExportGap,
    ExportRecordSet,
    ReactionExportRecord,
    SelectedKinetics,
    SpeciesExportRecord,
)

_AVOGADRO = 6.02214076e23
#: 1 kJ/mol in cal/mol (thermochemical calorie, 4.184 J).
_KJ_PER_MOL_TO_CAL_PER_MOL = 1000.0 / 4.184
#: 1 kJ/mol in J/mol.
_KJ_PER_MOL_TO_J_PER_MOL = 1000.0
#: 1 kJ/mol in K (Ea/R), R = 8.314462618 J/mol/K.
_KJ_PER_MOL_TO_KELVIN = 1000.0 / 8.314462618

_FALLOFF_KINDS = {
    KineticsModelKind.lindemann,
    KineticsModelKind.troe,
    KineticsModelKind.sri,
}

CODE_EXPORT_NO_REACTION_DIRECTION = "export_no_reaction_direction"
CODE_EXPORT_NO_SPECIES_ENTRY = "export_no_species_entry"


@dataclass
class MechanismOptions:
    """POST-body options of a mechanism export."""

    #: Activation-energy unit: cal/mol | kcal/mol | j/mol | kj/mol | k.
    energy_units: str = "cal/mol"
    #: Write transport data.
    include_transport: bool = True
    #: Species naming policy: ``formula`` | ``public_ref``.
    naming_policy: str = "formula"


@dataclass
class MechanismExport:
    """The files of one mechanism export and what the manifest reports about them."""

    files: dict[str, str]
    gaps: list[ExportGap]
    #: Whether transport data was written, with a ``reason_code`` and plain-language ``reason`` when it was not.
    transport: dict[str, object] = field(default_factory=dict)
    #: Reaction lines written (a multi-term record writes one per term).
    reaction_lines: int = 0
    #: Reaction records that held a kinetics record to write.
    reactions_with_kinetics: int = 0
    #: What one written reaction is called in this format's refusal message.
    line_noun: str = "CHEMKIN line"
    #: Reaction lines of the shared plan, before the format's own drops; ``None`` when the format drops none.
    planned_reaction_lines: int | None = None
    #: Species the export selected, and how many have an entry in the file; ``None`` when every one has.
    species: int = 0
    species_entries: int | None = None

    @property
    def direction_gaps(self) -> int:
        return sum(1 for g in self.gaps if g.kind == "kinetics_direction")

    def counts(self) -> dict[str, object]:
        """What the manifest adds to its ``counts``: lines written and the gaps by kind."""
        return {
            "gaps": len(self.gaps),
            "gaps_by_kind": dict(sorted(Counter(g.kind for g in self.gaps).items())),
            "reaction_lines": self.reaction_lines,
        }


def refuse_export_without_reaction_line(export: MechanismExport) -> None:
    """Refuse a mechanism that would hold no reaction line while a kinetics record states no one-way direction.

    Decided on the shared plan, before a format's own drops, so every format refuses the same requests.

    :raises CodedValueError: ``export_no_reaction_direction`` (422).
    """
    planned = export.reaction_lines if export.planned_reaction_lines is None else export.planned_reaction_lines
    if planned or not export.direction_gaps:
        return
    raise CodedValueError(
        CODE_EXPORT_NO_REACTION_DIRECTION,
        f"This export would write no reaction line: {export.direction_gaps} of its "
        f"{export.reactions_with_kinetics} reaction(s) has a kinetics record that does not state forward or reverse. "
        f"A {export.line_noun} is a rate in one direction.",
        context={"reactions": export.reactions_with_kinetics, "without_direction": export.direction_gaps},
        message_prefix=False,
    )


def refuse_export_without_species(export: MechanismExport) -> None:
    """Refuse a file that would hold no species entry, which its format cannot load.

    :raises CodedValueError: ``export_no_species_entry`` (422).
    """
    if export.species_entries is None or export.species_entries:
        return
    raise CodedValueError(
        CODE_EXPORT_NO_SPECIES_ENTRY,
        f"This export would hold no species: none of its {export.species} species has a thermo record a Cantera "
        "species entry can be written from, and a Cantera file with no species does not load.",
        context={"species": export.species, "species_entries": export.species_entries},
        message_prefix=False,
    )


# ---------------------------------------------------------------------------
# Elemental composition + naming
# ---------------------------------------------------------------------------


def _composition(smiles: str, kind: MoleculeKind) -> Counter | None:
    """Element → atom count (H included) from a SMILES, or ``None``.

    Uses RDKit (already a hard dependency of the model layer). Returns
    ``None`` when the SMILES will not parse, so the caller records a gap,
    and for any kind but ``molecule``: a pseudo-species' ``smiles`` is a label, not a structure.
    """
    if kind != MoleculeKind.molecule:
        return None
    try:
        from rdkit import Chem
    except Exception:  # pragma: no cover - rdkit always present in this env
        return None
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return None
    mol = Chem.AddHs(mol)
    counts: Counter = Counter()
    for atom in mol.GetAtoms():
        counts[atom.GetSymbol().upper()] += 1
    return counts


def structure_comment(
    smiles: str,
    *,
    stereo_descriptor: str | None,
    stereo_resolution,
    stereo_smiles: str | None,
    multiplicity: int | None = None,
    isotope_key: str | None = None,
) -> str:
    """The ``SMILES=`` traceability text for one species entry, with its stereo.

    The species SMILES is the stereo-blind constitution, so an entry's stereo is printed beside it
    rather than left to be read as "not distinguished":

    * ``SMILES=`` is the entry's ``stereo_smiles`` when it has one (a fully resolved configuration
      that can be written as a SMILES), otherwise the constitution SMILES;
    * ``STEREO=`` is the descriptor, one token per stereo element (``E``, ``R,S``, ``E,?``), and is
      absent for an achiral species (descriptor ``NULL``);
    * ``STEREO_RESOLUTION=partial|unresolved`` marks an entry in which some element is still
      unknown, so a ``?`` is never read as a statement;
    * ``STEREO_NOT_REPRESENTED=axial_small_ring|allene_dependent|cumulene_tied_end`` marks an element
      no data can settle (a cyclic allene in a ring of five or fewer, a centre or double bond that depends on
      an allene's sense, or a cumulated chain with a tied pair of stereo-bearing arms at one end), whose
      isomers share the entry.

    ``isotope_key`` is the entry's atom-resolved isotope SMILES, set only for an isotopologue. It is
    printed as the ``SMILES=`` token in place of the isotope-blind species SMILES, so a re-import
    reads the isotopologue as itself and not as the plain species. (An isotopologue that also has a
    stereo descriptor keeps its ``STEREO=`` token; ``stereo_smiles`` has isotopes stripped, so it is
    not combined with the isotope SMILES.)

    ``MULT=`` follows the structure on every species (including ``MULT=1``): a SMILES alone does not
    say the spin state (CH2 singlet and triplet, atomic C, O share one), and the importer reads it
    back so a re-import keeps the two apart.

    The first token after ``SMILES=`` is the structure; a reader that takes only that token ignores
    the rest.
    """

    mult = f"  MULT={multiplicity}" if multiplicity is not None else ""
    if isotope_key:
        smiles = isotope_key
        stereo_smiles = isotope_key
    if stereo_descriptor is None:
        return f"SMILES={smiles}{mult}"
    text = f"SMILES={stereo_smiles or smiles}{mult}  STEREO={stereo_descriptor}"
    resolution = getattr(stereo_resolution, "value", stereo_resolution)
    if resolution and resolution != "resolved":
        text += f"  STEREO_RESOLUTION={resolution}"
    kinds = unrepresented_stereo_kinds(smiles)
    if kinds:
        text += f"  STEREO_NOT_REPRESENTED={'+'.join(kinds)}"
    return text


def _species_structure_comment(sr: SpeciesExportRecord) -> str:
    """A pseudo-species is written ``PSEUDO=<label>``, never ``SMILES=``, so a re-import does not read its label as a structure."""
    if sr.species.kind == MoleculeKind.pseudo:
        return f"PSEUDO={sr.species.smiles}  MULT={sr.species.multiplicity}"
    entry = sr.species_entry
    return structure_comment(
        sr.species.smiles,
        stereo_descriptor=entry.stereo_descriptor,
        stereo_resolution=entry.stereo_resolution,
        stereo_smiles=entry.stereo_smiles,
        multiplicity=sr.species.multiplicity,
        isotope_key=entry.isotope_key,
    )


def _sanitize_name(raw: str) -> str:
    """Make a CHEMKIN-safe token: no spaces or parentheses."""
    out = []
    for ch in raw:
        if ch.isalnum() or ch in "-_":
            out.append(ch)
        else:
            out.append("_")
    return "".join(out) or "SPECIES"


def _assign_names(
    species_records: list[SpeciesExportRecord],
    *,
    naming_policy: str,
    compositions: dict[int, Counter | None],
) -> dict[int, str]:
    """Assign a unique mechanism name per species entry id."""
    names: dict[int, str] = {}
    used: set[str] = set()
    for sr in species_records:
        se_id = sr.species_entry.id
        if naming_policy == "public_ref":
            base = _sanitize_name(sr.species.public_ref)
        else:
            comp = compositions.get(se_id)
            base = _formula(comp) if comp else _sanitize_name(sr.species.smiles)
        name = base
        suffix = 1
        while name in used:
            suffix += 1
            name = f"{base}-{suffix}"
        used.add(name)
        names[se_id] = name
    return names


_ELEMENT_ORDER = ["C", "H", "N", "O", "S", "P", "F", "CL", "BR", "I"]


def _formula(comp: Counter) -> str:
    parts: list[str] = []
    for el in _ELEMENT_ORDER:
        if comp.get(el):
            parts.append(f"{el.capitalize()}{comp[el]}")
    for el in sorted(comp):
        if el not in _ELEMENT_ORDER and comp[el]:
            parts.append(f"{el.capitalize()}{comp[el]}")
    return "".join(parts) or "X"


def _elements(compositions: dict[int, Counter | None]) -> list[str]:
    els: set[str] = set()
    for comp in compositions.values():
        if comp:
            els.update(comp.keys())
    ordered = [e for e in _ELEMENT_ORDER if e in els]
    ordered += sorted(e for e in els if e not in _ELEMENT_ORDER)
    return ordered


def species_compositions(record_set: ExportRecordSet) -> dict[int, Counter | None]:
    """``species entry id -> composition`` for every species of the set."""
    return {
        sr.species_entry.id: _composition(sr.species.smiles, sr.species.kind)
        for sr in record_set.species_records
    }


# ---------------------------------------------------------------------------
# Energy / A-factor unit conversion
# ---------------------------------------------------------------------------


def _convert_ea(ea_kj_mol: float | None, energy_units: str) -> float | None:
    if ea_kj_mol is None:
        return None
    unit = energy_units.lower()
    if unit in ("cal/mol", "cal/mole"):
        return ea_kj_mol * _KJ_PER_MOL_TO_CAL_PER_MOL
    if unit in ("kcal/mol", "kcal/mole"):
        return ea_kj_mol * _KJ_PER_MOL_TO_CAL_PER_MOL / 1000.0
    if unit in ("j/mol", "joules/mole"):
        return ea_kj_mol * _KJ_PER_MOL_TO_J_PER_MOL
    if unit in ("kj/mol", "kjoules/mole"):
        return ea_kj_mol
    if unit in ("k", "kelvins"):
        return ea_kj_mol * _KJ_PER_MOL_TO_KELVIN
    return ea_kj_mol * _KJ_PER_MOL_TO_CAL_PER_MOL


def _a_to_mol_cm_s(a: float | None, units: ArrheniusAUnits | None) -> float | None:
    """Convert an A-factor to the CHEMKIN ``MOLES`` / cm basis.

    The reaction order (and thus the volume power) is inferred from the
    unit token itself, so the conversion is exact for the common forms.
    Unknown/None units pass through unchanged (best effort).
    """
    if a is None:
        return None
    if units is None:
        return a
    if units is ArrheniusAUnits.per_s:
        return a
    if units is ArrheniusAUnits.cm3_mol_s:
        return a
    if units is ArrheniusAUnits.cm3_molecule_s:
        return a * _AVOGADRO
    if units is ArrheniusAUnits.m3_mol_s:
        return a * 1.0e6
    if units is ArrheniusAUnits.cm6_mol2_s:
        return a
    if units is ArrheniusAUnits.cm6_molecule2_s:
        return a * _AVOGADRO * _AVOGADRO
    if units is ArrheniusAUnits.m6_mol2_s:
        return a * 1.0e12
    return a


def scalar_a_mol_cm_s(k) -> float | None:
    """The record's own A as the factor of ``A * T**n`` (T0 = 1 K) in mol, cm, s; ``None`` when it has no A.

    A row stored at T0 != 1 K (``k = A (T/T0)**n ...``) is the identical rate ``A / T0**n`` at 1 K; for a falloff
    record this is the high-pressure limit, which is the part T0 applies to.

    :raises ArrheniusRangeError: a schema-valid T0 and n whose ``A / T0**n`` is out of range.
    """
    return _a_to_mol_cm_s(
        a_at_unit_t0(k.a, k.n, k.t0_k) if k.a is not None else None,
        k.a_units,
    )


def _flatten_cheb(coefficients) -> list[float]:
    if isinstance(coefficients, dict):
        coefficients = coefficients.get("coeffs", [])
    flat: list[float] = []
    if isinstance(coefficients, list):
        for row in coefficients:
            if isinstance(row, list):
                flat.extend(float(v) for v in row)
            else:
                flat.append(float(row))
    return flat


# ---------------------------------------------------------------------------
# Thermo
# ---------------------------------------------------------------------------


def thermo_state_incompatibilities(thermo, *, label: str) -> list[str]:
    """Reasons a stored thermo is not the gas, 1 atm reference state a mechanism file states."""
    reasons = []
    if thermo.phase is None:
        reasons.append("unknown phase")
    elif thermo.phase != "gas":
        reasons.append(f"{label} requires gas phase")
    if thermo.reference_pressure_bar is None:
        reasons.append("unknown reference pressure")
    elif thermo.reference_pressure_bar != 1.01325:
        reasons.append(
            f"{label} requires reference_pressure_bar=1.01325 (1 atm); no pressure conversion is performed"
        )
    return reasons


def nasa7_incompatibility(nasa) -> str | None:
    """Why a stored NASA-7 block cannot be written, or ``None``; ``nasa`` is not ``None``."""
    try:
        ThermoNASACreate.model_validate(nasa, from_attributes=True)
    except ValidationError:
        return "incomplete or invalid NASA-7 bounds/coefficients"
    return None


def thermo_chemkin_incompatibilities(thermo, nasa) -> list[str]:
    """Reasons a stored candidate cannot represent the gas/1 atm profile.

    This checks export applicability, not chemical accuracy. It also accepts
    historical ORM rows without making their ordinary read contract stricter.
    """
    reasons = thermo_state_incompatibilities(thermo, label="CHEMKIN")
    if nasa is None:
        reasons.append("selected thermo has no NASA-7 block (unsupported representation)")
    else:
        invalid = nasa7_incompatibility(nasa)
        if invalid:
            reasons.append(invalid)
    return reasons


def plan_thermo(
    species_records: list[SpeciesExportRecord],
    compositions: dict[int, Counter | None],
    gaps: list[ExportGap],
    *,
    thermo_reasons: Callable[[object], list[str]],
) -> dict[int, object]:
    """``species entry id -> the thermo record to write``; every species left out is a gap.

    ``thermo_reasons`` gives the reasons the format cannot hold a selected thermo (none when it can). The
    resolved record is final: another candidate is never substituted.
    """
    written: dict[int, object] = {}
    for sr in species_records:
        se_id = sr.species_entry.id
        ref = sr.species_entry.public_ref
        comp = compositions.get(se_id)
        if comp is None:
            gaps.append(
                ExportGap(
                    kind="composition",
                    ref=ref,
                    detail=(
                        f"cannot parse SMILES for elemental composition: {sr.species.smiles!r}"
                        if sr.species.kind == MoleculeKind.molecule
                        else "a pseudo-species has no atom-resolved composition"
                    ),
                )
            )
            continue
        selected = sr.thermos[0] if sr.thermos else None
        reasons = ["no thermo record"] if selected is None else thermo_reasons(selected)
        if reasons:
            gaps.append(ExportGap(kind="thermo_nasa", ref=ref, detail="; ".join(reasons)))
            continue
        written[se_id] = selected
    return written


# ---------------------------------------------------------------------------
# Reactions
# ---------------------------------------------------------------------------


def _rate_sides(rr: ReactionExportRecord, k) -> Sides | None:
    """The sides the record's rate runs between, as species-entry refs; ``None`` when it states no one-way direction."""
    return effective_sides(Sides(tuple(rr.reactant_refs), tuple(rr.product_refs)), k.direction)


def rate_is_reversible(rr: ReactionExportRecord, k) -> bool:
    """The arrow of a rate: the record's own statement. A record that states none is written reversible and
    reported as a ``kinetics_reversible`` gap."""
    return k.reversible is not False


@dataclass
class RatePlan:
    """One kinetics record that is written, as one reaction or one per term of a sum."""

    record: ReactionExportRecord
    selected: SelectedKinetics
    #: The sides the rate runs between, as species-entry refs.
    sides: Sides
    #: Reactions this record writes: one, or one per term of a ``multi_arrhenius`` sum.
    terms: int
    #: Every reaction this record writes carries the duplicate mark.
    duplicate: bool = False
    #: What the format wrote in place of a value the record does not state.
    assumptions: list[str] = field(default_factory=list)

    @property
    def kinetics(self):
        return self.selected.kinetics

    @property
    def reversible(self) -> bool:
        return rate_is_reversible(self.record, self.kinetics)


@dataclass
class RateReview:
    """What a format says about one rate it is asked to write."""

    #: Why the rate cannot be written; any reason leaves the reaction out, as one ``kinetics`` gap.
    reasons: list[str] = field(default_factory=list)
    #: Values written in place of ones no record states; each is a ``kinetics_units_assumed`` gap beside the
    #: written reaction.
    assumptions: list[str] = field(default_factory=list)


def _duplicate_key(rr: ReactionExportRecord) -> tuple:
    # Cantera 3.2's ``Kinetics::checkDuplicates`` groups reactions by their
    # participant set, ignoring side and direction. It rejects (a) two
    # reactions of one rate type that are the same reaction, with identical
    # sides, or with swapped sides when at least one is reversible, unless
    # both carry DUPLICATE, and (b) a DUPLICATE reaction with no other
    # DUPLICATE reaction in its group. So the key is the *unordered* pair of
    # sides, plus the coarse rate type: a reaction and its reverse share a
    # key whatever their reversibility, and every member of a colliding key
    # is marked, so a marker always has a marked partner. Different rate
    # types (an Arrhenius row beside a Chebyshev row) are not a repeat, so
    # they are left as the source wrote them.
    # ``validate_chemkin_mechanism`` loads the result through Cantera and is
    # the ground-truth backstop.
    k = rr.kinetics[0].kinetics
    kind = getattr(k.model_kind, "value", k.model_kind)
    if kind in ("chebyshev", "plog", "lindemann", "troe", "sri"):
        rate_type = kind
    elif k.is_third_body:
        rate_type = "three_body"
    else:
        rate_type = "arrhenius"  # plain, modified and multi-term Arrhenius
    return (
        "dup",
        frozenset((tuple(sorted(rr.reactant_refs)), tuple(sorted(rr.product_refs)))),
        rate_type,
    )


def plan_rates(
    record_set: ExportRecordSet,
    gaps: list[ExportGap],
    *,
    review: Callable[[RatePlan], RateReview] | None = None,
) -> tuple[list[RatePlan], int, int]:
    """The rates that are written, in order; the reaction records that held a kinetics record; and the reaction
    lines planned before the format's ``review``.

    A record with no direction is a ``kinetics_direction`` gap. A written record that does not state whether it is
    reversible is a ``kinetics_reversible`` gap. A record whose A cannot be restated at
    1 K, a sum with no term, and a record the format's ``review`` cannot hold are ``kinetics`` gaps. Every
    written rate whose reaction and coarse rate type repeat is marked a duplicate: a multi-term record counts
    one per term, so its own terms mark one another.
    """
    emitted = [rr for rr in record_set.reaction_records if rr.kinetics]
    rates: list[RatePlan] = []
    planned_lines = 0
    dup_counts: Counter = Counter()
    for rr in emitted:
        sk = rr.kinetics[0]
        k = sk.kinetics
        ref = rr.reaction_entry.public_ref
        sides = _rate_sides(rr, k)
        if sides is None:
            # The detail names no kinetics record: the gap's ref is the reaction entry, as for every kinetics gap.
            gaps.append(ExportGap(kind="kinetics_direction", ref=ref, detail="direction not recorded: no line written"))
            continue
        is_multi = k.model_kind is KineticsModelKind.multi_arrhenius
        if not is_multi and k.model_kind is not KineticsModelKind.chebyshev:
            try:
                scalar_a_mol_cm_s(k)
            except ArrheniusRangeError as exc:
                # A schema-valid T0 and n can still put A / T0**n out of range.
                gaps.append(ExportGap(kind="kinetics", ref=ref, detail=str(exc)))
                continue
        if is_multi and not k.arrhenius_entries:
            # Unreachable through the API (upload requires two terms) but not enforced by a database check.
            gaps.append(
                ExportGap(kind="kinetics", ref=ref, detail="multi_arrhenius kinetics has no Arrhenius terms")
            )
            continue
        rate = RatePlan(record=rr, selected=sk, sides=sides, terms=len(k.arrhenius_entries) if is_multi else 1)
        planned_lines += rate.terms
        if review is not None:
            verdict = review(rate)
            if verdict.reasons:
                gaps.append(ExportGap(kind="kinetics", ref=ref, detail="; ".join(verdict.reasons)))
                continue
            rate.assumptions = list(verdict.assumptions)
            gaps.extend(ExportGap(kind="kinetics_units_assumed", ref=ref, detail=text) for text in rate.assumptions)
        if k.reversible is None:
            gaps.append(
                ExportGap(kind="kinetics_reversible", ref=ref, detail="reversible not stated: written <=> (assumed)")
            )
        rates.append(rate)
        dup_counts[_duplicate_key(rr)] += rate.terms
    for rate in rates:
        rate.duplicate = dup_counts[_duplicate_key(rate.record)] > 1
    return rates, len(emitted), planned_lines


# ---------------------------------------------------------------------------
# Transport
# ---------------------------------------------------------------------------


def _geometry_index(
    sr: SpeciesExportRecord, comp: Counter
) -> tuple[int, str, str | None]:
    """The transport geometry index (0 atom, 1 linear, 2 nonlinear), where it came from, and a gap detail if any.

    The atom count is decisive where it can be: one atom is 0 and two atoms is
    1, whatever a record says. A stated linearity (or a conflict between stated
    linearities) that contradicts that is never silently ignored and never
    wins: the line is written from the atom count and the returned gap detail
    names the contradicting record(s).

    For three or more atoms the count cannot tell linear from bent (CO2, HCN and
    C2H2 are linear), so a stated linearity (the transport's own witness, see
    ``export._transport_linearity_witness``) decides it and is named in the
    returned source. A conflict, or no witness at all, is written as nonlinear
    (2), marked ``assumed`` in the source, with a gap detail saying why.
    """
    natoms = sum(comp.values())
    witness = sr.linearity
    conflict = sr.linearity_conflict
    if natoms in (1, 2):
        index = 0 if natoms == 1 else 1
        detail = None
        if witness is not None and (natoms == 1 or not witness.is_linear):
            detail = (
                f"atom count ({natoms}) decides the geometry index ({index}); "
                f"{witness.source_kind}:{witness.source_ref} states "
                f"{'linear' if witness.is_linear else 'nonlinear'} and was not used"
            )
        elif conflict is not None:
            detail = (
                f"atom count ({natoms}) decides the geometry index ({index}); the "
                f"{conflict.source_kind.replace('_', ' ')} records "
                f"({', '.join(conflict.refs)}) disagree and were not used"
            )
        source = "atom_count"
        if detail is not None:
            ref = witness.source_ref if witness is not None else ",".join(conflict.refs)
            source = f"atom_count (contradicted by {ref})"
        return index, source, detail
    if conflict is not None:
        # Stated linearity disagrees: not settled by any other source, so the
        # value is assumed, and the comment and gap name the disagreement.
        return (
            2,
            f"assumed nonlinear: {conflict.source_kind} disagree ({', '.join(conflict.refs)})",
            f"linearity assumed nonlinear: the linked "
            f"{conflict.source_kind.replace('_', ' ')} records disagree "
            f"({', '.join(conflict.refs)})",
        )
    if witness is not None:
        index = 1 if witness.is_linear else 2
        return index, f"{witness.source_kind}:{witness.source_ref}", None
    return (
        2,
        "assumed nonlinear from atom count",
        "linearity assumed nonlinear from atom count: neither a geometry of a "
        "calculation the transport cites nor a linked statmech record states it",
    )


@dataclass
class TransportPlan:
    """The transport record written for one species, with the geometry index and what decided it."""

    transport: object
    geometry_index: int
    geometry_source: str


def plan_transport(
    species_records: list[SpeciesExportRecord],
    compositions: dict[int, Counter | None],
    gaps: list[ExportGap],
    *,
    unit: str = "tran.dat line",
) -> dict[int, TransportPlan]:
    """``species entry id -> the transport written``; a species with a record that cannot be written is a gap.

    ``unit`` is what one species' transport is called in the gap text.
    """
    written: dict[int, TransportPlan] = {}
    for sr in species_records:
        se_id = sr.species_entry.id
        if not sr.transports:
            continue
        tr = sr.transports[0].transport
        if tr.sigma_angstrom is None or tr.epsilon_over_k_k is None:
            gaps.append(
                ExportGap(
                    kind="transport",
                    ref=sr.species_entry.public_ref,
                    detail="selected transport lacks the LJ sigma/epsilon pair",
                )
            )
            continue
        comp = compositions.get(se_id)
        if not comp:
            # No atom count to decide from and no way to write a truthful
            # index: drop the line rather than write 0 (a monatomic claim).
            gaps.append(
                ExportGap(
                    kind="transport",
                    ref=sr.species_entry.public_ref,
                    detail=(
                        f"unparseable SMILES: no {unit} written"
                        if sr.species.kind == MoleculeKind.molecule
                        else f"a pseudo-species has no atom-resolved composition: no {unit} written"
                    ),
                )
            )
            continue
        geom, geom_source, gap_detail = _geometry_index(sr, comp)
        if gap_detail is not None:
            gaps.append(
                ExportGap(kind="transport", ref=sr.species_entry.public_ref, detail=gap_detail)
            )
        written[se_id] = TransportPlan(transport=tr, geometry_index=geom, geometry_source=geom_source)
    return written


def transport_not_written(record_set: ExportRecordSet, *, requested: bool, what: str) -> dict[str, object]:
    """The manifest's statement of why no transport was written; ``what`` names the file or block."""
    if not requested:
        return {
            "written": False,
            "reason_code": "not_requested",
            "reason": "transport export was not requested",
        }
    if not any(sr.transports for sr in record_set.species_records):
        return {
            "written": False,
            "reason_code": "no_exported_species_has_transport",
            "reason": f"no {what} was written because no exported species had transport data",
        }
    return {
        "written": False,
        "reason_code": "no_transport_line_written",
        "reason": (
            f"no {what} was written because no transport line could be written "
            "(see the transport gaps)"
        ),
    }


__all__ = [
    "CODE_EXPORT_NO_REACTION_DIRECTION",
    "MechanismExport",
    "MechanismOptions",
    "RatePlan",
    "RateReview",
    "TransportPlan",
    "plan_rates",
    "plan_thermo",
    "plan_transport",
    "rate_is_reversible",
    "refuse_export_without_reaction_line",
    "scalar_a_mol_cm_s",
    "species_compositions",
    "structure_comment",
    "thermo_chemkin_incompatibilities",
    "thermo_state_incompatibilities",
    "transport_not_written",
]
