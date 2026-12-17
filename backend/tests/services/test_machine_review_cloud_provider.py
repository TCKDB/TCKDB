"""Contract tests for the cloud machine-review provider.

No network and no API key. The provider takes an injected client (plan
7.1: "CI never calls the API"), so these drive the **real** prompt, the
**real** OpenAI-compatible response-shape extraction and the **real** parse
boundary against a committed response fixture.

What is being pinned here is the provider's half of the bargain, not the
model's: that untrusted output cannot smuggle a mutation or a RAG claim past
the schema, that identity is stamped rather than believed, and that every
failure mode reaches the service layer as an exception rather than as a
plausible-looking pass.
"""

from __future__ import annotations

import json
import pathlib

import pytest
from pydantic import ValidationError

from app.services.llm_precheck.schemas import LLMPrecheckContext, LLMRecordRef
from app.services.machine_review.providers.cloud import (
    CloudMachineReviewProvider,
    MachineReviewModelClient,
)
from app.services.machine_review.providers.interface import (
    MachineReviewContext,
    MachineReviewProvider,
)
from app.services.machine_review.providers.openai_transport import (
    ModelOutputTruncatedError,
    ModelRefusedError,
    extract_text,
)
from app.services.machine_review.providers.prompt import (
    MACHINE_REVIEW_PROMPT,
    MACHINE_REVIEW_SYSTEM_PROMPT,
    build_user_message,
)
from app.services.machine_review.recipe import ACTIVE_MACHINE_REVIEW_PROMPT
from app.services.machine_review.schemas import (
    MachineReviewCategory,
    MachineReviewSeverity,
    MachineReviewStatus,
)

_FIXTURES = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "machine_review"
_RECORDED_RESPONSE = _FIXTURES / "openai_chat_completion_warning_response.json"


class RecordedClient:
    """Replays one recorded response and captures what it was asked.

    Capturing the request is the point: without it a test can assert the
    provider returned something sensible while never checking it sent the
    prompt, which is most of what the provider does.
    """

    def __init__(self, reply: str) -> None:
        self.reply = reply
        self.calls: list[dict[str, object]] = []

    def complete(
        self,
        *,
        model: str,
        system: str,
        user: str,
        max_output_tokens: int,
        timeout_seconds: float,
    ) -> str:
        self.calls.append(
            {
                "model": model,
                "system": system,
                "user": user,
                "max_output_tokens": max_output_tokens,
                "timeout_seconds": timeout_seconds,
            }
        )
        return self.reply


class RaisingClient:
    """A transport that fails the way a real one does."""

    def __init__(self, exc: Exception) -> None:
        self.exc = exc

    def complete(self, **_: object) -> str:
        raise self.exc


def recorded_reply() -> str:
    """The model text out of the committed chat-completions fixture."""
    return extract_text(json.loads(_RECORDED_RESPONSE.read_text()))


def a_context() -> MachineReviewContext:
    return MachineReviewContext.from_llm_precheck_context(
        LLMPrecheckContext(
            submission_id=7,
            submission_kind="thermo",
            title="a deposited reaction",
            record_refs=(
                LLMRecordRef(record_type="transition_state_entry", record_id=9),
                LLMRecordRef(record_type="calculation", record_id=111),
            ),
        )
    )


def build(client: object, **kwargs: object) -> CloudMachineReviewProvider:
    return CloudMachineReviewProvider(
        client=client,  # type: ignore[arg-type]
        model=kwargs.pop("model", "fixture-model-v1"),  # type: ignore[arg-type]
        **kwargs,  # type: ignore[arg-type]
    )


# --------------------------------------------------------------------------- #
# The happy path, through the real fixture
# --------------------------------------------------------------------------- #


def test_it_satisfies_the_provider_protocol():
    assert isinstance(build(RecordedClient("{}")), MachineReviewProvider)


def test_the_test_double_satisfies_the_transport_protocol():
    """Pins that the protocol is what these tests think it is.

    If ``MachineReviewModelClient`` gains an argument, a stub that does not
    matches it would otherwise keep passing -- ``Protocol`` is structural, and
    the provider calls ``complete`` by keyword either way.
    """
    assert isinstance(RecordedClient("{}"), MachineReviewModelClient)


