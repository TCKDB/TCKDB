"""Store a product record's evidence basis on its review row.

Adds the ``evidence_basis_kind`` enum and two nullable columns on ``record_review``:
``evidence_basis`` (how far deposited calculations back the record) and ``basis_checked_at`` (when it was derived).
Existing rows stay NULL, meaning the basis has not been stamped.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "a9d4e6b2c8f1"
down_revision: Union[str, Sequence[str], None] = "e5a1c7d3b9f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_BASIS = postgresql.ENUM(
    "calculations_with_outputs",
    "calculations",
    "partial_calculations",
    "none",
    name="evidence_basis_kind",
    create_type=False,
)


def upgrade() -> None:
    _BASIS.create(op.get_bind(), checkfirst=False)
    op.add_column("record_review", sa.Column("evidence_basis", _BASIS, nullable=True))
    op.add_column("record_review", sa.Column("basis_checked_at", sa.DateTime(timezone=False), nullable=True))


def downgrade() -> None:
    op.drop_column("record_review", "basis_checked_at")
    op.drop_column("record_review", "evidence_basis")
    _BASIS.drop(op.get_bind(), checkfirst=False)
