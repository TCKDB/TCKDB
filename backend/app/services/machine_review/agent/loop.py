"""The review loop: a bounded tool phase, then one strict structured answer.

The model may read records through the registry's tools. Each model call and tool call is reported through
``emit`` so the job shows progress. The loop ends with one call that has no tools and carries the response format;
its text is returned for the caller to parse, so a tool-phase reply is never taken as the answer. Reasoning is kept
out of the history sent back to the model. When tools are sent, the system message ends with the registry's
``instructions()`` so the model knows which tools this run offers; the caller's messages are never changed. A server that
rejects ``tools`` gets one single-shot structured call on the original messages, with no mention of tools, preceded by
the registry's up-front guidance message when it has one.

Before the first model turn the loop looks up the reference comparisons and then the optimisation checks itself, once for
each target the registry names, through the registry's ``execute`` so the result is validated and clipped like a model
call. The calls are reported as ``tool_call`` and ``tool_result`` events whose detail carries ``initiated_by: "tckdb"``, and
the answers reach the model as one user message per tool after the context, the reference message first. They do not count
against ``max_tool_calls``; the registry caps how many there are. The fallback sends the same messages, so nothing is
looked up twice.

Steps, tool calls and wall time are all bounded; running out raises :class:`ReviewBudgetExhausted`.

ASCII only: the final instruction is a runtime string under ``app/``.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

from app.db.models.common import MachineReviewJobEventKind as Kind
from app.services.machine_review.agent.tools import OPTIMIZATION_CHECK, REFERENCE_ENTHALPY, ToolOutcome, ToolRegistry
from app.services.machine_review.providers.interface import MachineReviewProviderTimeoutError
from app.services.machine_review.providers.openai_transport import (
    ChatTurn,
    ModelContextExceededError,
    ToolCall,
    ToolsUnsupportedError,
)
from app.services.machine_review.run import (
    MachineReviewCancelled,
    ReviewBudgetExhausted,
    _failure_code_for,
)

#: Reasoning can overshoot its budget, so ``max_tokens`` leaves this many budgets of room beside the answer.
THINKING_ALLOWANCE_FACTOR = 2

#: Longest string kept in an event's detail.
DETAIL_STRING_LIMIT = 8192

FINAL_TURN_INSTRUCTION = (
    "No more lookups are available. Give your review now as the single JSON object described above, "
    "and nothing else."
)

STATUS_OK = "ok"
STATUS_FINAL = "final"
STATUS_BUDGET_EXHAUSTED = "budget_exhausted"
STATUS_TOOLS_UNSUPPORTED = "tools_unsupported"

#: ``initiated_by`` value on the events of a lookup TCKDB made itself; a model's call carries no such field.
INITIATED_BY_TCKDB = "tckdb"


class ChatClient(Protocol):
    def chat(self, **kwargs: Any) -> ChatTurn: ...


Emit = Callable[..., None]


@dataclass(frozen=True)
class RunBudget:
    max_steps: int
    max_tool_calls: int
    wall_seconds: float
    call_timeout_seconds: float
    max_output_tokens: int
    thinking_budget_tokens: int

    @classmethod
    def from_settings(cls, settings_obj: Any) -> "RunBudget":
        return cls(
            max_steps=settings_obj.llm_precheck_max_steps,
            max_tool_calls=settings_obj.llm_precheck_max_tool_calls,
            wall_seconds=settings_obj.llm_precheck_run_wall_seconds,
            call_timeout_seconds=settings_obj.llm_precheck_timeout_seconds,
            max_output_tokens=settings_obj.llm_precheck_max_output_tokens,
            thinking_budget_tokens=settings_obj.llm_precheck_thinking_budget_tokens,
        )


@dataclass(frozen=True)
class LoopResult:
    text: str
    steps: int
    tokens_in: int
    tokens_out: int


def _clip(value: Any) -> Any:
    if isinstance(value, str):
        return value[:DETAIL_STRING_LIMIT]
    if isinstance(value, dict):
        return {key: _clip(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_clip(item) for item in value]
    return value


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _assistant_message(turn: ChatTurn, calls: tuple[ToolCall, ...]) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": turn.content or "",
        "tool_calls": [
            {"id": call.id, "type": "function", "function": {"name": call.name, "arguments": call.arguments}}
            for call in calls
        ],
    }


#: Joins the caller's system text and the tool instructions.
_INSTRUCTIONS_SEPARATOR = "\n\n"


def _with_instructions(messages: list[dict[str, Any]], registry: ToolRegistry) -> list[dict[str, Any]]:
    """A copy of ``messages`` whose system message ends with the registry's tool instructions.

    The instructions go into the one leading system message, never a second message, because chat templates of small
    local models often take a single system message. Without a leading system message, one is put first.
    """
    instructions = registry.instructions()
    history = list(messages)
    if history and history[0].get("role") == "system":
        content = history[0].get("content") or ""
        history[0] = {**history[0], "content": f"{content}{_INSTRUCTIONS_SEPARATOR}{instructions}" if content else instructions}
    else:
        history.insert(0, {"role": "system", "content": instructions})
    return history


def run_review_loop(
    client: ChatClient,
    *,
    model: str,
    messages: list[dict[str, Any]],
    registry: ToolRegistry,
    budget: RunBudget,
    response_format: dict[str, Any],
    emit: Emit,
    cancelled: Callable[[], bool],
    clock: Callable[[], float] = time.monotonic,
) -> LoopResult:
    """Run the loop and return the final answer text; see the module docstring."""
    history: list[dict[str, Any]] = []
    deadline = clock() + budget.wall_seconds
    state = {"steps": 0, "tokens_in": 0, "tokens_out": 0, "reported": 0}
    max_tokens = budget.max_output_tokens + THINKING_ALLOWANCE_FACTOR * budget.thinking_budget_tokens

    def check_live() -> float:
        if cancelled():
            raise MachineReviewCancelled
        remaining = deadline - clock()
        if remaining <= 0:
            raise ReviewBudgetExhausted("The review ran past its time limit.")
        return remaining

    def call(*, tools: bool, final: bool, status: str, report_unsupported: bool = False) -> ChatTurn:
        remaining = check_live()
        clipped = remaining < budget.call_timeout_seconds
        request: dict[str, Any] = {
            "model": model,
            "messages": history,
            "max_output_tokens": max_tokens,
            "timeout_seconds": min(budget.call_timeout_seconds, remaining),
            "extra_body": {"thinking_budget_tokens": budget.thinking_budget_tokens},
        }
        if tools:
            request["tools"] = registry.schemas()
        if final:
            request["response_format"] = response_format
        started_at, started = _now(), clock()
        reported_before = state["reported"]
        sent = history[reported_before:]
        state["reported"] = len(history)

        def report(code: str, turn: ChatTurn | None) -> None:
            detail: dict[str, Any] = {"messages": sent}
            if turn is not None:
                detail.update(
                    content=turn.content,
                    reasoning_content=turn.reasoning_content,
                    tool_calls=[{"id": c.id, "name": c.name, "arguments": c.arguments} for c in turn.tool_calls],
                    usage=turn.usage,
                    finish_reason=turn.finish_reason,
                )
            emit(
                Kind.model_turn,
                outcome=code,
                started_at=started_at,
                duration_ms=int((clock() - started) * 1000),
                detail=_clip(detail),
            )

        try:
            turn = client.chat(**request)
        except ToolsUnsupportedError:
            if report_unsupported:
                state["reported"] = reported_before
            else:
                report(_failure_code_for(ToolsUnsupportedError()).value, None)
            raise
        except MachineReviewProviderTimeoutError as exc:
            report(STATUS_BUDGET_EXHAUSTED if clipped else _failure_code_for(exc).value, None)
            if clipped:
                raise ReviewBudgetExhausted("The review ran past its time limit.") from exc
            raise
        except Exception as exc:
            report(_failure_code_for(exc).value, None)
            raise
        usage = turn.usage or {}
        state["steps"] += 1
        state["tokens_in"] += int(usage.get("prompt_tokens") or 0)
        state["tokens_out"] += int(usage.get("completion_tokens") or 0)
        report(status, turn)
        return turn

    def result(turn: ChatTurn) -> LoopResult:
        return LoopResult(turn.content, state["steps"], state["tokens_in"], state["tokens_out"])

    try:
        reference = _prefetch(
            registry, emit, check_live, clock, REFERENCE_ENTHALPY,
            registry.reference_prefetch_arguments(), registry.reference_message,
        )
        optimization = _prefetch(
            registry, emit, check_live, clock, OPTIMIZATION_CHECK,
            registry.optimization_prefetch_arguments(), registry.optimization_message,
        )
        original = [*messages, *(m for m in (reference, optimization) if m is not None)]
        history[:] = _with_instructions(original, registry) if budget.max_tool_calls > 0 else list(original)
        return _drive(call, result, history, original, budget, registry, emit, check_live, clock, state)
    except (ReviewBudgetExhausted, ModelContextExceededError) as exc:
        exc.tokens = (state["tokens_in"], state["tokens_out"])  # type: ignore[attr-defined]
        raise


def _run_tool(
    registry: ToolRegistry,
    emit: Emit,
    check_live,
    clock,
    name: str,
    arguments: str,
    *,
    tool_name: str | None,
    initiated_by: str | None = None,
) -> ToolOutcome:
    """One tool call reported as a ``tool_call`` and a ``tool_result`` event, with the registry's outcome returned."""
    extra = {"initiated_by": initiated_by} if initiated_by is not None else {}
    check_live()
    emit(
        Kind.tool_call,
        tool_name=tool_name,
        outcome=STATUS_OK,
        started_at=_now(),
        duration_ms=0,
        detail=_clip({"name": name, "arguments": arguments, **extra}),
    )
    started_at, started = _now(), clock()
    outcome = registry.execute(name, arguments)
    emit(
        Kind.tool_result,
        tool_name=tool_name,
        outcome=outcome.status_code,
        started_at=started_at,
        duration_ms=int((clock() - started) * 1000),
        detail=_clip({"name": name, "output": outcome.content, **extra}),
    )
    return outcome


