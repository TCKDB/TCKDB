"""The sign rule on an Arrhenius pre-exponential factor, shared by every model that carries one.

For one expression ``k(T) = A T^n exp(-Ea/RT)`` has the sign of ``A``, so a lone expression with
``A <= 0`` is zero or negative at every temperature: a failed fit or a unit or sign slip, never a
rate constant. A term of a sum (two or more terms at one evaluation point) may have either finite
sign, because only the sum is a rate. The rule judges single expressions and never evaluates a sum;
a non-finite ``A`` is refused on every term. Producers can import these functions to check a value
before sending it.
"""

from __future__ import annotations

import math
from collections.abc import Hashable, Iterable

from tckdb_schemas.coded_error import CodedValidationError

#: A lone expression has ``a <= 0``, or any term has a non-finite ``a``.
W_KINETICS_ARRHENIUS_A_NOT_POSITIVE = "kinetics_arrhenius_a_not_positive"

__all__ = [
    "W_KINETICS_ARRHENIUS_A_NOT_POSITIVE",
    "arrhenius_a_refusal",
    "summed_arrhenius_a_refusal",
]


def arrhenius_a_refusal(a: float | None, *, field: str, alone: bool) -> CodedValidationError | None:
    """Return the refusal for ``a``, or ``None`` if it is acceptable.

    :param a: The pre-exponential factor; ``None`` is not stated and never refused.
    :param field: Path of the value in the payload, named in the refusal.
    :param alone: Whether ``a`` is a single expression (needs ``a > 0``) or one term of a sum.

    A non-finite ``a`` is carried in the context as its string form (``'nan'``, ``'inf'``) so the error body stays JSON.
    """
    if a is None:
        return None
    finite = math.isfinite(a)
    if finite and (a > 0 or not alone):
        return None
    return CodedValidationError(
        W_KINETICS_ARRHENIUS_A_NOT_POSITIVE,
        f"{field} is {a!r}: a lone Arrhenius expression needs a finite A greater than zero, "
        "and a term of a sum needs a finite A of either sign.",
        context={
            "field": field,
            "a": a if finite else str(a),
            "expression": "single" if alone else "term_of_sum",
            "reason": "not_positive" if finite else "not_finite",
        },
    )


def summed_arrhenius_a_refusal(terms: Iterable[tuple[Hashable, str, float | None]]) -> CodedValidationError | None:
    """Return the first refusal over ``(evaluation point, field, a)`` terms, in input order.

    Terms sharing an evaluation point (a PLOG pressure, or one key for every term of a
    sum-of-Arrhenius rate) are a sum; a point with one term is a single expression.
    """
    listed = list(terms)
    size: dict[Hashable, int] = {}
    for point, _, a in listed:
        if a is not None:
            size[point] = size.get(point, 0) + 1
    for point, field, a in listed:
        refusal = arrhenius_a_refusal(a, field=field, alone=size.get(point, 0) == 1)
        if refusal is not None:
            return refusal
    return None
