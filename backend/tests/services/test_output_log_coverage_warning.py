"""``output_log_not_fully_read`` is built from what the readers reported, what is stored, and what earlier logs left."""

from __future__ import annotations

import pytest
from tckdb_schemas.deposit_warning_messages import render_message

from app.db.models.common import CalculationType
from app.services.artifact_storage import OUTPUT_LOG_SIGNATURES
from app.services.ess_software_detection import detect_software_from_text
from app.services.output_log_coverage import (
    W_OUTPUT_LOG_NOT_FULLY_READ,
    EarlierLogs,
    applicable_reads,
    output_log_coverage_warning,
    program_of,
)

ALWAYS = ["charge_multiplicity", "level_of_theory_check", "program_version", "settings"]


def _warning(calculation_type=CalculationType.opt, **kwargs):
    kwargs.setdefault("has_sp_energy", False)
    return output_log_coverage_warning(calculation_type, **kwargs)


@pytest.mark.parametrize(
    ("calculation_type", "has_sp_energy", "extra"),
    [
        (CalculationType.sp, True, {"single_point_energy"}),
        (CalculationType.sp, False, set()),
        (CalculationType.opt, True, {"input_geometry"}),
        (CalculationType.freq, False, {"hessian"}),
        (CalculationType.scan, False, set()),
    ],
)
def test_applicable_reads_follow_the_calculation_type(calculation_type, has_sp_energy, extra) -> None:
    assert applicable_reads(calculation_type, has_sp_energy=has_sp_energy) == set(ALWAYS) | extra


@pytest.mark.parametrize("program", sorted(set(OUTPUT_LOG_SIGNATURES) - {"xtb"}))
def test_a_log_without_a_banner_is_named_by_the_signature_it_was_accepted_on(program) -> None:
    log = b"header\n" + OUTPUT_LOG_SIGNATURES[program] + b"\n"
    assert program_of(log) == program


def test_a_detected_banner_names_the_program_before_any_signature() -> None:
    log = b"   * xtb version 6.7.1 (edcfbbe)\n   normal termination of xtb, see also Q-Chem\n"
    assert detect_software_from_text(log.decode()) == "xtb"
    assert program_of(log) == "xtb"
    assert program_of(b"no program here\n") is None


def test_nothing_reported_read_names_everything_that_applies() -> None:
    warning = _warning(CalculationType.freq, programs={"nwchem"}, read=set())
    assert warning.code == W_OUTPUT_LOG_NOT_FULLY_READ
    assert warning.context == {"program": "nwchem", "not_read": sorted([*ALWAYS, "hessian"])}
    assert warning.message == render_message(warning.code, warning.context)


def test_everything_read_or_stored_earns_no_warning() -> None:
    read = {"charge_multiplicity", "program_version", "level_of_theory_check", "input_geometry"}
    assert _warning(programs={"gaussian"}, read=read, stored={"settings"}) is None
    assert _warning(programs={"gaussian"}, read=read - {"input_geometry"}, stored={"settings"}).context == {
        "program": "gaussian",
        "not_read": ["input_geometry"],
    }


def test_a_part_the_calculation_already_holds_is_not_named() -> None:
    read = {"charge_multiplicity", "program_version", "level_of_theory_check"}
    assert _warning(programs={"gaussian"}, read=read, stored={"settings"}, not_applicable={"input_geometry"}) is None


def test_a_part_a_reader_warned_about_itself_is_not_named_again() -> None:
    read = {"charge_multiplicity", "program_version", "level_of_theory_check"}
    kwargs = {"programs": {"gaussian"}, "read": read, "stored": {"settings"}}
    assert _warning(CalculationType.freq, **kwargs).context == {"program": "gaussian", "not_read": ["hessian"]}
    assert _warning(CalculationType.freq, **kwargs, reported={"hessian"}) is None


def test_a_reported_read_counts_only_where_the_programs_row_allows_it() -> None:
    warning = _warning(programs={"psi4"}, read={"charge_multiplicity", "program_version"})
    assert warning.context == {
        "program": "psi4",
        "not_read": ["input_geometry", "level_of_theory_check", "program_version", "settings"],
    }


def test_logs_of_two_programs_count_together() -> None:
    warning = _warning(programs={"psi4", "xtb"}, read={"charge_multiplicity", "program_version"})
    assert warning.context == {
        "program": "psi4+xtb",
        "not_read": ["input_geometry", "level_of_theory_check", "settings"],
    }


def test_earlier_logs_count_with_the_new_ones() -> None:
    earlier = EarlierLogs(frozenset({"nwchem"}), frozenset([*ALWAYS, "input_geometry"]))
    warning = _warning(programs={"psi4"}, read={"charge_multiplicity"}, earlier=earlier)
    assert warning.context == {
        "program": "nwchem+psi4",
        "not_read": ["input_geometry", "level_of_theory_check", "program_version", "settings"],
    }
    # What an earlier log yielded stays read when a later log yields less.
    earlier = EarlierLogs(frozenset({"molpro"}), frozenset({"level_of_theory_check"}))
    assert _warning(programs={"nwchem"}, read=set(), earlier=earlier).context == {
        "program": "molpro+nwchem",
        "not_read": ["level_of_theory_check"],
    }
    # Earlier logs that left nothing unread: nothing is unread now.
    assert _warning(programs={"nwchem"}, read=set(), earlier=EarlierLogs(frozenset(), frozenset())) is None


def test_a_batch_without_an_output_log_rejudges_what_is_stored() -> None:
    earlier = EarlierLogs(frozenset({"orca"}), frozenset({"hessian"}))
    assert _warning(CalculationType.freq, programs=set(), read=set(), earlier=earlier).context == {
        "program": "orca",
        "not_read": ["hessian"],
    }
    assert _warning(CalculationType.freq, programs=set(), read=set(), stored={"hessian"}, earlier=earlier) is None
    assert _warning(CalculationType.freq, programs=set(), read=set()) is None


def test_the_sentence_lists_what_was_not_read() -> None:
    message = render_message(
        W_OUTPUT_LOG_NOT_FULLY_READ, {"program": "molpro", "not_read": ["level_of_theory_check", "single_point_energy"]}
    )
    assert message == (
        "The Molpro output file was stored and checksummed, but TCKDB did not read the single-point energy and the "
        "level of theory from it, so what was deposited for these was not checked against the file and nothing was "
        "filled in from it."
    )
    message = render_message(W_OUTPUT_LOG_NOT_FULLY_READ, {"program": "psi4+xtb", "not_read": ["settings"]})
    assert message == (
        "The Psi4 and xtb output files were stored and checksummed, but TCKDB did not read the calculation settings "
        "from any of them, so what was deposited for these was not checked against the files and nothing was filled "
        "in from them."
    )
