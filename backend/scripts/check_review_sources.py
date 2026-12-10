#!/usr/bin/env python
"""Count, per product record type, the approved records with a required source that is not approved. Read-only.

A statmech, thermo, kinetics, transport or network solve record is refused approval unless every source it rests on
is approved (:mod:`app.services.review_sources`). A record approved earlier, or whose source was reopened since, may not
meet that. Nothing is changed: the report says how many records a new approval would refuse.

Output: one row per record type with the number of ``approved`` records, those ``with_unapproved_sources``, and the
number of unapproved sources per review status. With ``--list`` each counted record is named by public ref with its
unapproved sources (record type, public ref, role and review status); row ids are never printed.

Exit status: always 0.

Usage::

    python backend/scripts/check_review_sources.py [--json] [--list]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.db.models.common import RecordReviewStatus  # noqa: E402
from app.db.models.record_review import RecordReview  # noqa: E402
from app.services.evidence_basis import PRODUCT_RECORD_TYPES  # noqa: E402
from app.services.record_refs import resolve_record_public_refs  # noqa: E402
from app.services.review_sources import unapproved_required  # noqa: E402

_BATCH = 1000


def build_report(session: Session) -> dict:
    """``{record_type: counts}`` for every product record type, and ``records`` for the counted ones."""
    by_type: dict[str, dict] = {}
    records: list[dict] = []
    for record_type in sorted(PRODUCT_RECORD_TYPES, key=lambda kind: kind.value):
        ids = list(
            session.scalars(
                select(RecordReview.record_id)
                .where(RecordReview.record_type == record_type, RecordReview.status == RecordReviewStatus.approved)
                .order_by(RecordReview.record_id)
            )
        )
        counts: dict = {"approved": len(ids), "with_unapproved_sources": 0, "by_source_status": {}}
        counted: list[tuple[int, list[dict[str, str]]]] = []
        for start in range(0, len(ids), _BATCH):
            keys = [(record_type, record_id) for record_id in ids[start : start + _BATCH]]
            for (_, record_id), sources in unapproved_required(session, keys).items():
                counts["with_unapproved_sources"] += 1
                for source in sources:
                    status = source["review_status"]
                    counts["by_source_status"][status] = counts["by_source_status"].get(status, 0) + 1
                counted.append((record_id, sources))
        refs = resolve_record_public_refs(session, [(record_type, record_id) for record_id, _ in counted])
        for record_id, sources in sorted(counted, key=lambda item: item[0]):
            records.append(
                {
                    "record_type": record_type.value,
                    "record_ref": refs.get((record_type, record_id)),
                    "unapproved_sources": sources,
                }
            )
        by_type[record_type.value] = counts
    return {"by_record_type": by_type, "records": records}


def _print(report: dict, *, listing: bool) -> None:
    for record_type, counts in report["by_record_type"].items():
        statuses = ", ".join(f"{status} {number}" for status, number in sorted(counts["by_source_status"].items()))
        print(
            f"{record_type}: approved {counts['approved']}, with unapproved sources {counts['with_unapproved_sources']}"
            + (f" ({statuses})" if statuses else "")
        )
    if listing:
        for row in report["records"]:
            named = ", ".join(
                f"{s['record_type']} {s.get('record_ref')} ({s['role']}, {s['review_status']})"
                for s in row["unapproved_sources"]
            )
            print(f"  {row['record_type']} {row['record_ref']}: {named}")


def main(argv: list[str] | None = None, session_factory=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true", help="Print the report as JSON, with every counted record.")
    parser.add_argument("--list", action="store_true", help="Name every counted record by public ref.")
    args = parser.parse_args(argv)
    if session_factory is None:
        from app.api.deps import SessionLocal as session_factory

    with session_factory() as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        report = build_report(session)
        session.rollback()
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        _print(report, listing=args.list)
    return 0


if __name__ == "__main__":
    sys.exit(main())
