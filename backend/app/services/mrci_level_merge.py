"""Merge the levels of theory that differ only in how an MRCI method is spelled.

Used by the ``mrci_davidson_levels`` revision and by ``scripts/ops/mrci_level_merge_preflight.py``. The spellings below
are a copy kept here, not read from ``tckdb_schemas.method_names``, so the groups this finds do not change when that
table does; a test holds the copy equal to the key as it stands. Every other part of a level's identity is hashed by
the application's own formula (``calculation_resolution._level_of_theory_hash``), the one the upload path writes with.

The spellings group within the level-of-theory model: ``MRCISD`` is ``MRCI``, the Davidson correction is written
``+Q``, ``(Q)``, ``+Q(Davidson)`` or ``+Davidson``, and ``MRCI-F12`` is its own method. Whitespace is not significant.
Grouping them says nothing about two programs printing the same number for one spelling; the program is on the
calculation, not on the level.

A group is the live levels of one identity once the spellings are one method. Its *holder* is the level that holds the
group's hash, or the oldest when none does (the oldest then takes the hash). The others are merged into it the way
``scripts/ops/merge_duplicate_levels_of_theory.py`` merges: their references move to the holder, a
``level_of_theory_merge`` row records each, and the rows stay, so a public ref that was frozen into a release still
resolves. A level that is alone in its group and holds another hash takes the group's hash, so a deposit of any
spelling finds it.

References moved: ``calculation.lot_id``, ``thermo`` / ``statmech`` / ``kinetics.energy_level_of_theory_id``,
``energy_correction_scheme`` (both levels), ``frequency_scale_factor`` and ``composite_scheme_term_input``. A
calculation, thermo, statmech or kinetics record that is accepted science moves under a declared repair (one
``accepted_science_repair`` row per table). Merges already recorded onto a merged level are re-aimed at the holder.

A declared composite scheme's ``definition_hash`` is taken over the ``lot_hash`` of each input level, so rehashing or
merging a level a scheme cites makes the stored hash stale. After the groups, each such scheme is reunited with the
scheme its re-derived hash names by the pass of ``scripts/ops/merge_duplicate_levels_of_theory.py`` (a new scheme and
declared level where none exists, the stale declared level merged into it, the old scheme row kept). That pass refuses
a scheme whose declared level cannot be merged (accepted science on it, other references), and the merge reports it.

A group is not merged, and is listed in ``problems`` by public ref, when a merged level is cited by a composite scheme's
geometry or binding (a reference this module does not move), when moving a scheme or scale factor would repeat one the
holder already has, when a reference to a level comes from a table this module does not know, or when the hash the group
needs is held by another level.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import sqlalchemy as sa
from sqlalchemy.orm import Session

_DAVIDSON = "mrci+davidson"
_F12_DAVIDSON = "mrci-f12+davidson"

#: Every spelling (lower-case, no whitespace) and the method the hash is taken over for it.
_CANONICAL: dict[str, str] = {
    "mrci": "mrci",
    "mrcisd": "mrci",
    "mrci+q": _DAVIDSON,
    "mrci+davidson": _DAVIDSON,
    "mrci(q)": _DAVIDSON,
    "mrci+q(davidson)": _DAVIDSON,
    "mrcisd+q": _DAVIDSON,
    "mrcisd+davidson": _DAVIDSON,
    "mrcisd(q)": _DAVIDSON,
    "mrcisd+q(davidson)": _DAVIDSON,
    "mrci-f12": "mrci-f12",
    "mrci-f12+q": _F12_DAVIDSON,
    "mrci-f12+davidson": _F12_DAVIDSON,
    "mrci-f12(q)": _F12_DAVIDSON,
    "mrci-f12+q(davidson)": _F12_DAVIDSON,
}
SPELLINGS: frozenset[str] = frozenset(_CANONICAL)
#: The methods the hash is taken over.
CANONICAL_KEYS: frozenset[str] = frozenset(_CANONICAL.values())

#: ``(table, column, record type)``: the references moved. The record type is the accepted-science record type of the
#: table when it has one.
_MOVED: tuple[tuple[str, str, str | None], ...] = (
    ("calculation", "lot_id", "calculation"),
    ("thermo", "energy_level_of_theory_id", "thermo"),
    ("statmech", "energy_level_of_theory_id", "statmech"),
    ("kinetics", "energy_level_of_theory_id", "kinetics"),
    ("energy_correction_scheme", "level_of_theory_id", None),
    ("energy_correction_scheme", "frequency_level_of_theory_id", None),
    ("frequency_scale_factor", "level_of_theory_id", None),
    ("composite_scheme_term_input", "level_of_theory_id", None),
)
_MERGE_TABLE = "level_of_theory_merge"
_GENERIC_MERGE = Path(__file__).resolve().parents[2] / "scripts" / "ops" / "merge_duplicate_levels_of_theory.py"

#: Identity columns, and the ones of them that are enums (read as text).
_COLUMNS = (
    "method",
    "basis",
    "aux_basis",
    "cabs_basis",
    "dispersion",
    "solvent",
    "solvent_model",
    "spin_treatment",
    "core_treatment",
    "relativistic_hamiltonian",
    "pno_truncation",
    "ri_approximation",
)
_ENUM_COLUMNS = frozenset(
    {"spin_treatment", "core_treatment", "relativistic_hamiltonian", "pno_truncation", "ri_approximation"}
)

_REASON = (
    "Levels of theory that spell an MRCI method differently ({revision}). {table}.{column} moves "
    "from a merged level to the level it is merged into; the method named is the same."
)
_UNIQUE_VIOLATION = "23505"


@dataclass(frozen=True)
class _Level:
    id: int
    public_ref: str
    lot_hash: str
    label: str
    identity_hash: str


@dataclass
class MergeReport:
    """What the merge did, or in a dry run would do.

    :ivar examined: Live levels spelled as one of :data:`SPELLINGS`.
    :ivar merges: ``"<merged ref> (<label>) -> <holder ref> (<label>)"`` per merged level.
    :ivar rehashed: ``"<ref> (<label>)"`` per level given its group's hash.
    :ivar moved: References moved, by ``table.column``.
    :ivar repaired: Tables whose accepted rows move under a declared repair.
    :ivar schemes_reunited: Declared composite schemes that cited a changed level and were reunited.
    :ivar problems: One line per group or scheme that is not merged, naming levels by public ref.
    """

    examined: int = 0
    merges: list[str] = field(default_factory=list)
    rehashed: list[str] = field(default_factory=list)
    moved: dict[str, int] = field(default_factory=dict)
    repaired: list[str] = field(default_factory=list)
    schemes_reunited: int = 0
    problems: list[str] = field(default_factory=list)

    def absorb(self, part: MergeReport) -> None:
        self.merges += part.merges
        self.rehashed += part.rehashed
        self.repaired += part.repaired
        for key, count in part.moved.items():
            self.moved[key] = self.moved.get(key, 0) + count

    def summary(self) -> str:
        moved = ", ".join(f"{key}={count}" for key, count in sorted(self.moved.items())) or "none"
        return (
            f"{self.examined} level(s) read, {len(self.merges)} merged, {len(self.rehashed)} given their group's hash, "
            f"references moved: {moved}, tables repaired: {sorted(self.repaired) or 'none'}, "
            f"{self.schemes_reunited} composite scheme(s) reunited, {len(self.problems)} problem(s)"
        )


class _GroupNotMerged(Exception):
    """Rolls back one group's savepoint."""


