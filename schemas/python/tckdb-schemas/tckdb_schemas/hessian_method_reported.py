"""Read the Hessian method an ORCA or Q-Chem output log REPORTS the frequency job ran.

A deck or the input a log echoes says what was *requested* (``NumFreq``, ``AnFreq``); an unqualified ``Freq`` names
nothing. The log itself prints which routine produced the Hessian, at default print level, and that is the better
evidence for the tolerance: it is what ran. This module is the single owner of that reading, so upload
validation (``tckdb_schemas.hessian_method_assumption``) and the backend's reported-settings parser
(``app.services.reported_settings_parser``) cannot disagree.

Every pattern below was confirmed on a real log (excerpts, spliced from lines of those logs, are in ``backend/tests/parsers/test_reported_hessian_method.py``):

* analytic: a ``SCF HESSIAN`` section header. ORCA 4.1.2 and 5.0.4 print it as ``ORCA SCF HESSIAN`` between rules;
  ORCA 6.1.0 prints ``SCF HESSIAN`` between short rules.
* numerical: an ``ORCA NUMERICAL FREQUENCIES`` section header, and displaced-geometry lines that say what was
  differentiated. ORCA 6.1.0 prints ``<< Calculating gradient on displaced geometry N (of M) >>``: finite differences
  of gradients. An ORCA 5.0.4 job with a numerical gradient (``NumGrad``, coupled cluster) prints ``<< Calculating on
  displaced geometry ...``, which does not say whether gradients or energies were differenced, so it is not read.

Rules, all deliberate:

* **Observations only.** A method is returned only for a header the log prints. Absence is never a report, and
  nothing is derived from the manual.
* **Only the final frequency job counts.** A Hessian is also computed for an optimiser's or an IRC's starting point,
  and ORCA prints a ``VIBRATIONAL FREQUENCIES`` listing after each optimiser Hessian (``OptTS`` with ``NumFreq`` prints
  one per optimiser step; ``ts_opt_orca.out`` prints five). So a method is reported only when no ``ORCA GEOMETRY
  RELAXATION STEP`` follows the last listing: the listing is then the one after convergence. A log cut off during an
  optimisation, or a scan whose optimiser Hessians print listings, reports nothing.
* **All listings must agree.** A header is bound to a listing only when it is the last Hessian header before it with
  no optimiser step between. A log with several listings is read only when each one has a method and they are the
  same. Disagreement, or a listing with no bindable method, reports nothing: a value is never taken from one listing
  for another.
* **A numerical gradient is not read.** When the job echoes ``NumGrad`` or prints an ``ORCA NUMERICAL GRADIENT``
  section, a numerical Hessian is not reported: what was differenced is not measured for that case.
* **Several jobs in one file report nothing.** ``$new_job`` and ``%compound`` print one banner for several jobs, so a
  listing cannot be bound to one calculation. Several banners (concatenated runs) must each report the same method.

Q-Chem (``qchem_reported_hessian``) follows the same rules, per ``Welcome to Q-Chem`` job and for frequency jobs
only (an optimiser's own Hessian is not a result): ``Calculating analytic Hessian of the SCF energy`` is analytic, and
``Starting finite difference calculation for IDERIV`` followed by an analytic gradient is a finite difference of
gradients. A job that prints both, or neither, reports nothing, and every frequency job of the file must agree.
Validation reads the whole file: it cannot know which job a calculation is bound to, so a file whose frequency jobs
agree reports their method even where the backend binds no job and stores no reported row.

DB-free and Pydantic-free: text in, :class:`HessianMethod` out.
"""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Iterable
from typing import NamedTuple

from tckdb_schemas.enums import HessianMethod
from tckdb_schemas.ess_software_detection import detect_software_from_text
from tckdb_schemas.software import normalize_software_name

__all__ = [
    "ORCA_MULTI_JOB",
    "ReportedHessianMethod",
    "agreed_method",
    "split_orca_runs",
    "orca_reported_hessian",
    "orca_reported_hessian_method",
    "qchem_reported_hessian",
    "reported_hessian_method",
    "reported_method_of_artifacts",
]


class ReportedHessianMethod(NamedTuple):
    """The method a log reports and the header text it was read from (``raw_value`` of the stored row)."""

    method: HessianMethod
    header: str


