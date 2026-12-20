"""The energy levels of theory a browse row lists for the records of one entry, in a fixed number of statements.

A thermo, statmech or kinetics record stores no derived energy level: its read derives ``levels.energy`` from the
record's linked calculations and then withholds the level when every calculation that supplied it is withheld under
the read profile. The browse rows need the same answer for every record on a page without running a read per record,
so this module derives it in bulk from the same inputs through the same functions
(:func:`~app.services.calculation_levels.derive_levels` and
:func:`~app.services.calculation_levels.withhold_levels_from_calculations`).

Only the energy level is derived here. It reads nothing but each linked calculation's type and level, so the geometry
and frequency inputs the product reads also gather (output geometries, frequency results, composite recipes) are not
loaded. ``tests/services/scientific_read/test_browse_record_counts.py`` compares the result with the level each
product read serves, under both read profiles.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from typing import NamedTuple, TypeVar

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models.calculation import Calculation
from app.db.models.common import CalculationType, KineticsCalculationRole, SubmissionRecordType
from app.db.models.kinetics import KineticsSourceCalculation
from app.db.models.level_of_theory import LevelOfTheory
from app.db.models.thermo import Thermo
from app.schemas.reads.scientific_common import LevelOfTheorySummary
from app.services.calculation_levels import RoleCalcInfo, derive_levels, withhold_levels_from_calculations
from app.services.scientific_read.catalogue_names import catalogue_names
from app.services.scientific_read.common import (
    fetch_review_badges,
    ids_withheld_as_evidence,
    shown_in_list,
    visible_statuses,
)
from app.services.scientific_read.composite_binding import composite_scheme_summaries
from app.services.scientific_read.kinetics import (
    _rate_ts_entry_id,
    _resolve_ts_opt_via_dependency,
    _ts_calc_of_type,
    _ts_energy_calc,
    _ts_energy_calcs,
)
from app.services.scientific_read.thermo import (
    _calc_ids_by_role,
    _load_sources,
    _load_statmech_sources_grouped,
    _thermo_role_calc_id_lists,
)

#: The most levels a browse row lists; the rest are counted in ``energy_levels_more``.
ENERGY_LEVELS_SHOWN = 3

_Owner = TypeVar("_Owner")

#: ``{calculation id: (type, level of theory id)}``.
_CalcLots = Mapping[int, tuple[CalculationType, int | None]]


def _calculation_lots(session: Session, calculation_ids: Collection[int]) -> dict[int, tuple[CalculationType, int | None]]:
    if not calculation_ids:
        return {}
    rows = session.execute(
        select(Calculation.id, Calculation.type, Calculation.lot_id).where(Calculation.id.in_(calculation_ids))
    ).all()
    return {row[0]: (row[1], row[2]) for row in rows}


class _CitedCalculation(NamedTuple):
    """What the choice of a rate's transition-state calculations reads of a cited calculation."""

    type: CalculationType
    lot_id: int | None
    transition_state_entry_id: int | None


def _cited_calculation_facts(session: Session, calculation_ids: Collection[int]) -> dict[int, _CitedCalculation]:
    if not calculation_ids:
        return {}
    rows = session.execute(
        select(Calculation.id, Calculation.type, Calculation.lot_id, Calculation.transition_state_entry_id).where(
            Calculation.id.in_(calculation_ids)
        )
    ).all()
    return {row[0]: _CitedCalculation(row[1], row[2], row[3]) for row in rows}


def _withheld_calculations(session: Session, calculation_ids: Collection[int]) -> set[int]:
    return set(
        ids_withheld_as_evidence(session, record_type=SubmissionRecordType.calculation, record_ids=set(calculation_ids))
    )


def _energy_lot_from_roles(
    role_calc_ids: Mapping[str, list[int]], lots: _CalcLots, withheld: Collection[int]
) -> int | None:
    """The derived energy level of one record from its role links, ``None`` when it states none.

    ``role_calc_ids`` maps each role to its calculation ids, lowest first. A calculation of type ``composite`` linked
    under the ``composite`` role is a composite energy; any other type linked there keeps the legacy slot.
    """

    def linked(role: str, composite: bool | None = None) -> list[tuple[int, RoleCalcInfo]]:
        """The role's calculations; ``composite`` keeps only the typed composites (True) or only the others (False)."""
        return [
            (cid, RoleCalcInfo(lot_id=lots[cid][1]))
            for cid in role_calc_ids.get(role, [])
            if cid in lots and composite in (None, lots[cid][0] == CalculationType.composite)
        ]

    roles = {
        "opts": linked("opt"),
        "freqs": linked("freq"),
        "sps": linked("sp"),
        "composites": linked("composite", composite=True),
        "importeds": linked("imported"),
        "legacy_composites": linked("composite", composite=False),
    }
    return _derived_energy_lot(roles, withheld)


