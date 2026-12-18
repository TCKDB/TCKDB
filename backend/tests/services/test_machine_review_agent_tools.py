"""The get_record tool: offered refs only, exactly the pack's summary, bounded and free of depositor text."""

from __future__ import annotations

import json

import pytest

from app.services.llm_precheck.schemas import LLMPrecheckContext, LLMRecordRef, LLMRecordSummary
from app.services.machine_review.agent.tools import (
    OPTIMIZATION_CHECK,
    OPTIMIZATION_NONE_AVAILABLE,
    OPTIMIZATION_PREAMBLE,
    OPTIMIZATION_PREFETCH_LIMIT,
    REFERENCE_NONE_AVAILABLE,
    REFERENCE_PREAMBLE,
    REFERENCE_PREFETCH_LIMIT,
    TOOL_RESULT_MAX_BYTES,
    ToolOutcome,
    ToolRegistry,
)
from app.services.machine_review.providers.interface import MachineReviewContext
from app.services.machine_review.providers.prompt import compact as _compact

TITLE = "TITLE-SENTINEL"
SUMMARY = "SUMMARY-SENTINEL"


def _summary(ref: str = "111", n_values: int = 3) -> LLMRecordSummary:
    return LLMRecordSummary(
        record_type="calculation",
        record_ref=ref,
        subject={"species": "CH4"},
        values={f"value_{i}": float(i) for i in range(n_values)},
        levels_of_theory={"level": "b3lyp/def2"},
    )


def _registry(summaries=None, offered=(("calculation", "111"), ("calculation", "222"))):
    pack = {("calculation", "111"): _summary("111")}
    return ToolRegistry(offered=frozenset(offered), summaries=pack if summaries is None else summaries)


def call(registry, record_type="calculation", record_ref="111"):
    return registry.execute("get_record", json.dumps({"record_type": record_type, "record_ref": record_ref}))


def test_an_offered_ref_returns_the_compact_summary_dump():
    outcome = call(_registry())
    assert outcome.status_code == "ok"
    assert json.loads(outcome.content) == _compact(_summary("111").model_dump(mode="json"))


def test_a_ref_outside_the_offered_set_is_refused_and_not_echoed():
    registry = _registry(offered=(("calculation", "111"),))
    assert call(registry).status_code == "ok"
    refused = call(registry, record_ref="REF-SENTINEL-999")
    assert refused.status_code == "refused"
    assert "REF-SENTINEL-999" not in refused.content
    json.loads(refused.content)


def test_an_offered_ref_without_a_summary_is_not_available():
    assert call(_registry(), record_ref="222").status_code == "not_available"


def test_a_summary_held_for_a_ref_that_is_not_offered_is_still_refused():
    registry = ToolRegistry(offered=frozenset(), summaries={("calculation", "111"): _summary("111")})
    assert call(registry).status_code == "refused"


@pytest.mark.parametrize(
    "text",
    ["not json", json.dumps({"record_type": "calculation"}), json.dumps({"record_type": "a", "record_ref": "1", "x": 1})],
)
def test_bad_arguments_are_invalid_and_the_valid_twin_is_ok(text):
    registry = _registry()
    assert registry.execute("get_record", text).status_code == "invalid_arguments"
    assert call(registry).status_code == "ok"


def test_an_unknown_tool_is_reported():
    assert _registry().execute("rm_rf", "{}").status_code == "unknown_tool"


def test_an_oversized_summary_is_truncated_to_valid_json_under_the_cap():
    big = ToolRegistry(
        offered=frozenset({("calculation", "111")}),
        summaries={("calculation", "111"): _summary("111", n_values=400)},
    )
    outcome = call(big)
    assert outcome.status_code == "truncated"
    assert len(outcome.content.encode()) <= TOOL_RESULT_MAX_BYTES
    assert json.loads(outcome.content)["truncated"] is True
    small = json.loads(call(_registry()).content)
    assert "truncated" not in small


def test_no_depositor_text_or_foreign_key_reaches_a_tool_result():
    context = MachineReviewContext.from_llm_precheck_context(
        LLMPrecheckContext(
            submission_id=5,
            title=TITLE,
            summary=SUMMARY,
            record_refs=(LLMRecordRef(record_type="calculation", record_id=111),),
            record_summaries=(_summary("111"),),
        )
    )
    from app.services.machine_review.offer import offered_refs_from_context

    registry = ToolRegistry(
        offered=offered_refs_from_context(context),
        summaries={("calculation", "111"): context.precheck_context.record_summaries[0]},
    )
    out = call(registry).content
    assert TITLE not in out and SUMMARY not in out and "submission_id" not in out
    allowed = set(LLMRecordSummary.model_fields) | {"truncated"}
    assert set(json.loads(out)) <= allowed