_ORCA_BANNER = re.compile(r"^\s*\*{3,}\s*\n\s*\*\s+O\s+R\s+C\s+A", re.M)
_ORCA_MULTI_JOB = re.compile(r"^\|\s*\d+>.*(\$new_job|%compound)", re.I | re.M)
_VIBRATIONAL = re.compile(r"^VIBRATIONAL FREQUENCIES[ \t]*$", re.M)
_ANALYTIC = re.compile(r"^[ \t]*(?:ORCA )?SCF HESSIAN[ \t]*$", re.M)
_NUMERICAL = re.compile(r"^[ \t]*ORCA NUMERICAL FREQUENCIES[ \t]*$", re.M)
_OPTIMISER_STEP = re.compile(r"ORCA GEOMETRY RELAXATION STEP")
_DISPLACED_GRADIENT = re.compile(r"<< Calculating gradient on displaced geometry")
_NUMERICAL_GRADIENT_HEADER = re.compile(r"^[ \t]*ORCA NUMERICAL GRADIENT[ \t]*$", re.M)
_NUMGRAD_ECHO = re.compile(r"^\|\s*\d+>\s*!.*\bnumgrad\b", re.I | re.M)


def _split(text: str) -> list[str]:
    starts = [m.start() for m in _ORCA_BANNER.finditer(text)]
    if not starts:
        return [text]
    return [text[a:b] for a, b in zip(starts, [*starts[1:], len(text)], strict=True)]


def split_orca_runs(text: str) -> list[str]:
    """The text of each ORCA run in a file (split at the ORCA banner); ``[text]`` when it has no banner."""
    return _split(text.replace("\r\n", "\n"))


def _listing(segment: str) -> ReportedHessianMethod | None:
    """The method of the Hessian that fed the listing ending ``segment``: its last Hessian header, nothing in between."""
    last: tuple[int, str, bool] | None = None
    for pattern, analytic in ((_ANALYTIC, True), (_NUMERICAL, False)):
        for m in pattern.finditer(segment):
            if last is None or m.start() > last[0]:
                last = (m.start(), m.group(0).strip(), analytic)
    if last is None:
        return None
    start, header, analytic = last
    after = segment[start:]
    if _OPTIMISER_STEP.search(after):
        return None
    if analytic:
        return ReportedHessianMethod(HessianMethod.analytic, header)
    if _DISPLACED_GRADIENT.search(after):
        return ReportedHessianMethod(HessianMethod.finite_difference_gradient, header)
    return None


def _job(job: str) -> ReportedHessianMethod | None:
    found: list[ReportedHessianMethod] = []
    previous = 0
    for vib in _VIBRATIONAL.finditer(job):
        listing = _listing(job[previous : vib.start()])
        if listing is None:
            return None
        found.append(listing)
        previous = vib.end()
    if not found or len({f.method for f in found}) != 1:
        return None
    # The listing must be the one after convergence: an optimiser step after the last listing means it fed a step.
    if _OPTIMISER_STEP.search(job[previous:]):
        return None
    if found[-1].method is not HessianMethod.analytic and (
        _NUMERICAL_GRADIENT_HEADER.search(job) or _NUMGRAD_ECHO.search(job)
    ):
        return None
    return found[-1]


ORCA_MULTI_JOB = _ORCA_MULTI_JOB


def orca_reported_hessian(text: str) -> ReportedHessianMethod | None:
    """The Hessian method an ORCA log reports for its frequency listing(s), or ``None`` (see the module rules)."""
    text = text.replace("\r\n", "\n")
    if _ORCA_MULTI_JOB.search(text):
        return None
    per_job = [_job(job) for job in _split(text)]
    if not per_job or any(j is None for j in per_job) or len({j.method for j in per_job if j}) != 1:
        return None
    return per_job[0]


def orca_reported_hessian_method(text: str) -> HessianMethod | None:
    found = orca_reported_hessian(text)
    return found.method if found is not None else None


# --- Q-Chem -----------------------------------------------------------------

_QCHEM_WELCOME = re.compile(r"^[ \t]*Welcome to Q-Chem[ \t]*$", re.M)
_QCHEM_RULE = re.compile(r"^-{20,}\s*$")
_QCHEM_JOBTYPE = re.compile(r"^JOBTYPE\s*(?:=\s*|\s+)(\S+)", re.I)
_QCHEM_ANALYTIC = re.compile(r"^[ \t]*(Calculating analytic Hessian of the SCF energy)[ \t]*$", re.M)
_QCHEM_FD = re.compile(r"^[ \t#]*(Starting finite difference calculation for IDERIV)[ \t#]*$", re.M)
_QCHEM_ANALYTIC_GRADIENT = re.compile(r"^[ \t]*Calculating analytic gradient of the SCF energy", re.M)


