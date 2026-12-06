"""A computed formation enthalpy against the other calculation-backed values of the same species entry.

The comparison value is the median of the other values (the value itself when there is one). The method groups of the
record and of every value it is compared with decide the tolerance (:mod:`.outlier_groups`); the tolerance only decides
whether the difference is reported as a finding. Every difference is stored, and the check never ranks, hides, selects or
changes a value. Only values with the same stated enthalpy reference and the same stated thermodynamic target are
compared.

What is stored is numbers, codes and public refs. The stored result is a summary finding, one finding per value compared
and one per value left out with its reason; :func:`assemble` joins them again.
"""

from __future__ import annotations

import json
import statistics
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import aliased, joinedload, object_session, selectinload

from app.db.models.common import (
    CalculationType,
    EnergyCorrectionApplicationRole,
    EnergyCorrectionSchemeKind,
    RecordReviewStatus,
    ScientificOriginKind,
    SubmissionRecordType,
)
from app.db.models.composite_scheme import (
    CompositeScheme,
    CompositeSchemeTerm,
    CompositeSchemeTermInput,
    LevelOfTheoryComposite,
)
from app.db.models.energy_correction import AppliedEnergyCorrection
from app.db.models.level_of_theory import LevelOfTheory
from app.db.models.record_review import RecordReview
from app.db.models.thermo import Thermo, ThermoSourceCalculation
from app.services.calculation_levels import RoleCalcInfo, derive_levels
from app.services.consistency import outlier_groups
from app.services.consistency.core import AdvisoryResult, encoded, finding, snapshot, thermo_inputs
from app.services.consistency.outlier_groups import LevelFacts
from app.services.trust.rubrics import THERMO_OUTLIER_COMPARISON

RUNNER = "thermo_outlier_comparison"

H298_DIFFERS = "h298_differs_from_other_calculations"
H298_WITHIN_TOLERANCE = "h298_within_tolerance_of_other_calculations"
NO_OTHER_VALUE = "no_other_calculation_backed_h298"
RECORD_NOT_CALCULATION_BACKED = "record_not_calculation_backed_not_judged"
RECORD_WITHOUT_H298 = "record_without_h298_not_judged"
REFERENCE_NOT_STATED = "enthalpy_reference_not_stated_not_judged"
TARGET_NOT_STATED = "thermodynamic_target_not_stated_not_judged"

SUMMARY, PEER, SKIPPED = "summary", "peer", "skipped"

#: Listed in the stored result; the median always uses every value compared.
MAX_LISTED_PEERS = 25
MAX_LISTED_SKIPPED = 15
MAX_LISTED_CORRECTIONS = 6
#: A finding cites at most 20 refs: the record, its species entry and these.
_MAX_CITED_PEERS = 18

_BOND_KINDS = frozenset({EnergyCorrectionSchemeKind.bac_petersson, EnergyCorrectionSchemeKind.bac_melius})
_ATOM_KINDS = frozenset(
    {EnergyCorrectionSchemeKind.atom_energy, EnergyCorrectionSchemeKind.atom_hf, EnergyCorrectionSchemeKind.atom_thermal}
)


@dataclass(frozen=True)
class _Value:
    """One thermo record as the comparison reads it."""

    thermo: Thermo
    ref: str
    h298: float | None
    group: str = outlier_groups.UNCLASSIFIED
    corrections: tuple[dict[str, str], ...] = ()
    level: dict[str, Any] | None = None


@dataclass
class _Context:
    facts: dict[int, LevelFacts] = field(default_factory=dict)
    corrections: list[AppliedEnergyCorrection] = field(default_factory=list)
    statuses: dict[int, RecordReviewStatus] = field(default_factory=dict)


def thermo_peers(record: Thermo) -> list[Thermo]:
    """The other thermo records of the record's species entry, with the relationships the comparison reads."""
    session = object_session(record)
    return list(
        session.scalars(
            select(Thermo)
            .where(Thermo.species_entry_id == record.species_entry_id, Thermo.id != record.id)
            .options(selectinload(Thermo.source_calculations).selectinload(ThermoSourceCalculation.calculation))
            .order_by(Thermo.id)
        )
    )


def _is_calculation_backed(thermo: Thermo) -> bool:
    return thermo.scientific_origin is ScientificOriginKind.computed and bool(thermo.source_calculations)


