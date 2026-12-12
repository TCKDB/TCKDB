"""What an approved product record rests on.

A thermo, statmech, kinetics, transport or network solve record is refused
approval unless every required source it rests on is approved at that moment
(sources in the same act are approved first). :data:`SOURCE_EDGES` is the one table
of the sources that gate or are shown: each edge names the product record type, the source record
type, the columns that join them and, for a link carrying a role, the roles that
gate. A source is ``required`` (an approval waits for it) or an ``identity``
(shown, never gating).

Required sources are the calculations a record cites in a role the trust rubric
or the evidence basis reads, a statmech it cites, the transition-state entry it
is of, and, for a kinetics record bridged to a network fit, the solve behind the
fit. A network solve also requires the high-pressure-limit kinetics its channel
treatments cite. The inputs of a composite calculation do not gate, and neither
do the ``imported`` links of a thermo or statmech record. The transport records a
solve cites for its species are identities: shown, never gating, because a
library value is a record that can never be approved. A source that can never be
approved, such as a reference-only statmech or a reported network solve, leaves the
record resting on it unapproved. Records that rest on each other in a cycle are all
refused, each naming the other as an unapproved source. A source that is rejected or deprecated withdraws the records that
rest on it directly; the records resting on those are not withdrawn with them.

:func:`required_sources` reads every edge of a batch in one statement, and :func:`rests_on`
counts the sources of a page of one product type by review status.
:func:`dependency_depth` orders a batch so that a source is approved before the
record resting on it.

A deferred database trigger, generated from the required edges by :func:`approval_sources_ddl`, refuses the same
approvals at commit for a writer that bypasses the service.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import and_, literal_column, or_, select, table, text
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import quoted_name

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from app.db.models.record_review import RecordReview
from app.services.evidence_basis_recheck import CALCULATION_LINKS, CalculationLink
from app.services.record_refs import resolve_record_public_refs
from app.services.trust.evaluator import (
    KINETICS_REQUIRED_SOURCE_ROLES,
    STATMECH_REQUIRED_SOURCE_ROLES,
    THERMO_REQUIRED_SOURCE_ROLES,
)

T = SubmissionRecordType

Key = tuple[SubmissionRecordType, int]
Source = tuple[SubmissionRecordType, int, str]
EdgeKind = Literal["required", "identity"]

_IMPORTED = "imported"


@dataclass(frozen=True)
class SourceEdge:
    """One way a product record rests on another record.

    ``role`` is the label a source of this edge is reported under, ``None`` when
    the link's own role column is the label. ``roles`` are the link roles that
    gate, ``None`` for every role. The edge is the rows of ``from_sql`` (a table, with its alias and joins) that
    pair ``product_col`` with ``source_col``, restricted by ``where``; ``label_sql`` is the role it reports.
    """

    product_type: SubmissionRecordType
    source_type: SubmissionRecordType
    name: str
    role: str | None
    roles: frozenset[str] | None
    kind: EdgeKind
    from_sql: str
    product_col: str
    source_col: str
    where: str = ""
    label_sql: str = "''"

    @property
    def sql(self) -> str:
        """``SELECT product id, source id, role`` for ``:ids`` of the product type."""
        return (
            f"SELECT {self.product_col}, {self.source_col}, {self.label_sql} FROM {self.from_sql} "
            f"WHERE {self.product_col} = ANY(:ids){self.and_where()}"
        )

    def and_where(self) -> str:
        return f" AND {self.where}" if self.where else ""

    @property
    def reverse_sql(self) -> str:
        """``SELECT product id, source id`` for the sources ``:ids`` of the source type."""
        return (
            f"SELECT {self.product_col}, {self.source_col} FROM {self.from_sql} "
            f"WHERE {self.source_col} = ANY(:ids){self.and_where()}"
        )


_THERMO_ROLES = frozenset(role.value for role in THERMO_REQUIRED_SOURCE_ROLES) | {"sp", "composite"}
_STATMECH_ROLES = frozenset(role.value for role in STATMECH_REQUIRED_SOURCE_ROLES) | {"sp", "composite", "scan"}
_KINETICS_ROLES = frozenset(role.value for role in KINETICS_REQUIRED_SOURCE_ROLES)
_TRANSPORT_ROLES = frozenset({"full_transport"})
_NETWORK_ROLES = frozenset({"well_energy", "barrier_energy", "well_freq", "barrier_freq"})

#: Roles that gate, per link table that carries a role column.
_LINK_ROLES: dict[str, frozenset[str]] = {
    "thermo_source_calculation": _THERMO_ROLES,
    "statmech_source_calculation": _STATMECH_ROLES,
    "kinetics_source_calculation": _KINETICS_ROLES,
    "transport_source_calculation": _TRANSPORT_ROLES,
    "network_solve_source_calculation": _NETWORK_ROLES,
}

#: The label of a calculation link that carries no role column.
_LINK_LABELS: dict[str, str] = {
    "network_solve_state_energy": "state_energy",
    "network_solve_state_energy_source": "state_energy_source",
    "network_solve_channel_barrier": "channel_barrier",
}


def _in(roles: Iterable[str]) -> str:
    return ", ".join(f"'{role}'" for role in sorted(roles))


def _calculation_edge(link: CalculationLink) -> SourceEdge:
    roles = _LINK_ROLES.get(link.table)
    label = _LINK_LABELS.get(link.table)
    where = f"l.{link.calculation_column} IS NOT NULL"
    if roles:
        where += f" AND l.role::text IN ({_in(roles)})"
    return SourceEdge(
        product_type=link.record_type,
        source_type=T.calculation,
        name=f"{link.table}.{link.calculation_column}",
        role=label,
        roles=roles,
        kind="required",
        from_sql=f"{link.table} l",
        product_col=f"l.{link.record_column}",
        source_col=f"l.{link.calculation_column}",
        where=where,
        label_sql=f"'{label}'" if label else "l.role::text",
    )


def _edge(
    product: SubmissionRecordType,
    source: SubmissionRecordType,
    name: str,
    label: str,
    from_sql: str,
    product_col: str,
    source_col: str,
    where: str = "",
    *,
    kind: EdgeKind = "required",
    roles: frozenset[str] | None = None,
) -> SourceEdge:
    return SourceEdge(
        product, source, name, label, roles, kind, from_sql, product_col, source_col, where, f"'{label}'"
    )


_KINETICS_LINK_ROLES = f"l.role::text IN ({_in(_KINETICS_ROLES)})"

_OTHER_EDGES: tuple[SourceEdge, ...] = (
    _edge(
        T.statmech,
        T.calculation,
        "statmech_torsion.source_scan_calculation_id",
        "torsion_scan",
        "statmech_torsion t",
        "t.statmech_id",
        "t.source_scan_calculation_id",
        "t.source_scan_calculation_id IS NOT NULL",
    ),
    _edge(
        T.thermo,
        T.statmech,
        "thermo.statmech_id",
        "statmech",
        "thermo t",
        "t.id",
        "t.statmech_id",
        "t.statmech_id IS NOT NULL",
    ),
    _edge(
        T.kinetics,
        T.statmech,
        "kinetics_interpretation_assignment.statmech_id",
        "interpretation_statmech",
        "kinetics_interpretation_assignment a",
        "a.kinetics_id",
        "a.statmech_id",
    ),
    _edge(
        T.kinetics,
        T.transition_state_entry,
        "kinetics_interpretation_assignment.transition_state_entry_id",
        "interpretation_transition_state",
        "kinetics_interpretation_assignment a",
        "a.kinetics_id",
        "a.transition_state_entry_id",
        "a.transition_state_entry_id IS NOT NULL",
    ),
    _edge(
        T.kinetics,
        T.transition_state_entry,
        "kinetics_determination.target_transition_state_entry_id",
        "determination_transition_state",
        "kinetics k JOIN kinetics_determination d ON d.id = k.determination_id",
        "k.id",
        "d.target_transition_state_entry_id",
        "d.target_transition_state_entry_id IS NOT NULL",
    ),
    _edge(
        T.kinetics,
        T.transition_state_entry,
        "kinetics_tunneling_application.transition_state_entry_id",
        "tunneling_transition_state",
        "kinetics_tunneling_application a",
        "a.kinetics_id",
        "a.transition_state_entry_id",
    ),
    _edge(
        T.kinetics,
        T.transition_state_entry,
        "calculation.transition_state_entry_id",
        "ts_calculation_transition_state",
        "kinetics_source_calculation l JOIN calculation c ON c.id = l.calculation_id",
        "l.kinetics_id",
        "c.transition_state_entry_id",
        f"{_KINETICS_LINK_ROLES} AND c.transition_state_entry_id IS NOT NULL",
        roles=_KINETICS_ROLES,
    ),
    _edge(
        T.statmech,
        T.transition_state_entry,
        "statmech.transition_state_entry_id",
        "transition_state",
        "statmech s",
        "s.id",
        "s.transition_state_entry_id",
        "s.transition_state_entry_id IS NOT NULL",
    ),
    _edge(
        T.network_solve,
        T.transition_state_entry,
        "network_solve_channel_barrier.transition_state_entry_id",
        "barrier_transition_state",
        "network_solve_channel_barrier b",
        "b.solve_id",
        "b.transition_state_entry_id",
    ),
    _edge(
        T.network_solve,
        T.kinetics,
        "network_solve_channel_treatment.high_pressure_kinetics_id",
        "high_pressure_kinetics",
        "network_solve_channel_treatment t",
        "t.solve_id",
        "t.high_pressure_kinetics_id",
        "t.high_pressure_kinetics_id IS NOT NULL",
    ),
    _edge(
        T.kinetics,
        T.network_solve,
        "kinetics.network_kinetics_id",
        "network_solve",
        "kinetics k JOIN network_kinetics nk ON nk.id = k.network_kinetics_id",
        "k.id",
        "nk.solve_id",
    ),
    _edge(T.thermo, T.species_entry, "thermo.species_entry_id", "species_entry", "thermo t", "t.id", "t.species_entry_id", kind="identity"),
    _edge(
        T.statmech,
        T.species_entry,
        "statmech.species_entry_id",
        "species_entry",
        "statmech s",
        "s.id",
        "s.species_entry_id",
        "s.species_entry_id IS NOT NULL",
        kind="identity",
    ),
    _edge(
        T.transport,
        T.species_entry,
        "transport.species_entry_id",
        "species_entry",
        "transport t",
        "t.id",
        "t.species_entry_id",
        kind="identity",
    ),
    _edge(
        T.network_solve,
        T.transport,
        "network_solve_transport.transport_id",
        "transport",
        "network_solve_transport t",
        "t.solve_id",
        "t.transport_id",
        kind="identity",
    ),
    _edge(
        T.thermo,
        T.conformer_group,
        "thermo.target_conformer_group_id",
        "conformer_group",
        "thermo t",
        "t.id",
        "t.target_conformer_group_id",
        "t.target_conformer_group_id IS NOT NULL",
        kind="identity",
    ),
    _edge(
        T.statmech,
        T.conformer_group,
        "statmech_model_declaration.conformer_group_id",
        "conformer_group",
        "statmech_model_declaration d",
        "d.statmech_id",
        "d.conformer_group_id",
        "d.conformer_group_id IS NOT NULL",
        kind="identity",
    ),
    _edge(
        T.statmech,
        T.conformer_group,
        "statmech_model_member.conformer_group_id",
        "conformer_group",
        "statmech_model_member m JOIN statmech_model_declaration d ON d.id = m.declaration_id",
        "d.statmech_id",
        "m.conformer_group_id",
        "m.conformer_group_id IS NOT NULL",
        kind="identity",
    ),
    _edge(
        T.kinetics,
        T.reaction_entry,
        "kinetics.reaction_entry_id",
        "reaction_entry",
        "kinetics k",
        "k.id",
        "k.reaction_entry_id",
        kind="identity",
    ),
    _edge(
        T.network_solve,
        T.network,
        "network_solve.network_id",
        "network",
        "network_solve s",
        "s.id",
        "s.network_id",
        kind="identity",
    ),
)

#: Every edge, calculation links first. The rule of what an approval waits for.
SOURCE_EDGES: tuple[SourceEdge, ...] = (*(_calculation_edge(link) for link in CALCULATION_LINKS), *_OTHER_EDGES)


_PRODUCTS = frozenset(edge.product_type for edge in SOURCE_EDGES if edge.kind == "required")

#: The review statuses of a withdrawn source.
WITHDRAWN_STATUSES = frozenset({RecordReviewStatus.rejected, RecordReviewStatus.deprecated})

#: The record types that rest on other records.
PRODUCT_TYPES = _PRODUCTS


def _union(product_types: Iterable[SubmissionRecordType]) -> Any:
    wanted = set(product_types)
    branches = [
        f"SELECT '{edge.product_type.value}' AS product_type, e.product_id, e.source_id, e.role, "
        f"'{edge.source_type.value}' AS source_type "
        f"FROM ({edge.sql.replace(':ids', f':ids_{edge.product_type.value}')}) AS e(product_id, source_id, role)"
        for edge in SOURCE_EDGES
        if edge.kind == "required" and edge.product_type in wanted
    ]
    return text(" UNION ".join(branches))


def required_sources(session: Session, keys: Iterable[Key]) -> dict[Key, set[Source]]:
    """Per product record of ``keys``, the ``(source type, source id, role)`` its approval waits for.

    One statement for the whole batch. A record that is not a product record, or
    that rests on nothing, is absent.
    """
    by_type: dict[SubmissionRecordType, list[int]] = defaultdict(list)
    for record_type, record_id in dict.fromkeys(keys):
        if record_type in _PRODUCTS:
            by_type[record_type].append(record_id)
    if not by_type:
        return {}
    session.flush()
    statement = _union(by_type)
    params = {f"ids_{record_type.value}": sorted(ids) for record_type, ids in by_type.items()}
    found: dict[Key, set[Source]] = defaultdict(set)
    for product_type, product_id, source_id, role, source_type in session.execute(statement, params):
        found[(SubmissionRecordType(product_type), product_id)].add((SubmissionRecordType(source_type), source_id, role))
    return dict(found)


def _rests_on_statement(product_type: SubmissionRecordType) -> Any:
    branches = [
        f"SELECT e.product_id, e.source_id, '{edge.source_type.value}', '{edge.kind}' "
        f"FROM ({edge.sql}) AS e(product_id, source_id, role)"
        for edge in SOURCE_EDGES
        if edge.product_type is product_type
    ]
    return text(
        f"WITH rests_on_edge(product_id, source_id, source_type, kind) AS ({' UNION '.join(branches)}) "
        "SELECT g.product_id, g.kind, COALESCE(rr.status::text, 'not_reviewed'), count(*) "
        "FROM rests_on_edge g LEFT JOIN record_review rr "
        "ON rr.record_type = CAST(g.source_type AS submission_record_type) AND rr.record_id = g.source_id "
        "GROUP BY g.product_id, g.kind, 3"
    )


def rests_on(
    session: Session, record_type: SubmissionRecordType, ids: Iterable[int]
) -> dict[int, dict[EdgeKind, dict[RecordReviewStatus, int]]]:
    """Per product record of ``ids``, how many sources it rests on hold each review status, by edge kind.

    One statement for the page, whatever its size. A source reached by several edges or roles counts once; a
    source with no review row is ``not_reviewed``. Refs are never read. A record with no required source has no
    ``required`` entry; a type that is not a product type, or no ids, runs no statement.
    """
    wanted = sorted(set(ids))
    if record_type not in _PRODUCTS or not wanted:
        return {}
    session.flush()
    found: dict[int, dict[EdgeKind, dict[RecordReviewStatus, int]]] = {}
    for product_id, kind, status, count in session.execute(_rests_on_statement(record_type), {"ids": wanted}):
        found.setdefault(product_id, {}).setdefault(kind, {})[RecordReviewStatus(status)] = count
    return found


def _required_edges(product_type: SubmissionRecordType) -> list[SourceEdge]:
    return [edge for edge in SOURCE_EDGES if edge.kind == "required" and edge.product_type is product_type]


def withdrawn_predicate(id_column: Any, record_type: SubmissionRecordType) -> Any:
    """A SQL condition true for the rows of ``record_type`` with a required source that is rejected or deprecated.

    ``id_column`` is the column holding the record id. One correlated ``EXISTS`` per required edge, generated from
    :data:`SOURCE_EDGES`; an identity edge never contributes. ``None`` for a type that is not a product type.
    """
    clauses = []
    for edge in _required_edges(record_type):
        # One FROM element holding the whole join, so the planner linter sees no cartesian product.
        joined = (
            f"{edge.from_sql} JOIN record_review rr ON rr.record_type = CAST('{edge.source_type.value}' AS submission_record_type) "
            f"AND rr.record_id = {edge.source_col} AND rr.status IN ({_WITHDRAWN_STATUS_SQL})"
        )
        conditions = [literal_column(edge.product_col) == id_column]
        if edge.where:
            conditions.append(text(edge.where))
        clauses.append(
            select(literal_column("1")).select_from(table(quoted_name(joined, quote=False))).where(*conditions).exists()
        )
    return or_(*clauses) if clauses else None


_WITHDRAWN_STATUS_SQL = ", ".join(f"'{status.value}'" for status in sorted(WITHDRAWN_STATUSES, key=lambda s: s.value))


def withdrawn_products(session: Session, record_type: SubmissionRecordType, ids: Iterable[int]) -> set[int]:
    """The records of ``ids`` with a required source that is rejected or deprecated.

    One statement for the whole batch; none for no ids or for a type that is not a product type.
    """
    wanted = sorted(set(ids))
    edges = _required_edges(record_type) if wanted else []
    if not edges:
        return set()
    session.flush()
    branches = [
        f"SELECT {edge.product_col} FROM {edge.from_sql}, record_review rr "
        f"WHERE {edge.product_col} = ANY(:ids){edge.and_where()} "
        f"AND rr.record_type = CAST('{edge.source_type.value}' AS submission_record_type) "
        f"AND rr.record_id = {edge.source_col} AND rr.status IN ({_WITHDRAWN_STATUS_SQL})"
        for edge in edges
    ]
    statement = text("/* withdrawn_source */ " + " UNION ".join(branches))
    return set(session.scalars(statement, {"ids": wanted}))


def approved_dependents(
    session: Session, sources: Iterable[Key]
) -> list[tuple[SubmissionRecordType, int, SubmissionRecordType, int, RecordReviewStatus]]:
    """``(product type, product id, source type, source id, source status)`` of every approved record resting on ``sources``.

    Reads the required edges backwards, in one statement for the whole batch. A product record that is not approved at
    the time of the call is not returned, and neither is a source that is not rejected or deprecated.
    """
    by_type: dict[SubmissionRecordType, list[int]] = defaultdict(list)
    for source_type, source_id in dict.fromkeys(sources):
        by_type[source_type].append(source_id)
    branches = [
        f"SELECT '{edge.product_type.value}', e.product_id, '{edge.source_type.value}', e.source_id "
        f"FROM ({edge.reverse_sql.replace(':ids', f':ids_{edge.source_type.value}')}) AS e(product_id, source_id)"
        for edge in SOURCE_EDGES
        if edge.kind == "required" and edge.source_type in by_type
    ]
    if not branches:
        return []
    session.flush()
    statement = text(
        "/* record_source_task_walk */ "
        f"WITH walk(product_type, product_id, source_type, source_id) AS ({' UNION '.join(branches)}) "
        "SELECT w.product_type, w.product_id, w.source_type, w.source_id, sr.status::text FROM walk w "
        "JOIN record_review rr ON rr.record_type = CAST(w.product_type AS submission_record_type) "
        "AND rr.record_id = w.product_id AND rr.status = 'approved' "
        "JOIN record_review sr ON sr.record_type = CAST(w.source_type AS submission_record_type) "
        f"AND sr.record_id = w.source_id AND sr.status IN ({_WITHDRAWN_STATUS_SQL}) "
        "ORDER BY 1, 2, 3, 4"
    )
    params = {f"ids_{source_type.value}": sorted(ids) for source_type, ids in by_type.items()}
    return [
        (SubmissionRecordType(product_type), product_id, SubmissionRecordType(source_type), source_id, RecordReviewStatus(status))
        for product_type, product_id, source_type, source_id, status in session.execute(statement, params)
    ]


def dependency_depth(
    session: Session, keys: Iterable[Key], found: dict[Key, set[Source]] | None = None
) -> tuple[dict[Key, int], set[Key]]:
    """``(depth, blocked)`` of ``keys``: per record, the longest chain of ``keys`` it rests on, 0 for none.

    Sorting by depth approves a source before the record resting on it, whatever their types: a solve rests on
    kinetics and a kinetics record can rest on a solve. ``blocked`` are the records in a cycle of required sources
    or resting on one; they come last, and none of them can be approved first, so each is refused for the
    unapproved source it names. ``found`` is the result of :func:`required_sources` for ``keys``, when the caller
    holds it; it is read otherwise. Kahn's algorithm: linear in records and edges.
    """
    ordered = list(dict.fromkeys(keys))
    wanted = set(ordered)
    if found is None:
        found = required_sources(session, ordered)
    sources = {
        key: {(t, i) for t, i, _ in rows if (t, i) in wanted and (t, i) != key}
        for key, rows in found.items()
        if key in wanted
    }
    dependents: dict[Key, list[Key]] = defaultdict(list)
    waiting = {key: len(rows) for key, rows in sources.items()}
    for key, rows in sources.items():
        for source in rows:
            dependents[source].append(key)
    depth = dict.fromkeys(ordered, 0)
    ready = [key for key in ordered if not waiting.get(key)]
    while ready:
        source = ready.pop()
        for key in dependents.get(source, ()):
            depth[key] = max(depth[key], depth[source] + 1)
            waiting[key] -= 1
            if not waiting[key]:
                ready.append(key)
    blocked = {key for key, count in waiting.items() if count}
    last = max(depth.values(), default=0) + 1
    for key in blocked:
        depth[key] = last
    return depth, blocked


def required_source_keys(session: Session, keys: Iterable[Key], found: dict[Key, set[Source]] | None = None) -> set[Key]:
    """The records ``keys`` wait for, without their roles; ``found`` is :func:`required_sources` of ``keys`` if held."""
    if found is None:
        found = required_sources(session, keys)
    return {(source_type, source_id) for sources in found.values() for source_type, source_id, _ in sources}


def required_source_closure(session: Session, keys: Iterable[Key]) -> set[Key]:
    """Every record ``keys`` rest on, directly or through the required sources of those sources."""
    reached: set[Key] = set()
    frontier = set(keys)
    while frontier:
        found = required_source_keys(session, frontier) - reached
        reached |= found
        frontier = found
    return reached


def review_statuses(session: Session, keys: Iterable[Key]) -> dict[Key, RecordReviewStatus]:
    """The stored review status of each record of ``keys`` that has a review row."""
    by_type: dict[SubmissionRecordType, list[int]] = defaultdict(list)
    for record_type, record_id in keys:
        by_type[record_type].append(record_id)
    if not by_type:
        return {}
    rows = session.execute(
        select(RecordReview.record_type, RecordReview.record_id, RecordReview.status).where(
            or_(
                *(
                    and_(RecordReview.record_type == record_type, RecordReview.record_id.in_(sorted(ids)))
                    for record_type, ids in by_type.items()
                )
            )
        )
    )
    return {(record_type, record_id): status for record_type, record_id, status in rows}


def describe_sources(session: Session, found: dict[Key, Iterable[Source]]) -> dict[Key, list[dict[str, str]]]:
    """Per record, its sources as ``{record_type, record_ref, role, review_status}``, public refs only, sorted.

    A source with no review row is ``not_reviewed``. A record with no source is absent.
    """
    wanted = {(source_type, source_id) for sources in found.values() for source_type, source_id, _ in sources}
    status = review_statuses(session, wanted)
    refs = resolve_record_public_refs(session, sorted(wanted, key=lambda key: (key[0].value, key[1])))
    out: dict[Key, list[dict[str, str]]] = {}
    for key, sources in found.items():
        entries = []
        for source_type, source_id, role in sources:
            entry = {"record_type": source_type.value}
            ref = refs.get((source_type, source_id))
            if ref is not None:
                entry["record_ref"] = ref
            entry["role"] = role
            entry["review_status"] = status.get((source_type, source_id), RecordReviewStatus.not_reviewed).value
            entries.append(entry)
        if entries:
            out[key] = sorted(entries, key=lambda e: (e["record_type"], e.get("record_ref", ""), e["role"]))
    return out


def unapproved_required(session: Session, keys: Iterable[Key]) -> dict[Key, list[dict[str, str]]]:
    """Per product record of ``keys``, its required sources that are not approved.

    Each as ``{record_type, record_ref, role, review_status}``, public refs only,
    sorted, one entry per source and role. A source with no review row is
    ``not_reviewed``. A record with every source approved is absent.
    """
    sources = required_sources(session, keys)
    if not sources:
        return {}
    status = review_statuses(session, {(source_type, source_id) for found in sources.values() for source_type, source_id, _ in found})
    open_sources = {
        key: {s for s in found if status.get((s[0], s[1])) is not RecordReviewStatus.approved}
        for key, found in sources.items()
    }
    return describe_sources(session, {key: found for key, found in open_sources.items() if found})


#: The function a deferred constraint trigger on ``record_review`` runs; also the constraint name its refusal carries.
APPROVAL_SOURCES_FUNCTION = "tckdb_record_review_requires_approved_sources"
APPROVAL_SOURCES_INSERT_TRIGGER = f"{APPROVAL_SOURCES_FUNCTION}_on_insert"
APPROVAL_SOURCES_UPDATE_TRIGGER = f"{APPROVAL_SOURCES_FUNCTION}_on_update"
#: A transaction-local setting that stops the insert trigger from queueing a check; set around an archive restore.
RECORD_REVIEW_RESTORING_SETTING = "tckdb.record_review_restoring"


def _approval_sources_branch(record_type: SubmissionRecordType) -> str:
    selects = " UNION ALL ".join(
        f"SELECT {edge.source_col} AS source_id, '{edge.source_type.value}' AS source_type "
        f"FROM {edge.from_sql} WHERE {edge.product_col} = NEW.record_id{edge.and_where()}"
        for edge in _required_edges(record_type)
    )
    return (
        f"                SELECT EXISTS (\n"
        f"                    SELECT 1 FROM ({selects}) e\n"
        f"                    LEFT JOIN public.record_review sr ON sr.record_type = e.source_type::public.submission_record_type\n"
        f"                        AND sr.record_id = e.source_id\n"
        f"                    WHERE sr.status IS DISTINCT FROM 'approved'\n"
        f"                ) INTO open_source;"
    )


def approval_sources_function_body() -> str:
    """The PL/pgSQL body of the trigger function, as ``pg_proc.prosrc`` stores it.

    Generated from the required edges of :data:`SOURCE_EDGES`; an identity edge is never read. At commit it
    refuses an approved review row of a product record when a required source is not approved, and takes no lock.
    """
    types = sorted(PRODUCT_TYPES, key=lambda t: t.value)
    listed = ", ".join(f"'{t.value}'" for t in types)
    branches = "\n".join(
        f"            {'IF' if i == 0 else 'ELSIF'} NEW.record_type = '{t.value}' THEN\n{_approval_sources_branch(t)}"
        for i, t in enumerate(types)
    )
    return (
        "\n        DECLARE current_status public.record_review_status; open_source boolean; product_ref text;\n"
        "        BEGIN\n"
        f"            IF NEW.record_type::text NOT IN ({listed}) THEN\n"
        "                RETURN NULL;\n"
        "            END IF;\n"
        "            SELECT r.status INTO current_status FROM public.record_review r WHERE r.id = NEW.id;\n"
        "            IF current_status IS DISTINCT FROM 'approved' THEN\n"
        "                RETURN NULL;\n"
        "            END IF;\n"
        f"{branches}\n"
        "            END IF;\n"
        "            IF open_source THEN\n"
        "                EXECUTE format('SELECT public_ref FROM public.%I WHERE id = $1', NEW.record_type::text)\n"
        "                    INTO product_ref USING NEW.record_id;\n"
        "                RAISE EXCEPTION 'required_sources_not_approved: a required source is not approved'\n"
        f"                    USING ERRCODE = '23514', CONSTRAINT = '{APPROVAL_SOURCES_FUNCTION}',\n"
        "                        DETAIL = format('record_type=%s;record_ref=%s', NEW.record_type, coalesce(product_ref, ''));\n"
        "            END IF;\n"
        "            RETURN NULL;\n"
        "        END;\n"
        "    "
    )


def approval_sources_ddl() -> str:
    """The function and the two deferred constraint triggers on ``record_review`` that run it.

    One trigger fires on an insert already approved, the other on an update of ``status`` into approved. The insert
    trigger stands down while :data:`RECORD_REVIEW_RESTORING_SETTING` is ``on``.
    """
    function = (
        f"CREATE OR REPLACE FUNCTION public.{APPROVAL_SOURCES_FUNCTION}() RETURNS trigger\n"
        "    LANGUAGE plpgsql\n"
        "    SET search_path TO 'pg_catalog', 'public'\n"
        f"    AS $_$"
        f"{approval_sources_function_body()}"
        "$_$;"
    )
    on_insert = (
        f"CREATE CONSTRAINT TRIGGER {APPROVAL_SOURCES_INSERT_TRIGGER} AFTER INSERT ON public.record_review\n"
        "    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW\n"
        f"    WHEN (NEW.status = 'approved' AND coalesce(current_setting('{RECORD_REVIEW_RESTORING_SETTING}', true), '') <> 'on')\n"
        f"    EXECUTE FUNCTION public.{APPROVAL_SOURCES_FUNCTION}();"
    )
    on_update = (
        f"CREATE CONSTRAINT TRIGGER {APPROVAL_SOURCES_UPDATE_TRIGGER} AFTER UPDATE OF status ON public.record_review\n"
        "    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW\n"
        "    WHEN (NEW.status = 'approved' AND OLD.status IS DISTINCT FROM 'approved')\n"
        f"    EXECUTE FUNCTION public.{APPROVAL_SOURCES_FUNCTION}();"
    )
    return "\n".join((function, on_insert, on_update)) + "\n"


__all__ = [
    "APPROVAL_SOURCES_FUNCTION",
    "APPROVAL_SOURCES_INSERT_TRIGGER",
    "APPROVAL_SOURCES_UPDATE_TRIGGER",
    "KINETICS_REQUIRED_SOURCE_ROLES",
    "PRODUCT_TYPES",
    "RECORD_REVIEW_RESTORING_SETTING",
    "SOURCE_EDGES",
    "STATMECH_REQUIRED_SOURCE_ROLES",
    "THERMO_REQUIRED_SOURCE_ROLES",
    "WITHDRAWN_STATUSES",
    "SourceEdge",
    "approval_sources_ddl",
    "approval_sources_function_body",
    "approved_dependents",
    "dependency_depth",
    "describe_sources",
    "required_source_keys",
    "required_sources",
    "rests_on",
    "review_statuses",
    "unapproved_required",
    "withdrawn_predicate",
    "withdrawn_products",
]
