"""``judge_output_log_ending`` on synthetic logs: what each program prints at its end, and what it does not."""

from __future__ import annotations

import time

import pytest

from tckdb_schemas.output_log_ending import OUTPUT_LOG_ENDING_WINDOW, OutputLogVerdict, judge_output_log_ending

COMPLETE, FAILED, CUT, NOT_JUDGED = (
    OutputLogVerdict.complete,
    OutputLogVerdict.failed,
    OutputLogVerdict.cut_off,
    OutputLogVerdict.not_judged,
)

#: program -> (banner, success line, failure line or None)
PROGRAMS = {
    "gaussian": (
        b" Entering Gaussian System, Link 0=g16\n",
        b" Normal termination of Gaussian 16 at Mon Jan  1 00:00:00 2024.\n",
        b" Error termination via Lnk1e in /g16/l502.exe at Mon Jan  1 00:00:00 2024.\n",
    ),
    "orca": (
        b"                                 * O   R   C   A *\n",
        b"                             ****ORCA TERMINATED NORMALLY****\n",
        b"ORCA finished by error termination in SCF\n",
    ),
    "qchem": (
        b"                  Welcome to Q-Chem\n",
        b"        *  Thank you very much for using Q-Chem.  Have a nice day.  *\n",
        b" Q-Chem fatal error occurred in module libgen/rem.C, line 1:\n",
    ),
    "molpro": (
        b"                                         ***  PROGRAM SYSTEM MOLPRO  ***\n",
        b" Molpro calculation terminated\n",
        b" GLOBAL ERROR fehler on processor   0\n",
    ),
    "terachem": (
        b"       *                    TeraChem v1.9-2018.07-dev            *\n",
        b" Job finished: Sun Oct 20 14:09:15 2019\n",
        b" Job terminated: Sun Oct 27 10:22:55 2019\n",
    ),
    "psi4": (
        b"              Psi4: An Open-Source Ab Initio Electronic Structure Package\n",
        b"*** Psi4 exiting successfully. Buy a developer a beer!\n",
        b"*** Psi4 encountered an error. Buy a developer more coffee!\n",
    ),
    "xtb": (
        b"   * xtb version 6.7.1 (edcfbbe)\n",
        b" * finished run on 2026/10/26 at 13:16:28.298\n",
        b"abnormal termination of xtb\n",
    ),
}
BODY = b" some text of the calculation\n" * 50
#: The verdict on a log with neither ending. Only the ``psi4`` command prints one, so Psi4 is not judged without.
NO_ENDING = {**dict.fromkeys(PROGRAMS, CUT), "psi4": NOT_JUDGED}


@pytest.mark.parametrize("program", sorted(PROGRAMS))
def test_success_failure_and_missing_endings(program):
    banner, ok, bad = PROGRAMS[program]
    assert judge_output_log_ending(banner + BODY + ok) == (program, COMPLETE)
    assert judge_output_log_ending(banner + BODY + bad) == (program, FAILED)
    assert judge_output_log_ending(banner + BODY) == (program, NO_ENDING[program])


@pytest.mark.parametrize("program", sorted(PROGRAMS))
def test_cut_a_few_bytes_into_the_ending_line(program):
    banner, ok, _ = PROGRAMS[program]
    head = banner + BODY
    for extra in (0, 1, 5, 12):
        assert judge_output_log_ending(head + ok[:extra]) == (program, NO_ENDING[program]), extra


@pytest.mark.parametrize("program", sorted(PROGRAMS))
def test_trailing_scheduler_text_of_several_kilobytes_is_not_a_cut(program):
    banner, ok, _ = PROGRAMS[program]
    trailer = b"rm -rf /scratch/user/job.1\n" * 400
    assert len(trailer) > 10_000
    assert judge_output_log_ending(banner + BODY + ok + trailer) == (program, COMPLETE)


@pytest.mark.parametrize("program", sorted(PROGRAMS))
def test_the_last_ending_decides(program):
    banner, ok, bad = PROGRAMS[program]
    assert judge_output_log_ending(banner + bad + BODY + ok).verdict == COMPLETE
    assert judge_output_log_ending(banner + ok + BODY + bad).verdict == FAILED


@pytest.mark.parametrize("program", sorted(PROGRAMS))
def test_crlf_line_endings(program):
    banner, ok, bad = PROGRAMS[program]
    assert judge_output_log_ending((banner + BODY + ok).replace(b"\n", b"\r\n")).verdict == COMPLETE
    assert judge_output_log_ending((banner + BODY + bad).replace(b"\n", b"\r\n")).verdict == FAILED


@pytest.mark.parametrize("program", sorted(PROGRAMS))
def test_an_ending_further_from_the_end_than_the_window_is_not_seen(program):
    banner, ok, _ = PROGRAMS[program]
    assert judge_output_log_ending(banner + ok + b"x\n" * OUTPUT_LOG_ENDING_WINDOW).verdict == NO_ENDING[program]


