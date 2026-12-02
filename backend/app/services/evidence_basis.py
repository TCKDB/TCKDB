"""Derive and store how far deposited calculations back a product record.

The basis is a function of stored rows only: the record's calculation links
and the ``output_log`` artifacts of the calculations in its required roles.

Required roles
--------------
statmech
    An energy (``sp`` or ``composite``) and a ``freq``. A single atom needs
    the energy only. The ``imported`` role never counts.
thermo
    As statmech. A role is met by the thermo's own links or by the links of
    the statmech named in ``thermo.statmech_id``, and by no other statmech.
kinetics
    ``ts_energy``, ``freq``, a ``reactant_energy`` owned by every reactant
    entry and a ``product_energy`` owned by every product entry of the
    reaction entry. A record with ``network_kinetics_id`` takes the basis of
    that fit's solve when it is the stronger one.
transport
    At least one ``full_transport`` link.
network solve
    ``computed`` kind; every state energy sourced, directly or by a source
    for each participant; every barrier sourced; a ``well_freq`` link when a
    well has an energy and a ``barrier_freq`` link when a barrier is stored.
    A ``reported`` solve is ``none``.

A network fit has no review row of its own and reads its solve's basis.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timezone
from functools import lru_cache

from sqlalchemy import bindparam, text
from sqlalchemy.orm import Session

from app.db.models.common import EvidenceBasis, SubmissionRecordType
from app.db.models.record_review import RecordReview
from app.services.monatomic import subject_atom_count

__all__ = [
    "PRODUCT_RECORD_TYPES",
    "derive_basis",
    "stamp_evidence_basis",
    "stronger_basis",
]

_RANK: dict[EvidenceBasis, int] = {
    EvidenceBasis.none: 0,
    EvidenceBasis.partial_calculations: 1,
    EvidenceBasis.calculations: 2,
    EvidenceBasis.calculations_with_outputs: 3,
}

_LOGGED = (
    "EXISTS (SELECT 1 FROM calculation_artifact a "
    "WHERE a.calculation_id = {calc} AND a.kind = 'output_log')"
)

# One row per (record, role, calculation); ``{links}`` is the record type's link source.
_SPECIES_PRODUCT_SQL = """
WITH links AS ({links})
SELECT r.id AS id,
       sp.smiles AS smiles,
       COALESCE(bool_or(l.role <> 'imported'), false) AS any_link,
       COALESCE(bool_or(l.role IN ('sp', 'composite')), false) AS energy,
       COALESCE(bool_or(l.role = 'freq'), false) AS freq,
       COALESCE(bool_and(lg.logged) FILTER (WHERE l.role IN ('sp', 'composite')), true) AS energy_logged,
       COALESCE(bool_and(lg.logged) FILTER (WHERE l.role = 'freq'), true) AS freq_logged
FROM {table} r
LEFT JOIN links l ON l.rid = r.id
LEFT JOIN LATERAL (SELECT {logged} AS logged) lg ON true
LEFT JOIN species_entry se ON se.id = r.species_entry_id
LEFT JOIN species sp ON sp.id = se.species_id
WHERE r.id IN :ids
GROUP BY r.id, sp.smiles
"""

_STATMECH_LINKS = """
SELECT l.statmech_id AS rid, l.role::text AS role, l.calculation_id
FROM statmech_source_calculation l
WHERE l.statmech_id IN :ids
"""

# The second arm reads the one statmech the thermo row names, never a sibling of the same entry.
_THERMO_LINKS = """
SELECT l.thermo_id AS rid, l.role::text AS role, l.calculation_id
FROM thermo_source_calculation l
WHERE l.thermo_id IN :ids
UNION ALL
SELECT t.id AS rid, l.role::text AS role, l.calculation_id
FROM thermo t
JOIN statmech_source_calculation l ON l.statmech_id = t.statmech_id
WHERE t.id IN :ids
"""

_KINETICS_SIDE = """
(SELECT count(*) FROM (
     SELECT DISTINCT p.species_entry_id
     FROM reaction_entry_structure_participant p
     WHERE p.reaction_entry_id = k.reaction_entry_id AND p.role = '{side}'
 ) d {covered})
