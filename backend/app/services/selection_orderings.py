"""Stored selection orderings: the seeded default, and resolving an ordering a request names (or none) to its rules.

An ordering is read through :func:`resolve_ordering`; the rules are validated against the closed vocabulary and their
digest on every read, so a row that no longer reads as published is a server fault and never a silent fallback to
another order.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session
from tckdb_schemas.selection_ordering import DepositedAtRule, MethodGroupRule, OrderingRules, ReviewRankRule

from app.api.errors import not_found
from app.db.models.selection_ordering import DEFAULT_SCOPE_INSTANCE, SelectionOrdering, SelectionOrderingDefault
from app.services.public_refs import PREFIXES
from app.services.scientific_read.handles import handle_type_mismatch_error, is_ref_handle
from app.services.selection_kernel.ordering import OrderingRecordError, OrderingSpec

#: The seeded default: review rank, then the method group of the energy level (coupled cluster first, a method in no
#: group last), then newest deposited first.
SEEDED_DEFAULT_NAME = "tckdb_default"
SEEDED_DEFAULT_VERSION = 1
SEEDED_DEFAULT_RULES: list[dict] = [
    {"kind": "review_rank"},
    {
        "kind": "method_group",
        "tiers": [
            ["cc_benchmark", "cc_standard"],
            ["multireference"],
            ["coupled_cluster_high_t1"],
            ["composite"],
            ["composite_unvalidated"],
            ["dft_bac"],
            ["dft", "correlated_wavefunction"],
            ["semiempirical"],
            ["unclassified"],
        ],
    },
    {"kind": "deposited_at", "direction": "newest_first"},
]


class OrderingFault(RuntimeError):
    """A stored ordering, or the pointer to the instance default, cannot be read as published."""


def spec_of(row: SelectionOrdering) -> OrderingSpec:
    """The ordering a row records, validated: the rules must read under the closed vocabulary and match their digest."""
    try:
        return OrderingSpec.from_record(
            {
                "ref": row.public_ref,
                "name": row.name,
                "version": row.version,
                "rule_vocabulary_version": row.rule_vocabulary_version,
                "rules": row.rules,
                "rules_digest": row.rules_digest,
            }
        )
    except OrderingRecordError as exc:
        raise OrderingFault(f"selection ordering {row.public_ref} does not read as published: {exc}") from exc


def instance_default_row(session: Session) -> SelectionOrdering:
    row = session.scalar(
        select(SelectionOrdering)
        .join(SelectionOrderingDefault, SelectionOrderingDefault.ordering_id == SelectionOrdering.id)
        .where(SelectionOrderingDefault.scope == DEFAULT_SCOPE_INSTANCE)
    )
    if row is None:
        raise OrderingFault("the instance has no default selection ordering")
    return row


def ordering_row(session: Session, ref: str) -> SelectionOrdering:
    """The ordering a public ref names. A non-ordering ref is a 422, an unknown one a 404; an id is never accepted."""
    if not is_ref_handle(ref):
        raise ValueError(f"invalid_handle: {ref!r} is not a <prefix>_<body> public ref")
    expected = PREFIXES[SelectionOrdering.__name__]
    prefix = ref.split("_", 1)[0]
    if prefix != expected:
        raise handle_type_mismatch_error("selection_ordering", expected, prefix, noun="handle")
    row = session.scalar(select(SelectionOrdering).where(SelectionOrdering.public_ref == ref))
    if row is None:
        raise not_found("selection_ordering", ref=ref, code="handle_not_found")
    return row


def resolve_ordering(session: Session, ref: str | None) -> OrderingSpec:
    """The ordering a request names, or the instance default when it names none."""
    return spec_of(instance_default_row(session) if ref is None else ordering_row(session, ref))


def list_ordering_rows(session: Session) -> list[SelectionOrdering]:
    """Every published version, newest version of each name first, then by name."""
    rows = list(session.scalars(select(SelectionOrdering).order_by(SelectionOrdering.name, SelectionOrdering.version.desc())))
    newest: dict[str, SelectionOrdering] = {}
    for row in rows:
        newest.setdefault(row.name, row)
    return sorted(rows, key=lambda r: (r is not newest[r.name], r.name, -r.version))


def explain_rules(rules: OrderingRules) -> list[str]:
    """One plain sentence per rule, rendered from the rule's tokens."""
    sentences: list[str] = []
    for rule in rules.rules:
        if isinstance(rule, ReviewRankRule):
            sentences.append("Approved records come first; not_reviewed and under_review records rank together.")
        elif isinstance(rule, MethodGroupRule):
            tiers = " before ".join(" = ".join(key.value for key in tier) for tier in rule.tiers)
            sentences.append(
                f"By the method group of the record's energy level of theory, first to last: {tiers}. "
                "Keys joined by = rank equal."
            )
        elif isinstance(rule, DepositedAtRule):
            sentences.append(
                "Newest deposited first." if rule.direction == "newest_first" else "Oldest deposited first."
            )
    return sentences


def is_instance_default(session: Session, row: SelectionOrdering) -> bool:
    return instance_default_row(session).id == row.id


__all__ = [
    "SEEDED_DEFAULT_NAME",
    "SEEDED_DEFAULT_RULES",
    "SEEDED_DEFAULT_VERSION",
    "OrderingFault",
    "explain_rules",
    "instance_default_row",
    "is_instance_default",
    "list_ordering_rows",
    "ordering_row",
    "resolve_ordering",
    "spec_of",
]
