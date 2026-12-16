"""An operator-supplied table of reference standard enthalpies of formation, read for comparison only.

The file is never part of the repository or the image: the operator puts it on the server and names it in
``REFERENCE_ENTHALPY_TABLE_PATH``. This module parses it, keys each usable row by TCKDB's species identity, and hands
back one row at a time through :meth:`ReferenceTable.lookup`. It never lists, exports or logs the table.

A row is the same species as a TCKDB species entry when four things agree, all computed from the row's SMILES with the
code TCKDB uses to resolve an upload: the identity key (:func:`app.chemistry.identity_key.identity_key_of_smiles`),
the net charge, the spin multiplicity and the isotope key (:func:`app.chemistry.species.canonical_isotope_key`). Name
and formula text are never used to identify anything.

Which rows are usable:

* ``units`` is ``kJ/mol``, ``dfh_298k`` is a finite number and ``uncertainty`` is a finite number of at least zero
  or the word ``exact``;
* the row is a gas-phase row: its ``formula`` (or, when the formula carries no phase marker, its ``name``) ends in
  ``(g)`` or ``(g, <qualifier>)``;
* its SMILES is present and reads;
* its qualifier does not name a transition structure (``TS``) or a van der Waals complex (``vdW``), whose enthalpy is
  not that of the species.

The SMILES of a row carry no spin state, so the multiplicity comes from a spin word in the qualifier (``singlet`` to
``quintet``), else from the radical count of the drawing; the row records which (``multiplicity_source``). A drawing
that reads as more than a triplet is not trusted without a spin word, since the drawn radical count is a high-spin
count that is not the ground state of every atom or small radical. Where a drawing has any spin-qualified row, an
unqualified row of that drawing has no known spin state and is never matched. Any other qualifier is kept. A row is
flagged ``stereo`` when its SMILES carries stereo marks or its qualifier names a stereo form or conformer (``cis``,
``trans``, ``E``, ``Z``, ``gauche``, ...). An ortho or para word marks a nuclear-spin form only when the row shares its
whole key (identity, charge, multiplicity and isotope key) with another row, as the ortho, para and unqualified rows of
dihydrogen do; the row is then flagged ``nuclear_spin`` and the unqualified row is the value compared. Where the word
collides with no sibling it tells two different molecules apart (``o-`` and ``p-`` forms have distinct drawings), and
the row is read like any other. The caller compares an entry with a flagged row only when no plain row of the key
exists and the entry agrees, which for these flags means it does not compare. Two plain rows left for one species are
reported as ambiguous by the caller.
"""

from __future__ import annotations

import csv
import math
import os
import re
import threading
from dataclasses import dataclass, replace

from rdkit import rdBase

from app.chemistry.identity_key import identity_key_of_smiles
from app.chemistry.species import (
    canonical_isotope_key,
    electron_count,
    formal_charge,
    identity_mol_from_smiles,
    multiplicity_parity_allowed,
    spin_multiplicity,
)

#: The columns of the table, in order; any other header is refused.
HEADER = ("atct_id", "name", "formula", "smiles", "dfh_0k", "dfh_298k", "uncertainty", "units", "molar_mass")

REASON_NOT_CONFIGURED = "reference_table_not_configured"
REASON_UNREADABLE = "reference_table_unreadable"
REASON_HEADER_MISMATCH = "reference_table_header_mismatch"
REASON_TOO_LARGE = "reference_table_too_large"

#: Largest file read, in bytes.
MAX_TABLE_BYTES = 16 * 1024 * 1024

