"""Merge the levels of theory that differ only in how the Davidson-corrected MRCI method is spelled.

Used by the ``mrci_davidson_levels`` revision and by ``scripts/ops/mrci_level_merge_preflight.py``. The spellings below
are a copy kept here, not read from ``tckdb_schemas.method_names``, so the groups this finds do not change when that
table does. Every other part of a level's identity is hashed by the application's own formula
(``calculation_resolution._level_of_theory_hash``), the one the upload path writes with.

A group is the live levels of one identity once the four spellings are one method. Its *holder* is the level that holds
the group's hash, or the oldest when none does (the oldest then takes the hash). The others are merged into it the way
``scripts/ops/merge_duplicate_levels_of_theory.py`` merges: their references move to the holder, a
``level_of_theory_merge`` row records each, and the rows stay, so a public ref that was frozen into a release still
resolves. A level that is alone in its group and holds another hash takes the group's hash, so a deposit of any
spelling finds it.

References moved: ``calculation.lot_id``, ``thermo`` / ``statmech`` / ``kinetics.energy_level_of_theory_id``,
``energy_correction_scheme`` (both levels) and ``frequency_scale_factor``. A calculation, thermo, statmech or kinetics
record that is accepted science moves under a declared repair (one ``accepted_science_repair`` row per table).
Merges already recorded onto a merged level are re-aimed at the holder.

A group is not merged, and is listed in ``problems`` by public ref, when a merged level is cited by a composite scheme
or its binding (a reference this module does not move), when moving a scheme or scale factor would repeat one the holder
already has, when a reference to a level comes from a table this module does not know, or when the hash the group
needs is held by a level outside the four spellings.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import sqlalchemy as sa

#: The method spellings that are one method (lower-case, trimmed).
SPELLINGS: frozenset[str] = frozenset({"mrci+q", "mrci+davidson", "mrci(q)", "mrci+q(davidson)"})
#: The spelling the hash is taken over.
CANONICAL_METHOD = "mrci+davidson"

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
)
_MERGE_TABLE = "level_of_theory_merge"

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
    "Levels of theory that spell the Davidson-corrected MRCI method differently ({revision}). {table}.{column} moves "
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
    :ivar problems: One line per group that is not merged, naming levels by public ref.
    """

    examined: int = 0
    merges: list[str] = field(default_factory=list)
    rehashed: list[str] = field(default_factory=list)
    moved: dict[str, int] = field(default_factory=dict)
    repaired: list[str] = field(default_factory=list)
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
            f"{len(self.problems)} group(s) not merged"
        )


class _GroupNotMerged(Exception):
    """Rolls back one group's savepoint."""


def _label(row) -> str:
    parts = [f"method={row['method']!r}", f"basis={row['basis']!r}"]
    parts += [f"{column}={row[column]!r}" for column in _COLUMNS[2:] if row[column] is not None]
    return " ".join(parts)


def _identity_hash(row) -> str:
    from tckdb_schemas.fragments.refs import LevelOfTheoryRef

    from app.services.calculation_resolution import _level_of_theory_hash

    fields = {column: row[column] for column in _COLUMNS if column != "method"}
    return _level_of_theory_hash(LevelOfTheoryRef(method=CANONICAL_METHOD, **fields))


def _live_levels(bind) -> list[_Level]:
    columns = ", ".join(f"{c}::text AS {c}" if c in _ENUM_COLUMNS else c for c in _COLUMNS)
    rows = (
        bind.execute(
            sa.text(
                f"SELECT id, public_ref, lot_hash, {columns} FROM level_of_theory l "
                "WHERE lower(btrim(method)) = ANY(:spellings) "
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


def merge_mrci_levels(bind, *, revision: str, apply: bool) -> MergeReport:
    """Merge the levels that spell the Davidson-corrected MRCI method differently, or report what would be.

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
        for identity_hash, members in groups.items():
            holder = next((m for m in members if m.lot_hash == identity_hash), members[0])
            losers = [m for m in members if m is not holder]
            outside = bind.scalar(
                sa.text("SELECT public_ref FROM level_of_theory WHERE lot_hash = :h AND id <> ALL(:ids)"),
                {"h": identity_hash, "ids": spelled},
            )
            if outside is not None:
                report.problems.append(
                    f"{_refs(members)}: the hash of this level of theory is held by {outside}, which is not spelled as MRCI"
                )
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
    except BaseException:
        outer.rollback()
        raise
    if apply:
        outer.commit()
    else:
        outer.rollback()
    return report
