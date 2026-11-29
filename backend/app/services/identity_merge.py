"""Data step that gives every species its identity key and merges the species that share one.

A species is its identity key (:mod:`app.chemistry.identity_key`), charge and multiplicity; ``species.smiles`` is its
display drawing. Rows that share a key are merged, and a row whose stored drawing is not its own display form is
renamed to it. **Nothing is deleted.**

A merged row is kept and forwards: its public ref still resolves, its ``merged_into_*`` column names the survivor (one
hop), and the results (entries, thermo, statmech, calculations, conformer groups, kinetics, reaction entries, ...) move
to the survivor. Records about the kept row itself (reviews, selections) stay on it.

1. **Species.** The survivor of a group is the oldest row already stored as its own display form, else the oldest.
   The group's display is the survivor's. Entries, reaction participants (same-side collisions add their stoichiometry) and every other
   foreign key move to the survivor.
2. **Reactions.** A reaction's ``stoichiometry_hash`` covers species ids and is recomputed. Reactions that now share a
   hash merge the same way and hand their reaction entries to the survivor.
3. **Entries.** Entries of renamed or merged species get their ``mol`` and ``isotope_key`` from the representative, and
   their stereo descriptor read again where the drawing changed; an entry whose stereo drawing is not its species'
   display form names that drawing in ``stereo_frame_smiles``;
   entries whose live key now collides merge (oldest survives), re-pointing every foreign key read from the catalogue.

Rows under an accepted record change only through a declared repair (``accepted_science_repair``); the guard is never
disabled. A row the path cannot move stays on the kept row and is listed; one that would duplicate a row the survivor
already has stops the migration.

Stops (a decision this step may not make): a composite foreign key into the identity tables, entries of different
stationary-point kinds that would merge, a merged reaction that would hold one species on both sides, an entry whose
stored stereo letter the representative drawing would lose or move, and two entries that would leave one subject with
two standing release selections.

Writes use SQL, not the ORM, so the step is not coupled to the models of a later revision.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace

from rdkit import Chem
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.api.error_contract import CodedValueError
from app.chemistry import stereo
from app.chemistry.geometry import parse_xyz
from app.chemistry.identity_key import identity_key_of_smiles, stored_identity_key
from app.chemistry.resonance import entry_drawing, frame_smiles, resonance_representative
from app.chemistry.species import (
    canonical_isotope_key,
    classify_stereo_kind,
    display_identity,
    drawn_identity_mol_from_smiles,
    identity_mol_from_smiles,
)
from app.schemas.fragments.geometry import GeometryPayload
from app.services.conformer_basin_moves import REASSIGNMENT_REPAIR_COLUMNS
from app.services.conformer_reassignment import reassign_conformer_groups
from app.services.public_refs import PREFIXES, make_content_ref

logger = logging.getLogger(__name__)

_GUARD_FUNCTIONS = (
    "tckdb_guard_accepted_root",
    "tckdb_guard_accepted_child",
    "tckdb_guard_accepted_via_child",
    "tckdb_guard_calculation_geometry",
)

#: The marker columns. They are never moved: they say which row a row was merged into.
_MARKERS = {
    "species": "merged_into_species_id",
    "species_entry": "merged_into_species_entry_id",
    "chem_reaction": "merged_into_chem_reaction_id",
}

#: Tables whose rows are *about* the kept row itself (curation), so they stay on it instead of moving.
_STAYS_ON_MERGED_ROW = {
    ("species_entry_review", "species_entry_id"),
}

#: ``structure_determination.identity_hash`` names its owning species entry.
_STRUCTURE_DETERMINATION_IDENTITY_VERSION = 1

_REASON = (
    "Species identity is its identity key ({revision}). "
    "Re-points {columns} from a merged-away species or entry to the row it was merged into; "
    "no measured, computed or declared scientific value changes."
)


class BlockedMerge(RuntimeError):
    """The data needs a decision this step may not make."""


@dataclass
class MergeReport:
    """What the step did. Counts, and the lists a curator needs."""

    species_examined: int = 0
    species_rekeyed: int = 0
    species_unparseable: int = 0
    species_merged: int = 0
    reactions_rehashed: int = 0
    reactions_merged: int = 0
    entries_rewritten: int = 0
    entries_merged: int = 0
    entries_review_reset: int = 0
    rows_repointed: int = 0
    conformer_group_labels_cleared: int = 0
    repairs_declared: list[str] = field(default_factory=list)
    merged_refs: list[tuple[str, str, str]] = field(default_factory=list)
    left_on_merged_rows: list[tuple[str, str, int]] = field(default_factory=list)
    conformer_reassignment: str = ""

    def summary(self) -> str:
        counts = ", ".join(f"{k}={v}" for k, v in self.__dict__.items() if isinstance(v, int))
        return (
            f"{counts}, repairs_declared={self.repairs_declared}, "
            f"left_on_merged_rows(table, column, rows)={self.left_on_merged_rows}, "
            f"merged(record, merged_ref, into_ref)={self.merged_refs}, "
            f"conformers=[{self.conformer_reassignment}]"
        )


# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Unique:
    """One unique key: its key columns (or expressions), whether NULLs are equal, and the predicate of a partial index."""

    keys: list[str]
    nulls_not_distinct: bool
    predicate: str | None


#: The one SQLSTATE a guard raises when it refuses a declared repair's write (55000, object not in the required state).
#: The guards' other codes are not refusals: 23503 is a lock on a missing record or a change naming no declaration,
#: 22023 an unsupported record type or a malformed declaration (a bug), 42501 the wrong declaring role. Those propagate.
_GUARD_SQLSTATES = frozenset({"55000"})


class _Catalogue:
    def __init__(self, session: Session) -> None:
        self._s = session
        self.guarded = {
            row[0]
            for row in session.execute(
                text(
                    "SELECT DISTINCT c.relname FROM pg_trigger t "
                    "JOIN pg_class c ON c.oid = t.tgrelid "
                    "JOIN pg_proc p ON p.oid = t.tgfoid "
                    "WHERE NOT t.tgisinternal AND p.proname = ANY(:names)"
                ),
                {"names": list(_GUARD_FUNCTIONS)},
            )
        }
        self._uniques: dict[str, list[tuple[list[str], bool]]] = {}
        self._assert_no_composite_foreign_keys()

    def _assert_no_composite_foreign_keys(self) -> None:
        rows = self._s.execute(
            text(
                "SELECT c.conrelid::regclass::text AS tbl, c.conname FROM pg_constraint c "
                "WHERE c.contype = 'f' AND array_length(c.conkey, 1) > 1 "
                "AND c.confrelid = ANY(ARRAY['species'::regclass, 'species_entry'::regclass, 'chem_reaction'::regclass])"
            )
        ).all()
        if rows:
            raise BlockedMerge(
                "a composite foreign key points at species, species_entry or chem_reaction "
                f"({', '.join(f'{r.tbl}.{r.conname}' for r in rows)}); this step does not know how to re-point it"
            )

    def foreign_keys(self, referenced: str) -> list[tuple[str, str]]:
        """``(table, column)`` of every single-column foreign key into ``referenced``."""
        rows = self._s.execute(
            text(
                "SELECT c.conrelid::regclass::text AS tbl, a.attname AS col "
                "FROM pg_constraint c "
                "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1] "
                "WHERE c.contype = 'f' AND c.confrelid = CAST(:ref AS regclass) "
                "AND array_length(c.conkey, 1) = 1 ORDER BY 1, 2"
            ),
            {"ref": referenced},
        )
        markers = set(_MARKERS.values())
        return [(r.tbl, r.col) for r in rows if r.col not in markers]

    def uniques(self, table: str) -> list[_Unique]:
        """Every unique key of ``table``: constraints AND unique indexes (some keys exist only as an index).

        Read from ``pg_index`` so a partial index (it binds only the rows its predicate selects), a nulls-not-distinct
        one and an expression key are all seen. ``pg_get_indexdef(index, n, true)`` gives the n-th key as a column
        name or as its expression.
        """
        if table not in self._uniques:
            rows = self._s.execute(
                text(
                    "SELECT i.indexrelid, i.indnullsnotdistinct AS nnd, pg_get_expr(i.indpred, i.indrelid) AS pred, "
                    "array_agg(pg_get_indexdef(i.indexrelid, k.n, true) ORDER BY k.n) AS keys "
                    "FROM pg_index i CROSS JOIN LATERAL generate_series(1, i.indnkeyatts::int) AS k(n) "
                    "WHERE i.indrelid = CAST(:t AS regclass) AND i.indisunique AND i.indisvalid "
                    "GROUP BY i.indexrelid, i.indnullsnotdistinct, i.indpred, i.indrelid"
                ),
                {"t": table},
            )
            self._uniques[table] = [
                _Unique([k.strip('"') for k in r.keys], bool(r.nnd), r.pred) for r in rows
            ]
        return self._uniques[table]


class _Repairs:
    """Declares each accepted-science repair once per transaction, naming every column it may write."""

    def __init__(self, session: Session, revision: str, report: MergeReport, catalogue: _Catalogue) -> None:
        self._s = session
        self._revision = revision
        self._report = report
        self._cat = catalogue
        self._columns: dict[str, set[str]] = defaultdict(set)
        self._declared: set[str] = set()

    def plan(self, table: str, columns: list[str]) -> None:
        """Say, before the first write, which columns of ``table`` this step may change."""
        self._columns[table].update(columns)

    def ensure(self, table: str) -> None:
        if table in self._declared or table not in self._cat.guarded:
            return
        columns = sorted(self._columns[table])
        self._s.execute(
            text(
                "INSERT INTO accepted_science_repair (target_table, declared_columns, alembic_revision, reason) "
                "VALUES (:t, CAST(:cols AS text[]), :rev, :reason)"
            ),
            {
                "t": table,
                "cols": "{" + ",".join(columns) + "}",
                "rev": self._revision,
                "reason": _REASON.format(revision=self._revision, columns=", ".join(columns)),
            },
        )
        self._declared.add(table)
        self._report.repairs_declared.append(table)


# ---------------------------------------------------------------------------
# The plan: read-only, shared by the migration and the preflight report
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SpeciesRow:
    id: int
    public_ref: str
    smiles: str
    charge: int
    multiplicity: int


@dataclass(frozen=True)
class SpeciesGroup:
    """Species rows that share one identity key: the survivor, and the rows merged into it."""

    key: str
    smiles: str
    charge: int
    multiplicity: int
    stereo_kind: str
    survivor: SpeciesRow
    losers: tuple[SpeciesRow, ...]
    calculations: int = 0
    reactions: int = 0


@dataclass(frozen=True)
class EntryPlan:
    """What one entry of a touched species becomes: its drawing, frame, stereo and isotope key."""

    id: int
    public_ref: str
    species_id: int
    old_descriptor: str | None
    new_mol: str
    isotope_key: str | None
    drawing_changed: bool
    descriptor: str | None = None
    resolution: str | None = None
    stereo_smiles: str | None = None
    label: str | None = None
    frame: str | None = None
    #: The stored stereo letters cannot be carried onto the representative; the entry keeps its own drawing.
    stays_on_own_drawing: bool = False
    #: Why the stored stereo cannot be carried at all (the migration stops).
    blocked: str | None = None


@dataclass
class ResonancePlan:
    """What the identity step would do, computed with SELECTs only."""

    examined: int = 0
    unparseable: int = 0
    #: Species id to its ``(identity key, display smiles, standard InChIKey)``.
    new_key: dict[int, tuple[str, str, str]] = field(default_factory=dict)
    rows: dict[int, SpeciesRow] = field(default_factory=dict)
    groups: list[SpeciesGroup] = field(default_factory=list)
    #: 1:1 display renames: ``(row, new display smiles, new standard InChIKey)``.
    renames: list[tuple[SpeciesRow, str, str]] = field(default_factory=list)
    entries: list[EntryPlan] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)
    #: Rows merged before this step (``merged_into`` set), by table; any stops the step.
    merged_rows: dict[str, int] = field(default_factory=dict)

    @property
    def loser_to_survivor(self) -> dict[int, int]:
        return {loser.id: g.survivor.id for g in self.groups for loser in g.losers}

    @property
    def touched_species(self) -> set[int]:
        ids = {r.id for r, _o, _n in self.renames}
        for g in self.groups:
            ids.add(g.survivor.id)
            ids.update(loser.id for loser in g.losers)
        return ids

    @property
    def changes(self) -> bool:
        return bool(self.renames or self.groups)


def _entry_geometries(session: Session, entry_id: int) -> list[tuple[str, dict[int, int]]]:
    xyz_texts = session.scalars(
        text(
            "SELECT g.xyz_text FROM geometry g WHERE g.xyz_text IS NOT NULL AND g.id IN ("
            "SELECT o.geometry_id FROM calculation_output_geometry o JOIN calculation c ON c.id = o.calculation_id "
            "WHERE c.species_entry_id = :e UNION "
            "SELECT i.geometry_id FROM calculation_input_geometry i JOIN calculation c ON c.id = i.calculation_id "
            "WHERE c.species_entry_id = :e) ORDER BY g.id"
        ),
        {"e": entry_id},
    ).all()
    return [(xyz, dict(parse_xyz(GeometryPayload(xyz_text=xyz)).isotopes)) for xyz in xyz_texts]


def _letters(descriptor: str | None) -> Counter:
    return Counter(t for t in (descriptor or "").split(",") if t and t != stereo.UNKNOWN)


def _plan_entry(session: Session, row, drawn: Chem.Mol, representative: Chem.Mol, display: Chem.Mol) -> EntryPlan:
    """``display`` is the stored form of the species the entry ends under; its frame decides ``frame``."""
    new_mol = Chem.MolToSmiles(representative, canonical=True)
    base = EntryPlan(
        id=row.id,
        public_ref=row.public_ref,
        species_id=row.species_id,
        old_descriptor=row.stereo_descriptor,
        new_mol=new_mol,
        isotope_key=canonical_isotope_key(row.mol_smiles),
        drawing_changed=Chem.MolToSmiles(drawn, canonical=True) != new_mol,
    )
    display_frame = frame_smiles(display)
    if not base.drawing_changed:
        own_frame = frame_smiles(drawn)
        if row.stereo_descriptor is None or own_frame == display_frame:
            return base
        return replace(base, descriptor=row.stereo_descriptor, frame=own_frame, stays_on_own_drawing=True)
    geometries = _entry_geometries(session, row.id)
    old = _letters(row.stereo_descriptor)
    last_error: str | None = None
    attempts = [entry_drawing(drawn, representative, display=display)]
    if attempts[0][0] is not drawn:
        own_frame = frame_smiles(drawn)
        attempts.append((drawn, None if own_frame == display_frame else own_frame))
    for mol, frame in attempts:
        try:
            resolved = stereo.resolve_stereo(stereo.frame_from_mol(mol), geometries=geometries)
        except CodedValueError as exc:
            last_error = f"its stereo cannot be read on the drawing {Chem.MolToSmiles(mol)} ({exc})"
            continue
        if old - _letters(resolved.descriptor):
            last_error = (
                f"the drawing {Chem.MolToSmiles(mol)} would lose the stored stereo (descriptor "
                f"{row.stereo_descriptor!r}, now {resolved.descriptor!r})"
            )
            continue
        frame = None if resolved.descriptor is None else frame
        return replace(
            base,
            new_mol=Chem.MolToSmiles(mol, canonical=True),
            descriptor=resolved.descriptor,
            resolution=None if resolved.resolution is None else resolved.resolution.value,
            stereo_smiles=resolved.stereo_smiles,
            label=resolved.label,
            frame=frame,
            stays_on_own_drawing=frame is not None,
        )
    return replace(base, blocked=last_error)


def plan_species_identity_key(session: Session) -> ResonancePlan:
    """The renames, merges and entry rewrites the identity step would make. SELECT only; reads no column added after
    the previous head, so it also runs against a database that has not been upgraded."""
    plan = ResonancePlan()
    rows = session.execute(
        text(
            "SELECT id, smiles, charge, multiplicity, kind::text AS kind, public_ref FROM species "
            "WHERE merged_into_species_id IS NULL ORDER BY id"
        )
    ).all()
    keyed: dict[tuple, list[SpeciesRow]] = defaultdict(list)
    for row in rows:
        plan.examined += 1
        if row.kind != "molecule":
            continue
        species_row = SpeciesRow(row.id, row.public_ref, row.smiles, row.charge, row.multiplicity)
        key = identity_key_of_smiles(row.smiles)
        try:
            display, inchi_key = display_identity(row.smiles)
        except ValueError:
            display, inchi_key = "", ""
        if not key or not display:
            plan.unparseable += 1
            logger.warning("species %s: stored SMILES does not parse; keyed on its stored label", row.id)
            continue
        plan.new_key[row.id] = (key, display, inchi_key)
        plan.rows[row.id] = species_row
        keyed[(key, row.charge, row.multiplicity)].append(species_row)

    grouped: set[int] = set()
    for (key, charge, multiplicity), group in keyed.items():
        if len(group) == 1:
            continue
        survivor = next((r for r in group if r.smiles == plan.new_key[r.id][1]), group[0])
        losers = tuple(r for r in group if r.id != survivor.id)
        display = plan.new_key[survivor.id][1]
        kind = classify_stereo_kind(identity_mol_from_smiles(display))[0].value
        plan.groups.append(SpeciesGroup(key, display, charge, multiplicity, kind, survivor, losers))
        grouped.update(r.id for r in group)
    for row_id, (_key, display, inchi_key) in plan.new_key.items():
        species_row = plan.rows[row_id]
        if row_id not in grouped and display != species_row.smiles:
            plan.renames.append((species_row, display, inchi_key))
    # A survivor that is itself stored in another drawing is renamed as well.
    for g in plan.groups:
        if plan.new_key[g.survivor.id][1] != g.survivor.smiles:
            plan.renames.append((g.survivor, *plan.new_key[g.survivor.id][1:]))

    _plan_group_counts(session, plan)
    _plan_entries(session, plan)
    _plan_findings(session, plan)
    plan.merged_rows = count_merged_rows(session)
    block = merged_rows_block(plan.merged_rows)
    if block:
        plan.findings.append(block)
    return plan


def count_merged_rows(session: Session) -> dict[str, int]:
    """Species and species-entry rows already merged into another (``merged_into`` set)."""
    return {
        table: session.scalar(text(f"SELECT count(*) FROM {table} WHERE {_MARKERS[table]} IS NOT NULL")) or 0
        for table in ("species", "species_entry")
    }


def merged_rows_block(counts: dict[str, int]) -> str | None:
    """Why the step stops on rows merged before it, or ``None``. It writes no merged row and re-points no chain."""
    if not any(counts.values()):
        return None
    return (
        f"{counts['species']} merged species and {counts['species_entry']} merged species_entry rows exist "
        "(merged_into set); the identity step does not carry rows merged before it. "
        "backend/scripts/ops/species_identity_preflight.py lists what the upgrade would do."
    )


def _plan_group_counts(session: Session, plan: ResonancePlan) -> None:
    """Calculations and live reactions each group's rows hold, for the report."""
    if not plan.groups:
        return
    members = {r.id: i for i, g in enumerate(plan.groups) for r in (g.survivor, *g.losers)}
    counts = [[0, 0] for _ in plan.groups]
    calculations = session.execute(
        text(
            "SELECT e.species_id, count(*) AS n FROM calculation c JOIN species_entry e ON e.id = c.species_entry_id "
            "WHERE e.species_id = ANY(:ids) GROUP BY e.species_id"
        ),
        {"ids": sorted(members)},
    ).all()
    for row in calculations:
        counts[members[row.species_id]][0] += row.n
    reactions = session.execute(
        text(
            "SELECT DISTINCT p.species_id, p.reaction_id FROM reaction_participant p "
            "JOIN chem_reaction r ON r.id = p.reaction_id "
            "WHERE p.species_id = ANY(:ids) AND r.merged_into_chem_reaction_id IS NULL"
        ),
        {"ids": sorted(members)},
    ).all()
    seen: dict[int, set[int]] = defaultdict(set)
    for row in reactions:
        seen[members[row.species_id]].add(row.reaction_id)
    for index, found in seen.items():
        counts[index][1] = len(found)
    plan.groups = [replace(g, calculations=c, reactions=r) for g, (c, r) in zip(plan.groups, counts, strict=True)]


