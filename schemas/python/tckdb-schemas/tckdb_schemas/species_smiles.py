"""The SMILES text a species may be named by.

RDKit drops text it cannot read (a non-ASCII character, anything after whitespace), wraps an
out-of-range isotope or charge, and reads ``*`` and ``~`` as query features. None of that names a
species, so such text is refused before RDKit sees it.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from tckdb_schemas.coded_error import CodedValidationError

SPECIES_SMILES_INVALID = "species_smiles_invalid"

#: The SMILES symbols RDKit gives a species meaning; anything else fails to parse, is dropped silently or is a query feature (``~``).
_ALPHABET = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789[]()=#$:/\\.+-@%*<>")

#: No nuclide has a mass number above 300, and three digits cannot reach RDKit's 16-bit wrap.
_MAX_ISOTOPE_DIGITS = 3
#: No atom loses more electrons than its atomic number (118 at most), well under RDKit's signed-byte wrap.
_MAX_CHARGE = 118

#: A bracket atom holds at most a few hydrogens; three digits reach RDKit's 8-bit wrap.
_MAX_HYDROGEN_COUNT = 99

_HYDROGENS = re.compile(r"H(\d+)")
_ATOMIC_NUMBER_ZERO = re.compile(r"#0+(?!\d)")


def _bracket_bodies(value: str) -> Iterator[tuple[int, str]]:
    """Yield ``(offset, body)`` for each ``[...]`` atom in one left-to-right pass."""

    position = 0
    while (opening := value.find("[", position)) >= 0:
        closing = value.find("]", opening + 1)
        if closing < 0:
            return
        yield opening + 1, value[opening + 1 : closing]
        position = closing + 1


def _written_charge(body: str) -> tuple[int, int] | None:
    """``(magnitude, offset)`` of the charge closing a bracket body (``+N``, ``-N`` or a run of signs)."""

    head, colon, atom_class = body.rpartition(":")
    if colon and atom_class.isdigit():
        body = head
    end = len(body)
    digits = end
    while digits and body[digits - 1].isdigit():
        digits -= 1
    if digits < end:
        if digits and body[digits - 1] in "+-":
            return int(body[digits:]), digits - 1
        return None
    signs = end
    while signs and body[signs - 1] in "+-":
        signs -= 1
    return (end - signs, signs) if signs < end else None


def _refuse(problem: str, position: int) -> CodedValidationError:
    words = problem.replace("_", " ")
    return CodedValidationError(
        SPECIES_SMILES_INVALID,
        f"The SMILES cannot name a species ({words} at position {position}).",
        context={"problem": problem, "position": position},
        message_prefix=False,
    )


def check_no_wildcard_atom(mol: object) -> None:
    """Refuse a parsed molecule holding an atom of atomic number 0, whatever spelling made it.

    ``position`` is 0: the parsed molecule does not locate the text.
    """

    if any(atom.GetAtomicNum() == 0 for atom in mol.GetAtoms()):  # type: ignore[attr-defined]
        raise _refuse("wildcard_atom", 0)


def check_species_smiles(value: str, *, allow_wildcard: bool = False, allow_label: bool = False) -> str:
    """Return ``value`` unchanged, or raise :class:`CodedValidationError` ``species_smiles_invalid``.

    ``context.problem`` is ``whitespace``, ``outside_alphabet``, ``wildcard_atom``,
    ``isotope_out_of_range``, ``charge_out_of_range`` or ``hydrogen_count_out_of_range``;
    ``context.position`` is a 0-based index. The message never repeats the text. ``allow_wildcard``
    admits ``*`` for substructure and similarity queries, which are not species. ``allow_label``
    admits printable ASCII outside the alphabet, which RDKit refuses rather than truncates, so a
    query can still match a species stored under a label, and a pseudo-species label is checked in this mode; ``~`` and non-ASCII stay refused.
    """

    for index, char in enumerate(value):
        if char.isspace():
            raise _refuse("whitespace", index)
        if char == "*":
            if not allow_wildcard:
                raise _refuse("wildcard_atom", index)
        elif char not in _ALPHABET and not (allow_label and char.isascii() and char.isprintable() and char != "~"):
            raise _refuse("outside_alphabet", index)

    for start, body in _bracket_bodies(value):
        digits = len(body) - len(body.lstrip("0123456789"))
        if digits > _MAX_ISOTOPE_DIGITS:
            raise _refuse("isotope_out_of_range", start)
        zero = _ATOMIC_NUMBER_ZERO.search(body)
        if zero and not allow_wildcard:
            raise _refuse("wildcard_atom", start + zero.start())
        for hydrogens in _HYDROGENS.finditer(body):
            if int(hydrogens.group(1)) > _MAX_HYDROGEN_COUNT:
                raise _refuse("hydrogen_count_out_of_range", start + hydrogens.start(1))
        charge = _written_charge(body)
        if charge and charge[0] > _MAX_CHARGE:
            raise _refuse("charge_out_of_range", start + charge[1])
    return value
