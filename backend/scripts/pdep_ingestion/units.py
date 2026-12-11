"""Unit conversion helpers for Arkane -> TCKDB PDep ingestion.

Three conversions are load-bearing for this ingestion (see the module
docstring in ``builder.py`` for the full gotcha discussion):

1. Grain size: Arkane's ``maximumGrainSize`` is given in kcal/mol, but
   ``NetworkSolveIn.grain_size_cm_inv`` wants cm^-1.
2. Energy: the ``supporting_information.csv`` electronic energies are in
   J/mol, but ``CalculationIn.sp_electronic_energy_hartree`` wants hartree.
3. Pressure: Chebyshev fits are printed in *bar* in ``output.py`` (matching
   ``input.py``) but in *atm* in the Chemkin ``chem.inp``. We read
   ``output.py`` and take bar directly, so no atm->bar conversion is applied.
   The helper is provided for completeness / cross-checking ``chem.inp``.
"""

from __future__ import annotations

# Arkane writes J/mol with RMG-Py's E_h (4.35974434e-18 J) and N_A (6.02214179e23 /mol); dividing by the same
# product recovers the hartree in the ESS log.
HARTREE_TO_J_MOL: float = 4.35974434e-18 * 6.02214179e23
# The factor the backend applies to hartree; state energies sent in kJ/mol use it, to agree with their calculations.
HARTREE_TO_KJ_MOL: float = 2625.4996394798254

# 1 kcal/mol = 349.7551 cm^-1 (thermochemical calorie).
KCAL_MOL_TO_CM_INV: float = 349.7551

# 1 atm = 1.01325 bar (Chemkin uses atm; Arkane output.py uses bar).
BAR_PER_ATM: float = 1.01325


def kcal_mol_to_cm_inv(value_kcal_mol: float) -> float:
    """Convert an energy grain size from kcal/mol to cm^-1."""
    return value_kcal_mol * KCAL_MOL_TO_CM_INV


def j_mol_to_hartree(value_j_mol: float) -> float:
    """Convert an energy from J/mol to hartree."""
    return value_j_mol / HARTREE_TO_J_MOL


def atm_to_bar(value_atm: float) -> float:
    """Convert a pressure from atm to bar."""
    return value_atm * BAR_PER_ATM


# 1 kcal = 4.184 kJ (thermochemical calorie).
KJ_PER_KCAL: float = 4.184


def ea_to_kj_mol(value: float, units: str) -> float:
    """Convert an activation energy to kJ/mol.

    Arkane PLOG (``PDepArrhenius``) ``Ea`` is emitted in kJ/mol in this data,
    so the common path is a pass-through; the other Arkane energy labels are
    converted for completeness. Unknown units fail loud rather than silently
    mis-scaling a barrier.
    """
    if units == "kJ/mol":
        return value
    if units == "J/mol":
        return value / 1000.0
    if units == "kcal/mol":
        return value * KJ_PER_KCAL
    if units == "cal/mol":
        return value * KJ_PER_KCAL / 1000.0
    raise ValueError(f"Unexpected Ea units {units!r} (expected kJ/mol, J/mol, kcal/mol, cal/mol).")


# R as Arkane multiplies epsilon/k by it: rmgpy/constants.py at RMG-Py 3.2.0, line 78 (not CODATA).
GAS_CONSTANT_J_MOL_K: float = 8.314472

# 1 debye = 3.33564e-30 C m.
COULOMB_METRE_PER_DEBYE: float = 3.33564e-30


def sigma_to_angstrom(value: float, units: str) -> float:
    """Convert a Lennard-Jones collision diameter to angstrom."""
    if units in ("angstrom", "angstroms"):
        return value
    if units == "nm":
        return value * 10.0
    if units == "m":
        return value * 1.0e10
    raise ValueError(f"Unexpected sigma units {units!r} (expected angstrom, nm, m).")


def epsilon_to_kelvin(value: float, units: str) -> float:
    """Convert a Lennard-Jones well depth to epsilon/k_B in K."""
    if units == "K":
        return value
    if units == "J/mol":
        return value / GAS_CONSTANT_J_MOL_K
    if units == "kJ/mol":
        return value * 1000.0 / GAS_CONSTANT_J_MOL_K
    if units == "kcal/mol":
        return value * KJ_PER_KCAL * 1000.0 / GAS_CONSTANT_J_MOL_K
    if units == "cal/mol":
        return value * KJ_PER_KCAL / GAS_CONSTANT_J_MOL_K
    raise ValueError(f"Unexpected epsilon units {units!r} (expected K, J/mol, kJ/mol, kcal/mol, cal/mol).")


def dipole_to_debye(value: float, units: str) -> float:
    """Convert a dipole moment to debye."""
    if units in ("De", "debye", "D"):
        return value
    if units == "C*m":
        return value / COULOMB_METRE_PER_DEBYE
    raise ValueError(f"Unexpected dipole moment units {units!r} (expected De, C*m).")


def polarizability_to_angstrom3(value: float, units: str) -> float:
    """Convert a polarizability volume to cubic angstrom."""
    if units in ("angstrom^3", "angstroms^3"):
        return value
    raise ValueError(f"Unexpected polarizability units {units!r} (expected angstroms^3).")
