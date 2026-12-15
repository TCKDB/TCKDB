"""The method group of a record's energy level of theory: one classification, read by the outlier check and by a
stored selection ordering.

A group is a plain label (:class:`tckdb_schemas.selection_ordering.MethodGroup`). The outlier check reads it for a
tolerance (:mod:`app.services.consistency.outlier_groups`); a stored ordering's ``method_group`` rule reads it to place
a record in a tier. Neither the label nor this module changes, hides or selects a record.

The group follows the record's own energy level: derived from the calculations it links that the reader can open, else
the level the record declares. A calculation the read profile withholds contributes nothing.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, aliased, joinedload
from tckdb_schemas.method_families import MethodFamily, classify_method, method_stem_key
from tckdb_schemas.selection_ordering import MethodGroup

from app.chemistry.basis_set_names import basis_identity_key
from app.db.models.calculation import Calculation, CalculationWavefunctionDiagnostic
from app.db.models.common import CalculationType, EnergyCorrectionApplicationRole, EnergyCorrectionSchemeKind
from app.db.models.composite_scheme import (
    CompositeScheme,
    CompositeSchemeTerm,
    CompositeSchemeTermInput,
    LevelOfTheoryComposite,
)
from app.db.models.energy_correction import AppliedEnergyCorrection
from app.db.models.level_of_theory import LevelOfTheory
from app.db.models.species import Species, SpeciesEntry
from app.db.models.thermo import Thermo
from app.services.calculation_levels import RoleCalcInfo, derive_levels, level_suppliers
from app.services.wavefunction_reliability_warnings import t1_above_closed_shell_threshold

CC_BENCHMARK = MethodGroup.cc_benchmark.value
MULTIREFERENCE = MethodGroup.multireference.value
CC_STANDARD = MethodGroup.cc_standard.value
COMPOSITE = MethodGroup.composite.value
COMPOSITE_UNVALIDATED = MethodGroup.composite_unvalidated.value
DFT_BAC = MethodGroup.dft_bac.value
DFT = MethodGroup.dft.value
CORRELATED_WAVEFUNCTION = MethodGroup.correlated_wavefunction.value
SEMIEMPIRICAL = MethodGroup.semiempirical.value
UNCLASSIFIED = MethodGroup.unclassified.value

#: Composite recipes at coupled-cluster quality (method identity keys): W1-W4 variants, HEAT, ANL0/ANL1.
_CC_RECIPE = re.compile(
    r"^(?:w[1-4](?:u|bd|ro|x|usc|sc|lite)?(?:[.-][a-z0-9]+)*|heat(?:[- ]?\d{3}[a-z0-9()*]*)?|anl[01](?:-f12)?)$"
)
#: Composite recipes with a validated correction scheme.
_VALIDATED_COMPOSITES = frozenset({"g3", "g3x", "g4", "cbs-apno"})

_CCSDT_FAMILY = re.compile(r"^(?:[ur]|ro)?(?:dlpno-|pno-l|l)?(?:ccsd\(t[*1]?\)|ccsdt(?:\(q\))?|ccsdtq)(?:-f12[abc]?)?$")
#: Hartree-Fock, a one-determinant method with no correlation: grouped with the semi-empirical and force-field methods.
_HARTREE_FOCK = frozenset({"hf", "rhf", "uhf", "rohf"})
#: Active-space reference methods with no dynamic correlation: grouped with Hartree-Fock.
_REFERENCE_ONLY_MC = frozenset({"casscf", "mcscf", "rasscf"})
#: Wavefunction methods of CCSD(T) quality: QCISD(T), BD(T) and full CI.
_CCSDT_QUALITY = re.compile(r"^(?:[ur]|ro)?(?:qcisd\(t\)|bd\(t\)|fci)$")
_CARDINAL = re.compile(r"v\(?([dtq56])(?:\+d)?\)?z")
_DEF2_CARDINAL = re.compile(r"def2-(sv|tz|qz)")
_DEF2_LETTER = {"sv": "d", "tz": "t", "qz": "q"}
_LARGE_CARDINALS = frozenset("tq56")


@dataclass(frozen=True)
class LevelFacts:
    """What the grouping reads of one level of theory.

    ``scheme_kind`` and ``scheme_inputs`` are set only for a level bound to a composite scheme: the scheme's kind and
    the method of each input level.
    """

    method: str
    basis: str | None = None
    pno_truncation: str | None = None
    scheme_kind: str | None = None
    scheme_inputs: tuple[str, ...] = ()


def _is_ccsdt(method: str) -> bool:
    return bool(_CCSDT_FAMILY.match(method_stem_key(method)))


def _large_basis(basis: str | None) -> bool:
    """A basis of cardinal T or higher: correlation-consistent ``VTZ`` and up, or def2-TZ and up."""
    key = basis_identity_key(basis) if basis else None
    if not key:
        return False
    match = _CARDINAL.search(key)
    if match is not None:
        return match.group(1) in _LARGE_CARDINALS
    match = _DEF2_CARDINAL.search(key)
    return match is not None and _DEF2_LETTER[match.group(1)] in _LARGE_CARDINALS


def _large_f12_basis(basis: str | None) -> bool:
    """An F12 basis of cardinal T or higher (cc-pVTZ-F12, cc-pVQZ-F12, ...)."""
    key = basis_identity_key(basis) if basis else None
    return bool(key) and "f12" in key and _large_basis(basis)


def classify_level(facts: LevelFacts | None, *, bond_correction: bool) -> str:
    """The group of an energy level; ``bond_correction`` is whether a bond correction is attributed to the record."""
    if facts is None:
        return UNCLASSIFIED
    if facts.scheme_kind is not None and facts.scheme_kind != "named_method":
        extrapolated = facts.scheme_kind == "extrapolation" and facts.scheme_inputs
        return CC_BENCHMARK if extrapolated and all(_is_ccsdt(m) for m in facts.scheme_inputs) else UNCLASSIFIED
    key = method_stem_key(facts.method)
    if _CC_RECIPE.match(key):
        return CC_BENCHMARK
    family = classify_method(facts.method).family
    if family is MethodFamily.composite:
        return COMPOSITE if key in _VALIDATED_COMPOSITES else COMPOSITE_UNVALIDATED
    if _CCSDT_QUALITY.match(key):
        return CC_STANDARD
    if _CCSDT_FAMILY.match(key):
        if "dlpno" in key:
            return CC_BENCHMARK if facts.pno_truncation == "tight" and _large_basis(facts.basis) else CC_STANDARD
        if "f12" in key and _large_f12_basis(facts.basis):
            return CC_BENCHMARK
        return CC_STANDARD
    if family is MethodFamily.dft:
        return DFT_BAC if bond_correction else DFT
    if key in _REFERENCE_ONLY_MC:
        return SEMIEMPIRICAL
    if family is MethodFamily.multireference:
        return MULTIREFERENCE
    if family in (MethodFamily.semiempirical, MethodFamily.force_field) or key in _HARTREE_FOCK:
        return SEMIEMPIRICAL
    if family is MethodFamily.wavefunction:
        return DFT_BAC if bond_correction else CORRELATED_WAVEFUNCTION
    return UNCLASSIFIED


# -- a thermo record's own energy level --------------------------------------------------------------------------

_BOND_KINDS = frozenset({EnergyCorrectionSchemeKind.bac_petersson, EnergyCorrectionSchemeKind.bac_melius})
_ATOM_KINDS = frozenset(
    {EnergyCorrectionSchemeKind.atom_energy, EnergyCorrectionSchemeKind.atom_hf, EnergyCorrectionSchemeKind.atom_thermal}
)


def _available_links(thermo: Thermo, unavailable: Collection[str]) -> list[Any]:
    return [
        link
        for link in thermo.source_calculations
        if link.calculation is not None and link.calculation.public_ref not in unavailable
    ]


def _role_calculations(links: Iterable[Any]) -> dict[str, dict[int, Calculation]]:
    by_role: dict[str, dict[int, Calculation]] = {}
    for link in links:
        by_role.setdefault(link.role.value, {})[link.calculation_id] = link.calculation
    return by_role


def _derived_energy(thermo: Thermo, unavailable: Collection[str] = ()) -> tuple[int | None, list[int]]:
    """The energy level of theory of the record's own available links and the calculations that supplied it."""
    by_role = _role_calculations(_available_links(thermo, unavailable))

    def calcs(role: str, *, composite: bool | None = None) -> list[tuple[int, RoleCalcInfo]]:
        found = sorted(by_role.get(role, {}).values(), key=lambda calc: calc.id)
        if composite is not None:
            found = [c for c in found if (c.type == CalculationType.composite) is composite]
        return [(c.id, RoleCalcInfo(lot_id=c.lot_id)) for c in found]

    lists = {
        "opts": calcs("opt"),
        "freqs": calcs("freq"),
        "sps": calcs("sp"),
        "composites": calcs("composite", composite=True),
        "importeds": calcs("imported"),
        "legacy_composites": calcs("composite", composite=False),
    }
    derived = derive_levels(
        opts=[info for _, info in lists["opts"]],
        freqs=[info for _, info in lists["freqs"]],
        sps=[info for _, info in lists["sps"]],
        composites=[info for _, info in lists["composites"]],
        importeds=[info for _, info in lists["importeds"]],
        legacy_composites=[info for _, info in lists["legacy_composites"]],
    )
    suppliers = level_suppliers(derived, **lists)
    return derived.energy_lot_id, suppliers["energy"][1]


