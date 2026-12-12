"""A curator's outcome on a task, and the direct source a task reaches its withdrawn source through.

Adds ``record_source_task.outcome`` (enum ``record_source_task_outcome``), null while the task is open and required
once it is resolved, and ``via_type`` / ``via_id``, the direct source the record rests on to reach ``source``. Resolved
rows read ``affected``; every row names its own source as its direct source, as every existing task is a direct one.
Adds the partial index the exemption lookup reads.

``downgrade`` drops the index, the constraint, the columns and the enum.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "b7d3f1a9c5e2"
down_revision: Union[str, Sequence[str], None] = "b5c9e3a7d1f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_OUTCOME = postgresql.ENUM("stands", "affected", name="record_source_task_outcome", create_type=False)
_TYPE = postgresql.ENUM(name="submission_record_type", create_type=False)


def upgrade() -> None:
    _OUTCOME.create(op.get_bind(), checkfirst=True)
    op.add_column("record_source_task", sa.Column("outcome", _OUTCOME, nullable=True))
    op.add_column("record_source_task", sa.Column("via_type", _TYPE, nullable=True))
    op.add_column("record_source_task", sa.Column("via_id", sa.BigInteger(), nullable=True))
    op.execute("UPDATE record_source_task SET outcome = 'affected' WHERE state = 'resolved'")
    op.execute("UPDATE record_source_task SET via_type = source_type, via_id = source_id")
    op.alter_column("record_source_task", "via_type", nullable=False)
    op.alter_column("record_source_task", "via_id", nullable=False)
    op.create_check_constraint(
        op.f("ck_record_source_task_outcome_matches_state"),
        "record_source_task",
        "(state = 'resolved') = (outcome IS NOT NULL)",
    )
    op.create_index(
        "ix_record_source_task_stands",
        "record_source_task",
        ["record_type", "record_id", "source_type", "source_id"],
        postgresql_where=sa.text("state = 'resolved' AND outcome = 'stands'"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_record_source_task_stands",
        table_name="record_source_task",
        postgresql_where=sa.text("state = 'resolved' AND outcome = 'stands'"),
    )
    op.drop_constraint(op.f("ck_record_source_task_outcome_matches_state"), "record_source_task", type_="check")
    op.drop_column("record_source_task", "via_id")
    op.drop_column("record_source_task", "via_type")
    op.drop_column("record_source_task", "outcome")
    _OUTCOME.drop(op.get_bind(), checkfirst=True)
