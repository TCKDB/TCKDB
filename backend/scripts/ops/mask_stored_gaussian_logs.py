#!/usr/bin/env python
"""Replace the Gaussian output logs stored before masking moved to upload with their masked copies.

An upload masks a Gaussian log's timing values before it is stored. This does the same to what was stored earlier: for
each stored object that is a Gaussian log with timing values, it writes the masked object, repoints every artifact row
of the old digest at it, and records the old digest as the row's ``original_sha256`` with the rule and its version.
Row ids, public refs, filenames, owners and times are untouched. The old object is left in the store, unreferenced; the
orphan sweep (``verify_artifact_integrity.py --reclaim-orphans``) is what removes it, later.

Take a database backup and an object-store backup first. Say whether the run writes: ``--dry-run`` reads every
candidate object and reports what would change, ``--apply`` changes it. On a database whose name is not ``tckdb_test*``
``--apply`` also needs ``--i-know-this-is-deployed``.

    python backend/scripts/ops/mask_stored_gaussian_logs.py --dry-run
    python backend/scripts/ops/mask_stored_gaussian_logs.py --apply --i-know-this-is-deployed
    python backend/scripts/ops/mask_stored_gaussian_logs.py --apply --i-know-this-is-deployed --limit 100

Each digest is one transaction. The masked object is written and verified first and the rows are switched after, so a
run can be interrupted at any point: a row always points at an object that exists, and a masked object left without
rows is reused by the next run. A repeat finds nothing left to do. Stop the API, or accept that uploads during the run
are picked up on the next one.

The rows of a calculation that was ever approved are guarded against change. For those the transaction declares an
``accepted_science_repair`` naming the columns it writes, which needs the database owner role; the database records
each changed row. Their stored reviews and reproducibility assessments read stale afterwards, because the artifact's
digest is part of what they cover; ``accepted_calculations`` in the report counts them.

A digest whose latest integrity observation is a break, or whose object cannot be read, is skipped and reported.

Afterwards, unless ``--sha256`` limits the run, it removes the uploaded file bodies from the stored request of every
finished upload job (``job_payloads`` in the report); a queued or running job keeps its request.

Exit codes: 0 done (or dry run); 1 at least one digest was skipped or failed; 2 refused.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import Text, cast, func, select, text, update  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.db.models.calculation import CalculationArtifact  # noqa: E402
from app.db.models.common import ArtifactStorageEncoding, UploadJobStatus  # noqa: E402
from app.db.models.upload_job import UploadJob  # noqa: E402
from app.services import artifact_storage  # noqa: E402
from app.services.artifact_compression import enqueue, lock_digest_for_reference  # noqa: E402
from app.services.artifact_integrity import digests_with_recorded_breaks  # noqa: E402
from app.services.artifact_masking import mask_for_storage  # noqa: E402
from app.services.upload_job_payload import holds_artifact_content, without_artifact_content  # noqa: E402

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2

#: The revision recorded on the repair declaration of an approved calculation's artifact rows.
REPAIR_REVISION = "c2e8a5d7f419"
_REPAIR_COLUMNS = (
    "uri",
    "sha256",
    "bytes",
    "storage_encoding",
    "stored_bytes",
    "original_sha256",
    "masking_rule",
    "masking_rule_version",
)

_FINISHED = (UploadJobStatus.complete, UploadJobStatus.failed)
_JOB_BATCH = 100

_TEST_DB_NAME = re.compile(r"^tckdb_test(?:_[A-Za-z0-9_]+)?$")


class _Skipped(Exception):
    """A digest left alone, with the reason."""


@dataclass(frozen=True)
class Candidate:
    sha256: str
    rows: int
    encoding: ArtifactStorageEncoding
    expected_bytes: int


def plan(session: Session, *, sha256: str | None, limit: int | None) -> list[Candidate]:
    """Digests with a row that records no original, oldest first.

    A digest whose rows all record one was written by an upload that masked it already.
    """
    statement = (
        select(
            CalculationArtifact.sha256,
            func.count(),
            func.min(CalculationArtifact.id),
        )
        .group_by(CalculationArtifact.sha256)
        .having(func.bool_or(CalculationArtifact.original_sha256.is_(None)))
        .order_by(func.min(CalculationArtifact.id))
    )
    if sha256:
        statement = statement.where(CalculationArtifact.sha256 == sha256)
    found = session.execute(statement).all()
    todo = []
    for sha, rows, first_id in found[:limit] if limit is not None else found:
        first = session.execute(
            select(CalculationArtifact.storage_encoding, CalculationArtifact.bytes).where(
                CalculationArtifact.id == first_id
            )
        ).one()
        todo.append(Candidate(sha, int(rows), ArtifactStorageEncoding(first.storage_encoding), int(first.bytes)))
    return todo


def _accepted_calculations(session: Session, sha256: str) -> int:
    return int(
        session.scalar(
            text(
                "SELECT count(DISTINCT calculation_id) FROM calculation_artifact WHERE sha256 = :sha "
                "AND public.tckdb_record_is_accepted(CAST('calculation' AS submission_record_type), calculation_id)"
            ),
            {"sha": sha256},
        )
        or 0
    )


def _declare_repair(session: Session) -> None:
    session.execute(
        text(
            "INSERT INTO accepted_science_repair (target_table, declared_columns, alembic_revision, reason) "
            "VALUES ('calculation_artifact', CAST(:columns AS text[]), :revision, :reason)"
        ),
        {
            "columns": "{" + ",".join(_REPAIR_COLUMNS) + "}",
            "revision": REPAIR_REVISION,
            "reason": (
                "Replace a stored Gaussian output log with its timing-masked copy "
                f"(columns: {', '.join(_REPAIR_COLUMNS)}); no measured, computed or declared scientific value changes."
            ),
        },
    )


def _switch_rows(session: Session, old_sha: str, new_sha: str, masked: bytes, uri: str, applied) -> int:
    """Repoint every row of ``old_sha`` at the masked object; returns how many rows moved."""
    locked = session.execute(
        select(CalculationArtifact.id).where(CalculationArtifact.sha256 == old_sha).with_for_update()
    ).all()
    if not locked:
        return 0
    if _accepted_calculations(session, old_sha):
        _declare_repair(session)
    session.execute(
        update(CalculationArtifact)
        .where(CalculationArtifact.sha256 == old_sha)
        .values(
            sha256=new_sha,
            bytes=len(masked),
            uri=uri,
            storage_encoding=ArtifactStorageEncoding.identity,
            stored_bytes=None,
            original_sha256=old_sha,
            masking_rule=applied.rule,
            masking_rule_version=applied.version,
        )
        .execution_options(synchronize_session=False)
    )
    enqueue(session, new_sha)
    return len(locked)


def scrub_job_payloads(session_factory, *, apply: bool) -> int:
    """Remove the uploaded file bodies from the stored request of every finished upload job; returns how many.

    A queued or running job keeps its request: it still has to be run. Each batch is its own transaction, and a job
    already scrubbed is not found again.
    """
    with session_factory() as session:
        ids = [
            str(job_id)
            for job_id in session.scalars(
                select(UploadJob.id)
                .where(
                    UploadJob.status.in_(_FINISHED),
                    cast(UploadJob.payload, Text).like('%"content_base64"%'),
                )
                .order_by(UploadJob.created_at, UploadJob.id)
            )
        ]
    if not apply:
        return len(ids)
    scrubbed = 0
    for start in range(0, len(ids), _JOB_BATCH):
        with session_factory() as session:
            with session.begin():
                for job in session.scalars(
                    select(UploadJob).where(UploadJob.id.in_(ids[start : start + _JOB_BATCH])).with_for_update()
                ):
                    if job.status in _FINISHED and holds_artifact_content(job.payload):
                        job.payload = without_artifact_content(job.payload)
                        scrubbed += 1
                session.flush()
    return scrubbed


def run(
    session_factory,
    *,
    apply: bool,
    sha256: str | None = None,
    limit: int | None = None,
    client=None,
    bucket: str | None = None,
    out=print,
) -> int:
    client = client or artifact_storage._get_s3_client()
    bucket = bucket or artifact_storage.S3_BUCKET
    with session_factory() as session:
        todo = plan(session, sha256=sha256, limit=limit)
    out(f"bucket={bucket} candidates={len(todo)} mode={'apply' if apply else 'dry-run'}")

    masked_digests = rows_moved = unchanged = failed = accepted = 0
    for candidate in todo:
        sha = candidate.sha256
        try:
            with session_factory() as session:
                with session.begin():
                    if sha in digests_with_recorded_breaks(session, [sha]):
                        raise _Skipped("the object has a recorded break in custody")
                    content = artifact_storage.load_artifact_bytes(
                        sha,
                        encoding=candidate.encoding,
                        expected_bytes=candidate.expected_bytes,
                        client=client,
                        bucket=bucket,
                    )
                    masked, applied = mask_for_storage(content)
                    if applied is None:
                        unchanged += 1
                        out(f"  unchanged {sha}")
                        continue
                    new_sha = hashlib.sha256(masked).hexdigest()
                    approved = _accepted_calculations(session, sha)
                    if not apply:
                        masked_digests += 1
                        rows_moved += candidate.rows
                        accepted += approved
                        out(f"  would mask {sha} -> {new_sha} (rows={candidate.rows}, accepted_calculations={approved})")
                        continue
                    for digest in sorted({sha, new_sha}):
                        lock_digest_for_reference(session, digest)
                    uri = artifact_storage.store_artifact(masked, new_sha, client=client, bucket=bucket)
                    moved = _switch_rows(session, sha, new_sha, masked, uri, applied)
            if apply:
                masked_digests += 1
                rows_moved += moved
                accepted += approved
                out(f"  masked {sha} -> {new_sha} (rows={moved}, accepted_calculations={approved})")
        except Exception as exc:  # one digest's trouble must not stop the rest
            failed += 1
            out(f"  FAILED {sha}: {exc}" if isinstance(exc, _Skipped) else f"  FAILED {sha}: {type(exc).__name__}: {exc}")
    label = "masked" if apply else "would_mask"
    out(
        f"summary {label}={masked_digests} rows={rows_moved} unchanged={unchanged} failed={failed} "
        f"accepted_calculations={accepted}"
    )
    if sha256 is None:
        try:
            jobs = scrub_job_payloads(session_factory, apply=apply)
            out(f"job_payloads {'scrubbed' if apply else 'would_scrub'}={jobs}")
        except Exception as exc:
            failed += 1
            out(f"  FAILED job payloads: {type(exc).__name__}: {exc}")
    if not apply:
        out("dry run: nothing was written; run with --apply to mask")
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
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="report what would change; write nothing")
    mode.add_argument("--apply", action="store_true", help="mask the stored logs")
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
