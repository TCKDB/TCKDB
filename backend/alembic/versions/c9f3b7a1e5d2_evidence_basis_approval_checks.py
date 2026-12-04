"""Evidence basis on every product review row, and approval only on the top basis.

Data, in one transaction with ``record_review`` locked:

* every review row of a statmech, thermo, kinetics, transport or network solve record is given its derived evidence
  basis (``app.services.evidence_basis_backfill``). A first stamp writes no event; a stored value that differs is
  replaced and gets a ``basis_change`` event. A row whose record no longer exists and that has no basis gets ``none``.
* every ``approved`` row whose basis is not ``calculations_with_outputs`` goes back to ``not_reviewed``, with a
  ``status_change`` event that names this revision and the basis. ``first_approved_at`` is kept.

``upgrade`` stops before any change, listing public refs, when such a record is a standing selection of a published
dataset release; withdraw the release first. ``python scripts/check_evidence_basis.py --approval-preflight --list``
prints the same plan without writing.

Schema: two checks on ``record_review``. ``ck_record_review_product_has_evidence_basis``: a row of one of the five
record types has a basis. ``ck_record_review_approved_has_approvable_basis``: an approved row has no basis (a record
type that carries none) or ``calculations_with_outputs``.

``downgrade`` drops the two checks. Stamps, statuses and events stay: ``record_review_event`` is append-only.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.orm import Session

from alembic import op

revision: str = "c9f3b7a1e5d2"
down_revision: Union[str, Sequence[str], None] = "b6d1f3a8c2e5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_PRODUCT_CHECK = "ck_record_review_product_has_evidence_basis"
_APPROVED_CHECK = "ck_record_review_approved_has_approvable_basis"

_PRODUCT_HAS_BASIS = (
    "record_type NOT IN ('statmech', 'thermo', 'kinetics', 'transport', 'network_solve') "
    "OR evidence_basis IS NOT NULL"
)
_APPROVED_HAS_APPROVABLE_BASIS = (
    "status <> 'approved' OR evidence_basis IS NULL OR evidence_basis = 'calculations_with_outputs'"
)


def upgrade() -> None:
    from app.services.evidence_basis_backfill import BLOCKER_REMEDIES, apply_backfill, plan_backfill

    bind = op.get_bind()
    bind.execute(sa.text("LOCK TABLE record_review IN EXCLUSIVE MODE"))
    with Session(bind=bind) as session:
        plan = plan_backfill(session)
        if plan.blockers:
            raise RuntimeError(
                f"{revision} stops: {len(plan.blockers)} standing selection(s) in published dataset releases are of "
                f"records whose approval this revision withdraws. Before upgrading, {BLOCKER_REMEDIES}:\n  "
                + "\n  ".join(plan.blocker_lines())
            )
        apply_backfill(session, plan, revision=revision)
        session.flush()
    op.create_check_constraint(op.f(_PRODUCT_CHECK), "record_review", _PRODUCT_HAS_BASIS)
    op.create_check_constraint(op.f(_APPROVED_CHECK), "record_review", _APPROVED_HAS_APPROVABLE_BASIS)
    first = sum(1 for stamp in plan.stamps if stamp.stored is None)
    print(
        f"[{revision}] evidence basis: {first} review row(s) stamped, {len(plan.stamps) - first} changed, "
        f"{len(plan.withdrawals)} approval(s) withdrawn"
    )


def downgrade() -> None:
    op.drop_constraint(op.f(_APPROVED_CHECK), "record_review", type_="check")
    op.drop_constraint(op.f(_PRODUCT_CHECK), "record_review", type_="check")
