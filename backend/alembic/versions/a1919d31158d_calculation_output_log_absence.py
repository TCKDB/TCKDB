"""Let a calculation state that its program wrote no output log.

Adds the ``output_log_absence`` enum (one value, ``not_produced``) and one nullable column using it,
``calculation.output_log_absence``. NULL means the calculation states nothing, which is what every stored row does:
no row changes and nothing is backfilled.

``downgrade`` drops the column and then the type; a stated value is lost with it.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "a1919d31158d"
down_revision: Union[str, Sequence[str], None] = "153b3e08e506"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ABSENCE = postgresql.ENUM("not_produced", name="output_log_absence", create_type=False)


def upgrade() -> None:
    _ABSENCE.create(op.get_bind(), checkfirst=False)
    op.add_column("calculation", sa.Column("output_log_absence", _ABSENCE, nullable=True))


def downgrade() -> None:
    op.drop_column("calculation", "output_log_absence")
    _ABSENCE.drop(op.get_bind(), checkfirst=False)
