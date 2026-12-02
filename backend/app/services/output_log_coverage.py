"""Tell a depositor what TCKDB did not read from an output log it stored.

Every accepted output log is stored byte for byte, but how much is read from it depends on the program
(:data:`app.parser_registry.OUTPUT_LOG_READ_BY_PROGRAM`). A calculation whose output logs leave something unread
that applies to its type earns one ``output_log_not_fully_read`` warning naming the program and what was not read.
Nothing is parsed, changed or refused here.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Sequence

from sqlalchemy.orm import Session
from tckdb_schemas.upload_warning import UploadWarning

from app.db.models.calculation import Calculation, CalculationSPResult
from app.db.models.common import ArtifactKind, CalculationType
from app.parser_registry import OUTPUT_LOG_READ_BY_PROGRAM
from app.schemas.fragments.artifact import ArtifactIn
from app.services.artifact_storage import OUTPUT_LOG_SIGNATURES
from app.services.best_effort import isolated_best_effort
from app.services.ess_software_detection import detect_software_from_text
from app.services.sp_energy_reconciliation import parse_sp_energy_from_log

W_OUTPUT_LOG_NOT_FULLY_READ = "output_log_not_fully_read"

_SIGNATURE_WINDOW = 4096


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


def _reads_of(content: bytes) -> tuple[str | None, frozenset[str]]:
    """The program of one output log and what is read from it.

    The readers dispatch on the detected banner; a log accepted on its signature alone is read by none of them.
    A single-point energy counts as read only when the log's parser returns one.
    """
    text = content.decode("utf-8", errors="replace")
    detected = detect_software_from_text(text)
    if detected is None:
        head = content[:_SIGNATURE_WINDOW]
        return next((name for name, signature in OUTPUT_LOG_SIGNATURES.items() if signature in head), None), frozenset()
    reads = OUTPUT_LOG_READ_BY_PROGRAM[detected]
    if "single_point_energy" in reads and parse_sp_energy_from_log(text) is None:
        reads = reads - {"single_point_energy"}
    return detected, reads


def output_log_coverage_warning(
    calculation_type: CalculationType, *, has_sp_energy: bool, logs: Sequence[bytes], field: str = "artifacts"
) -> UploadWarning | None:
    """The warning for a calculation's output logs, or ``None`` when everything that applies was read.

    Several logs count together: something any of them gave is read, and every program is named.
    """
    programs: set[str] = set()
    read: set[str] = set()
    for content in logs:
        program, reads = _reads_of(content)
        if program is not None:
            programs.add(program)
            read |= reads
    not_read = applicable_reads(calculation_type, has_sp_energy=has_sp_energy) - read
    if not programs or not not_read:
        return None
    return UploadWarning.from_code(
        field=field,
        code=W_OUTPUT_LOG_NOT_FULLY_READ,
        context={"program": "+".join(sorted(programs)), "not_read": sorted(not_read)},
    )


def try_output_log_coverage_warning(
    session: Session, calculation: Calculation, artifacts: Sequence[ArtifactIn], *, field: str = "artifacts"
) -> UploadWarning | None:
    """Build the warning for the output logs of one upload batch; never raises.

    Runs after the single-point energy hook, so an energy filled from the log is not named as unread.
    """
    logs: list[bytes] = []
    for artifact_in in artifacts:
        if artifact_in.kind != ArtifactKind.output_log:
            continue
        try:
            logs.append(base64.b64decode(artifact_in.content_base64, validate=True))
        except (binascii.Error, ValueError):
            continue
    if not logs:
        return None

    def _build() -> UploadWarning | None:
        sp_result = session.get(CalculationSPResult, calculation.id)
        return output_log_coverage_warning(
            calculation.type,
            has_sp_energy=sp_result is not None and sp_result.electronic_energy_hartree is not None,
            logs=logs,
            field=field,
        )

    return isolated_best_effort(session, _build, what="output log coverage check")
