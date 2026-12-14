"""The terms of a PLOG record, from its ``kinetics_plog`` rows.

A plain ``plog`` record keeps its one table in term 0; a ``multi_plog`` record numbers its tables from 1. The
functions take any rows with ``term_index``, ``entry_index`` and ``pressure_bar``.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, TypeVar

Row = TypeVar("Row")


def plog_terms_of(entries: Iterable[Any]) -> list[tuple[int, list[Any]]]:
    """``(term_index, entries)`` in term order, each term's entries in ``entry_index`` order."""
    grouped: dict[int, list[Any]] = {}
    for entry in entries:
        grouped.setdefault(entry.term_index, []).append(entry)
    return [
        (term_index, sorted(rows, key=lambda row: row.entry_index)) for term_index, rows in sorted(grouped.items())
    ]


def plog_term_spans(entries: Iterable[Any]) -> list[tuple[float, float]]:
    """The lowest and highest fitted pressure of each term, in term order."""
    return [
        (min(row.pressure_bar for row in rows), max(row.pressure_bar for row in rows))
        for _, rows in plog_terms_of(entries)
    ]


def plog_pressure_window(entries: Iterable[Any]) -> tuple[float, float] | None:
    """The pressures every term was fitted over: the highest lowest and the lowest highest.

    For a plain PLOG record, its own lowest and highest pressure. ``None`` with no entries or when the terms' ranges
    do not overlap.
    """
    spans = plog_term_spans(entries)
    if not spans:
        return None
    low, high = max(span[0] for span in spans), min(span[1] for span in spans)
    return (low, high) if low <= high else None
