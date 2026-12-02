"""Drop the calculation quality tag.

Removes ``calculation.quality`` and the ``calc_quality`` enum. A calculation's standing is its review status.
``upgrade`` refuses while any row holds a value other than ``raw``.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c1f5e9a3d7b2"
down_revision: Union[str, Sequence[str], None] = "b7e4d1a9c3f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_QUALITY = postgresql.ENUM("raw", "curated", "rejected", name="calc_quality", create_type=False)


def upgrade() -> None:
    bind = op.get_bind()
    counts = bind.execute(
        sa.text(
            "SELECT quality::text, count(*) FROM calculation WHERE quality <> 'raw' GROUP BY quality ORDER BY quality"
        )
    ).all()
    if counts:
        found = ", ".join(f"{value}: {count}" for value, count in counts)
        raise RuntimeError(
            f"calculation.quality holds values other than 'raw' ({found}); record them as review status before upgrading"
        )
    op.drop_column("calculation", "quality")
    _QUALITY.drop(bind, checkfirst=False)


def downgrade() -> None:
    _QUALITY.create(op.get_bind(), checkfirst=False)
    op.add_column(
        "calculation",
        sa.Column("quality", _QUALITY, server_default=sa.text("'raw'::calc_quality"), nullable=False),
    )
