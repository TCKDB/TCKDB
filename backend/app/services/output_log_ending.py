"""Warn when a stored output log does not end the way its program ends a finished run.

Each ``output_log`` is judged by itself on the bytes the depositor sent (after decompression, before masking), with
:func:`tckdb_schemas.output_log_ending.judge_output_log_ending`. A failed or unfinished calculation may be deposited
on purpose, so this only warns: nothing is refused and no stored value changes.

The context names the stored artifact by its public ref, so that two cut logs of one calculation are two warnings.
"""

from __future__ import annotations

import base64
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.orm import Session
from tckdb_schemas.output_log_ending import OutputLogEnding, OutputLogVerdict, judge_output_log_ending
from tckdb_schemas.upload_warning import UploadWarning

from app.db.models.calculation import CalculationArtifact
from app.db.models.common import ArtifactKind
from app.schemas.fragments.artifact import ArtifactIn
from app.services.best_effort import isolated_best_effort

W_OUTPUT_LOG_CUT_OFF = "output_log_cut_off"
W_OUTPUT_LOG_ENDS_IN_FAILURE = "output_log_ends_in_failure"
OUTPUT_LOG_ENDING_CODES = frozenset({W_OUTPUT_LOG_CUT_OFF, W_OUTPUT_LOG_ENDS_IN_FAILURE})

_CODE_OF_VERDICT = {
    OutputLogVerdict.cut_off: W_OUTPUT_LOG_CUT_OFF,
    OutputLogVerdict.failed: W_OUTPUT_LOG_ENDS_IN_FAILURE,
}


@dataclass(frozen=True)
class JudgedLog:
    """One stored output log of a batch: its position in the request, its row and what its ending says."""

    index: int
    artifact_in: ArtifactIn
    row: CalculationArtifact
    ending: OutputLogEnding


def ending_warning(
    ending: OutputLogEnding, *, artifact_ref: str, filename: str, field: str
) -> UploadWarning | None:
    """The warning a log with this ending earns, or ``None`` when it is complete or not judged."""
    code = _CODE_OF_VERDICT.get(ending.verdict)
    if code is None:
        return None
    return UploadWarning.from_code(
        field=field,
        code=code,
        context={
            "program": ending.program,
            "artifact_ref": artifact_ref,
            "depositor_supplied": {"filename": filename},
        },
    )


def judge_output_logs(
    session: Session, artifacts: Sequence[ArtifactIn], rows: Sequence[CalculationArtifact]
) -> list[JudgedLog]:
    """Judge each output log of a batch; ``rows`` are the stored rows in the order of ``artifacts``. Never raises."""
    judged: list[JudgedLog] = []
    for index, (artifact_in, row) in enumerate(zip(artifacts, rows, strict=True)):
        if artifact_in.kind != ArtifactKind.output_log:
            continue
        ending = isolated_best_effort(
            session,
            lambda artifact_in=artifact_in: judge_output_log_ending(
                base64.b64decode(artifact_in.content_base64, validate=True)
            ),
            what="output log ending check",
        )
        if ending is not None:
            judged.append(JudgedLog(index, artifact_in, row, ending))
    return judged


def output_log_ending_warnings(judged: Sequence[JudgedLog], *, field: str = "artifacts") -> list[UploadWarning]:
    """The warnings of the judged logs; ``field`` locates the batch's artifact list in the payload."""
    warnings = [
        ending_warning(
            log.ending,
            artifact_ref=log.row.public_ref,
            filename=log.artifact_in.filename,
            field=f"{field}[{log.index}]",
        )
        for log in judged
    ]
    return [warning for warning in warnings if warning is not None]