def _plan_entries(session: Session, plan: ResonancePlan) -> None:
    touched = plan.touched_species
    if not touched:
        return
    rows = session.execute(
        text(
            "SELECT e.id, e.public_ref, e.species_id, e.stereo_descriptor, "
            "mol_to_smiles(e.mol)::text AS mol_smiles "
            "FROM species_entry e "
            "WHERE e.mol IS NOT NULL AND e.merged_into_species_entry_id IS NULL AND e.species_id = ANY(:ids) "
            "ORDER BY e.id"
        ),
        {"ids": sorted(touched)},
    ).all()
    display_of = {species_id: new_key[1] for species_id, new_key in plan.new_key.items()}
    for g in plan.groups:
        for member in (g.survivor, *g.losers):
            display_of[member.id] = g.smiles
    displays: dict[str, Chem.Mol] = {}
    for row in rows:
        try:
            drawn = drawn_identity_mol_from_smiles(row.mol_smiles)
            representative = resonance_representative(drawn)
        except ValueError:
            logger.warning("species_entry %s: stored mol does not parse; left as stored", row.public_ref)
            continue
        display_smiles = display_of[row.species_id]
        if display_smiles not in displays:
            displays[display_smiles] = drawn_identity_mol_from_smiles(display_smiles)
        plan.entries.append(_plan_entry(session, row, drawn, representative, displays[display_smiles]))


