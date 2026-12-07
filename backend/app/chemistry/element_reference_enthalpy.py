"""Enthalpy increment H(298.15 K) - H(0 K) of each element in its standard reference state.

Source
------
NIST-JANAF Thermochemical Tables, 4th ed. (Chase, J. Phys. Chem. Ref. Data, Monograph 9, 1998; NIST SRD 13,
doi:10.18434/T42S31), the ``(ref)`` table of each element: ``-(H - H(Tr))`` at 0 K, Tr = 298.15 K, in kJ/mol of the
reference-state formula unit (Br2 is the liquid, I2 the crystal). Every value below is that one column of that one
database.

Scope: H through Ar and Br and I, the elements :mod:`app.chemistry.atomic_ground_terms` covers. An element not in
this table has no increment here and is never assumed one.
"""

from __future__ import annotations

from dataclasses import dataclass

SOURCE_LABEL = "NIST-JANAF 1998"
SOURCE = "NIST-JANAF Thermochemical Tables, 4th ed. (Chase 1998), H(298.15 K) - H(0 K) of the reference state"


@dataclass(frozen=True)
class ElementReference:
    """The reference-state species of one element and its increment per formula unit of that species."""

    reference_state: str
    increment_kj_mol: float
    atoms_per_formula_unit: int


def _ref(state: str, increment: float, atoms: int = 1) -> ElementReference:
    return ElementReference(state, increment, atoms)


ELEMENT_REFERENCE_ENTHALPY: dict[str, ElementReference] = {
    "H": _ref("H2(g)", 8.467, 2),
    "He": _ref("He(g)", 6.197),
    "Li": _ref("Li(cr)", 4.622),
    "Be": _ref("Be(cr)", 1.932),
    "B": _ref("B(cr)", 1.214),
    "C": _ref("C(graphite)", 1.051),
    "N": _ref("N2(g)", 8.670, 2),
    "O": _ref("O2(g)", 8.683, 2),
    "F": _ref("F2(g)", 8.825, 2),
    "Ne": _ref("Ne(g)", 6.197),
    "Na": _ref("Na(cr)", 6.447),
    "Mg": _ref("Mg(cr)", 4.998),
    "Al": _ref("Al(cr)", 4.539),
    "Si": _ref("Si(cr)", 3.218),
    "P": _ref("P(cr)", 5.360),
    "S": _ref("S(cr)", 4.412),
    "Cl": _ref("Cl2(g)", 9.181, 2),
    "Ar": _ref("Ar(g)", 6.197),
    "Br": _ref("Br2(l)", 24.509, 2),
    "I": _ref("I2(cr)", 13.198, 2),
}


def increment_per_atom_kj_mol(element: str) -> float | None:
    """The increment per atom of ``element``, or None when the element is not in the table."""
    row = ELEMENT_REFERENCE_ENTHALPY.get(element)
    return None if row is None else row.increment_kj_mol / row.atoms_per_formula_unit
