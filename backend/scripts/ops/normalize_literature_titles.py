#!/usr/bin/env python
"""Normalise the markup and whitespace of stored registry titles. No network call.

Crossref titles carry JATS/HTML inline markup, pretty-printed with newlines and indentation. New titles are
normalised when they are stored (``app.services.literature_title``); this applies the same normalisation to the rows
stored before that. It changes ``title`` only, and only on rows whose ``title_source`` is ``resolved_metadata``: a
depositor-typed title is the depositor's and is never rewritten. It never touches ``doi``, ``isbn``, ``public_ref``
or ``title_source``, so every record citing a row keeps citing the same row.

Idempotent: a row whose title is already normalised is not selected for change, so a second run reports 0.

Usage::

    # Dry run -- the default. Reports, writes nothing.
    python backend/scripts/ops/normalize_literature_titles.py

    # Write the changes.
    python backend/scripts/ops/normalize_literature_titles.py --apply

    # --apply on a database not named tckdb_test* also needs:
    ... --apply --i-know-this-is-deployed

    # Narrow the run.
    ... --ref lit_...            one row

Database connection comes from the same ``DB_*`` environment variables as the API.
Prints public refs only, never titles or primary keys.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import select  # noqa: E402

from app.db.models.common import LiteratureTitleSource  # noqa: E402
from app.db.models.literature import Literature  # noqa: E402
from app.services.literature_title import normalize_title_markup  # noqa: E402

_BATCH = 200  # rows per commit

_TEST_DB_NAME = re.compile(r"^tckdb_test(?:_[A-Za-z0-9_]+)?$")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write the changes. Without this, the default is a dry run.")
    parser.add_argument("--dry-run", action="store_true", help="print the plan without writing (the default)")
    parser.add_argument(
        "--i-know-this-is-deployed",
        action="store_true",
        help="required alongside --apply on a database whose name does not match tckdb_test*",
    )
    parser.add_argument("--ref", default=None, help="a single literature public ref (lit_...)")
    args = parser.parse_args()

    if args.apply and args.dry_run:
        print("--apply and --dry-run are mutually exclusive.", file=sys.stderr)
        return 2

    from app.api.config import settings
    from app.api.deps import SessionLocal

    if args.apply and not _TEST_DB_NAME.match(settings.db_name) and not args.i_know_this_is_deployed:
        print(
            "Refusing --apply: the configured database does not match "
            f"{_TEST_DB_NAME.pattern!r} (a test database). If this is intentionally a deployed "
            "database, pass --i-know-this-is-deployed as well.",
            file=sys.stderr,
        )
        return 2

    with SessionLocal() as session:
        stmt = select(Literature).where(
            Literature.title_source == LiteratureTitleSource.resolved_metadata,
            Literature.title.is_not(None),
        )
        if args.ref is not None:
            stmt = stmt.where(Literature.public_ref == args.ref)
        rows = list(session.scalars(stmt.order_by(Literature.id)))

        changed = 0
        emptied = 0
        for row in rows:
            normalised = normalize_title_markup(row.title)
            if normalised == row.title:
                continue
            if not normalised:
                # Nothing but markup: leave the row for a person to look at rather than store an empty title.
                emptied += 1
                print(f"  {row.public_ref}  title would be empty after normalising: left unchanged")
                continue
            changed += 1
            print(f"  {row.public_ref}  {'normalised' if args.apply else 'would normalise'}")
            if args.apply:
                row.title = normalised
                if changed % _BATCH == 0:
                    session.commit()
        if args.apply:
            session.commit()

        verb = "changed" if args.apply else "would change"
        print(f"{len(rows)} registry-resolved row(s) examined: {changed} {verb}, {emptied} left unchanged (empty).")
        if not args.apply:
            print("Dry run -- nothing was written. Re-run with --apply to write.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
