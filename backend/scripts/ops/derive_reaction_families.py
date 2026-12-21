#!/usr/bin/env python
"""Derive and keep the reaction families of every reaction entry whose kept derivation is missing or out of date.

A reaction entry's derived families (``reaction_entry_family_derivation`` and ``reaction_entry_derived_family``) are
written when the entry is deposited. This script writes them for the entries that have none (every entry that was
deposited before the tables existed, or restored from an archive) and for the entries whose kept derivation was
computed under another method version or other family data, or from structures or atom maps the entry no longer has.
Run it once after the tables are created and again after any change to the family rules or data.

An entry is in one of four states:

* ``current``: kept under the current method version and family data, from the entry's present inputs.
* ``missing``: nothing is kept.
* ``stale_version``: kept under another method version or other family data.
* ``stale_inputs``: kept under the current version, from other structures or atom maps.

**Idempotent by construction.** The scope is the entries not ``current``; every entry this script writes is ``current``
afterwards, so a second run (``--apply`` or not) finds nothing left to do. The migration that creates the tables does
not run the derivation; this script does.

Usage::

    # Count only -- the default. Writes nothing.
    python backend/scripts/ops/derive_reaction_families.py

    # Same, spelled explicitly.
    python backend/scripts/ops/derive_reaction_families.py --dry-run

    # Write it, a batch at a time (one commit per batch).
    python backend/scripts/ops/derive_reaction_families.py --apply [--batch-size 500]

    # --apply against a database whose name is not tckdb_test* (a real, deployed database) refuses unless this is also
    # passed:
    python backend/scripts/ops/derive_reaction_families.py --apply --i-know-this-is-deployed

No reaction entry id, or any other database key, is printed: only counts.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import select  # noqa: E402

import app.services.scientific_read  # noqa: E402,F401  (loads the read services before the derivation module)
from app.db.models.reaction import ReactionEntry  # noqa: E402
from app.services.reaction_family_storage import (  # noqa: E402
    CAUSE_CURRENT,
    CAUSE_MISSING,
    CAUSE_STALE_INPUTS,
    CAUSE_STALE_VERSION,
    copy_causes,
    store_family_derivations,
)

#: The test-harness's database naming: ``tckdb_test`` with an optional suffix. Anchored at both ends, so
#: ``tckdb_test-prod`` or ``tckdb_testing_real`` do not pass as a test database by accident.
_TEST_DB_NAME = re.compile(r"^tckdb_test(?:_[A-Za-z0-9_]+)?$")

_STATES = (CAUSE_CURRENT, CAUSE_MISSING, CAUSE_STALE_VERSION, CAUSE_STALE_INPUTS)


def _entry_id_batches(session, batch_size: int):
    """Every reaction entry id, ascending, ``batch_size`` at a time (keyset paged, so a write does not skip any)."""
    last = 0
    while True:
        ids = list(
            session.scalars(
                select(ReactionEntry.id).where(ReactionEntry.id > last).order_by(ReactionEntry.id).limit(batch_size)
            )
        )
        if not ids:
            return
        yield ids
        last = ids[-1]


def run(session, *, apply: bool, batch_size: int, commit) -> tuple[Counter[str], int]:
    """Classify every reaction entry and, with ``apply``, derive the ones that are not current.

    :param commit: called after each batch that wrote (``session.commit`` for the script; a test passes its own).
    :returns: the number of entries found in each state before the run, and how many could not be derived.
    """
    found: Counter[str] = Counter()
    failed = 0
    for ids in _entry_id_batches(session, batch_size):
        _, causes = copy_causes(session, ids)
        found.update(causes.values())
        if not apply:
            continue
        todo = [i for i in ids if causes[i] != CAUSE_CURRENT]
        if todo:
            failed += len(todo) - store_family_derivations(session, todo)
            commit()
    return found, failed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="derive and keep the families. Without this: a dry run.")
    parser.add_argument(
        "--dry-run", action="store_true", help="count without writing (the default; accepted explicitly too)"
    )
    parser.add_argument(
        "--i-know-this-is-deployed",
        action="store_true",
        help="required alongside --apply to run against a database whose name does not match tckdb_test*",
    )
    parser.add_argument("--batch-size", type=int, default=500, help="entries derived and committed per batch")
    args = parser.parse_args()

    if args.apply and args.dry_run:
        print("--apply and --dry-run are mutually exclusive.", file=sys.stderr)
        return 2
    if args.batch_size < 1:
        print("--batch-size must be at least 1.", file=sys.stderr)
        return 2

    from app.api.config import settings
    from app.api.deps import SessionLocal

    if args.apply and not _TEST_DB_NAME.match(settings.db_name) and not args.i_know_this_is_deployed:
        print(
            "Refusing --apply: the configured database does not match "
            f"{_TEST_DB_NAME.pattern!r} (a test database). If this is intentionally a deployed database, pass "
            "--i-know-this-is-deployed as well.",
            file=sys.stderr,
        )
        return 2

    with SessionLocal() as session:
        found, failed = run(session, apply=args.apply, batch_size=args.batch_size, commit=session.commit)

    total = sum(found.values())
    print(f"{total} reaction entries.")
    for state in _STATES:
        print(f"  {state}: {found.get(state, 0)}")
    todo = total - found.get(CAUSE_CURRENT, 0)
    if args.apply:
        print(f"Derived {todo - failed} of {todo} entries that were not current.")
        if failed:
            print(f"{failed} could not be derived and stay as they were; see the log.", file=sys.stderr)
            return 1
    else:
        print(f"Dry run -- {todo} entries would be derived. Re-run with --apply to write.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