def _derived_energy_lot(roles: Mapping[str, list[tuple[int, RoleCalcInfo]]], withheld: Collection[int]) -> int | None:
    """R1's energy level for ``roles`` (each ``(calculation id, info)``, lowest id first), then the evidence rule."""
    derived = derive_levels(
        opts=[info for _, info in roles["opts"]],
        freqs=[info for _, info in roles.get("freqs", [])],
        sps=[info for _, info in roles["sps"]],
        composites=[info for _, info in roles["composites"]],
        importeds=[info for _, info in roles.get("importeds", [])],
        legacy_composites=[info for _, info in roles.get("legacy_composites", [])],
    )
    derived = withhold_levels_from_calculations(derived, withheld=withheld, **roles)
    return derived.energy_lot_id


def thermo_energy_lot_ids(session: Session, thermo_ids: Collection[int]) -> dict[int, int | None]:
    """Thermo id -> derived energy level id (``None`` when the record states none), as ``levels.energy`` of its read.

    A record's own source calculations win per role; the statmech it is linked to fills the roles it does not cover,
    unless the profile withholds that statmech.
    """
    if not thermo_ids:
        return {}
    ids = sorted(thermo_ids)
    sources = _load_sources(session, ids)
    statmech_of = dict(session.execute(select(Thermo.id, Thermo.statmech_id).where(Thermo.id.in_(ids))).all())
    linked = {sid for sid in statmech_of.values() if sid is not None}
    withheld_statmechs = ids_withheld_as_evidence(session, record_type=SubmissionRecordType.statmech, record_ids=linked)
    statmech_sources = _load_statmech_sources_grouped(session, linked)

    role_ids = {
        tid: _thermo_role_calc_id_lists(
            sources.get(tid, []),
            statmech_sources.get(statmech_of[tid], [])
            if statmech_of.get(tid) is not None and statmech_of[tid] not in withheld_statmechs
            else [],
        )
        for tid in ids
    }
    return _energy_lots(session, role_ids)


def statmech_energy_lot_ids(session: Session, statmech_ids: Collection[int]) -> dict[int, int | None]:
    """Statmech id -> derived energy level id (``None`` when the record states none), as ``levels.energy`` of its read."""
    if not statmech_ids:
        return {}
    grouped = _load_statmech_sources_grouped(session, set(statmech_ids))
    return _energy_lots(session, {sid: _calc_ids_by_role(rows) for sid, rows in grouped.items()})


def _energy_lots(session: Session, role_ids: Mapping[int, dict[str, list[int]]]) -> dict[int, int | None]:
    every = {cid for roles in role_ids.values() for ids in roles.values() for cid in ids}
    lots = _calculation_lots(session, every)
    withheld = _withheld_calculations(session, every)
    return {owner: _energy_lot_from_roles(roles, lots, withheld) for owner, roles in role_ids.items()}


def kinetics_energy_lot_ids(session: Session, kinetics_ids: Collection[int]) -> dict[int, int | None]:
    """Kinetics id -> derived energy level id (``None`` when the record states none), as ``levels.energy`` of its read.

    The energy is derived from every single point or composite cited under ``ts_energy``, so energies at different levels
    name no level; with none cited it is the level of the optimisation the cited frequency (else the cited single point)
    was computed at, reached through the dependency edge. A level whose supplying calculations are all withheld is
    dropped, never replaced by the other's.
    """
    if not kinetics_ids:
        return {}
    ids = sorted(kinetics_ids)
    rows = session.execute(
        select(KineticsSourceCalculation.kinetics_id, KineticsSourceCalculation.calculation_id, KineticsSourceCalculation.role)
        .where(KineticsSourceCalculation.kinetics_id.in_(ids))
        .order_by(
            KineticsSourceCalculation.kinetics_id,
            KineticsSourceCalculation.role,
            KineticsSourceCalculation.calculation_id.desc(),
        )
    ).all()
    cited = {cid for _, cid, _ in rows}
    facts = _cited_calculation_facts(session, cited)
    lots = {cid: (fact.type, fact.lot_id) for cid, fact in facts.items()}
    cited_by_kinetics: dict[int, list[tuple[KineticsCalculationRole, int]]] = {}
    for kinetics_id, calculation_id, role in rows:
        cited_by_kinetics.setdefault(kinetics_id, []).append((role, calculation_id))

    # The same choice the read makes: the single points under ``ts_energy`` (the newest one stands for the dependency
    # walk), and the optimisation and frequency of the rate's own transition state.
    pool_of: dict[int, list[int]] = {}
    energy_of: dict[int, int] = {}
    freq_of: dict[int, int] = {}
    opt_of: dict[int, int] = {}
    for kinetics_id, citations in cited_by_kinetics.items():
        subject = _rate_ts_entry_id(citations, facts)
        if (energy := _ts_energy_calc(citations, facts)) is not None:
            energy_of[kinetics_id] = energy
            pool_of[kinetics_id] = _ts_energy_calcs(citations, facts)
        if (freq := _ts_calc_of_type(
            citations, facts, CalculationType.freq, ts_entry_id=subject, own_role=KineticsCalculationRole.freq
        )) is not None:
            freq_of[kinetics_id] = freq
        if (opt := _ts_calc_of_type(citations, facts, CalculationType.opt, ts_entry_id=subject)) is not None:
            opt_of[kinetics_id] = opt

    via_dependency = _resolve_ts_opt_via_dependency(
        session, freq_calc_ids=set(freq_of.values()), sp_calc_ids=set(energy_of.values())
    )
    # A cited opt is rare; the one reached through a dependency edge is the usual one.
    for kinetics_id in ids:
        if kinetics_id in opt_of:
            continue
        resolved = via_dependency.get(freq_of.get(kinetics_id, -1)) or via_dependency.get(energy_of.get(kinetics_id, -1))
        if resolved is not None:
            opt_of[kinetics_id] = resolved
    lots.update(_calculation_lots(session, set(opt_of.values()) - lots.keys()))
    withheld = _withheld_calculations(session, cited | set(opt_of.values()))

    out: dict[int, int | None] = {}
    for kinetics_id in ids:
        opt = opt_of.get(kinetics_id)
        energy = [(cid, RoleCalcInfo(lot_id=lots[cid][1])) for cid in pool_of.get(kinetics_id, []) if cid in lots]
        roles = {
            "opts": [(opt, RoleCalcInfo(lot_id=lots[opt][1]))] if opt is not None and opt in lots else [],
            "sps": [e for e in energy if lots[e[0]][0] != CalculationType.composite],
            "composites": [e for e in energy if lots[e[0]][0] == CalculationType.composite],
        }
        out[kinetics_id] = _derived_energy_lot(roles, withheld)
    return out


