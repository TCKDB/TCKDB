"""Apply a stored ordering to eligible nodes. Pure: no database, no domain knowledge beyond the closed rule vocabulary.

Eligibility is judged before any of this runs; an ordering only orders the nodes it is given. It never changes,
averages, corrects or hides a value, and the database id is never a rule: nodes equal on every rule stay a tie, listed
in the administrative display order and none chosen.

Every value a rule reads is a token the node carries (a review status, a group key, a timestamp), and every sentence
here is rendered from tokens, so no depositor text can reach it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from tckdb_schemas.selection_ordering import (
    RULE_VOCABULARY_VERSION,
    DepositedAtRule,
    MethodGroupRule,
    OrderingRule,
    OrderingRules,
    ReviewRankRule,
    rules_digest,
)

from app.db.models.common import RecordReviewStatus
from app.schemas.reads.scientific_common import REVIEW_RANK, SelectionPolicy
from app.services.selection_kernel.graph import (
    BASIS_NONE_ELIGIBLE,
    BASIS_SOLE,
    AdminNode,
    GraphVerdict,
    order_admin,
)
from app.services.selection_kernel.vocabulary import Outcome

BASIS_TIED_UNDER_ORDERING = (
    "several candidates tie under ordering {label} after every rule; none is chosen and they are listed in display order"
)
BASIS_FIRST_UNDER_ORDERING = "first under ordering {label}: {rule}"


class OrderingRecordError(ValueError):
    """A recorded ordering cannot be read by this registry: an unknown vocabulary version, rules the vocabulary refuses,
    or rules that no longer match their digest."""


@dataclass(frozen=True)
class OrderingSpec:
    """One published version of an ordering, as a selection applies and records it."""

    ref: str
    name: str
    version: int
    rule_vocabulary_version: int
    rules: OrderingRules
    rules_digest: str

    @property
    def label(self) -> str:
        return f"{self.name} v{self.version}"

    def to_record(self) -> dict[str, Any]:
        """JSON-ready, public tokens only; the form a manifest holds."""
        return {
            "ref": self.ref,
            "name": self.name,
            "version": self.version,
            "rule_vocabulary_version": self.rule_vocabulary_version,
            "rules_digest": self.rules_digest,
            "rules": self.rules.model_dump(mode="json"),
        }

    @classmethod
    def from_record(cls, raw: Any) -> OrderingSpec:
        """Read a recorded ordering back, refusing one this registry cannot honour."""
        try:
            version = raw["rule_vocabulary_version"]
            if version != RULE_VOCABULARY_VERSION:
                raise OrderingRecordError(
                    f"the ordering was recorded under rule vocabulary version {version!r}; this registry reads "
                    f"version {RULE_VOCABULARY_VERSION}"
                )
            rules = OrderingRules.model_validate(raw["rules"])
            recorded = raw["rules_digest"]
            spec = cls(
                ref=raw["ref"], name=raw["name"], version=int(raw["version"]),
                rule_vocabulary_version=version, rules=rules, rules_digest=recorded,
            )
        except OrderingRecordError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise OrderingRecordError(f"the recorded ordering is unreadable: {exc.__class__.__name__}") from exc
        if rules_digest(rules) != recorded:
            raise OrderingRecordError("the recorded ordering's rules do not match its digest")
        return spec


@dataclass(frozen=True)
class OrderedNode:
    """What an ordering reads about one eligible node: its public ref, its review status and deposition time, and the
    ordering key of its method group. ``id_rank`` is an ordinal for the display order only; no rule reads it."""

    ref: str
    id_rank: int
    review_status: RecordReviewStatus
    created_at: datetime
    group_key: str

    def admin(self) -> AdminNode:
        return AdminNode(ref=self.ref, id_rank=self.id_rank, review_status=self.review_status, created_at=self.created_at)


def _tier_positions(rule: MethodGroupRule) -> dict[str, int]:
    return {key.value: position for position, tier in enumerate(rule.tiers) for key in tier}


def _rule_value(rule: OrderingRule, node: OrderedNode) -> tuple[Any, Any]:
    """``(sort value, token)`` of ``node`` under one rule; lower sort values come first."""
    if isinstance(rule, ReviewRankRule):
        return REVIEW_RANK[node.review_status], node.review_status.value
    if isinstance(rule, MethodGroupRule):
        return _tier_positions(rule)[node.group_key], node.group_key
    if isinstance(rule, DepositedAtRule):
        stamp = node.created_at.timestamp()
        return (-stamp if rule.direction == "newest_first" else stamp), node.created_at.isoformat()
    raise TypeError(f"unknown rule {rule!r}")  # pragma: no cover - the vocabulary is closed


def rank_key(node: OrderedNode, rules: OrderingRules) -> tuple:
    """The sort values of ``node`` under each rule in order; equal keys are a tie."""
    return tuple(_rule_value(rule, node)[0] for rule in rules.rules)


def rule_values(node: OrderedNode, rules: OrderingRules) -> dict[str, str]:
    """The token each rule read on ``node``, by rule kind: what placed it."""
    return {rule.kind: _rule_value(rule, node)[1] for rule in rules.rules}


def fronts(
    nodes: Sequence[OrderedNode], rules: OrderingRules, *, admin_policy: SelectionPolicy
) -> tuple[tuple[OrderedNode, ...], ...]:
    """Tiers of nodes equal on every rule, best first. Within a tier the nodes are in administrative display order."""
    by_ref = {n.ref: n for n in nodes}
    display = [by_ref[a.ref] for a in order_admin([n.admin() for n in nodes], admin_policy)]
    tiers: dict[tuple, list[OrderedNode]] = {}
    for node in display:
        tiers.setdefault(rank_key(node, rules), []).append(node)
    return tuple(tuple(tiers[key]) for key in sorted(tiers))


def decided_by(first: OrderedNode, second: OrderedNode, rules: OrderingRules) -> dict[str, str] | None:
    """The first rule on which two nodes differ, with the token each carries; ``None`` when they tie."""
    for rule in rules.rules:
        a, b = _rule_value(rule, first), _rule_value(rule, second)
        if a[0] != b[0]:
            return {"rule": rule.kind, "first": a[1], "second": b[1]}
    return None


def render_decided_by(decision: dict[str, str]) -> str:
    """The plain sentence for a ``decided_by`` record, built from its tokens."""
    rule, first, second = decision["rule"], decision["first"], decision["second"]
    if rule == "review_rank":
        return f"review rank ({first} before {second})"
    if rule == "method_group":
        return f"method group ({first} before {second})"
    if rule == "deposited_at":
        return f"deposited at ({first} before {second})"
    raise ValueError(rule)  # pragma: no cover - the vocabulary is closed


@dataclass(frozen=True)
class OrderedVerdict:
    """The verdict of an ordered decision: the kernel's ``GraphVerdict`` and the rule that separated the first tier."""

    verdict: GraphVerdict
    decided_by: dict[str, str] | None


