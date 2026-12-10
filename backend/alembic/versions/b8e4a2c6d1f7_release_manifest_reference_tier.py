"""Release manifest: the ``reference_tier`` block as published.

Adds the nullable ``release_manifest.reference_tier_json``, the block of the ``tckdb.dataset_release`` document that
counts the reference-tier records a release leaves out. It is NULL on every manifest frozen under format 2 or 3, whose
document has no such block. No row is changed.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "b8e4a2c6d1f7"
down_revision: Union[str, Sequence[str], None] = "a3f7c1e9b5d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "release_manifest",
        sa.Column("reference_tier_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("release_manifest", "reference_tier_json")