def test_the_schema_lists_get_record_only():
    schemas = _registry().schemas()
    assert [s["function"]["name"] for s in schemas] == ["get_record"]


def _kinetics_summary(qualifier_width: int) -> LLMRecordSummary:
    return LLMRecordSummary(
        record_type="kinetics",
        record_ref="9",
        values={
            "a": 1.0e13,
            "a_units": "cm3_mol_s",
            "n": 0.5,
            "t0_k": 298.0,
            "ea_kj_mol": 12.0,
            "a_uncertainty": 2.0,
            "a_uncertainty_kind": "m" * qualifier_width,
        },
    )


def test_truncation_never_leaves_a_number_without_its_unit_or_qualifier():
    pairs = (("a", "a_units"), ("a_uncertainty", "a_uncertainty_kind"))
    cut_seen = False
    for width in range(TOOL_RESULT_MAX_BYTES - 200, TOOL_RESULT_MAX_BYTES + 60):
        registry = ToolRegistry(
            offered=frozenset({("kinetics", "9")}), summaries={("kinetics", "9"): _kinetics_summary(width)}
        )
        outcome = registry.execute("get_record", json.dumps({"record_type": "kinetics", "record_ref": "9"}))
        assert len(outcome.content.encode()) <= TOOL_RESULT_MAX_BYTES
        values = json.loads(outcome.content).get("values", {})
        for number, unit in pairs:
            assert (number in values) == (unit in values)
        cut_seen = cut_seen or outcome.status_code == "truncated"
    assert cut_seen


# --- search_guidance ---------------------------------------------------------------------------------

from app.services.machine_review.agent.guidance import GuidanceEntry, GuidanceIndex


def _guidance(n: int = 8, text_chars: int = 40, field_chars: int = 0) -> GuidanceIndex:
    return GuidanceIndex(
        [
            GuidanceEntry(
                source_key=f"warning:code_{i}",
                kind="deposit_warning",
                title=f"code {i}",
                text="spin " + "x" * text_chars,
                fields={"note": "y" * field_chars} if field_chars else {},
                codes=(f"code_{i}",),
            )
            for i in range(n)
        ]
    )


def _search(registry, **args):
    return registry.execute("search_guidance", json.dumps({"query": "spin", **args}))


def _guided(**kw):
    return ToolRegistry(offered=frozenset(), summaries={}, **kw)


def test_search_guidance_is_listed_only_when_an_index_is_given():
    assert [s["function"]["name"] for s in _registry().schemas()] == ["get_record"]
    names = [s["function"]["name"] for s in _guided(guidance=_guidance()).schemas()]
    assert names == ["get_record", "search_guidance"]


def test_a_search_returns_at_most_five_results_and_records_what_it_delivered():
    registry = _guided(guidance=_guidance())
    assert registry.returned_sources == frozenset()
    outcome = _search(registry)
    body = json.loads(outcome.content)
    assert outcome.status_code == "ok"
    assert len(body["results"]) == 5 and len(outcome.content.encode()) <= TOOL_RESULT_MAX_BYTES
    assert registry.returned_sources == {r["source_key"] for r in body["results"]}


def test_an_oversized_result_is_truncated_and_dropped_keys_are_not_returned():
    registry = _guided(guidance=_guidance(text_chars=3000, field_chars=1500))
    outcome = _search(registry)
    body = json.loads(outcome.content)
    assert outcome.status_code == "truncated"
    assert len(outcome.content.encode()) <= TOOL_RESULT_MAX_BYTES
    delivered = {r["source_key"] for r in body["results"]}
    assert 0 < len(delivered) < 5 and registry.returned_sources == delivered


@pytest.mark.parametrize(
    "args",
    [{"query": ""}, {"query": "x" * 201}, {"query": "spin", "extra": 1}, {"query": "spin", "kind": "lessons"}],
)
def test_bad_search_arguments_are_invalid_and_add_no_source(args):
    registry = _guided(guidance=_guidance())
    assert registry.execute("search_guidance", json.dumps(args)).status_code == "invalid_arguments"
    assert registry.returned_sources == frozenset()
    assert _search(registry).status_code == "ok"


