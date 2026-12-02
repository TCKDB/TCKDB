"""The surface a pressure-dependent network lies on: the summed composition and charge of any one of its states.

The key is ``<Hill formula>.q<charge>``, e.g. ``H4N2.q0`` or ``CHO2.q-1``. Isotopes count as their element, a free
electron adds charge and no atoms, and a pseudo species has no composition, so a state holding one has no key.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from typing import Any

from app.chemistry.species import element_counts_from_smiles, format_element_counts

__all__ = ["SURFACE_KEY_PATTERN", "SurfaceUndetermined", "state_surface_key"]

#: What ``ck_network_surface_key_format`` accepts.
SURFACE_KEY_PATTERN = r"^([A-Z][a-z]?[0-9]*)*\.q-?[0-9]+$"

_PSEUDO = "pseudo"
_ELECTRON = "electron"


class SurfaceUndetermined(ValueError):
    """A state holds a pseudo species, so its composition is not known."""


def state_surface_key(participants: Iterable[tuple[Any, str, int, int]]) -> str:
    """The surface key of one state.

    :param participants: ``(kind, smiles, charge, stoichiometry)`` of each participant's species; ``kind`` is a
        ``MoleculeKind`` or its value.
    :raises SurfaceUndetermined: A participant is a pseudo species.
    :raises ValueError: A molecule's SMILES cannot be parsed.
    """

    atoms: Counter[str] = Counter()
    total_charge = 0
    for kind, smiles, charge, stoichiometry in participants:
        kind = getattr(kind, "value", kind)
        if kind == _PSEUDO:
            raise SurfaceUndetermined(smiles)
        total_charge += stoichiometry * charge
        if kind == _ELECTRON:
            continue
        for element, count in element_counts_from_smiles(smiles).items():
            atoms[element] += stoichiometry * count
    return f"{format_element_counts(atoms)}.q{total_charge}"