def _compact(method: str) -> str:
    return re.sub(r"\s+", "", method.lower())


def _label(row) -> str:
    parts = [f"method={row['method']!r}", f"basis={row['basis']!r}"]
    parts += [f"{column}={row[column]!r}" for column in _COLUMNS[2:] if row[column] is not None]
    return " ".join(parts)


def _identity_hash(row) -> str:
    from tckdb_schemas.fragments.refs import LevelOfTheoryRef

    from app.services.calculation_resolution import _level_of_theory_hash

    fields = {column: row[column] for column in _COLUMNS if column != "method"}
    return _level_of_theory_hash(LevelOfTheoryRef(method=_CANONICAL[_compact(row["method"])], **fields))


def _live_levels(bind) -> list[_Level]:
    columns = ", ".join(f"{c}::text AS {c}" if c in _ENUM_COLUMNS else c for c in _COLUMNS)
    rows = (
        bind.execute(
            sa.text(
                f"SELECT id, public_ref, lot_hash, {columns} FROM level_of_theory l "
                "WHERE regexp_replace(lower(method), '\\s+', '', 'g') = ANY(:spellings) "
                f"AND NOT EXISTS (SELECT 1 FROM {_MERGE_TABLE} m WHERE m.merged_lot_id = l.id) "
                "ORDER BY created_at, id"
            ),
            {"spellings": sorted(SPELLINGS)},
        )
        .mappings()
        .all()
    )
    return [
        _Level(row["id"], row["public_ref"], row["lot_hash"].strip(), _label(row), _identity_hash(row)) for row in rows
    ]