def test_a_search_with_no_match_is_ok_and_empty():
    registry = _guided(guidance=_guidance())
    outcome = _search(registry, query="qqqq")
    assert outcome.status_code == "ok" and json.loads(outcome.content) == {"results": []}
    assert registry.returned_sources == frozenset()


def test_search_guidance_without_an_index_is_unknown_and_known_name_follows_the_registry():
    plain, guided = _registry(), _guided(guidance=_guidance())
    assert plain.execute("search_guidance", json.dumps({"query": "spin"})).status_code == "unknown_tool"
    assert plain.known_name("search_guidance") is None and plain.known_name("get_record") == "get_record"
    assert guided.known_name("search_guidance") == "search_guidance" and guided.known_name("rm") is None


def test_the_prefetch_message_holds_the_seeded_entries_and_counts_them_as_returned():
    registry = _guided(guidance=_guidance(), guidance_seed=("code_2", "code_1"))
    message = registry.prefetch_guidance_message()
    assert message["role"] == "user"
    assert [m for m in ("warning:code_2", "warning:code_1") if m in message["content"]] == [
        "warning:code_2",
        "warning:code_1",
    ]
    assert message["content"].index("warning:code_2") < message["content"].index("warning:code_1")
    assert registry.returned_sources == {"warning:code_2", "warning:code_1"}


def test_without_a_seed_or_an_index_there_is_no_prefetch_message():
    assert _guided(guidance=_guidance()).prefetch_guidance_message() is None
    assert _guided(guidance_seed=("code_1",)).prefetch_guidance_message() is None
    registry = _guided(guidance=_guidance())
    registry.prefetch_guidance_message()
    assert registry.returned_sources == frozenset()


# --- lessons -------------------------------------------------------------------------------------------


def _lessons(n: int = 4, category: str | None = None, prefix: str = "spin") -> GuidanceIndex:
    return GuidanceIndex(
        [
            GuidanceEntry(
                source_key=f"lesson:{i}",
                kind="lesson",
                title="Lesson written by a curator",
                text=f"{prefix} note {i}",
                fields={"author": "curator", **({"category": category} if category else {})},
            )
            for i in range(1, n + 1)
        ]
    )


def test_lesson_hits_come_first_at_most_three_and_corpus_entries_fill_to_five():
    registry = _guided(guidance=_guidance(), lessons=_lessons(4))
    body = json.loads(_search(registry).content)
    kinds = [r["kind"] for r in body["results"]]
    assert kinds == ["lesson"] * 3 + ["deposit_warning"] * 2
    assert all(r["fields"]["author"] == "curator" for r in body["results"] if r["kind"] == "lesson")
    assert registry.returned_sources == {r["source_key"] for r in body["results"]}
    assert {"lesson:1", "lesson:2", "lesson:3"} <= registry.returned_sources


def test_kind_lesson_returns_only_lessons_and_another_kind_returns_none():
    registry = _guided(guidance=_guidance(), lessons=_lessons(2))
    only = json.loads(_search(registry, kind="lesson").content)
    assert [r["kind"] for r in only["results"]] == ["lesson", "lesson"]
    other = json.loads(_search(registry, kind="deposit_warning").content)
    assert other["results"] and all(r["kind"] == "deposit_warning" for r in other["results"])
    assert "lesson" not in json.dumps(json.loads(_search(registry, kind="check").content))


def test_a_registry_without_lessons_answers_a_lesson_search_with_nothing():
    registry = _guided(guidance=_guidance())
    outcome = _search(registry, kind="lesson")
    assert outcome.status_code == "ok" and json.loads(outcome.content) == {"results": []}
    assert registry.returned_sources == frozenset()
    assert json.loads(_search(registry).content)["results"]


def test_a_category_filter_drops_a_lesson_of_another_category_and_keeps_the_matching_one():
    registry = _guided(lessons=GuidanceIndex([*_lessons(1, "thermo").entries, *_lessons(2, "kinetics").entries[1:]]))
    wrong = json.loads(_search(registry, kind="lesson", category="geometry").content)
    assert wrong["results"] == []
    right = json.loads(_search(registry, kind="lesson", category="kinetics").content)
    assert [r["source_key"] for r in right["results"]] == ["lesson:2"]
    assert registry.returned_sources == {"lesson:2"}


