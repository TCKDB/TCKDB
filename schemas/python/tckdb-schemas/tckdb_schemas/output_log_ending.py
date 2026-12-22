"""Whether an output log ends the way its program ends one, so a producer can check a file before sending it.

:func:`judge_output_log_ending` reads bytes and returns the program and a verdict. It is advisory: a failed or
unfinished calculation may be deposited on purpose.

``complete``
    The program's own success ending is the last ending near the end of the file.
``failed``
    The program's own failure ending is the last one.
``cut_off``
    Neither is there, or a further job was started after the last one and did not end. A run that stopped without
    printing an ending line reads the same way.
``not_judged``
    No ending of this program is known to TCKDB (PySCF, NWChem, Turbomole, CFOUR, the ``g98.out`` file xtb writes),
    the bytes carry no program banner, or a Psi4 log has no ending to read. Only the ``psi4`` command-line driver
    prints one: a run through the Python API finishes without it, so a Psi4 log is never reported cut off.

Only the last :data:`OUTPUT_LOG_ENDING_WINDOW` bytes are searched for an ending. In real logs a success ending
stands up to about 700 bytes before the end of the file (xtb prints a timing table after it, Q-Chem clean-up prints
one ``rm -rf`` line per process, so it grows with the core count) and a failure ending up to about 350 bytes. The
window leaves room for scheduler text and for clean-up on many cores. A window that wide could reach back to an
earlier job's ending, so a job started after the last ending makes the file cut off.

One limit: a log of several jobs cut exactly after one job's ending, before the next one prints anything, reads as
complete. Q-Chem is the exception, because it numbers its jobs (``Running Job 1 of 2``).
"""

from __future__ import annotations

import re
from enum import Enum
from typing import NamedTuple

from tckdb_schemas.ess_software_detection import detect_software_from_text
from tckdb_schemas.output_log_signature import output_log_program

#: How many trailing bytes are searched for an ending.
OUTPUT_LOG_ENDING_WINDOW = 64 * 1024


class OutputLogVerdict(str, Enum):
    """What the end of an output log says about the run."""

    complete = "complete"
    failed = "failed"
    cut_off = "cut_off"
    not_judged = "not_judged"


class OutputLogEnding(NamedTuple):
    """The program of a log (``None`` without a banner) and the verdict on its ending."""

    program: str | None
    verdict: OutputLogVerdict


class _Markers(NamedTuple):
    success: re.Pattern[bytes]
    failure: re.Pattern[bytes]
    #: A line that a job prints when it starts.
    start: re.Pattern[bytes] | None = None


def _lines(pattern: bytes, flags: int = 0) -> re.Pattern[bytes]:
    """A pattern anchored to the start of a line, so that an echoed input or a title cannot match mid-line."""
    return re.compile(rb"^(?:" + pattern + rb")", re.MULTILINE | flags)


