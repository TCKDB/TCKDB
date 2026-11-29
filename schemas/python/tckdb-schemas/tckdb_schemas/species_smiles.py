"""The SMILES text a species may be named by.

RDKit drops text it cannot read (a non-ASCII character, anything after whitespace), wraps an
out-of-range isotope or charge, and reads ``*`` and ``~`` as query features. None of that names a
species, so such text is refused before RDKit sees it.
"""

from __future__ import annotations

import re

from tckdb_schemas.coded_error import CodedValidationError

SPECIES_SMILES_INVALID = "species_smiles_invalid"

#: The SMILES symbols RDKit gives a species meaning; anything else fails to parse, is dropped silently or is a query feature (``~``).
_ALPHABET = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789[]()=#$:/\\.+-@%*<>")

#: No nuclide has a mass number above 300, and three digits cannot reach RDKit's 16-bit wrap.
_MAX_ISOTOPE_DIGITS = 3
#: No atom loses more electrons than its atomic number (118 at most), well under RDKit's signed-byte wrap.
_MAX_CHARGE = 118

_BRACKET = re.compile(r"\[([^\]]*)\]")
_CHARGE = re.compile(r"(?:([+-])(\d+)|([+-]+))$")
_CLASS = re.compile(r":\d+$")


def _refuse(problem: str, position: int) -> CodedValidationError:
    return CodedValidationError(
        SPECIES_SMILES_INVALID,
        f"The SMILES cannot name a species ({problem.replace('_', ' ')} at position {position}).",
        context={"problem": problem, "position": position},
        message_prefix=False,
    )


def check_species_smiles(value: str, *, allow_wildcard: bool = False) -> str:
    """Return ``value`` unchanged, or raise :class:`CodedValidationError` ``species_smiles_invalid``.

    ``context.problem`` is ``whitespace``, ``outside_alphabet``, ``wildcard_atom``,
    ``isotope_out_of_range`` or ``charge_out_of_range``; ``context.position`` is a 0-based index.
    The message never repeats the text. ``allow_wildcard`` admits ``*`` for substructure and
    similarity queries, which are not species.
    """

    for index, char in enumerate(value):
        if char.isspace():
            raise _refuse("whitespace", index)
        if char == "*":
            if not allow_wildcard:
                raise _refuse("wildcard_atom", index)
        elif char not in _ALPHABET:
            raise _refuse("outside_alphabet", index)

    for match in _BRACKET.finditer(value):
        body = match.group(1)
        start = match.start(1)
        digits = len(body) - len(body.lstrip("0123456789"))
        if digits > _MAX_ISOTOPE_DIGITS:
            raise _refuse("isotope_out_of_range", start)
        charge = _CHARGE.search(_CLASS.sub("", body))
        if charge:
            magnitude = int(charge.group(2)) if charge.group(2) else len(charge.group(3))
            if magnitude > _MAX_CHARGE:
                raise _refuse("charge_out_of_range", start + charge.start())
    return value