def energy_lot_id(thermo: Thermo, unavailable: Collection[str] = ()) -> int | None:
    """The level of theory the record's energy is at, derived from its own role links the reader can open."""
    return _derived_energy(thermo, unavailable)[0]


def level_facts(session: Session, lot_ids: set[int]) -> dict[int, LevelFacts]:
    """The grouping's facts for each level of theory id, with the scheme a composite level is bound to."""
    if not lot_ids:
        return {}
    bound: dict[int, tuple[str, list[str]]] = {}
    inputs = aliased(LevelOfTheory)
    for lot_id, kind, method in session.execute(
        select(LevelOfTheoryComposite.level_of_theory_id, CompositeScheme.kind, inputs.method)
        .join(CompositeScheme, CompositeScheme.id == LevelOfTheoryComposite.scheme_id)
        .outerjoin(CompositeSchemeTerm, CompositeSchemeTerm.scheme_id == CompositeScheme.id)
        .outerjoin(CompositeSchemeTermInput, CompositeSchemeTermInput.term_id == CompositeSchemeTerm.id)
        .outerjoin(inputs, inputs.id == CompositeSchemeTermInput.level_of_theory_id)
        .where(LevelOfTheoryComposite.level_of_theory_id.in_(lot_ids))
    ):
        entry = bound.setdefault(lot_id, (kind.value, []))
        if method is not None:
            entry[1].append(method)
    facts: dict[int, LevelFacts] = {}
    for lot in session.scalars(select(LevelOfTheory).where(LevelOfTheory.id.in_(lot_ids))):
        kind, methods = bound.get(lot.id, (None, []))
        facts[lot.id] = LevelFacts(
            method=lot.method,
            basis=lot.basis,
            pno_truncation=lot.pno_truncation.value if lot.pno_truncation is not None else None,
            scheme_kind=kind,
            scheme_inputs=tuple(sorted(methods)),
        )
    return facts