@pytest.mark.parametrize(
    "program,start",
    [
        ("gaussian", b" Entering Gaussian System, Link 0=g16\n"),
        ("gaussian", b" Initial command:\n"),
        ("gaussian", b" Entering Link 1 = /g16/l1.exe PID=     1.\n"),
        ("gaussian", b" Link1:  Proceeding to internal job step number  2.\n"),
        ("gaussian", b" (Enter /g16/l1.exe)\n"),
        ("gaussian", b" Leave Link    1 at Mon Jan  1 00:00:00 2024, MaxMem=  1 cpu:  0.1\n"),
        ("qchem", b"Running Job 2 of 2 co.in\n"),
        ("qchem", b"                  Welcome to Q-Chem\n"),
        ("orca", b"                                 * O   R   C   A *\n"),
        ("molpro", b"                                         ***  PROGRAM SYSTEM MOLPRO  ***\n"),
    ],
)
def test_a_job_started_after_the_last_ending_and_not_ended_is_cut_off(program, start):
    banner, ok, _ = PROGRAMS[program]
    assert judge_output_log_ending(banner + BODY + ok + start + BODY) == (program, CUT)


def test_a_psi4_job_started_after_the_last_ending_is_not_judged():
    banner, ok, _ = PROGRAMS["psi4"]
    content = banner + BODY + ok + b"    Psi4 started on: Monday\n" + BODY
    assert judge_output_log_ending(content) == ("psi4", NOT_JUDGED)


def test_qchem_cut_at_a_job_boundary_is_cut_off_by_its_job_count():
    banner, ok, _ = PROGRAMS["qchem"]
    first = b"Running Job 1 of 2 co.in\n" + banner + BODY + ok
    assert judge_output_log_ending(first).verdict == CUT
    second = first + b"Running Job 2 of 2 co.in\n" + banner + BODY + ok
    assert judge_output_log_ending(second).verdict == COMPLETE


def test_qchem_job_count_is_read_however_far_from_the_end():
    banner, ok, _ = PROGRAMS["qchem"]
    long_job = b"Running Job 1 of 2 co.in\n" + banner + b"x\n" * (2 * OUTPUT_LOG_ENDING_WINDOW) + ok
    assert judge_output_log_ending(long_job).verdict == CUT


def test_molpro_without_the_terminated_line():
    banner, _, _ = PROGRAMS["molpro"]
    assert judge_output_log_ending(banner + BODY + b" Variable memory released\n").verdict == COMPLETE


def test_molpro_problem_line_is_a_failure():
    banner, _, _ = PROGRAMS["molpro"]
    assert judge_output_log_ending(banner + BODY + b" ? The problem occurs in Binput\n").verdict == FAILED


@pytest.mark.parametrize(
    "line",
    [
        b"[file orca_main/maininp2.cpp, line 2348]:    The basis set was not available - Aborting the run\n",
        b"  .... aborting the run\n",
        b"     Aborting the run ...\n",
    ],
)
def test_orca_aborting_the_run_without_a_termination_line_is_a_failure(line):
    banner, _, _ = PROGRAMS["orca"]
    assert judge_output_log_ending(banner + BODY + line).verdict == FAILED


@pytest.mark.parametrize(
    "line",
    [
        b"|  3> # ORCA TERMINATED NORMALLY\n",
        b"|  3> # aborting the run\n",
        b" the title says ORCA TERMINATED NORMALLY here\n",
    ],
)
def test_a_marker_echoed_or_mid_line_does_not_count(line):
    banner, _, _ = PROGRAMS["orca"]
    assert judge_output_log_ending(banner + BODY + line).verdict == CUT


def test_a_title_that_names_the_ending_is_not_an_ending():
    banner, _, _ = PROGRAMS["gaussian"]
    title = b" title: Normal termination of Gaussian\n"
    assert judge_output_log_ending(banner + title + BODY).verdict == CUT


def test_an_xtb_g98_file_is_xtb_and_not_judged():
    content = (
        b" Entering Gaussian System\n *********\n frequency output generated by the xtb code\n" + BODY
    )
    assert judge_output_log_ending(content) == ("xtb", NOT_JUDGED)


@pytest.mark.parametrize(
    "content,program",
    [
        (b"PySCF version 2.6.0\n", "pyscf"),
        (b" Northwest Computational Chemistry Package (NWChem) 7.0\n", "nwchem"),
        (b" TURBOMOLE rev. V7\n", "turbomole"),
        (b" CFOUR Coupled-Cluster\n", "cfour"),
        (b"", None),
        (b"\x00" * 100, None),
        (b"\xff\xfe\x80 not a log", None),
    ],
)
def test_programs_with_no_known_ending_and_non_logs_are_not_judged(content, program):
    assert judge_output_log_ending(content) == (program, NOT_JUDGED)


@pytest.mark.parametrize("program", sorted(PROGRAMS))
def test_odd_bytes_never_raise(program):
    banner, ok, _ = PROGRAMS[program]
    junk = bytes(range(256)) * 300
    for content in (banner + junk, banner + junk + ok, banner + b"\x00" * 200_000, banner, banner + b"\n" * 100_000):
        assert judge_output_log_ending(content).program is not None


def test_a_64_mib_log_is_judged_quickly():
    banner, ok, _ = PROGRAMS["qchem"]
    content = banner + b" a line of output text here\n" * (64 * 1024 * 1024 // 28) + ok
    start = time.perf_counter()
    assert judge_output_log_ending(content).verdict == COMPLETE
    assert time.perf_counter() - start < 0.5
