"""Turn a typed molecular formula into the Hill string the archive stores.

Every ``formula=`` filter compares against the formula the RDKit cartridge
derives from a species' SMILES: carbon, hydrogen, then the other elements
alphabetically, with a net charge written last (``H4N+``, ``O4S-2``). A caller types ``N2H4``, ``CH3OH`` or ``(CH3)2CO``;
:func:`parse_formula_query` reduces those to element counts and renders the
stored form, so the comparison stays one indexed string equality.

Element symbols are case-sensitive: ``Co`` is cobalt, ``CO`` is carbon and
oxygen. Anything that is not a formula is refused with ``invalid_formula``
rather than matching nothing.
"""

from __future__ import annotations

import re

from rdkit import Chem, RDLogger
from tckdb_schemas.coded_error import CodedValidationError

__all__ = ["parse_formula_query"]

_EXAMPLE = "e.g. CH4, CH3OH, (CH3)2CO, Co for cobalt, CH3+ for a cation"
_SYMBOL_SHAPE = re.compile(r"^[A-Z][a-z]?$")
_ISOTOPE_SYMBOLS = frozenset("DT")

_DETAIL = {
    "empty": "the formula is empty",
    "lowercase_symbol": "an element symbol starts with a capital letter",
    "unknown_element": "this is not an element symbol",
    "isotope_symbol": "D and T are isotopes of hydrogen; write H",
    "unexpected_character": "this character is not part of a formula",
    "unbalanced_parenthesis": "a parenthesis has no partner",
    "empty_group": "a parenthesised group is empty",
    "zero_count": "a count is at least 1 and does not start with 0",
    "invalid_charge": "a charge is written last as + or - with an optional number",
}


def _refuse(reason: str, position: int, symbol: str | None = None) -> CodedValidationError:
    """The coded refusal. States the problem and where, never what was typed."""
    context: dict[str, object] = {"reason": reason, "position": position}
    if symbol is not None and _SYMBOL_SHAPE.match(symbol):
        context["symbol"] = symbol
    where = "" if reason == "empty" else f" (character {position + 1})"
    return CodedValidationError(
        "invalid_formula",
        f"Not a molecular formula: {_DETAIL[reason]}{where}; {_EXAMPLE}.",
        context=context,
    )


def _is_element(symbol: str) -> bool:
    """Whether RDKit's periodic table knows ``symbol`` as an element."""
    if not symbol.isalpha():
        return False
    table = Chem.GetPeriodicTable()
    RDLogger.DisableLog("rdApp.*")
    try:
        return table.GetAtomicNumber(symbol) != 0
    except RuntimeError:
        return False
    finally:
        RDLogger.EnableLog("rdApp.*")


def _is_upper(char: str) -> bool:
    return "A" <= char <= "Z"


def _is_lower(char: str) -> bool:
    return "a" <= char <= "z"


def _is_digit(char: str) -> bool:
    return "0" <= char <= "9"


def _read_count(text: str, start: int) -> tuple[int | None, int]:
    """The count at ``start`` (``None`` when there is none) and the index after it."""
    end = start
    while end < len(text) and _is_digit(text[end]):
        end += 1
    if end == start:
        return None, start
    if text[start] == "0":
        raise _refuse("zero_count", start)
    return int(text[start:end]), end


def _read_symbol(text: str, start: int) -> tuple[str, int]:
    """The element symbol at ``start`` and the index after it.

    A two-letter symbol is taken when it names an element (``Co``), otherwise
    the capital alone (``CO`` is ``C`` then ``O``).
    """
    char = text[start]
    two = text[start : start + 2]
    if len(two) == 2 and _is_lower(two[1]) and _is_element(two):
        return two, start + 2
    if _is_element(char):
        return char, start + 1
    if char in _ISOTOPE_SYMBOLS:
        raise _refuse("isotope_symbol", start)
    shown = two if len(two) == 2 and _is_lower(two[1]) else char
    raise _refuse("unknown_element", start, shown)


def _read_charge(text: str, start: int) -> int:
    """The signed charge written from ``start`` to the end of the text."""
    sign = 1 if text[start] == "+" else -1
    digits = text[start + 1 :]
    if not digits:
        return sign
    if not digits.isascii() or not digits.isdigit() or digits[0] == "0":
        raise _refuse("invalid_charge", start)
    return sign * int(digits)


def _hill(counts: dict[str, int]) -> str:
    """The element counts in the order the cartridge writes them.

    Carbon first, hydrogen second, every other element alphabetically. Hydrogen
    keeps its second place when there is no carbon (``HCl``, ``H3Al``), unlike
    textbook Hill order, because that is what ``mol_formula()`` stores.
    """
    rest = sorted(symbol for symbol in counts if symbol not in ("C", "H"))
    ordered = [symbol for symbol in ("C", "H") if symbol in counts] + rest
    return "".join(f"{symbol}{counts[symbol] if counts[symbol] > 1 else ''}" for symbol in ordered)


def _charge_suffix(charge: int) -> str:
    """The charge as the cartridge writes it: ``+``, ``-``, ``+2``, ``-2``."""
    if charge == 0:
        return ""
    sign = "+" if charge > 0 else "-"
    return sign if abs(charge) == 1 else f"{sign}{abs(charge)}"


def parse_formula_query(text: str) -> str:
    """The stored formula for a typed molecular formula.

    Accepts any element order, repeated elements and condensed groups (summed),
    explicit 1s, surrounding whitespace, parenthesised groups with a multiplier,
    and a trailing charge (``CH3+``, ``SO4-2``).

    :param text: The formula as typed.
    :returns: The stored form with its charge suffix, e.g. ``CH3OH`` gives ``CH4O``.
    :raises CodedValidationError: ``invalid_formula``; ``context`` carries
        ``reason`` and the 0-based ``position`` in the stripped text, and
        ``symbol`` for an unknown element symbol.
    """
    stripped = text.strip()
    if not stripped:
        raise _refuse("empty", 0)

    groups: list[dict[str, int]] = [{}]
    opened: list[int] = []
    charge = 0
    index = 0
    while index < len(stripped):
        char = stripped[index]
        if _is_upper(char):
            symbol, index = _read_symbol(stripped, index)
            count, index = _read_count(stripped, index)
            groups[-1][symbol] = groups[-1].get(symbol, 0) + (count or 1)
        elif char == "(":
            groups.append({})
            opened.append(index)
            index += 1
        elif char == ")":
            if len(groups) == 1:
                raise _refuse("unbalanced_parenthesis", index)
            group = groups.pop()
            opened.pop()
            if not group:
                raise _refuse("empty_group", index)
            count, index = _read_count(stripped, index + 1)
            for symbol, number in group.items():
                groups[-1][symbol] = groups[-1].get(symbol, 0) + number * (count or 1)
        elif char in "+-":
            if len(groups) > 1:
                raise _refuse("invalid_charge", index)
            charge = _read_charge(stripped, index)
            break
        elif _is_lower(char):
            raise _refuse("lowercase_symbol", index)
        else:
            raise _refuse("unexpected_character", index)

    if opened:
        raise _refuse("unbalanced_parenthesis", opened[-1])
    if not groups[0]:
        raise _refuse("empty", 0)
    return _hill(groups[0]) + _charge_suffix(charge)