def _prefetch(
    registry: ToolRegistry,
    emit: Emit,
    check_live,
    clock,
    name: str,
    arguments: tuple[str, ...],
    message_for: Callable[[list[ToolOutcome]], dict[str, str] | None],
) -> dict[str, str] | None:
    """Make TCKDB's own lookups of one tool and return the message that carries their answers, or ``None``."""
    outcomes = [
        _run_tool(registry, emit, check_live, clock, name, call_arguments, tool_name=name, initiated_by=INITIATED_BY_TCKDB)
        for call_arguments in arguments
    ]
    return message_for(outcomes)


def _drive(call, result, history, original, budget, registry, emit, check_live, clock, state) -> LoopResult:
    tool_calls_done = 0
    if budget.max_tool_calls > 0:
        while state["steps"] < budget.max_steps - 1:
            try:
                turn = call(tools=True, final=False, status=STATUS_OK, report_unsupported=state["steps"] == 0)
            except ToolsUnsupportedError:
                if state["steps"] > 0:
                    raise
                # The server takes no tools: one structured call on the original messages (no tool words) plus any
                # guidance.
                history[:] = original
                guidance = registry.prefetch_guidance_message()
                if guidance is not None:
                    history.append(guidance)
                return result(call(tools=False, final=True, status=STATUS_TOOLS_UNSUPPORTED))
            if not turn.tool_calls:
                if turn.content:
                    history.append({"role": "assistant", "content": turn.content})
                break
            taken = turn.tool_calls[: budget.max_tool_calls - tool_calls_done]
            history.append(_assistant_message(turn, taken))
            for tool_call in taken:
                result_outcome = _run_tool(
                    registry,
                    emit,
                    check_live,
                    clock,
                    tool_call.name,
                    tool_call.arguments,
                    tool_name=registry.known_name(tool_call.name),
                )
                tool_calls_done += 1
                history.append({"role": "tool", "tool_call_id": tool_call.id, "content": result_outcome.content})
            if tool_calls_done >= budget.max_tool_calls:
                break

    history.append({"role": "user", "content": FINAL_TURN_INSTRUCTION})
    return result(call(tools=False, final=True, status=STATUS_FINAL))


__all__ = [
    "FINAL_TURN_INSTRUCTION",
    "INITIATED_BY_TCKDB",
    "THINKING_ALLOWANCE_FACTOR",
    "LoopResult",
    "ReviewBudgetExhausted",
    "RunBudget",
    "run_review_loop",
]
