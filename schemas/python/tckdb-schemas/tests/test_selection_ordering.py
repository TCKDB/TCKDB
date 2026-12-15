"""The closed rule vocabulary of a stored selection ordering."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from tckdb_schemas.selection_ordering import (
    MAX_RULES,
    MethodGroup,
    OrderingGroupKey,
    OrderingRules,
    canonical_json,
    rules_digest,
)

TIERS = [
    ["cc_benchmark", "cc_standard"],
    ["multireference"],
    ["coupled_cluster_high_t1"],
    ["composite"],
    ["composite_unvalidated"],
    ["dft_bac"],
    ["dft", "correlated_wavefunction"],
    ["semiempirical"],
    ["unclassified"],
]
RULES = [
    {"kind": "review_rank"},
    {"kind": "method_group", "tiers": TIERS},
    {"kind": "deposited_at", "direction": "newest_first"},
]


def test_a_complete_rule_list_validates_and_keeps_its_order():
    rules = OrderingRules.model_validate(RULES)
    assert [r.kind for r in rules.rules] == ["review_rank", "method_group", "deposited_at"]


def test_the_group_keys_are_every_method_group_and_the_high_t1_key():
    assert {k.value for k in OrderingGroupKey} == {g.value for g in MethodGroup} | {"coupled_cluster_high_t1"}


@pytest.mark.parametrize(
    "bad",
    [
        [{"kind": "database_id"}],
        [{"kind": "review_rank"}, {"kind": "review_rank"}],
        [],
        [{"kind": "review_rank", "extra": 1}],
        [{"kind": "deposited_at", "direction": "sideways"}],
        [{"kind": "review_rank"}] * (MAX_RULES + 1),
    ],
)
def test_the_vocabulary_is_closed(bad):
    with pytest.raises(ValidationError):
        OrderingRules.model_validate(bad)


def test_a_tier_list_must_place_every_key_exactly_once():
    omitted = [t for t in TIERS if t != ["unclassified"]]
    repeated = [*TIERS, ["dft"]]
    empty_tier = [*TIERS, []]
    for tiers in (omitted, repeated, empty_tier, []):
        with pytest.raises(ValidationError):
            OrderingRules.model_validate([{"kind": "method_group", "tiers": tiers}])
    with pytest.raises(ValidationError):
        OrderingRules.model_validate([{"kind": "method_group", "tiers": [*TIERS[:-1], ["made_up"]]}])


def test_the_digest_is_stable_across_key_order_and_whitespace():
    shuffled = json.loads(json.dumps([dict(reversed(list(r.items()))) for r in RULES], indent=4))
    assert rules_digest(shuffled) == rules_digest(RULES)
    assert canonical_json(shuffled) == canonical_json(RULES)
    assert len(rules_digest(RULES)) == 64


def test_a_changed_rule_changes_the_digest():
    other = [*RULES[:2], {"kind": "deposited_at", "direction": "oldest_first"}]
    assert rules_digest(other) != rules_digest(RULES)


def test_there_is_no_rule_that_reads_an_id():
    kinds = {r.kind for r in OrderingRules.model_validate(RULES).rules}
    assert not any("id" in k.split("_") for k in kinds)
    with pytest.raises(ValidationError):
        OrderingRules.model_validate([{"kind": "id_rank"}])
