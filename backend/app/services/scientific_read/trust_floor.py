"""Trust verdicts that rest only on the evidence the active read profile does not withhold.

A trust fragment is a checklist over the evidence graph of one record ("is there a transition-state optimisation, an
IRC, a geometry validation?"). The evaluators are pure over the ORM graph they are handed, and that graph includes
calculations the evidence rule withholds. Handed as it is, a curated fragment would say ``ts_optimization_present: passed``
for an entry whose only optimisation is withheld: the same existence oracle the ``has_opt`` flag was.

This covers kinetics, transition-state entries, thermo, statmech and transport. For a product record the withheld
calculations are its source links, the optimisations those sources ran on and, for statmech, the scan calculations of
its torsions.

The calculations a record's checklist reads are its linked evidence, so only a ``rejected`` or
``deprecated`` one is taken out; an unreviewed one is read, as the box and the evidence counts beside the badge already read it.
(The record floor still decides which entries and kinetics records a list returns; it does not decide what a returned one
rests on.)

Under a profile with a floor the evaluators are therefore run on the same graph with the withheld calculations taken out of the
collections they walk, and the collections are put back afterwards (``set_committed_value`` records no change, so
nothing is flushed and the session's objects are exactly as they were). With no floor nothing is looked up and nothing
is swapped, so the exploratory verdict is the one it always was.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy.orm import Session, object_session
from sqlalchemy.orm.attributes import set_committed_value

from app.db.models.common import SubmissionRecordType
from app.db.models.kinetics import Kinetics
from app.db.models.statmech import Statmech
from app.db.models.thermo import Thermo
from app.db.models.transition_state import TransitionStateEntry
from app.db.models.transport import Transport
from app.services.scientific_read.common import ids_withheld_as_evidence
from app.services.scientific_read.profile import current_read_profile
from app.services.trust import (
    EvidenceEvaluation,
    TransitionStateTrustContext,
    evaluate_loaded_kinetics,
    evaluate_loaded_statmech,
    evaluate_loaded_thermo,
    evaluate_loaded_transition_state_entry,
    evaluate_loaded_transport,
)


def _hidden_calculation_ids(session: Session | None, calculations: Iterator[Any] | list[Any]) -> set[int]:
    if session is None:
        return set()
    ids = {c.id for c in calculations if c is not None}
    return ids_withheld_as_evidence(session, record_type=SubmissionRecordType.calculation, record_ids=ids)


@contextmanager
def _swapped(swaps: list[tuple[Any, str, Any]]) -> Iterator[None]:
    """Replace loaded collections for the duration of the block, then restore them."""
    saved = [(obj, attr, getattr(obj, attr)) for obj, attr, _ in swaps]
    try:
        for obj, attr, value in swaps:
            set_committed_value(obj, attr, value)
        yield
    finally:
        for obj, attr, value in reversed(saved):
            set_committed_value(obj, attr, value)


@contextmanager
def transition_state_entry_without_hidden_calculations(entry: TransitionStateEntry) -> Iterator[None]:
    """The entry's calculation graph with the calculations the profile hides taken out (see the module docstring)."""
    if current_read_profile().review_floor is None:
        yield
        return
    direct = list(entry.calculations)
    related: list[Any] = list(direct)
    for calc in direct:
        related.extend(dep.parent_calculation for dep in calc.child_dependencies)
        related.extend(dep.child_calculation for dep in calc.parent_dependencies)
    hidden = _hidden_calculation_ids(object_session(entry), related)
    if not hidden:
        yield
        return
    visible = [c for c in direct if c.id not in hidden]
    swaps: list[tuple[Any, str, Any]] = [(entry, "calculations", visible)]
    for calc in visible:
        swaps.append(
            (calc, "child_dependencies", [d for d in calc.child_dependencies if d.parent_calculation_id not in hidden])
        )
        swaps.append(
            (calc, "parent_dependencies", [d for d in calc.parent_dependencies if d.child_calculation_id not in hidden])
        )
    with _swapped(swaps):
        yield


@contextmanager
def kinetics_without_hidden_calculations(kinetics: Kinetics) -> Iterator[None]:
    """The kinetics record's source-calculation links, and the parents they rest on, with hidden calculations taken out."""
    if current_read_profile().review_floor is None:
        yield
        return
    links = list(kinetics.source_calculations)
    calcs = [link.calculation for link in links if link.calculation is not None]
    related: list[Any] = list(calcs)
    for calc in calcs:
        related.extend(dep.parent_calculation for dep in calc.child_dependencies)
    hidden = _hidden_calculation_ids(object_session(kinetics), related)
    if not hidden:
        yield
        return
    visible = [lk for lk in links if lk.calculation_id not in hidden]
    swaps: list[tuple[Any, str, Any]] = [(kinetics, "source_calculations", visible)]
    for link in visible:
        if link.calculation is not None:
            swaps.append(
                (
                    link.calculation,
                    "child_dependencies",
                    [d for d in link.calculation.child_dependencies if d.parent_calculation_id not in hidden],
                )
            )
    with _swapped(swaps):
        yield