def _qchem_job_type(job: str) -> str | None:
    """The ``JOBTYPE`` of the ``$rem`` section the job echoes under ``User input:``, lower case."""
    lines = job.splitlines()
    for index, line in enumerate(lines):
        if line.strip() != "User input:" or index + 1 >= len(lines) or not _QCHEM_RULE.match(lines[index + 1]):
            continue
        in_rem = False
        for following in lines[index + 2 :]:
            if _QCHEM_RULE.match(following):
                return None
            stripped = following.split("!", 1)[0].strip()
            if stripped.lower() == "$end":
                in_rem = False
            elif stripped.lower().startswith("$rem"):
                in_rem = True
            elif in_rem and (match := _QCHEM_JOBTYPE.match(stripped)):
                return match.group(1).lower()
        return None
    return None


def _qchem_job(job: str) -> ReportedHessianMethod | None:
    analytic = _QCHEM_ANALYTIC.search(job)
    finite = _QCHEM_FD.search(job)
    if analytic and not finite:
        return ReportedHessianMethod(HessianMethod.analytic, analytic.group(1))
    if finite and not analytic and _QCHEM_ANALYTIC_GRADIENT.search(job, finite.end()):
        return ReportedHessianMethod(HessianMethod.finite_difference_gradient, finite.group(1))
    return None


def qchem_reported_hessian(text: str) -> ReportedHessianMethod | None:
    """The Hessian method a Q-Chem log reports for its frequency job(s), or ``None`` (see the module rules)."""
    text = text.replace("\r\n", "\n")
    starts = [m.start() for m in _QCHEM_WELCOME.finditer(text)]
    if not starts:
        return None
    jobs = [text[a:b] for a, b in zip(starts, [*starts[1:], len(text)], strict=True)]
    per_job = [_qchem_job(job) for job in jobs if _qchem_job_type(job) == "freq"]
    if not per_job or any(j is None for j in per_job) or len({j.method for j in per_job if j}) != 1:
        return None
    return per_job[0]


def reported_hessian_method(software: str | None, text: str) -> HessianMethod | None:
    """The Hessian method ``text`` (an output log) reports for ``software``, or ``None``.

    Only ORCA and Q-Chem are read (a declared ``Q-Chem`` or ``QChem`` is the detector's ``qchem``): Gaussian's logs name no Hessian method that holds across the logs measured (the nuclear
    coupled-perturbed block is absent from some analytic frequency jobs and present in optimisations that
    compute a Hessian), so nothing is reported for it.
    """
    if software == "orca":
        return orca_reported_hessian_method(text)
    if software is not None and re.sub(r"[\s_-]+", "", software.lower()) == "qchem":
        found = qchem_reported_hessian(text)
        return found.method if found is not None else None
    return None


def agreed_method(methods: Iterable[HessianMethod | None]) -> HessianMethod | None:
    """The one method every stating source agrees on; ``None`` when none states one or two of them differ."""
    stated = {m for m in methods if m is not None}
    return next(iter(stated)) if len(stated) == 1 else None


def log_texts(artifacts: Iterable[object]) -> list[str]:
    """The decoded text of each inline ``output_log`` artifact (undecodable ones are skipped)."""
    texts = []
    for artifact in artifacts:
        if getattr(getattr(artifact, "kind", None), "value", getattr(artifact, "kind", None)) != "output_log":
            continue
        try:
            raw = base64.b64decode(artifact.content_base64, validate=True)  # type: ignore[attr-defined]
        except (binascii.Error, ValueError):
            continue
        texts.append(raw.decode("utf-8", errors="replace"))
    return texts


def reported_method_of_artifacts(declared_software: str | None, artifacts: Iterable[object]) -> HessianMethod | None:
    """The method the inline output logs report: the one every log that reports one agrees on, else ``None``.

    Storage keeps a reported row from every log, so validation uses the report when the logs that report agree and
    none when they differ. Each log is read by the program its own banner names (the declared software is the fallback).
    """
    declared = normalize_software_name(declared_software) if declared_software else None
    return agreed_method(
        reported_hessian_method(detect_software_from_text(text) or declared, text) for text in log_texts(artifacts)
    )
