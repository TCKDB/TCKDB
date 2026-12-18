"""The agent loop against a scripted chat client: ordering, budgets, fallback and cancellation. No network, no DB."""

from __future__ import annotations

import json

import pytest

from app.services.llm_precheck.schemas import LLMRecordSummary
from app.services.machine_review.agent.loop import (
    FINAL_TURN_INSTRUCTION,
    LoopResult,
    ReviewBudgetExhausted,
    RunBudget,
    run_review_loop,
)
from app.services.machine_review.agent.tools import (
    OPTIMIZATION_NONE_AVAILABLE,
    OPTIMIZATION_PREAMBLE,
    OPTIMIZATION_PREFETCH_LIMIT,
    REFERENCE_NONE_AVAILABLE,
    REFERENCE_PREAMBLE,
    REFERENCE_PREFETCH_LIMIT,
    ToolRegistry,
)
from app.services.machine_review.providers.interface import MachineReviewProviderTimeoutError
from app.services.machine_review.providers.openai_transport import ChatTurn, ToolCall, ToolsUnsupportedError
from app.services.machine_review.run import MachineReviewCancelled

RESPONSE_FORMAT = {"type": "json_object"}
FINAL = '{"final": true}'


def tool_turn(*refs: str, reasoning="REASONING-SENTINEL", usage=(10, 5)) -> ChatTurn:
    calls = tuple(
        ToolCall(id=f"c{i}-{ref}", name="get_record", arguments=json.dumps({"record_type": "calculation", "record_ref": ref}))
        for i, ref in enumerate(refs)
    )
    return ChatTurn("", reasoning, "tool_calls", {"prompt_tokens": usage[0], "completion_tokens": usage[1]}, calls)


def answer_turn(text=FINAL, usage=(10, 5)) -> ChatTurn:
    return ChatTurn(text, "REASONING-SENTINEL", "stop", {"prompt_tokens": usage[0], "completion_tokens": usage[1]})


class FakeClient:
    def __init__(self, script, *, clock=None, tick=0.0):
        self.script = list(script)
        self.requests: list[dict] = []
        self.clock = clock
        self.tick = tick

    def chat(self, **kwargs):
        self.requests.append({**kwargs, "messages": json.loads(json.dumps(kwargs["messages"]))})
        if self.clock is not None:
            self.clock[0] += self.tick
        step = self.script[min(len(self.requests) - 1, len(self.script) - 1)]
        if isinstance(step, Exception):
            raise step
        return step


class Clock:
    def __init__(self):
        self.now = [0.0]

    def __call__(self):
        return self.now[0]


def registry():
    summary = LLMRecordSummary(record_type="calculation", record_ref="111", values={"x": 1})
    return ToolRegistry(
        offered=frozenset({("calculation", "111"), ("calculation", "222")}), summaries={("calculation", "111"): summary}
    )


def budget(**kw):
    base = {
        "max_steps": 6,
        "max_tool_calls": 10,
        "wall_seconds": 900,
        "call_timeout_seconds": 180,
        "max_output_tokens": 1200,
        "thinking_budget_tokens": 512,
        **kw,
    }
    return RunBudget(**base)


class Events:
    def __init__(self):
        self.items = []

    def __call__(self, kind, *, tool_name=None, outcome, started_at, duration_ms, detail):
        self.items.append((kind, tool_name, outcome, detail))

    @property
    def kinds(self):
        return [(k, c) for k, _, c, _ in self.items]


def run(client, *, events=None, cancelled=lambda: False, clock=None, **budget_kw):
    events = events if events is not None else Events()
    kwargs = {"clock": clock} if clock else {}
    result = run_review_loop(
        client,
        model="m",
        messages=[{"role": "system", "content": "S"}, {"role": "user", "content": "U"}],
        registry=registry(),
        budget=budget(**budget_kw),
        response_format=RESPONSE_FORMAT,
        emit=events,
        cancelled=cancelled,
        **kwargs,
    )
    return result, events