def decide_ordered(
    nodes: Sequence[OrderedNode], ordering: OrderingSpec, *, admin_policy: SelectionPolicy
) -> OrderedVerdict:
    """The outcome over ``nodes`` under a stored ordering.

    none: ``no_applicable_candidate``; one: ``sole_eligible_candidate``; several with one first tier:
    ``first_under_ordering``, naming the rule that separated it from the next tier; several tied in the first tier:
    ``incomparable_alternatives`` with none selected. ``fronts`` are the tiers, best first.
    """
    nodes = list(nodes)
    if len({n.ref for n in nodes}) != len(nodes):
        raise ValueError("candidate refs must be distinct")
    display = tuple(a.ref for a in order_admin([n.admin() for n in nodes], admin_policy))
    if not nodes:
        return OrderedVerdict(GraphVerdict(Outcome.no_applicable_candidate, None, BASIS_NONE_ELIGIBLE, (), display, None), None)
    tiers = fronts(nodes, ordering.rules, admin_policy=admin_policy)
    tier_refs = tuple(tuple(n.ref for n in tier) for tier in tiers)
    if len(nodes) == 1:
        return OrderedVerdict(
            GraphVerdict(Outcome.sole_eligible_candidate, display[0], BASIS_SOLE, tier_refs, display, None), None
        )
    top = tiers[0]
    if len(top) == 1:
        reason = decided_by(top[0], tiers[1][0], ordering.rules)
        assert reason is not None  # the tiers differ on some rule, or they would be one tier
        basis = BASIS_FIRST_UNDER_ORDERING.format(label=ordering.label, rule=render_decided_by(reason))
        return OrderedVerdict(
            GraphVerdict(Outcome.first_under_ordering, top[0].ref, basis, tier_refs, display, None), reason
        )
    basis = BASIS_TIED_UNDER_ORDERING.format(label=ordering.label)
    return OrderedVerdict(
        GraphVerdict(Outcome.incomparable_alternatives, None, basis, tier_refs, display, top[0].ref), None
    )


__all__ = [
    "BASIS_FIRST_UNDER_ORDERING",
    "BASIS_TIED_UNDER_ORDERING",
    "OrderedNode",
    "OrderedVerdict",
    "OrderingRecordError",
    "OrderingSpec",
    "decide_ordered",
    "decided_by",
    "fronts",
    "rank_key",
    "render_decided_by",
    "rule_values",
]
