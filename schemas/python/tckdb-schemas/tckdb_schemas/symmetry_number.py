"""The external symmetry number a statmech states, against the one the full point group in an output log implies.

An output log that prints the full point group of the molecule fixes the rotational symmetry number of a rigid
rotor: ``C1``, ``Ci`` and ``Cs`` give 1; ``Cn``, ``Cnv`` and ``Cnh`` give ``n``; ``Dn``, ``Dnd`` and ``Dnh`` give
``2n``; ``S2n`` gives ``n``; ``T``, ``Td`` and ``Th`` give 12; ``O`` and ``Oh`` give 24; ``I`` and ``Ih`` give 60;
``C*v`` (``C-infinity-v``) gives 1 and ``D*h`` gives 2. A label outside this table is not judged.

Only a line that prints the full point group may be passed here. A program that prints only a subgroup (the largest
Abelian subgroup, or the Abelian group a program works in) says nothing about the symmetry number: ethane is ``D3d``
with a symmetry number of 6 and is printed as ``C2h`` by such a line. A single atom is never judged, whatever label
the program prints for it (Gaussian prints ``OH``); the caller says so with ``natoms``.

The comparison is advisory. A program judges symmetry within a tolerance, so a geometry that drifted from the ideal
one can print a lower group than the depositor's symmetry number assumes; the warning is never a refusal and never
changes how a record is trusted, reviewed or selected.

The server calls :func:`external_symmetry_warnings` when it stores a statmech whose cited calculation has an output
log; a producer calls the same function before the POST.
"""

from __future__ import annotations

import re
from typing import Any, NamedTuple

#: The stated external symmetry number is not the one the full point group printed in the output log implies.
W_STATMECH_EXTERNAL_SYMMETRY_DISAGREES_WITH_OUTPUT_LOG = "statmech_external_symmetry_disagrees_with_output_log"

__all__ = [
    "W_STATMECH_EXTERNAL_SYMMETRY_DISAGREES_WITH_OUTPUT_LOG",
    "ExternalSymmetryWarning",
    "external_symmetry_warnings",
    "normalise_point_group",
    "rotational_symmetry_number",
]

#: The spellings of the infinity in a linear molecule's point group: ``*`` (Gaussian, Q-Chem), ``inf`` and U+221E.
_INFINITY = r"(?:\*|INF|∞)"
_FIXED = {"C1": "C1", "CI": "Ci", "CS": "Cs"}
_CUBIC = {"T": "T", "TD": "Td", "TH": "Th", "O": "O", "OH": "Oh", "I": "I", "IH": "Ih"}
_CN = re.compile(r"C([0-9]+)(V|H)?")
_DN = re.compile(r"D([0-9]+)(D|H)?")
_SN = re.compile(r"S([0-9]+)")
_LINEAR = re.compile(rf"(?:(C){_INFINITY}(V)|(D){_INFINITY}(H))")


def normalise_point_group(label: str) -> str | None:
    """The canonical spelling of a point-group label a program printed, or ``None`` when it is not a finite group.

    Case does not matter (Gaussian prints ``D3D``, Q-Chem ``D3d``), and the infinity of a linear molecule may be
    written ``*``, ``inf`` or ``∞``. The canonical labels are ``C1``, ``Ci``, ``Cs``, ``Cn``, ``Cnv``, ``Cnh``,
    ``Dn``, ``Dnd``, ``Dnh``, ``S2n``, ``T``, ``Td``, ``Th``, ``O``, ``Oh``, ``I``, ``Ih``, ``C*v`` and ``D*h``.
    ``Kh`` (a full rotation group), an odd ``Sn``, a zero order and anything else give ``None``.
    """
    if not isinstance(label, str):
        return None
    text = label.strip().upper()
    if text in _FIXED:
        return _FIXED[text]
    if text in _CUBIC:
        return _CUBIC[text]
    linear = _LINEAR.fullmatch(text)
    if linear:
        return "C*v" if linear.group(1) else "D*h"
    cn = _CN.fullmatch(text)
    if cn:
        order = int(cn.group(1))
        return f"C{order}{(cn.group(2) or '').lower()}" if order >= 2 else None
    dn = _DN.fullmatch(text)
    if dn:
        order = int(dn.group(1))
        return f"D{order}{(dn.group(2) or '').lower()}" if order >= 2 else None
    sn = _SN.fullmatch(text)
    if sn:
        order = int(sn.group(1))
        return f"S{order}" if order >= 4 and order % 2 == 0 else None
    return None


def rotational_symmetry_number(point_group: str) -> int | None:
    """The rotational symmetry number the point group implies, or ``None`` for a label outside the table."""
    canonical = normalise_point_group(point_group)
    if canonical is None:
        return None
    if canonical in ("C1", "Ci", "Cs", "C*v"):
        return 1
    if canonical == "D*h":
        return 2
    if canonical in ("T", "Td", "Th"):
        return 12
    if canonical in ("O", "Oh"):
        return 24
    if canonical in ("I", "Ih"):
        return 60
    order = int(re.sub(r"\D", "", canonical))
    if canonical.startswith("C"):
        return order
    if canonical.startswith("D"):
        return 2 * order
    return order // 2  # S2n gives n


class ExternalSymmetryWarning(NamedTuple):
    """One symmetry warning: its code and its context.

    ``context`` holds ``stated`` (the number the record states), ``point_group`` (the full point group the log
    printed, in canonical spelling), ``implied`` (the symmetry number that group implies), ``program`` (the program
    that wrote the log), ``calculation_ref`` (the public ref of the calculation whose log it is) and ``source_role``
    (``freq`` or ``opt``: the role in which the record cites that calculation).
    """

    code: str
    context: dict[str, Any]


def external_symmetry_warnings(
    *,
    stated: int | None,
    point_group: str | None,
    program: str,
    calculation_ref: str,
    source_role: str,
    natoms: int | None = None,
) -> list[ExternalSymmetryWarning]:
    """The warning a stated external symmetry number earns against a printed full point group, or an empty list.

    Nothing is judged when no symmetry number is stated (or it is not a positive integer), when the label is not in
    the table, when the calculation is a single atom (``natoms == 1``), or when the two numbers agree.

    :param stated: The external symmetry number the record states.
    :param point_group: The full point group the output log printed, in any spelling a program uses.
    :param program: The program that wrote the log (``gaussian`` or ``qchem``).
    :param calculation_ref: The public ref of the calculation whose log printed it.
    :param source_role: ``freq`` or ``opt``: how the record cites that calculation.
    :param natoms: The atom count of the calculation, when known.
    :returns: At most one :class:`ExternalSymmetryWarning`, code ``statmech_external_symmetry_disagrees_with_output_log``.
    """
    if isinstance(stated, bool) or not isinstance(stated, int) or stated < 1:
        return []
    if natoms == 1 or point_group is None:
        return []
    canonical = normalise_point_group(point_group)
    implied = rotational_symmetry_number(point_group)
    if canonical is None or implied is None or implied == stated:
        return []
    return [
        ExternalSymmetryWarning(
            W_STATMECH_EXTERNAL_SYMMETRY_DISAGREES_WITH_OUTPUT_LOG,
            {
                "stated": stated,
                "point_group": canonical,
                "implied": implied,
                "program": program,
                "calculation_ref": calculation_ref,
                "source_role": source_role,
            },
        )
    ]
