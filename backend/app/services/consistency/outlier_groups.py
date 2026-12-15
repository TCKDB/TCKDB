"""The outlier tolerance each method group carries.

The groups are those of :mod:`app.services.method_groups`, the classification a stored selection ordering reads too. A
tolerance only decides whether a difference between two values is reported as a finding; it ranks, hides and selects
nothing.
"""

from __future__ import annotations

from collections.abc import Iterable

from app.services.method_groups import (
    CC_BENCHMARK,
    CC_STANDARD,
    COMPOSITE,
    COMPOSITE_UNVALIDATED,
    CORRELATED_WAVEFUNCTION,
    DFT,
    DFT_BAC,
    MULTIREFERENCE,
    SEMIEMPIRICAL,
    UNCLASSIFIED,
)

# Tolerances: TCKDB paper SI, outlier check.
TOLERANCE_KJ_MOL: dict[str, float] = {
    CC_BENCHMARK: 4.0,
    MULTIREFERENCE: 8.0,
    CC_STANDARD: 8.0,
    COMPOSITE: 8.0,
    COMPOSITE_UNVALIDATED: 13.0,
    DFT_BAC: 20.0,
    DFT: 25.0,
    CORRELATED_WAVEFUNCTION: 25.0,
    SEMIEMPIRICAL: 25.0,
    UNCLASSIFIED: 25.0,
}


def pair_tolerance(groups: Iterable[str]) -> float:
    """The tolerance for a comparison among records of these groups: the widest of them."""
    return max(TOLERANCE_KJ_MOL[group] for group in groups)


__all__ = ["TOLERANCE_KJ_MOL", "pair_tolerance"]