def _energy_lot_id(thermo: Thermo) -> int | None:
    """The level of theory the record's energy is at, derived from its own role links."""
    by_role: dict[str, dict[int, Any]] = {}
    for link in thermo.source_calculations:
        by_role.setdefault(link.role.value, {})[link.calculation_id] = link.calculation

    def calcs(role: str, *, composite: bool | None = None) -> list[RoleCalcInfo]:
        found = sorted(by_role.get(role, {}).values(), key=lambda calc: calc.id)
        if composite is not None:
            found = [c for c in found if (c.type == CalculationType.composite) is composite]
        return [RoleCalcInfo(lot_id=c.lot_id) for c in found]

    return derive_levels(
        opts=calcs("opt"),
        freqs=calcs("freq"),
        sps=calcs("sp"),
        composites=calcs("composite", composite=True),
        importeds=calcs("imported"),
        legacy_composites=calcs("composite", composite=False),
    ).energy_lot_id


def _level_facts(session, lot_ids: set[int]) -> dict[int, LevelFacts]:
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


def _correction_role(correction: AppliedEnergyCorrection) -> str | None:
    kind = correction.scheme.kind
    if correction.application_role is EnergyCorrectionApplicationRole.bac_total or kind in _BOND_KINDS:
        return "bond"
    if correction.application_role is EnergyCorrectionApplicationRole.aec_total or kind in _ATOM_KINDS:
        return "atom"
    return None


def _attributed(thermo: Thermo, lot_id: int | None, corrections: list[AppliedEnergyCorrection]) -> list[dict[str, str]]:
    """The atom and bond corrections that rest on this record's own calculations or on its energy level.

    A correction is stored against the species entry, shared by every record of it, so one that names neither a
    calculation of this record nor this record's energy level is not attributed to it.
    """
    calc_ids = {link.calculation_id for link in thermo.source_calculations}
    found: set[tuple[str, str, str]] = set()
    for correction in corrections:
        role = _correction_role(correction)
        if role is None:
            continue
        by_calculation = correction.source_calculation_id in calc_ids
        by_level = lot_id is not None and correction.scheme.level_of_theory_id == lot_id
        if by_calculation or by_level:
            found.add((role, correction.scheme.kind.value, correction.scheme.public_ref))
    return [{"kind": kind, "role": role, "scheme": ref} for role, kind, ref in sorted(found)]


def _value(thermo: Thermo, context: _Context) -> _Value:
    lot_id = _energy_lot_id(thermo)
    corrections = _attributed(thermo, lot_id, context.corrections)
    facts = context.facts.get(lot_id) if lot_id is not None else None
    group = outlier_groups.classify_level(facts, bond_correction=any(c["role"] == "bond" for c in corrections))
    level = None
    if facts is not None:
        level = {
            "method": facts.method, "basis": facts.basis, "pno_truncation": facts.pno_truncation,
            "scheme_kind": facts.scheme_kind, "scheme_inputs": list(facts.scheme_inputs),
        }
    return _Value(thermo, thermo.public_ref, thermo.h298_kj_mol, group, tuple(corrections), level)


def _target(thermo: Thermo) -> tuple[str | None, int | None]:
    kind = thermo.thermodynamic_target_kind
    return (kind.value if kind is not None else None, thermo.target_conformer_group_id)


def _own_reason(thermo: Thermo) -> str | None:
    if not _is_calculation_backed(thermo):
        return RECORD_NOT_CALCULATION_BACKED
    if thermo.h298_kj_mol is None:
        return RECORD_WITHOUT_H298
    if thermo.enthalpy_reference_kind is None:
        return REFERENCE_NOT_STATED
    if thermo.thermodynamic_target_kind is None:
        return TARGET_NOT_STATED
    return None


def _peer_reason(record: Thermo, peer: Thermo, context: _Context) -> str | None:
    if context.statuses.get(peer.id) is RecordReviewStatus.rejected:
        return "rejected"
    if not _is_calculation_backed(peer):
        return "not_calculation_backed"
    if peer.h298_kj_mol is None:
        return "h298_not_stored"
    if peer.enthalpy_reference_kind is None:
        return "enthalpy_reference_not_stated"
    if peer.enthalpy_reference_kind != record.enthalpy_reference_kind:
        return "enthalpy_reference_differs"
    if peer.thermodynamic_target_kind is None:
        return "thermodynamic_target_not_stated"
    if _target(peer) != _target(record):
        return "thermodynamic_target_differs"
    return None


def _context(session, record: Thermo, peers: list[Thermo]) -> _Context:
    everyone = [record, *peers]
    context = _Context()
    context.corrections = list(
        session.scalars(
            select(AppliedEnergyCorrection)
            .where(
                AppliedEnergyCorrection.target_species_entry_id == record.species_entry_id,
                AppliedEnergyCorrection.scheme_id.is_not(None),
            )
            .options(joinedload(AppliedEnergyCorrection.scheme))
            .order_by(AppliedEnergyCorrection.id)
        )
    )
    context.facts = _level_facts(session, {lot for t in everyone if (lot := _energy_lot_id(t)) is not None})
    if peers:
        context.statuses = {
            row.record_id: row.status
            for row in session.execute(
                select(RecordReview.record_id, RecordReview.status).where(
                    RecordReview.record_type == SubmissionRecordType.thermo,
                    RecordReview.record_id.in_([p.id for p in peers]),
                )
            )
        }
    return context