def test_tool_turn_answer_turn_final_turn_in_order():
    client = FakeClient([tool_turn("111"), answer_turn("thinking aloud"), answer_turn(FINAL)])
    result, events = run(client)
    assert isinstance(result, LoopResult) and result.text == FINAL
    assert events.kinds == [
        ("model_turn", "ok"), ("tool_call", "ok"), ("tool_result", "ok"), ("model_turn", "ok"), ("model_turn", "final")
    ]
    assert [r.get("tools") is not None for r in client.requests] == [True, True, False]
    assert [r.get("response_format") is not None for r in client.requests] == [False, False, True]
    assert FINAL_TURN_INSTRUCTION in json.dumps(client.requests[-1]["messages"])
    assert FINAL_TURN_INSTRUCTION not in json.dumps(client.requests[0]["messages"])
    assert "REASONING-SENTINEL" not in json.dumps([r["messages"] for r in client.requests])
    assert client.requests[0]["extra_body"] == {"thinking_budget_tokens": 512}
    assert client.requests[0]["max_output_tokens"] == 1200 + 2 * 512
    assert (result.steps, result.tokens_in, result.tokens_out) == (3, 30, 15)


def test_the_tool_call_cap_drops_surplus_calls_and_leaves_one_final_call():
    client = FakeClient([tool_turn("111", "222"), tool_turn("111", "222"), answer_turn()])
    result, events = run(client, max_tool_calls=3)
    assert [k for k, _ in events.kinds].count("tool_call") == 3
    assert len(client.requests) == 3
    assert "tools" not in client.requests[-1] and client.requests[-1]["response_format"] == RESPONSE_FORMAT
    for request in client.requests:
        messages = request["messages"]
        wanted = {c["id"] for m in messages if m["role"] == "assistant" for c in m.get("tool_calls", [])}
        answered = {m["tool_call_id"] for m in messages if m["role"] == "tool"}
        assert wanted == answered


def test_max_steps_bounds_the_chat_calls_and_the_last_is_structured():
    client = FakeClient([tool_turn("111")] * 10 + [answer_turn()])
    run(client, max_steps=3)
    assert len(client.requests) == 3
    assert client.requests[-1]["response_format"] == RESPONSE_FORMAT and "tools" not in client.requests[-1]


def test_an_exhausted_wall_clock_raises_and_the_generous_twin_returns():
    clock = Clock()
    client = FakeClient([tool_turn("111"), answer_turn(), answer_turn()], clock=clock.now, tick=60)
    with pytest.raises(ReviewBudgetExhausted):
        run(client, clock=clock, wall_seconds=100)
    assert len(client.requests) == 2
    assert client.requests[1]["timeout_seconds"] == 40
    clock2 = Clock()
    twin = FakeClient([tool_turn("111"), answer_turn(), answer_turn()], clock=clock2.now, tick=60)
    result, _ = run(twin, clock=clock2, wall_seconds=10_000)
    assert result.text == FINAL and twin.requests[1]["timeout_seconds"] == 180


def test_a_timeout_on_a_clipped_call_is_budget_exhausted_and_otherwise_propagates():
    clock = Clock()
    client = FakeClient([MachineReviewProviderTimeoutError("t")], clock=clock.now)
    with pytest.raises(ReviewBudgetExhausted):
        run(client, clock=clock, wall_seconds=50, call_timeout_seconds=180)
    with pytest.raises(MachineReviewProviderTimeoutError):
        run(FakeClient([MachineReviewProviderTimeoutError("t")]), clock=Clock(), wall_seconds=5000)


def test_tools_unsupported_on_the_first_call_falls_back_to_one_structured_call():
    client = FakeClient([ToolsUnsupportedError("no tools"), answer_turn()])
    result, events = run(client)
    assert result.text == FINAL and len(client.requests) == 2
    assert "tools" not in client.requests[1] and client.requests[1]["response_format"] == RESPONSE_FORMAT
    assert FINAL_TURN_INSTRUCTION not in json.dumps(client.requests[1]["messages"])
    assert ("model_turn", "tools_unsupported") in events.kinds
    assert not any(k == "tool_call" for k, _ in events.kinds)


def test_tools_unsupported_on_a_later_call_propagates():
    client = FakeClient([tool_turn("111"), ToolsUnsupportedError("no tools")])
    with pytest.raises(ToolsUnsupportedError):
        run(client)


def test_cancel_after_the_first_tool_stops_before_another_model_call():
    state = {"tools": 0}

    class Counting(Events):
        def __call__(self, kind, **kw):
            super().__call__(kind, **kw)
            if kind == "tool_result":
                state["tools"] += 1

    client = FakeClient([tool_turn("111"), answer_turn()])
    with pytest.raises(MachineReviewCancelled):
        run(client, events=Counting(), cancelled=lambda: state["tools"] >= 1)
    assert len(client.requests) == 1


