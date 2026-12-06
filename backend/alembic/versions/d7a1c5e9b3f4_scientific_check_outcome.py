"""Store what a scientific check concluded on its ``record_machine_review`` row.

Adds ``check_outcome`` (``passed``, ``finding``, ``not_judged``, ``not_run``) and ``check_code``, both NULL for a
reviewer row and for a row written before this revision. The two are set together, and only on a row written by a
scientific-check runner. No row is rewritten.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "d7a1c5e9b3f4"
down_revision: Union[str, Sequence[str], None] = "c4e8a1d6b3f7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_OUTCOMES = ("passed", "finding", "not_judged", "not_run")
_WITH_CODE = "ck_record_machine_review_check_outcome_with_code"
_FROM_CHECK = "ck_record_machine_review_check_outcome_from_scientific_check"

_outcome = postgresql.ENUM(*_OUTCOMES, name="scientific_check_outcome", create_type=False)


def upgrade() -> None:
    postgresql.ENUM(*_OUTCOMES, name="scientific_check_outcome").create(op.get_bind(), checkfirst=True)
    op.add_column("record_machine_review", sa.Column("check_outcome", _outcome, nullable=True))
    op.add_column("record_machine_review", sa.Column("check_code", sa.Text(), nullable=True))
    op.create_check_constraint(op.f(_WITH_CODE), "record_machine_review", "(check_outcome IS NULL) = (check_code IS NULL)")
    op.create_check_constraint(
        op.f(_FROM_CHECK),
        "record_machine_review",
        "check_outcome IS NULL OR provider = 'tckdb.scientific_checks'",
    )


def downgrade() -> None:
    op.drop_constraint(op.f(_FROM_CHECK), "record_machine_review", type_="check")
    op.drop_constraint(op.f(_WITH_CODE), "record_machine_review", type_="check")
    op.drop_column("record_machine_review", "check_code")
    op.drop_column("record_machine_review", "check_outcome")
    postgresql.ENUM(name="scientific_check_outcome").drop(op.get_bind(), checkfirst=True)
