"""Parse Q-Chem output logs and input decks: settings, level of theory, energy, geometry and Hessian.

Pure-function parser: takes text, returns structured values. **No DB dependency**; it mirrors
:mod:`app.services.molpro_parameter_parser` and :mod:`app.services.orca_parameter_parser`.

A Q-Chem file holds one or more jobs. A log opens each with ``Welcome to Q-Chem`` (and a ``Running Job N of M`` line
before it); a deck separates jobs with ``@@@``. Every job echoes the deck it ran under ``User input:``, and that echo is
the one place a request is read from. Nothing is read from a file whose jobs the caller has not told apart: a setting
of one job is never a setting of another.

Only what appears in the real logs under ``tests/fixtures/qchem/`` is parsed (Q-Chem 4.2, 4.4, 5.1 and 6.1). A frequency job's
Hessian is its Cartesian block, or the mass-weighted block of a 6.1 ``VIBMAN_PRINT 4`` job un-weighted with the masses it prints.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

from tckdb_schemas.hessian_method_reported import qchem_reported_hessian

from app.chemistry.method_families import MethodFamily, classify_method
from app.parser_registry import PARSERS
from app.services.hessian_parsing import (
    REASON_BLOCK_DIMENSION,
    REASON_BLOCK_UNREADABLE,
    REASON_MASS_ELEMENT_MISMATCH,
    REASON_MASSES_MISSING,
    REASON_NO_HESSIAN,
)
from app.services.parameter_closed_values import canonical_or_none

PARSER = PARSERS.get("qchem_parameters")

Atom = tuple[str, float, float, float]

# ---------------------------------------------------------------------------
# Jobs and the echoed input
# ---------------------------------------------------------------------------

_WELCOME = re.compile(r"^[ \t]*Welcome to Q-Chem[ \t]*$", re.MULTILINE)
_RUNNING_JOB = re.compile(r"^Running Job \d+ of \d+", re.MULTILINE)
_DECK_SEPARATOR = re.compile(r"^[ \t]*@@@[ \t]*$", re.MULTILINE)
_RULE = re.compile(r"^-{20,}\s*$")


def _normalised(text: str) -> str:
    return text.replace("\r\n", "\n")


def qchem_jobs(text: str) -> list[str]:
    """The job texts of a Q-Chem log (cut at each ``Welcome to Q-Chem``) or deck (cut at each ``@@@``).

    A log's first job also holds the wrapper preamble; a later job starts at its ``Running Job N of M`` line.
    """
    text = _normalised(text)
    starts = [m.start() for m in _WELCOME.finditer(text)]
    if not starts:
        jobs = [part for part in _DECK_SEPARATOR.split(text) if part.strip()]
        return jobs or [text]
    cuts = [0]
    for previous, here in pairwise(starts):
        running = [m.start() for m in _RUNNING_JOB.finditer(text, previous, here)]
        cuts.append(running[-1] if running else here)
    return [text[a:b] for a, b in zip(cuts, [*cuts[1:], len(text)], strict=True)]


def _is_log(job: str) -> bool:
    return _WELCOME.search(job) is not None


def input_echo(job: str) -> list[str]:
    """The input a job ran under: the lines echoed after ``User input:`` of a log, or all lines of a deck job.

    A log whose echo is absent or not closed by its closing rule has no echo.
    """
    lines = _normalised(job).splitlines()
    if not _is_log(job):
        return lines
    for index, line in enumerate(lines):
        if line.strip() == "User input:" and index + 1 < len(lines) and _RULE.match(lines[index + 1]):
            body: list[str] = []
            for following in lines[index + 2 :]:
                if _RULE.match(following):
                    return body
                body.append(following)
            return []
    return []


def _sections(echo: Iterable[str]) -> list[tuple[str, list[str]]]:
    """``(name, lines)`` of every ``$name ... $end`` section of an echoed or written input."""
    sections: list[tuple[str, list[str]]] = []
    name: str | None = None
    body: list[str] = []
    for line in echo:
        stripped = line.strip()
        if stripped.lower() == "$end":
            if name is not None:
                sections.append((name, body))
            name, body = None, []
        elif stripped.startswith("$") and name is None:
            name, body = stripped[1:].split()[0].lower() if stripped[1:].split() else "", []
        elif name is not None:
            body.append(line)
    return sections


_REM_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*(?:=\s*|\s+)(\S+)")


def rem_settings(echo: Iterable[str]) -> dict[str, str]:
    """``{KEY: value}`` of the ``$rem`` section: ``KEY value [comment]`` or ``KEY=value`` per line, ``!`` comments dropped."""
    settings: dict[str, str] = {}
    for name, body in _sections(echo):
        if name != "rem":
            continue
        for raw in body:
            line = raw.split("!", 1)[0].strip()
            match = _REM_LINE.match(line)
            if match:
                settings[match.group(1).upper()] = match.group(2)
    return settings


def _job_rem(job: str) -> dict[str, str]:
    return rem_settings(input_echo(job))


def job_type(job: str) -> str | None:
    """The job's ``JOBTYPE`` in lower case, or ``None`` when its input does not state one."""
    value = _job_rem(job).get("JOBTYPE")
    return value.lower() if value else None


