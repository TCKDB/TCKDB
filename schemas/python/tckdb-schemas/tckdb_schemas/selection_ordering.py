"""The closed rule vocabulary of a stored selection ordering.

An ordering is a named, versioned list of rules over the candidates a selection already found eligible. It decides only
the order in which eligible candidates are listed and which one comes first. It never changes, averages, corrects or
hides a value, and it never makes a record eligible: eligibility is judged before any ordering reads a rule.

The vocabulary is closed. A rule is one of the kinds below, with only the fields shown; there are no expressions, no
code and no rule that reads a database id, so a tie after every rule stays a tie. Rules apply in the order listed: a
later rule only separates candidates every earlier rule left equal.

``review_rank``
    Approved records before the others; ``not_reviewed`` and ``under_review`` rank together.
``method_group``
    The method group of the record's energy level of theory (:class:`MethodGroup`), best tier first. ``tiers`` is an
    ordered list of tiers; the keys within one tier rank equal. Every key of :class:`OrderingGroupKey` appears in exactly
    one tier. The groups are a coarse family order: nothing inside a group is compared (basis set, PNO threshold), so
    records in one tier tie and the next rule decides. ``coupled_cluster_high_t1`` is a key of the ordering only: a
    ``cc_benchmark`` or ``cc_standard`` record whose energy calculation carries the closed-shell T1 warning takes that
    key instead of its group.
``deposited_at``
    Newest or oldest deposition first.

The canonical JSON of a rule list (:func:`canonical_json`) and its digest (:func:`rules_digest`) identify a published
version: the same rules always give the same digest, whatever the key order or whitespace they arrived in.
"""

from __future__ import annotations

import hashlib
import json
from enum import Enum
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, RootModel, model_validator

#: Stable name of the rule vocabulary. The version is separate and is bumped when a rule kind or key is added or changes
#: meaning.
RULE_VOCABULARY_NAME = "selection_ordering_rules"
RULE_VOCABULARY_VERSION = 1

#: At most this many rules in one ordering.
MAX_RULES = 8


class MethodGroup(str, Enum):
    """A plain label for the kind of method an energy level of theory is.

    The same classification the outlier check reads for its tolerances and a stored ordering reads for its
    ``method_group`` rule.
    """

    cc_benchmark = "cc_benchmark"
    cc_standard = "cc_standard"
    multireference = "multireference"
    composite = "composite"
    composite_unvalidated = "composite_unvalidated"
    dft_bac = "dft_bac"
    dft = "dft"
    correlated_wavefunction = "correlated_wavefunction"
    semiempirical = "semiempirical"
    unclassified = "unclassified"


#: A coupled-cluster record that carries the closed-shell T1 warning; a key of the ordering, not a method group.
COUPLED_CLUSTER_HIGH_T1 = "coupled_cluster_high_t1"


class OrderingGroupKey(str, Enum):
    """A key a ``method_group`` rule places in a tier: every method group, and the high-T1 coupled-cluster key."""

    cc_benchmark = "cc_benchmark"
    cc_standard = "cc_standard"
    coupled_cluster_high_t1 = COUPLED_CLUSTER_HIGH_T1
    multireference = "multireference"
    composite = "composite"
    composite_unvalidated = "composite_unvalidated"
    dft_bac = "dft_bac"
    dft = "dft"
    correlated_wavefunction = "correlated_wavefunction"
    semiempirical = "semiempirical"
    unclassified = "unclassified"


class ReviewRankRule(BaseModel):
    """Approved before not reviewed and under review (which rank together)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["review_rank"]


class MethodGroupRule(BaseModel):
    """The method group of the energy level of theory, best tier first."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["method_group"]
    tiers: list[list[OrderingGroupKey]] = Field(min_length=1, max_length=len(OrderingGroupKey))

    @model_validator(mode="after")
    def _every_key_once(self) -> MethodGroupRule:
        flat = [key for tier in self.tiers for key in tier]
        if any(not tier for tier in self.tiers):
            raise ValueError("a tier lists at least one key")
        repeated = sorted({k.value for k in flat if flat.count(k) > 1})
        if repeated:
            raise ValueError(f"a key appears in more than one place: {', '.join(repeated)}")
        missing = sorted(k.value for k in OrderingGroupKey if k not in flat)
        if missing:
            raise ValueError(f"every key is placed in a tier; missing: {', '.join(missing)}")
        return self


class DepositedAtRule(BaseModel):
    """Newest or oldest deposition first."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["deposited_at"]
    direction: Literal["newest_first", "oldest_first"]


OrderingRule = Annotated[
    Union[ReviewRankRule, MethodGroupRule, DepositedAtRule],
    Field(discriminator="kind"),
]


class OrderingRules(RootModel[list[OrderingRule]]):
    """The ordered rules of one ordering: one to :data:`MAX_RULES`, each kind at most once."""

    root: list[OrderingRule] = Field(min_length=1, max_length=MAX_RULES)

    @model_validator(mode="after")
    def _each_kind_once(self) -> OrderingRules:
        kinds = [rule.kind for rule in self.root]
        repeated = sorted({k for k in kinds if kinds.count(k) > 1})
        if repeated:
            raise ValueError(f"a rule kind is used once: {', '.join(repeated)}")
        return self

    @property
    def rules(self) -> list[OrderingRule]:
        return self.root

    def canonical_json(self) -> str:
        """Compact JSON with sorted keys: the same rules give the same text whatever order the keys arrived in."""
        return json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=True)

    def digest(self) -> str:
        """The SHA-256 of :meth:`canonical_json`, as 64 hex characters."""
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()


def canonical_json(rules: OrderingRules | list) -> str:
    """The canonical JSON of a rule list (validated first when it is plain data)."""
    return _as_rules(rules).canonical_json()


def rules_digest(rules: OrderingRules | list) -> str:
    """The digest that identifies a published version of these rules."""
    return _as_rules(rules).digest()


def _as_rules(rules: OrderingRules | list) -> OrderingRules:
    return rules if isinstance(rules, OrderingRules) else OrderingRules.model_validate(rules)


__all__ = [
    "COUPLED_CLUSTER_HIGH_T1",
    "MAX_RULES",
    "RULE_VOCABULARY_NAME",
    "RULE_VOCABULARY_VERSION",
    "DepositedAtRule",
    "MethodGroup",
    "MethodGroupRule",
    "OrderingGroupKey",
    "OrderingRule",
    "OrderingRules",
    "ReviewRankRule",
    "canonical_json",
    "rules_digest",
]
