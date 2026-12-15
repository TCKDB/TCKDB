"""A stored ordering applied to plain nodes: tiers, the rule that decided, ties, and the sentences."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from tckdb_schemas.selection_ordering import OrderingRules, rules_digest

from app.db.models.common import RecordReviewStatus as S
from app.schemas.reads.scientific_common import SelectionPolicy
from app.services.selection_kernel import OrderedNode, OrderingRecordError, OrderingSpec, Outcome, decide_ordered
from app.services.selection_kernel.ordering import decided_by, fronts, render_decided_by, rule_values
from app.services.selection_orderings import SEEDED_DEFAULT_RULES

T0 = datetime(2026, 6, 1)


def spec(rules=SEEDED_DEFAULT_RULES, name="tckdb_default", version=1) -> OrderingSpec:
    return OrderingSpec(
        ref="ord_test", name=name, version=version, rule_vocabulary_version=1,
        rules=OrderingRules.model_validate(rules), rules_digest=rules_digest(rules),
    )


def node(ref, group, *, status=S.not_reviewed, age=0, rank=None):
    return OrderedNode(
        ref=ref, id_rank=rank if rank is not None else sum(map(ord, ref)), review_status=status,
        created_at=T0 - timedelta(days=age), group_key=group,
    )


def decide(nodes, **kw):
    return decide_ordered(nodes, spec(**kw), admin_policy=SelectionPolicy.default)


CH3_STYLE = [
    node("xtb", "semiempirical", age=0),
    node("b3lyp", "dft", age=1),
    node("cbs-qb3", "composite_unvalidated", age=2),
    node("g4", "composite", age=3),
    node("ccsdt-f12", "cc_benchmark", age=4),
]


def test_a_ch3_style_set_is_ordered_by_method_group_when_review_rank_is_equal():
    result = decide(CH3_STYLE)
    verdict = result.verdict
    assert verdict.outcome is Outcome.first_under_ordering and verdict.selected_ref == "ccsdt-f12"
    assert verdict.fronts == (("ccsdt-f12",), ("g4",), ("cbs-qb3",), ("b3lyp",), ("xtb",))
    assert result.decided_by == {"rule": "method_group", "first": "cc_benchmark", "second": "composite"}
    assert verdict.basis == "first under ordering tckdb_default v1: method group (cc_benchmark before composite)"


def test_the_high_t1_coupled_cluster_record_sits_between_multireference_and_composite():
    nodes = [node("mrci", "multireference"), node("cc-t1", "coupled_cluster_high_t1"), node("g4", "composite")]
    assert decide(nodes).verdict.fronts == (("mrci",), ("cc-t1",), ("g4",))
    assert decide([node("cc-t1", "coupled_cluster_high_t1"), node("cc", "cc_benchmark")]).verdict.selected_ref == "cc"


def test_the_two_coupled_cluster_groups_share_the_first_tier_and_the_next_rule_decides():
    nodes = [node("standard", "cc_standard", age=1), node("benchmark", "cc_benchmark", age=5)]
    result = decide(nodes)
    assert result.verdict.selected_ref == "standard" and result.decided_by["rule"] == "deposited_at"
    older_standard = [node("standard", "cc_standard", age=9), node("benchmark", "cc_benchmark", age=2)]
    assert decide(older_standard).verdict.selected_ref == "benchmark"
    tie = decide([node("a", "cc_standard", rank=1), node("b", "cc_benchmark", rank=2)]).verdict
    assert tie.outcome is Outcome.incomparable_alternatives and set(tie.fronts[0]) == {"a", "b"}


def test_a_standard_coupled_cluster_record_ranks_above_a_composite_and_a_multireference_one():
    nodes = [node("g4", "composite"), node("mrci", "multireference"), node("ccsdt", "cc_standard")]
    assert decide(nodes).verdict.fronts == (("ccsdt",), ("mrci",), ("g4",))
    flagged = [node("g4", "composite"), node("mrci", "multireference"), node("ccsdt", "coupled_cluster_high_t1")]
    assert decide(flagged).verdict.fronts == (("mrci",), ("ccsdt",), ("g4",))


def test_review_rank_comes_before_the_method_group():
    nodes = [node("approved-dft", "dft", status=S.approved), node("unreviewed-cc", "cc_benchmark")]
    result = decide(nodes)
    assert result.verdict.selected_ref == "approved-dft"
    assert result.decided_by == {"rule": "review_rank", "first": "approved", "second": "not_reviewed"}
    assert "review rank (approved before not_reviewed)" in result.verdict.basis


def test_under_review_and_not_reviewed_rank_together():
    nodes = [node("a", "dft", status=S.under_review), node("b", "dft", status=S.not_reviewed)]
    assert decide(nodes).verdict.outcome is Outcome.incomparable_alternatives


def test_the_newest_record_decides_within_a_group_and_the_rule_is_named():
    nodes = [node("old", "dft", age=30), node("new", "dft", age=1)]
    result = decide(nodes)
    assert result.verdict.selected_ref == "new" and result.decided_by["rule"] == "deposited_at"
    assert result.verdict.basis.startswith("first under ordering tckdb_default v1: deposited at (")


def test_a_full_tie_stays_a_tie_and_swapping_ids_changes_nothing():
    a, b = node("a", "dft", rank=1), node("b", "dft", rank=2)
    swapped = [node("a", "dft", rank=2), node("b", "dft", rank=1)]
    for nodes in ([a, b], swapped):
        verdict = decide(nodes).verdict
        assert verdict.outcome is Outcome.incomparable_alternatives and verdict.selected_ref is None
        assert set(verdict.fronts[0]) == {"a", "b"} and len(verdict.fronts) == 1
        assert "tie under ordering tckdb_default v1" in verdict.basis
        assert verdict.administrative_first_ref == verdict.fronts[0][0]


def test_the_tie_is_only_the_first_tier_and_later_tiers_are_still_listed():
    nodes = [node("a", "dft", rank=1), node("b", "dft", rank=2), node("c", "semiempirical", rank=3)]
    verdict = decide(nodes).verdict
    assert verdict.outcome is Outcome.incomparable_alternatives and verdict.fronts[1] == ("c",)


def test_permuted_id_ranks_never_change_the_tiers():
    base = [node(f"n{i}", g, rank=i) for i, g in enumerate(["dft", "cc_benchmark", "dft", "semiempirical"])]
    tiers = [{n.ref for n in tier} for tier in fronts(base, spec().rules, admin_policy=SelectionPolicy.default)]
    reranked = [node(n.ref, n.group_key, rank=100 - n.id_rank) for n in base]
    assert [{n.ref for n in tier} for tier in fronts(reranked, spec().rules, admin_policy=SelectionPolicy.default)] == tiers


def test_none_and_one_node():
    assert decide([]).verdict.outcome is Outcome.no_applicable_candidate
    one = decide([node("only", "dft")])
    assert one.verdict.outcome is Outcome.sole_eligible_candidate and one.decided_by is None


def test_an_ordering_with_no_group_rule_ignores_the_method():
    rules = [{"kind": "review_rank"}, {"kind": "deposited_at", "direction": "oldest_first"}]
    result = decide([node("new", "cc_benchmark", age=1), node("old", "unclassified", age=9)], rules=rules)
    assert result.verdict.selected_ref == "old"


def test_decided_by_and_rule_values_are_tokens():
    a, b = node("a", "dft", status=S.approved), node("b", "dft")
    rules = spec().rules
    assert decided_by(a, b, rules) == {"rule": "review_rank", "first": "approved", "second": "not_reviewed"}
    assert decided_by(a, node("c", "dft", status=S.approved), rules) is None
    assert rule_values(a, rules) == {
        "review_rank": "approved", "method_group": "dft", "deposited_at": a.created_at.isoformat()}
    assert render_decided_by({"rule": "method_group", "first": "dft", "second": "unclassified"}) == (
        "method group (dft before unclassified)")


def test_the_spec_round_trips_and_refuses_edited_rules_or_a_newer_vocabulary():
    s = spec()
    assert OrderingSpec.from_record(s.to_record()) == s
    edited = s.to_record()
    edited["rules"] = [{"kind": "review_rank"}]
    with pytest.raises(OrderingRecordError, match="digest"):
        OrderingSpec.from_record(edited)
    newer = {**s.to_record(), "rule_vocabulary_version": 2}
    with pytest.raises(OrderingRecordError, match="vocabulary"):
        OrderingSpec.from_record(newer)
    with pytest.raises(OrderingRecordError):
        OrderingSpec.from_record({"name": "x"})