def listed_record_ids(
    session: Session, record_type: SubmissionRecordType, ids_by_owner: Mapping[_Owner, list[int]]
) -> dict[_Owner, list[int]]:
    """``ids_by_owner`` without the records the owner's own default list leaves out by status.

    ``ids_by_owner`` must already be under the read profile's floor (``review_floor_predicate``), which removes a record
    with a withdrawn required source and a reference-tier record. The counts on a browse row stop there; the levels
    also follow the default status filter of the list the owner's page opens on, so a rejected or deprecated record
    names no level. One statement for all owners.
    """
    every = sorted({i for ids in ids_by_owner.values() for i in ids})
    if not every:
        return {owner: [] for owner in ids_by_owner}
    badges = fetch_review_badges(session, record_type=record_type, record_ids=every)
    visible = visible_statuses(min_review_status=None, include_rejected=False, include_deprecated=False)
    listed = {i for i in every if shown_in_list(badges[i], visible, record_type)}
    return {owner: [i for i in ids if i in listed] for owner, ids in ids_by_owner.items()}


def _printed_name(summary: LevelOfTheorySummary) -> str:
    """The name a reader sees for the level: the composite scheme's, else the catalogue's ``method/basis``."""
    if summary.composite_scheme is not None:
        return summary.composite_scheme.name
    method = summary.method_name or summary.method
    basis = summary.basis_name or summary.basis
    return f"{method}/{basis}" if basis else method


def capped_levels(
    session: Session,
    lot_ids_by_owner: Mapping[_Owner, Iterable[int | None]],
    *,
    cap: int = ENERGY_LEVELS_SHOWN,
) -> dict[_Owner, tuple[list[LevelOfTheorySummary], int]]:
    """Per owner: its distinct levels in name order, the first ``cap`` of them, and how many more there are.

    The order is alphabetical by the printed name (then by ref): it is not a ranking, and does not depend on how many
    records stand at a level or which was deposited last. Every level row of the page is loaded in one statement.
    """
    wanted = {lot for ids in lot_ids_by_owner.values() for lot in ids if lot is not None}
    summaries: dict[int, LevelOfTheorySummary] = {}
    if wanted:
        rows = session.scalars(select(LevelOfTheory).where(LevelOfTheory.id.in_(wanted))).all()
        schemes = composite_scheme_summaries(session, wanted)
        names = catalogue_names(session)
        for lot in rows:
            summaries[lot.id] = LevelOfTheorySummary(
                level_of_theory_id=lot.id,
                level_of_theory_ref=lot.public_ref,
                method=lot.method,
                basis=lot.basis,
                method_name=names.method_name(lot.method),
                basis_name=names.basis_name(lot.basis),
                dispersion=lot.dispersion,
                solvent=lot.solvent,
                spin_treatment=lot.spin_treatment,
                core_treatment=lot.core_treatment,
                relativistic_hamiltonian=lot.relativistic_hamiltonian,
                pno_truncation=lot.pno_truncation,
                ri_approximation=lot.ri_approximation,
                aux_basis=lot.aux_basis,
                cabs_basis=lot.cabs_basis,
                solvent_model=lot.solvent_model,
                composite_scheme=schemes.get(lot.id),
            )
    out: dict[_Owner, tuple[list[LevelOfTheorySummary], int]] = {}
    for owner, ids in lot_ids_by_owner.items():
        distinct = sorted(
            (summaries[lot] for lot in {i for i in ids if i is not None} if lot in summaries),
            key=lambda s: (_printed_name(s).casefold(), s.level_of_theory_ref),
        )
        out[owner] = (distinct[:cap], max(len(distinct) - cap, 0))
    return out
