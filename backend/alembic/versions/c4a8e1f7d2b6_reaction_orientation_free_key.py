"""A graph reaction is the unordered pair of its two sides.

Stops before any change, with public refs, on what the data step lists (``app.services.reaction_identity_migration``).
Otherwise:

* copies a reaction-level ``reversible = false`` to each of its kinetics records that states none, then drops
  ``chem_reaction.reversible``;
* moves the reaction family from ``chem_reaction`` to ``reaction_entry``: every entry takes the family of the reaction
  row it was deposited under;
* replaces ``reaction_participant.role`` by ``side`` (1 for the stored reactants, 2 for the products; the number has no
  meaning);
* gives every live reaction the key of its two sides and merges the live rows that share one: the oldest survives, the
  others forward to it and hand it their reaction entries. Nothing is deleted;
* removes ``net`` from the ``kinetics_direction`` enum.

``downgrade()`` is irreversible once reactions exist: merges, the dropped flag and the moved family are not recorded. It raises; restore
the pre-deploy ``pg_dump`` instead. On a database with no reaction it restores the columns and the enum value.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.orm import Session

from alembic import op

revision: str = "c4a8e1f7d2b6"
down_revision: Union[str, Sequence[str], None] = "d2a6f8c4e1b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_KEY = "uq_chem_reaction_stoichiometry_hash"
_FAMILY_CHECK = "reaction_family_raw IS NULL OR reaction_family_source_note IS NOT NULL"
_FAMILY_COLUMNS = ("reaction_family_id", "reaction_family_raw", "reaction_family_source_note")
_DIRECTION_COLUMNS = (("kinetics", "direction"), ("kinetics_determination", "direction"))


def _rebuild_direction_enum(labels: str) -> None:
    op.execute("ALTER TYPE kinetics_direction RENAME TO kinetics_direction_old")
    op.execute(f"CREATE TYPE kinetics_direction AS ENUM ({labels})")
    for table, column in _DIRECTION_COLUMNS:
        op.execute(
            f"ALTER TABLE {table} ALTER COLUMN {column} TYPE kinetics_direction "
            f"USING {column}::text::kinetics_direction"
        )
    op.execute("DROP TYPE kinetics_direction_old")


def upgrade() -> None:
    # Imported here: importing the app at module level would run for every alembic command.
    from app.services.reaction_identity_migration import (
        give_entries_their_reaction_family,
        mark_kinetics_irreversible,
        merge_reaction_identity,
        plan_reaction_identity,
    )

    bind = op.get_bind()
    session = Session(bind=bind)
    # Before any change.
    findings = plan_reaction_identity(session, side_column="role").findings
    if findings:
        raise RuntimeError(f"{revision} stops: " + "; ".join(findings))

    report = mark_kinetics_irreversible(session, revision=revision)
    session.flush()

    definition = bind.execute(
        sa.text("SELECT indexdef FROM pg_indexes WHERE schemaname = 'public' AND indexname = :n"), {"n": _KEY}
    ).scalar_one()
    op.execute(sa.text(f'DROP INDEX public."{_KEY}"'))

    op.add_column("reaction_participant", sa.Column("side", sa.SmallInteger(), nullable=True))
    op.execute("UPDATE reaction_participant SET side = CASE role WHEN 'reactant' THEN 1 ELSE 2 END")
    op.drop_constraint("pk_reaction_participant", "reaction_participant", type_="primary")
    op.drop_column("reaction_participant", "role")
    op.alter_column("reaction_participant", "side", nullable=False)
    op.create_primary_key("pk_reaction_participant", "reaction_participant", ["reaction_id", "species_id", "side"])
    op.create_check_constraint("side_1_or_2", "reaction_participant", "side IN (1, 2)")

    op.add_column("reaction_entry", sa.Column("reaction_family_id", sa.BigInteger(), nullable=True))
    op.add_column("reaction_entry", sa.Column("reaction_family_raw", sa.Text(), nullable=True))
    op.add_column("reaction_entry", sa.Column("reaction_family_source_note", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_reaction_entry_reaction_family_id_reaction_family",
        "reaction_entry",
        "reaction_family",
        ["reaction_family_id"],
        ["id"],
        deferrable=True,
        initially="IMMEDIATE",
    )
    op.create_check_constraint("reaction_family_raw_requires_source_note", "reaction_entry", _FAMILY_CHECK)
    op.create_index("ix_reaction_entry_reaction_family_id", "reaction_entry", ["reaction_family_id"])
    # Before the merge moves any entry.
    report.reaction_entries_given_family = give_entries_their_reaction_family(session)
    session.flush()

    report = merge_reaction_identity(session, report)
    session.flush()
    print(f"[{revision}] reaction key: {report.summary()}")

    op.execute(sa.text(definition))
    op.drop_column("chem_reaction", "reversible")
    op.drop_constraint("reaction_family_raw_requires_source_note", "chem_reaction", type_="check")
    for column in _FAMILY_COLUMNS:
        op.drop_column("chem_reaction", column)
    _rebuild_direction_enum("'forward', 'reverse'")


def downgrade() -> None:
    has_reactions = op.get_bind().execute(sa.text("SELECT EXISTS (SELECT 1 FROM chem_reaction)")).scalar()
    if has_reactions:
        raise RuntimeError(
            f"{revision} cannot be downgraded: reactions were merged, their reversible flag dropped and their family "
            "moved to their entries, and none of that is recorded. Restore the pg_dump taken before this upgrade instead."
        )
    _rebuild_direction_enum("'forward', 'reverse', 'net'")
    op.add_column("chem_reaction", sa.Column("reversible", sa.Boolean(), nullable=False))
    op.add_column("chem_reaction", sa.Column("reaction_family_id", sa.BigInteger(), nullable=True))
    op.add_column("chem_reaction", sa.Column("reaction_family_raw", sa.Text(), nullable=True))
    op.add_column("chem_reaction", sa.Column("reaction_family_source_note", sa.Text(), nullable=True))
    op.create_foreign_key(
        "fk_chem_reaction_reaction_family_id_reaction_family",
        "chem_reaction",
        "reaction_family",
        ["reaction_family_id"],
        ["id"],
        deferrable=True,
        initially="IMMEDIATE",
    )
    op.create_check_constraint("reaction_family_raw_requires_source_note", "chem_reaction", _FAMILY_CHECK)
    op.drop_index("ix_reaction_entry_reaction_family_id", table_name="reaction_entry")
    op.drop_constraint("reaction_family_raw_requires_source_note", "reaction_entry", type_="check")
    for column in _FAMILY_COLUMNS:
        op.drop_column("reaction_entry", column)
    op.drop_constraint("side_1_or_2", "reaction_participant", type_="check")
    op.drop_constraint("pk_reaction_participant", "reaction_participant", type_="primary")
    op.drop_column("reaction_participant", "side")
    op.add_column(
        "reaction_participant",
        sa.Column("role", sa.Enum("reactant", "product", name="reaction_role", create_type=False), nullable=False),
    )
    op.create_primary_key("pk_reaction_participant", "reaction_participant", ["reaction_id", "species_id", "role"])
