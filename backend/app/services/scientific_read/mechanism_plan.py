"""What a mechanism export writes, decided once for every mechanism format.

A mechanism format (CHEMKIN, Cantera YAML) holds one thermo, one transport and one kinetics record per species or
reaction. :func:`app.services.scientific_read.export.resolve_single_records` reduces an
:class:`ExportRecordSet` to that without picking; this module then decides, record by record, what is written and
what is a gap: species names and compositions, which thermo block is written, the sides and arrow of each rate,
which reactions are duplicates of one another, the transport geometry, and the counts the manifest reports.

A format supplies the thermo blocks it can hold and a writer for what this module planned. Every other rule is
here, so the formats agree on which records are written, withheld and listed.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import ValidationError
from tckdb_schemas.thermo import ThermoNASACreate

from app.api.error_contract import CodedValueError
from app.chemistry.arrhenius import ArrheniusRangeError, a_at_unit_t0, arrhenius_k
from app.chemistry.stereo import unrepresented_stereo_kinds
from app.db.models.common import (
    ArrheniusAUnits,
    EnthalpyReferenceKind,
    KineticsModelKind,
    KineticsRepresentationRole,
    MoleculeKind,
    ThermoTargetKind,
)
from app.services.kinetics_plog_terms import plog_terms_of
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
CODE_EXPORT_ENERGY_UNIT_UNKNOWN = "export_energy_unit_unknown"
CODE_EXPORT_CHEMKIN_NAMING_POLICY = "export_chemkin_naming_policy_unsupported"
CODE_EXPORT_CHEMKIN_SPECIES_NAME_TOO_LONG = "export_chemkin_species_name_too_long"

#: Why a thermo record is left out of a mechanism file, as the ``reason_code`` of its ``thermo`` gap.
CODE_THERMO_SINGLE_CONFORMER_NOT_EXPORTED = "thermo_single_conformer_not_exported"
CODE_THERMO_TARGET_NOT_STATED = "thermo_target_not_stated"
CODE_THERMO_ENTHALPY_REFERENCE_NOT_STATED = "thermo_enthalpy_reference_not_stated"

#: The sentence a gap states for each reason code; it names no record, group or id.
THERMO_OMISSION_MESSAGES: dict[str, str] = {
    CODE_THERMO_SINGLE_CONFORMER_NOT_EXPORTED: (
        "The thermo record describes one conformer, and a mechanism file holds the thermo of the species' "
        "equilibrium ensemble."
    ),
    CODE_THERMO_TARGET_NOT_STATED: (
        "The thermo record does not state whether it describes the species' equilibrium ensemble or one "
        "conformer, and a mechanism file holds the thermo of the equilibrium ensemble."
    ),
    CODE_THERMO_ENTHALPY_REFERENCE_NOT_STATED: (
        "The thermo record does not state the reference of its enthalpy, and a mechanism file holds an enthalpy "
        "of formation from the elements."
    ),
}

#: Request energy-unit token -> the one name the conversion, the CHEMKIN header and the Cantera units block use.
ENERGY_UNITS = {
    "cal/mol": "cal/mol",
    "cal/mole": "cal/mol",
    "kcal/mol": "kcal/mol",
    "kcal/mole": "kcal/mol",
    "j/mol": "j/mol",
    "joules/mole": "j/mol",
    "kj/mol": "kj/mol",
    "kjoules/mole": "kj/mol",
    "k": "k",
    "kelvins": "k",
}


def canonical_energy_unit(token: str) -> str:
    """The energy unit a request names, case-insensitively.

    :raises CodedValueError: ``export_energy_unit_unknown`` (422) for any other token.
    """
    unit = ENERGY_UNITS.get(token.lower()) if isinstance(token, str) else None
    if unit is None:
        accepted = sorted(ENERGY_UNITS)
        raise CodedValueError(
            CODE_EXPORT_ENERGY_UNIT_UNKNOWN,
            "energy_units is not a unit this export writes. Accepted: " + ", ".join(accepted) + ".",
            context={"accepted": accepted},
            message_prefix=False,
        )
    return unit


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
    #: Species the export selected, and how many have an entry in the file.
    species: int = 0
    species_entries: int | None = None
    #: The licences of the thermo, transport and kinetics records the files hold, and the notices they cite.
    license_counts: dict[str, int] = field(default_factory=dict)
    license_notices: dict[str, str] = field(default_factory=dict)
    #: Public ref of each of those records -> the licence identifier it is shared under.
    licenses: dict[str, str] = field(default_factory=dict)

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


def refuse_export_without_species(
    export: MechanismExport,
    *,
    floor: str | None = None,
    below_floor: Callable[[], int] | None = None,
    not_exportable: Callable[[], int] | None = None,
    only_reference: Callable[[], int] | None = None,
) -> None:
    """Refuse a file that would hold no species entry, which its format cannot load.

    ``below_floor`` counts the selected species with no thermo in the set that have an equilibrium-ensemble,
    formation-referenced record below the review ``floor``; it is called only on a refusal. When it counts any, the
    refusal says so and names ``min_review_status``.
    ``not_exportable`` counts the species whose thermo records were all left out as not describing the equilibrium
    ensemble with a stated enthalpy reference, and that no lower floor would give a record; like ``below_floor`` it is
    called only on a refusal, and the refusal then says so.
    ``only_reference`` counts the species whose every qualifying thermo record is reference tier, whatever the floor,
    and so left out; like the others it is called only on a refusal, and the refusal then says so. A reference-tier
    record is included only when it is named, ``include_reference`` is set and the floor lets it in.

    :raises CodedValueError: ``export_no_species_entry`` (422).
    """
    if export.species_entries is None or export.species_entries:
        return
    hidden = below_floor() if floor is not None and below_floor is not None else 0
    left_out = not_exportable() if not_exportable is not None else 0
    only_reference = only_reference() if only_reference is not None else 0
    reference_sentence = (
        f" {only_reference} {'has' if only_reference == 1 else 'have'} only reference-tier thermo records, which an "
        "export leaves out unless they are named in thermo_refs and the request is sent with include_reference=true "
        "and a min_review_status that admits them."
        if only_reference
        else ""
    )
    if hidden:
        detail = (
            f"This export would hold no species: {hidden} of its {export.species} species "
            f"{'has' if hidden == 1 else 'have'} a thermo record, but none at or above the review floor "
            f"'{floor}'. Set min_review_status lower to include records below it."
        )
        context = {
            "species": export.species,
            "species_entries": export.species_entries,
            "min_review_status": floor,
            "species_with_thermo_below_floor": hidden,
        }
        if left_out:
            detail += (
                f" {left_out} more {'has' if left_out == 1 else 'have'} thermo records that do not "
                "state the equilibrium ensemble with an enthalpy reference of formation from the elements."
            )
            context["species_with_thermo_not_exportable"] = left_out
        if only_reference:
            detail += reference_sentence
            context["species_with_only_reference_thermo"] = only_reference
        raise CodedValueError(CODE_EXPORT_NO_SPECIES_ENTRY, detail, context=context, message_prefix=False)
    detail = (
        f"This export would hold no species: none of its {export.species} species has a thermo record a species "
        "entry can be written from, and a mechanism file with no species does not load."
    )
    context: dict = {"species": export.species, "species_entries": export.species_entries}
    if left_out:
        detail += (
            f" {left_out} of them {'has' if left_out == 1 else 'have'} thermo records that do not state "
            "the equilibrium ensemble with an enthalpy reference of formation from the elements; the gaps list "
            "each."
        )
        context["species_with_thermo_not_exportable"] = left_out
    if only_reference:
        detail += reference_sentence
        context["species_with_only_reference_thermo"] = only_reference
    raise CodedValueError(CODE_EXPORT_NO_SPECIES_ENTRY, detail, context=context, message_prefix=False)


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


#: Energy unit -> (factor, divisor) from kJ/mol.
_KJ_PER_MOL_TO = {
    "cal/mol": (_KJ_PER_MOL_TO_CAL_PER_MOL, 1.0),
    "kcal/mol": (_KJ_PER_MOL_TO_CAL_PER_MOL, 1000.0),
    "j/mol": (_KJ_PER_MOL_TO_J_PER_MOL, 1.0),
    "kj/mol": (1.0, 1.0),
    "k": (_KJ_PER_MOL_TO_KELVIN, 1.0),
}


def _convert_ea(ea_kj_mol: float | None, energy_units: str) -> float | None:
    """An activation energy in the requested unit.

    :raises CodedValueError: ``export_energy_unit_unknown`` for a unit the export does not write.
    """
    if ea_kj_mol is None:
        return None
    factor, divisor = _KJ_PER_MOL_TO[canonical_energy_unit(energy_units)]
    return ea_kj_mol * factor / divisor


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


#: A units in which a stored rate is already a mol, cm, s number.
_MOL_CM_S = {ArrheniusAUnits.per_s, ArrheniusAUnits.cm3_mol_s, ArrheniusAUnits.cm6_mol2_s}


def chebyshev_rows_mol_cm_s(k) -> list[list[float]] | None:
    """The ``n_temperature`` x ``n_pressure`` coefficients of ``log10 k`` with k in mol, cm, s.

    The series is of ``log10 k``, and its first basis function is 1, so a rate in other units is the same series
    with ``log10`` of the unit factor added to the first coefficient. Coefficients with no stored unit are returned
    as stored. ``None`` when the stored coefficients are not that shape.
    """
    cb = k.chebyshev
    flat = _flatten_cheb(cb.coefficients)
    if not flat or len(flat) != cb.n_temperature * cb.n_pressure:
        return None
    rows = [flat[i * cb.n_pressure : (i + 1) * cb.n_pressure] for i in range(cb.n_temperature)]
    if k.a_units is not None and k.a_units not in _MOL_CM_S:
        rows[0][0] += math.log10(_a_to_mol_cm_s(1.0, k.a_units))
    return rows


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


def thermo_state_incompatibilities(thermo) -> list[str]:
    """Reasons a stored thermo is not the gas, 1 atm reference state a mechanism file states."""
    reasons = []
    if thermo.phase is None:
        reasons.append("unknown phase")
    elif thermo.phase != "gas":
        reasons.append("a mechanism file requires gas phase")
    if thermo.reference_pressure_bar is None:
        reasons.append("unknown reference pressure")
    elif thermo.reference_pressure_bar != 1.01325:
        reasons.append(
            "a mechanism file requires reference_pressure_bar=1.01325 (1 atm); no pressure conversion is performed"
        )
    return reasons


def thermo_mechanism_omission_codes(thermo) -> list[str]:
    """Why a thermo record is not the equilibrium-ensemble thermo of a mechanism file, as codes in a fixed order.

    The target comes first: a record that is one conformer, or states no target, then a record that states no
    enthalpy reference. Empty when the record states the equilibrium ensemble and the formation reference.
    """
    codes = []
    target = thermo.thermodynamic_target_kind
    if target is None:
        codes.append(CODE_THERMO_TARGET_NOT_STATED)
    elif target is not ThermoTargetKind.equilibrium_ensemble:
        codes.append(CODE_THERMO_SINGLE_CONFORMER_NOT_EXPORTED)
    if thermo.enthalpy_reference_kind is not EnthalpyReferenceKind.formation_298k:
        codes.append(CODE_THERMO_ENTHALPY_REFERENCE_NOT_STATED)
    return codes


@dataclass(frozen=True)
class LeftOutThermo:
    """What :func:`leave_out_thermo_outside_mechanism` removed."""

    thermo_refs: frozenset[str] = frozenset()
    #: Species entries that had a thermo record and now have none.
    emptied_species_entry_ids: frozenset[int] = frozenset()


def leave_out_thermo_outside_mechanism(record_set: ExportRecordSet) -> LeftOutThermo:
    """Drop every thermo record a mechanism file cannot hold from the set, and list each as a ``thermo`` gap.

    Runs before the one-record-per-species choice, so that choice is among the records the file can hold; a record
    the request names is left out like any other. A species left with none is then planned as a species with no
    thermo record.
    """
    refs: set[str] = set()
    emptied: set[int] = set()
    for sr in record_set.species_records:
        kept = []
        for selected in sr.thermos:
            codes = thermo_mechanism_omission_codes(selected.thermo)
            if not codes:
                kept.append(selected)
                continue
            refs.add(selected.thermo.public_ref)
            record_set.gaps.append(
                ExportGap(
                    kind="thermo",
                    ref=sr.species_entry.public_ref,
                    thermo_ref=selected.thermo.public_ref,
                    reason_code=codes[0],
                    detail="; ".join(THERMO_OMISSION_MESSAGES[code] for code in codes),
                )
            )
        if sr.thermos and not kept:
            emptied.add(sr.species_entry.id)
        sr.thermos = kept
    return LeftOutThermo(frozenset(refs), frozenset(emptied))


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
    reasons = thermo_state_incompatibilities(thermo)
    if nasa is None:
        reasons.append("selected thermo has no NASA-7 block (unsupported representation)")
    else:
        invalid = nasa7_incompatibility(nasa)
        if invalid:
            reasons.append(invalid)
    return reasons


def _no_composition_reason(sr: SpeciesExportRecord) -> str:
    """Why a species has no composition a mechanism file can state."""
    if sr.species.kind == MoleculeKind.molecule:
        return f"cannot parse SMILES for elemental composition: {sr.species.smiles!r}"
    if sr.species.kind == MoleculeKind.electron:
        return "a free electron is not written by this export"
    return "a pseudo-species has no atom-resolved composition"


def plan_thermo(
    species_records: list[SpeciesExportRecord],
    compositions: dict[int, Counter | None],
    gaps: list[ExportGap],
    *,
    thermo_reasons: Callable[[SpeciesExportRecord, object, Counter], list[str]],
) -> dict[int, object]:
    """``species entry id -> the thermo record to write``; every species left out is a gap.

    ``thermo_reasons(species record, selected thermo, composition)`` gives the reasons the format cannot hold a
    selected thermo (none when it can). The resolved record is final: another candidate is never substituted.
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
                    detail=_no_composition_reason(sr),
                )
            )
            continue
        selected = sr.thermos[0] if sr.thermos else None
        reasons = ["no thermo record"] if selected is None else thermo_reasons(sr, selected, comp)
        if reasons:
            gaps.append(ExportGap(kind="thermo_nasa", ref=ref, detail="; ".join(reasons)))
            continue
        written[se_id] = selected
    return written