def _unmoved_references(bind) -> list[tuple[str, str]]:
    """Every column that references ``level_of_theory`` and is neither moved nor a merge row, from the catalogue."""
    rows = bind.execute(
        sa.text(
            "SELECT c.conrelid::regclass::text, a.attname FROM pg_constraint c "
            "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey) "
            "WHERE c.contype = 'f' AND c.confrelid = 'public.level_of_theory'::regclass "
            "ORDER BY 1, 2"
        )
    ).all()
    handled = {(table, column) for table, column, _ in _MOVED}
    handled |= {(_MERGE_TABLE, "merged_lot_id"), (_MERGE_TABLE, "into_lot_id")}
    return [(table, column) for table, column in rows if (table, column) not in handled]


def _refs(levels: list[_Level]) -> str:
    return ", ".join(level.public_ref for level in levels)


def _declare_repair(bind, table: str, column: str, revision: str) -> None:
    bind.execute(
        sa.text(
            "INSERT INTO accepted_science_repair (target_table, declared_columns, alembic_revision, reason) "
            "VALUES (:table, ARRAY[:column]::text[], :revision, :reason)"
        ),
        {
            "table": table,
            "column": column,
            "revision": revision,
            "reason": _REASON.format(revision=revision, table=table, column=column),
        },
    )


def _merge_group(
    bind,
    holder: _Level,
    losers: list[_Level],
    revision: str,
    declared: set[str],
    unmoved: list[tuple[str, str]],
    part: MergeReport,
) -> None:
    """Move the losers' references to the holder and record the merges.

    :raises _GroupNotMerged: after adding the reason to ``part.problems``; the caller rolls the group back.
    """
    ids = [level.id for level in losers]
    for table, column in unmoved:
        if bind.scalar(sa.text(f"SELECT count(*) FROM {table} WHERE {column} = ANY(:ids)"), {"ids": ids}):
            part.problems.append(
                f"{_refs(losers)} (holder {holder.public_ref}) cited by {table}.{column}, which this merge does not move"
            )
            raise _GroupNotMerged
    for table, column, record_type in _MOVED:
        if record_type is not None and table not in declared:
            accepted = bind.scalar(
                sa.text(
                    f"SELECT count(*) FROM {table} t WHERE t.{column} = ANY(:ids) "
                    f"AND tckdb_record_is_accepted('{record_type}'::submission_record_type, t.id)"
                ),
                {"ids": ids},
            )
            if accepted:
                _declare_repair(bind, table, column, revision)
                declared.add(table)
                part.repaired.append(table)
        try:
            with bind.begin_nested():
                moved = bind.execute(
                    sa.text(f"UPDATE {table} SET {column} = :holder WHERE {column} = ANY(:ids)"),
                    {"holder": holder.id, "ids": ids},
                ).rowcount
        except sa.exc.IntegrityError as error:
            if getattr(error.orig, "sqlstate", None) != _UNIQUE_VIOLATION:
                raise
            part.problems.append(
                f"{_refs(losers)}: moving {table}.{column} to {holder.public_ref} would repeat a row the holder already has"
            )
            raise _GroupNotMerged from error
        if moved:
            part.moved[f"{table}.{column}"] = part.moved.get(f"{table}.{column}", 0) + moved
    bind.execute(
        sa.text(f"UPDATE {_MERGE_TABLE} SET into_lot_id = :holder WHERE into_lot_id = ANY(:ids)"),
        {"holder": holder.id, "ids": ids},
    )
    for loser in losers:
        bind.execute(
            sa.text(f"INSERT INTO {_MERGE_TABLE} (merged_lot_id, into_lot_id) VALUES (:merged, :holder)"),
            {"merged": loser.id, "holder": holder.id},
        )
        part.merges.append(f"{loser.public_ref} ({loser.label}) -> {holder.public_ref} ({holder.label})")


def _hash_holder_outside(bind, identity_hash: str, spelled: list[int]) -> tuple[str, str | None] | None:
    """``(public ref, ref it is merged into or None)`` of the level that holds ``identity_hash`` and is not a live spelling."""
    row = bind.execute(
        sa.text(
            "SELECT l.public_ref, kept.public_ref FROM level_of_theory l "
            f"LEFT JOIN {_MERGE_TABLE} m ON m.merged_lot_id = l.id "
            "LEFT JOIN level_of_theory kept ON kept.id = m.into_lot_id "
            "WHERE l.lot_hash = :h AND l.id <> ALL(:ids)"
        ),
        {"h": identity_hash, "ids": spelled},
    ).first()
    return None if row is None else (row[0], row[1])


def _generic_merge():
    """The operator script that merges levels of theory, loaded by path (it is not a package)."""
    name = "merge_duplicate_levels_of_theory"
    module = sys.modules.get(name)
    if module is None:
        spec = importlib.util.spec_from_file_location(name, _GENERIC_MERGE)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return module