def test_the_search_tool_is_offered_for_lessons_alone_and_lists_the_lesson_kind():
    registry = _guided(lessons=_lessons(1))
    (tool,) = [s for s in registry.schemas() if s["function"]["name"] == "search_guidance"]
    properties = tool["function"]["parameters"]["properties"]
    assert "lesson" in properties["kind"]["enum"] and "category" in properties
    assert "written by curators" in tool["function"]["description"]
    assert registry.known_name("search_guidance") == "search_guidance"


def test_an_unknown_category_is_invalid_arguments_and_the_vocabulary_matches_the_review_categories():
    from app.services.machine_review.agent.tools import FINDING_CATEGORIES
    from app.services.machine_review.schemas import MachineReviewCategory

    assert set(FINDING_CATEGORIES) == {c.value for c in MachineReviewCategory}
    registry = _guided(lessons=_lessons(1, "thermo"))
    for bad in ("thermochemistry", "Thermo"):
        assert _search(registry, category=bad).status_code == "invalid_arguments"
    (tool,) = [s for s in registry.schemas() if s["function"]["name"] == "search_guidance"]
    assert tool["function"]["parameters"]["properties"]["category"]["enum"] == list(FINDING_CATEGORIES)


# --- reference_enthalpy ------------------------------------------------------------------------------


def _reference_payload(n_records: int = 3) -> dict:
    return {
        "source": "SOURCE-SENTINEL",
        "reference": {"dfh_298k_kj_mol": 1.0, "uncertainty_kj_mol": 0.5, "temperature_k": 298.15},
        "records": [
            {"public_ref": f"thermo_{i:030d}", "comparable": True, "difference_kj_mol": float(i)} for i in range(n_records)
        ],
    }


_MORE_THAN_THE_CAP = tuple(("thermo", str(i)) for i in range(1, REFERENCE_PREFETCH_LIMIT + 2))


def _referenced(provider, offered=(("thermo", "5"),), targets=None):
    """A registry that offers the tool: more targets than the prefetch cap leaves some for the model to look up."""
    if targets is None:
        targets = _MORE_THAN_THE_CAP
    return ToolRegistry(
        offered=frozenset({*offered, *targets}),
        summaries={},
        reference_enthalpy=provider,
        reference_enthalpy_targets=tuple(targets),
    )


def _reference_call(registry, record_type="thermo", record_ref="5", name="reference_enthalpy"):
    return registry.execute(name, json.dumps({"record_type": record_type, "record_ref": record_ref}))


def test_reference_enthalpy_is_listed_after_the_other_tools_and_only_with_a_provider():
    provider = lambda record_type, record_ref: ("ok", _reference_payload())  # noqa: E731
    assert [s["function"]["name"] for s in _referenced(provider).schemas()] == ["get_record", "reference_enthalpy"]
    names = [s["function"]["name"] for s in _referenced(provider).schemas()]
    guided = ToolRegistry(
        offered=frozenset(_MORE_THAN_THE_CAP),
        summaries={},
        guidance=_guidance(),
        reference_enthalpy=provider,
        reference_enthalpy_targets=_MORE_THAN_THE_CAP,
    ).schemas()
    assert [s["function"]["name"] for s in guided] == ["get_record", "search_guidance", "reference_enthalpy"]
    assert names == ["get_record", "reference_enthalpy"]
    assert _registry().known_name("reference_enthalpy") is None
    assert _referenced(provider).known_name("reference_enthalpy") == "reference_enthalpy"
    assert _registry().execute("reference_enthalpy", "{}").status_code == "unknown_tool"


def test_the_reference_enthalpy_description_is_ascii_and_warns_that_other_refs_cannot_be_cited():
    registry = _referenced(lambda record_type, record_ref: ("ok", {}))
    function = registry.schemas()[-1]["function"]
    assert function["description"].isascii()
    assert "public_ref" in function["description"] and "cannot be cited" in function["description"]
    assert function["parameters"]["additionalProperties"] is False


def test_reference_enthalpy_returns_the_providers_payload_as_ok_when_it_fits():
    seen = []

    def provider(record_type, record_ref):
        seen.append((record_type, record_ref))
        return "ok", _reference_payload()

    outcome = _reference_call(_referenced(provider))
    assert (outcome.status_code, seen) == ("ok", [("thermo", "5")])
    assert json.loads(outcome.content) == _reference_payload()


