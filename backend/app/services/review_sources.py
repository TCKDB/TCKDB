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
refused, each naming the other as an unapproved source.

:func:`required_sources` reads every edge of a batch in one statement, and :func:`rests_on`
counts the sources of a page of one product type by review status.
:func:`dependency_depth` orders a batch so that a source is approved before the
record resting on it.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import and_, or_, select, text
from sqlalchemy.orm import Session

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
    gate, ``None`` for every role. ``sql`` selects ``(product id, source id,
    role)`` for ``:ids`` of the product type.
    """

    product_type: SubmissionRecordType
    source_type: SubmissionRecordType
    name: str
    role: str | None
    roles: frozenset[str] | None
    kind: EdgeKind
    sql: str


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
    label_sql = f"'{label}'" if label else "l.role::text"
    filter_ = f" AND l.role::text IN ({_in(roles)})" if roles else ""
    return SourceEdge(
        product_type=link.record_type,
        source_type=T.calculation,
        name=f"{link.table}.{link.calculation_column}",
        role=label,
        roles=roles,
        kind="required",
        sql=(
            f"SELECT l.{link.record_column}, l.{link.calculation_column}, {label_sql} "
            f"FROM {link.table} l WHERE l.{link.record_column} = ANY(:ids) "
            f"AND l.{link.calculation_column} IS NOT NULL{filter_}"
        ),
    )


def _edge(
    product: SubmissionRecordType,
    source: SubmissionRecordType,
    name: str,
    label: str,
    select_sql: str,
    *,
    kind: EdgeKind = "required",
    roles: frozenset[str] | None = None,
) -> SourceEdge:
    return SourceEdge(product, source, name, label, roles, kind, select_sql.replace("{label}", f"'{label}'"))


_OTHER_EDGES: tuple[SourceEdge, ...] = (
    _edge(
        T.statmech,
        T.calculation,
        "statmech_torsion.source_scan_calculation_id",
        "torsion_scan",
        "SELECT t.statmech_id, t.source_scan_calculation_id, {label} FROM statmech_torsion t "
        "WHERE t.statmech_id = ANY(:ids) AND t.source_scan_calculation_id IS NOT NULL",
    ),
    _edge(
        T.thermo,
        T.statmech,
        "thermo.statmech_id",
        "statmech",
        "SELECT t.id, t.statmech_id, {label} FROM thermo t WHERE t.id = ANY(:ids) AND t.statmech_id IS NOT NULL",
    ),
    _edge(
        T.kinetics,
        T.statmech,
        "kinetics_interpretation_assignment.statmech_id",
        "interpretation_statmech",
        "SELECT a.kinetics_id, a.statmech_id, {label} FROM kinetics_interpretation_assignment a "
        "WHERE a.kinetics_id = ANY(:ids)",
    ),
    _edge(
        T.kinetics,
        T.transition_state_entry,
        "kinetics_interpretation_assignment.transition_state_entry_id",
        "interpretation_transition_state",
        "SELECT a.kinetics_id, a.transition_state_entry_id, {label} FROM kinetics_interpretation_assignment a "
        "WHERE a.kinetics_id = ANY(:ids) AND a.transition_state_entry_id IS NOT NULL",
    ),
    _edge(
        T.kinetics,
        T.transition_state_entry,
        "kinetics_determination.target_transition_state_entry_id",
        "determination_transition_state",
        "SELECT k.id, d.target_transition_state_entry_id, {label} FROM kinetics k "
        "JOIN kinetics_determination d ON d.id = k.determination_id "
        "WHERE k.id = ANY(:ids) AND d.target_transition_state_entry_id IS NOT NULL",
    ),
    _edge(
        T.kinetics,
        T.transition_state_entry,
        "kinetics_tunneling_application.transition_state_entry_id",
        "tunneling_transition_state",
        "SELECT a.kinetics_id, a.transition_state_entry_id, {label} FROM kinetics_tunneling_application a "
        "WHERE a.kinetics_id = ANY(:ids)",
    ),
    _edge(
        T.kinetics,
        T.transition_state_entry,
        "calculation.transition_state_entry_id",
        "ts_calculation_transition_state",
        "SELECT l.kinetics_id, c.transition_state_entry_id, {label} FROM kinetics_source_calculation l "
        f"JOIN calculation c ON c.id = l.calculation_id WHERE l.kinetics_id = ANY(:ids) "
        f"AND l.role::text IN ({_in(_KINETICS_ROLES)}) AND c.transition_state_entry_id IS NOT NULL",
        roles=_KINETICS_ROLES,
    ),
    _edge(
        T.statmech,
        T.transition_state_entry,
        "statmech.transition_state_entry_id",
        "transition_state",
        "SELECT s.id, s.transition_state_entry_id, {label} FROM statmech s "
        "WHERE s.id = ANY(:ids) AND s.transition_state_entry_id IS NOT NULL",
    ),
    _edge(
        T.network_solve,
        T.transition_state_entry,
        "network_solve_channel_barrier.transition_state_entry_id",
        "barrier_transition_state",
        "SELECT b.solve_id, b.transition_state_entry_id, {label} FROM network_solve_channel_barrier b "
        "WHERE b.solve_id = ANY(:ids)",
    ),
    _edge(
        T.network_solve,
        T.kinetics,
        "network_solve_channel_treatment.high_pressure_kinetics_id",
        "high_pressure_kinetics",
        "SELECT t.solve_id, t.high_pressure_kinetics_id, {label} FROM network_solve_channel_treatment t "
        "WHERE t.solve_id = ANY(:ids) AND t.high_pressure_kinetics_id IS NOT NULL",
    ),
    _edge(
        T.kinetics,
        T.network_solve,
        "kinetics.network_kinetics_id",
        "network_solve",
        "SELECT k.id, nk.solve_id, {label} FROM kinetics k JOIN network_kinetics nk ON nk.id = k.network_kinetics_id "
        "WHERE k.id = ANY(:ids)",
    ),
    _edge(
        T.thermo,
        T.species_entry,
        "thermo.species_entry_id",
        "species_entry",
        "SELECT t.id, t.species_entry_id, {label} FROM thermo t WHERE t.id = ANY(:ids)",
        kind="identity",
    ),
    _edge(
        T.statmech,
        T.species_entry,
        "statmech.species_entry_id",
        "species_entry",
        "SELECT s.id, s.species_entry_id, {label} FROM statmech s "
        "WHERE s.id = ANY(:ids) AND s.species_entry_id IS NOT NULL",
        kind="identity",
    ),
    _edge(
        T.transport,
        T.species_entry,
        "transport.species_entry_id",
        "species_entry",
        "SELECT t.id, t.species_entry_id, {label} FROM transport t WHERE t.id = ANY(:ids)",
        kind="identity",
    ),
    _edge(
        T.network_solve,
        T.transport,
        "network_solve_transport.transport_id",
        "transport",
        "SELECT t.solve_id, t.transport_id, {label} FROM network_solve_transport t WHERE t.solve_id = ANY(:ids)",
        kind="identity",
    ),
    _edge(
        T.thermo,
        T.conformer_group,
        "thermo.target_conformer_group_id",
        "conformer_group",
        "SELECT t.id, t.target_conformer_group_id, {label} FROM thermo t "
        "WHERE t.id = ANY(:ids) AND t.target_conformer_group_id IS NOT NULL",
        kind="identity",
    ),
    _edge(
        T.statmech,
        T.conformer_group,
        "statmech_model_declaration.conformer_group_id",
        "conformer_group",
        "SELECT d.statmech_id, d.conformer_group_id, {label} FROM statmech_model_declaration d "
        "WHERE d.statmech_id = ANY(:ids) AND d.conformer_group_id IS NOT NULL",
        kind="identity",
    ),
    _edge(
        T.statmech,
        T.conformer_group,
        "statmech_model_member.conformer_group_id",
        "conformer_group",
        "SELECT d.statmech_id, m.conformer_group_id, {label} FROM statmech_model_member m "
        "JOIN statmech_model_declaration d ON d.id = m.declaration_id "
        "WHERE d.statmech_id = ANY(:ids) AND m.conformer_group_id IS NOT NULL",
        kind="identity",
    ),
    _edge(
        T.kinetics,
        T.reaction_entry,
        "kinetics.reaction_entry_id",
        "reaction_entry",
        "SELECT k.id, k.reaction_entry_id, {label} FROM kinetics k WHERE k.id = ANY(:ids)",
        kind="identity",
    ),
    _edge(
        T.network_solve,
        T.network,
        "network_solve.network_id",
        "network",
        "SELECT s.id, s.network_id, {label} FROM network_solve s WHERE s.id = ANY(:ids)",
        kind="identity",
    ),
)

#: Every edge, calculation links first. The rule of what an approval waits for.
SOURCE_EDGES: tuple[SourceEdge, ...] = (*(_calculation_edge(link) for link in CALCULATION_LINKS), *_OTHER_EDGES)


_PRODUCTS = frozenset(edge.product_type for edge in SOURCE_EDGES if edge.kind == "required")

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


__all__ = [
    "KINETICS_REQUIRED_SOURCE_ROLES",
    "PRODUCT_TYPES",
    "SOURCE_EDGES",
    "STATMECH_REQUIRED_SOURCE_ROLES",
    "THERMO_REQUIRED_SOURCE_ROLES",
    "SourceEdge",
    "dependency_depth",
    "describe_sources",
    "required_source_keys",
    "required_sources",
    "rests_on",
    "review_statuses",
    "unapproved_required",
]
