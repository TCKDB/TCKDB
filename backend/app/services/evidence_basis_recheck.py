"""Derive a product record's stored evidence basis again when a row it rests on changes.

:func:`app.services.evidence_basis.derive_basis` reads stored rows only, so the
stored value on ``record_review`` goes stale when one of those rows changes
after the deposit. Two writes do that to a record that already exists:

* an output log attached to a calculation (:mod:`app.services.artifact_persistence`), and
* the admin deletion of a record (:mod:`app.services.record_deletion`).

Each calls into this module inside its own transaction, so the write and the
new stamp commit or roll back together and a failed derivation fails the write.

Dependents are found from stored links, never by scanning product tables:

* :data:`CALCULATION_LINKS`: the columns by which a product record cites a calculation;
* :data:`COMPOSITE_INPUT`: an assembled composite is read through its input calculations;
* the observations a calculation belongs to: a record's conformers are read from them, and a write that moves an
  observation to another group (:func:`recheck_dependents_of_observations`) derives the records citing its calculations again;
* :data:`RECORD_LINKS`: a product record that reads another record's links (a
  thermo record through its statmech, a kinetics record through the solve of
  its network fit or through the rate an inverse Laplace transform cites, a solve through its network).

An approved record is derived again like any other: the value lives on its
review row, not on the frozen product row, and a recheck never changes a
review status. When the derived basis of an approved record is no longer an
approvable one, nothing is stamped and the triggering write is refused
(``approved_record_basis_lost``).

Concurrency. The dependents are found without locking anything
(:func:`dependents_of_calculations` takes no row lock). :func:`lock_dependents_of_calculations`
then locks every row the walk reached (the calculations, the records followed
through, the product records) ``FOR UPDATE`` in one order, by table name and id,
which is the order approvals take record roots in, and walks again: a row that
appeared meanwhile cannot have been locked in order, so the locks are released
(a savepoint) and the whole set is locked again, from the start, with the rows
found so far. A transaction that adds a row citing one of them waits for this
one or is waited for, and two rechecks of one record run one after the other,
so each derives from everything committed before it. The review rows are locked
after the roots, by :func:`app.services.review_row_locks.lock_reviews`.

``backend/tests/invariants/test_evidence_basis_writers.py`` fails when the
derivation reads a table, a calculation column or an artifact writer that is
not accounted for here.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.models.common import EvidenceBasis, SubmissionRecordType
from app.db.models.record_review import RecordReview
from app.services.evidence_basis import PRODUCT_RECORD_TYPES, ApprovedBasisLoss, stamp_evidence_basis
from app.services.review_row_locks import lock_reviews

logger = logging.getLogger(__name__)

#: ``Session.info`` key: the product records whose basis this session derived again, by record type.
RECHECKED_KEY = "tckdb_basis_rechecked"

T = SubmissionRecordType

Records = dict[SubmissionRecordType, set[int]]


@dataclass(frozen=True)
class CalculationLink:
    """``table.calculation_column`` cites a calculation for the record ``table.record_column`` names."""

    record_type: SubmissionRecordType
    table: str
    record_column: str
    calculation_column: str


#: Every column through which a derivation reaches a calculation from a product record.
CALCULATION_LINKS: tuple[CalculationLink, ...] = (
    CalculationLink(T.statmech, "statmech_source_calculation", "statmech_id", "calculation_id"),
    CalculationLink(T.thermo, "thermo_source_calculation", "thermo_id", "calculation_id"),
    CalculationLink(T.kinetics, "kinetics_source_calculation", "kinetics_id", "calculation_id"),
    CalculationLink(T.transport, "transport_source_calculation", "transport_id", "calculation_id"),
    CalculationLink(T.network_solve, "network_solve_source_calculation", "solve_id", "calculation_id"),
    CalculationLink(T.network_solve, "network_solve_state_energy", "solve_id", "source_calculation_id"),
    CalculationLink(T.network_solve, "network_solve_state_energy_source", "solve_id", "calculation_id"),
    CalculationLink(T.network_solve, "network_solve_channel_barrier", "solve_id", "source_calculation_id"),
)

#: ``(table, composite column, input column)``: a composite is logged through its inputs.
COMPOSITE_INPUT: tuple[str, str, str] = ("calc_composite_input", "calculation_id", "input_calculation_id")


@dataclass(frozen=True)
class RecordLink:
    """Records of ``dependent_type`` read rows of the ``source_type`` record they name.

    ``dependents`` selects the dependent ids and ``lock`` the ids of the rows
    of ``lock_table`` a new dependent would have to reference, both for ``:ids``
    of the source type.
    ``sources`` selects ``(dependent id, source id)`` for ``:ids`` of the
    dependent type. ``column`` is the ``(table, column)`` holding the reference.
    """

    source_type: SubmissionRecordType
    dependent_type: SubmissionRecordType
    column: tuple[str, str]
    dependents: str
    lock: str
    lock_table: str
    sources: str


#: In an order that reaches every dependent in one pass: a source type is never a later link's dependent. The last link
#: is the exception: it is last so that every kinetics record the others reach is read, and what it adds is not read again.
RECORD_LINKS: tuple[RecordLink, ...] = (
    RecordLink(
        T.network,
        T.network_solve,
        ("network_solve", "network_id"),
        "SELECT s.id FROM network_solve s WHERE s.network_id = ANY(:ids)",
        "SELECT n.id FROM network n WHERE n.id = ANY(:ids)",
        "network",
        "SELECT s.id, s.network_id FROM network_solve s WHERE s.id = ANY(:ids)",
    ),
    RecordLink(
        T.statmech,
        T.thermo,
        ("thermo", "statmech_id"),
        "SELECT t.id FROM thermo t WHERE t.statmech_id = ANY(:ids)",
        "SELECT s.id FROM statmech s WHERE s.id = ANY(:ids)",
        "statmech",
        "SELECT t.id, t.statmech_id FROM thermo t WHERE t.id = ANY(:ids) AND t.statmech_id IS NOT NULL",
    ),
    RecordLink(
        T.network_solve,
        T.kinetics,
        ("kinetics", "network_kinetics_id"),
        "SELECT k.id FROM kinetics k JOIN network_kinetics nk ON nk.id = k.network_kinetics_id "
        "WHERE nk.solve_id = ANY(:ids)",
        "SELECT nk.id FROM network_kinetics nk WHERE nk.solve_id = ANY(:ids)",
        "network_kinetics",
        "SELECT k.id, nk.solve_id FROM kinetics k JOIN network_kinetics nk ON nk.id = k.network_kinetics_id "
        "WHERE k.id = ANY(:ids)",
    ),
    # An inverse-Laplace-transform record reads the basis of the one rate it cites; a cited record is never
    # one that cites in turn, so a dependent found here is not followed again.
    RecordLink(
        T.kinetics,
        T.kinetics,
        ("kinetics_barrierless_treatment", "high_pressure_kinetics_id"),
        "SELECT t.kinetics_id FROM kinetics_barrierless_treatment t WHERE t.high_pressure_kinetics_id = ANY(:ids)",
        "SELECT k.id FROM kinetics k WHERE k.id = ANY(:ids)",
        "kinetics",
        "SELECT t.kinetics_id, t.high_pressure_kinetics_id FROM kinetics_barrierless_treatment t "
        "WHERE t.kinetics_id = ANY(:ids) AND t.high_pressure_kinetics_id IS NOT NULL",
    ),
)

#: How many times the walk is repeated when rows appeared between it and the locks.
_WALK_ATTEMPTS = 3

_COMPOSITES_OF = text(
    "SELECT DISTINCT i.{composite} FROM {table} i WHERE i.{input} = ANY(:ids)".format(
        table=COMPOSITE_INPUT[0], composite=COMPOSITE_INPUT[1], input=COMPOSITE_INPUT[2]
    )
)

_CITING = text(
    " UNION ".join(
        f"SELECT '{link.record_type.value}' AS record_type, l.{link.record_column} AS id "
        f"FROM {link.table} l WHERE l.{link.calculation_column} = ANY(:ids)"
        for link in CALCULATION_LINKS
    )
)


_CITED = text(
    " UNION ".join(
        f"SELECT '{link.record_type.value}' AS record_type, l.{link.record_column} AS id, "
        f"l.{link.calculation_column} AS calculation_id FROM {link.table} l "
        f"WHERE l.{link.record_column} = ANY(:{link.record_type.value}) AND l.{link.calculation_column} IS NOT NULL"
        for link in CALCULATION_LINKS
    )
)

_INPUTS_OF = text(
    "SELECT i.{composite}, i.{input} FROM {table} i WHERE i.{composite} = ANY(:ids)".format(
        table=COMPOSITE_INPUT[0], composite=COMPOSITE_INPUT[1], input=COMPOSITE_INPUT[2]
    )
)


@dataclass(frozen=True)
class BasisTransition:
    """One review row whose stored basis a recheck replaced."""

    record_type: SubmissionRecordType
    record_id: int
    stored: EvidenceBasis
    derived: EvidenceBasis


class DependentsChanged(RuntimeError):
    """Rows that a recheck reads kept appearing while it tried to lock them; the request can be retried."""


Rows = set[tuple[str, int]]


def _follow_record_links(session: Session, found: Records, rows: Rows | None) -> None:
    for link in RECORD_LINKS:
        ids = sorted(found.get(link.source_type, ()))
        if not ids:
            continue
        if rows is not None:
            rows.update((link.lock_table, row_id) for row_id in session.scalars(text(link.lock), {"ids": ids}))
        dependents = set(session.scalars(text(link.dependents), {"ids": ids}))
        if dependents:
            found[link.dependent_type] |= dependents


def _walk(session: Session, calculation_ids: Iterable[int], rows: Rows | None) -> Records:
    """The dependents of the calculations; with ``rows`` also every ``(table, id)`` a recheck of them must lock."""
    found: Records = defaultdict(set)
    ids = sorted(set(calculation_ids))
    if not ids:
        return found
    composites = sorted(set(session.scalars(_COMPOSITES_OF, {"ids": ids})) - set(ids))
    for record_type, record_id in session.execute(_CITING, {"ids": ids + composites}):
        found[SubmissionRecordType(record_type)].add(record_id)
    _follow_record_links(session, found, rows)
    if rows is not None:
        rows.update(("calculation", calculation_id) for calculation_id in ids + composites)
        rows.update((record_type.value, record_id) for record_type, record_ids in found.items() for record_id in record_ids)
    return found


def dependents_of_calculations(session: Session, calculation_ids: Iterable[int]) -> Records:
    """The product records whose basis reads one of the calculations, directly or not.

    A fixed number of statements whatever the number of dependents: the
    composites that take a calculation as input, one union over
    :data:`CALCULATION_LINKS`, and one per :data:`RECORD_LINKS` entry reached.
    Takes no row lock.
    """
    return _walk(session, calculation_ids, None)


def lock_dependents_of_calculations(session: Session, calculation_ids: Iterable[int]) -> Records:
    """:func:`dependents_of_calculations`, with every row the walk reached locked in the one order.

    The rows are locked by table name, then id, one statement per table. A
    second walk, after the locks, finds out whether a row appeared meanwhile;
    if so the locks are released with their savepoint and the larger set is
    locked again from the start, so no lock is ever taken after one that sorts
    later.

    :raises DependentsChanged: the set kept growing for ``_WALK_ATTEMPTS`` walks.
    """
    ids = sorted(set(calculation_ids))
    known: Rows = set()
    for _ in range(_WALK_ATTEMPTS):
        savepoint = session.begin_nested()
        try:
            rows: Rows = set()
            _walk(session, ids, rows)
            wanted = rows | known
            by_table: dict[str, list[int]] = defaultdict(list)
            for table, row_id in wanted:
                by_table[table].append(row_id)
            for table in sorted(by_table):
                session.execute(
                    text(f"SELECT id FROM {table} WHERE id = ANY(:ids) ORDER BY id FOR UPDATE"),
                    {"ids": sorted(by_table[table])},
                )
            again: Rows = set()
            found = _walk(session, ids, again)
            if again <= wanted:
                savepoint.commit()
                return found
        except BaseException:
            savepoint.rollback()
            raise
        savepoint.rollback()
        known = wanted | again
    raise DependentsChanged("rows the recheck reads kept changing while it locked them")


def dependents_of_record(session: Session, record_type: SubmissionRecordType, record_id: int) -> Records:
    """The other product records whose basis reads rows of this record."""
    if record_type is T.calculation:
        return dependents_of_calculations(session, [record_id])
    found: Records = defaultdict(set)
    found[record_type].add(record_id)
    _follow_record_links(session, found, None)
    del found[record_type]
    return found


def calculations_read_by(
    session: Session, records: Mapping[SubmissionRecordType, Iterable[int]]
) -> dict[tuple[SubmissionRecordType, int], set[int]]:
    """Per product record, the calculations its basis reads, directly or not.

    The inverse of :func:`dependents_of_calculations`: the calculations the
    record cites, those cited by the records it reads rows of, and the inputs
    of any composite among them. A fixed number of statements whatever the
    number of records. A record that reads none is present with an empty set.
    """
    reach: dict[tuple[SubmissionRecordType, int], set[tuple[SubmissionRecordType, int]]] = {
        (record_type, record_id): {(record_type, record_id)}
        for record_type, ids in records.items()
        for record_id in set(ids)
    }
    if not reach:
        return {}
    for link in reversed(RECORD_LINKS):
        ids = sorted({key[1] for reached in reach.values() for key in reached if key[0] is link.dependent_type})
        if not ids:
            continue
        sources: dict[int, set[int]] = defaultdict(set)
        for dependent_id, source_id in session.execute(text(link.sources), {"ids": ids}):
            sources[dependent_id].add(source_id)
        for reached in reach.values():
            for key in [key for key in reached if key[0] is link.dependent_type]:
                reached |= {(link.source_type, source_id) for source_id in sources.get(key[1], ())}
    by_type: dict[str, list[int]] = {link.record_type.value: [] for link in CALCULATION_LINKS}
    for reached in reach.values():
        for record_type, record_id in reached:
            if record_type.value in by_type:
                by_type[record_type.value].append(record_id)
    cited: dict[tuple[str, int], set[int]] = defaultdict(set)
    for record_type, record_id, calculation_id in session.execute(
        _CITED, {name: sorted(set(ids)) for name, ids in by_type.items()}
    ):
        cited[(record_type, record_id)].add(calculation_id)
    every = sorted({calculation_id for ids in cited.values() for calculation_id in ids})
    inputs: dict[int, set[int]] = defaultdict(set)
    if every:
        for composite_id, input_id in session.execute(_INPUTS_OF, {"ids": every}):
            inputs[composite_id].add(input_id)
    out: dict[tuple[SubmissionRecordType, int], set[int]] = {}
    for origin, reached in reach.items():
        read: set[int] = set()
        for record_type, record_id in reached:
            read |= cited.get((record_type.value, record_id), set())
        for calculation_id in list(read):
            read |= inputs.get(calculation_id, set())
        out[origin] = read
    return out


def recheck_records(
    session: Session,
    records: Mapping[SubmissionRecordType, Iterable[int]],
    *,
    transitions: list[BasisTransition] | None = None,
    losses: list[ApprovedBasisLoss] | None = None,
) -> list[RecordReview]:
    """Derive and stamp the basis of the given product records that have a review row.

    The review rows are locked first. A record without a review row, or that
    no longer exists, is left alone. Statuses are not changed. Every row whose
    stored value moved is appended to ``transitions``.

    An approved row whose derived basis is not approvable is not stamped: it
    is appended to ``losses`` when given, and otherwise the call writes nothing
    and raises ``approved_record_basis_lost``.

    :returns: the review rows whose stored value was replaced by a different one.
    :raises RecordReviewConflict: see above.
    """
    session.flush()
    rechecked = session.info.setdefault(RECHECKED_KEY, {})
    keys: list[tuple[SubmissionRecordType, int]] = []
    for record_type in sorted(records, key=lambda kind: kind.value):
        ids = sorted(set(records[record_type]))
        if not ids or record_type not in PRODUCT_RECORD_TYPES:
            continue
        rechecked.setdefault(record_type, set()).update(ids)
        keys.extend((record_type, record_id) for record_id in ids)
    reviews = lock_reviews(session, keys)
    before = {review.id: review.evidence_basis for review in reviews}
    changed = stamp_evidence_basis(session, reviews, losses=losses)
    _run_record_checks(session, keys)
    if transitions is not None:
        transitions.extend(
            BasisTransition(review.record_type, review.record_id, before[review.id], review.evidence_basis)
            for review in reviews
            if review.evidence_basis is not before[review.id]
        )
    return changed


def _run_record_checks(session: Session, keys: list[tuple[SubmissionRecordType, int]]) -> None:
    """Run the single-record scientific checks on the rechecked records; never raises."""
    try:
        from app.services.consistency.record_checks import run_record_checks

        run_record_checks(session, keys)
    except Exception:
        logger.exception("the scientific checks of a recheck did not run; the recheck stands")


def keep_rechecked_basis(session: Session) -> None:
    """Derive, stamp and commit the basis of the records this session rechecked, after its request rolled back.

    A refused approval derives the basis before refusing, and the rollback takes the corrected stamp with it.
    This stores it again, on its own, so the stored value agrees with the rows. An approved record that would
    lose its basis is left as it is. A failure here is logged and never replaces the refusal.
    """
    records = session.info.pop(RECHECKED_KEY, None)
    if not records:
        return
    try:
        recheck_records(session, records, losses=[])
        session.info.pop(RECHECKED_KEY, None)
        session.commit()
    except Exception:
        session.rollback()
        logger.exception("could not store the evidence basis derived by a refused request")


def recheck_dependents_of_calculations(
    session: Session, calculation_ids: Iterable[int], *, losses: list[ApprovedBasisLoss] | None = None
) -> list[RecordReview]:
    """Derive again every product record that reads one of the calculations.

    Call after the triggering rows are in the session, in the same transaction. ``losses`` is passed to
    ``recheck_records``: given, an approved record that is no longer approvable is kept as it is.

    :returns: the review rows whose stored value was replaced by a different one.
    """
    session.flush()
    return recheck_records(session, lock_dependents_of_calculations(session, calculation_ids), losses=losses)


def recheck_dependents_of_observations(session: Session, observation_ids: Iterable[int]) -> list[RecordReview]:
    """Derive again every product record that reads a calculation of one of the conformer observations.

    For a write that moves observations between conformer groups. An approved record whose derived basis is no
    longer approvable is left as it is, with the basis it was approved on; the move is not refused.

    :returns: the review rows whose stored value was replaced by a different one.
    """
    ids = sorted(set(observation_ids))
    if not ids:
        return []
    session.flush()
    calculation_ids = list(
        session.scalars(text("SELECT c.id FROM calculation c WHERE c.conformer_observation_id = ANY(:ids)"), {"ids": ids})
    )
    if not calculation_ids:
        return []
    return recheck_records(session, lock_dependents_of_calculations(session, calculation_ids), losses=[])


__all__ = [
    "CALCULATION_LINKS",
    "COMPOSITE_INPUT",
    "RECHECKED_KEY",
    "RECORD_LINKS",
    "BasisTransition",
    "CalculationLink",
    "DependentsChanged",
    "RecordLink",
    "dependents_of_calculations",
    "dependents_of_record",
    "keep_rechecked_basis",
    "lock_dependents_of_calculations",
    "recheck_dependents_of_calculations",
    "recheck_dependents_of_observations",
    "recheck_records",
]