def test_reference_enthalpy_refuses_an_unoffered_pair_without_calling_the_provider_or_echoing_it():
    def provider(record_type, record_ref):
        raise AssertionError("must not be called")

    outcome = _reference_call(_referenced(provider), record_ref="REF-SENTINEL-1")
    assert outcome.status_code == "refused"
    assert "REF-SENTINEL-1" not in outcome.content


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        json.dumps({"record_type": "thermo"}),
        json.dumps({"record_type": "calculation", "record_ref": "5"}),
        json.dumps({"record_type": "thermo", "record_ref": "5", "x": 1}),
    ],
)
def test_reference_enthalpy_bad_arguments_are_invalid(text):
    registry = _referenced(lambda record_type, record_ref: ("ok", _reference_payload()))
    assert registry.execute("reference_enthalpy", text).status_code == "invalid_arguments"
    assert _reference_call(registry).status_code == "ok"


def test_a_failing_provider_is_not_available_and_leaks_nothing():
    def provider(record_type, record_ref):
        raise RuntimeError("DB-SECRET-SENTINEL")

    outcome = _reference_call(_referenced(provider))
    assert outcome.status_code == "not_available"
    assert "DB-SECRET-SENTINEL" not in outcome.content
    assert json.loads(outcome.content) == {"error": "not_available"}


def test_a_not_available_payload_keeps_its_reason():
    payload = {"error": "not_available", "reason": "no_reference_row"}
    outcome = _reference_call(_referenced(lambda record_type, record_ref: ("not_available", payload)))
    assert (outcome.status_code, json.loads(outcome.content)) == ("not_available", payload)


def test_an_oversized_reference_result_drops_records_from_the_tail_and_counts_them():
    outcome = _reference_call(_referenced(lambda record_type, record_ref: ("ok", _reference_payload(200))))
    assert outcome.status_code == "truncated"
    assert len(outcome.content.encode()) <= TOOL_RESULT_MAX_BYTES
    cut = json.loads(outcome.content)
    assert cut["truncated"] is True
    assert cut["records"][0]["public_ref"] == f"thermo_{0:030d}"
    assert cut["records_omitted"] == 200 - len(cut["records"]) > 0
    assert cut["source"] == "SOURCE-SENTINEL" and cut["reference"]["dfh_298k_kj_mol"] == 1.0


def test_a_reference_result_that_cannot_keep_even_one_record_keeps_the_reference():
    payload = _reference_payload(1)
    payload["records"][0]["note"] = "x" * (TOOL_RESULT_MAX_BYTES + 10)
    outcome = _reference_call(_referenced(lambda record_type, record_ref: ("ok", payload)))
    assert outcome.status_code == "truncated"
    assert len(outcome.content.encode()) <= TOOL_RESULT_MAX_BYTES
    cut = json.loads(outcome.content)
    assert cut["truncated"] is True and "records" not in cut
    assert cut["reference"]["dfh_298k_kj_mol"] == 1.0


def test_a_payload_marked_truncated_by_the_provider_is_reported_truncated():
    payload = {**_reference_payload(), "truncated": True, "records_omitted": 4}
    outcome = _reference_call(_referenced(lambda record_type, record_ref: ("ok", payload)))
    assert outcome.status_code == "truncated"
    assert json.loads(outcome.content)["records_omitted"] == 4


# --- the instructions the agent loop adds to its system message --------------------------------------

_TOOL_NAMES = ("get_record", "search_guidance", "reference_enthalpy")


def _instructed_registry(*, guidance: bool, reference: bool) -> ToolRegistry:
    from app.services.machine_review.agent.guidance import GuidanceEntry, GuidanceIndex

    index = GuidanceIndex([GuidanceEntry(source_key="k", kind="check", title="t", text="x")]) if guidance else None
    provider = (lambda record_type, record_ref: ("ok", {})) if reference else None
    return ToolRegistry(
        frozenset(_MORE_THAN_THE_CAP),
        {},
        guidance=index,
        reference_enthalpy=provider,
        reference_enthalpy_targets=_MORE_THAN_THE_CAP if reference else (),
    )


@pytest.mark.parametrize("guidance", [False, True])
@pytest.mark.parametrize("reference", [False, True])
def test_the_instructions_name_exactly_the_offered_tools_in_order(guidance, reference):
    registry = _instructed_registry(guidance=guidance, reference=reference)
    text = registry.instructions()
    offered = [schema["function"]["name"] for schema in registry.schemas()]
    positions = {name: text.find(name) for name in _TOOL_NAMES if name in text}
    assert sorted(positions, key=positions.get) == offered
    assert text.isascii()
    assert all((name in text) == (registry.known_name(name) is not None) for name in _TOOL_NAMES)