def element_counts(sr: SpeciesExportRecord, comp: Counter, *, ordered: bool = True) -> dict[str, int]:
    """Element symbol (upper case) -> count, with the charge as electrons (``E``) last.

    ``ordered`` puts the elements in the order of the file's element list; otherwise they keep the order of the
    structure's atoms.
    """
    out = {symbol: comp[symbol] for symbol in (_elements({0: comp}) if ordered else comp)}
    charge = getattr(sr.species, "charge", 0) or 0
    if charge:
        out["E"] = -charge
    return out


@dataclass
class SpeciesPlan:
    """The species that have an entry in the file, and the names every reaction and collider is written with."""

    #: Species with an entry, in the order of the record set.
    species: list[SpeciesExportRecord]
    #: ``species entry id -> the thermo record written``.
    thermo: dict[int, object]
    #: ``species entry id -> mechanism name``, for the species with an entry.
    names: dict[int, str]
    #: ``species entry ref -> mechanism name``, for the species with an entry.
    names_by_ref: dict[str, str]
    #: ``species id -> the names of its entries in the file``: what a third-body collider is written as.
    colliders: dict[int, list[str]]
    compositions: dict[int, Counter | None]
    #: Species the record set holds.
    selected: int = 0

    def element_counts(self, sr: SpeciesExportRecord) -> dict[str, int]:
        return element_counts(sr, self.compositions[sr.species_entry.id])

    def elements(self) -> list[str]:
        """The elements of the species in the file, ``E`` last when one is charged."""
        symbols = _elements({sr.species_entry.id: self.compositions[sr.species_entry.id] for sr in self.species})
        if any(getattr(sr.species, "charge", 0) for sr in self.species):
            symbols.append("E")
        return symbols


