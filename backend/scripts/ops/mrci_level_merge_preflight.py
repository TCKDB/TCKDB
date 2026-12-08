#!/usr/bin/env python
"""Report what the MRCI levels revision (``b8d4f2a6c1e3``) would merge. Nothing is left written.

Runs ``app.services.mrci_level_merge.merge_mrci_levels``, the function the migration runs, in a transaction that is
rolled back, and prints:

* ``merges``: each level that would be merged away, and the level it is merged into, by public ref and content;
* ``rehashed``: each level that would take the hash its group needs (the oldest of a group that holds none, or a level
  that is alone under another spelling);
* ``moved``: how many references of each table column would move to the kept level;
* ``repaired``: the tables whose accepted rows would move under a declared repair (one ``accepted_science_repair`` row
  each);
* ``schemes_reunited``: declared composite schemes that cite a level this run merges or rehashes and would be reunited
  with the scheme their re-derived hash names (a new scheme and declared level, the stale declared level merged into it);
* ``stops``: groups and schemes the migration would stop on, by public ref, each with its reason.

The reproducibility assessment of a record whose level is merged or rehashed reads ``stale`` on a public read until it
is evaluated again (``POST /reproducibility-assessments/{record_type}/{record_handle}/evaluate``, curator or admin).

It needs a database role that can write: the rolled-back transaction performs the changes. The report is the same after
the upgrade as before it, so it can also be run on an upgraded database (it then finds nothing).

Exit status: 0 nothing to merge, 1 merges and no stop, 2 the migration would stop.

Usage::

    python backend/scripts/ops/mrci_level_merge_preflight.py [--json]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy.orm import Session  # noqa: E402

from app.services.mrci_level_merge import merge_mrci_levels  # noqa: E402

REVISION = "b8d4f2a6c1e3"


def build_report(session: Session) -> dict:
    report = merge_mrci_levels(session.connection(), revision=REVISION, apply=False)
    return {
        "levels_examined": report.examined,
        "merges": list(report.merges),
        "rehashed": list(report.rehashed),
        "moved": dict(sorted(report.moved.items())),
        "repaired": sorted(report.repaired),
        "schemes_reunited": report.schemes_reunited,
        "stops": list(report.problems),
    }


def _print(report: dict) -> None:
    print(f"levels of theory spelled as an MRCI method: {report['levels_examined']}")
    print(f"merges: {len(report['merges'])}")
    for line in report["merges"]:
        print(f"  {line}")
    print(f"rehashed: {len(report['rehashed'])}")
    for line in report["rehashed"]:
        print(f"  {line}")
    print("references moved:")
    for key, count in report["moved"].items():
        print(f"  {key}: {count}")
    print(f"tables repaired (accepted rows move under a declared repair): {report['repaired']}")
    print(f"composite schemes reunited: {report['schemes_reunited']}")
    print(f"stops: {len(report['stops'])}")
    for stop in report["stops"]:
        print(f"  {stop}")


def main() -> int:
    from app.api.deps import SessionLocal

    as_json = "--json" in sys.argv[1:]
    with SessionLocal() as session:
        report = build_report(session)
        session.rollback()
    if as_json:
        print(json.dumps(report, indent=2))
    else:
        _print(report)
    if report["stops"]:
        return 2
    return 1 if report["merges"] or report["rehashed"] or report["schemes_reunited"] else 0


if __name__ == "__main__":
    sys.exit(main())