"""

_KINETICS_COVERED = """
WHERE EXISTS (
    SELECT 1 FROM kinetics_source_calculation l
    JOIN calculation c ON c.id = l.calculation_id
    WHERE l.kinetics_id = k.id AND l.role = '{side}_energy' AND c.species_entry_id = d.species_entry_id
)
"""

_KINETICS_SQL = """
SELECT k.id AS id,
       nk.solve_id AS solve_id,
       EXISTS (SELECT 1 FROM kinetics_source_calculation l WHERE l.kinetics_id = k.id) AS any_link,
       EXISTS (SELECT 1 FROM kinetics_source_calculation l
               WHERE l.kinetics_id = k.id AND l.role = 'ts_energy') AS ts_energy,
       EXISTS (SELECT 1 FROM kinetics_source_calculation l
               WHERE l.kinetics_id = k.id AND l.role = 'freq') AS ts_freq,
       {reactants} AS reactants,
       {reactants_covered} AS reactants_covered,
       {products} AS products,
       {products_covered} AS products_covered,
       NOT EXISTS (
           SELECT 1 FROM kinetics_source_calculation l
           WHERE l.kinetics_id = k.id
             AND l.role IN ('ts_energy', 'freq', 'reactant_energy', 'product_energy')
             AND NOT {logged}
       ) AS logged
FROM kinetics k
LEFT JOIN network_kinetics nk ON nk.id = k.network_kinetics_id
WHERE k.id IN :ids
""".format(
    reactants=_KINETICS_SIDE.format(side="reactant", covered=""),
    reactants_covered=_KINETICS_SIDE.format(side="reactant", covered=_KINETICS_COVERED.format(side="reactant")),
    products=_KINETICS_SIDE.format(side="product", covered=""),
    products_covered=_KINETICS_SIDE.format(side="product", covered=_KINETICS_COVERED.format(side="product")),
    logged=_LOGGED.format(calc="l.calculation_id"),
)

_TRANSPORT_SQL = """
SELECT t.id AS id,
       EXISTS (SELECT 1 FROM transport_source_calculation l WHERE l.transport_id = t.id) AS any_link,
       EXISTS (SELECT 1 FROM transport_source_calculation l
               WHERE l.transport_id = t.id AND l.role = 'full_transport') AS complete,
       NOT EXISTS (
           SELECT 1 FROM transport_source_calculation l
           WHERE l.transport_id = t.id AND l.role = 'full_transport' AND NOT {logged}
       ) AS logged
