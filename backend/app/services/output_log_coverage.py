"""Tell a depositor what TCKDB did not read from the output logs it stored for a calculation.

Every accepted output log is stored byte for byte, but how much is read from it depends on the program
(:data:`app.parser_registry.OUTPUT_LOG_READ_BY_PROGRAM` says what each program's log can yield) and on the file.
A calculation carries at most one current ``output_log_not_fully_read`` warning, naming the programs of its logs and
what none of them yielded. Nothing is parsed, changed or refused here: each reader records its own outcome.

How each part is judged
-----------------------
* ``settings``: a setting read from an output log is stored for the calculation.
* ``hessian``: a Hessian is stored for the calculation (an ORCA one comes from its ``.hess`` file).
* ``single_point_energy``, ``charge_multiplicity``, ``program_version``, ``level_of_theory_check``,
  ``input_geometry``: the reader of an uploaded log says so (:func:`note_output_log_read`). A version or a level of
  theory is read only from a log of the declared program.
* ``input_geometry`` does not apply to an optimisation that already has a starting geometry of its own
  (:func:`note_output_log_not_applicable`): the reader has nothing to fill and reads no log.
* ``point_group`` is never named as unread: it is read only to cross-check a statmech's external symmetry number
  (:func:`app.services.point_group_extraction.try_note_point_group_from_output_upload`), so :func:`applicable_reads`
  never includes it, and a log that prints no full point group is not a log TCKDB failed to read.
* A part a reader gave its own coded warning about (:func:`note_output_log_reported`: a Hessian found and not
  stored, a multi-job log none of whose jobs could be bound) is not named again here. A reader that declines
  without a warning leaves the part named.

Several logs count together, whether they arrive in one request or several: a part is unread only when no log
yielded it. :func:`earlier_output_logs` says what the logs stored before a batch left.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tckdb_schemas.output_log_signature import output_log_program
from tckdb_schemas.upload_warning import UploadWarning

from app.db.models.calculation import (
    Calculation,
    CalculationArtifact,
    CalculationHessian,
    CalculationParameter,
    CalculationSPResult,
)
from app.db.models.common import ArtifactKind, CalculationType, ParameterSource
from app.db.models.common import SubmissionRecordType as RT
from app.db.models.deposit_warning import DepositWarning
from app.parser_registry import OUTPUT_LOG_READ_BY_PROGRAM
from app.schemas.fragments.artifact import ArtifactIn
from app.services.best_effort import isolated_best_effort
from app.services.deposit_warnings import current_warnings
from app.services.ess_software_detection import detect_software_from_text

W_OUTPUT_LOG_NOT_FULLY_READ = "output_log_not_fully_read"

_READ_KEY = "output_log_reads"
_NOT_APPLICABLE_KEY = "output_log_reads_not_applicable"
_REPORTED_KEY = "output_log_reads_reported"


def note_output_log_read(session: Session, calculation_id: int, token: str) -> None:
    """A reader read ``token`` from an output log of this calculation in this request."""
    session.info.setdefault(_READ_KEY, {}).setdefault(calculation_id, set()).add(token)


def note_output_log_not_applicable(session: Session, calculation_id: int, token: str) -> None:
    """A reader had nothing to read ``token`` for: the calculation already holds it."""
    session.info.setdefault(_NOT_APPLICABLE_KEY, {}).setdefault(calculation_id, set()).add(token)


def note_output_log_reported(session: Session, calculation_id: int, token: str) -> None:
    """A reader gave the depositor its own coded warning about ``token`` in this request."""
    session.info.setdefault(_REPORTED_KEY, {}).setdefault(calculation_id, set()).add(token)


def applicable_reads(calculation_type: CalculationType, *, has_sp_energy: bool) -> frozenset[str]:
    """What a fully supported program's log would give a calculation of this type."""
    reads = {"settings", "charge_multiplicity", "program_version", "level_of_theory_check"}
    if calculation_type == CalculationType.sp and has_sp_energy:
        reads.add("single_point_energy")
    if calculation_type == CalculationType.opt:
        reads.add("input_geometry")
    if calculation_type == CalculationType.freq:
        reads.add("hessian")
    return frozenset(reads)


def program_of(content: bytes) -> str | None:
    """The program of an accepted output log: its detected banner, else the signature it was accepted on."""
    detected = detect_software_from_text(content.decode("utf-8", errors="replace"))
    if detected is not None:
        return detected
    return output_log_program(content)


@dataclass(frozen=True)
class EarlierLogs:
    """What the calculation's earlier output logs left: their programs, and what none of them yielded."""

    programs: frozenset[str]
    not_read: frozenset[str]


def output_log_coverage_warning(
    calculation_type: CalculationType,
    *,
    has_sp_energy: bool,
    programs: Collection[str],
    read: Collection[str],
    stored: Collection[str] = (),
    not_applicable: Collection[str] = (),
    reported: Collection[str] = (),
    earlier: EarlierLogs | None = None,
    field: str = "artifacts",
) -> UploadWarning | None:
    """The warning for a calculation's output logs, or ``None`` when everything that applies was read.

    ``programs`` are those of the logs just uploaded and ``read`` what their readers reported, counted only where
    a program's row in the table allows it. ``stored`` is what the calculation holds whatever log gave it;
    ``reported`` is what a reader gave its own warning about. Logs of several programs, and ``earlier`` logs,
    count together: a part is unread only when none of them yielded it.
    """
    allowed = frozenset().union(*(OUTPUT_LOG_READ_BY_PROGRAM.get(program, frozenset()) for program in programs))
    applicable = applicable_reads(calculation_type, has_sp_energy=has_sp_energy) - set(not_applicable)
    not_read = applicable - (set(read) & allowed) - set(stored) - set(reported)
    named = set(programs)
    if earlier is not None:
        not_read &= earlier.not_read
        named |= earlier.programs
    if not named or not not_read:
        return None
    return UploadWarning.from_code(
        field=field,
        code=W_OUTPUT_LOG_NOT_FULLY_READ,
        context={"program": "+".join(sorted(named)), "not_read": sorted(not_read)},
    )