#: ``(g)`` or ``(g, qualifier)`` at the end of a formula; group 1 is the qualifier.
GAS_MARKER = re.compile(r"\(g(?:\s*,\s*([^)]*))?\)\s*$")
_ANY_MARKER = re.compile(r"\([^)]*\)\s*$")
_SPIN_WORDS = {"singlet": 1, "doublet": 2, "triplet": 3, "quartet": 4, "quintet": 5}
_SPIN_WORD = re.compile(r"\b(" + "|".join(_SPIN_WORDS) + r")\b")
_STEREO_WORD = re.compile(r"\b(cis|trans|syn|anti|gauche|eclipsed|staggered|meso|rac|e|z|r|s)\b")
_NUCLEAR_SPIN_WORD = re.compile(r"\b(ortho|para)\b")
#: A transition structure or a van der Waals complex: a row of one is not a row of the species.
_NOT_A_SPECIES_WORD = re.compile(r"\b(ts|vdw)\b")
_STEREO_SMILES_MARKS = ("@", "/", "\\")

#: Largest multiplicity a drawing alone may give a row.
MAX_DRAWN_MULTIPLICITY = 3

#: ``(identity key, charge, multiplicity, isotope key)``: what a species entry resolves to.
ReferenceKey = tuple[str, int, int, str | None]


@dataclass(frozen=True)
class ReferenceRow:
    """One usable row: the value in kJ/mol, its uncertainty (``None`` for ``exact``) and the row's own qualifier."""

    dfh_298k_kj_mol: float
    uncertainty_kj_mol: float | None
    qualifier: str | None
    multiplicity_source: str = "drawing"  # "qualifier" when a spin word set it, else "drawing"
    stereo: bool = False
    nuclear_spin: bool = False


class ReferenceTable:
    """Usable rows of one file, keyed by species identity. Offers lookup of a single key and nothing else."""

    def __init__(self, index: dict[ReferenceKey, tuple[ReferenceRow, ...]]) -> None:
        self._index = index

    @property
    def row_count(self) -> int:
        return sum(len(rows) for rows in self._index.values())

    def lookup(self, key: ReferenceKey) -> tuple[ReferenceRow, ...]:
        """The rows of ``key``: none, one, or several (an ambiguity the caller reports)."""
        return self._index.get(key, ())


def _finite(text: str) -> float | None:
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _uncertainty(text: str) -> tuple[bool, float | None]:
    """``(usable, value)``: ``exact`` is usable with no value, a finite number of at least zero with that value."""
    text = text.strip()
    if text.lower() == "exact":
        return True, None
    value = _finite(text)
    if value is None or value < 0:
        return False, None
    return True, value


def _qualifier(row: dict[str, str]) -> tuple[bool, str | None]:
    """``(is a gas row, its qualifier)``. The formula decides; the name does when the formula has no phase marker."""
    formula = (row.get("formula") or "").strip()
    name = (row.get("name") or "").strip()
    text = formula if _ANY_MARKER.search(formula) or not _ANY_MARKER.search(name) else name
    match = GAS_MARKER.search(text)
    if match is None:
        return False, None
    qualifier = (match.group(1) or "").strip().lower()
    return True, qualifier or None


def _spin_from_qualifier(qualifier: str | None) -> tuple[bool, int | None]:
    """``(readable, multiplicity)``: no spin word is readable with none; two different spin words are not readable."""
    if qualifier is None:
        return True, None
    found = set(_SPIN_WORD.findall(qualifier))
    if len(found) > 1:
        return False, None
    return True, (_SPIN_WORDS[found.pop()] if found else None)


