"""Seed the three reaction families TCKDB defines and record the digest of their definitions on each derivation.

``upgrade`` inserts one ``reaction_family`` row for each of the names below, leaving a row that already exists as it
is, and adds the nullable ``reaction_entry_family_derivation.tckdb_family_data_digest``. A derivation kept before the
column existed has no digest, so it reads as out of date; ``scripts/ops/derive_reaction_families.py`` computes it
again.

``downgrade`` deletes the three rows and drops the column. It stops, changing nothing, while a reaction entry declares
one of the families or a kept derivation lists one.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "d8f2b6c1a9e4"
down_revision: Union[str, Sequence[str], None] = "c4e8a2d6f9b1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ADDED_FAMILIES = (
    "TCKDB_1,1_H2_elimination",
    "TCKDB_1,2_H2_elimination",
    "TCKDB_1,2_H_shift",
)


def upgrade() -> None:
    bind = op.get_bind()
    for name in _ADDED_FAMILIES:
        bind.execute(
            sa.text("INSERT INTO reaction_family (name) VALUES (:name) ON CONFLICT (name) DO NOTHING"),
            {"name": name},
        )
    op.add_column(
        "reaction_entry_family_derivation", sa.Column("tckdb_family_data_digest", sa.Text(), nullable=True)
    )


def downgrade() -> None:
    bind = op.get_bind()
    counts = {
        table: bind.scalar(
            sa.text(
                f"SELECT count(*) FROM {table} WHERE reaction_family_id IN "
                "(SELECT id FROM reaction_family WHERE name = ANY(:names))"
            ),
            {"names": list(_ADDED_FAMILIES)},
        )
        for table in ("reaction_entry", "reaction_entry_derived_family")
    }
    if any(counts.values()):
        raise RuntimeError(
            f"{revision} cannot be downgraded: the families it added are declared by {counts['reaction_entry']} "
            f"reaction entries and listed in {counts['reaction_entry_derived_family']} derived-family rows (which can "
            "be deleted and computed again). Nothing was changed."
        )
    op.drop_column("reaction_entry_family_derivation", "tckdb_family_data_digest")
    bind.execute(sa.text("DELETE FROM reaction_family WHERE name = ANY(:names)"), {"names": list(_ADDED_FAMILIES)})
