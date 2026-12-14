"""The sentence for a declared spin treatment that disagrees with the SCF reference of an uploaded deck or log."""

from __future__ import annotations

from tckdb_schemas.deposit_warning_messages import context_problems, render_message

CODE = "level_of_theory_disagrees_with_artifact"
CONTEXT = {
    "component": "spin_treatment",
    "software": "molpro",
    "observed_in": "output_log",
    "depositor_supplied": {"declared_value": "unrestricted", "observed_value": "restricted,restricted_open"},
}


def test_the_spin_treatment_sentence_names_the_component() -> None:
    message = render_message(CODE, CONTEXT)
    assert "spin treatment" in message
    assert "unrestricted" not in message


def test_the_spin_treatment_context_is_accepted() -> None:
    assert context_problems(CODE, CONTEXT) == []


def test_an_unknown_component_is_still_refused() -> None:
    assert context_problems(CODE, {**CONTEXT, "component": "not_a_component"}) != []
