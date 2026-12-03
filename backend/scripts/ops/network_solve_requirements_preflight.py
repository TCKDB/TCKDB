#!/usr/bin/env python
"""Report what the network solve method revision (``e8c4a2f6d1b7``) would do. Read-only.

Calls ``app.services.network_solve_requirements.plan_network_solve_requirements``, the function the migration runs,
in a read-only transaction, and prints:

* ``respelled``: solves whose stored method text becomes a token (``'Modified strong collision'`` to
  ``modified_strong_collision``), by solve public ref;
* ``respelled_approved``: the public refs of the respelled solves that were ever approved. The migration respells
  these under a declared repair (one ``accepted_science_repair`` row, one change row per solve);
* ``stops``: solves that would stop the migration, by solve public ref, each with its reasons: a method text that is a
  spelling of no token, the method ``other`` with no note, or a computed solve with no software release, a software
  release with no version, no method or no bath gas.

A solve in ``stops`` has to be corrected or deleted and deposited again before the upgrade. The report is the same
after the upgrade as before it, so it can also be run on an upgraded database.

Exit status: 0 nothing to respell and nothing stops, 1 respellings and no stop, 2 the migration would stop.

Usage::

    python backend/scripts/ops/network_solve_requirements_preflight.py [--json]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.services.network_solve_requirements import plan_network_solve_requirements  # noqa: E402


def build_report(session: Session) -> dict:
    plan = plan_network_solve_requirements(session.connection())
    return {
        "solves_examined": plan.examined,
        "respelled": [
            {"network_solve_ref": ref, "stored": stored, "token": token} for ref, stored, token in plan.respelled
        ],
        "respelled_approved": list(plan.respelled_approved),
        "stops": list(plan.problems),
    }


def _print(report: dict) -> None:
    print(f"network solves examined: {report['solves_examined']}")
    print(f"respelled: {len(report['respelled'])}")
    for row in report["respelled"]:
        print(f"  {row['network_solve_ref']}: {row['stored']!r} -> {row['token']}")
    print(f"respelled, approved (declared repair): {len(report['respelled_approved'])}")
    for ref in report["respelled_approved"]:
        print(f"  {ref}")
    print(f"stops: {len(report['stops'])}")
    for stop in report["stops"]:
        print(f"  {stop}")


def main() -> int:
    from app.api.deps import SessionLocal

    as_json = "--json" in sys.argv[1:]
    with SessionLocal() as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        report = build_report(session)
        session.rollback()
    if as_json:
        print(json.dumps(report, indent=2))
    else:
        _print(report)
    if report["stops"]:
        return 2
    return 1 if report["respelled"] else 0


if __name__ == "__main__":
    sys.exit(main())