def _plan_findings(session: Session, plan: ResonancePlan) -> None:
    """What the step would stop on, found without writing."""
    loser_to_survivor = plan.loser_to_survivor
    if loser_to_survivor:
        participants = session.execute(
            text(
                "SELECT p.reaction_id, p.species_id, p.role::text AS role, r.public_ref FROM reaction_participant p "
                "JOIN chem_reaction r ON r.id = p.reaction_id WHERE r.merged_into_chem_reaction_id IS NULL "
                "AND p.reaction_id IN (SELECT reaction_id FROM reaction_participant WHERE species_id = ANY(:ids))"
            ),
            {"ids": sorted(loser_to_survivor)},
        ).all()
        sides: dict[int, dict[str, set[int]]] = defaultdict(lambda: {"reactant": set(), "product": set()})
        refs: dict[int, str] = {}
        for p in participants:
            sides[p.reaction_id][p.role].add(loser_to_survivor.get(p.species_id, p.species_id))
            refs[p.reaction_id] = p.public_ref
        both = sorted(refs[r] for r, s in sides.items() if s["reactant"] & s["product"])
        if both:
            plan.findings.append("reactions between two drawings of one species would hold it on both sides: " + ", ".join(both))
    for entry in plan.entries:
        if entry.blocked:
            plan.findings.append(f"species_entry {entry.public_ref}: {entry.blocked}")
    kinds = {
        row.id: row
        for row in session.execute(
            text(
                "SELECT id, kind::text AS kind, electronic_state_kind::text AS esk, electronic_state_label, term_symbol "
                "FROM species_entry WHERE species_id = ANY(:ids) AND merged_into_species_entry_id IS NULL"
            ),
            {"ids": sorted(plan.touched_species)},
        )
        if plan.touched_species
    }
    seen: dict[tuple, set[str]] = defaultdict(set)
    refs_by_key: dict[tuple, list[str]] = defaultdict(list)
    for entry in plan.entries:
        info = kinds.get(entry.id)
        if info is None:
            continue
        key = (
            loser_to_survivor.get(entry.species_id, entry.species_id),
            entry.descriptor if entry.drawing_changed else entry.old_descriptor,
            entry.frame,
            info.esk,
            info.electronic_state_label,
            info.term_symbol,
            entry.isotope_key,
        )
        seen[key].add(info.kind)
        refs_by_key[key].append(entry.public_ref)
    for key, found in seen.items():
        if len(found) > 1:
            plan.findings.append("species entries that would share a key differ in stationary-point kind: " + ", ".join(refs_by_key[key]))


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def merge_species_identity(session: Session, *, revision: str) -> MergeReport:
    """Merge species that share an identity key, rename the rest to their display form. The caller commits.

    A database whose species are all stored as their display form, with no shared key, is left untouched.

    :raises BlockedMerge: When the data needs a decision this step may not make.
    """
    report = MergeReport()
    session.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    catalogue = _Catalogue(session)
    repairs = _Repairs(session, revision, report, catalogue)
    _plan_repairs(catalogue, repairs)

    plan = plan_species_identity_key(session)
    merger = _Merger(session, catalogue, repairs, report)
    merger.merge_species(plan)
    merger.merge_reactions()
    merger.rewrite_entries(plan)
    survivors = merger.merge_entries()
    merger.rehash_dependents()
    merger.reset_survivor_reviews(survivors)
    if survivors:
        _refuse_merged_survivors(session, survivors)
        reassignment = reassign_conformer_groups(session, repair_revision=revision, species_entry_ids=sorted(survivors))
        report.conformer_reassignment = reassignment.summary()
    session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    return report