def current_coverage_rows(session: Session, calculation_id: int) -> list[DepositWarning]:
    """The calculation's current ``output_log_not_fully_read`` rows, oldest first."""
    return list(
        session.scalars(
            current_warnings(
                select(DepositWarning).where(
                    DepositWarning.record_type == RT.calculation,
                    DepositWarning.record_id == calculation_id,
                    DepositWarning.code == W_OUTPUT_LOG_NOT_FULLY_READ,
                )
            ).order_by(DepositWarning.id)
        )
    )


def _stored_reads(session: Session, calculation_id: int) -> set[str]:
    stored: set[str] = set()
    has_log_setting = session.scalar(
        select(CalculationParameter.id)
        .where(
            CalculationParameter.calculation_id == calculation_id,
            CalculationParameter.source == ParameterSource.parser,
            CalculationParameter.artifact_kind == ArtifactKind.output_log,
        )
        .limit(1)
    )
    if has_log_setting is not None:
        stored.add("settings")
    if session.get(CalculationHessian, calculation_id) is not None:
        stored.add("hessian")
    return stored


def earlier_output_logs(session: Session, calculation_id: int, *, uploaded: int) -> EarlierLogs | None:
    """What the output logs stored before this batch left; ``None`` when there are none or it is not known.

    Call after the batch's rows are stored and before any reader runs. A current warning carries it. With no
    current warning the earlier logs left nothing unread when a warning was once written and retired, or when a
    setting read from one of them is stored: a route that reads logs judged them and wrote nothing. Logs stored by
    a route that reads none prove nothing, and the batch is then judged alone.
    """
    rows = current_coverage_rows(session, calculation_id)
    if rows:
        context = rows[-1].context or {}
        return EarlierLogs(
            programs=frozenset(str(context.get("program") or "").split("+")) - {""},
            not_read=frozenset(context.get("not_read") or ()),
        )
    on_file = session.scalar(
        select(func.count(CalculationArtifact.id)).where(
            CalculationArtifact.calculation_id == calculation_id, CalculationArtifact.kind == ArtifactKind.output_log
        )
    )
    if (on_file or 0) <= uploaded:
        return None
    once_warned = session.scalar(
        select(DepositWarning.id)
        .where(
            DepositWarning.record_type == RT.calculation,
            DepositWarning.record_id == calculation_id,
            DepositWarning.code == W_OUTPUT_LOG_NOT_FULLY_READ,
        )
        .limit(1)
    )
    if once_warned is not None or "settings" in _stored_reads(session, calculation_id):
        return EarlierLogs(frozenset(), frozenset())
    return None


def try_earlier_output_logs(
    session: Session, calculation: Calculation, artifacts: Sequence[ArtifactIn]
) -> EarlierLogs | None:
    """:func:`earlier_output_logs` for a batch just stored; a failed lookup reads as not known. Never raises."""
    uploaded = sum(artifact_in.kind == ArtifactKind.output_log for artifact_in in artifacts)
    return isolated_best_effort(
        session,
        lambda: earlier_output_logs(session, calculation.id, uploaded=uploaded),
        what="earlier output logs lookup",
    )


@dataclass(frozen=True)
class OutputLogCoverage:
    """The outcome of one check: the warning the calculation should now carry, if any."""

    warning: UploadWarning | None


def check_output_log_coverage(
    session: Session,
    calculation: Calculation,
    artifacts: Sequence[ArtifactIn],
    *,
    earlier: EarlierLogs | None = None,
    field: str = "artifacts",
) -> OutputLogCoverage | None:
    """What the calculation should carry once this batch is counted; ``None`` when the check itself failed.

    Runs after every reader of the batch, whose notes it consumes. A batch without an output log is judged too: a
    Hessian file can settle what an earlier log left unread. Never raises.
    """
    read = session.info.get(_READ_KEY, {}).pop(calculation.id, set())
    not_applicable = session.info.get(_NOT_APPLICABLE_KEY, {}).pop(calculation.id, set())
    reported = session.info.get(_REPORTED_KEY, {}).pop(calculation.id, set())
    logs: list[bytes] = []
    for artifact_in in artifacts:
        if artifact_in.kind != ArtifactKind.output_log:
            continue
        try:
            logs.append(base64.b64decode(artifact_in.content_base64, validate=True))
        except (binascii.Error, ValueError):
            continue

    def _check() -> OutputLogCoverage:
        session.flush()
        sp_result = session.get(CalculationSPResult, calculation.id)
        return OutputLogCoverage(
            output_log_coverage_warning(
                calculation.type,
                has_sp_energy=sp_result is not None and sp_result.electronic_energy_hartree is not None,
                programs={program for program in map(program_of, logs) if program is not None},
                read=read,
                stored=_stored_reads(session, calculation.id),
                not_applicable=not_applicable,
                reported=reported,
                earlier=earlier,
                field=field,
            )
        )

    return isolated_best_effort(session, _check, what="output log coverage check")


def try_output_log_coverage_warning(
    session: Session, calculation: Calculation, artifacts: Sequence[ArtifactIn], *, field: str = "artifacts"
) -> UploadWarning | None:
    """The warning for the output logs uploaded with a new calculation, which has no earlier ones; never raises."""
    coverage = check_output_log_coverage(session, calculation, artifacts, field=field)
    return coverage.warning if coverage is not None else None
