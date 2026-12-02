"""The table of what is read from each program's output log agrees with the readers, and the warning is built from it."""

from __future__ import annotations

import typing
from pathlib import Path

import pytest
from tckdb_schemas.deposit_warning_messages import OUTPUT_LOG_NOT_READ, OUTPUT_LOG_PROGRAMS, render_message

from app.db.models.common import ArtifactKind, CalculationType
from app.parser_registry import OUTPUT_LOG_READ_BY_PROGRAM, OUTPUT_LOG_READS
from app.services import (
    calculation_parameter_extraction,
    charge_multiplicity_reconciliation,
    gaussian_parameter_parser,
    hessian_parsing,
    molpro_parameter_parser,
    orca_parameter_parser,
)
from app.services.artifact_storage import OUTPUT_LOG_SIGNATURES
from app.services.ess_software_detection import SoftwareName, detect_software_from_text
from app.services.input_geometry_extraction import extract_input_geometry
from app.services.output_log_coverage import (
    W_OUTPUT_LOG_NOT_FULLY_READ,
    applicable_reads,
    output_log_coverage_warning,
)
from app.services.software_banner_extraction import VERSION_PARSERS
from app.services.sp_energy_reconciliation import parse_sp_energy_from_log

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
DETECTED = typing.get_args(SoftwareName)
BANNER = {
    "gaussian": " Entering Gaussian System, Link 0=g16\n",
    "orca": "                 * O   R   C   A *\n",
    "molpro": " ***  PROGRAM SYSTEM MOLPRO  ***\n",
    "psi4": "    Psi4 started on: Monday\n",
    "xtb": "   * xtb version 6.7.1 (edcfbbe)\n",
}


def _programs_reading(token: str) -> set[str]:
    return {program for program, reads in OUTPUT_LOG_READ_BY_PROGRAM.items() if token in reads}


def test_every_accepted_program_has_a_row_and_a_display_name() -> None:
    assert set(OUTPUT_LOG_READ_BY_PROGRAM) == set(OUTPUT_LOG_SIGNATURES)
    assert set(OUTPUT_LOG_PROGRAMS) == set(OUTPUT_LOG_SIGNATURES)
    assert set(DETECTED) <= set(OUTPUT_LOG_READ_BY_PROGRAM)
    assert set(OUTPUT_LOG_NOT_READ) == set(OUTPUT_LOG_READS)
    assert all(reads <= set(OUTPUT_LOG_READS) for reads in OUTPUT_LOG_READ_BY_PROGRAM.values())


def test_a_program_added_to_the_accepted_list_without_a_row_is_caught(monkeypatch) -> None:
    monkeypatch.setitem(OUTPUT_LOG_SIGNATURES, "newprogram", b"NEW PROGRAM")
    with pytest.raises(AssertionError):
        test_every_accepted_program_has_a_row_and_a_display_name()


def test_banners_are_detected_as_their_program() -> None:
    assert set(BANNER) == set(DETECTED)
    assert {program: detect_software_from_text(text) for program, text in BANNER.items()} == {p: p for p in BANNER}


def test_a_program_no_reader_dispatches_on_reads_nothing() -> None:
    assert all(not reads for program, reads in OUTPUT_LOG_READ_BY_PROGRAM.items() if program not in DETECTED)


def test_settings_row_matches_the_parameter_parser_dispatch() -> None:
    wired = set()
    for program in DETECTED:
        try:
            calculation_parameter_extraction._run_parser(program, BANNER[program])
        except calculation_parameter_extraction.ParameterExtractionError as exc:
            if "No parameter parser is wired" in str(exc):
                continue
        wired.add(program)
    assert wired == _programs_reading("settings")


def test_single_point_energy_row_matches_the_energy_dispatch(monkeypatch) -> None:
    for module in (gaussian_parameter_parser, orca_parameter_parser, molpro_parameter_parser):
        monkeypatch.setattr(module, "parse_sp_energy", lambda text: -1.0)
    wired = {program for program in DETECTED if parse_sp_energy_from_log(BANNER[program]) == -1.0}
    assert wired == _programs_reading("single_point_energy")


def test_charge_multiplicity_row_matches_the_dispatch(monkeypatch) -> None:
    for name in ("_parse_gaussian", "_parse_orca", "_parse_molpro", "_parse_psi4"):
        monkeypatch.setattr(charge_multiplicity_reconciliation, name, lambda text: (0, 1))
    wired = {
        program
        for program in DETECTED
        if charge_multiplicity_reconciliation.parse_charge_multiplicity_from_log(BANNER[program]) is not None
    }
    assert wired == _programs_reading("charge_multiplicity")


def test_program_version_row_matches_the_banner_parsers() -> None:
    assert set(VERSION_PARSERS) == _programs_reading("program_version")