def test_event_detail_carries_the_turn_and_never_leaks_into_later_requests():
    client = FakeClient([tool_turn("111"), answer_turn()])
    _, events = run(client)
    first = events.items[0][3]
    assert first["reasoning_content"] == "REASONING-SENTINEL" and first["tool_calls"][0]["name"] == "get_record"
    assert [m["role"] for m in first["messages"]] == ["system", "user"]
    assert events.items[1][3]["arguments"]


# --- guidance ---------------------------------------------------------------------------------------

from app.services.machine_review.agent.guidance import GuidanceEntry, GuidanceIndex


def _guided_registry(seed=("code_1",)):
    index = GuidanceIndex(
        [
            GuidanceEntry(source_key="warning:code_1", kind="deposit_warning", title="t", text="spin text", codes=("code_1",)),
            GuidanceEntry(source_key="warning:code_2", kind="deposit_warning", title="t", text="spin more", codes=("code_2",)),
        ]
    )
    return ToolRegistry(offered=frozenset(), summaries={}, guidance=index, guidance_seed=seed)


def _run_with(registry, client):
    events = Events()
    result = run_review_loop(
        client,
        model="m",
        messages=[{"role": "system", "content": "S"}, {"role": "user", "content": "U"}],
        registry=registry,
        budget=budget(),
        response_format=RESPONSE_FORMAT,
        emit=events,
        cancelled=lambda: False,
    )
    return result, events


def test_the_no_tools_fallback_carries_the_seeded_guidance_and_the_unseeded_twin_does_not():
    seeded = _guided_registry()
    client = FakeClient([ToolsUnsupportedError("no tools"), answer_turn()])
    _run_with(seeded, client)
    messages = client.requests[1]["messages"]
    assert len(messages) == 3 and "warning:code_1" in messages[-1]["content"]
    assert seeded.returned_sources == {"warning:code_1"}

    bare = _guided_registry(seed=())
    client = FakeClient([ToolsUnsupportedError("no tools"), answer_turn()])
    _run_with(bare, client)
    assert client.requests[1]["messages"] == [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}]
    assert bare.returned_sources == frozenset()


def test_a_scripted_guidance_search_is_reported_under_its_own_tool_name():
    call = ToolCall(id="c1", name="search_guidance", arguments=json.dumps({"query": "spin"}))
    turn = ChatTurn("", "R", "tool_calls", {"prompt_tokens": 1, "completion_tokens": 1}, (call,))
    registry = _guided_registry(seed=())
    _, events = _run_with(registry, FakeClient([turn, answer_turn(), answer_turn()]))
    steps = [(k, name, outcome) for k, name, outcome, _ in events.items if k in ("tool_call", "tool_result")]
    assert steps == [("tool_call", "search_guidance", "ok"), ("tool_result", "search_guidance", "ok")]
    assert registry.returned_sources == {"warning:code_1", "warning:code_2"}


# --- the tool instructions in the system message ---------------------------------------------------

_SEPARATOR = "\n\n"


def _tool_names(request):
    return [schema["function"]["name"] for schema in request["tools"]]


def _named_in(text):
    return [n for n in ("get_record", "search_guidance", "reference_enthalpy") if n in text]


_MANY_THERMO = frozenset(("thermo", str(i)) for i in range(1, 9))


def test_the_tool_phase_system_message_ends_with_the_registry_instructions():
    reg = registry()
    client = FakeClient([answer_turn("thinking aloud"), answer_turn(FINAL)])
    run_review_loop(
        client,
        model="m",
        messages=[{"role": "system", "content": "S"}, {"role": "user", "content": "U"}],
        registry=reg,
        budget=budget(),
        response_format=RESPONSE_FORMAT,
        emit=Events(),
        cancelled=lambda: False,
    )
    first = client.requests[0]
    assert [m["role"] for m in first["messages"]] == ["system", "user"]
    assert first["messages"][0]["content"] == "S" + _SEPARATOR + reg.instructions()
    assert _named_in(first["messages"][0]["content"]) == _tool_names(first) == ["get_record"]
    assert client.requests[-1]["messages"][0] == first["messages"][0]


