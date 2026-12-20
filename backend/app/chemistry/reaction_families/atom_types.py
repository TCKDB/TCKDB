"""RMG atom types, defined here by element and bond pattern, for the types the implemented families use.

A group atom names one or more types (``Cs``, ``[Cd,Ct]``). Whether a structure atom has a type is decided from its
element and the bonds around it. A type this table does not define is not guessed: :func:`is_supported` is false and
the family that uses it is reported as not checked.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

__all__ = ["AtomEnv", "element_numbers", "is_supported", "type_matches"]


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


_ELEMENT_ONLY: Final = {
    "H": 1,
    "C": 6,
    "N": 7,
    "O": 8,
    "F": 9,
    "Li": 3,
    "Si": 14,
    "P": 15,
    "S": 16,
    "Cl": 17,
    "Br": 35,
    "I": 53,
}

_Test = Callable[[AtomEnv], bool]


def _no_multiple(env: AtomEnv) -> bool:
    return env.double == 0 and env.triple == 0 and env.benzene == 0


def _only_carbon_double(env: AtomEnv) -> bool:
    return env.double == 1 and env.triple == 0 and env.benzene == 0


_TESTS: Final[dict[str, _Test]] = {
    "R": lambda env: True,
    "R!H": lambda env: env.element != 1,
    "Cs": lambda env: env.element == 6 and _no_multiple(env),
    "Cd": lambda env: env.element == 6 and _only_carbon_double(env) and not env.double_to_oxygen and not env.double_to_sulfur,
    "CO": lambda env: env.element == 6 and _only_carbon_double(env) and env.double_to_oxygen == 1,
    "CS": lambda env: env.element == 6 and _only_carbon_double(env) and env.double_to_sulfur == 1,
    "Ct": lambda env: env.element == 6 and env.triple == 1 and env.double == 0 and env.benzene == 0,
    "Cb": lambda env: env.element == 6 and env.benzene >= 2,
    "C2s": lambda env: env.element == 6 and _no_multiple(env) and env.single == 2 and env.lone_pairs == 1,
    "Sis": lambda env: env.element == 14 and _no_multiple(env),
    "Sid": lambda env: env.element == 14 and _only_carbon_double(env),
    "O2s": lambda env: env.element == 8 and _no_multiple(env),
    "O2d": lambda env: env.element == 8 and env.double == 1 and env.triple == 0,
    "S2s": lambda env: env.element == 16 and _no_multiple(env),
    "S2d": lambda env: env.element == 16 and env.double == 1 and env.triple == 0,
}


def is_supported(name: str) -> bool:
    return name in _ELEMENT_ONLY or name in _TESTS


def element_numbers(names: frozenset[str]) -> frozenset[int] | None:
    """The atomic numbers a set of types can stand for, or ``None`` when any element can."""
    numbers: set[int] = set()
    for name in names:
        if name in ("R", "R!H"):
            return None
        if name in _ELEMENT_ONLY:
            numbers.add(_ELEMENT_ONLY[name])
        elif name in ("Cs", "Cd", "CO", "CS", "Ct", "Cb", "C2s"):
            numbers.add(6)
        elif name in ("Sis", "Sid"):
            numbers.add(14)
        elif name in ("O2s", "O2d"):
            numbers.add(8)
        elif name in ("S2s", "S2d"):
            numbers.add(16)
    return frozenset(numbers)


def type_matches(names: frozenset[str], env: AtomEnv) -> bool:
    """Whether the atom has any of the named types."""
    for name in names:
        number = _ELEMENT_ONLY.get(name)
        if number is not None:
            if env.element == number:
                return True
        elif _TESTS[name](env):
            return True
    return False