def correction_role(correction: AppliedEnergyCorrection) -> str | None:
    """``bond`` or ``atom`` for an applied correction of that role, else ``None``."""
    kind = correction.scheme.kind
    if correction.application_role is EnergyCorrectionApplicationRole.bac_total or kind in _BOND_KINDS:
        return "bond"
    if correction.application_role is EnergyCorrectionApplicationRole.aec_total or kind in _ATOM_KINDS:
        return "atom"
    return None


def attributed_corrections(
    thermo: Thermo,
    lot_id: int | None,
    corrections: list[AppliedEnergyCorrection],
    unavailable: Collection[str] = (),
) -> list[dict[str, str]]:
    """The atom and bond corrections that rest on this record's own calculations or on its energy level.

    A correction is stored against the species entry, shared by every record of it, so one that names neither a
    calculation of this record nor this record's energy level is not attributed to it.
    """
    calc_ids = {link.calculation_id for link in _available_links(thermo, unavailable)}
    found: set[tuple[str, str, str]] = set()
    for correction in corrections:
        role = correction_role(correction)
        if role is None:
            continue
        by_calculation = correction.source_calculation_id in calc_ids
        by_level = lot_id is not None and correction.scheme.level_of_theory_id == lot_id
        if by_calculation or by_level:
            found.add((role, correction.scheme.kind.value, correction.scheme.public_ref))
    return [{"kind": kind, "role": role, "scheme": ref} for role, kind, ref in sorted(found)]


