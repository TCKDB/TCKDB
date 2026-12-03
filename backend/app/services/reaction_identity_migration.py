"""Data step that makes a graph reaction the unordered pair of its two sides.

A reaction's key covers its two sides and nothing else: A -> B and B -> A are one reaction, and so are the reversible
and the irreversible row of one stoichiometry. Live rows that share the new key are merged. **Nothing is deleted.**

1. **Reversible.** A reaction-level ``reversible = false`` is copied to each of its kinetics records that states none;
   ``true`` is not copied. Rows under an accepted record change only through a declared repair
   (``accepted_science_repair``); a refusal the declaration does not cover stops the step.
2. **Key.** Every live reaction is given the key of its two sides (:func:`reaction_key`).
3. **Merge.** Of the live rows sharing a key the oldest survives. The others are kept, forward one hop through
   ``merged_into_chem_reaction_id`` and hand their reaction entries to the survivor; their public refs still resolve.
   A reaction entry keeps its participants, so the orientation its depositor wrote is unchanged.
4. **Family.** The survivor takes the one family its group states.
5. **Evidence basis.** Kinetics records under a merged group are derived again and stamped.

A row merged before this step is frozen and keeps the key it had.

Stops, with public refs, before any change: a kinetics record or determination of direction ``net``, a live reaction
with no key or no participant, a participant that is a merged-away species, a row that other rows already forward to and
that would itself be merged (a merge is one hop), and a group stating more than one family.

Writes use SQL, not the ORM, so the step is not coupled to the models of a later revision; the evidence-basis recheck
alone reads review rows through the models.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.db.models.common import SubmissionRecordType
from app.services.evidence_basis_recheck import recheck_records
from app.services.identity_merge import _GUARD_SQLSTATES, BlockedMerge, MergeReport, _Catalogue, _Repairs

_REASON = (
    "Whether a rate is reversible is stated on the kinetics record ({revision}). "
    "Copies a reaction-level false to {columns} of the records that state none; "
    "no measured or computed value changes."
)

#: How many public refs one stop names.
_LISTED = 50


def reaction_key(side_a: Mapping[int, int], side_b: Mapping[int, int]) -> str:
    """Frozen copy of ``app.services.reaction_resolution.reaction_stoichiometry_hash`` as of this step.

    Each side maps ``species_id`` to its stoichiometric coefficient; the two sides are unordered.
    """
    sides = sorted([sorted([species, count] for species, count in side.items()) for side in (side_a, side_b)])
    encoded = json.dumps({"v": 2, "sides": sides}, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ReactionRow:
    id: int
    public_ref: str
    family_id: int | None
    family_raw: str | None
    family_note: str | None


@dataclass(frozen=True)
class ReactionGroup:
    """Live reactions that share one key: the oldest, and the rows merged into it."""

    key: str
    survivor: ReactionRow
    losers: tuple[ReactionRow, ...]

    @property
    def rows(self) -> tuple[ReactionRow, ...]:
        return (self.survivor, *self.losers)


@dataclass
class ReactionKeyPlan:
    """What the step would do, computed with SELECTs only."""

    live: int = 0
    new_key: dict[int, str] = field(default_factory=dict)
    groups: list[ReactionGroup] = field(default_factory=list)
    #: ``(survivor id, family id, raw family, source note)`` for a survivor that takes its group's family.
    families: list[tuple[int, int | None, str | None, str | None]] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)


@dataclass
class ReactionKeyReport:
    reactions_examined: int = 0
    reactions_rekeyed: int = 0
    reactions_merged: int = 0
    reaction_entries_moved: int = 0
    families_taken: int = 0
    kinetics_marked_irreversible: int = 0
    evidence_basis_changed: int = 0
    #: Stored warnings of the removed code ``reaction_reversible_twin``. ``deposit_warning`` is append-only: they stay.
    reversible_twin_warnings_kept: int = 0
    repairs_declared: list[str] = field(default_factory=list)
    merged_refs: list[tuple[str, str]] = field(default_factory=list)

    def summary(self) -> str:
        counts = ", ".join(f"{k}={v}" for k, v in self.__dict__.items() if isinstance(v, int))
        return f"{counts}, repairs_declared={self.repairs_declared}, merged(merged_ref, into_ref)={self.merged_refs}"


def _refs(refs: list[str]) -> str:
    listed = ", ".join(refs[:_LISTED])
    return listed if len(refs) <= _LISTED else f"{listed} and {len(refs) - _LISTED} more"


def _scalars(session: Session, sql: str) -> list[str]:
    return list(session.scalars(text(sql)))


def _family(row: ReactionRow) -> tuple[int | None, str | None] | None:
    return None if row.family_id is None and row.family_raw is None else (row.family_id, row.family_raw)


def plan_reaction_identity(session: Session, *, side_column: str = "side") -> ReactionKeyPlan:
    """Read what the step would do. ``side_column`` is ``role`` before the participant column is replaced."""
    plan = ReactionKeyPlan()

    net = _scalars(session, "SELECT public_ref FROM kinetics WHERE direction::text = 'net' ORDER BY id")
    if net:
        plan.findings.append(f"kinetics records of direction net, which is no longer a direction: {_refs(net)}")
    net_determinations = _scalars(
        session, "SELECT public_ref FROM kinetics_determination WHERE direction::text = 'net' ORDER BY id"
    )
    if net_determinations:
        plan.findings.append(
            f"kinetics determinations of direction net, which is no longer a direction: {_refs(net_determinations)}"
        )

    unkeyed = _scalars(
        session,
        "SELECT r.public_ref FROM chem_reaction r WHERE r.merged_into_chem_reaction_id IS NULL AND ("
        "r.stoichiometry_hash IS NULL OR NOT EXISTS (SELECT 1 FROM reaction_participant p WHERE p.reaction_id = r.id)) "
        "ORDER BY r.id",
    )
    if unkeyed:
        plan.findings.append(f"live reactions with no key or no participant: {_refs(unkeyed)}")
    stale = _scalars(
        session,
        "SELECT DISTINCT r.public_ref FROM chem_reaction r JOIN reaction_participant p ON p.reaction_id = r.id "
        "JOIN species s ON s.id = p.species_id "
        "WHERE r.merged_into_chem_reaction_id IS NULL AND s.merged_into_species_id IS NOT NULL ORDER BY 1",
    )
    if stale:
        plan.findings.append(f"live reactions with a participant that is a merged-away species: {_refs(stale)}")

    rows = {
        row.id: ReactionRow(row.id, row.public_ref, row.reaction_family_id, row.reaction_family_raw, row.note)
        for row in session.execute(
            text(
                "SELECT id, public_ref, reaction_family_id, reaction_family_raw, reaction_family_source_note AS note "
                "FROM chem_reaction WHERE merged_into_chem_reaction_id IS NULL ORDER BY created_at, id"
            )
        )
    }
    plan.live = len(rows)
    sides: dict[int, dict[str, dict[int, int]]] = defaultdict(lambda: defaultdict(dict))
    for row in session.execute(
        text(
            f"SELECT p.reaction_id, p.{side_column}::text AS side, p.species_id, p.stoichiometry "
            "FROM reaction_participant p JOIN chem_reaction r ON r.id = p.reaction_id "
            "WHERE r.merged_into_chem_reaction_id IS NULL"
        )
    ):
        sides[row.reaction_id][row.side][row.species_id] = row.stoichiometry

    by_key: dict[str, list[ReactionRow]] = defaultdict(list)
    for reaction_id, row in rows.items():  # oldest first
        if reaction_id not in sides:
            continue
        both = list(sides[reaction_id].values())
        key = reaction_key(both[0], both[1] if len(both) > 1 else {})
        plan.new_key[reaction_id] = key
        by_key[key].append(row)
    for key, members in by_key.items():
        if len(members) > 1:
            plan.groups.append(ReactionGroup(key, members[0], tuple(members[1:])))

    forwarded_to = set(
        session.scalars(
            text("SELECT DISTINCT merged_into_chem_reaction_id FROM chem_reaction WHERE merged_into_chem_reaction_id IS NOT NULL")
        )
    )
    two_hop = [loser.public_ref for group in plan.groups for loser in group.losers if loser.id in forwarded_to]
    if two_hop:
        plan.findings.append(
            "reactions that other reactions were already merged into would themselves be merged, and a merge is one "
            f"hop: {_refs(two_hop)}"
        )

    for group in plan.groups:
        stated = {_family(row) for row in group.rows} - {None}
        if len(stated) > 1:
            plan.findings.append(
                f"reactions that would merge state different families: {_refs([row.public_ref for row in group.rows])}"
            )
        elif stated and _family(group.survivor) is None:
            source = next(row for row in group.losers if _family(row) is not None)
            plan.families.append((group.survivor.id, source.family_id, source.family_raw, source.family_note))
    return plan


def mark_kinetics_irreversible(session: Session, *, revision: str) -> ReactionKeyReport:
    """Copy a reaction-level ``reversible = false`` to its kinetics records that state none. The caller commits.

    :raises BlockedMerge: When a guard refuses a write the declared repair does not cover.
    """
    report = ReactionKeyReport()
    pending = session.scalar(
        text(
            "SELECT count(*) FROM kinetics k JOIN reaction_entry e ON e.id = k.reaction_entry_id "
            "JOIN chem_reaction r ON r.id = e.reaction_id WHERE r.reversible IS FALSE AND k.reversible IS NULL"
        )
    )
    if not pending:
        return report
    declared = MergeReport()
    repairs = _Repairs(session, revision, declared, _Catalogue(session), reason=_REASON)
    repairs.plan("kinetics", ["reversible"])
    repairs.ensure("kinetics")
    report.repairs_declared = list(declared.repairs_declared)
    try:
        with session.begin_nested():
            report.kinetics_marked_irreversible = session.execute(
                text(
                    "UPDATE kinetics k SET reversible = false FROM reaction_entry e, chem_reaction r "
                    "WHERE e.id = k.reaction_entry_id AND r.id = e.reaction_id "
                    "AND r.reversible IS FALSE AND k.reversible IS NULL"
                )
            ).rowcount
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) not in _GUARD_SQLSTATES:
            raise
        raise BlockedMerge(f"kinetics.reversible: a guard refused the declared repair ({exc.orig})") from exc
    return report


def merge_reaction_identity(session: Session, report: ReactionKeyReport | None = None) -> ReactionKeyReport:
    """Give every live reaction its key and merge the rows that share one. The caller commits.

    Runs after ``reaction_participant.side`` exists and the live-row unique key on the hash is dropped.

    :raises BlockedMerge: When the data needs a decision this step may not make.
    """
    report = report or ReactionKeyReport()
    plan = plan_reaction_identity(session)
    if plan.findings:
        raise BlockedMerge("; ".join(plan.findings))
    report.reversible_twin_warnings_kept = session.scalar(
        text("SELECT count(*) FROM deposit_warning WHERE code = 'reaction_reversible_twin'")
    )
    report.reactions_examined = plan.live
    if plan.new_key:
        report.reactions_rekeyed = session.execute(
            text("UPDATE chem_reaction SET stoichiometry_hash = :h WHERE id = :i AND stoichiometry_hash IS DISTINCT FROM :h"),
            [{"h": key, "i": reaction_id} for reaction_id, key in plan.new_key.items()],
        ).rowcount
    for survivor_id, family_id, raw, note in plan.families:
        session.execute(
            text(
                "UPDATE chem_reaction SET reaction_family_id = CAST(:f AS bigint), reaction_family_raw = CAST(:raw AS text), "
                "reaction_family_source_note = COALESCE(CAST(:note AS text), reaction_family_source_note) WHERE id = :i"
            ),
            {"f": family_id, "raw": raw, "note": note, "i": survivor_id},
        )
        report.families_taken += 1
    survivors: list[int] = []
    for group in plan.groups:
        survivors.append(group.survivor.id)
        for loser in group.losers:
            # Mark first, then move: the marker is what makes the row merged.
            session.execute(
                text("UPDATE chem_reaction SET merged_into_chem_reaction_id = :s WHERE id = :l"),
                {"s": group.survivor.id, "l": loser.id},
            )
            report.reaction_entries_moved += session.execute(
                text("UPDATE reaction_entry SET reaction_id = :s WHERE reaction_id = :l"),
                {"s": group.survivor.id, "l": loser.id},
            ).rowcount
            report.reactions_merged += 1
            report.merged_refs.append((loser.public_ref, group.survivor.public_ref))
    if survivors:
        kinetics = set(
            session.scalars(
                text(
                    "SELECT k.id FROM kinetics k JOIN reaction_entry e ON e.id = k.reaction_entry_id "
                    "WHERE e.reaction_id = ANY(:ids)"
                ),
                {"ids": survivors},
            )
        )
        report.evidence_basis_changed = len(recheck_records(session, {SubmissionRecordType.kinetics: kinetics}))
    return report