def _reunite_schemes(bind, changed: list[int], report: MergeReport) -> None:
    """Reunite every declared scheme that cites a level this run rehashed or merged into.

    The scheme and level its re-derived hash names are got or created, and the stale declared level is merged into the
    new one, by the pass the generic merge script uses. A scheme that cannot be reunited is listed in
    ``report.problems`` and nothing is created for it.
    """
    generic = _generic_merge()
    with Session(bind=bind, join_transaction_mode="create_savepoint") as session:
        schema = generic.read_schema(session)
        if ("level_of_theory_composite", "level_of_theory_id") not in schema.lot_references:
            return
        stale = set(
            session.scalars(
                sa.text(
                    "SELECT DISTINCT c.level_of_theory_id FROM level_of_theory_composite c "
                    "JOIN composite_scheme_term t ON t.scheme_id = c.scheme_id "
                    "JOIN composite_scheme_term_input i ON i.term_id = t.id "
                    "WHERE c.binding_source = 'declared' AND i.level_of_theory_id = ANY(:ids)"
                ),
                {"ids": changed},
            )
        )
        reunited, blocked = generic.reunite_declared_schemes(session, schema, citing=changed)
        for ref, why in blocked:
            report.problems.append(
                f"{ref}: a composite scheme cites a level this merge changes, and this declared level cannot be merged "
                f"into the one the re-derived scheme names ({why})"
            )
        if reunited:
            plan = generic.build_plan(session, schema)
            plan.groups = [
                group
                for group in plan.groups
                if group.holder is not None
                and ({group.holder.row_id} | {d.row.row_id for d in group.duplicates}) & stale
            ]
            result = generic.commit_groups(session, plan)
            for group, _moved in result.merged:
                for duplicate in group.duplicates:
                    report.merges.append(
                        f"{duplicate.row.public_ref} ({duplicate.row.label}) -> "
                        f"{group.holder.public_ref} ({group.holder.label})"
                    )
            for group, why in result.kept:
                report.problems.append(
                    f"{group.holder.public_ref}: a declared composite scheme level is not merged into it ({why})"
                )
        report.schemes_reunited = reunited
        session.commit()


def merge_mrci_levels(bind, *, revision: str, apply: bool) -> MergeReport:
    """Merge the levels that spell an MRCI method differently, or report what would be.

    :param bind: A connection inside a transaction.
    :param revision: Named in the repair reason of accepted rows that move.
    :param apply: ``False`` rolls every change back and only reports.
    :returns: The report; ``problems`` is empty when everything found has been (or would be) merged. A group listed
        in ``problems`` is left as it was; the caller of an applied merge raises to undo the others.
    """
    report = MergeReport()
    outer = bind.begin_nested()
    try:
        levels = _live_levels(bind)
        report.examined = len(levels)
        groups: dict[str, list[_Level]] = {}
        for level in levels:
            groups.setdefault(level.identity_hash, []).append(level)
        unmoved = _unmoved_references(bind)
        spelled = sorted(level.id for level in levels)
        declared: set[str] = set()
        changed: list[int] = []
        for identity_hash, members in groups.items():
            holder = next((m for m in members if m.lot_hash == identity_hash), members[0])
            losers = [m for m in members if m is not holder]
            outside = _hash_holder_outside(bind, identity_hash, spelled)
            if outside is not None:
                ref, merged_into = outside
                held = (
                    f"{ref}, which is already merged into {merged_into} and keeps its hash"
                    if merged_into is not None
                    else f"{ref}, which is not spelled as MRCI"
                )
                report.problems.append(f"{_refs(members)}: the hash of this level of theory is held by {held}")
                continue
            part = MergeReport()
            try:
                with bind.begin_nested():
                    if holder.lot_hash != identity_hash:
                        bind.execute(
                            sa.text("UPDATE level_of_theory SET lot_hash = :h WHERE id = :id"),
                            {"h": identity_hash, "id": holder.id},
                        )
                        part.rehashed.append(f"{holder.public_ref} ({holder.label})")
                    if losers:
                        _merge_group(bind, holder, losers, revision, declared, unmoved, part)
            except _GroupNotMerged:
                report.problems += part.problems
                # The group's savepoint took its repair declaration with it.
                declared -= set(part.repaired)
                continue
            report.absorb(part)
            if part.rehashed or part.merges:
                changed.append(holder.id)
        if changed:
            _reunite_schemes(bind, changed, report)
    except BaseException:
        outer.rollback()
        raise
    if apply:
        outer.commit()
    else:
        outer.rollback()
    return report
