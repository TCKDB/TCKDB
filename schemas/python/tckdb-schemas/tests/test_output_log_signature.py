"""The output-log check producers run before sending a file as ``output_log``."""

from __future__ import annotations

import pytest

from tckdb_schemas.deposit_warning_messages import OUTPUT_LOG_PROGRAMS, render_message
from tckdb_schemas.output_log_signature import (
    OUTPUT_LOG_SIGNATURE_WINDOW,
    OUTPUT_LOG_SIGNATURES,
    output_log_program,
)

PYSCF_BANNER = (
    b"System: uname_result(system='Linux', node='<host>', release='<kernel>', machine='x86_64')  Threads 2\n"
    b"Python 3.11.15 | packaged by conda-forge | (main) [GCC 14.3.0]\n"
    b"numpy 2.4.6  scipy 1.17.1  h5py 3.16.0\n"
    b"Date: Tue Dec 15 16:39:43 2026\n"
    b"PySCF version 2.13.1\n"
    b"PySCF path  <pyscf_env>/lib/python3.11/site-packages/pyscf\n"
)

TERACHEM_BANNER = (
    b"Startfile from command line: input.in\n\n"
    b"       ***********************************************************\n"
    b"       *                    TeraChem v1.9-2018.07-dev            *\n"
    b"       *                 Hg Version: 83b657a651d5                *\n"
    b"       ***********************************************************\n"
)

TRACEBACK = (
    b"Traceback (most recent call last):\n"
    b'  File "<pyscf_env>/lib/python3.11/site-packages/pyscf/gto/mole.py", line 2557, in build\n'
    b"pyscf.lib.exceptions.BasisNotFoundError: Unknown basis format or basis name\n"
)


def test_the_window_is_four_kilobytes() -> None:
    assert OUTPUT_LOG_SIGNATURE_WINDOW == 4096


def test_the_table_keeps_its_order_with_terachem_last() -> None:
    assert list(OUTPUT_LOG_SIGNATURES) == [
        "gaussian",
        "orca",
        "qchem",
        "molpro",
        "psi4",
        "nwchem",
        "turbomole",
        "cfour",
        "xtb",
        "pyscf",
        "terachem",
    ]
    assert OUTPUT_LOG_SIGNATURES["pyscf"] == b"PySCF version"
    assert OUTPUT_LOG_SIGNATURES["terachem"] == b"TeraChem v"


@pytest.mark.parametrize("program", sorted(set(OUTPUT_LOG_SIGNATURES) - {"pyscf"}))
def test_each_program_is_recognised_by_its_signature(program) -> None:
    assert output_log_program(b"header\n" + OUTPUT_LOG_SIGNATURES[program] + b"\n") == program


def test_a_pyscf_banner_is_recognised() -> None:
    assert output_log_program(PYSCF_BANNER) == "pyscf"


def test_a_terachem_banner_is_recognised() -> None:
    assert output_log_program(TERACHEM_BANNER) == "terachem"


def test_the_terachem_match_is_case_sensitive() -> None:
    assert output_log_program(b"terachem v1.9-2018.07-dev\n") is None


def test_a_traceback_that_names_pyscf_files_is_not_a_log() -> None:
    assert output_log_program(TRACEBACK) is None


def test_the_match_is_case_sensitive() -> None:
    assert output_log_program(b"pyscf version 2.13.1\n") is None


def test_a_banner_past_the_window_is_not_seen() -> None:
    padding = b"x" * OUTPUT_LOG_SIGNATURE_WINDOW
    assert output_log_program(padding + PYSCF_BANNER) is None
    assert output_log_program(padding[: OUTPUT_LOG_SIGNATURE_WINDOW - len(b"PySCF version")] + b"PySCF version") == "pyscf"


def test_an_empty_file_is_not_a_log() -> None:
    assert output_log_program(b"") is None


def test_the_first_entry_in_table_order_wins(monkeypatch) -> None:
    both = b"PySCF version 2.13.1\nEntering Gaussian System\n"
    assert output_log_program(both) == "gaussian"
    monkeypatch.setattr(
        "tckdb_schemas.output_log_signature.OUTPUT_LOG_SIGNATURES", {"pyscf": b"PySCF version", "gaussian": b"Entering Gaussian System"}
    )
    assert output_log_program(both) == "pyscf"


def test_every_accepted_program_has_a_display_name() -> None:
    assert set(OUTPUT_LOG_SIGNATURES) == set(OUTPUT_LOG_PROGRAMS)


def test_a_pyscf_log_without_a_reader_has_a_sentence_naming_pyscf() -> None:
    message = render_message("output_log_not_fully_read", {"program": "pyscf", "not_read": ["settings"]})
    assert "PySCF" in message
    assert "calculation settings" in message


def test_a_terachem_log_without_a_reader_has_a_sentence_naming_terachem() -> None:
    message = render_message("output_log_not_fully_read", {"program": "terachem", "not_read": ["settings"]})
    assert "TeraChem" in message
    assert "calculation settings" in message
