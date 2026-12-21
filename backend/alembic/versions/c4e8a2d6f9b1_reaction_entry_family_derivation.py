"""Keep the reaction families the server derives for each reaction entry.

Creates ``reaction_entry_family_derivation`` (one header row per entry: status, what was checked, the method version and
family-data commit it was computed under, and a digest of its inputs) and ``reaction_entry_derived_family`` (one row per
family the entry fits, by one route), with the enums ``reaction_family_derivation_state``, ``derived_family_route`` and
``derived_family_direction``.

No row is written here and no chemistry runs: the rows are filled when an entry is deposited and by
``scripts/ops/derive_reaction_families.py`` for entries that have none, or have one computed under another version.

``downgrade`` drops both tables and the three enums; the rows are recomputable and nothing else refers to them.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c4e8a2d6f9b1"
down_revision: Union[str, Sequence[str], None] = "a1919d31158d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_STATE = postgresql.ENUM(
    "derived", "structures_missing", "structures_unreadable", name="reaction_family_derivation_state", create_type=False
)
_ROUTE = postgresql.ENUM("atom_map", "product_match", name="derived_family_route", create_type=False)
_DIRECTION = postgresql.ENUM("as_written", "reverse", name="derived_family_direction", create_type=False)


def upgrade() -> None:
    bind = op.get_bind()
    for enum in (_STATE, _ROUTE, _DIRECTION):
        enum.create(bind, checkfirst=False)

    op.create_table(
        "reaction_entry_family_derivation",
        sa.Column("reaction_entry_id", sa.BigInteger(), nullable=False),
        sa.Column("status", _STATE, nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("method_version", sa.Text(), nullable=False),
        sa.Column("family_data_release", sa.Text(), nullable=False),
        sa.Column("family_data_commit", sa.Text(), nullable=False),
        sa.Column("inputs_digest", sa.CHAR(length=64), nullable=False),
        sa.Column(
            "checked_families", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column(
            "inconclusive_families", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("computed_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("(status = 'derived') = (reason IS NULL)", name="reason_iff_not_derived"),
        sa.ForeignKeyConstraint(
            ["reaction_entry_id"],
            ["reaction_entry.id"],
            name="fk_reaction_entry_family_derivation_entry",
            ondelete="CASCADE",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        sa.PrimaryKeyConstraint("reaction_entry_id", name="pk_reaction_entry_family_derivation"),
    )

    op.create_table(
        "reaction_entry_derived_family",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("reaction_entry_id", sa.BigInteger(), nullable=False),
        sa.Column("reaction_family_id", sa.BigInteger(), nullable=False),
        sa.Column("route", _ROUTE, nullable=False),
        sa.Column("direction", _DIRECTION, nullable=False),
        sa.Column("transition_state_entry_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "(route = 'atom_map') = (transition_state_entry_id IS NOT NULL)",
            name="ts_entry_iff_atom_map",
        ),
        sa.ForeignKeyConstraint(
            ["reaction_entry_id"],
            ["reaction_entry.id"],
            name="fk_reaction_entry_derived_family_entry",
            ondelete="CASCADE",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        sa.ForeignKeyConstraint(
            ["reaction_family_id"],
            ["reaction_family.id"],
            name="fk_reaction_entry_derived_family_family",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        sa.ForeignKeyConstraint(
            ["transition_state_entry_id"],
            ["transition_state_entry.id"],
            name="fk_reaction_entry_derived_family_ts_entry",
            ondelete="CASCADE",
            deferrable=True,
            initially="IMMEDIATE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_reaction_entry_derived_family"),
    )
    op.create_index(
        "uq_reaction_entry_derived_family_product_match",
        "reaction_entry_derived_family",
        ["reaction_entry_id", "reaction_family_id", "direction"],
        unique=True,
        postgresql_where=sa.text("route = 'product_match'"),
    )
    op.create_index(
        "uq_reaction_entry_derived_family_atom_map",
        "reaction_entry_derived_family",
        ["reaction_entry_id", "reaction_family_id", "direction", "transition_state_entry_id"],
        unique=True,
        postgresql_where=sa.text("route = 'atom_map'"),
    )
    op.create_index(
        "ix_reaction_entry_derived_family_family",
        "reaction_entry_derived_family",
        ["reaction_family_id", "reaction_entry_id"],
    )
    op.create_index(
        "ix_reaction_entry_derived_family_ts_entry",
        "reaction_entry_derived_family",
        ["transition_state_entry_id"],
    )


def downgrade() -> None:
    op.drop_table("reaction_entry_derived_family")
    op.drop_table("reaction_entry_family_derivation")
    bind = op.get_bind()
    for enum in (_DIRECTION, _ROUTE, _STATE):
        enum.drop(bind, checkfirst=False)
