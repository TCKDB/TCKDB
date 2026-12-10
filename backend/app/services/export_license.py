"""How a bulk export states the licences of the records it writes.

A tally collects the licence of every record a file holds; its counts and notices go in the file's header, and a
text format writes them as a leading block of comments. A record whose licence cites a notice is marked
``license=<identifier>`` where the format has a comment to carry it.
"""

from __future__ import annotations

import textwrap
from collections.abc import Iterable
from typing import Any

from app.services.data_license import RecordLicense, default_license, license_counts, notices_for

#: Columns a licence comment line may fill, comment marker included.
COMMENT_WIDTH = 78


class LicenseTally:
    """The licences of the records one file or stream holds."""

    def __init__(self, licenses: Iterable[RecordLicense] = ()) -> None:
        self._licenses: list[RecordLicense] = list(licenses)
        self._by_ref: dict[str, str] = {}

    def add(self, lic: RecordLicense | None, ref: str | None = None) -> None:
        """Count one record, and map its public ``ref`` to its licence. A record with no stated licence reads the house default."""
        lic = lic if lic is not None else default_license()
        self._licenses.append(lic)
        if ref is not None:
            self._by_ref[ref] = lic.identifier

    def extend(self, other: LicenseTally) -> None:
        self._licenses.extend(other._licenses)
        self._by_ref.update(other._by_ref)

    @property
    def counts(self) -> dict[str, int]:
        return license_counts(self._licenses)

    @property
    def notices(self) -> dict[str, str]:
        return notices_for(self._licenses)

    @property
    def by_ref(self) -> dict[str, str]:
        """Record ref -> licence identifier, for every record added with a ref, in ref order."""
        return dict(sorted(self._by_ref.items()))


def marker(lic: RecordLicense | None) -> str:
    """`` license=<identifier>`` for a record whose licence cites a notice, else nothing."""
    return f" license={lic.identifier}" if lic is not None and lic.notice_key is not None else ""


def reference_marker(facts: Any) -> str:
    """`` tier=reference literature=<ref>`` for a reference-tier record the caller named, else nothing.

    ``facts`` is the record's ``reference`` (``None`` for a scientific record). The marker sits on a comment, never on
    a data line.
    """
    if facts is None:
        return ""
    return " tier=reference" + (f" literature={facts.literature_ref}" if facts.literature_ref else "")


def reference_text(count: int) -> list[str]:
    """The statement a file carries about the reference-tier records it holds, as plain lines (none when it holds none)."""
    if not count:
        return []
    return [
        f"This file holds {count} reference-tier record{'s' if count != 1 else ''} (not backed by calculations "
        "with output files); each is marked on its own comment line."
    ]


def reference_header(count: int, *, prefix: str = "!") -> list[str]:
    """:func:`reference_text` as the comment line that opens a text file."""
    return [f"{prefix} {line}" for line in reference_text(count)]


def _paragraphs(text: str) -> list[str]:
    return [p for p in text.split("\n\n") if p.strip()]


def license_text(tally: LicenseTally) -> list[str]:
    """The statement a file carries about its records' licences, as plain lines (a blank line separates paragraphs).

    Empty when the file holds no record: there is nothing to license."""
    if not tally.counts:
        return []
    counts = ", ".join(f"{identifier} ({n} record{'s' if n != 1 else ''})" for identifier, n in tally.counts.items())
    lines = textwrap.wrap(f"TCKDB data license of the records in this file: {counts}.", width=COMMENT_WIDTH - 4, break_on_hyphens=False, break_long_words=False)
    for key, text in tally.notices.items():
        lines += ["", f"Notice ({key}):"]
        for number, paragraph in enumerate(_paragraphs(text)):
            if number:
                lines.append("")
            lines += textwrap.wrap(" ".join(paragraph.split()), width=COMMENT_WIDTH - 4, break_on_hyphens=False, break_long_words=False)
    return lines


def comment_lines(tally: LicenseTally, *, prefix: str = "!") -> list[str]:
    """:func:`license_text` as a block of comments that heads a text file."""
    return [f"{prefix} {line}".rstrip() for line in license_text(tally)]


__all__ = [
    "COMMENT_WIDTH",
    "LicenseTally",
    "comment_lines",
    "license_text",
    "marker",
    "reference_header",
    "reference_marker",
    "reference_text",
]