FROM transport t
WHERE t.id IN :ids
""".format(logged=_LOGGED.format(calc="l.calculation_id"))

_SOLVE_SQL = """
SELECT s.id AS id,
       s.kind::text AS kind,
       (SELECT count(*) FROM network_solve_state_energy e WHERE e.solve_id = s.id) AS states,
       (SELECT count(*) FROM network_solve_state_energy e
        WHERE e.solve_id = s.id
          AND (e.source_calculation_id IS NOT NULL
               OR (EXISTS (SELECT 1 FROM network_state_participant p WHERE p.state_id = e.state_id)
                   AND NOT EXISTS (
                       SELECT 1 FROM network_state_participant p
                       WHERE p.state_id = e.state_id
                         AND NOT EXISTS (
                             SELECT 1 FROM network_solve_state_energy_source x
                             WHERE x.solve_id = e.solve_id AND x.state_id = e.state_id
                               AND x.species_entry_id = p.species_entry_id))))) AS states_sourced,
       EXISTS (SELECT 1 FROM network_solve_state_energy e
               JOIN network_state st ON st.id = e.state_id
               WHERE e.solve_id = s.id AND st.kind = 'well') AS has_well,
       (SELECT count(*) FROM network_solve_channel_barrier b WHERE b.solve_id = s.id) AS barriers,
       (SELECT count(*) FROM network_solve_channel_barrier b
        WHERE b.solve_id = s.id AND b.source_calculation_id IS NOT NULL) AS barriers_sourced,
       EXISTS (SELECT 1 FROM network_solve_source_calculation l
               WHERE l.solve_id = s.id AND l.role = 'well_freq') AS well_freq,
       EXISTS (SELECT 1 FROM network_solve_source_calculation l
               WHERE l.solve_id = s.id AND l.role = 'barrier_freq') AS barrier_freq,
       (EXISTS (SELECT 1 FROM network_solve_source_calculation l WHERE l.solve_id = s.id)
        OR EXISTS (SELECT 1 FROM network_solve_state_energy e
                   WHERE e.solve_id = s.id AND e.source_calculation_id IS NOT NULL)
        OR EXISTS (SELECT 1 FROM network_solve_state_energy_source x WHERE x.solve_id = s.id)
        OR EXISTS (SELECT 1 FROM network_solve_channel_barrier b
                   WHERE b.solve_id = s.id AND b.source_calculation_id IS NOT NULL)) AS any_link,
       NOT EXISTS (
           SELECT 1 FROM (
               SELECT e.source_calculation_id AS calculation_id FROM network_solve_state_energy e
               WHERE e.solve_id = s.id AND e.source_calculation_id IS NOT NULL
               UNION ALL
               SELECT x.calculation_id FROM network_solve_state_energy_source x WHERE x.solve_id = s.id
               UNION ALL
               SELECT b.source_calculation_id FROM network_solve_channel_barrier b
               WHERE b.solve_id = s.id AND b.source_calculation_id IS NOT NULL
               UNION ALL
               SELECT l.calculation_id FROM network_solve_source_calculation l
               WHERE l.solve_id = s.id AND l.role IN ('well_freq', 'barrier_freq')
           ) q
           WHERE NOT {logged}
       ) AS logged
