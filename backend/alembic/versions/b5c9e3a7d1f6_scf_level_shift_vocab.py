"""Add the ``scf.level_shift`` parameter vocabulary key.

``downgrade`` deletes the ``calculation_parameter`` rows under the key of a calculation that was never approved (a
parser re-reads them from the stored log). The rows of an approved calculation keep their raw columns: a repair
declared in ``accepted_science_repair`` clears their canonical key and value, so the accepted-science trigger records
the change. Then the vocabulary row is deleted.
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
_REASON = (
    "Remove the scf.level_shift vocabulary key ({revision}). Clears the canonical key and value of the rows under "
    "it; the raw statement is unchanged."
)


def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "INSERT INTO calculation_parameter_vocab (canonical_key, description, expected_value_type, "
            "affects_scientific_result, affects_numerics, affects_resources, note) "
            "VALUES (:key, :description, 'string', false, true, false, :note) "
            "ON CONFLICT (canonical_key) DO NOTHING"
        ),
        {
            "key": _KEY,
            "description": (
                "SCF level-shift settings the program reports, in hartree: the closed- and open-shell shifts, "
                "and the minimum gap where printed."
            ),
            "note": (
                "Read from the value an output log prints as used; never derived from a keyword or a manual. "
                "Value: label=value pairs in printed order (closed, open, and gap_min where printed), values and "
                "labels as the program prints them, in its own sign convention."
            ),
        },
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "DELETE FROM calculation_parameter WHERE canonical_key = :key "
            "AND NOT public.tckdb_record_is_accepted('calculation', calculation_id)"
        ),
        {"key": _KEY},
    )
    accepted = bind.scalar(
        sa.text("SELECT count(*) FROM calculation_parameter WHERE canonical_key = :key"), {"key": _KEY}
    )
    if accepted:
        # An accepted calculation refuses a row change unless the repair is declared in this transaction.
        bind.execute(
            sa.text(
                "INSERT INTO accepted_science_repair (target_table, declared_columns, alembic_revision, reason) "
                "VALUES ('calculation_parameter', CAST('{canonical_key,canonical_value}' AS text[]), :rev, :reason)"
            ),
            {"rev": revision, "reason": _REASON.format(revision=revision)},
        )
        bind.execute(
            sa.text(
                "UPDATE calculation_parameter SET canonical_key = NULL, canonical_value = NULL "
                "WHERE canonical_key = :key"
            ),
            {"key": _KEY},
        )
        # The update queues deferred triggers and a deferred foreign key check on the vocabulary row.
        bind.execute(sa.text("SET CONSTRAINTS ALL IMMEDIATE"))
        bind.execute(sa.text("SET CONSTRAINTS ALL DEFERRED"))
    bind.execute(sa.text("DELETE FROM calculation_parameter_vocab WHERE canonical_key = :key"), {"key": _KEY})