_MOLECULE_HEAD = re.compile(r"^\s*(-?\d+)[\s,]+(\d+)\s*$")


def _molecule_lines(echo: Iterable[str]) -> list[str] | None:
    for name, body in _sections(echo):
        if name == "molecule":
            return [line.strip() for line in body if line.strip()]
    return None


def _job_charge_multiplicity(job: str) -> tuple[int, int] | None:
    lines = _molecule_lines(input_echo(job))
    if not lines:
        return None
    match = _MOLECULE_HEAD.match(lines[0])
    return (int(match.group(1)), int(match.group(2))) if match else None


def parse_all_charge_multiplicity(text: str) -> list[tuple[int, int]]:
    """``(charge, multiplicity)`` the echoed ``$molecule`` of each job states, in job order.

    A job whose molecule is ``read`` states nothing and adds no entry; the ``Z-matrix Print`` a geometry
    optimisation writes after its echo is not an input and is never read.
    """
    found = (_job_charge_multiplicity(job) for job in qchem_jobs(text))
    return [pair for pair in found if pair is not None]


# ---------------------------------------------------------------------------
# Method and basis
# ---------------------------------------------------------------------------


def method_of(rem: dict[str, str]) -> str | None:
    """The method the ``$rem`` names, as written; ``None`` when it does not settle one.

    ``METHOD`` names the method alone. ``EXCHANGE`` names a functional when no correlation is added
    (``CORRELATION NONE`` or absent) and is the Hartree-Fock reference of the ``CORRELATION`` method when it is
    ``HF``. A functional with a separate correlation (``B3LYP`` and ``LYP``) is not settled.
    """
    method, exchange, correlation = rem.get("METHOD"), rem.get("EXCHANGE"), rem.get("CORRELATION")
    if method:
        return None if exchange or correlation else method
    if not exchange:
        return None
    if correlation is None or correlation.upper() == "NONE":
        return exchange
    return correlation if exchange.upper() == "HF" else None


def _job_method_basis(job: str) -> dict | None:
    rem = _job_rem(job)
    method, basis = method_of(rem), rem.get("BASIS")
    if method is None and basis is None:
        return None
    return {"method": method, "methods": [method] if method else [], "basis": basis, "open_shell_variant": None}


def parse_method_basis(text: str) -> dict | None:
    """``{"method", "methods", "basis"}`` of a single-job file; ``None`` for several jobs or none stated."""
    jobs = qchem_jobs(text)
    return _job_method_basis(jobs[0]) if len(jobs) == 1 else None


def parse_method_basis_jobs(text: str) -> list[dict]:
    """``{"methods": [...], "basis": ...}`` of every job that states a method or a basis."""
    found = (_job_method_basis(job) for job in qchem_jobs(text))
    return [{"methods": job["methods"], "basis": job["basis"]} for job in found if job is not None]


# ---------------------------------------------------------------------------
# Settings from the echoed $rem
# ---------------------------------------------------------------------------

#: What names the job, the level or the basis; they are the level of theory and the job type, not settings.
_NOT_SETTINGS = frozenset({"JOBTYPE", "METHOD", "BASIS", "EXCHANGE", "CORRELATION"})

_GRID_BY_CODE = {"1": "sg1", "2": "sg2", "3": "sg3"}
_DISPERSION_BY_VALUE = {"D3_BJ": "d3_bj"}


