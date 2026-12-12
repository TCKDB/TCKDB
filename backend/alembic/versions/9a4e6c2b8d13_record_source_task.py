"""Curator tasks for approved records whose required source was withdrawn, and the indexes their walk reads.

Adds ``record_source_task``: one row per (record, source) while it is open, enforced by a partial unique index, and
the enum ``record_source_task_state``. Adds the indexes the reverse walk of the source edges needs on the columns that
point at a source and lead no index yet. No row is changed.

The new indexes are built with ``CREATE INDEX CONCURRENTLY`` inside ``autocommit_block()``, as the revision that
indexed the identity columns is, so a build takes no lock that blocks reads or writes. The table and the enum are
committed before the block; a build that fails part-way leaves them in place, this revision unstamped and possibly an
index marked invalid: running the upgrade again skips the table it finds, drops an invalid index and builds it again.

``downgrade`` drops the indexes concurrently, the table and the enum.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "9a4e6c2b8d13"
down_revision: Union[str, Sequence[str], None] = "c3d9a5e1f7b4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEXES: tuple[tuple[str, str], ...] = (
    ("statmech_torsion", "source_scan_calculation_id"),
    ("kinetics_interpretation_assignment", "statmech_id"),
    ("kinetics_interpretation_assignment", "transition_state_entry_id"),
    ("kinetics_determination", "target_transition_state_entry_id"),
    ("kinetics_tunneling_application", "transition_state_entry_id"),
    ("network_solve_channel_barrier", "transition_state_entry_id"),
)

_INVALID = sa.text(
    "SELECT EXISTS (SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
    "WHERE c.relname = :name AND c.relnamespace = 'public'::regnamespace AND NOT i.indisvalid)"
)

_STATE = postgresql.ENUM("open", "resolved", name="record_source_task_state", create_type=False)


def _name(table: str, column: str) -> str:
    return f"ix_{table}_{column}"


def upgrade() -> None:
    _STATE.create(op.get_bind(), checkfirst=True)
    if not sa.inspect(op.get_bind()).has_table("record_source_task"):
        op.create_table(
            "record_source_task",
            sa.Column("id", sa.BigInteger(), nullable=False),
            sa.Column("record_type", postgresql.ENUM(name="submission_record_type", create_type=False), nullable=False),
            sa.Column("record_id", sa.BigInteger(), nullable=False),
            sa.Column("source_type", postgresql.ENUM(name="submission_record_type", create_type=False), nullable=False),
            sa.Column("source_id", sa.BigInteger(), nullable=False),
            sa.Column("source_status", postgresql.ENUM(name="record_review_status", create_type=False), nullable=False),
            sa.Column("state", _STATE, server_default="open", nullable=False),
            sa.Column("resolved_at", sa.DateTime(), nullable=True),
            sa.Column("resolved_by", sa.BigInteger(), nullable=True),
            sa.Column("resolution_note", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
            sa.Column("public_ref", sa.String(length=40), nullable=False),
            sa.CheckConstraint(
                "(state = 'resolved') = (resolved_at IS NOT NULL AND resolved_by IS NOT NULL)",
                name=op.f("ck_record_source_task_resolution_matches_state"),
            ),
            sa.CheckConstraint(
                "source_status IN ('rejected', 'deprecated')", name=op.f("ck_record_source_task_source_withdrawn")
            ),
            sa.ForeignKeyConstraint(
                ["resolved_by"],
                ["app_user.id"],
                name="fk_record_source_task_resolved_by",
                initially="IMMEDIATE",
                deferrable=True,
            ),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_record_source_task")),
        )
        op.create_index(op.f("ix_record_source_task_public_ref"), "record_source_task", ["public_ref"], unique=True)
        op.create_index("ix_record_source_task_state_id", "record_source_task", ["state", "id"], unique=False)
        op.create_index(
            "uq_record_source_task_open",
            "record_source_task",
            ["record_type", "record_id", "source_type", "source_id"],
            unique=True,
            postgresql_where=sa.text("state = 'open'"),
        )
    bind = op.get_bind()
    with op.get_context().autocommit_block():
        for table, column in _INDEXES:
            name = _name(table, column)
            if bind.scalar(_INVALID, {"name": name}):
                op.drop_index(name, table_name=table, postgresql_concurrently=True, if_exists=True)
            op.create_index(name, table, [column], postgresql_concurrently=True, if_not_exists=True)


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for table, column in reversed(_INDEXES):
            op.drop_index(_name(table, column), table_name=table, postgresql_concurrently=True, if_exists=True)
    op.drop_index("uq_record_source_task_open", table_name="record_source_task", postgresql_where=sa.text("state = 'open'"))
    op.drop_index("ix_record_source_task_state_id", table_name="record_source_task")
    op.drop_index(op.f("ix_record_source_task_public_ref"), table_name="record_source_task")
    op.drop_table("record_source_task")
    _STATE.drop(op.get_bind(), checkfirst=True)