def test_a_recorded_response_parses_into_a_validated_v2_result():
    provider = build(RecordedClient(recorded_reply()))

    result = provider.review_submission(a_context())

    assert result.format.name == "machine_review" and result.format.version == 2
    assert result.status is MachineReviewStatus.machine_screened_warning
    assert len(result.findings) == 2
    first = result.findings[0]
    assert first.severity is MachineReviewSeverity.warning
    assert first.category is MachineReviewCategory.transition_state_validation
    assert first.record_type == "transition_state_entry"
    assert first.record_ref == "9"
    assert first.recommended_action is not None
    assert result.retrieval_sources == ()


def test_the_prompt_and_the_context_actually_reach_the_client():
    client = RecordedClient(recorded_reply())
    context = a_context()

    build(client).review_submission(context)

    assert len(client.calls) == 1
    call = client.calls[0]
    assert call["system"] == MACHINE_REVIEW_SYSTEM_PROMPT
    assert call["user"] == build_user_message(context)
    # The context's records must be in what was sent -- a provider that posted
    # an empty context would still get a valid answer out of a recorded reply.
    assert "transition_state_entry" in str(call["user"])
    assert call["model"] == "fixture-model-v1"


def test_the_system_prompt_names_no_agent_tool():
    client = RecordedClient(recorded_reply())
    build(client).review_submission(a_context())
    system = client.calls[0]["system"]
    assert not any(name in system for name in ("get_record", "search_guidance", "reference_enthalpy"))


def test_limits_are_passed_through_not_silently_defaulted():
    client = RecordedClient(recorded_reply())

    build(client, max_output_tokens=99, timeout_seconds=1.5).review_submission(
        a_context()
    )

    assert client.calls[0]["max_output_tokens"] == 99
    assert client.calls[0]["timeout_seconds"] == 1.5


# --------------------------------------------------------------------------- #
# Identity is stamped, not believed
# --------------------------------------------------------------------------- #


def test_the_model_cannot_name_itself():
    """A payload claiming another model is overwritten with the configured one.

    A stored review that misattributes its author cannot be re-run, compared
    against a later one, or trusted about which prompt produced it. The model
    is not the authority on its own identity.
    """
    lying = json.dumps(
        {
            "format": {"name": "machine_review", "version": 2},
            "status": "machine_screened_pass",
            "summary": "Nothing to report.",
            "model": "some-other-model",
            "provider": "SomeoneElse",
        }
    )

    result = build(
        RecordedClient(lying), model="fixture-model-v1"
    ).review_submission(a_context())

    assert result.model == "fixture-model-v1"
    assert result.provider == "CloudMachineReviewProvider"


# --------------------------------------------------------------------------- #
# The parse boundary refuses what the contract forbids
# --------------------------------------------------------------------------- #


def test_a_mutation_field_is_refused():
    """The reviewer advises; it never instructs.

    ``extra="forbid"`` is what stops a model returning "set field X". Without
    this test the guarantee rests on a schema flag nobody exercises.
    """
    smuggled = json.dumps(
        {
            "format": {"name": "machine_review", "version": 2},
            "status": "machine_screened_pass",
            "summary": "Nothing to report.",
            "set_review_status": "approved",
        }
    )

    with pytest.raises(ValidationError):
        build(RecordedClient(smuggled)).review_submission(a_context())


def test_the_removed_rag_flag_is_refused():
    claimed = json.dumps(
        {
            "format": {"name": "machine_review", "version": 2},
            "status": "machine_screened_pass",
            "summary": "Nothing to report.",
            "used_rag": True,
        }
    )

    with pytest.raises(ValidationError):
        build(RecordedClient(claimed)).review_submission(a_context())


def test_an_out_of_vocabulary_category_is_refused():
    invented = json.dumps(
        {
            "format": {"name": "machine_review", "version": 2},
            "status": "machine_screened_warning",
            "summary": "Something is off.",
            "findings": [
                {
                    "severity": "warning",
                    "category": "vibes",
                    "message": "something feels off",
                }
            ],
        }
    )

    with pytest.raises(ValidationError):
        build(RecordedClient(invented)).review_submission(a_context())


def test_prose_around_the_json_is_refused_rather_than_repaired():
    """The prompt asks for bare JSON; a preamble is malformed output.

    Stripping it here would be a silent repair, and the next thing it hid
    would not be a preamble.
    """
    chatty = "Here is my review:\n```json\n{\"schema_version\":\"machine_review_v2\"}\n```"

    with pytest.raises(json.JSONDecodeError):
        build(RecordedClient(chatty)).review_submission(a_context())


