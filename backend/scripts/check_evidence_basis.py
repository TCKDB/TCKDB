#!/usr/bin/env python
"""Compare each product record's stored evidence basis with the derived one. Read-only unless ``--stamp`` is given.

``--stamp`` derives every review row again and stores the result: run it after an identity merge, or whenever the
comparison reports unstamped or stale rows. An approved record whose derived basis no longer allows approval is
reported as ``approved_basis_lost`` and never stamped.

``--approval-preflight`` prints what the revision that adds the approval checks to ``record_review`` would do to this
database: review rows stamped, approvals withdrawn, and the dataset release selections that stop it. Read-only; exits 1
when the revision would stop. With ``--list`` every withdrawal and selection is named by public ref.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.models.common import SubmissionRecordType
from app.services.consistency.evidence_basis import (
    APPROVED_BASIS_LOST,
    STALE,
    compare_evidence_basis,
    restamp_evidence_basis,
)
from app.services.evidence_basis import PRODUCT_RECORD_TYPES


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--record-type",
        action="append",
        choices=sorted(record_type.value for record_type in PRODUCT_RECORD_TYPES),
        help="Limit the run to this record type; repeatable. Default: every product type.",
    )
    parser.add_argument("--batch-size", type=_positive, default=1000)
    parser.add_argument("--list", action="store_true", help="Print every difference, not only the counts.")
    parser.add_argument(
        "--fail-on-stale",
        action="store_true",
        help=(
            "Exit 1 when a stored basis differs from the derived one, an approved record that lost its basis "
            "included. Unstamped records never fail the run."
        ),
    )
    parser.add_argument(
        "--approval-preflight",
        action="store_true",
        help="Read-only: print what the approval-check revision would stamp and withdraw; exit 1 if it would stop.",
    )
    parser.add_argument(
        "--stamp",
        action="store_true",
        help=(
            "Write: stamp every unstamped or stale review row with the derived basis, one committed batch at a time, "
            "then compare. A changed value gets a basis_change event; review statuses are not changed."
        ),
    )
    args = parser.parse_args(argv)
    if args.approval_preflight and (args.stamp or args.record_type):
        parser.error("--approval-preflight reads every product type and takes neither --stamp nor --record-type")
    record_types = [SubmissionRecordType(value) for value in args.record_type] if args.record_type else None
    from app.api.deps import SessionLocal

    if args.approval_preflight:
        from app.services.evidence_basis_backfill import plan_backfill

        with SessionLocal() as session:
            plan = plan_backfill(session, batch_size=args.batch_size)
            session.rollback()
        print(json.dumps(plan.summary(listed=args.list), sort_keys=True))
        return 0 if not plan.blockers else 1

    stamped = None
    with SessionLocal() as session:
        if args.stamp:
            stamped = restamp_evidence_basis(
                session, record_types=record_types, batch_size=args.batch_size, after_batch=session.commit
            )
        report = compare_evidence_basis(session, record_types=record_types, batch_size=args.batch_size)
        session.rollback()
    output: dict = {"counts": report.counts()}
    if stamped is not None:
        output["stamp"] = stamped.as_dict()
    if args.list:
        output["differences"] = [
            {
                "record_type": difference.record_type.value,
                "record_id": difference.record_id,
                "state": difference.state,
                "stored": difference.stored.value if difference.stored is not None else None,
                "derived": difference.derived.value,
            }
            for difference in report.differences
        ]
    print(json.dumps(output, sort_keys=True))
    return 1 if args.fail_on_stale and (report.of_state(STALE) or report.of_state(APPROVED_BASIS_LOST)) else 0


if __name__ == "__main__":
    raise SystemExit(main())
