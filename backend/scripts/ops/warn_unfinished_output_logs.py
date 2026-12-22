#!/usr/bin/env python
"""Judge how the output logs already stored end, and warn on the calculations whose logs are cut off or failed.

An upload judges each ``output_log`` it stores. This does the same for what was stored earlier. Each stored object is
read once, one at a time, and judged with :func:`tckdb_schemas.output_log_ending.judge_output_log_ending`; the answer
is the same on a masked copy as on the file as sent. The report counts the logs per program (complete, failed, cut off,
not judged) and names the calculations of the failed and cut-off ones by their public refs.

The run writes nothing unless ``--apply`` is given. On a database whose name is not ``tckdb_test*`` ``--apply`` also
needs ``--i-know-this-is-deployed``. A current warning marks its record in the review queue, so read the counts first.

    python backend/scripts/ops/warn_unfinished_output_logs.py
    python backend/scripts/ops/warn_unfinished_output_logs.py --apply --i-know-this-is-deployed
    python backend/scripts/ops/warn_unfinished_output_logs.py --limit 100

``--apply`` adds a warning for a failed or cut-off log that has none, under the submission the artifact is linked to
when it has one. It leaves a log alone when a warning of that kind was ever stored for it, retired ones included, or
when a complete log of the same program was attached to the calculation later, which retires the warning on the live
route. Each digest is one transaction, so a run can be interrupted and repeated.

A digest whose latest integrity observation is a break, or whose object cannot be read, is skipped and reported.

Exit codes: 0 done (or dry run); 1 at least one digest was skipped or failed; 2 refused.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402
from tckdb_schemas.output_log_ending import OutputLogEnding, OutputLogVerdict, judge_output_log_ending  # noqa: E402

from app.db.models.calculation import Calculation, CalculationArtifact  # noqa: E402
from app.db.models.common import ArtifactKind, ArtifactStorageEncoding  # noqa: E402
from app.db.models.common import SubmissionRecordType as RT  # noqa: E402
from app.db.models.deposit_warning import DepositWarning  # noqa: E402
from app.db.models.submission import Submission, SubmissionRecordLink  # noqa: E402
from app.services import artifact_storage  # noqa: E402
from app.services.artifact_integrity import digests_with_recorded_breaks  # noqa: E402
from app.services.deposit_ownership import ARTIFACT_AUTHORIZING_SUBMISSION_STATUSES  # noqa: E402
from app.services.deposit_warnings import insert_record_warning  # noqa: E402
from app.services.output_log_ending import ending_warning  # noqa: E402

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2

_TEST_DB_NAME = re.compile(r"^tckdb_test(?:_[A-Za-z0-9_]+)?$")
_VERDICTS = ("complete", "failed", "cut_off", "not_judged")


class _Skipped(Exception):
    """A digest left alone, with the reason."""


class _Judge:
    """The ending of each stored object, read once. Only the answers are kept, never the bytes."""

    def __init__(self, client, bucket: str) -> None:
        self._client = client
        self._bucket = bucket
        self._known: dict[str, OutputLogEnding] = {}

    def __call__(self, session: Session, sha256: str) -> OutputLogEnding:
        if sha256 not in self._known:
            if sha256 in digests_with_recorded_breaks(session, [sha256]):
                raise _Skipped("the object has a recorded break in custody")
            first = session.execute(
                select(CalculationArtifact.storage_encoding, CalculationArtifact.bytes)
                .where(CalculationArtifact.sha256 == sha256)
                .order_by(CalculationArtifact.id)
                .limit(1)
            ).one()
            content = artifact_storage.load_artifact_bytes(
                sha256,
                encoding=ArtifactStorageEncoding(first.storage_encoding),
                expected_bytes=int(first.bytes),
                client=self._client,
                bucket=self._bucket,
            )
            self._known[sha256] = judge_output_log_ending(content)
        return self._known[sha256]


def plan(session: Session, *, sha256: str | None, limit: int | None) -> list[str]:
    """Digests of the stored output logs, oldest first."""
    statement = (
        select(CalculationArtifact.sha256)
        .where(CalculationArtifact.kind == ArtifactKind.output_log)
        .group_by(CalculationArtifact.sha256)
        .order_by(func.min(CalculationArtifact.id))
        .limit(limit)
    )
    if sha256:
        statement = statement.where(CalculationArtifact.sha256 == sha256)
    return list(session.scalars(statement))


def _answered_later(session: Session, judge: _Judge, row: CalculationArtifact, program: str | None) -> bool:
    """Whether a complete log of ``program`` was attached to the calculation after ``row``."""
    later = session.scalars(
        select(CalculationArtifact.sha256).where(
            CalculationArtifact.calculation_id == row.calculation_id,
            CalculationArtifact.kind == ArtifactKind.output_log,
            CalculationArtifact.created_at > row.created_at,
        )
    ).all()
    for sha256 in later:
        ending = judge(session, sha256)
        if ending.program == program and ending.verdict == OutputLogVerdict.complete:
            return True
    return False


def _ever_warned(session: Session, row: CalculationArtifact, code: str) -> bool:
    """Whether a warning of ``code`` was ever stored for this artifact, retired or not."""
    return (
        session.scalar(
            select(DepositWarning.id)
            .where(
                DepositWarning.record_type == RT.calculation,
                DepositWarning.record_id == row.calculation_id,
                DepositWarning.code == code,
                DepositWarning.context["artifact_ref"].astext == row.public_ref,
            )
            .limit(1)
        )
        is not None
    )


def _submission_of(session: Session, row: CalculationArtifact) -> int | None:
    return session.scalar(
        select(Submission.id)
        .join(SubmissionRecordLink, SubmissionRecordLink.submission_id == Submission.id)
        .where(
            SubmissionRecordLink.record_type == RT.artifact,
            SubmissionRecordLink.record_id == row.id,
            Submission.status.in_(ARTIFACT_AUTHORIZING_SUBMISSION_STATUSES),
        )
        .order_by(Submission.id.desc())
        .limit(1)
    )


def run(
    session_factory,
    *,
    apply: bool = False,
    sha256: str | None = None,
    limit: int | None = None,
    client=None,
    bucket: str | None = None,
    out=print,
) -> int:
    client = client or artifact_storage._get_s3_client()
    bucket = bucket or artifact_storage.S3_BUCKET
    with session_factory() as session:
        digests = plan(session, sha256=sha256, limit=limit)
    out(f"bucket={bucket} digests={len(digests)} mode={'apply' if apply else 'dry-run'}")

    judge = _Judge(client, bucket)
    counts: dict[str, Counter] = {}
    failed = written = 0
    for digest in digests:
        try:
            with session_factory() as session:
                with session.begin():
                    ending = judge(session, digest)
                    found = session.execute(
                        select(CalculationArtifact, Calculation.public_ref)
                        .join(Calculation, Calculation.id == CalculationArtifact.calculation_id)
                        .where(
                            CalculationArtifact.sha256 == digest,
                            CalculationArtifact.kind == ArtifactKind.output_log,
                        )
                        .order_by(CalculationArtifact.id)
                    ).all()
                    added = 0
                    lines = []
                    for row, calculation_ref in found:
                        warning = ending_warning(
                            ending, artifact_ref=row.public_ref, filename=row.filename, field="artifacts"
                        )
                        if warning is None:
                            continue
                        lines.append(f"  {ending.verdict.value} program={ending.program} calculation={calculation_ref}")
                        if not apply or _ever_warned(session, row, warning.code):
                            continue
                        if _answered_later(session, judge, row, ending.program):
                            continue
                        insert_record_warning(
                            session,
                            submission_id=_submission_of(session, row),
                            record_type=RT.calculation,
                            record_id=row.calculation_id,
                            warning=warning,
                            written_by=None,
                        )
                        added += 1
            counts.setdefault(ending.program or "unknown", Counter())[ending.verdict.value] += len(found)
            written += added
            for line in lines:
                out(line)
        except Exception as exc:  # one digest's trouble must not stop the rest
            failed += 1
            out(f"  FAILED {digest}: {exc}" if isinstance(exc, _Skipped) else f"  FAILED {digest}: {type(exc).__name__}: {exc}")
    for program in sorted(counts):
        out(f"program={program} " + " ".join(f"{verdict}={counts[program][verdict]}" for verdict in _VERDICTS))
    if not apply:
        out("dry run: nothing was written; run with --apply to store the warnings")
    out(f"summary written={written} failed={failed}")
    return EXIT_FAILED if failed else EXIT_OK


def refusal(*, apply: bool, db_name: str, acknowledged: bool) -> str | None:
    """Why ``--apply`` must not run against ``db_name``; ``None`` when it may."""
    if apply and not acknowledged and not _TEST_DB_NAME.match(db_name):
        return (
            f"Refusing --apply: the configured database {db_name!r} does not match {_TEST_DB_NAME.pattern!r} "
            "(a test database). If this is intentionally a deployed database, pass --i-know-this-is-deployed as well."
        )
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--apply", action="store_true", help="store the warnings; without it nothing is written")
    parser.add_argument(
        "--i-know-this-is-deployed",
        action="store_true",
        help="required alongside --apply on a database whose name does not match tckdb_test*",
    )
    parser.add_argument("--limit", type=int, default=None, help="look at at most this many digests")
    parser.add_argument("--sha256", default=None, help="look only at this digest")
    args = parser.parse_args(argv)

    from app.api.config import settings
    from app.api.deps import SessionLocal

    reason = refusal(apply=args.apply, db_name=settings.db_name, acknowledged=args.i_know_this_is_deployed)
    if reason:
        print(reason, file=sys.stderr)
        return EXIT_REFUSED

    engine = SessionLocal.kw["bind"]
    print(f"database={engine.url.render_as_string(hide_password=True)} endpoint={artifact_storage.S3_ENDPOINT_URL}")
    return run(SessionLocal, apply=args.apply, sha256=args.sha256, limit=args.limit)


if __name__ == "__main__":
    sys.exit(main())
