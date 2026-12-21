"""The atom types against RMG-Py's definitions, recorded in ``atom_types.json`` (RMG-Py is never run here)."""

from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest

from app.chemistry.reaction_families.atom_types import AtomEnv, element_numbers, is_supported, type_matches

FIXTURE = Path(__file__).resolve().parents[1] / "integration" / "fixtures" / "rmg_database_training" / "atom_types.json"
TYPES: dict[str, dict] = json.loads(FIXTURE.read_text(encoding="utf-8"))["types"]

#: Elements RMG gives no more specific type than the element itself.
NON_SPECIFIC = ("He", "Ne", "Ar")
ELEMENTS = {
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
#: Elements whose types read the bonds; the others are walked over a smaller grid.
BONDED = ("C", "N", "O", "Si", "P", "S")

#: A quadruple bond cannot be read from a stored structure, so a type that needs one is left undefined.
NEEDS_A_QUADRUPLE_BOND = {name for name, t in TYPES.items() if t["features"]["quadruple"] == [1]}

#: The names a template can use for an atom of any element of a set.
GENERIC = {"R", "R!H", "R!H!Val7", "Val4", "Val5", "Val6", "Val7", *ELEMENTS}


def test_only_the_quadruply_bonded_types_are_left_undefined() -> None:
    assert NEEDS_A_QUADRUPLE_BOND == {"Cq", "Siq"}
    assert {name for name in TYPES if not is_supported(name)} == NEEDS_A_QUADRUPLE_BOND
    assert not is_supported("Xx")


def _grid(element: str):
    if element in BONDED:
        singles, others, oxygens, sulfurs = range(9), range(4), range(4), range(3)
        triples, benzenes = range(3), range(4)
    else:
        singles, others, oxygens, sulfurs = range(3), range(2), range(2), range(2)
        triples, benzenes = range(2), range(2)
    for single, other, to_o, to_s, triple, benzene in itertools.product(
        singles, others, oxygens, sulfurs, triples, benzenes
    ):
        if other + to_o + to_s <= 3 and single + other + to_o + to_s + triple + benzene <= 8:
            yield single, other, to_o, to_s, triple, benzene


def _rmg_assigns(element: str, features: dict[str, int]) -> str | None:
    """The type RMG's ``get_atomtype`` gives the atom, or ``None`` where it raises."""
    if element in NON_SPECIFIC:
        return element
    for name in TYPES[element]["specific"]:
        wanted = TYPES[name]["features"]
        if all(not allowed or features[key] in allowed for key, allowed in wanted.items()):
            return name
    return None


@pytest.mark.parametrize("element", list(ELEMENTS))
def test_every_type_agrees_with_rmg_over_the_grid_of_environments(element: str) -> None:
    number = ELEMENTS[element]
    names = sorted(set(TYPES) - NEEDS_A_QUADRUPLE_BOND)
    checked = 0
    for (single, other, to_o, to_s, triple, benzene), lone_pairs, charge in itertools.product(
        list(_grid(element)), range(5), range(-2, 3)
    ):
        double = other + to_o + to_s
        features = {
            "single": single,
            "all_double": double,
            "r_double": other,
            "o_double": to_o,
            "s_double": to_s,
            "triple": triple,
            "quadruple": 0,
            "benzene": benzene,
            "lone_pairs": lone_pairs,
            "charge": charge,
        }
        assigned = _rmg_assigns(element, features)
        if assigned is None:
            expected = {n for n in names if n in GENERIC and (n == element or element in TYPES[n]["specific"])}
        else:
            expected = {n for n in names if n == assigned or assigned in TYPES[n]["specific"]}
        env = AtomEnv(number, single, double, triple, benzene, to_o, to_s, lone_pairs, charge)
        actual = {n for n in names if type_matches(frozenset({n}), env)}
        assert actual == expected, (element, features, assigned, sorted(actual ^ expected))
        checked += 1
    assert checked >= 100


def test_element_numbers_agrees_with_the_type_table() -> None:
    for name in sorted(set(TYPES) - NEEDS_A_QUADRUPLE_BOND):
        numbers = element_numbers(frozenset({name}))
        if name in ("R", "R!H"):
            assert numbers is None, name
            continue
        specific = set(TYPES[name]["specific"])
        expected = {
            z for element, z in ELEMENTS.items() if element == name or element in specific or name in TYPES[element]["specific"]
        }
        assert numbers == frozenset(expected), name
    assert element_numbers(frozenset({"Cs", "R"})) is None
    assert element_numbers(frozenset({"Cs", "O2s"})) == frozenset({6, 8})


def test_the_halogens_and_hydrogen_are_outside_r_not_h_not_val7_and_lithium_is_inside() -> None:
    def has(name: str, number: int, lone_pairs: int = 0) -> bool:
        return type_matches(frozenset({name}), AtomEnv(number, 1, 0, 0, 0, 0, 0, lone_pairs, 0))

    assert has("R!H!Val7", 3) and not has("R!H!Val7", 1)
    for halogen in (9, 17, 35, 53):
        assert has("Val7", halogen, 3) and not has("R!H!Val7", halogen, 3)
    assert not has("Val7", 3)