def _source_link_swaps(
    record: Thermo | Statmech | Transport, extra_calculations: list[Any] | None = None
) -> tuple[list[tuple[Any, str, Any]], set[int]]:
    """The swaps that take the withheld calculations out of a product record's source links and their parent opts.

    ``extra_calculations`` are further calculations the record's checklist reads (a statmech torsion's scan); they
    are looked up with the rest so one query answers for all. Returns no swaps when nothing is withheld.
    """
    links = list(record.source_calculations)
    calcs = [link.calculation for link in links if link.calculation is not None]
    related: list[Any] = [*calcs, *(extra_calculations or [])]
    for calc in calcs:
        related.extend(dep.parent_calculation for dep in calc.child_dependencies)
    hidden = _hidden_calculation_ids(object_session(record), related)
    if not hidden:
        return [], hidden
    visible = [lk for lk in links if lk.calculation_id not in hidden]
    swaps: list[tuple[Any, str, Any]] = [(record, "source_calculations", visible)]
    for link in visible:
        if link.calculation is not None:
            swaps.append(
                (
                    link.calculation,
                    "child_dependencies",
                    [d for d in link.calculation.child_dependencies if d.parent_calculation_id not in hidden],
                )
            )
    return swaps, hidden


@contextmanager
def thermo_without_hidden_calculations(thermo: Thermo) -> Iterator[None]:
    """The thermo record's source-calculation links, and the parents they rest on, with hidden calculations taken out."""
    if current_read_profile().review_floor is None:
        yield
        return
    swaps, _ = _source_link_swaps(thermo)
    with _swapped(swaps):
        yield


@contextmanager
def transport_without_hidden_calculations(transport: Transport) -> Iterator[None]:
    """The transport record's source-calculation links, and the parents they rest on, with hidden calculations taken out."""
    if current_read_profile().review_floor is None:
        yield
        return
    swaps, _ = _source_link_swaps(transport)
    with _swapped(swaps):
        yield


@contextmanager
def statmech_without_hidden_calculations(statmech: Statmech) -> Iterator[None]:
    """The statmech record's source links, the parents they rest on and its torsion scans, with hidden ones taken out."""
    if current_read_profile().review_floor is None:
        yield
        return
    torsions = list(statmech.torsions)
    scans = [t.source_scan_calculation for t in torsions if t.source_scan_calculation is not None]
    swaps, hidden = _source_link_swaps(statmech, scans)
    for torsion in torsions:
        if torsion.source_scan_calculation_id in hidden:
            swaps.append((torsion, "source_scan_calculation", None))
            swaps.append((torsion, "source_scan_calculation_id", None))
    with _swapped(swaps):
        yield


def evaluate_shown_transition_state_entry(
    entry: TransitionStateEntry | None, *, context: TransitionStateTrustContext
) -> EvidenceEvaluation:
    """:func:`evaluate_loaded_transition_state_entry` over the calculations the active profile shows.

    ``context`` is required, with no default: it is the scoped assessment the caller ran (or declined to run) under
    the same profile, and a pinned calculation the profile hides is simply not in the shown graph.
    """
    if entry is None:
        return evaluate_loaded_transition_state_entry(entry, context=context)
    with transition_state_entry_without_hidden_calculations(entry):
        return evaluate_loaded_transition_state_entry(entry, context=context)


def evaluate_shown_kinetics(kinetics: Kinetics | None) -> EvidenceEvaluation:
    """:func:`evaluate_loaded_kinetics` over the source calculations the active profile shows."""
    if kinetics is None:
        return evaluate_loaded_kinetics(kinetics)
    with kinetics_without_hidden_calculations(kinetics):
        return evaluate_loaded_kinetics(kinetics)


def evaluate_shown_thermo(thermo: Thermo | None) -> EvidenceEvaluation:
    """:func:`evaluate_loaded_thermo` over the source calculations the active profile shows."""
    if thermo is None:
        return evaluate_loaded_thermo(thermo)
    with thermo_without_hidden_calculations(thermo):
        return evaluate_loaded_thermo(thermo)


def evaluate_shown_statmech(statmech: Statmech | None) -> EvidenceEvaluation:
    """:func:`evaluate_loaded_statmech` over the source calculations and torsion scans the active profile shows."""
    if statmech is None:
        return evaluate_loaded_statmech(statmech)
    with statmech_without_hidden_calculations(statmech):
        return evaluate_loaded_statmech(statmech)


def evaluate_shown_transport(transport: Transport | None) -> EvidenceEvaluation:
    """:func:`evaluate_loaded_transport` over the source calculations the active profile shows."""
    if transport is None:
        return evaluate_loaded_transport(transport)
    with transport_without_hidden_calculations(transport):
        return evaluate_loaded_transport(transport)


__all__: list[str] = [
    "evaluate_shown_kinetics",
    "evaluate_shown_statmech",
    "evaluate_shown_thermo",
    "evaluate_shown_transition_state_entry",
    "evaluate_shown_transport",
    "kinetics_without_hidden_calculations",
    "statmech_without_hidden_calculations",
    "thermo_without_hidden_calculations",
    "transition_state_entry_without_hidden_calculations",
    "transport_without_hidden_calculations",
]