_MARKERS: dict[str, _Markers] = {
    "gaussian": _Markers(
        success=_lines(rb"[ \t]*Normal termination of Gaussian"),
        failure=_lines(rb"[ \t]*Error termination"),
        # A composite method starts its next internal job with ``(Enter`` straight after ``Normal termination``.
        start=_lines(
            rb"[ \t]*(?:Entering Gaussian System|Initial command:|Entering Link 1|Link1:  Proceeding|"
            rb"\(Enter |Leave Link)"
        ),
    ),
    "orca": _Markers(
        success=_lines(rb"[ \t*-]*ORCA TERMINATED NORMALLY"),
        # Some failures print only ``aborting the run``. A line that starts with ``|`` is ORCA's echo of the input.
        failure=_lines(
            rb"[ \t*-]*ORCA finished by error termination|(?!\|)[^\n]*?[Aa]borting the run[ \t.]*\r?$"
        ),
        start=_lines(rb"[ \t]*\*[ \t]*O   R   C   A[ \t]*\*"),
    ),
    "qchem": _Markers(
        success=_lines(rb"[ \t*]*Thank you very much for using Q-Chem"),
        failure=_lines(rb"[ \t]*Q-Chem fatal error"),
        start=_lines(rb"Running Job \d+ of \d+|[ \t]*Welcome to Q-Chem"),
    ),
    "molpro": _Markers(
        # Older versions end with ``Variable memory released`` alone.
        success=_lines(rb"[ \t]*(?:Molpro calculation terminated|Variable memory released)"),
        failure=_lines(rb"[ \t]*(?:GLOBAL ERROR|\? The problem occurs in)"),
        start=_lines(rb"[ \t*]*PROGRAM SYSTEM MOLPRO"),
    ),
    "terachem": _Markers(
        success=_lines(rb"[ \t]*Job finished:"),
        failure=_lines(rb"[ \t]*Job terminated:"),
        start=_lines(rb"[ \t]*\*[ \t]*TeraChem v"),
    ),
    "psi4": _Markers(
        success=_lines(rb"[ \t]*\*\*\* Psi4 exiting successfully"),
        failure=_lines(rb"[ \t]*\*\*\* Psi4 encountered an error"),
        start=_lines(rb"[ \t]*Psi4 started on:"),
    ),
    "xtb": _Markers(
        success=_lines(rb"[ \t]*\* finished run on"),
        failure=_lines(rb"[ \t]*abnormal termination of xtb"),
        start=_lines(rb"[ \t]*\* xtb version"),
    ),
}

_QCHEM_JOB = re.compile(rb"Running Job (\d+) of (\d+)")


def _program_of(content: bytes) -> str | None:
    if output_log_program(content) is None:
        return None
    # The detector orders the banners, so a log that names another program is not taken for it, and xtb's
    # ``g98.out``, which opens with a Gaussian header, is read as xtb.
    detected = detect_software_from_text(content[:8000].decode("utf-8", errors="replace"))
    return detected or output_log_program(content)


def _last(pattern: re.Pattern[bytes], content: bytes, start: int) -> int:
    """Where the last match of ``pattern`` at or after ``start`` begins; ``-1`` when there is none."""
    position = -1
    for match in pattern.finditer(content, start):
        position = match.start()
    return position


def _qchem_jobs_left(content: bytes) -> bool:
    """Whether the last ``Running Job n of m`` line of the file, however far back, has ``n < m``."""
    end = len(content)
    while (at := content.rfind(b"Running Job ", 0, end)) >= 0:
        if at == 0 or content[at - 1 : at] == b"\n":
            match = _QCHEM_JOB.match(content, at)
            if match is not None:
                return int(match.group(1)[:9]) < int(match.group(2)[:9])
        end = at
    return False


def judge_output_log_ending(content: bytes) -> OutputLogEnding:
    """The program of the output log ``content`` and what the end of the file says about the run. Never raises."""
    program = _program_of(content)
    markers = _MARKERS.get(program or "")
    if markers is None or (program == "xtb" and b"frequency output generated by the xtb code" in content[:8000]):
        return OutputLogEnding(program, OutputLogVerdict.not_judged)
    window = max(0, len(content) - OUTPUT_LOG_ENDING_WINDOW)
    success = _last(markers.success, content, window)
    failure = _last(markers.failure, content, window)
    ending = max(success, failure)
    if ending < 0 or (markers.start is not None and markers.start.search(content, ending) is not None):
        # A Psi4 run through the Python API prints no ending, so its absence says nothing.
        verdict = OutputLogVerdict.not_judged if program == "psi4" else OutputLogVerdict.cut_off
        return OutputLogEnding(program, verdict)
    if failure > success:
        return OutputLogEnding(program, OutputLogVerdict.failed)
    if program == "qchem" and _qchem_jobs_left(content):
        return OutputLogEnding(program, OutputLogVerdict.cut_off)
    return OutputLogEnding(program, OutputLogVerdict.complete)


__all__ = ["OUTPUT_LOG_ENDING_WINDOW", "OutputLogEnding", "OutputLogVerdict", "judge_output_log_ending"]