def _value_type(value: str) -> str:
    if value.lower() in ("true", "false"):
        return "bool"
    if re.fullmatch(r"[+-]?\d+", value):
        return "int"
    if re.fullmatch(r"[+-]?\d*\.\d+(?:[eE][+-]?\d+)?", value):
        return "float"
    return "string"


def _section_of(key: str) -> str:
    if key == "XC_GRID":
        return "grid"
    if key == "DFT_D":
        return "dispersion"
    if key.startswith("SCF_") or key == "MAX_SCF_CYCLES":
        return "scf"
    if key.startswith("GEOM_OPT"):
        return "opt"
    if key.startswith("SYM"):
        return "symmetry"
    return "general"


#: ``SCF_ALGORITHM`` values whose ``SCF_CONVERGENCE`` is the RMS orbital gradient: the direct minimisers and the DIIS
#: hybrids that finish in one. A job on ``DIIS_GDM`` prints ``SCF converges when RMS gradient is below`` (npropyl.out).
_GRADIENT_ALGORITHMS = frozenset({"GDM", "DIIS_GDM", "DM", "DIIS_DM", "RCA"})
#: Values whose ``SCF_CONVERGENCE`` is the DIIS error; an absent ``SCF_ALGORITHM`` is the default ``DIIS``.
_DIIS_ALGORITHMS = frozenset({"DIIS"})


def _scf_convergence_key(rem: dict[str, str]) -> str | None:
    """The canonical key ``SCF_CONVERGENCE`` sets under the job's own ``SCF_ALGORITHM``, or ``None`` when unplaced."""
    algorithm = rem.get("SCF_ALGORITHM", "DIIS").upper()
    if algorithm in _GRADIENT_ALGORITHMS:
        return "scf.tol_orbital_gradient"
    if algorithm in _DIIS_ALGORITHMS:
        return "scf.tol_diis_error"
    return None


def _canonical(key: str, value: str, rem: dict[str, str]) -> tuple[str | None, str | None]:
    """The canonical ``(key, value)`` a ``$rem`` setting stands for, or ``(None, None)``."""
    upper = value.upper()
    if key == "XC_GRID" and value in _GRID_BY_CODE:
        return "grid.quality", _GRID_BY_CODE[value]
    if key == "DFT_D" and upper in _DISPERSION_BY_VALUE:
        return canonical_or_none("dispersion.correction", _DISPERSION_BY_VALUE[upper])
    if key == "MAX_SCF_CYCLES" and value.isdigit():
        return "scf.max_cycles", value
    if key == "GEOM_OPT_MAX_CYCLES" and value.isdigit():
        return "opt.max_cycles", value
    if key == "SYMMETRY" and upper == "FALSE":
        return "symmetry.disabled", "true"
    if key == "SCF_GUESS":
        return "guess.strategy", value.lower()
    if key == "SCF_CONVERGENCE" and re.fullmatch(r"\d{1,2}", value) and int(value) > 0:
        convergence_key = _scf_convergence_key(rem)
        if convergence_key is not None:
            return convergence_key, repr(10.0 ** -int(value))
    return None, None


def _parameter_rows(rem: dict[str, str]) -> list[dict]:
    rows = []
    for key, value in rem.items():
        if key in _NOT_SETTINGS:
            continue
        canonical_key, canonical_value = _canonical(key, value, rem)
        rows.append(
            {
                "raw_key": key,
                "raw_value": value,
                "canonical_key": canonical_key,
                "canonical_value": canonical_value,
                "section": _section_of(key),
                "value_type": _value_type(value),
            }
        )
    return rows


# ---------------------------------------------------------------------------
# Program version
# ---------------------------------------------------------------------------

#: The program's own banner line of each job. The wrapper's ``You are running Q-Chem version`` line can name another
#: release (it is the launcher's) and is not read.
_VERSION = re.compile(r"^[ \t]*Q-Chem (\d+(?:\.\d+)+) for\b", re.MULTILINE)


def parse_software_version(text: str) -> dict | None:
    """``{"name": "qchem", "version": ...}`` when every job's banner names one release; ``None`` otherwise."""
    versions = set(_VERSION.findall(_normalised(text)))
    if len(versions) != 1:
        return None
    return {"name": "qchem", "version": versions.pop(), "build": None, "release_date_raw": None}