def test_the_instructions_follow_the_tools_the_run_offers():
    index = GuidanceIndex([GuidanceEntry(source_key="k", kind="check", title="t", text="x")])
    reg = ToolRegistry(
        offered=_MANY_THERMO,
        summaries={},
        guidance=index,
        reference_enthalpy=lambda record_type, record_ref: ("not_available", {}),
        reference_enthalpy_targets=tuple(sorted(_MANY_THERMO)),
    )
    client = FakeClient([answer_turn("x"), answer_turn(FINAL)])
    _run_with(reg, client)
    first = client.requests[0]
    assert _tool_names(first) == ["get_record", "search_guidance", "reference_enthalpy"]
    assert _named_in(first["messages"][0]["content"]) == _tool_names(first)


def test_the_tools_unsupported_fallback_does_not_mention_tools():
    reg = ToolRegistry(
        offered=_MANY_THERMO,
        summaries={},
        reference_enthalpy=lambda record_type, record_ref: ("not_available", {}),
        reference_enthalpy_targets=tuple(sorted(_MANY_THERMO)),
    )
    client = FakeClient([ToolsUnsupportedError("no tools"), answer_turn()])
    _run_with(reg, client)
    assert "tools" in client.requests[0]
    assert "reference_enthalpy" in client.requests[0]["messages"][0]["content"]
    assert client.requests[1]["messages"][:2] == [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}]
    assert "reference_enthalpy" not in json.dumps(client.requests[1]["messages"])
    assert "tools" not in client.requests[1]


def test_a_run_with_no_tool_budget_sends_no_tools_and_no_instructions():
    client = FakeClient([answer_turn()])
    run(client, max_tool_calls=0)
    assert len(client.requests) == 1
    assert "tools" not in client.requests[0]
    assert client.requests[0]["messages"][0] == {"role": "system", "content": "S"}


def test_the_callers_messages_are_left_unchanged():
    messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}]
    client = FakeClient([answer_turn("x"), answer_turn(FINAL)])
    run_review_loop(
        client,
        model="m",
        messages=messages,
        registry=registry(),
        budget=budget(),
        response_format=RESPONSE_FORMAT,
        emit=Events(),
        cancelled=lambda: False,
    )
    assert messages == [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}]


# --- reference comparisons TCKDB looks up before the first turn ---------------------------------------

_OK_PAYLOAD = {
    "source": "SOURCE-SENTINEL",
    "reference": {"dfh_298k_kj_mol": 1.0, "uncertainty_kj_mol": 0.5},
    "records": [{"public_ref": "thermo_x", "comparable": True, "difference_kj_mol": 3.0, "difference_in_u": 1.5}],
}


class Provider:
    """Records its calls; answers ok unless ``status`` or ``error`` says otherwise."""

    def __init__(self, status="ok", error=None):
        self.calls: list[tuple[str, str]] = []
        self.status = status
        self.error = error

    def __call__(self, record_type, record_ref):
        self.calls.append((record_type, record_ref))
        if self.error is not None:
            raise self.error
        if self.status == "ok":
            return "ok", {**_OK_PAYLOAD, "ref": record_ref}
        return "not_available", {"error": "not_available", "reason": "no_reference_row"}


def _reference_registry(provider, targets, offered=None):
    offered = offered if offered is not None else frozenset(targets)
    return ToolRegistry(
        offered=frozenset(offered),
        summaries={},
        reference_enthalpy=provider,
        reference_enthalpy_targets=tuple(targets),
    )


def _reference_run(registry, client, **budget_kw):
    events = Events()
    messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}]
    result = run_review_loop(
        client,
        model="m",
        messages=messages,
        registry=registry,
        budget=budget(**budget_kw),
        response_format=RESPONSE_FORMAT,
        emit=events,
        cancelled=lambda: False,
    )
    return result, events, messages


def _tool_events(events):
    return [(k, name, outcome, detail) for k, name, outcome, detail in events.items if k in ("tool_call", "tool_result")]


