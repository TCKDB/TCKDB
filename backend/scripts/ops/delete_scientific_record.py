#!/usr/bin/env python
"""Delete one scientific record, approved or never approved, through the audited path. Dry run by default.

Runs ``app.services.record_deletion.delete_scientific_record``, the function behind
``POST /api/v1/admin/record-deletions``, on the database named by the ``DB_*`` variables: the same inventory of rows,
the same refusals (cited, in a draft or published release, already deleted), the same audit row written first with a
JSON copy of everything removed, and a required reason. The actor is an existing active admin user.

It reads no column of the record through the ORM, so it runs on a database whose ``network_solve.me_method`` is still
free text. That is the case it is for: a solve that stops the ``e8c4a2f6d1b7`` upgrade is removed after
``alembic upgrade f4b9d2e6a1c8`` and before ``alembic upgrade head``.

A dry run performs the deletion in a transaction and rolls it back, so it prints the refusal or the rows an
``--apply`` would remove, and changes nothing. On a refusal it lists each citing record (its type, public ref and the
column that cites it) or the releases in the way, and exits 1. Remove or withdraw those first.

Exit status: 0 done (or dry run succeeded), 1 refused, 2 the command was not run (unknown or non-admin actor, a
database that is not ``tckdb_test*`` without ``--i-know-this-is-deployed``).

Usage::

    python scripts/ops/delete_scientific_record.py --actor <admin username> --reason "<why>" \\
        --record-type network_solve --public-ref <public ref>            # dry run
    python scripts/ops/delete_scientific_record.py ... --apply           # delete

    # --apply against a database whose name is not tckdb_test* also needs:
    python scripts/ops/delete_scientific_record.py ... --apply --i-know-this-is-deployed
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import select  # noqa: E402

from app.db.models.app_user import AppUser  # noqa: E402
from app.db.models.common import AppUserRole, SubmissionRecordType  # noqa: E402
from app.services.record_deletion import (  # noqa: E402
    DELETABLE_RECORD_TYPES,
    RecordDeletionError,
    delete_scientific_record,
    removed_row_counts,
)

#: The harness default is ``tckdb_test``, suffixed per branch or run. Anchored both ends.
_TEST_DB_NAME = re.compile(r"^tckdb_test(?:_[A-Za-z0-9_]+)?$")


def _print_refusal(error: RecordDeletionError) -> None:
    print(f"Refused: {error}", file=sys.stderr)
    for cited in error.context.get("cited_by", []):
        print(f"  cited by {cited['record_type']} {cited['public_ref']} via {cited['via']}", file=sys.stderr)
    for release in error.context.get("releases", []):
        print(f"  selected in published release {release['tag']} ({release['release_ref']})", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--actor", required=True, help="username of an active admin; recorded as the deleting user")
    parser.add_argument("--reason", required=True, help="why the record is deleted; kept in the audit row")
    parser.add_argument(
        "--record-type", required=True, choices=sorted(kind.value for kind in DELETABLE_RECORD_TYPES)
    )
    parser.add_argument("--public-ref", required=True)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="delete the record. Without this, the default is a dry run that changes nothing.",
    )
    parser.add_argument(
        "--i-know-this-is-deployed",
        action="store_true",
        help="required alongside --apply on a database not named tckdb_test*",
    )
    args = parser.parse_args(argv)

    from app.api.config import settings
    from app.api.deps import SessionLocal

    if args.apply and not _TEST_DB_NAME.match(settings.db_name) and not args.i_know_this_is_deployed:
        print(
            "Refusing --apply: the configured database does not match "
            f"{_TEST_DB_NAME.pattern!r}. If this is intentionally a deployed database, pass "
            "--i-know-this-is-deployed as well.",
            file=sys.stderr,
        )
        return 2
    reason = args.reason.strip()
    if not reason:
        print("Refusing: --reason is empty.", file=sys.stderr)
        return 2

    with SessionLocal() as session:
        actor = session.scalar(select(AppUser).where(AppUser.username == args.actor))
        if actor is None or not actor.is_active or actor.role is not AppUserRole.admin:
            print(f"Refusing: {args.actor!r} is not an active admin user.", file=sys.stderr)
            return 2
        try:
            deletion = delete_scientific_record(
                session,
                record_type=SubmissionRecordType(args.record_type),
                public_ref=args.public_ref.strip(),
                reason=reason,
                actor=actor,
            )
            counts = removed_row_counts(deletion)
            approved = deletion.first_approved_at
            chain = [f"{item['record_type']} {item['public_ref']}" for item in deletion.subject_chain]
        except RecordDeletionError as error:
            session.rollback()
            _print_refusal(error)
            return 1
        except BaseException:
            session.rollback()
            raise

        state = "never approved" if approved is None else f"first approved {approved.isoformat()}"
        print(f"{args.record_type} {args.public_ref}: {state}")
        if chain:
            print(f"  belongs to: {'; '.join(chain)}")
        print(f"  {'removed' if args.apply else 'would remove'} {sum(counts.values())} row(s):")
        for table, count in sorted(counts.items()):
            print(f"    {table}  {count}")
        if not args.apply:
            session.rollback()
            print("\nDry run -- nothing was deleted. Re-run with --apply to delete.")
            return 0
        session.commit()
        print("\nDeleted. The audit row is in record_deletion.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
