"""The symmetry factor a master-equation input gives a barrierless rate, against the one its parts imply.

MESS divides the number of states of a barrierless core by one ``SymmetryFactor``. For a VRC-TST flux (``Core Rotd``)
the factor that makes one barrier right is ``sigma_A * sigma_B * s * facets_sampled / facets_total``; for phase space
theory (``Core PhaseSpaceTheory``) it is ``sigma_A * sigma_B * s``. ``sigma`` is the external rotational symmetry number
of a fragment (an atom is 1), ``s`` is 2 for identical fragments and 1 otherwise, ``facets_sampled`` is the sum of the
sampler's face weights over the faces it sampled, and ``facets_total`` is the number of faces the dividing surface has.
A producer may fold the dynamical correction factor ``kappa`` into the value it gives MESS, so a value equal to the
product divided by ``kappa`` agrees too.

The facet term holds only when the facets are equivalent by symmetry, and sampler conventions differ: a mismatch is a
warning, never a refusal.

The server calls :func:`barrierless_symmetry_warnings` when it stores a rate; a producer calls the same function before
the POST.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, NamedTuple

#: The stated symmetry factor of the master-equation input is not what the fragments' symmetry numbers imply.
W_KINETICS_BARRIERLESS_SYMMETRY_FACTOR_MISMATCH = "kinetics_barrierless_symmetry_factor_mismatch"

#: Relative tolerance of the comparison; MESS inputs carry rounded values.
BARRIERLESS_SYMMETRY_TOLERANCE = 1e-3

__all__ = [
    "BARRIERLESS_SYMMETRY_TOLERANCE",
    "W_KINETICS_BARRIERLESS_SYMMETRY_FACTOR_MISMATCH",
    "BarrierlessSymmetryWarning",
    "barrierless_symmetry_warnings",
]

_VRC = "vrc_tst"
_PST = "phase_space_theory"


class BarrierlessSymmetryWarning(NamedTuple):
    """One symmetry warning: its code and its context.

    ``context`` holds ``method``, ``stated`` (the factor given to the master-equation program), ``product`` (what the
    fragments' symmetry numbers imply), ``product_over_kappa`` (the product divided by the dynamical correction factor,
    ``None`` when none is stated) and ``tolerance`` (the relative tolerance).
    """

    code: str
    context: dict[str, Any]


def _method_name(method: Any) -> str:
    return str(getattr(method, "value", method))


def _agrees(stated: float, expected: float, tolerance: float) -> bool:
    return abs(stated - expected) <= tolerance * abs(expected)


def barrierless_symmetry_warnings(
    *,
    method: Any,
    fragment_symmetry_numbers: Sequence[int],
    identical_fragments: bool,
    master_equation_symmetry_factor: float,
    facets_sampled: int | None = None,
    facets_total: int | None = None,
    dynamical_correction_factor: float | None = None,
    tolerance: float = BARRIERLESS_SYMMETRY_TOLERANCE,
) -> list[BarrierlessSymmetryWarning]:
    """The symmetry warning a barrierless rate earns, or an empty list when its factor agrees or cannot be judged.

    No warning when ``master_equation_symmetry_factor`` equals the product, or the product divided by
    ``dynamical_correction_factor``, within the relative ``tolerance``. Nothing is judged for a method other than
    ``vrc_tst`` and ``phase_space_theory``, for a ``vrc_tst`` rate without both facet counts, or for a value that is not
    a positive finite number.

    :param method: ``vrc_tst`` or ``phase_space_theory`` (a ``RateTreatment`` or its value).
    :param fragment_symmetry_numbers: The external rotational symmetry numbers of the two fragments.
    :param identical_fragments: Whether the two fragments are the same species (``s = 2``).
    :param master_equation_symmetry_factor: The ``SymmetryFactor`` the master-equation input gives the barrier.
    :param facets_sampled: ``vrc_tst``: the sum of the face weights over the sampled faces.
    :param facets_total: ``vrc_tst``: the number of faces of the dividing surface.
    :param dynamical_correction_factor: ``kappa``, when stated; a value folded with it is accepted too.
    :param tolerance: Relative tolerance of the comparison.
    :returns: At most one :class:`BarrierlessSymmetryWarning`, code ``kinetics_barrierless_symmetry_factor_mismatch``.
    """
    name = _method_name(method)
    if name not in (_VRC, _PST) or len(fragment_symmetry_numbers) != 2:
        return []
    numbers = [float(n) for n in fragment_symmetry_numbers]
    if not all(math.isfinite(n) and n > 0 for n in numbers):
        return []
    if not (math.isfinite(master_equation_symmetry_factor) and master_equation_symmetry_factor > 0):
        return []
    product = numbers[0] * numbers[1] * (2.0 if identical_fragments else 1.0)
    if name == _VRC:
        if facets_sampled is None or facets_total is None or facets_sampled <= 0 or facets_total <= 0:
            return []
        product = product * facets_sampled / facets_total
    kappa = dynamical_correction_factor
    folded = product / kappa if kappa is not None and math.isfinite(kappa) and kappa > 0 else None
    stated = float(master_equation_symmetry_factor)
    if _agrees(stated, product, tolerance) or (folded is not None and _agrees(stated, folded, tolerance)):
        return []
    return [
        BarrierlessSymmetryWarning(
            W_KINETICS_BARRIERLESS_SYMMETRY_FACTOR_MISMATCH,
            {
                "method": name,
                "stated": stated,
                "product": product,
                "product_over_kappa": folded,
                "tolerance": tolerance,
            },
        )
    ]