def test_a_model_that_never_calls_tools_still_gets_the_reference_results_and_the_events_show_tckdb_made_them():
    provider = Provider()
    targets = [("thermo", "1"), ("species_entry", "9")]
    client = FakeClient([answer_turn("x"), answer_turn(FINAL)])
    _, events, _ = _reference_run(_reference_registry(provider, targets), client)

    assert provider.calls == targets
    kinds = [k for k, *_ in events.items]
    assert kinds[:4] == ["tool_call", "tool_result", "tool_call", "tool_result"]
    assert kinds[4] == "model_turn"
    steps = _tool_events(events)
    assert [(k, name, outcome) for k, name, outcome, _ in steps] == [
        ("tool_call", "reference_enthalpy", "ok"),
        ("tool_result", "reference_enthalpy", "ok"),
        ("tool_call", "reference_enthalpy", "ok"),
        ("tool_result", "reference_enthalpy", "ok"),
    ]
    for kind, _, _, detail in steps:
        assert detail["name"] == "reference_enthalpy" and detail["initiated_by"] == "tckdb"
        assert ("arguments" in detail) == (kind == "tool_call") and ("output" in detail) == (kind == "tool_result")
    assert json.loads(steps[0][3]["arguments"]) == {"record_type": "thermo", "record_ref": "1"}

    first = client.requests[0]["messages"]
    assert [m["role"] for m in first] == ["system", "user", "user"]
    assert first[2]["content"].startswith(REFERENCE_PREAMBLE)
    assert first[2]["content"].count("SOURCE-SENTINEL") == 2
    assert all(request["messages"][2] == first[2] for request in client.requests)


def test_the_prefetch_result_is_what_a_model_call_with_the_same_arguments_returns():
    provider = Provider()
    registry_ = _reference_registry(provider, [("thermo", "1")])
    _, events, _ = _reference_run(registry_, FakeClient([answer_turn("x"), answer_turn(FINAL)]))
    args = json.dumps({"record_type": "thermo", "record_ref": "1"})
    assert _tool_events(events)[1][3]["output"] == registry_.execute("reference_enthalpy", args).content


@pytest.mark.parametrize("case", ["no provider", "no targets", "no thermo offered"])
def test_nothing_is_prefetched_without_a_provider_or_targets(case):
    provider = Provider()
    if case == "no provider":
        reg = ToolRegistry(
            offered=frozenset({("thermo", "1")}), summaries={}, reference_enthalpy_targets=(("thermo", "1"),)
        )
    elif case == "no targets":
        reg = _reference_registry(provider, [], offered={("thermo", "1")})
    else:
        reg = _reference_registry(provider, [], offered={("calculation", "7")})
    client = FakeClient([answer_turn("x"), answer_turn(FINAL)])
    _, events, _ = _reference_run(reg, client)
    assert provider.calls == []
    assert next(k for k, *_ in events.items) == "model_turn"
    assert _tool_events(events) == []
    assert [m["role"] for m in client.requests[0]["messages"]] == ["system", "user"]


def test_targets_that_are_not_offered_pairs_are_dropped():
    provider = Provider()
    reg = _reference_registry(provider, [("thermo", "1"), ("thermo", "2"), ("calculation", "3")], offered={("thermo", "1")})
    _reference_run(reg, FakeClient([answer_turn("x"), answer_turn(FINAL)]))
    assert provider.calls == [("thermo", "1")]


def test_one_call_is_made_per_target_not_per_offered_thermo_record():
    provider = Provider()
    offered = {("thermo", "1"), ("thermo", "2"), ("thermo", "3")}
    reg = _reference_registry(provider, [("thermo", "1")], offered=offered)
    _reference_run(reg, FakeClient([answer_turn("x"), answer_turn(FINAL)]))
    assert provider.calls == [("thermo", "1")]


def test_the_tools_unsupported_fallback_carries_the_same_message_and_does_not_look_up_again():
    provider = Provider()
    reg = _reference_registry(provider, [("thermo", "1")])
    client = FakeClient([ToolsUnsupportedError("no tools"), answer_turn()])
    _, events, messages = _reference_run(reg, client)
    assert provider.calls == [("thermo", "1")]
    first, second = (r["messages"] for r in client.requests)
    assert second == [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}, first[2]]
    assert second[2]["content"].startswith(REFERENCE_PREAMBLE)
    assert "reference_enthalpy" not in json.dumps(second)
    assert "tools" not in client.requests[1]
    assert messages == [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}]