# ---------------------------------------------------------------------------
# What the log reports as used
# ---------------------------------------------------------------------------

_SG_GRID = re.compile(r"^[ \t]*Using SG-(\d) standard quadrature grid[ \t]*$", re.MULTILINE)
_SCF_THRESHOLD = re.compile(r"^[ \t]*SCF converges when (.+?) is below (\S+)[ \t]*$", re.MULTILINE)


_REPORTED_SCF_KEYS = {"DIIS error": "scf.tol_diis_error", "RMS gradient": "scf.tol_orbital_gradient"}


def _reported_row(raw_key, raw_value, canonical_key, canonical_value, section, value_type, unit=None) -> dict:
    return {
        "raw_key": raw_key,
        "raw_value": raw_value,
        "canonical_key": canonical_key,
        "canonical_value": canonical_value,
        "section": section,
        "value_type": value_type,
        "unit": unit,
        "statement_kind": "reported",
    }


def _reported_of_job(job: str) -> dict[str, dict]:
    rows: dict[str, dict] = {}
    grids = set(_SG_GRID.findall(job))
    if len(grids) == 1:
        code = grids.pop()
        canonical_key, canonical_value = (
            ("grid.quality", _GRID_BY_CODE[code]) if code in _GRID_BY_CODE else (None, None)
        )
        rows["quadrature grid"] = _reported_row(
            "quadrature grid", f"SG-{code}", canonical_key, canonical_value, "grid", "enum"
        )
    thresholds = set(_SCF_THRESHOLD.findall(job))
    if len(thresholds) == 1:
        statement, value = thresholds.pop()
        canonical_key = _REPORTED_SCF_KEYS.get(statement)
        if canonical_key is not None:
            try:
                number = float(value)
            except ValueError:
                number = None
            if number is not None and math.isfinite(number):
                rows[statement] = _reported_row(statement, value, canonical_key, repr(number), "scf", "float")
    return rows


def parse_reported_parameters(text: str) -> list[dict]:
    """Settings the log prints as the ones the program used: the quadrature grid, the SCF threshold, the Hessian method.

    The grid and the threshold belong to their own job: one a job prints a single value for is reported, and one the
    jobs of the text do not all print identically is not reported at all, never taken from one job for another. The
    Hessian method is read by :func:`tckdb_schemas.hessian_method_reported.qchem_reported_hessian`, the reading upload
    validation uses, so the stored row and the tau basis cannot disagree.
    """
    per_job = [_reported_of_job(job) for job in qchem_jobs(text) if _is_log(job)]
    if not per_job:
        return []
    rows = [row for key, row in per_job[0].items() if all(job.get(key) == row for job in per_job)]
    hessian = qchem_reported_hessian(text)
    if hessian is not None:
        rows.append(
            _reported_row("hessian_method", hessian.header, "freq.hessian_method", hessian.method.value, "freq", "enum")
        )
    return rows


# ---------------------------------------------------------------------------
# Single-point energy
# ---------------------------------------------------------------------------

_TOTAL_ENERGY = re.compile(r"^[ \t]*Total energy in the final basis set\s*=\s*(-?\d+\.\d+)[ \t]*$", re.MULTILINE)
_CORRELATED_ENERGY = re.compile(
    r"^[ \t]*(?:RI-)?(?:MP[2-4]|CCSD\S*|CC2|CISD\S*|ADC\(\d\)\S*)\b.*\benergy\b", re.MULTILINE | re.IGNORECASE
)


_DOUBLE_HYBRID_RUNG = 5


def _is_scf_energy_job(rem: dict[str, str]) -> bool:
    """Whether the job's final energy is a Hartree-Fock or density-functional SCF energy.

    A double hybrid (rung 5) is declined: its ``Total energy in the final basis set`` is the SCF part without the
    second-order term.
    """
    method, exchange, correlation = rem.get("METHOD"), rem.get("EXCHANGE"), rem.get("CORRELATION")
    if method:
        kind = classify_method(method)
        return not (exchange or correlation) and (
            method.lower() == "hf" or (kind.family is MethodFamily.dft and kind.dft_rung != _DOUBLE_HYBRID_RUNG)
        )
    if not exchange or not (correlation is None or correlation.upper() == "NONE"):
        return False
    return classify_method(exchange).dft_rung != _DOUBLE_HYBRID_RUNG