def test_the_reference_enthalpy_line_says_when_to_call_it_and_what_to_cite():
    text = _instructed_registry(guidance=False, reference=True).instructions()
    line = next(part for part in text.splitlines() if "reference_enthalpy" in part)
    for word in ("thermo", "once", "source", "kJ/mol", "in u", "not comparable", "not_available"):
        assert word in line
    assert "already" in line and "reference comparisons" in line


def test_the_tool_is_offered_only_for_targets_beyond_the_prefetch_cap():
    provider = lambda record_type, record_ref: ("ok", {})  # noqa: E731
    within = _MORE_THAN_THE_CAP[:REFERENCE_PREFETCH_LIMIT]
    for targets, offered in ((within, False), (_MORE_THAN_THE_CAP, True), ((), False)):
        registry = _referenced(provider, targets=targets)
        names = [s["function"]["name"] for s in registry.schemas()]
        assert ("reference_enthalpy" in names) is offered
        assert ("reference_enthalpy" in registry.instructions()) is offered
        assert (registry.known_name("reference_enthalpy") is not None) is offered
    assert len(registry.reference_prefetch_arguments()) == 0
    assert len(_referenced(provider).reference_prefetch_arguments()) == REFERENCE_PREFETCH_LIMIT


def test_the_prefetch_arguments_are_the_first_targets_as_json_and_need_a_provider():
    provider = lambda record_type, record_ref: ("ok", {})  # noqa: E731
    registry = _referenced(provider, targets=(("species_entry", "9"), ("thermo", "1"), ("thermo", "1")))
    assert [json.loads(a) for a in registry.reference_prefetch_arguments()] == [
        {"record_type": "species_entry", "record_ref": "9"},
        {"record_type": "thermo", "record_ref": "1"},
    ]
    bare = ToolRegistry(offered=frozenset({("thermo", "1")}), summaries={}, reference_enthalpy_targets=(("thermo", "1"),))
    assert bare.reference_prefetch_arguments() == ()


def test_a_target_that_is_not_an_offered_thermo_or_species_entry_is_dropped():
    registry = ToolRegistry(
        offered=frozenset({("thermo", "1"), ("calculation", "2")}),
        summaries={},
        reference_enthalpy=lambda record_type, record_ref: ("ok", {}),
        reference_enthalpy_targets=(("calculation", "2"), ("thermo", "3"), ("thermo", "1")),
    )
    assert [json.loads(a)["record_ref"] for a in registry.reference_prefetch_arguments()] == ["1"]


# --- the message TCKDB builds from its own reference lookups -----------------------------------------------


def _outcomes(*statuses):
    return [
        ToolOutcome(status, json.dumps({"n": i, "source": "SOURCE-SENTINEL"} if status in ("ok", "truncated") else {"error": status}))
        for i, status in enumerate(statuses)
    ]


def test_the_reference_message_keeps_the_answers_and_drops_the_failures():
    registry = _referenced(lambda record_type, record_ref: ("ok", {}))
    message = registry.reference_message(_outcomes("ok", "not_available", "truncated", "refused"))
    assert message["role"] == "user"
    lines = message["content"].splitlines()
    assert lines[0] == REFERENCE_PREAMBLE
    assert [json.loads(line)["n"] for line in lines[1:]] == [0, 2]
    assert "not_available" not in message["content"] and "refused" not in message["content"]


def test_the_reference_message_when_nothing_answered_is_the_fixed_sentence_alone():
    registry = _referenced(lambda record_type, record_ref: ("ok", {}))
    assert registry.reference_message(_outcomes("not_available", "invalid_arguments")) == {
        "role": "user",
        "content": REFERENCE_NONE_AVAILABLE,
    }
    assert registry.reference_message([]) is None


def test_the_reference_words_are_ascii_and_name_no_tool():
    for text in (REFERENCE_PREAMBLE, REFERENCE_NONE_AVAILABLE):
        assert text.isascii() and "reference_enthalpy" not in text and "tool" not in text
    for word in ("source label", "difference_kj_mol", "kJ/mol", "in u"):
        assert word in REFERENCE_PREAMBLE


def test_the_get_record_line_is_for_records_missing_from_the_pack():
    text = _instructed_registry(guidance=False, reference=False).instructions()
    line = next(part for part in text.splitlines() if "get_record" in part)
    assert "missing" in line and "records" in line