def test_the_fallback_puts_the_reference_message_before_the_guidance_message():
    provider = Provider()
    index = GuidanceIndex(
        [GuidanceEntry(source_key="warning:code_1", kind="deposit_warning", title="t", text="spin", codes=("code_1",))]
    )
    reg = ToolRegistry(
        offered=frozenset({("thermo", "1")}),
        summaries={},
        guidance=index,
        guidance_seed=("code_1",),
        reference_enthalpy=provider,
        reference_enthalpy_targets=(("thermo", "1"),),
    )
    client = FakeClient([ToolsUnsupportedError("no tools"), answer_turn()])
    _reference_run(reg, client)
    second = client.requests[1]["messages"]
    assert [m["role"] for m in second] == ["system", "user", "user", "user"]
    assert second[2]["content"].startswith(REFERENCE_PREAMBLE) and "warning:code_1" in second[3]["content"]


@pytest.mark.parametrize("failure", ["not_available", "raises"])
def test_a_failed_lookup_gives_the_fixed_sentence_and_nothing_else(failure):
    provider = Provider(status="not_available") if failure == "not_available" else Provider(error=RuntimeError("boom"))
    reg = _reference_registry(provider, [("thermo", "1"), ("thermo", "2")])
    client = FakeClient([answer_turn("x"), answer_turn(FINAL)])
    _, events, _ = _reference_run(reg, client)
    assert client.requests[0]["messages"][2] == {"role": "user", "content": REFERENCE_NONE_AVAILABLE}
    results = [outcome for k, _, outcome, _ in _tool_events(events) if k == "tool_result"]
    assert results == ["not_available", "not_available"]
    assert "no_reference_row" not in json.dumps(client.requests[0]["messages"])


def test_a_mixed_result_keeps_only_the_answers_that_came_back():
    class Mixed(Provider):
        def __call__(self, record_type, record_ref):
            if record_ref == "2":
                self.calls.append((record_type, record_ref))
                return "not_available", {"error": "not_available", "reason": "no_reference_row"}
            return super().__call__(record_type, record_ref)

    reg = _reference_registry(Mixed(), [("thermo", "1"), ("thermo", "2")])
    client = FakeClient([answer_turn("x"), answer_turn(FINAL)])
    _reference_run(reg, client)
    content = client.requests[0]["messages"][2]["content"]
    assert content.startswith(REFERENCE_PREAMBLE) and content.count("SOURCE-SENTINEL") == 1
    assert "no_reference_row" not in content and REFERENCE_NONE_AVAILABLE not in content


def test_the_tool_is_withdrawn_when_every_target_is_prefetched_and_the_two_lists_agree():
    reg = _reference_registry(Provider(), [("thermo", str(i)) for i in range(REFERENCE_PREFETCH_LIMIT)])
    client = FakeClient([answer_turn("x"), answer_turn(FINAL)])
    _reference_run(reg, client)
    assert _tool_names(client.requests[0]) == ["get_record"]
    assert _named_in(client.requests[0]["messages"][0]["content"]) == ["get_record"]


def test_targets_beyond_the_cap_are_left_to_the_tool_and_the_model_call_still_counts_against_the_budget():
    provider = Provider()
    targets = [("thermo", str(i)) for i in range(REFERENCE_PREFETCH_LIMIT + 1)]
    call = ToolCall(
        id="c1", name="reference_enthalpy", arguments=json.dumps({"record_type": "thermo", "record_ref": targets[-1][1]})
    )
    turn = ChatTurn("", "R", "tool_calls", {"prompt_tokens": 1, "completion_tokens": 1}, (call, call))
    client = FakeClient([turn, answer_turn(), answer_turn()])
    _, events, _ = _reference_run(_reference_registry(provider, targets), client, max_tool_calls=1)
    assert provider.calls == [*targets[:REFERENCE_PREFETCH_LIMIT], targets[-1]]
    first = client.requests[0]
    assert _tool_names(first) == ["get_record", "reference_enthalpy"]
    assert _named_in(first["messages"][0]["content"]) == _tool_names(first)
    steps = _tool_events(events)
    assert [d.get("initiated_by") for *_, d in steps] == ["tckdb"] * (2 * REFERENCE_PREFETCH_LIMIT) + [None, None]
    assert sum(1 for k, *_ in steps if k == "tool_call") == REFERENCE_PREFETCH_LIMIT + 1