def parse_sp_energy(text: str, declared_method: object = None) -> float | None:
    """The total energy (hartree) of the one single-point job of the text, when it is an SCF energy.

    The job must be ``JOBTYPE sp`` with a Hartree-Fock or density-functional method (the ``Total energy in the final
    basis set`` line is that SCF energy); a correlated method prints its own energies and is declined. Two single-point
    jobs, or a job that prints two different totals, give ``None``.
    """
    sp_jobs = [job for job in qchem_jobs(text) if job_type(job) == "sp"]
    if len(sp_jobs) != 1:
        return None
    job = sp_jobs[0]
    if not _is_scf_energy_job(_job_rem(job)) or _CORRELATED_ENERGY.search(job):
        return None
    energies = {float(value) for value in _TOTAL_ENERGY.findall(job)}
    if len(energies) != 1:
        return None
    energy = energies.pop()
    return energy if math.isfinite(energy) else None


# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------

_CARTESIAN_ROW = re.compile(r"^([A-Z][a-z]?)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)$")
_ORIENTATION_HEAD = "Standard Nuclear Orientation (Angstroms)"
_ORIENTATION_ROW = re.compile(r"^\s*\d+\s+([A-Z][a-z]?)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s*$")


def _orientations_with_lines(job: str) -> list[tuple[int, list[Atom]]]:
    """``(line index of the block's end, atoms)`` of every ``Standard Nuclear Orientation`` table of a job."""
    lines = _normalised(job).splitlines()
    found: list[tuple[int, list[Atom]]] = []
    index = 0
    while index < len(lines):
        if lines[index].strip() != _ORIENTATION_HEAD:
            index += 1
            continue
        index += 1
        while index < len(lines) and not _RULE_SHORT.match(lines[index]):
            index += 1
        index += 1  # the rule under the column headings
        atoms: list[Atom] = []
        while index < len(lines):
            row = _ORIENTATION_ROW.match(lines[index])
            if row is None:
                break
            atoms.append((row.group(1), float(row.group(2)), float(row.group(3)), float(row.group(4))))
            index += 1
        if atoms:
            found.append((index, atoms))
    return found


_RULE_SHORT = re.compile(r"^\s*-{20,}\s*$")


def standard_orientations(job: str) -> list[list[Atom]]:
    """Every ``Standard Nuclear Orientation`` (angstrom) a job prints, in order."""
    return [atoms for _, atoms in _orientations_with_lines(job)]


def parse_starting_geometry(text: str) -> tuple[list[Atom] | None, str | None]:
    """``(atoms in angstrom, None)`` from the echoed ``$molecule`` of the file's one optimisation job, else ``(None, reason)``.

    Read only from a Cartesian block of ``element x y z`` rows in angstrom that the job's first standard orientation
    repeats atom for atom in element and count. A molecule that is read from an earlier job, a Z-matrix, labelled
    atoms, fragments or ``INPUT_BOHR`` are not determined.
    """
    optimisations = [job for job in qchem_jobs(text) if job_type(job) in ("opt", "ts")]
    if not optimisations:
        return None, "the Q-Chem file has no optimisation job"
    if len(optimisations) > 1:
        return None, "the Q-Chem file has more than one optimisation job, so the calculation's own is not told apart"
    job = optimisations[0]
    rem = _job_rem(job)
    if rem.get("INPUT_BOHR", "").lower() == "true":
        return None, "the Q-Chem input gives its geometry in bohr"
    lines = _molecule_lines(input_echo(job))
    if not lines:
        return None, "the optimisation job echoes no molecule"
    if lines[0].lower() == "read":
        return None, "the optimisation job reads its geometry from an earlier job"
    if _MOLECULE_HEAD.match(lines[0]) is None:
        return None, "the Q-Chem molecule does not start with a charge and multiplicity"
    atoms: list[Atom] = []
    for line in lines[1:]:
        match = _CARTESIAN_ROW.match(line)
        if match is None:
            return None, "the Q-Chem molecule is not Cartesian 'element x y z' rows"
        atoms.append((match.group(1), float(match.group(2)), float(match.group(3)), float(match.group(4))))
    if not atoms:
        return None, "the Q-Chem molecule is empty"
    if _is_log(job):
        orientations = standard_orientations(job)
        if not orientations or [a[0] for a in orientations[0]] != [a[0] for a in atoms]:
            return None, "the echoed geometry is not the molecule the program's first orientation prints"
    return atoms, None