def test_the_search_guidance_line_ties_retrieval_sources_to_what_a_search_returned():
    text = _instructed_registry(guidance=True, reference=False).instructions()
    line = next(part for part in text.splitlines() if "search_guidance" in part)
    assert "retrieval_sources" in line and "source_key" in line


def test_reference_texts_hold_when_the_tool_is_also_offered() -> None:
    """Past the prefetch limit the tool is offered for the other entries, so neither text may forbid every reference."""
    from app.services.machine_review.agent.tools import (
        REFERENCE_NONE_AVAILABLE,
        REFERENCE_PREAMBLE,
        REFERENCE_PREFETCH_LIMIT,
    )

    for text in (REFERENCE_PREAMBLE, REFERENCE_NONE_AVAILABLE):
        assert text.endswith("Say nothing about a reference for a record that no reference comparison covers.")
        assert text.isascii()
    assert f"up to {REFERENCE_PREFETCH_LIMIT} species entries" in REFERENCE_NONE_AVAILABLE


# --- optimization_check ------------------------------------------------------------------------------


def _optimization_payload(ref: str = "5", **over) -> dict:
    return {
        "record_type": "calculation",
        "record_ref": ref,
        "public_ref": f"calc_{ref:0>20}",
        "verdict": "ok",
        "unknown_because": [],
        "n_steps": 12,
        "converged": True,
        "rmsd_angstrom": 0.21,
        "rmsd_source": "computed",
        "input_is_output": False,
        "large_change_threshold_angstrom": 1.0,
        "threshold_source": "default",
        "input_geometry_source": "deposited",
        "input_from": {"public_ref": "calc_x", "type": "opt", "level": "wb97xd/def2tzvp", "same_level": True, "link": "optimized_from"},
        **over,
    }


_MORE_OPTS = tuple(("calculation", str(i)) for i in range(1, OPTIMIZATION_PREFETCH_LIMIT + 2))


def _optimized(provider, targets=None, offered=()):
    targets = _MORE_OPTS if targets is None else targets
    return ToolRegistry(
        offered=frozenset({*offered, *targets}),
        summaries={},
        optimization_check=provider,
        optimization_check_targets=tuple(targets),
    )


def _opt_call(registry, record_type="calculation", record_ref="5"):
    return registry.execute(OPTIMIZATION_CHECK, json.dumps({"record_type": record_type, "record_ref": record_ref}))


def test_the_optimisation_check_is_offered_only_for_targets_beyond_the_prefetch_limit_and_with_a_provider():
    provider = lambda record_type, record_ref: ("ok", _optimization_payload())  # noqa: E731
    within = _MORE_OPTS[:OPTIMIZATION_PREFETCH_LIMIT]
    for targets, offered in ((within, False), (_MORE_OPTS, True), ((), False)):
        registry = _optimized(provider, targets=targets)
        names = [s["function"]["name"] for s in registry.schemas()]
        assert (OPTIMIZATION_CHECK in names) is offered
        assert (OPTIMIZATION_CHECK in registry.instructions()) is offered
        assert (registry.known_name(OPTIMIZATION_CHECK) is not None) is offered
    bare = ToolRegistry(offered=frozenset(_MORE_OPTS), summaries={}, optimization_check_targets=_MORE_OPTS)
    assert OPTIMIZATION_CHECK not in [s["function"]["name"] for s in bare.schemas()]
    assert bare.optimization_prefetch_arguments() == ()


def test_the_optimisation_check_is_listed_last_and_its_instruction_line_says_what_to_cite():
    from app.services.machine_review.agent.guidance import GuidanceEntry, GuidanceIndex

    registry = ToolRegistry(
        frozenset(_MORE_OPTS) | frozenset(_MORE_THAN_THE_CAP),
        {},
        guidance=GuidanceIndex([GuidanceEntry(source_key="k", kind="check", title="t", text="x")]),
        reference_enthalpy=lambda record_type, record_ref: ("ok", {}),
        reference_enthalpy_targets=_MORE_THAN_THE_CAP,
        optimization_check=lambda record_type, record_ref: ("ok", {}),
        optimization_check_targets=_MORE_OPTS,
    )
    assert [s["function"]["name"] for s in registry.schemas()] == [
        "get_record",
        "search_guidance",
        "reference_enthalpy",
        OPTIMIZATION_CHECK,
    ]
    text = registry.instructions()
    line = next(part for part in text.splitlines() if OPTIMIZATION_CHECK in part)
    for word in ("verdict", "n_steps", "converged", "rmsd_angstrom", "unknown_because", "not_available", "already"):
        assert word in line
    assert text.isascii() and json.dumps(registry.schemas()).isascii()