def test_prefetched_calls_do_not_use_up_the_model_tool_budget():
    provider = Provider()
    client = FakeClient([tool_turn("111", "222"), tool_turn("111", "222"), answer_turn()])
    reg = ToolRegistry(
        offered=frozenset({("calculation", "111"), ("calculation", "222"), ("thermo", "1")}),
        summaries={},
        reference_enthalpy=provider,
        reference_enthalpy_targets=(("thermo", "1"),),
    )
    _, events, _ = _reference_run(reg, client, max_tool_calls=3)
    model_calls = [d for k, _, _, d in _tool_events(events) if k == "tool_call" and "initiated_by" not in d]
    assert len(model_calls) == 3 and provider.calls == [("thermo", "1")]


def test_the_prefetch_runs_even_with_no_tool_budget_and_sends_no_tools():
    provider = Provider()
    client = FakeClient([answer_turn()])
    _reference_run(_reference_registry(provider, [("thermo", "1")]), client, max_tool_calls=0)
    assert provider.calls == [("thermo", "1")]
    request = client.requests[0]
    assert "tools" not in request
    assert [m["role"] for m in request["messages"]] == ["system", "user", "user", "user"]
    assert request["messages"][3]["content"] == FINAL_TURN_INSTRUCTION
    assert request["messages"][0] == {"role": "system", "content": "S"}


def test_a_cancel_during_the_prefetch_stops_before_any_chat_request_or_lookup():
    provider = Provider()
    client = FakeClient([answer_turn()])
    with pytest.raises(MachineReviewCancelled):
        run_review_loop(
            client,
            model="m",
            messages=[{"role": "system", "content": "S"}, {"role": "user", "content": "U"}],
            registry=_reference_registry(provider, [("thermo", "1")]),
            budget=budget(),
            response_format=RESPONSE_FORMAT,
            emit=Events(),
            cancelled=lambda: True,
        )
    assert client.requests == [] and provider.calls == []


def test_a_wall_clock_overrun_during_the_prefetch_is_budget_exhausted_with_zero_tokens():
    clock = Clock()

    def slow(record_type, record_ref):
        clock.now[0] += 100
        return "ok", dict(_OK_PAYLOAD)

    client = FakeClient([answer_turn()])
    reg = _reference_registry(slow, [("thermo", "1"), ("thermo", "2")])
    with pytest.raises(ReviewBudgetExhausted) as info:
        run_review_loop(
            client,
            model="m",
            messages=[{"role": "system", "content": "S"}, {"role": "user", "content": "U"}],
            registry=reg,
            budget=budget(wall_seconds=50),
            response_format=RESPONSE_FORMAT,
            emit=Events(),
            cancelled=lambda: False,
            clock=clock,
        )
    assert info.value.tokens == (0, 0) and client.requests == []


# --- optimisation checks TCKDB runs before the first turn ---------------------------------------------

_OPT_PAYLOAD = {"verdict": "already_optimized_start", "n_steps": 1, "converged": True, "rmsd_angstrom": 0.0002}


class OptProvider:
    def __init__(self, status="ok"):
        self.calls: list[tuple[str, str]] = []
        self.status = status

    def __call__(self, record_type, record_ref):
        self.calls.append((record_type, record_ref))
        if self.status == "ok":
            return "ok", {**_OPT_PAYLOAD, "record_ref": record_ref}
        return "not_available", {"error": "not_available", "reason": "not_an_optimization"}


def _opt_registry(provider, targets, *, reference=None, reference_targets=()):
    return ToolRegistry(
        offered=frozenset({*targets, *reference_targets}),
        summaries={},
        reference_enthalpy=reference,
        reference_enthalpy_targets=tuple(reference_targets),
        optimization_check=provider,
        optimization_check_targets=tuple(targets),
    )


def test_a_model_that_never_calls_tools_still_gets_the_optimisation_checks_and_the_events_show_tckdb_made_them():
    provider = OptProvider()
    targets = [("calculation", "4"), ("calculation", "8")]
    client = FakeClient([answer_turn("x"), answer_turn(FINAL)])
    _, events, _ = _reference_run(_opt_registry(provider, targets), client)

    assert provider.calls == targets
    kinds = [k for k, *_ in events.items]
    assert kinds[:5] == ["tool_call", "tool_result", "tool_call", "tool_result", "model_turn"]
    steps = _tool_events(events)
    assert [(k, name, outcome) for k, name, outcome, _ in steps] == [
        ("tool_call", "optimization_check", "ok"),
        ("tool_result", "optimization_check", "ok"),
        ("tool_call", "optimization_check", "ok"),
        ("tool_result", "optimization_check", "ok"),
    ]
    for _, _, _, detail in steps:
        assert detail["name"] == "optimization_check" and detail["initiated_by"] == "tckdb"
    assert json.loads(steps[0][3]["arguments"]) == {"record_type": "calculation", "record_ref": "4"}
    assert json.loads(steps[1][3]["output"])["verdict"] == "already_optimized_start"

    first = client.requests[0]["messages"]
    assert [m["role"] for m in first] == ["system", "user", "user"]
    assert first[2]["content"].startswith(OPTIMIZATION_PREAMBLE)
    assert first[2]["content"].count("already_optimized_start") == 2
    assert all(request["messages"][2] == first[2] for request in client.requests)