# --------------------------------------------------------------------------- #
# Failures reach the service layer as failures
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "exc",
    [
        TimeoutError("read timed out"),
        ConnectionError("connection reset"),
        RuntimeError("502 from the gateway"),
    ],
    ids=["timeout", "network", "http_error"],
)
def test_a_transport_failure_propagates(exc: Exception):
    """Never a plausible-looking pass.

    The service layer owns the conversion to an advisory failed review. A
    provider that swallowed this and returned ``machine_screened_pass`` would
    record that a review happened and found nothing, which is a lie about a
    call that never completed.
    """
    with pytest.raises(type(exc)):
        build(RaisingClient(exc)).review_submission(a_context())


# --------------------------------------------------------------------------- #
# The recorded response shape itself
# --------------------------------------------------------------------------- #


def test_text_extraction_reads_the_first_choice_and_ignores_the_rest():
    """One request, one answer: ``n`` is never sent, so a second choice is noise.

    Reading anything but ``choices[0]`` would make the review depend on an
    ordering the endpoint does not promise to preserve.
    """
    payload = {
        "id": "chatcmpl-x",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": '{"a":1}'},
                "finish_reason": "stop",
            },
            {
                "index": 1,
                "message": {"role": "assistant", "content": "SECOND ANSWER"},
                "finish_reason": "stop",
            },
        ],
        "usage": {"total_tokens": 9},
    }

    assert extract_text(payload) == '{"a":1}'


@pytest.mark.parametrize(
    "payload",
    [
        {"choices": []},
        {"choices": "not a list"},
        {"id": "chatcmpl-x"},
        {"choices": [{"index": 0, "finish_reason": "stop"}]},
        {"choices": [{"index": 0, "message": {"content": None}}]},
        {"choices": [{"index": 0, "message": "not an object"}]},
        {"choices": ["not an object"]},
        ["not a dict"],
    ],
    ids=[
        "no_choices",
        "choices_not_a_list",
        "choices_absent",
        "choice_without_message",
        "content_is_null",
        "message_not_an_object",
        "choice_not_an_object",
        "not_an_object",
    ],
)
def test_a_response_with_no_usable_text_is_an_error_not_an_empty_review(payload):
    """An empty string would parse as malformed JSON and misreport the fault.

    "The model returned nothing" and "the model returned something we could not
    parse" are different failures, and only one of them is worth re-running.
    Every shape here is one a real endpoint or a proxy has been known to emit.
    """
    with pytest.raises(ValueError):
        extract_text(payload)


# --------------------------------------------------------------------------- #
# Prompt versioning
# --------------------------------------------------------------------------- #


def test_the_prompt_version_is_the_recipe_version():
    """The two cannot drift.

    A stored review's currency is judged against the recipe, which folds the
    prompt version in. If the text is versioned separately from the recipe,
    a review can claim a prompt version whose words it never saw.
    """
    assert MACHINE_REVIEW_PROMPT == ACTIVE_MACHINE_REVIEW_PROMPT


def test_the_prompt_states_the_rules_the_schema_enforces():
    """The contract is enforced at the parse boundary either way.

    Saying it in the prompt is not what makes it true -- it is what makes a
    refused payload rare instead of routine, since a rejected response is a
    wasted call and a failed review. These assertions are deliberately about
    subject matter, not wording.
    """
    prompt = MACHINE_REVIEW_SYSTEM_PROMPT
    assert '"format": {"name": "machine_review", "version": 2}' in prompt
    assert "advisory" in prompt.lower()
    assert "offered_record_refs" in prompt and "untrusted_depositor_text" in prompt
    assert "retrieval_sources" in prompt
    assert "used_rag" not in prompt and "record_id" not in prompt
    # Every status and category the model may return is named.
    for status in ("machine_screened_pass", "machine_screened_warning"):
        assert status in prompt
    for category in MachineReviewCategory:
        assert category.value in prompt


def test_the_prompt_is_ascii():
    """It is a runtime string under app/, and the ASCII gate scans it."""
    MACHINE_REVIEW_SYSTEM_PROMPT.encode("ascii")


def test_the_user_message_carries_the_context_and_nothing_else():
    context = a_context()

    payload = json.loads(build_user_message(context))

    assert payload["submission_id"] == 7
    assert payload["offered_record_refs"][0] == {
        "record_type": "transition_state_entry",
        "record_ref": "9",
        "role": None,
    }
    # The context carries *flags* saying artifact text and coordinates were not
    # assembled, and the renderer must pass those through rather than drop
    # them: "we did not send coordinates" is itself part of what a stored
    # context hash attests. Note these are `included_*` booleans -- asserting
    # on the bare substring "artifact_text" would match the flag name and read
    # as the opposite of what it means.
    submission = payload["submission"]
    assert submission["included_artifact_text"] is False
    assert submission["included_coordinates"] is False
    assert submission["included_private_notes"] is False