FROM network_solve s
WHERE s.id IN :ids
""".format(logged=_LOGGED.format(calc="q.calculation_id"))


def stronger_basis(first: EvidenceBasis, second: EvidenceBasis) -> EvidenceBasis:
    """The better backed of two bases."""
    return first if _RANK[first] >= _RANK[second] else second


def _grade(*, any_link: bool, complete: bool, logged: bool) -> EvidenceBasis:
    if complete:
        return EvidenceBasis.calculations_with_outputs if logged else EvidenceBasis.calculations
    return EvidenceBasis.partial_calculations if any_link else EvidenceBasis.none


@lru_cache(maxsize=4096)
def _is_single_atom(smiles: str) -> bool:
    return subject_atom_count(smiles=smiles) == 1


def _rows(session: Session, sql: str, ids: list[int]) -> list[Mapping]:
    statement = text(sql).bindparams(bindparam("ids", expanding=True))
    return list(session.execute(statement, {"ids": ids}).mappings())


def _species_product_basis(session: Session, table: str, links: str, ids: list[int]) -> dict[int, EvidenceBasis]:
    sql = _SPECIES_PRODUCT_SQL.format(table=table, links=links, logged=_LOGGED.format(calc="l.calculation_id"))
    out: dict[int, EvidenceBasis] = {}
    for row in _rows(session, sql, ids):
        monatomic = row["smiles"] is not None and _is_single_atom(row["smiles"])
        out[row["id"]] = _grade(
            any_link=row["any_link"],
            complete=row["energy"] and (row["freq"] or monatomic),
            logged=row["energy_logged"] and (monatomic or row["freq_logged"]),
        )
    return out


def _statmech_basis(session: Session, ids: list[int]) -> dict[int, EvidenceBasis]:
    return _species_product_basis(session, "statmech", _STATMECH_LINKS, ids)


def _thermo_basis(session: Session, ids: list[int]) -> dict[int, EvidenceBasis]:
    return _species_product_basis(session, "thermo", _THERMO_LINKS, ids)


def _transport_basis(session: Session, ids: list[int]) -> dict[int, EvidenceBasis]:
    return {
        row["id"]: _grade(any_link=row["any_link"], complete=row["complete"], logged=row["logged"])
        for row in _rows(session, _TRANSPORT_SQL, ids)
    }


def _solve_basis(session: Session, ids: list[int]) -> dict[int, EvidenceBasis]:
    out: dict[int, EvidenceBasis] = {}
    for row in _rows(session, _SOLVE_SQL, ids):
        if row["kind"] != "computed":
            out[row["id"]] = EvidenceBasis.none
            continue
        complete = (
            row["states"] > 0
            and row["states_sourced"] == row["states"]
            and row["barriers_sourced"] == row["barriers"]
            and (row["well_freq"] or not row["has_well"])
            and (row["barrier_freq"] or row["barriers"] == 0)
        )
        out[row["id"]] = _grade(any_link=row["any_link"], complete=complete, logged=row["logged"])
    return out


def _kinetics_basis(session: Session, ids: list[int]) -> dict[int, EvidenceBasis]:
    rows = _rows(session, _KINETICS_SQL, ids)
    solve_ids = sorted({row["solve_id"] for row in rows if row["solve_id"] is not None})
    solves = _solve_basis(session, solve_ids) if solve_ids else {}
    out: dict[int, EvidenceBasis] = {}
    for row in rows:
        complete = (
            row["ts_energy"]
            and row["ts_freq"]
            and row["reactants"] > 0
            and row["reactants_covered"] == row["reactants"]
            and row["products"] > 0
            and row["products_covered"] == row["products"]
        )
        basis = _grade(any_link=row["any_link"], complete=complete, logged=row["logged"])
        if row["solve_id"] is not None:
            basis = stronger_basis(basis, solves[row["solve_id"]])
        out[row["id"]] = basis
    return out


_DERIVERS: dict[SubmissionRecordType, Callable[[Session, list[int]], dict[int, EvidenceBasis]]] = {
    SubmissionRecordType.statmech: _statmech_basis,
    SubmissionRecordType.thermo: _thermo_basis,
    SubmissionRecordType.kinetics: _kinetics_basis,
    SubmissionRecordType.transport: _transport_basis,
    SubmissionRecordType.network_solve: _solve_basis,
}

#: Record types that carry an evidence basis.
PRODUCT_RECORD_TYPES: frozenset[SubmissionRecordType] = frozenset(_DERIVERS)


def derive_basis(
    session: Session, record_type: SubmissionRecordType, ids: Iterable[int]
) -> dict[int, EvidenceBasis]:
    """The evidence basis of each existing record among ``ids``.

    One statement per record type; a kinetics batch adds one for the solves
    its records point at. An id with no row is absent from the result.

    :raises ValueError: ``record_type`` carries no evidence basis.
    """
    try:
        deriver = _DERIVERS[record_type]
    except KeyError:
        raise ValueError(f"{record_type.value} records carry no evidence basis") from None
    wanted = sorted(set(ids))
    if not wanted:
        return {}
    return deriver(session, wanted)


def stamp_evidence_basis(session: Session, reviews: Iterable[RecordReview]) -> None:
    """Write the derived basis onto the review rows of product records.

    The only writer of ``record_review.evidence_basis``. A row whose stored
    value already equals the derived one is left untouched.
    """
    by_type: dict[SubmissionRecordType, list[RecordReview]] = defaultdict(list)
    for review in reviews:
        if review.record_type in PRODUCT_RECORD_TYPES:
            by_type[review.record_type].append(review)
    if not by_type:
        return
    # Pending link rows must be visible to the statements below.
    session.flush()
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    for record_type, rows in by_type.items():
        derived = derive_basis(session, record_type, (row.record_id for row in rows))
        for row in rows:
            basis = derived.get(row.record_id)
            if basis is not None and row.evidence_basis is not basis:
                row.evidence_basis = basis
                row.basis_checked_at = now
    session.flush()