# ---------------------------------------------------------------------------
# Hessian
# ---------------------------------------------------------------------------

#: The two labels the log prints above the square Cartesian Hessian: an analytic one and a finite-difference one.
_HESSIAN_LABELS = ("Hessian of the SCF Energy", "Final Hessian.")
#: ``VIBMAN_PRINT 4`` prints this block (Eh/(bohr^2 amu)) and, later, a ``Projected`` copy that is never read.
_MASS_WEIGHTED_LABEL = "Mass-Weighted Hessian Matrix:"
_FD_START_TEXT = "Starting finite difference calculation"
_BLOCK_WIDTH = 6
# One unit in the sixth printed decimal, with room for float noise.
_MASS_WEIGHTED_SYMMETRY_ATOL = 1.5e-6
_MASS_LINE = re.compile(r"^\s*Atom\s+(\d+)\s+Element\s+([A-Z][a-z]?)\s+Has Mass\s+(\d+\.\d+)\s*$")



@dataclass(frozen=True)
class QchemHessianRead:
    """What the last frequency job of a Q-Chem log gives: a packed Hessian and its frame, or the ``reason`` it gives none.

    ``packed`` is the lower triangle (Eh/bohr^2) and ``frame`` the standard orientation (angstrom) it is printed in;
    ``mass_weighted`` is whether it was rebuilt from the mass-weighted block. A text with no frequency job has no
    packed matrix and no reason.
    """

    natoms: int | None = None
    packed: list[float] | None = None
    frame: list[Atom] | None = None
    mass_weighted: bool = False
    reason: str | None = None


def _frequency_job_lines(text: str) -> list[str] | None:
    frequency_jobs = [job for job in qchem_jobs(text) if job_type(job) == "freq"]
    return _normalised(frequency_jobs[-1]).splitlines() if frequency_jobs else None


def _label_lines(lines: list[str], labels: tuple[str, ...]) -> list[int]:
    return [i for i, line in enumerate(lines) if line.strip() in labels]


def log_prints_hessian_block(text: str) -> bool:
    """Whether a Q-Chem frequency job of the text prints a Hessian label (read or not)."""
    labels = (*_HESSIAN_LABELS, _MASS_WEIGHTED_LABEL)
    return any(
        job_type(job) == "freq" and any(line.strip() in labels for line in job.splitlines()) for job in qchem_jobs(text)
    )


def _frame_before(lines: list[str], label: int) -> list[Atom] | None:
    """The last standard orientation printed before the label, and before the first finite difference step.

    Later orientations are displaced geometries.
    """
    limit = next((i for i, line in enumerate(lines) if _FD_START_TEXT in line and i < label), label)
    before = [atoms for end, atoms in _orientations_with_lines("\n".join(lines)) if end <= limit]
    return before[-1] if before else None


def _block_values(line: str) -> list[float] | None:
    from app.services.hessian_parsing import _row_values

    return _row_values(line)


def _read_cartesian_block(lines: list[str], label: int, n_rows: int) -> list[float] | None:
    """The packed lower triangle of the square block of six-column sub-blocks under a header of column numbers."""
    from app.services.hessian_parsing import _SYMMETRY_ATOL, _pack_lower_triangle

    n_blocks = math.ceil(n_rows / _BLOCK_WIDTH)
    matrix: list[list[float | None]] = [[None] * n_rows for _ in range(n_rows)]
    position = label + 1
    for block in range(n_blocks):
        while position < len(lines) and not lines[position].strip():
            position += 1
        if position >= len(lines) or _block_values(lines[position]) != []:
            return None
        position += 1
        first = block * _BLOCK_WIDTH
        expected = min(_BLOCK_WIDTH, n_rows - first)
        for row in range(n_rows):
            if position >= len(lines):
                return None
            tokens = lines[position].split()
            values = _block_values(lines[position])
            position += 1
            if not tokens or tokens[0] != str(row + 1) or values is None or len(values) != expected:
                return None
            for offset, value in enumerate(values):
                matrix[row][first + offset] = value
    entries: dict[tuple[int, int], float] = {}
    for row in range(n_rows):
        for column in range(row + 1):
            lower, upper = matrix[row][column], matrix[column][row]
            if lower is None or upper is None or abs(lower - upper) > _SYMMETRY_ATOL:
                return None
            entries[(row, column)] = lower
    return _pack_lower_triangle(entries, n_rows)


