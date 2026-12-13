"""The sentence for ``output_log_job_not_bound`` names the cause and advises a deck only where a deck can help."""

from __future__ import annotations

import pytest
from tckdb_schemas.deposit_warning_messages import OUTPUT_LOG_JOB_NOT_BOUND_REASONS, context_problems, render_message

CODE = "output_log_job_not_bound"
REASONS = [
    "no_level_declared",
    "no_job_of_type",
    "level_mismatch",
    "several_jobs_of_type",
    "deck_does_not_tell_jobs_apart",
]


def _message(software: str | None, reason: str | None, calculation_type: str = "irc") -> str:
    context = {"calculation_type": calculation_type}
    if software:
        context["software"] = software
    if reason:
        context["reason"] = reason
    return render_message(CODE, context)


def test_the_reason_set_is_the_five_causes():
    assert sorted(OUTPUT_LOG_JOB_NOT_BOUND_REASONS) == sorted(REASONS)


@pytest.mark.parametrize("software", ["gaussian", "qchem"])
@pytest.mark.parametrize("reason", REASONS)
def test_every_cause_has_its_own_sentence_that_says_no_job_was_matched(software, reason):
    message = _message(software, reason)
    assert "no single job could be matched" in message
    assert "job type" not in message


@pytest.mark.parametrize("reason", REASONS)
def test_the_sentences_of_two_causes_differ(reason):
    others = {_message("gaussian", other) for other in REASONS if other != reason}
    assert _message("gaussian", reason) not in others


@pytest.mark.parametrize(
    ("software", "reason", "advises_the_deck"),
    [
        ("gaussian", "several_jobs_of_type", True),
        ("qchem", "several_jobs_of_type", False),
        ("gaussian", "deck_does_not_tell_jobs_apart", False),
        ("gaussian", "no_job_of_type", False),
        ("gaussian", "level_mismatch", False),
        ("gaussian", "no_level_declared", False),
        ("qchem", "no_job_of_type", False),
        ("qchem", "level_mismatch", False),
        ("molpro", "several_jobs_of_type", False),
    ],
)
def test_the_deck_is_advised_only_where_it_can_break_the_tie(software, reason, advises_the_deck):
    message = _message(software, reason)
    assert ("same request as the log" in message) is advises_the_deck


def test_a_qchem_tie_says_to_deposit_a_log_of_one_job():
    message = _message("qchem", "several_jobs_of_type", "freq")
    assert "input deck" not in message and "holds only this job" in message


def test_a_job_of_no_matching_type_names_the_calculation_type():
    message = _message("qchem", "no_job_of_type", "irc")
    assert "of type irc" in message and " a irc" not in message


def test_a_stored_row_without_a_reason_still_renders_and_gives_no_deck_advice_for_qchem():
    qchem = _message("qchem", None)
    assert "no single job could be matched" in qchem and "input deck" not in qchem
    assert not any(clause.split(":")[0].split(";")[0] in qchem for clause in OUTPUT_LOG_JOB_NOT_BOUND_REASONS.values())
    gaussian = _message("gaussian", None)
    assert "no single job could be matched" in gaussian and "same request as the log" in gaussian
    assert "no single job could be matched" in render_message(CODE, None)


def test_an_unknown_reason_falls_back_to_the_fixed_sentence():
    assert _message("qchem", "something_else") == render_message(CODE, None)


@pytest.mark.parametrize("reason", REASONS)
def test_the_context_walker_accepts_every_reason(reason):
    context = {"software": "gaussian", "reason": reason, "calculation_type": "sp", "depositor_supplied": {"log_sha256": "ab12"}}
    assert context_problems(CODE, context) == []


def test_the_context_walker_rejects_an_unknown_reason():
    context = {"software": "gaussian", "reason": "because", "calculation_type": "sp"}
    assert any("reason" in problem for problem in context_problems(CODE, context))
