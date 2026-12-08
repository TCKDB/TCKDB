"""Register the ``review``-tier comparison of a thermo record's two formation enthalpies.

Run when a deposit is stored and on request (``app.services.consistency.record_checks``); it produces no error-envelope
code and has no approval or selection effect.
"""

from __future__ import annotations

from app.scientific_checks import CheckTier, CodeChannel, ConstantThreshold, PythonCheck, ScientificCheck
from app.services.consistency import formation_0k
from app.services.consistency.formation_0k import compare_formation_0k

GROUP = "Formation enthalpy at 0 K and 298 K"

__all__ = ["CHECK_FORMATION_0K_AGREES_WITH_FORMATION_298K"]

CHECK_FORMATION_0K_AGREES_WITH_FORMATION_298K = ScientificCheck(
    group=GROUP,
    sort_key=1,
    code=None,
    asserts=(
        "A thermo record's formation enthalpy at 298.15 K is compared with its formation enthalpy at 0 K plus the "
        "thermal enthalpy increment of its species, from the statmech record it cites, less the increments of its "
        "elements in their reference states, and the residual is recorded."
    ),
    tier=CheckTier.review,
    channel=CodeChannel.none,
    thresholds=(
        ConstantThreshold(
            name="formation_0k_298k_tolerance",
            value=formation_0k.TOLERANCE_KJ_MOL,
            unit="kJ/mol",
            rationale=(
                "The rigid-rotor harmonic sum is within about 0.5 kJ/mol of tabulated increments for small molecules, "
                "light hydrides included, and rounding of reported values adds about 0.1, while the smallest "
                "convention error it catches, one hydrogen atom's element increment, is 4.2 kJ/mol."
            ),
        ),
    ),
    enforced_by=(PythonCheck(compare_formation_0k),),
    escape_hatch=None,
)
