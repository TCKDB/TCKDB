"""RMG's atom types: which element an atom is and what bonds, lone pairs and charge it has.

A group atom names one or more types (``Cs``, ``[Cd,Ct]``). Whether a structure atom has a type is decided from its
element and the bonds around it. The definitions are those of RMG-Py's ``atomtype.py``, without the surface and
electron types; a test compares every one with the recorded RMG-Py definition. A type this table does not define is not
guessed: :func:`is_supported` is false and the family that uses it is reported as not checked. That is so for ``Cq``
and ``Siq``, which need a quadruple bond, a bond no structure here is read with.

Each feature of a type lists the values it allows; a feature left out allows any value. ``double`` counts every double
bond, ``other_double`` those to neither oxygen nor sulfur, ``oxygen_double`` and ``sulfur_double`` those to each. A
benzene bond is counted as ``benzene`` only, not as a double bond. Radical count is not part of a type; the template's
own ``u`` set tests it. A type that states a charge requires it, so a charged form of an atom is not typed as its
neutral one (a charge-separated ``[C-]#[O+]`` has neither a closed carbon nor a neutral oxygen). The generic names
(``R``, ``R!H``, ``R!H!Val7``, ``Val4`` to ``Val7``) and the element names accept any bonds and charge.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

__all__ = ["AtomEnv", "element_numbers", "has_atom_type", "is_supported", "type_matches"]


@dataclass(frozen=True)
class AtomEnv:
    """What a type test needs to know about one atom."""

    element: int
    single: int
    double: int
    triple: int
    benzene: int
    double_to_oxygen: int
    double_to_sulfur: int
    lone_pairs: int
    charge: int = 0


_Allowed = tuple[int, ...] | None  # None: any value


@dataclass(frozen=True)
class _AtomType:
    """One specific atom type: the element and the values each feature may take."""

    element: int
    single: _Allowed = None
    double: _Allowed = None
    other_double: _Allowed = None
    oxygen_double: _Allowed = None
    sulfur_double: _Allowed = None
    triple: _Allowed = None
    benzene: _Allowed = None
    lone_pairs: _Allowed = None
    charge: _Allowed = None

    def matches(self, env: AtomEnv) -> bool:
        return (
            env.element == self.element
            and (self.single is None or env.single in self.single)
            and (self.double is None or env.double in self.double)
            and (self.other_double is None or env.double - env.double_to_oxygen - env.double_to_sulfur in self.other_double)
            and (self.oxygen_double is None or env.double_to_oxygen in self.oxygen_double)
            and (self.sulfur_double is None or env.double_to_sulfur in self.sulfur_double)
            and (self.triple is None or env.triple in self.triple)
            and (self.benzene is None or env.benzene in self.benzene)
            and (self.lone_pairs is None or env.lone_pairs in self.lone_pairs)
            and (self.charge is None or env.charge in self.charge)
        )


_SPECIFIC: Final[dict[str, _AtomType]] = {
    "H0": _AtomType(1, single=(0, 1), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "H+": _AtomType(1, single=(0,), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(1,)),
    "Li0": _AtomType(3, single=(0, 1), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "Li+": _AtomType(3, single=(0,), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(1,)),
    "Ca": _AtomType(6, single=(0,), double=(0,), triple=(0,), benzene=(0,), lone_pairs=(2,), charge=(0,)),
    "Cs": _AtomType(6, single=(0, 1, 2, 3, 4), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "Csc": _AtomType(6, single=(0, 1, 2, 3), double=(0,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(1,)),
    "Cd": _AtomType(6, single=(0, 1, 2), double=(1,), other_double=(1,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "CO": _AtomType(6, single=(0, 1, 2), double=(1,), other_double=(0,), oxygen_double=(1,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "CS": _AtomType(6, single=(0, 1, 2), double=(1,), other_double=(0,), oxygen_double=(0,), sulfur_double=(1,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "Cdd": _AtomType(6, single=(0,), double=(2,), other_double=(0, 1, 2), oxygen_double=(0, 1, 2), sulfur_double=(0, 1, 2), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "Cdc": _AtomType(6, single=(0, 1), double=(1,), other_double=(0, 1), oxygen_double=(0, 1), sulfur_double=(0, 1), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(1,)),
    "Ctc": _AtomType(6, single=(0,), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(1,), benzene=(0,), lone_pairs=(0,), charge=(1,)),
    "Ct": _AtomType(6, single=(0, 1), double=(0,), triple=(1,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "Cb": _AtomType(6, single=(0, 1), double=(0,), triple=(0,), benzene=(1, 2)),
    "Cbf": _AtomType(6, single=(0,), double=(0,), triple=(0,), benzene=(3,)),
    "C2s": _AtomType(6, single=(0, 1, 2), double=(0,), triple=(0,), benzene=(0,), lone_pairs=(1,), charge=(0,)),
    "C2sc": _AtomType(6, single=(0, 1, 2, 3), double=(0,), triple=(0,), benzene=(0,), lone_pairs=(1,), charge=(-1,)),
    "C2d": _AtomType(6, single=(0,), double=(1,), triple=(0,), benzene=(0,), lone_pairs=(1,), charge=(0,)),
    "C2dc": _AtomType(6, single=(0, 1), double=(1,), triple=(0,), benzene=(0,), lone_pairs=(1,), charge=(-1,)),
    "C2tc": _AtomType(6, single=(0,), double=(0,), triple=(1,), benzene=(0,), lone_pairs=(1,), charge=(-1,)),
    "N0sc": _AtomType(7, single=(0, 1), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(3,), charge=(-2,)),
    "N1s": _AtomType(7, single=(0, 1), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(2,), charge=(0,)),
    "N1sc": _AtomType(7, single=(0, 1, 2), double=(0,), triple=(0,), benzene=(0,), lone_pairs=(2,), charge=(-1,)),
    "N1dc": _AtomType(7, single=(0,), double=(1,), triple=(0,), benzene=(0,), lone_pairs=(2,), charge=(-1,)),
    "N3s": _AtomType(7, single=(0, 1, 2, 3), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(1,), charge=(0,)),
    "N3sc": _AtomType(7, single=(0, 1, 2), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(1,), charge=(1,)),
    "N3d": _AtomType(7, single=(0, 1), double=(1,), triple=(0,), benzene=(0,), lone_pairs=(1,), charge=(0,)),
    "N3t": _AtomType(7, single=(0,), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(1,), benzene=(0,), lone_pairs=(1,), charge=(0,)),
    "N3b": _AtomType(7, single=(0,), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(2,), lone_pairs=(1,), charge=(0,)),
    "N5sc": _AtomType(7, single=(0, 1, 2, 3, 4), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(1, 2)),
    "N5dc": _AtomType(7, single=(0, 1, 2), double=(1,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(1,)),
    "N5ddc": _AtomType(7, single=(0,), double=(2,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(1,)),
    "N5dddc": _AtomType(7, single=(0,), double=(3,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(-1,)),
    "N5tc": _AtomType(7, single=(0, 1), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(1,), benzene=(0,), lone_pairs=(0,), charge=(1,)),
    "N5b": _AtomType(7, single=(0, 1), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(2,), lone_pairs=(0,), charge=(0, 1)),
    "N5bd": _AtomType(7, single=(0,), double=(1,), triple=(0,), benzene=(2,), lone_pairs=(0,), charge=(0,)),
    "Oa": _AtomType(8, single=(0,), double=(0,), triple=(0,), benzene=(0,), lone_pairs=(3,), charge=(0,)),
    "O0sc": _AtomType(8, single=(0, 1), double=(0,), triple=(0,), benzene=(0,), lone_pairs=(3,), charge=(-1,)),
    "O2s": _AtomType(8, single=(0, 1, 2), double=(0,), triple=(0,), benzene=(0,), lone_pairs=(2,), charge=(0,)),
    "O2sc": _AtomType(8, single=(0, 1), double=(0,), triple=(0,), benzene=(0,), lone_pairs=(2,), charge=(1,)),
    "O2d": _AtomType(8, single=(0,), double=(1,), triple=(0,), benzene=(0,), lone_pairs=(2,), charge=(0,)),
    "O4sc": _AtomType(8, single=(0, 1, 2, 3), double=(0,), triple=(0,), benzene=(0,), lone_pairs=(1,), charge=(1,)),
    "O4dc": _AtomType(8, single=(0, 1), double=(1,), triple=(0,), benzene=(0,), lone_pairs=(1,), charge=(1,)),
    "O4tc": _AtomType(8, single=(0,), double=(0,), triple=(1,), benzene=(0,), lone_pairs=(1,), charge=(1,)),
    "O4b": _AtomType(8, single=(0,), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(2,), lone_pairs=(1,), charge=(0,)),
    "F1s": _AtomType(9, single=(0, 1), double=(0,), triple=(0,), benzene=(0,), lone_pairs=(3,), charge=(0,)),
    "Sis": _AtomType(14, double=(0,), triple=(0,), benzene=(0,)),
    "Sid": _AtomType(14, double=(1,), oxygen_double=(0,), triple=(0,), benzene=(0,)),
    "Sidd": _AtomType(14, double=(2,), other_double=(0, 1, 2), oxygen_double=(0, 1, 2), sulfur_double=(0, 1, 2), triple=(0,), benzene=(0,)),
    "Sit": _AtomType(14, double=(0,), triple=(1,), benzene=(0,)),
    "SiO": _AtomType(14, double=(1,), oxygen_double=(1,), triple=(0,), benzene=(0,)),
    "Sib": _AtomType(14, double=(0,), triple=(0,), benzene=(2,)),
    "Sibf": _AtomType(14, double=(0,), triple=(0,), benzene=(3,)),
    "P0sc": _AtomType(15, single=(0, 1), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(3,), charge=(-2,)),
    "P1s": _AtomType(15, single=(0, 1), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(2,), charge=(0,)),
    "P1sc": _AtomType(15, single=(0, 1, 2), double=(0,), triple=(0,), benzene=(0,), lone_pairs=(2,), charge=(-1,)),
    "P1dc": _AtomType(15, single=(0,), double=(1,), triple=(0,), benzene=(0,), lone_pairs=(2,), charge=(-1,)),
    "P3s": _AtomType(15, single=(0, 1, 2, 3), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(1,), charge=(0,)),
    "P3d": _AtomType(15, single=(0, 1), double=(1,), triple=(0,), benzene=(0,), lone_pairs=(1,), charge=(0,)),
    "P3t": _AtomType(15, single=(0,), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(1,), benzene=(0,), lone_pairs=(1,), charge=(0,)),
    "P3b": _AtomType(15, single=(0,), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(2,), lone_pairs=(1,), charge=(0,)),
    "P5s": _AtomType(15, single=(0, 1, 2, 3, 4, 5), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "P5sc": _AtomType(15, single=(0, 1, 2, 3, 4, 5, 6), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(-1, 1, 2)),
    "P5d": _AtomType(15, single=(0, 1, 2, 3), double=(1,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "P5dd": _AtomType(15, single=(0, 1), double=(2,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "P5dc": _AtomType(15, single=(0, 1, 2), double=(1,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(1,)),
    "P5ddc": _AtomType(15, single=(0,), double=(2,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(1,)),
    "P5t": _AtomType(15, single=(0, 1, 2), double=(0,), triple=(1,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "P5td": _AtomType(15, single=(0,), double=(1,), triple=(1,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "P5tc": _AtomType(15, single=(0, 1), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(1,), benzene=(0,), lone_pairs=(0,), charge=(1,)),
    "P5b": _AtomType(15, single=(0, 1), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(2,), lone_pairs=(0,), charge=(0, 1)),
    "P5bd": _AtomType(15, single=(0,), double=(1,), triple=(0,), benzene=(2,), lone_pairs=(0,), charge=(0,)),
    "Sa": _AtomType(16, single=(0,), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(3,), charge=(0,)),
    "S0sc": _AtomType(16, single=(0, 1), double=(0,), triple=(0,), benzene=(0,), lone_pairs=(3,), charge=(-1,)),
    "S2s": _AtomType(16, single=(0, 1, 2), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(2,), charge=(0,)),
    "S2sc": _AtomType(16, single=(0, 1, 2, 3), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(2,), charge=(-1, 1)),
    "S2d": _AtomType(16, single=(0,), double=(1,), triple=(0,), benzene=(0,), lone_pairs=(2,), charge=(0,)),
    "S2dc": _AtomType(16, single=(0, 1), double=(1, 2), triple=(0,), benzene=(0,), lone_pairs=(2,), charge=(-1,)),
    "S2tc": _AtomType(16, single=(0,), double=(0,), triple=(1,), benzene=(0,), lone_pairs=(2,), charge=(-1,)),
    "S4s": _AtomType(16, single=(0, 1, 2, 3, 4), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(1,), charge=(0,)),
    "S4sc": _AtomType(16, single=(0, 1, 2, 3, 4, 5), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(1,), charge=(-1, 1)),
    "S4d": _AtomType(16, single=(0, 1, 2), double=(1,), triple=(0,), benzene=(0,), lone_pairs=(1,), charge=(0,)),
    "S4dd": _AtomType(16, single=(0,), double=(2,), triple=(0,), benzene=(0,), lone_pairs=(1,), charge=(0,)),
    "S4dc": _AtomType(16, single=(0, 1, 2, 3, 4, 5), double=(1, 2), triple=(0,), benzene=(0,), lone_pairs=(1,), charge=(-1, 1)),
    "S4b": _AtomType(16, single=(0,), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(2,), lone_pairs=(1,), charge=(0,)),
    "S4t": _AtomType(16, single=(0, 1), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(1,), benzene=(0,), lone_pairs=(1,), charge=(0,)),
    "S4tdc": _AtomType(16, single=(0, 1, 2), double=(0, 1, 2), triple=(1, 2), benzene=(0,), lone_pairs=(1,), charge=(-1, 1)),
    "S6s": _AtomType(16, single=(0, 1, 2, 3, 4, 5, 6), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "S6sc": _AtomType(16, single=(0, 1, 2, 3, 4, 5, 6, 7), double=(0,), other_double=(0,), oxygen_double=(0,), sulfur_double=(0,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(-1, 1, 2)),
    "S6d": _AtomType(16, single=(0, 1, 2, 3, 4), double=(1,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "S6dd": _AtomType(16, single=(0, 1, 2), double=(2,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "S6ddd": _AtomType(16, single=(0,), double=(3,), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "S6dc": _AtomType(16, single=(0, 1, 2, 3, 4, 5), double=(1, 2, 3), triple=(0,), benzene=(0,), lone_pairs=(0,), charge=(-1, 1, 2)),
    "S6t": _AtomType(16, single=(0, 1, 2, 3), double=(0,), triple=(1,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "S6td": _AtomType(16, single=(0, 1), double=(1,), triple=(1,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "S6tt": _AtomType(16, single=(0,), double=(0,), triple=(2,), benzene=(0,), lone_pairs=(0,), charge=(0,)),
    "S6tdc": _AtomType(16, single=(0, 1, 2, 3, 4), double=(0, 1, 2), triple=(1, 2), benzene=(0,), lone_pairs=(0,), charge=(-1, 1)),
    "Cl1s": _AtomType(17, single=(0, 1), double=(0,), triple=(0,), benzene=(0,), lone_pairs=(3,), charge=(0,)),
    "Br1s": _AtomType(35, single=(0, 1), double=(0,), triple=(0,), benzene=(0,), lone_pairs=(3,), charge=(0,)),
    "I1s": _AtomType(53, single=(0, 1), double=(0,), triple=(0,), benzene=(0,), lone_pairs=(3,), charge=(0,)),
}

_ELEMENT_ONLY: Final = {
    "H": 1,
    "He": 2,
    "Li": 3,
    "C": 6,
    "N": 7,
    "O": 8,
    "F": 9,
    "Ne": 10,
    "Si": 14,
    "P": 15,
    "S": 16,
    "Cl": 17,
    "Ar": 18,
    "Br": 35,
    "I": 53,
}

_HALOGENS: Final = frozenset({9, 17, 35, 53})

#: Generic names that stand for a set of elements. ``R`` and ``R!H`` are handled apart: they leave the element open.
_ELEMENT_SETS: Final[dict[str, frozenset[int]]] = {
    "R!H!Val7": frozenset(_ELEMENT_ONLY.values()) - _HALOGENS - {1},
    "Val4": frozenset({6, 14}),
    "Val5": frozenset({7, 15}),
    "Val6": frozenset({8, 16}),
    "Val7": _HALOGENS,
    **{name: frozenset({number}) for name, number in _ELEMENT_ONLY.items()},
}


_BY_ELEMENT: Final[dict[int, tuple[_AtomType, ...]]] = {
    element: tuple(t for t in _SPECIFIC.values() if t.element == element) for element in {t.element for t in _SPECIFIC.values()}
}


def has_atom_type(env: AtomEnv) -> bool:
    """Whether some specific type describes the atom; an element with no specific type here is taken as typed."""
    types = _BY_ELEMENT.get(env.element)
    return types is None or any(t.matches(env) for t in types)


def is_supported(name: str) -> bool:
    return name in ("R", "R!H") or name in _ELEMENT_SETS or name in _SPECIFIC


def element_numbers(names: frozenset[str]) -> frozenset[int] | None:
    """The atomic numbers a set of types can stand for, or ``None`` when any element can."""
    numbers: set[int] = set()
    for name in names:
        if name in ("R", "R!H"):
            return None
        if name in _SPECIFIC:
            numbers.add(_SPECIFIC[name].element)
        else:
            numbers |= _ELEMENT_SETS[name]
    return frozenset(numbers)


def type_matches(names: frozenset[str], env: AtomEnv) -> bool:
    """Whether the atom has any of the named types."""
    for name in names:
        specific = _SPECIFIC.get(name)
        if specific is not None:
            if specific.matches(env):
                return True
        elif name == "R" or (name == "R!H" and env.element != 1) or env.element in _ELEMENT_SETS.get(name, ()):
            return True
    return False