def test_the_reference_message_comes_before_the_optimisation_message():
    reference = Provider()
    reg = _opt_registry(
        OptProvider(), [("calculation", "4")], reference=reference, reference_targets=[("thermo", "1")]
    )
    client = FakeClient([answer_turn("x"), answer_turn(FINAL)])
    _, events, _ = _reference_run(reg, client)
    first = client.requests[0]["messages"]
    assert [m["role"] for m in first] == ["system", "user", "user", "user"]
    assert first[2]["content"].startswith(REFERENCE_PREAMBLE) and first[3]["content"].startswith(OPTIMIZATION_PREAMBLE)
    assert [name for _, name, *_ in _tool_events(events)] == ["reference_enthalpy"] * 2 + ["optimization_check"] * 2


def test_the_optimisation_prefetch_does_not_use_the_tool_budget_and_runs_with_none():
    provider = OptProvider()
    client = FakeClient([answer_turn(FINAL)])
    _reference_run(_opt_registry(provider, [("calculation", "4")]), client, max_tool_calls=0)
    assert provider.calls == [("calculation", "4")]
    assert "tools" not in client.requests[0]
    assert client.requests[0]["messages"][2]["content"].startswith(OPTIMIZATION_PREAMBLE)

    client = FakeClient([answer_turn("x"), answer_turn(FINAL)])
    _reference_run(_opt_registry(OptProvider(), [("calculation", "4")]), client, max_tool_calls=3)
    assert client.requests[0]["tools"]


def test_the_optimisation_fallback_carries_both_messages_and_does_not_look_up_again():
    provider = OptProvider()
    reg = _opt_registry(provider, [("calculation", "4")])
    client = FakeClient([ToolsUnsupportedError("no tools"), answer_turn()])
    _, events, messages = _reference_run(reg, client)
    assert provider.calls == [("calculation", "4")]
    first, second = (r["messages"] for r in client.requests)
    assert second == [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}, first[2]]
    assert "optimization_check" not in json.dumps(second)
    assert messages == [{"role": "system", "content": "S"}, {"role": "user", "content": "U"}]


def test_a_failed_optimisation_check_gives_the_fixed_sentence_and_no_reason():
    client = FakeClient([answer_turn("x"), answer_turn(FINAL)])
    _reference_run(_opt_registry(OptProvider("not_available"), [("calculation", "4")]), client)
    content = client.requests[0]["messages"][2]["content"]
    assert content == OPTIMIZATION_NONE_AVAILABLE and "not_an_optimization" not in content


def test_targets_up_to_the_limit_are_all_prefetched_and_the_tool_is_withdrawn():
    targets = [("calculation", str(i)) for i in range(1, OPTIMIZATION_PREFETCH_LIMIT + 1)]
    provider = OptProvider()
    client = FakeClient([answer_turn("x"), answer_turn(FINAL)])
    _reference_run(_opt_registry(provider, targets), client)
    assert provider.calls == targets
    assert [t["function"]["name"] for t in client.requests[0]["tools"]] == ["get_record"]


def test_a_cancel_during_the_optimisation_prefetch_stops_before_any_chat_request_or_check():
    provider = OptProvider()
    client = FakeClient([answer_turn()])
    with pytest.raises(MachineReviewCancelled):
        run_review_loop(
            client,
            model="m",
            messages=[{"role": "system", "content": "S"}, {"role": "user", "content": "U"}],
            registry=_opt_registry(provider, [("calculation", "4")]),
            budget=budget(),
            response_format=RESPONSE_FORMAT,
            emit=Events(),
            cancelled=lambda: True,
        )
    assert client.requests == [] and provider.calls == []
