"""Add the ``scf.level_shift`` parameter vocabulary key.

``downgrade`` deletes the ``calculation_parameter`` rows under the key (a parser re-reads them from the stored
log), then the vocabulary row.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "b5c9e3a7d1f6"
down_revision: Union[str, Sequence[str], None] = "9a4e6c2b8d13"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_KEY = "scf.level_shift"


def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "INSERT INTO calculation_parameter_vocab (canonical_key, description, expected_value_type, "
            "affects_scientific_result, affects_numerics, affects_resources, note) "
            "VALUES (:key, :description, 'string', true, true, false, :note) "
            "ON CONFLICT (canonical_key) DO NOTHING"
        ),
        {
            "key": _KEY,
            "description": "SCF level shifts the program reports, in hartree, by the orbital class it prints.",
            "note": (
                "Read from the value an output log prints as used; never derived from a keyword or a manual. "
                "Value: label=value pairs in printed order (closed, open, and gap_min where printed)."
            ),
        },
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("DELETE FROM calculation_parameter WHERE canonical_key = :key"), {"key": _KEY})
    bind.execute(sa.text("DELETE FROM calculation_parameter_vocab WHERE canonical_key = :key"), {"key": _KEY})