def test_input_geometry_row_matches_the_log_geometry_dispatch() -> None:
    wired = {
        program
        for program in DETECTED
        if "no output-log geometry parser wired"
        not in (
            extract_input_geometry(software=program, artifact_kind=ArtifactKind.output_log, text=BANNER[program]).reason
            or ""
        )
    }
    assert wired == _programs_reading("input_geometry")


def test_hessian_row_matches_the_hessian_dispatch(monkeypatch) -> None:
    for module in (gaussian_parameter_parser, molpro_parameter_parser):
        monkeypatch.setattr(module, "parse_hessian", lambda text: (1, [0.0] * 6))
    wired = {
        program
        for program in DETECTED
        if hessian_parsing.parse_hessian_from_artifact(BANNER[program], from_hess_file=False) is not None
    }
    # ORCA's matrix is read from its .hess file, never from the log.
    assert wired | {"orca"} == _programs_reading("hessian")


def test_level_of_theory_check_is_gated_by_the_table() -> None:
    import inspect

    source = inspect.getsource(calculation_parameter_extraction.extract_and_store_calculation_parameters)
    assert '"level_of_theory_check" in OUTPUT_LOG_READ_BY_PROGRAM.get(software, ())' in source
    assert _programs_reading("level_of_theory_check") == {"gaussian", "orca"}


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
    always = {"settings", "charge_multiplicity", "program_version", "level_of_theory_check"}
    assert applicable_reads(calculation_type, has_sp_energy=has_sp_energy) == always | extra


@pytest.mark.parametrize("program", sorted(set(OUTPUT_LOG_SIGNATURES) - set(DETECTED)))
def test_recognised_only_programs_name_everything_applicable(program) -> None:
    log = b"header\n" + OUTPUT_LOG_SIGNATURES[program] + b"\n"
    warning = output_log_coverage_warning(CalculationType.freq, has_sp_energy=False, logs=[log])
    assert warning.code == W_OUTPUT_LOG_NOT_FULLY_READ
    assert warning.context == {
        "program": program,
        "not_read": sorted(applicable_reads(CalculationType.freq, has_sp_energy=False)),
    }
    assert warning.message == render_message(warning.code, warning.context)
    assert OUTPUT_LOG_PROGRAMS[program] in warning.message


def test_a_log_accepted_on_its_signature_alone_is_read_by_no_reader() -> None:
    log = b"    Psi4: An Open-Source Quantum Chemistry Package\n"
    assert detect_software_from_text(log.decode()) is None
    warning = output_log_coverage_warning(CalculationType.opt, has_sp_energy=False, logs=[log])
    assert warning.context["program"] == "psi4"
    assert "charge_multiplicity" in warning.context["not_read"]


@pytest.mark.parametrize(
    ("fixture", "calculation_type"),
    [
        ("gaussian/sp_ub3lyp_g16.log", CalculationType.sp),
        ("gaussian/opt_g09.log", CalculationType.opt),
        ("gaussian/freq_g09.log", CalculationType.freq),
        ("orca/sp_dlpno_ccsdt_orca.out", CalculationType.sp),
        ("orca/opt_orca.out", CalculationType.opt),
    ],
)
def test_fully_read_logs_earn_no_warning(fixture, calculation_type) -> None:
    log = (FIXTURES / fixture).read_bytes()
    assert output_log_coverage_warning(calculation_type, has_sp_energy=True, logs=[log]) is None


def test_a_log_whose_energy_the_parser_declines_names_the_energy() -> None:
    log = BANNER["gaussian"].encode()
    warning = output_log_coverage_warning(CalculationType.sp, has_sp_energy=True, logs=[log])
    assert warning.context == {"program": "gaussian", "not_read": ["single_point_energy"]}


def test_logs_of_two_programs_count_together() -> None:
    logs = [BANNER["psi4"].encode(), BANNER["xtb"].encode()]
    warning = output_log_coverage_warning(CalculationType.opt, has_sp_energy=False, logs=logs)
    assert warning.context == {
        "program": "psi4+xtb",
        "not_read": ["input_geometry", "level_of_theory_check", "settings"],
    }
    assert "The Psi4 and xtb output files were stored" in warning.message


def test_the_sentence_lists_what_was_not_read() -> None:
    message = render_message(
        W_OUTPUT_LOG_NOT_FULLY_READ, {"program": "molpro", "not_read": ["level_of_theory_check", "single_point_energy"]}
    )
    assert message == (
        "The Molpro output file was stored and checksummed, but TCKDB did not read the single-point energy and the "
        "level of theory from it, so what was deposited for these was not checked against the file and nothing was "
        "filled in from it."
    )