def _read_mass_weighted_block(lines: list[str], label: int, n_rows: int) -> tuple[list[list[float]] | None, str | None]:
    """``(square matrix, None)`` of the headerless six-column sub-blocks under the label, else ``(None, reason)``.

    A sub-block is ``n_rows`` rows of up to six values and no row index; sub-blocks are separated by blank lines.
    """
    matrix: list[list[float]] = [[] for _ in range(n_rows)]
    position = label + 1
    for first in range(0, n_rows, _BLOCK_WIDTH):
        expected = min(_BLOCK_WIDTH, n_rows - first)
        while position < len(lines) and not lines[position].strip():
            position += 1
        for row in range(n_rows):
            if position >= len(lines):
                return None, REASON_BLOCK_DIMENSION
            line = lines[position]
            position += 1
            values = _block_values(line)
            if values is None:
                return None, REASON_BLOCK_UNREADABLE
            if not values or "." not in line.split()[0] or len(values) != expected:
                return None, REASON_BLOCK_DIMENSION
            matrix[row].extend(values)
        if position < len(lines) and _block_values(lines[position]):
            return None, REASON_BLOCK_DIMENSION
    while position < len(lines) and not lines[position].strip():
        position += 1
    if position < len(lines) and _block_values(lines[position]):
        return None, REASON_BLOCK_DIMENSION
    for row in range(n_rows):
        for column in range(row):
            if abs(matrix[row][column] - matrix[column][row]) > _MASS_WEIGHTED_SYMMETRY_ATOL:
                return None, REASON_BLOCK_UNREADABLE
    return matrix, None


def _frame_masses(lines: list[str], frame: list[Atom]) -> tuple[list[float] | None, str | None]:
    """``(one mass per frame atom, None)`` from the job's ``Atom N Element X Has Mass m`` lines, else ``(None, reason)``.

    The elements must be the frame's, in order; a missing, extra, repeated-but-different or non-positive mass is
    refused, and no default mass is ever supplied.
    """
    seen: dict[int, tuple[str, float]] = {}
    for line in lines:
        match = _MASS_LINE.match(line)
        if match is None:
            continue
        index, entry = int(match.group(1)), (match.group(2), float(match.group(3)))
        if seen.setdefault(index, entry) != entry:
            return None, REASON_MASS_ELEMENT_MISMATCH
    if not seen:
        return None, REASON_MASSES_MISSING
    count = len(seen)
    if sorted(seen) != list(range(1, count + 1)) or count > len(frame):
        return None, REASON_MASS_ELEMENT_MISMATCH
    if [seen[i][0] for i in range(1, count + 1)] != [frame[i][0] for i in range(count)]:
        return None, REASON_MASS_ELEMENT_MISMATCH
    masses = [seen[i][1] for i in range(1, count + 1)]
    if not all(math.isfinite(m) and m > 0.0 for m in masses):
        return None, REASON_MASS_ELEMENT_MISMATCH
    return (masses, None) if count == len(frame) else (None, REASON_MASSES_MISSING)