def _parse(handle) -> ReferenceTable | None:
    reader = csv.DictReader(handle)
    if tuple(reader.fieldnames or ()) != HEADER:
        return None
    # (identity, charge, isotope key) -> rows, each with the multiplicity a spin word gave it (or None).
    groups: dict[tuple[str, int, str | None], list[tuple[int | None, int, ReferenceRow, bool]]] = {}
    for row in reader:
        if (row.get("units") or "").strip() != "kJ/mol":
            continue
        gas, qualifier = _qualifier(row)
        smiles = (row.get("smiles") or "").strip()
        value = _finite((row.get("dfh_298k") or "").strip())
        usable, uncertainty = _uncertainty(row.get("uncertainty") or "")
        readable, spin = _spin_from_qualifier(qualifier)
        if not (gas and smiles and value is not None and usable and readable):
            continue
        if qualifier and _NOT_A_SPECIES_WORD.search(qualifier):
            continue
        try:
            identity = identity_key_of_smiles(smiles)
            if not identity:
                continue
            mol = identity_mol_from_smiles(smiles)
            charge = formal_charge(mol)
            drawn = spin_multiplicity(mol)
            isotope_key = canonical_isotope_key(smiles)
            electrons = electron_count(mol, charge)
        except (ValueError, RuntimeError, TypeError):
            continue
        multiplicity = spin if spin is not None else drawn
        if spin is None and drawn > MAX_DRAWN_MULTIPLICITY:
            continue
        if not multiplicity_parity_allowed(electrons, multiplicity):
            continue
        words = qualifier or ""
        reference = ReferenceRow(
            value,
            uncertainty,
            qualifier,
            multiplicity_source="qualifier" if spin is not None else "drawing",
            stereo=any(mark in smiles for mark in _STEREO_SMILES_MARKS) or _STEREO_WORD.search(words) is not None,
        )
        ortho_para = _NUCLEAR_SPIN_WORD.search(words) is not None
        groups.setdefault((identity, charge, isotope_key), []).append((spin, multiplicity, reference, ortho_para))
    index: dict[ReferenceKey, list[tuple[ReferenceRow, bool]]] = {}
    for (identity, charge, isotope_key), members in groups.items():
        spin_stated = any(spin is not None for spin, _, _, _ in members)
        for spin, multiplicity, reference, ortho_para in members:
            if spin_stated and spin is None:
                continue  # beside a spin-qualified row, an unqualified one has no known spin state
            index.setdefault((identity, charge, multiplicity, isotope_key), []).append((reference, ortho_para))
    return ReferenceTable({key: _flag_nuclear_spin(rows) for key, rows in index.items()})


def _flag_nuclear_spin(rows: list[tuple[ReferenceRow, bool]]) -> tuple[ReferenceRow, ...]:
    """The rows of one key; an ortho or para row is flagged only when another row shares the key."""
    if len(rows) < 2:
        return tuple(row for row, _ in rows)  # alone, the word tells apart positional isomers, which have own keys
    return tuple(replace(row, nuclear_spin=True) if ortho_para else row for row, ortho_para in rows)


_lock = threading.Lock()
_cache: dict[str, tuple[tuple[int, int], ReferenceTable]] = {}


def load_reference_table(path: str | None) -> tuple[ReferenceTable | None, str | None]:
    """``(table, None)`` for a readable file, else ``(None, reason)`` with a fixed reason token.

    A parsed table is kept per file until the file's modification time or size changes. The reason never carries the
    path, an error message or any text of the file.
    """
    if not path or not path.strip():
        return None, REASON_NOT_CONFIGURED
    try:
        real = os.path.realpath(path)
        stat = os.stat(real)
        if not os.path.isfile(real):
            return None, REASON_UNREADABLE
        if stat.st_size > MAX_TABLE_BYTES:
            return None, REASON_TOO_LARGE
        signature = (stat.st_mtime_ns, stat.st_size)
        with _lock:
            cached = _cache.get(real)
            if cached is not None and cached[0] == signature:
                return cached[1], None
            with open(real, newline="", encoding="utf-8") as handle, rdBase.BlockLogs():
                table = _parse(handle)
            if table is None:
                _cache.pop(real, None)
                return None, REASON_HEADER_MISMATCH
            _cache[real] = (signature, table)
            return table, None
    except (OSError, ValueError, csv.Error):
        return None, REASON_UNREADABLE


__all__ = [
    "HEADER",
    "MAX_TABLE_BYTES",
    "REASON_HEADER_MISMATCH",
    "REASON_NOT_CONFIGURED",
    "REASON_TOO_LARGE",
    "REASON_UNREADABLE",
    "ReferenceKey",
    "ReferenceRow",
    "ReferenceTable",
    "load_reference_table",
]