def backfill_identity_keys(session: Session) -> int:
    """Write ``species.identity_inchi_fixedh`` and its hash on every row; returns the rows written.

    A molecule gets the key of its stored drawing, the electron its reserved key, anything else its stored label.
    """
    rows = session.execute(text("SELECT id, kind::text AS kind, smiles FROM species ORDER BY id")).all()
    for row in rows:
        key = stored_identity_key(row.kind, row.smiles)
        session.execute(
            text("UPDATE species SET identity_inchi_fixedh = :k, identity_inchi_fixedh_md5 = :h WHERE id = :i"),
            {"k": key, "h": hashlib.md5(key.encode()).hexdigest(), "i": row.id},
        )
    return len(rows)


def _plan_repairs(catalogue: _Catalogue, repairs: _Repairs) -> None:
    """Name every column this step may write, by table, including those ``reassign_conformer_groups`` may write."""
    for ref in ("species", "species_entry", "chem_reaction"):
        for table, column in catalogue.foreign_keys(ref):
            if (table, column) not in _SPECIAL_COLUMNS and (table, column) not in _STAYS_ON_MERGED_ROW:
                repairs.plan(table, [column])
    repairs.plan("structure_determination", ["identity_hash"])
    repairs.plan("network_state", ["composition_hash"])
    # The database allows ONE repair declaration per table per transaction, so a table this step writes AND the
    # reassignment may write is declared once with the union of both column sets.
    for table, columns in REASSIGNMENT_REPAIR_COLUMNS.items():
        repairs.plan(table, list(columns))


