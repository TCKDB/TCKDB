"""The surface a pressure-dependent network lies on: the summed composition and charge of any one of its states.

The key is ``<Hill formula>.q<charge>``, e.g. ``H4N2.q0`` or ``CHO2.q-1``. A free electron adds charge and no atoms.
A pseudo species has no composition, so a state holding one has no key; nor has a state with no atoms.

* The key counts an isotope as its element, so an isotopologue network shares the key of the unlabelled one.
* Two states of one network must also hold the same count of each labelled isotope (:class:`StateSurface`).

Spin multiplicity and electronic state are not part of the key. Only state participants are counted: not a bath
gas, not a species the network lists in another role.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from app.chemistry.species import element_counts_from_smiles, format_element_counts, isotope_substitutions

__all__ = [
    "SURFACE_KEY_PATTERN",
    "StateSurface",
    "SurfaceUndetermined",
    "format_surface_key",
    "normalize_surface_key",
    "state_surface",
    "state_surface_key",
]

_CHARGE = r"(0|-?[1-9][0-9]*)"

#: What ``ck_network_surface_key_format`` accepts: exactly what :func:`format_surface_key` writes.
SURFACE_KEY_PATTERN = rf"^([A-Z][a-z]?([2-9]|[1-9][0-9]+)?)+\.q{_CHARGE}$"

#: A key as a caller may write it: any element order, an element repeated, a count of 1 written out.
_WRITTEN = re.compile(rf"((?:[A-Z][a-z]?(?:[1-9][0-9]*)?)+)\.q{_CHARGE}")
_TERM = re.compile(r"([A-Z][a-z]?)([1-9][0-9]*)?")

_PSEUDO = "pseudo"
_ELECTRON = "electron"


class SurfaceUndetermined(ValueError):
    """A state has no key: it holds a pseudo species (``reason == "pseudo"``) or no atoms (``"no_atoms"``)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def format_surface_key(atoms: Mapping[str, int], charge: int) -> str:
    """``<Hill formula>.q<charge>`` of an element count and a total charge."""
    return f"{format_element_counts(atoms)}.q{charge}"


def normalize_surface_key(written: str) -> str:
    """The stored form of a key a caller wrote: elements in Hill order, repeated elements merged.

    :raises ValueError: ``written`` is not ``<formula>.q<integer charge>``.
    """

    match = _WRITTEN.fullmatch(written)
    if match is None:
        raise ValueError(
            "a surface key is `<formula>.q<charge>`, such as `H4N2.q0` or `CHO2.q-1`: element symbols with their "
            "counts, then `.q` and the total charge as an integer with no `+`, no `-0` and no leading zeros"
        )
    atoms: Counter[str] = Counter()
    for element, count in _TERM.findall(match.group(1)):
        atoms[element] += int(count or 1)
    return format_surface_key(atoms, int(match.group(2)))


@dataclass(frozen=True)
class StateSurface:
    """One state's surface key and its labelled isotopes; two states of a network must be equal in both."""

    key: str
    #: Sorted ``((element, mass number), count)`` of the atoms that are not at their most abundant isotope.
    isotopes: tuple[tuple[tuple[str, int], int], ...] = ()

    @property
    def isotopic_key(self) -> str:
        """The key with each labelled isotope written apart, e.g. ``H2[2H]2N2.q0``."""
        if not self.isotopes:
            return self.key
        formula, charge = self.key.rsplit(".q", 1)
        labelled: dict[str, list[tuple[int, int]]] = {}
        for (element, mass_number), count in self.isotopes:
            labelled.setdefault(element, []).append((mass_number, count))
        parts: list[str] = []
        for element, count in _TERM.findall(formula):
            plain = int(count or 1) - sum(n for _, n in labelled.get(element, ()))
            if plain:
                parts.append(f"{element}{plain if plain > 1 else ''}")
            parts.extend(f"[{mass}{element}]{n if n > 1 else ''}" for mass, n in labelled.get(element, ()))
        return f"{''.join(parts)}.q{charge}"


def state_surface(participants: Iterable[tuple[Any, str, int, int, str | None]]) -> StateSurface:
    """The surface of one state.

    :param participants: ``(kind, smiles, charge, stoichiometry, isotope_key)`` of each participant: the kind
        (a ``MoleculeKind`` or its value), SMILES and charge of its species, and its entry's isotope key.
    :raises SurfaceUndetermined: A participant is a pseudo species, or the state has no atoms.
    :raises ValueError: A SMILES cannot be parsed.
    """

    atoms: Counter[str] = Counter()
    isotopes: Counter[tuple[str, int]] = Counter()
    total_charge = 0
    for kind, smiles, charge, stoichiometry, isotope_key in participants:
        kind = getattr(kind, "value", kind)
        if kind == _PSEUDO:
            raise SurfaceUndetermined("pseudo")
        total_charge += stoichiometry * charge
        if kind == _ELECTRON:
            continue
        for element, count in element_counts_from_smiles(smiles).items():
            atoms[element] += stoichiometry * count
        if isotope_key:
            for labelled, count in isotope_substitutions(isotope_key).items():
                isotopes[labelled] += stoichiometry * count
    if not any(atoms.values()):
        raise SurfaceUndetermined("no_atoms")
    return StateSurface(format_surface_key(atoms, total_charge), tuple(sorted(isotopes.items())))


def state_surface_key(participants: Iterable[tuple[Any, str, int, int]]) -> str:
    """The surface key of one state, from ``(kind, smiles, charge, stoichiometry)`` of each participant's species.

    :raises SurfaceUndetermined: A participant is a pseudo species, or the state has no atoms.
    :raises ValueError: A SMILES cannot be parsed.
    """

    return state_surface((*row, None) for row in participants).key
