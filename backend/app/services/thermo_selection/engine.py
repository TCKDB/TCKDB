"""The thermo ordering engine: the eligible candidates, ordered by a stored ordering or listed in administrative order.

Input is a set of *eligible* candidates (physically applicable, above the review floor, not rejected or deprecated) as
:class:`NormalizedCandidate` values; output is a :class:`Decision` over public refs. It reads no database, so a recorded
decision replays from its manifest alone.

Eligibility is settled before this runs. A stored ordering (:class:`OrderingSpec`) only orders the eligible candidates:
one eligible candidate is a sole eligible candidate, several that an ordering separates put the first under that
ordering, several that tie on every rule are incomparable alternatives listed in administrative order (review rank,
deposition time, id), none is no applicable candidate. With no ordering, several eligible candidates are always
incomparable alternatives. Outcomes and ordering are the domain-neutral kernel in :mod:`app.services.selection_kernel`,
whose semantics are documented there.
"""

from __future__ import annotations

from collections.abc import Sequence

from tckdb_schemas.selection_ordering import COUPLED_CLUSTER_HIGH_T1, MethodGroup

from app.schemas.reads.scientific_common import SelectionPolicy
from app.services.selection_kernel import (  # noqa: F401  (the BASIS_* sentences are re-exported unchanged)
    ADMIN_FIRST_BASIS,
    BASIS_INCOMPARABLE,
    BASIS_NONE_ELIGIBLE,
    BASIS_SOLE,
    AdminNode,
    OrderedNode,
    OrderingSpec,
    decide_alternatives,
    decide_ordered,
    order_admin,
)
from app.services.thermo_selection.models import Decision, NormalizedCandidate

_COUPLED_CLUSTER = frozenset({MethodGroup.cc_benchmark.value, MethodGroup.cc_standard.value})


def group_key(c: NormalizedCandidate) -> str:
    """The key a ``method_group`` rule places a candidate under: its method group, or the high-T1 key for a
    coupled-cluster record that carries the closed-shell T1 condition."""
    if c.method_group in _COUPLED_CLUSTER and c.t1_above_closed_shell_threshold:
        return COUPLED_CLUSTER_HIGH_T1
    return c.method_group


def _admin_node(c: NormalizedCandidate) -> AdminNode:
    return AdminNode(ref=c.thermo_ref, id_rank=c.id_rank, review_status=c.review_status, created_at=c.created_at)


def ordered_node(c: NormalizedCandidate) -> OrderedNode:
    return OrderedNode(
        ref=c.thermo_ref, id_rank=c.id_rank, review_status=c.review_status, created_at=c.created_at, group_key=group_key(c)
    )


def decide(
    candidates: Sequence[NormalizedCandidate], *, admin_policy: SelectionPolicy, ordering: OrderingSpec | None = None
) -> Decision:
    """Decide over eligible candidates. Pure; see the module docstring for the semantics."""
    candidates = list(candidates)
    if len({c.thermo_ref for c in candidates}) != len(candidates):
        raise ValueError("candidate refs must be distinct")
    reason = None
    if ordering is None:
        verdict = decide_alternatives([_admin_node(c) for c in candidates], admin_policy=admin_policy)
    else:
        ordered = decide_ordered([ordered_node(c) for c in candidates], ordering, admin_policy=admin_policy)
        verdict, reason = ordered.verdict, ordered.decided_by
    first = (
        {"thermo_ref": verdict.administrative_first_ref, "basis": ADMIN_FIRST_BASIS}
        if verdict.administrative_first_ref is not None
        else None
    )
    return Decision(
        outcome=verdict.outcome,
        selected_ref=verdict.selected_ref,
        basis=verdict.basis,
        fronts=verdict.fronts,
        administrative_order=verdict.administrative_order,
        administrative_first=first,
        ordering=ordering,
        decided_by=reason,
    )