@dataclass(frozen=True)
class RecordMethodGroup:
    """The method group of one thermo record's energy level.

    ``high_t1`` is true only for a ``cc_benchmark`` or ``cc_standard`` record whose energy calculation carries a closed-shell T1 above the
    conventional threshold (see :func:`t1_above_closed_shell_threshold`).
    """

    group: str
    high_t1: bool = False


def thermo_method_groups(
    session: Session, thermos: Iterable[Thermo], *, unavailable: Collection[str] = ()
) -> dict[int, RecordMethodGroup]:
    """The method group of each thermo record's energy level, keyed by thermo id.

    The level is derived from the record's own links that are not in ``unavailable`` (calculation refs the reader
    cannot open); when the links give none, the level the record declares. A record whose level cannot be found is
    ``unclassified``.
    """
    thermos = list(thermos)
    if not thermos:
        return {}
    derived = {t.id: _derived_energy(t, unavailable) for t in thermos}
    lot_for = {t.id: derived[t.id][0] if derived[t.id][0] is not None else t.energy_level_of_theory_id for t in thermos}
    facts = level_facts(session, {lot for lot in lot_for.values() if lot is not None})
    entry_ids = {t.species_entry_id for t in thermos}
    corrections = list(
        session.scalars(
            select(AppliedEnergyCorrection)
            .where(
                AppliedEnergyCorrection.target_species_entry_id.in_(entry_ids),
                AppliedEnergyCorrection.scheme_id.is_not(None),
            )
            .options(joinedload(AppliedEnergyCorrection.scheme))
            .order_by(AppliedEnergyCorrection.id)
        )
    )
    by_entry: dict[int, list[AppliedEnergyCorrection]] = {}
    for correction in corrections:
        by_entry.setdefault(correction.target_species_entry_id, []).append(correction)
    multiplicity = dict(
        session.execute(
            select(SpeciesEntry.id, Species.multiplicity)
            .join(Species, Species.id == SpeciesEntry.species_id)
            .where(SpeciesEntry.id.in_(entry_ids))
        ).all()
    )
    supplier_ids = {cid for _, ids in derived.values() for cid in ids}
    t1 = _t1_by_calculation(session, supplier_ids)
    methods = _methods_by_calculation(session, supplier_ids)

    found: dict[int, RecordMethodGroup] = {}
    for thermo in thermos:
        lot_id = lot_for[thermo.id]
        attributed = attributed_corrections(thermo, lot_id, by_entry.get(thermo.species_entry_id, []), unavailable)
        group = classify_level(
            facts.get(lot_id) if lot_id is not None else None,
            bond_correction=any(c["role"] == "bond" for c in attributed),
        )
        high_t1 = group in (CC_BENCHMARK, CC_STANDARD) and any(
            t1_above_closed_shell_threshold(methods.get(cid), multiplicity.get(thermo.species_entry_id), t1.get(cid))
            for cid in derived[thermo.id][1]
        )
        found[thermo.id] = RecordMethodGroup(group, high_t1)
    return found


def _t1_by_calculation(session: Session, calculation_ids: set[int]) -> dict[int, float | None]:
    if not calculation_ids:
        return {}
    return {
        row.calculation_id: row.t1_diagnostic
        for row in session.scalars(
            select(CalculationWavefunctionDiagnostic).where(
                CalculationWavefunctionDiagnostic.calculation_id.in_(calculation_ids)
            )
        )
    }


def _methods_by_calculation(session: Session, calculation_ids: set[int]) -> dict[int, str | None]:
    if not calculation_ids:
        return {}
    return dict(
        session.execute(
            select(Calculation.id, LevelOfTheory.method)
            .outerjoin(LevelOfTheory, LevelOfTheory.id == Calculation.lot_id)
            .where(Calculation.id.in_(calculation_ids))
        ).all()
    )


__all__ = [
    "CC_BENCHMARK",
    "CC_STANDARD",
    "COMPOSITE",
    "COMPOSITE_UNVALIDATED",
    "CORRELATED_WAVEFUNCTION",
    "DFT",
    "DFT_BAC",
    "MULTIREFERENCE",
    "SEMIEMPIRICAL",
    "UNCLASSIFIED",
    "LevelFacts",
    "RecordMethodGroup",
    "attributed_corrections",
    "classify_level",
    "correction_role",
    "energy_lot_id",
    "level_facts",
    "thermo_method_groups",
]
