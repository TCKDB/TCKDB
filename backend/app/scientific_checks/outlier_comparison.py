"""Register the ``review``-tier comparisons of a computed value with the other stored values of its entry.

Each is run when a deposit is stored and on an evidence recheck (``app.services.consistency.record_checks``), produces
no error-envelope code, and has no approval or selection effect.
"""

from __future__ import annotations

from app.scientific_checks import CheckTier, CodeChannel, ConstantThreshold, PythonCheck, ScientificCheck
from app.services.consistency import kinetics_outlier, outlier_groups
from app.services.consistency.kinetics_outlier import compare_kinetics_outlier
from app.services.consistency.thermo_outlier import compare_thermo_outlier

GROUP = "Comparison with other stored values"

__all__ = ["CHECK_KINETICS_OUTLIER_COMPARISON", "CHECK_THERMO_OUTLIER_COMPARISON"]

_TOLERANCES = outlier_groups.TOLERANCE_KJ_MOL

CHECK_THERMO_OUTLIER_COMPARISON = ScientificCheck(
    group=GROUP,
    sort_key=1,
    code=None,
    asserts=(
        "A computed formation enthalpy at 298.15 K is compared with the median of the other calculation-backed "
        "values of its species entry that state the same enthalpy reference and thermodynamic target, and every "
        "difference is recorded."
    ),
    tier=CheckTier.review,
    channel=CodeChannel.none,
    thresholds=(
        ConstantThreshold(
            name="thermo_outlier_tolerance_coupled_cluster",
            value=_TOLERANCES[outlier_groups.CC_BENCHMARK],
            unit="kJ/mol",
            rationale="Two coupled-cluster class values differ by more than their combined uncertainty of about 2 kJ/mol each.",
        ),
        ConstantThreshold(
            name="thermo_outlier_tolerance_composite",
            value=_TOLERANCES[outlier_groups.COMPOSITE_OR_CC],
            unit="kJ/mol",
            rationale="A composite method with a validated correction scheme or a lower coupled-cluster level has an uncertainty of about 3 kJ/mol.",
        ),
        ConstantThreshold(
            name="thermo_outlier_tolerance_composite_unvalidated",
            value=_TOLERANCES[outlier_groups.COMPOSITE_UNVALIDATED],
            unit="kJ/mol",
            rationale="A composite method without a validated correction scheme has an uncertainty of about 6 kJ/mol.",
        ),
        ConstantThreshold(
            name="thermo_outlier_tolerance_dft_with_bond_corrections",
            value=_TOLERANCES[outlier_groups.DFT_BAC],
            unit="kJ/mol",
            rationale="A density functional with bond-additivity corrections has an uncertainty of about 10 kJ/mol.",
        ),
        ConstantThreshold(
            name="thermo_outlier_tolerance_dft",
            value=_TOLERANCES[outlier_groups.DFT],
            unit="kJ/mol",
            rationale="A density functional without corrections, or a method in no group, has an uncertainty of at least 15 kJ/mol.",
        ),
    ),
    enforced_by=(PythonCheck(compare_thermo_outlier),),
    escape_hatch=None,
)

CHECK_KINETICS_OUTLIER_COMPARISON = ScientificCheck(
    group=GROUP,
    sort_key=2,
    code=None,
    asserts=(
        "A computed rate coefficient is compared, at the grid temperatures inside both fit ranges and at the same "
        "pressure, with the median of ln k of the other calculation-backed rates of its reaction entry, and every "
        "difference is recorded."
    ),
    tier=CheckTier.review,
    channel=CodeChannel.none,
    thresholds=(
        ConstantThreshold(
            name="kinetics_outlier_factor_floor",
            value=kinetics_outlier.FACTOR_FLOOR,
            unit="dimensionless",
            rationale="Two computed rate coefficients are not expected to differ by more than a factor of 3 at any temperature.",
        ),
        ConstantThreshold(
            name="kinetics_outlier_energy",
            value=kinetics_outlier.FACTOR_ENERGY_J_MOL,
            unit="J/mol",
            rationale="An uncertainty of this size in a barrier gives the factor exp(E/RT) between two computed rates.",
        ),
    ),
    enforced_by=(PythonCheck(compare_kinetics_outlier),),
    escape_hatch=None,
)
