"""Kinetics reversible.

Adds ``kinetics.reversible`` (true: the reverse rate follows from equilibrium; false: the rate is one-way; NULL: not
stated). No stored record is changed: every existing record keeps NULL.

``downgrade`` drops the column.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "f6b2d8e4a1c7"
down_revision: Union[str, Sequence[str], None] = "a9d4e6b2c8f1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("kinetics", sa.Column("reversible", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("kinetics", "reversible")
