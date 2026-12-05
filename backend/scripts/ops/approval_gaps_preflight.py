#!/usr/bin/env python
"""Count, per product record type, the approved records that now carry a named gap or a lower evidence basis. Read-only.

An approved record is derived again from its stored rows (``derive_evidence``, the function every approval runs) and
counted when it has a named evidence gap, when its basis is below ``calculations_with_outputs``, or both. Nothing is
stamped, revoked or written: an approval stays as it is, and the report says how many records a new approval of the
same record would refuse.

Output: one row per record type with ``approved``, ``with_gaps``, ``with_lower_basis`` and ``either``, and the number
of records per gap code. With ``--list`` each counted record is named by public ref, with its basis and gaps.

Exit status: 0 no approved record is counted, 1 at least one is.

Usage::

    python backend/scripts/ops/approval_gaps_preflight.py [--json] [--list]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from sqlalchemy import select, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.db.models.common import EvidenceBasis, RecordReviewStatus  # noqa: E402
from app.db.models.record_review import RecordReview  # noqa: E402
from app.services.evidence_basis import APPROVABLE_BASES, PRODUCT_RECORD_TYPES, derive_evidence  # noqa: E402
from app.services.record_refs import resolve_record_public_refs  # noqa: E402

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
        counts = {"approved": len(ids), "with_gaps": 0, "with_lower_basis": 0, "either": 0, "by_gap": {}}
        counted: list[tuple[int, EvidenceBasis, list[str]]] = []
        for start in range(0, len(ids), _BATCH):
            for record_id, evidence in derive_evidence(session, record_type, ids[start : start + _BATCH]).items():
                gaps = [gap.value for gap in evidence.gaps]
                lower = evidence.basis not in APPROVABLE_BASES
                counts["with_gaps"] += bool(gaps)
                counts["with_lower_basis"] += lower
                for code in gaps:
                    counts["by_gap"][code] = counts["by_gap"].get(code, 0) + 1
                if gaps or lower:
                    counts["either"] += 1
                    counted.append((record_id, evidence.basis, gaps))
        refs = resolve_record_public_refs(session, [(record_type, record_id) for record_id, _, _ in counted])
        for record_id, basis, gaps in counted:
            records.append(
                {
                    "record_type": record_type.value,
                    "record_ref": refs.get((record_type, record_id)),
                    "evidence_basis": basis.value,
                    "evidence_gaps": gaps,
                }
            )
        by_type[record_type.value] = counts
    return {"by_record_type": by_type, "records": records}


def _print(report: dict, *, listing: bool) -> None:
    for record_type, counts in report["by_record_type"].items():
        print(
            f"{record_type}: approved {counts['approved']}, with gaps {counts['with_gaps']}, "
            f"with a lower basis {counts['with_lower_basis']}, either {counts['either']}"
        )
        for code, number in sorted(counts["by_gap"].items()):
            print(f"  {code}: {number}")
    if listing:
        for row in report["records"]:
            gaps = ", ".join(row["evidence_gaps"]) or "-"
            print(f"  {row['record_type']} {row['record_ref']}: basis {row['evidence_basis']}, gaps {gaps}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--json", action="store_true", help="Print the report as JSON, with every counted record.")
    parser.add_argument("--list", action="store_true", help="Name every counted record by public ref.")
    args = parser.parse_args(argv)
    from app.api.deps import SessionLocal

    with SessionLocal() as session:
        session.execute(text("SET TRANSACTION READ ONLY"))
        report = build_report(session)
        session.rollback()
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        _print(report, listing=args.list)
    return 1 if any(counts["either"] for counts in report["by_record_type"].values()) else 0


if __name__ == "__main__":
    sys.exit(main())
