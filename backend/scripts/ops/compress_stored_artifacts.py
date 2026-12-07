#!/usr/bin/env python
"""Store the artifacts already in the object store zstd-compressed.

New uploads are compressed by the background worker. This converts what was stored before it, and with ``--to-raw``
converts back (required before downgrading past the storage-encoding revision).

Take a database backup and an object-store backup first. By default nothing is written: the run prints the target
and what it would convert. ``--apply`` converts; on a database whose name is not ``tckdb_test*`` it also needs
``--i-know-this-is-deployed``.

    python backend/scripts/ops/compress_stored_artifacts.py                  # dry run
    python backend/scripts/ops/compress_stored_artifacts.py --apply --i-know-this-is-deployed
    python backend/scripts/ops/compress_stored_artifacts.py --apply --i-know-this-is-deployed --limit 100
    python backend/scripts/ops/compress_stored_artifacts.py --to-raw --apply --i-know-this-is-deployed

For each digest the compressed object is written beside the raw one and read back; it must decompress to the original
SHA-256. Only then are the database rows switched, and only after that is the raw object deleted. Every committed row
therefore always points at an object that exists and decodes to its digest, so a run can be interrupted at any point and
repeated. A repeat finds nothing left to do. Stop the API and worker, or accept that uploads during the run are picked
up on the next one.

SeaweedFS and MinIO give back disk space only after their own compaction or vacuum runs.

Exit codes: 0 done (or dry run); 1 at least one object could not be converted.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.db.models.calculation import CalculationArtifact  # noqa: E402
from app.db.models.common import ArtifactStorageEncoding  # noqa: E402
from app.services import artifact_compression as compression  # noqa: E402
from app.services import artifact_storage  # noqa: E402
from app.services.artifact_compression import CompactionOutcome  # noqa: E402

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2

_TEST_DB_NAME = re.compile(r"^tckdb_test(?:_[A-Za-z0-9_]+)?$")

_FAILURES = (CompactionOutcome.source_corrupt, CompactionOutcome.source_missing)


def plan(session: Session, *, to_raw: bool, sha256: str | None, limit: int | None) -> list[tuple[str, int]]:
    """``(digest, raw bytes)`` still to convert, oldest first.

    Converting to zstd also covers digests left in the queue, which is how a run that died after switching the rows
    finishes: its raw object is still there to delete.
    """
    source = ArtifactStorageEncoding.zstd if to_raw else ArtifactStorageEncoding.identity
    statement = (
        select(CalculationArtifact.sha256, func.min(CalculationArtifact.bytes))
        .where(CalculationArtifact.storage_encoding == source)
        .group_by(CalculationArtifact.sha256)
        .order_by(func.min(CalculationArtifact.id))
    )
    if sha256:
        statement = statement.where(CalculationArtifact.sha256 == sha256)
    todo = [(sha, int(size)) for sha, size in session.execute(statement)]
    if not to_raw:
        known = {sha for sha, _ in todo}
        for sha in compression.queued_digests(session):
            if sha not in known and (sha256 is None or sha == sha256):
                todo.append((sha, 0))
    return todo[:limit] if limit is not None else todo


def run(
    session_factory,
    *,
    apply: bool,
    to_raw: bool,
    sha256: str | None = None,
    limit: int | None = None,
    client=None,
    bucket: str | None = None,
    out=print,
) -> int:
    client = client or artifact_storage._get_s3_client()
    bucket = bucket or artifact_storage.S3_BUCKET
    with session_factory() as session:
        todo = plan(session, to_raw=to_raw, sha256=sha256, limit=limit)
    direction = "uncompressed" if to_raw else "zstd-compressed"
    out(f"bucket={bucket} to_convert={len(todo)} raw_bytes={sum(size for _, size in todo)} target={direction}")
    if not apply:
        for sha, size in todo:
            out(f"  would convert {sha} ({size} bytes)")
        out("dry run: nothing was written; run with --apply to convert")
        return EXIT_OK

    failures = converted = 0
    for sha, _size in todo:
        try:
            if to_raw:
                outcome = compression.expand_digest(sha, session_factory=session_factory, client=client, bucket=bucket)
            else:
                with session_factory() as session:
                    with session.begin():
                        compression.enqueue(session, sha)
                outcome = compression.compact_claimed(
                    sha, session_factory=session_factory, client=client, bucket=bucket
                )
        except Exception as exc:  # one object's trouble must not stop the rest
            failures += 1
            out(f"  FAILED {sha}: {type(exc).__name__}: {exc}")
            continue
        if outcome in _FAILURES:
            failures += 1
        elif outcome is CompactionOutcome.converted:
            converted += 1
        out(f"  {outcome.value} {sha}")
    out(f"converted={converted} failed={failures} total={len(todo)}")
    return EXIT_FAILED if failures else EXIT_OK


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
    parser.add_argument("--apply", action="store_true", help="convert; without it nothing is written")
    parser.add_argument(
        "--i-know-this-is-deployed",
        action="store_true",
        help="required alongside --apply on a database whose name does not match tckdb_test*",
    )
    parser.add_argument("--to-raw", action="store_true", help="convert back to uncompressed objects")
    parser.add_argument("--limit", type=int, default=None, help="convert at most this many digests")
    parser.add_argument("--sha256", default=None, help="convert only this digest")
    args = parser.parse_args(argv)

    from app.api.config import settings
    from app.api.deps import SessionLocal

    reason = refusal(apply=args.apply, db_name=settings.db_name, acknowledged=args.i_know_this_is_deployed)
    if reason:
        print(reason, file=sys.stderr)
        return EXIT_REFUSED

    engine = SessionLocal.kw["bind"]
    print(f"database={engine.url.render_as_string(hide_password=True)} endpoint={artifact_storage.S3_ENDPOINT_URL}")
    return run(
        SessionLocal,
        apply=args.apply,
        to_raw=args.to_raw,
        sha256=args.sha256,
        limit=args.limit,
    )


if __name__ == "__main__":
    sys.exit(main())
