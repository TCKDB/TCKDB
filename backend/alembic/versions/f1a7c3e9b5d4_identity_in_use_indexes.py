"""Indexes on the columns that point at a species entry or a reaction entry.

The lookup that finds the identity records of a submission that other records
still use (``app.services.identity_dependents``) filters each of these columns
by the submission's entry ids. Without an index each filter reads the whole
table, once per pass.

Schema only: five ``CREATE INDEX`` statements, run inside the revision's
transaction. ``downgrade`` drops them.
"""

from __future__ import annotations

from typing import Sequence, Union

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


def _name(table: str, column: str) -> str:
    return f"ix_{table}_{column}"


def upgrade() -> None:
    for table, column in _INDEXES:
        op.create_index(_name(table, column), table, [column])


def downgrade() -> None:
    for table, column in reversed(_INDEXES):
        op.drop_index(_name(table, column), table_name=table)