def _listed_corrections(value: _Value) -> list[dict[str, str]]:
    return list(value.corrections[:MAX_LISTED_CORRECTIONS])


def _result(record: Thermo, summary: dict, peers: list[_Value], skipped: list[tuple[str, str]], inputs: dict):
    refs = [record.public_ref, record.species_entry.public_ref, *(p.ref for p in peers[:_MAX_CITED_PEERS])]
    findings = [finding(record, {"part": SUMMARY, **summary}, refs)]
    for peer in peers[:MAX_LISTED_PEERS]:
        payload = {
            "part": PEER, "ref": peer.ref, "h298_kj_mol": peer.h298, "group": peer.group,
            "corrections": _listed_corrections(peer),
        }
        findings.append(finding(record, payload, [peer.ref]))
    for ref, reason in skipped[:MAX_LISTED_SKIPPED]:
        findings.append(finding(record, {"part": SKIPPED, "ref": ref, "reason": reason}, [ref]))
    return AdvisoryResult(record, RUNNER, THERMO_OUTLIER_COMPARISON, tuple(findings), encoded(inputs))


def compare_thermo_outlier(record: Thermo) -> AdvisoryResult:
    """Pure comparison of one thermo record's formation enthalpy with the other values of its species entry."""
    session = object_session(record)
    peers = thermo_peers(record)
    context = _context(session, record, peers)
    own = _value(record, context)
    base = {
        "unit": "kJ/mol",
        "record": {"ref": record.public_ref, "corrections": _listed_corrections(own)},
        "group": own.group,
    }
    inputs: dict[str, Any] = {
        "target": thermo_inputs(record),
        "thermodynamic_target": list(_target(record)),
        "species_entry": snapshot(record.species_entry, ("species",)),
        "level": own.level,
        "group": own.group,
        "corrections": list(own.corrections),
        "policy": "median-of-others;widest-group-tolerance;same-reference;same-target;" + encoded(
            outlier_groups.TOLERANCE_KJ_MOL
        ),
    }

    reason = _own_reason(record)
    if reason is not None:
        return _result(record, {**base, "reason": reason, "peer_count": 0, "skipped_count": 0}, [], [], inputs)

    compared: list[_Value] = []
    skipped: list[tuple[str, str]] = []
    for peer in peers:
        why = _peer_reason(record, peer, context)
        if why is None:
            compared.append(_value(peer, context))
        else:
            skipped.append((peer.public_ref, why))
    inputs["peers"] = [
        {
            "ref": p.ref, "h298": p.h298, "reference": p.thermo.enthalpy_reference_kind,
            "target": list(_target(p.thermo)), "group": p.group, "level": p.level, "corrections": list(p.corrections),
        }
        for p in compared
    ]
    inputs["skipped"] = [list(item) for item in skipped]
    counts = {"peer_count": len(compared), "skipped_count": len(skipped)}
    if not compared:
        return _result(record, {**base, **counts, "reason": NO_OTHER_VALUE}, [], skipped, inputs)

    values = [p.h298 for p in compared]
    reference = statistics.median(values)
    difference = record.h298_kj_mol - reference
    tolerance = outlier_groups.pair_tolerance([own.group, *(p.group for p in compared)])
    within = abs(difference) <= tolerance
    summary = {
        **base,
        **counts,
        "reason": H298_WITHIN_TOLERANCE if within else H298_DIFFERS,
        "h298_kj_mol": record.h298_kj_mol,
        "reference_kj_mol": reference,
        "reference_rule": "single_other_value" if len(values) == 1 else "median",
        "difference_kj_mol": difference,
        "abs_difference_kj_mol": abs(difference),
        "tolerance_kj_mol": tolerance,
        "within_tolerance": within,
    }
    return _result(record, summary, compared, skipped, inputs)


def assemble(messages: Iterable[str | dict]) -> dict[str, Any]:
    """The stored findings of one run as one mapping: the summary, with ``peers`` and ``skipped`` listed beside it."""
    parts = [json.loads(m) if isinstance(m, str) else m for m in messages]
    summary = next((dict(p) for p in parts if p.get("part") == SUMMARY), {})
    summary.pop("part", None)
    summary["peers"] = [{k: v for k, v in p.items() if k != "part"} for p in parts if p.get("part") == PEER]
    summary["skipped"] = [{k: v for k, v in p.items() if k != "part"} for p in parts if p.get("part") == SKIPPED]
    return summary


__all__ = ["RUNNER", "assemble", "compare_thermo_outlier", "thermo_peers"]