# --------------------------------------------------------------------------- #
# The transport's own two halves: what it sends, and what it refuses to return
#
# `extract_text` was always covered by the fixture; the REQUEST was not, so a
# wrong header name or a dropped parameter shipped untested. These drive the
# real client with a stub SDK object in place of the network.
# --------------------------------------------------------------------------- #


class _RecordingCompletions:
    """Stands in for ``client.chat.completions``; records one call."""

    def __init__(self, reply: dict) -> None:
        self.reply = reply
        self.kwargs: dict | None = None

    def create(self, **kwargs: object) -> object:
        self.kwargs = dict(kwargs)
        reply = self.reply

        class _Response:
            def model_dump(self) -> dict:
                return reply

        return _Response()


def _client_with(reply: dict):
    """An OpenAICompatibleClient whose SDK object is the recorder above."""
    from app.services.machine_review.providers import openai_transport

    client = openai_transport.OpenAICompatibleClient.__new__(
        openai_transport.OpenAICompatibleClient
    )
    completions = _RecordingCompletions(reply)

    class _Chat:
        pass

    class _SDK:
        pass

    chat = _Chat()
    chat.completions = completions  # type: ignore[attr-defined]
    sdk = _SDK()
    sdk.chat = chat  # type: ignore[attr-defined]
    client._client = sdk  # type: ignore[attr-defined]
    return client, completions


def test_the_request_carries_every_parameter_it_was_given():
    """A dropped parameter is a silently different call, not an error.

    ``max_tokens`` in particular: without this, a provider built with the
    operator's configured ceiling could send the endpoint's own default and
    nothing would notice until the bill.
    """
    client, completions = _client_with(json.loads(_RECORDED_RESPONSE.read_text()))

    client.complete(
        model="some-model",
        system="SYSTEM TEXT",
        user="USER TEXT",
        max_output_tokens=321,
        timeout_seconds=12.5,
    )

    sent = completions.kwargs
    assert sent is not None
    assert sent["model"] == "some-model"
    assert sent["max_tokens"] == 321
    assert sent["timeout"] == 12.5
    # json_object, not json_schema: the portable one. See the module docstring.
    assert sent["response_format"] == {"type": "json_object"}
    assert sent["messages"] == [
        {"role": "system", "content": "SYSTEM TEXT"},
        {"role": "user", "content": "USER TEXT"},
    ]


def test_a_truncated_reply_is_not_reported_as_malformed_output():
    """`finish_reason == "length"` names a different fault, and a fixable one.

    Without the check the reply is simply incomplete JSON, and the service
    layer records "malformed output" -- which sends a reader looking for a
    model that cannot follow a schema, when the answer is "raise the ceiling".
    """
    reply = json.loads(_RECORDED_RESPONSE.read_text())
    reply["choices"][0]["finish_reason"] = "length"

    with pytest.raises(ModelOutputTruncatedError) as caught:
        extract_text(reply)
    assert "LLM_PRECHECK_MAX_OUTPUT_TOKENS" in str(caught.value)


def test_a_refusal_keeps_the_reason_the_model_gave():
    """A refusal is an answer, and discarding its reason discards the run."""
    reply = json.loads(_RECORDED_RESPONSE.read_text())
    reply["choices"][0]["message"]["refusal"] = "I will not assess this."

    with pytest.raises(ModelRefusedError) as caught:
        extract_text(reply)
    assert "I will not assess this." in str(caught.value)


def test_an_empty_message_is_a_failure_not_an_empty_review():
    reply = json.loads(_RECORDED_RESPONSE.read_text())
    reply["choices"][0]["message"]["content"] = "   "

    with pytest.raises(ValueError):
        extract_text(reply)


def test_truncation_is_checked_before_the_text_is_returned():
    """Order matters: a truncated reply still carries text.

    Returning it would launder a known, named fault into a generic parse
    failure one layer up, which is the defect this whole class exists to stop.
    """
    reply = json.loads(_RECORDED_RESPONSE.read_text())
    assert reply["choices"][0]["message"]["content"].strip()  # there IS text
    reply["choices"][0]["finish_reason"] = "length"

    with pytest.raises(ModelOutputTruncatedError):
        extract_text(reply)
