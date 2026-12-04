"""Indexes on the columns that point at a species entry or a reaction entry.

The lookup that finds the identity records of a submission that other records
still use (``app.services.identity_dependents``) filters each of these columns
by the submission's entry ids. Without an index each filter reads the whole
table, once per pass.

Schema only, and this revision commits on its own. Each index is built with
``CREATE INDEX CONCURRENTLY`` inside ``autocommit_block()``, which takes no lock
that blocks reads or writes; a plain build holds a ``SHARE`` lock on the table
for the whole build. A concurrent build cannot run in a transaction, so the
block commits everything applied before it in the same ``alembic upgrade`` run,
builds the indexes outside any transaction, and starts a new one for the version
stamp. A build that fails part-way leaves the earlier revisions committed, this
one unstamped, and possibly an index marked invalid: running the upgrade again
drops an invalid index and builds it again, and keeps one that is valid.
``downgrade`` drops the indexes concurrently as well.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "f1a7c3e9b5d4"
down_revision: Union[str, Sequence[str], None] = "c9f3b7a1e5d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEXES: tuple[tuple[str, str], ...] = (
    ("thermo", "species_entry_id"),
    ("statmech", "species_entry_id"),
    ("transport", "species_entry_id"),
    ("kinetics", "reaction_entry_id"),
    ("reaction_entry_structure_participant", "species_entry_id"),
)

_INVALID = sa.text(
    "SELECT EXISTS (SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
    "WHERE c.relname = :name AND c.relnamespace = 'public'::regnamespace AND NOT i.indisvalid)"
)


def _name(table: str, column: str) -> str:
    return f"ix_{table}_{column}"


def upgrade() -> None:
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
