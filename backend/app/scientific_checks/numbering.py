"""The number each scientific check is printed under in the generated register document.

The register's numbers are stable identifiers other documents cite, so the order they are assigned in is a contract:
groups in :data:`READING_ORDER` first, in that order, then any other group alphabetically; within a group, the
collection order. A new group must be appended to :data:`READING_ORDER` (after every group that already exists), or it
may sort between two existing groups and renumber everything after it.
That protects against new *groups* only. A new check added to an existing, earlier group still renumbers every
entry after it; ``tests/db/test_scientific_check_register.py::test_existing_entries_keep_their_numbers`` pins the
declaration behind each published number.

Shared by ``backend/scripts/generate_scientific_check_register.py`` (the register document) and
``backend/scripts/generate_producer_contract.py`` (which names the entry behind each warning code).
"""

from __future__ import annotations

from app.scientific_checks import ScientificCheck
from app.scientific_checks.declarations import register

#: Groups in reading order, most fundamental claim first. A conservation law comes before atom-map bookkeeping.
READING_ORDER: tuple[str, ...] = (
    "Conservation across a reaction",
    "A structure against its own label",
    "Stationary points",
    "Atom mapping across a reaction",
    "Rate coefficients",
    "Statistical mechanics",
    "Pressure-dependent networks",
    "Custody of the evidence",
    "Reproducibility",
    # Later groups, in print order. Listing them keeps their numbers when a new group is added.
    "Advisory consistency",
    "External reference comparison",
    "Scan coordinates",
    "Vibrational frequency provenance",
    "Stereochemistry of a species entry",
    "Wavefunction reliability diagnostics",
    # Appended in this order so no published entry is renumbered.
    "Bath gas of a rate",
    "Network composition and sources",
    "Levels and geometries of linked calculations",
    "Composite and single-point arithmetic",
    "Subject of a record",
    "Declarations against the record",
    "Observation identity",
    "Corrections and scale factors",
    "Enthalpy reference",
    "Calculation graph",
    "Energy comparison",
    "Evidence a result rests on",
    "Declared against the uploaded evidence",
    "Thermo declarations",
    "Hessian method of a stored tolerance",
    "One-electron participants",
    "Conformer basins",
    "Output log coverage",
    "Surface of a network",
    "Reversibility of a rate",
    "Settings of a network solve",
    "Thermodynamic target of a record",
    "Enthalpy reference of a record",
    "Comparison with other stored values",
    "Integral approximations on one electron",
    "Tabulated rates of a network",
    "Formation enthalpy at 0 K and 298 K",
    "Sign of an Arrhenius expression",
    "A term of a summed rate",
    "A rate with no saddle point",
    "Symmetry number against the output log",
)


def ordered_groups(checks: list[ScientificCheck]) -> list[str]:
    """Groups in reading order. Any group not listed in :data:`READING_ORDER` still appears, after the ones that are."""
    present = {check.group for check in checks}
    ordered = [group for group in READING_ORDER if group in present]
    ordered += sorted(present - set(ordered))
    return ordered


def number_checks(checks: list[ScientificCheck]) -> tuple[list[str], dict[int, int]]:
    """The groups in reading order, and the number each check is printed under (keyed by ``id(check)``)."""
    groups = ordered_groups(checks)
    numbering: dict[int, int] = {}
    index = 0
    for group in groups:
        for check in checks:
            if check.group == group:
                index += 1
                numbering[id(check)] = index
    return groups, numbering


def numbered_register() -> list[tuple[int, ScientificCheck]]:
    """Every register entry with the number the generated document prints for it, in number order."""
    checks = register()
    _, numbering = number_checks(checks)
    return sorted(((numbering[id(check)], check) for check in checks), key=lambda row: row[0])