def plan_species(
    record_set: ExportRecordSet,
    gaps: list[ExportGap],
    *,
    naming_policy: str,
    thermo_reasons: Callable[[SpeciesExportRecord, object, Counter], list[str]],
) -> SpeciesPlan:
    """The species written to a mechanism file.

    A species entry is its thermo: a species with no thermo the format can state has no entry, which is a gap,
    and neither a reaction nor a collider can name it. ``thermo_reasons(species record, selected thermo,
    composition)`` gives the reasons the format cannot hold a selected thermo. Names are assigned over every
    selected species, so leaving one out renames no other.
    """
    compositions = species_compositions(record_set)
    all_names = _assign_names(record_set.species_records, naming_policy=naming_policy, compositions=compositions)
    thermo = plan_thermo(record_set.species_records, compositions, gaps, thermo_reasons=thermo_reasons)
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
    colliders: dict[int, list[str]] = {}
    for sr in species:
        colliders.setdefault(sr.species.id, []).append(all_names[sr.species_entry.id])
    return SpeciesPlan(
        species=species,
        thermo=thermo,
        names={sr.species_entry.id: all_names[sr.species_entry.id] for sr in species},
        names_by_ref={sr.species_entry.public_ref: all_names[sr.species_entry.id] for sr in species},
        colliders=colliders,
        compositions=compositions,
        selected=len(record_set.species_records),
    )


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
    #: Reactions this record writes: one, or one per term of a ``multi_arrhenius`` or ``multi_plog`` sum.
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