def test_the_prefetch_arguments_are_the_first_calculations_as_json_up_to_the_limit():
    provider = lambda record_type, record_ref: ("ok", {})  # noqa: E731
    registry = _optimized(provider, targets=(("calculation", "9"), ("calculation", "1"), ("calculation", "9")))
    assert [json.loads(a) for a in registry.optimization_prefetch_arguments()] == [
        {"record_type": "calculation", "record_ref": "9"},
        {"record_type": "calculation", "record_ref": "1"},
    ]
    assert len(_optimized(provider).optimization_prefetch_arguments()) == OPTIMIZATION_PREFETCH_LIMIT
    mixed = _optimized(provider, targets=(("thermo", "1"), ("calculation", "3")), offered=(("thermo", "1"),))
    assert [json.loads(a)["record_ref"] for a in mixed.optimization_prefetch_arguments()] == ["3"]


def test_the_optimisation_check_returns_the_providers_payload_as_ok_when_it_fits():
    calls = []

    def provider(record_type, record_ref):
        calls.append((record_type, record_ref))
        return "ok", _optimization_payload()

    outcome = _opt_call(_optimized(provider, offered=(("calculation", "5"),)))
    assert outcome.status_code == "ok" and calls == [("calculation", "5")]
    assert json.loads(outcome.content) == _optimization_payload()
    assert len(outcome.content.encode()) < 1000


def test_the_optimisation_check_refuses_an_unoffered_pair_and_a_wrong_type_without_calling_the_provider():
    calls = []

    def provider(record_type, record_ref):
        calls.append(record_ref)
        return "ok", _optimization_payload()

    registry = _optimized(provider)
    refused = _opt_call(registry, record_ref="REF-SENTINEL-1")
    assert refused.status_code == "refused" and "REF-SENTINEL-1" not in refused.content
    assert _opt_call(registry, record_type="thermo", record_ref="1").status_code == "invalid_arguments"
    assert calls == []
    assert registry.execute(OPTIMIZATION_CHECK, "{}").status_code == "invalid_arguments"


def test_a_failing_optimisation_provider_is_not_available_and_leaks_nothing():
    def provider(record_type, record_ref):
        raise RuntimeError("TRACEBACK-SENTINEL")

    outcome = _opt_call(_optimized(provider, offered=(("calculation", "5"),)))
    assert outcome.status_code == "not_available" and "TRACEBACK" not in outcome.content


def test_an_unavailable_optimisation_keeps_its_reason():
    payload = {"error": "not_available", "reason": "not_an_optimization"}
    outcome = _opt_call(_optimized(lambda record_type, record_ref: ("not_available", payload)))
    assert outcome.status_code == "not_available" and json.loads(outcome.content) == payload


def test_an_oversized_optimisation_result_drops_the_producing_calculation_and_keeps_the_verdict():
    big = _optimization_payload(input_from={"public_ref": "x" * 5000})
    outcome = _opt_call(_optimized(lambda record_type, record_ref: ("ok", big)))
    assert outcome.status_code == "truncated"
    cut = json.loads(outcome.content)
    assert cut["truncated"] is True and "input_from" not in cut
    assert cut["verdict"] == "ok" and cut["n_steps"] == 12 and len(outcome.content.encode()) <= TOOL_RESULT_MAX_BYTES


def test_the_optimisation_message_keeps_the_answers_or_gives_the_fixed_sentence():
    registry = _optimized(lambda record_type, record_ref: ("ok", {}))
    assert registry.optimization_message([]) is None
    ok = ToolOutcome("ok", '{"verdict":"ok"}')
    cut = ToolOutcome("truncated", '{"verdict":"unknown"}')
    bad = ToolOutcome("not_available", '{"error":"not_available","reason":"REASON-SENTINEL"}')
    message = registry.optimization_message([ok, bad, cut])
    assert message["role"] == "user"
    assert message["content"].splitlines() == [OPTIMIZATION_PREAMBLE, '{"verdict":"ok"}', '{"verdict":"unknown"}']
    none = registry.optimization_message([bad, ToolOutcome("refused", "{}")])
    assert none == {"role": "user", "content": OPTIMIZATION_NONE_AVAILABLE}
    assert "REASON-SENTINEL" not in none["content"]
    assert OPTIMIZATION_PREAMBLE.isascii() and OPTIMIZATION_NONE_AVAILABLE.isascii()