def _unweighted_packed(matrix: list[list[float]], masses: list[float]) -> list[float] | None:
    from app.services.hessian_parsing import _pack_lower_triangle

    root = [math.sqrt(masses[i // 3]) for i in range(len(matrix))]
    entries = {(i, j): matrix[i][j] * root[i] * root[j] for i in range(len(matrix)) for j in range(i + 1)}
    return _pack_lower_triangle(entries, len(matrix))


def read_hessian(text: str) -> QchemHessianRead:
    """The Hessian of the last frequency job of a Q-Chem log, or the reason it has none.

    A Cartesian block (``Hessian of the SCF Energy``, ``Final Hessian.``) is read when the job prints one. Otherwise
    the ``Mass-Weighted Hessian Matrix:`` block of ``VIBMAN_PRINT 4`` is un-weighted with the job's own printed
    masses, ``H_ij = M_ij sqrt(m_i m_j)``; the ``Projected`` copy is never read. The dimension must be three times
    the atom count of the job's frame, every block complete, every value a valid float, and the matrix symmetric
    within the tolerance the other programs' Hessians are held to; otherwise nothing is read.
    """
    lines = _frequency_job_lines(text)
    if lines is None:
        return QchemHessianRead()
    cartesian = _label_lines(lines, _HESSIAN_LABELS)
    mass_weighted = _label_lines(lines, (_MASS_WEIGHTED_LABEL,))
    if not cartesian and not mass_weighted:
        return QchemHessianRead(reason=REASON_NO_HESSIAN)
    label = cartesian[-1] if cartesian else mass_weighted[-1]
    frame = _frame_before(lines, label)
    if frame is None:
        return QchemHessianRead(reason=REASON_BLOCK_UNREADABLE)
    n_rows = 3 * len(frame)
    if cartesian:
        packed = _read_cartesian_block(lines, label, n_rows)
        if packed is None:
            return QchemHessianRead(frame=frame, reason=REASON_BLOCK_UNREADABLE)
        return QchemHessianRead(natoms=len(frame), packed=packed, frame=frame)
    matrix, reason = _read_mass_weighted_block(lines, label, n_rows)
    if matrix is None:
        return QchemHessianRead(frame=frame, mass_weighted=True, reason=reason)
    masses, reason = _frame_masses(lines, frame)
    if masses is None:
        return QchemHessianRead(frame=frame, mass_weighted=True, reason=reason)
    packed = _unweighted_packed(matrix, masses)
    if packed is None:
        return QchemHessianRead(frame=frame, mass_weighted=True, reason=REASON_BLOCK_UNREADABLE)
    return QchemHessianRead(natoms=len(frame), packed=packed, frame=frame, mass_weighted=True)


def parse_hessian_reference_atoms(text: str) -> list[Atom] | None:
    """The frame (angstrom) of the last frequency job's Hessian, or ``None`` when it has none or it is refused."""
    result = read_hessian(text)
    return result.frame if result.packed is not None else None


def parse_hessian(text: str) -> tuple[int, list[float]] | None:
    """Cartesian Hessian (hartree/bohr^2) of the last frequency job: ``(natoms, packed lower triangle)`` or ``None``."""
    result = read_hessian(text)
    if result.packed is None or result.natoms is None:
        return None
    return result.natoms, result.packed


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def parse_qchem_log(text: str | None = None, path: str | Path | None = None) -> dict:
    """Parse a Q-Chem log or deck and return the structured parameter data.

    Settings, level of theory and charge/multiplicity come from the echoed input of a single-job text. A text of
    several jobs states no settings of its own: the caller binds one job to its calculation first (see
    :func:`app.services.parameter_reconciliation.bind_qchem_job`); the per-job levels are still listed.

    :returns: ``parameters``, ``parameters_json``, ``software``, ``charge_multiplicity``, ``method_basis``,
        ``method_basis_jobs`` and ``parser``, the shape the other programs' parsers return.
    """
    if text is None and path is not None:
        text = Path(path).read_text(errors="replace")
    if text is None:
        raise ValueError("Provide text or path")

    jobs = qchem_jobs(text)
    parameters: list[dict] = []
    charge_multiplicity = None
    method_basis = None
    echo: list[str] = []
    if len(jobs) == 1:
        echo = input_echo(jobs[0])
        parameters = _parameter_rows(rem_settings(echo))
        pair = _job_charge_multiplicity(jobs[0])
        charge_multiplicity = {"charge": pair[0], "multiplicity": pair[1]} if pair else None
        method_basis = _job_method_basis(jobs[0])

    return {
        "parameters": parameters,
        "parameters_json": {"echo": echo, "parameters": parameters},
        "software": parse_software_version(text),
        "charge_multiplicity": charge_multiplicity,
        "method_basis": method_basis,
        "method_basis_jobs": parse_method_basis_jobs(text),
        "parser": PARSER.stamp().model_dump(),
    }
