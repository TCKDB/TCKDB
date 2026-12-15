"""The domain-neutral core of selection.

Eligible nodes and an administrative key go in; an outcome and the display order come out. Without a stored ordering
there is no method-versus-method ranking here: one eligible candidate is a sole eligible candidate, several are
incomparable alternatives listed in administrative order, none is no applicable candidate. A selector that applies a
stored ordering (:mod:`app.services.selection_kernel.ordering`) may also name the candidate that comes first under it.
Nothing here knows what a node *is* (a formation enthalpy, a rate coefficient, a determination): each selector keeps its
own quantity checks, candidate types and serialization, and passes this module only refs and the keys the order needs.
"""

from app.services.selection_kernel.graph import (
    ADMIN_FIRST_BASIS,
    BASIS_INCOMPARABLE,
    BASIS_NONE_ELIGIBLE,
    BASIS_SOLE,
    AdminNode,
    GraphVerdict,
    decide_alternatives,
    order_admin,
)
from app.services.selection_kernel.ordering import (
    OrderedNode,
    OrderedVerdict,
    OrderingRecordError,
    OrderingSpec,
    decide_ordered,
)
from app.services.selection_kernel.vocabulary import Applicability, Outcome

__all__ = [
    "ADMIN_FIRST_BASIS",
    "BASIS_INCOMPARABLE",
    "BASIS_NONE_ELIGIBLE",
    "BASIS_SOLE",
    "AdminNode",
    "Applicability",
    "GraphVerdict",
    "OrderedNode",
    "OrderedVerdict",
    "OrderingRecordError",
    "OrderingSpec",
    "Outcome",
    "decide_alternatives",
    "decide_ordered",
    "order_admin",
]