def _refuse_merged_survivors(session: Session, survivors: set[int]) -> None:
    """Raise (not ``assert``: ``PYTHONOPTIMIZE`` strips asserts) if any entry about to be reassigned is merged away."""
    merged = session.scalars(
        text("SELECT public_ref FROM species_entry WHERE id = ANY(:ids) AND merged_into_species_entry_id IS NOT NULL"),
        {"ids": sorted(survivors)},
    ).all()
    if merged:
        raise BlockedMerge(f"the conformer reassignment would walk merged-away species entries: {', '.join(merged)}")


#: Foreign keys this step moves by hand, not through the generic mover.
_SPECIAL_COLUMNS = {
    ("species_entry", "species_id"),
    ("reaction_participant", "species_id"),
    ("reaction_participant", "reaction_id"),
}


# ---------------------------------------------------------------------------
# The work
# ---------------------------------------------------------------------------


class _Merger:
    def __init__(self, session: Session, catalogue: _Catalogue, repairs: _Repairs, report: MergeReport) -> None:
        self.s = session
        self.cat = catalogue
        self.repairs = repairs
        self.report = report
        self.touched_states: set[int] = set()
        self.touched_determinations: set[int] = set()
        self.touched_reactions: set[int] = set()
        self.touched_species: set[int] = set()

    # -- species -----------------------------------------------------------

    def merge_species(self, plan: ResonancePlan) -> None:
        self.report.species_examined = plan.examined
        self.report.species_unparseable = plan.unparseable
        loser_to_survivor = plan.loser_to_survivor
        for g in plan.groups:
            for loser in g.losers:
                self.report.merged_refs.append(("species", loser.public_ref, g.survivor.public_ref))
                self.touched_species.update((loser.id, g.survivor.id))

        # Mark first, then move: the markers are what make the row "merged".
        for loser_id, survivor_id in loser_to_survivor.items():
            self.s.execute(
                text("UPDATE species SET merged_into_species_id = :s WHERE id = :l"), {"s": survivor_id, "l": loser_id}
            )
            self.report.species_merged += 1
        for row, smiles, key in plan.renames:
            kind = classify_stereo_kind(identity_mol_from_smiles(smiles))[0].value
            self.s.execute(
                text(
                    "UPDATE species SET smiles = :smiles, inchi_key = :key, stereo_kind = CAST(:kind AS stereo_kind) "
                    "WHERE id = :id"
                ),
                {"smiles": smiles, "key": key, "kind": kind, "id": row.id},
            )
            self.report.species_rekeyed += 1
            self.touched_species.add(row.id)

        affected_reactions = self._reaction_ids_with_species(set(loser_to_survivor))
        for loser_id, survivor_id in loser_to_survivor.items():
            self.s.execute(
                text("UPDATE species_entry SET species_id = :s WHERE species_id = :l"),
                {"s": survivor_id, "l": loser_id},
            )
            for table, column in self.cat.foreign_keys("species"):
                if (table, column) not in _SPECIAL_COLUMNS:
                    self._move(table, column, loser_id, survivor_id)
        self._rewrite_participants(affected_reactions, loser_to_survivor)
        self._refuse_one_species_on_both_sides(affected_reactions)

    def _refuse_one_species_on_both_sides(self, reaction_ids: set[int]) -> None:
        if not reaction_ids:
            return
        rows = self.s.execute(
            text(
                "SELECT DISTINCT r.public_ref FROM chem_reaction r "
                "JOIN reaction_participant a ON a.reaction_id = r.id AND a.role = 'reactant' "
                "JOIN reaction_participant b ON b.reaction_id = r.id AND b.role = 'product' AND b.species_id = a.species_id "
                "WHERE r.id = ANY(:ids)"
            ),
            {"ids": sorted(reaction_ids)},
        ).scalars().all()
        if rows:
            raise BlockedMerge(
                "reactions between two drawings of one species would hold it on both sides; a curator decides: "
                + ", ".join(rows)
            )

    def _reaction_ids_with_species(self, species_ids: set[int]) -> set[int]:
        if not species_ids:
            return set()
        rows = self.s.execute(
            text(
                "SELECT DISTINCT p.reaction_id FROM reaction_participant p "
                "JOIN chem_reaction r ON r.id = p.reaction_id "
                "WHERE p.species_id = ANY(:ids) AND r.merged_into_chem_reaction_id IS NULL"
            ),
            {"ids": sorted(species_ids)},
        )
        return {r[0] for r in rows}

    def _rewrite_participants(self, reaction_ids: set[int], loser_to_survivor: dict[int, int]) -> None:
        """A live reaction names live species: rewrite its participants, adding same-side collisions."""
        for reaction_id in sorted(reaction_ids):
            rows = self.s.execute(
                text(
                    "SELECT species_id, role::text AS role, stoichiometry FROM reaction_participant "
                    "WHERE reaction_id = :r"
                ),
                {"r": reaction_id},
            ).all()
            merged: dict[tuple[int, str], int] = defaultdict(int)
            for row in rows:
                merged[(loser_to_survivor.get(row.species_id, row.species_id), row.role)] += row.stoichiometry
            self.s.execute(text("DELETE FROM reaction_participant WHERE reaction_id = :r"), {"r": reaction_id})
            for (species_id, role), stoichiometry in merged.items():
                self.s.execute(
                    text(
                        "INSERT INTO reaction_participant (reaction_id, species_id, role, stoichiometry) "
                        "VALUES (:r, :sp, CAST(:role AS reaction_role), :n)"
                    ),
                    {"r": reaction_id, "sp": species_id, "role": role, "n": stoichiometry},
                )
            self.touched_reactions.add(reaction_id)

    # -- reactions ---------------------------------------------------------

    @staticmethod
    def _stoichiometry_hash(reversible: bool, reactants: dict[int, int], products: dict[int, int]) -> str:
        """Frozen copy of ``app.services.reaction_resolution.reaction_stoichiometry_hash``."""
        payload = {
            "reversible": reversible,
            "reactants": sorted(reactants.items()),
            "products": sorted(products.items()),
        }
        return hashlib.sha256(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")).hexdigest()

    def merge_reactions(self) -> None:
        if not self.touched_reactions:
            return
        new_hash: dict[int, str] = {}
        for reaction_id in sorted(self.touched_reactions):
            reversible = self.s.scalar(text("SELECT reversible FROM chem_reaction WHERE id = :r"), {"r": reaction_id})
            sides: dict[str, dict[int, int]] = {"reactant": {}, "product": {}}
            for row in self.s.execute(
                text("SELECT species_id, role::text AS role, stoichiometry FROM reaction_participant WHERE reaction_id = :r"),
                {"r": reaction_id},
            ):
                sides[row.role][row.species_id] = row.stoichiometry
            new_hash[reaction_id] = self._stoichiometry_hash(bool(reversible), sides["reactant"], sides["product"])
        self.report.reactions_rehashed = len(new_hash)

        by_hash: dict[str, list[int]] = defaultdict(list)
        for reaction_id, digest in new_hash.items():
            by_hash[digest].append(reaction_id)
        for digest, touched in by_hash.items():
            holders = list(
                self.s.execute(
                    text(
                        "SELECT id FROM chem_reaction WHERE stoichiometry_hash = :h AND id <> ALL(:touched) "
                        "AND merged_into_chem_reaction_id IS NULL"
                    ),
                    {"h": digest, "touched": sorted(self.touched_reactions)},
                ).scalars()
            )
            group = sorted({*touched, *holders})
            refs = dict(
                self.s.execute(
                    text("SELECT id, public_ref FROM chem_reaction WHERE id = ANY(:ids)"), {"ids": group}
                ).all()
            )
            canonical_ref = make_content_ref(PREFIXES["ChemReaction"], f"chem_reaction:stoichiometry_hash={digest}")
            survivor = (
                next((i for i in group if refs[i] == canonical_ref), None)
                or next((i for i in holders), None)
                or group[0]
            )
            for reaction_id in group:
                self.s.execute(
                    text("UPDATE chem_reaction SET stoichiometry_hash = :h WHERE id = :i"), {"h": digest, "i": reaction_id}
                )
            for loser in group:
                if loser == survivor:
                    continue
                self.s.execute(
                    text("UPDATE chem_reaction SET merged_into_chem_reaction_id = :s WHERE id = :l"),
                    {"s": survivor, "l": loser},
                )
                self.report.merged_refs.append(("chem_reaction", refs[loser], refs[survivor]))
                self.report.reactions_merged += 1
                for table, column in self.cat.foreign_keys("chem_reaction"):
                    if (table, column) not in _SPECIAL_COLUMNS:
                        self._move(table, column, loser, survivor)

    # -- entries -----------------------------------------------------------

    def rewrite_entries(self, plan: ResonancePlan) -> None:
        """Give entries of renamed or merged species the drawing, ``isotope_key`` and stereo the plan computed.

        An entry whose stereo the representative would lose, or whose drawing the enumerator does not connect to its
        species' display form, stays on its own drawing, named by ``stereo_frame_smiles``.
        """
        blocked = [e for e in plan.entries if e.blocked]
        if blocked:
            raise BlockedMerge(
                "; ".join(f"species_entry {e.public_ref}: {e.blocked}" for e in blocked) + "; a curator decides"
            )
        for entry in plan.entries:
            columns = {"m": entry.new_mol, "k": entry.isotope_key, "id": entry.id}
            sets = "mol = mol_from_smiles(CAST(:m AS cstring)), isotope_key = :k"
            if entry.drawing_changed and (entry.descriptor != entry.old_descriptor or entry.frame is not None):
                sets += (
                    ", stereo_descriptor = :d, stereo_resolution = CAST(:r AS stereo_resolution), "
                    "stereo_smiles = :ss, stereo_label = :l, stereo_frame_smiles = :f"
                )
                columns.update(d=entry.descriptor, r=entry.resolution, ss=entry.stereo_smiles, l=entry.label, f=entry.frame)
            elif entry.frame is not None:
                # Drawing and letters unchanged; its species now stores another, unconnected form.
                sets += ", stereo_frame_smiles = :f"
                columns["f"] = entry.frame
            self.repairs.ensure("species_entry")
            self.s.execute(text(f"UPDATE species_entry SET {sets} WHERE id = :id"), columns)
            self.report.entries_rewritten += 1

    def merge_entries(self) -> set[int]:
        if not self.touched_species:
            return set()
        rows = self.s.execute(
            text(
                "SELECT id, public_ref, species_id, kind::text AS kind, stereo_descriptor, stereo_frame_smiles, "
                "electronic_state_kind::text AS esk, electronic_state_label, term_symbol, isotope_key "
                "FROM species_entry WHERE merged_into_species_entry_id IS NULL ORDER BY id"
            )
        ).all()
        groups: dict[tuple, list] = defaultdict(list)
        for row in rows:
            key = (
                row.species_id,
                row.stereo_descriptor,
                row.stereo_frame_smiles,
                row.esk,
                row.electronic_state_label,
                row.term_symbol,
                row.isotope_key,
            )
            groups[key].append(row)
        survivors: set[int] = set()
        for group in groups.values():
            if len(group) == 1:
                continue
            if {r.kind for r in group} != {group[0].kind}:
                raise BlockedMerge(
                    "species entries that now share a key differ in stationary-point kind ("
                    + ", ".join(r.public_ref for r in group)
                    + "); that is a decision for a curator, not for this migration"
                )
            self._assert_no_double_standing_selection(group)
            survivor = group[0]
            for loser in group[1:]:
                self._merge_entry(loser.id, survivor.id)
                self.report.merged_refs.append(("species_entry", loser.public_ref, survivor.public_ref))
                self.report.entries_merged += 1
            survivors.add(survivor.id)
        self._assert_no_conformer_rows_left_on_merged_entries()
        return survivors

    def _assert_no_conformer_rows_left_on_merged_entries(self) -> None:
        """A later conformer reassignment walks every entry that has a group; none may be a merged one.

        Groups (and with them their observations) move to the survivor like every other result. One that could not
        move would be walked, and written to, by the next step that sweeps all entries, and the database refuses a
        write onto a merged entry; so the migration stops here and says which.
        """
        left = self.s.execute(
            text(
                "SELECT e.public_ref, count(*) AS groups FROM conformer_group g "
                "JOIN species_entry e ON e.id = g.species_entry_id "
                "WHERE e.merged_into_species_entry_id IS NOT NULL GROUP BY e.public_ref ORDER BY e.public_ref"
            )
        ).all()
        if left:
            raise BlockedMerge(
                "conformer groups stayed on merged-away species entries (a repair could not move them): "
                + ", ".join(f"{r.public_ref} ({r.groups})" for r in left)
            )

    def _assert_no_double_standing_selection(self, group) -> None:
        """Stop when merging this group would leave one subject with two standing release selections.

        Selections are append-only and stay on the row they were made about; afterwards a selection about a merged-away
        entry counts as one for the survivor. Two standing selections of one record type in one release (draft or
        published) would then both be "the" selection for the same subject, which is not a state to create silently.
        """
        rows = self.s.execute(
            text(
                "SELECT id, public_ref, dataset_release_id, record_type::text AS record_type, action::text AS action, "
                "supersedes_selection_id FROM release_selection "
                "WHERE subject_type = CAST('species_entry' AS submission_record_type) AND subject_id = ANY(:ids) "
                "ORDER BY id"
            ),
            {"ids": [r.id for r in group]},
        ).all()
        superseded = {r.supersedes_selection_id for r in rows if r.supersedes_selection_id is not None}
        standing: dict[tuple, list[str]] = defaultdict(list)
        for r in rows:
            if r.id not in superseded and r.action != "withdraw":
                standing[(r.dataset_release_id, r.record_type)].append(r.public_ref)
        doubled = {key: refs for key, refs in standing.items() if len(refs) > 1}
        if doubled:
            raise BlockedMerge(
                "merging these species entries would leave one subject with two standing release selections "
                f"({'; '.join(', '.join(refs) for refs in doubled.values())}); a curator withdraws or supersedes one "
                "first. Entries: " + ", ".join(r.public_ref for r in group)
            )

    def _merge_entry(self, loser: int, survivor: int) -> None:
        self.s.execute(
            text("UPDATE species_entry SET merged_into_species_entry_id = :s WHERE id = :l"), {"s": survivor, "l": loser}
        )
        for table, column in self.cat.foreign_keys("species_entry"):
            if (table, column) in _SPECIAL_COLUMNS or (table, column) in _STAYS_ON_MERGED_ROW:
                continue
            self._move(table, column, loser, survivor, entry=True)

    # -- moving one foreign key -------------------------------------------

    def _move(self, table: str, column: str, loser: int, survivor: int, *, entry: bool = False) -> None:
        """Move every row of ``table`` that names ``loser`` to ``survivor``, except what cannot move.

        A row the survivor already has an equivalent of (a unique key would be violated), or one a guard refuses to
        let a declared repair change (a primary-key column under an approved record), stays on the kept row and is
        listed; it is not forced.
        """
        count = self.s.scalar(text(f"SELECT count(*) FROM {table} WHERE {column} = :l"), {"l": loser})
        if not count:
            return
        if table == "conformer_group":
            self._clear_colliding_group_labels(loser, survivor)
        collisions = self._collision_predicate(table, column)
        if entry:
            self._note_dependents(table, column, loser)
        self.repairs.ensure(table)
        try:
            with self.s.begin_nested():
                moved = self.s.execute(
                    text(f"UPDATE {table} AS t SET {column} = :s WHERE t.{column} = :l {collisions}"),
                    {"s": survivor, "l": loser},
                ).rowcount
        except DBAPIError as exc:
            state = getattr(exc.orig, "sqlstate", None)
            if state == "23505":
                # A unique key the collision predicate did not know about: not a guard, and the whole move is undone.
                raise BlockedMerge(
                    f"{table}.{column}: moving rows of a merged-away row onto the surviving one violates a unique key "
                    f"({exc.orig}); a curator decides which stands"
                ) from exc
            if state not in _GUARD_SQLSTATES:
                raise
            logger.info("%s.%s: left on the merged row (an accepted record guards it)", table, column)
            moved = 0
            guarded = True
        else:
            guarded = False
        self.report.rows_repointed += moved or 0
        left = count - (moved or 0)
        if left and not guarded:
            # What did not move collided with a row the survivor already has. Two rows for one thing would both be read
            # as live, so a curator picks one.
            raise BlockedMerge(
                f"{table}.{column}: {left} row(s) of a merged-away row duplicate rows the surviving one already has "
                f"({', '.join(self._colliding_pairs(table, column, loser, survivor))}); a curator decides which stands"
            )
        if left:
            self.report.left_on_merged_rows.append((table, column, left))

    def _colliding_pairs(self, table: str, column: str, loser: int, survivor: int) -> list[str]:
        """``id`` pairs (``loser row / survivor row``) of the rows that collided, for the operator's list."""
        pairs: list[str] = []
        for condition in self._collision_conditions(table, column):
            for row in self.s.execute(
                text(
                    f"SELECT to_jsonb(t) ->> 'id' AS t_id FROM {table} t WHERE t.{column} = :l AND {condition}"
                ),
                {"s": survivor, "l": loser},
            ):
                pairs.append(f"{table} {row.t_id}")
        return pairs[:20] or [table]

    def _collision_conditions(self, table: str, column: str) -> list[str]:
        """One SQL condition per unique key holding ``column``: true when the row ``t`` would collide with a row ``b``
        of the survivor (``b.<column> = :s``) once moved. Partial predicates and nulls-not-distinct are honoured; the
        key and the predicate are evaluated per row through ``ctid``, so an expression key works the same as a column.

        :raises BlockedMerge: When ``column`` occurs inside an expression key, which this cannot compare.
        """

        def value(key: str, alias: str) -> str:
            return f"(SELECT {key} FROM {table} x WHERE x.ctid = {alias}.ctid)"

        def holds(unique: _Unique, alias: str) -> str:
            if unique.predicate is None:
                return "true"
            return f"EXISTS (SELECT 1 FROM {table} x WHERE x.ctid = {alias}.ctid AND ({unique.predicate}))"

        conditions = []
        for unique in self.cat.uniques(table):
            if column not in unique.keys:
                if any(re.search(rf"\b{re.escape(column)}\b", key) for key in unique.keys):
                    raise BlockedMerge(
                        f"{table}: a unique expression key ({', '.join(unique.keys)}) reads {column}; this step cannot "
                        "tell whether moving it collides, so a curator checks the rows first"
                    )
                continue
            equal = " AND ".join(
                f"{value(k, 'b')} IS NOT DISTINCT FROM {value(k, 't')}"
                if unique.nulls_not_distinct
                else f"{value(k, 'b')} = {value(k, 't')}"
                for k in unique.keys
                if k != column
            ) or "true"
            conditions.append(
                f"({holds(unique, 't')} AND EXISTS (SELECT 1 FROM {table} b WHERE b.{column} = :s AND {holds(unique, 'b')} "
                f"AND {equal}))"
            )
        return conditions

    def _collision_predicate(self, table: str, column: str) -> str:
        """``AND NOT (...)`` clauses keeping a move from violating a unique key the survivor already holds."""
        return " ".join(f"AND NOT {condition}" for condition in self._collision_conditions(table, column))

    def _clear_colliding_group_labels(self, loser: int, survivor: int) -> None:
        cleared = self.s.execute(
            text(
                "UPDATE conformer_group SET label = NULL WHERE species_entry_id = :l "
                "AND label IN (SELECT label FROM conformer_group WHERE species_entry_id = :s)"
            ),
            {"l": loser, "s": survivor},
        ).rowcount
        self.report.conformer_group_labels_cleared += cleared or 0

    def _note_dependents(self, table: str, column: str, loser: int) -> None:
        if table == "network_state_participant":
            self.touched_states.update(
                self.s.execute(
                    text("SELECT state_id FROM network_state_participant WHERE species_entry_id = :l"), {"l": loser}
                ).scalars()
            )
        if table == "structure_determination":
            self.touched_determinations.update(
                self.s.execute(text("SELECT id FROM structure_determination WHERE species_entry_id = :l"), {"l": loser}).scalars()
            )

    # -- hashes that cover a re-pointed id ---------------------------------

    def rehash_dependents(self) -> None:
        self._rehash_structure_determinations()
        self._rehash_network_states()

    def _rehash_structure_determinations(self) -> None:
        if not self.touched_determinations:
            return
        rows = self.s.execute(
            text(
                "SELECT id, species_entry_id, transition_state_entry_id, conformer_observation_id, target_kind::text AS tk, "
                "literature_id, workflow_tool_release_id, determination_key, identity_hash FROM structure_determination "
                "WHERE id = ANY(:ids)"
            ),
            {"ids": sorted(self.touched_determinations)},
        ).all()
        for row in rows:
            digest = hashlib.sha256(
                json.dumps(
                    {
                        "version": _STRUCTURE_DETERMINATION_IDENTITY_VERSION,
                        "species_entry_id": row.species_entry_id,
                        "transition_state_entry_id": row.transition_state_entry_id,
                        "conformer_observation_id": row.conformer_observation_id if row.tk == "conformer_basin" else None,
                        "literature_id": row.literature_id,
                        "workflow_tool_release_id": row.workflow_tool_release_id,
                        "determination_key": row.determination_key,
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest()
            if digest == row.identity_hash:
                continue
            self.repairs.ensure("structure_determination")
            try:
                with self.s.begin_nested():
                    self.s.execute(
                        text("UPDATE structure_determination SET identity_hash = :h WHERE id = :i"),
                        {"h": digest, "i": row.id},
                    )
            except DBAPIError:
                self.report.left_on_merged_rows.append(("structure_determination", "identity_hash", 1))

    def _rehash_network_states(self) -> None:
        for state_id in sorted(self.touched_states):
            participants = [
                [r.species_entry_id, r.stoichiometry]
                for r in self.s.execute(
                    text("SELECT species_entry_id, stoichiometry FROM network_state_participant WHERE state_id = :s"),
                    {"s": state_id},
                )
            ]
            digest = hashlib.sha256(json.dumps(sorted(participants), separators=(",", ":")).encode("utf-8")).hexdigest()
            self.repairs.ensure("network_state")
            try:
                with self.s.begin_nested():
                    self.s.execute(
                        text("UPDATE network_state SET composition_hash = :h WHERE id = :s AND composition_hash <> :h"),
                        {"h": digest, "s": state_id},
                    )
            except DBAPIError:
                # Another state of the same network already has this composition; both keep what they have.
                self.report.left_on_merged_rows.append(("network_state", "composition_hash", 1))

    # -- reviews -----------------------------------------------------------

    def reset_survivor_reviews(self, survivors: set[int]) -> None:
        """The survivor now holds results its review never saw: withdraw the review, with an event.

        Only the survivor's own review changes. A merged-away row's reviews stay on it untouched.
        """
        for entry_id in sorted(survivors):
            row = self.s.execute(
                text(
                    "SELECT id, status::text AS status FROM record_review "
                    "WHERE record_type = CAST('species_entry' AS submission_record_type) AND record_id = :i FOR UPDATE"
                ),
                {"i": entry_id},
            ).first()
            if row is None or row.status == "not_reviewed":
                continue
            self.s.execute(
                text(
                    "UPDATE record_review SET status = CAST('not_reviewed' AS record_review_status), "
                    "reviewed_by = NULL, reviewed_at = NULL WHERE id = :id"
                ),
                {"id": row.id},
            )
            self.s.execute(
                text(
                    "INSERT INTO record_review_event (record_review_id, event_kind, from_status, to_status, reason, details_json) "
                    "VALUES (:rid, CAST('status_change' AS record_review_event_kind), CAST(:from AS record_review_status), "
                    "CAST('not_reviewed' AS record_review_status), :reason, CAST(:details AS jsonb))"
                ),
                {
                    "rid": row.id,
                    "from": row.status,
                    "reason": (
                        "Species entries that differed only by resonance drawing were merged into this one; the review "
                        "of the entry before the merge no longer applies."
                    ),
                    "details": json.dumps({"cause": "species_entry_merged"}),
                },
            )
            self.report.entries_review_reset += 1