UNITS_ASSUMED = "A units not recorded: written as the mol, cm, s value"
CHEBYSHEV_UNITS_ASSUMED = "Chebyshev coefficient units not recorded: written as mol, cm, s values"

#: The temperatures (K) at which Cantera requires a PLOG rate to be positive at every stated pressure.
_PLOG_CHECK_TEMPERATURES = (200.0, 500.0, 1000.0, 2000.0, 5000.0, 10000.0)


def is_simple_third_body(k) -> bool:
    """A generic ``+ M`` collider on a rate that is not falloff, PLOG or Chebyshev."""
    return bool(k.is_third_body) and k.model_kind not in _FALLOFF_KINDS and k.model_kind not in _PLOG_CHEBYSHEV_KINDS


_PLOG_KINDS = (KineticsModelKind.plog, KineticsModelKind.multi_plog)
_PLOG_CHEBYSHEV_KINDS = (*_PLOG_KINDS, KineticsModelKind.chebyshev)


def _plog_not_positive(k, entries) -> tuple[float, float] | None:
    """The first stated pressure and checked temperature at which the summed PLOG rate of one table is not positive."""
    by_pressure: dict[float, list] = {}
    for entry in entries:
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


def review_rate(rate: RatePlan, species: SpeciesPlan) -> RateReview:
    """What a mechanism file cannot hold of one rate, and what is written in place of an unstated value.

    One rule for every format: a rate is left out when a participant or collider has no species entry, when its
    form has no reaction type (efficiencies with no third body, a third-body PLOG or Chebyshev rate), when a
    block it needs is incomplete, when a parameter is missing or not finite, when its low-pressure A has no
    unit of its own, when it is an additive component (one term of a summed rate, not the reaction's rate), and
    when a mechanism reader refuses it (a falloff rate of two signs, a PLOG rate that is not positive at a stated
    pressure).
    """
    k = rate.kinetics
    kind = k.model_kind
    verdict = RateReview()
    reasons = verdict.reasons
    numbers: list[float | None] = []
    unit_less = False
    assumed: list[str] = []

    if k.representation_role is KineticsRepresentationRole.additive_component:
        reasons.append("an additive component is one term of a summed rate, not the reaction's rate")
    if not rate.sides.consumes or not rate.sides.produces:
        reasons.append("a side of the reaction has no participant")
    if any(ref not in species.names_by_ref for ref in (*rate.sides.consumes, *rate.sides.produces)):
        reasons.append("a participant has no species entry in the file (see its composition or thermo gap)")

    efficiencies = list(k.third_body_efficiencies or [])
    takes_efficiencies = kind in _FALLOFF_KINDS or is_simple_third_body(k)
    if efficiencies and not takes_efficiencies:
        reasons.append("collider efficiencies on a rate with no third body cannot be written to a mechanism file")
    if k.is_third_body and kind in _PLOG_CHEBYSHEV_KINDS:
        reasons.append("a third-body PLOG or Chebyshev rate cannot be written to a mechanism file")
    if any(not species.colliders.get(tb.collider_species_id) for tb in efficiencies):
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
            rows = chebyshev_rows_mol_cm_s(k)
            if rows is None:
                reasons.append("Chebyshev coefficients are not an n_temperature x n_pressure matrix")
            else:
                numbers.extend(v for row in rows for v in row)
            numbers.extend(v for v in (cb.tmin_k, cb.tmax_k, cb.pmin_bar, cb.pmax_bar) if v is not None)
        if k.a_units is None:
            assumed.append(CHEBYSHEV_UNITS_ASSUMED)
    elif kind in _PLOG_KINDS:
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
                    "the high- and low-pressure A have opposite signs: a falloff rate is of one sign"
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
        failed = _plog_not_positive(k, k.plog_entries)
        if failed is not None:
            reasons.append(
                f"the PLOG rate at {failed[0]!r} bar is not positive at {failed[1]!r} K: a mechanism reader "
                "refuses the reaction"
            )
    elif kind is KineticsModelKind.multi_plog:
        for term_index, entries in plog_terms_of(k.plog_entries or []):
            failed = _plog_not_positive(k, entries)
            if failed is not None:
                reasons.append(
                    f"the PLOG rate of term {term_index} at {failed[0]!r} bar is not positive at {failed[1]!r} K: "
                    "a mechanism reader refuses the reaction"
                )
    if unit_less:
        assumed.insert(0, UNITS_ASSUMED)
    if not reasons:
        verdict.assumptions.extend(assumed)
    return verdict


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
    if kind == "multi_plog":
        rate_type = "plog"  # each term is a PLOG reaction, so it repeats a plain PLOG record of the same sides
    elif kind in ("chebyshev", "plog", "lindemann", "troe", "sri"):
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
    species: SpeciesPlan,
) -> tuple[list[RatePlan], int, int]:
    """The rates that are written, in order; the reaction records that held a kinetics record; and the reaction
    lines there would be if every record with a direction were written.

    A record with no direction is a ``kinetics_direction`` gap. A written record that does not state whether it is
    reversible is a ``kinetics_reversible`` gap. A record whose A cannot be restated at 1 K, a sum with no term,
    and a record :func:`review_rate` withholds are ``kinetics`` gaps; a value written with no stored unit is a
    ``kinetics_units_assumed`` gap. Every written rate whose reaction and coarse rate type repeat is marked a
    duplicate: a multi-term record counts one per term, so its own terms mark one another.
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
        is_multi_plog = k.model_kind is KineticsModelKind.multi_plog
        if not is_multi and not is_multi_plog and k.model_kind is not KineticsModelKind.chebyshev:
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
        if is_multi_plog and not k.plog_entries:
            gaps.append(ExportGap(kind="kinetics", ref=ref, detail="multi_plog kinetics has no PLOG terms"))
            continue
        if is_multi:
            terms = len(k.arrhenius_entries)
        elif is_multi_plog:
            terms = len(plog_terms_of(k.plog_entries))
        else:
            terms = 1
        rate = RatePlan(record=rr, selected=sk, sides=sides, terms=terms)
        planned_lines += rate.terms
        verdict = review_rate(rate, species)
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
    #: The licence of the selected transport record, as exported.
    license: object = None
    #: What a reference-tier record the caller named states about itself; ``None`` for a scientific one.
    reference: object = None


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
                        else f"{_no_composition_reason(sr)}: no {unit} written"
                    ),
                )
            )
            continue
        geom, geom_source, gap_detail = _geometry_index(sr, comp)
        if gap_detail is not None:
            gaps.append(
                ExportGap(kind="transport", ref=sr.species_entry.public_ref, detail=gap_detail)
            )
        written[se_id] = TransportPlan(
            transport=tr,
            geometry_index=geom,
            geometry_source=geom_source,
            license=sr.transports[0].license,
            reference=sr.transports[0].reference,
        )
    return written


NO_TRANSPORT_RECORD = "no transport record, and other species of the file have one"


def plan_species_transport(
    record_set: ExportRecordSet,
    species: SpeciesPlan,
    gaps: list[ExportGap],
    *,
    requested: bool,
    unit: str,
) -> dict[int, TransportPlan]:
    """The transport written for the species in the file.

    A record whose species has no entry is a gap. When transport is written for some species of the file, every
    species of the file with no transport record is a gap too.
    """
    if not requested:
        return {}
    written = plan_transport(species.species, species.compositions, gaps, unit=unit)
    if written:
        gaps.extend(
            ExportGap(kind="transport", ref=sr.species_entry.public_ref, detail=NO_TRANSPORT_RECORD)
            for sr in species.species
            if not sr.transports
        )
    gaps.extend(
        ExportGap(
            kind="transport",
            ref=sr.species_entry.public_ref,
            detail="no species entry to carry the transport record (see its composition or thermo gap)",
        )
        for sr in record_set.species_records
        if sr.transports and sr.species_entry.id not in species.thermo
    )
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
    "CODE_EXPORT_CHEMKIN_NAMING_POLICY",
    "CODE_EXPORT_CHEMKIN_SPECIES_NAME_TOO_LONG",
    "CODE_EXPORT_ENERGY_UNIT_UNKNOWN",
    "CODE_EXPORT_NO_REACTION_DIRECTION",
    "CODE_EXPORT_NO_SPECIES_ENTRY",
    "CODE_THERMO_ENTHALPY_REFERENCE_NOT_STATED",
    "CODE_THERMO_SINGLE_CONFORMER_NOT_EXPORTED",
    "CODE_THERMO_TARGET_NOT_STATED",
    "ENERGY_UNITS",
    "THERMO_OMISSION_MESSAGES",
    "LeftOutThermo",
    "MechanismExport",
    "MechanismOptions",
    "RatePlan",
    "RateReview",
    "SpeciesPlan",
    "TransportPlan",
    "canonical_energy_unit",
    "chebyshev_rows_mol_cm_s",
    "is_simple_third_body",
    "leave_out_thermo_outside_mechanism",
    "plan_rates",
    "plan_species",
    "plan_species_transport",
    "plan_thermo",
    "plan_transport",
    "rate_is_reversible",
    "refuse_export_without_reaction_line",
    "refuse_export_without_species",
    "review_rate",
    "scalar_a_mol_cm_s",
    "species_compositions",
    "structure_comment",
    "thermo_chemkin_incompatibilities",
    "thermo_mechanism_omission_codes",
    "thermo_state_incompatibilities",
    "transport_not_written",
]
