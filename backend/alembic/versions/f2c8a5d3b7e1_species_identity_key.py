"""Species identity is its identity key, charge and multiplicity.

Stops before any change when a species or species entry is already merged (the preflight lists them). Otherwise adds
``species.identity_inchi_fixedh`` (the FixedH InChI of the bond-free skeleton, see ``app.chemistry.identity_key``; a row
inserted without one is keyed on its stored smiles), merges live species that share a key with their entries and
reactions (see ``app.services.identity_merge``), renames the others to their display form, and makes
``uq_species_identity`` unique over ``(identity_inchi_fixedh_md5, charge, multiplicity)`` (the key's hash, kept by a
trigger) for live rows. Nothing is deleted; merged rows forward to the survivor.

``downgrade()`` is irreversible once species exist: renames and merges are not recorded, and the previous application
would store a second live species beside a renamed one. It raises; restore the pre-deploy ``pg_dump`` instead. On a
database with no species it drops the column and restores the old key.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.orm import Session

from alembic import op

revision: str = "f2c8a5d3b7e1"
down_revision: Union[str, Sequence[str], None] = "a4d9c2e7b516"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


#: Live-row unique keys that cannot hold while rows are renamed and moved; the first is replaced, the others are
#: recreated from their own definitions.
_KEYS = ("uq_species_identity", "uq_species_entry_species_id", "uq_chem_reaction_stoichiometry_hash")


def upgrade() -> None:
    # Imported here: importing the app at module level would run for every alembic command.
    from app.services.identity_merge import (
        backfill_identity_keys,
        count_merged_rows,
        merge_species_identity,
        merged_rows_block,
    )

    bind = op.get_bind()
    # Before any change: the step does not carry rows merged before it.
    block = merged_rows_block(count_merged_rows(Session(bind=bind)))
    if block:
        raise RuntimeError(f"{revision} stops: {block}")
    definitions = dict(
        bind.execute(
            sa.text("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' AND indexname = ANY(:n)"),
            {"n": list(_KEYS)},
        ).all()
    )
    for name in definitions:
        op.execute(sa.text(f'DROP INDEX public."{name}"'))
    op.add_column("species", sa.Column("identity_inchi_fixedh", sa.Text(), nullable=True))
    # The key's hash carries the unique index: a large molecule's InChI exceeds a btree entry.
    op.add_column("species", sa.Column("identity_inchi_fixedh_md5", sa.CHAR(32), nullable=True))
    session = Session(bind=op.get_bind())
    written = backfill_identity_keys(session)
    report = merge_species_identity(session, revision=revision)
    session.flush()
    print(f"[{revision}] species identity key: {report.summary()}, keys_written={written}")
    op.alter_column("species", "identity_inchi_fixedh", nullable=False)
    op.alter_column("species", "identity_inchi_fixedh_md5", nullable=False)
    # The trigger derives the hash only: a row written without a key is refused by NOT NULL.
    op.execute(
        sa.text(
            "CREATE FUNCTION public.tckdb_species_identity_key_hash() RETURNS trigger LANGUAGE plpgsql AS $$ "
            "BEGIN NEW.identity_inchi_fixedh_md5 := md5(NEW.identity_inchi_fixedh); RETURN NEW; END $$"
        )
    )
    op.execute(
        sa.text(
            "CREATE TRIGGER trg_species_identity_key_hash BEFORE INSERT OR UPDATE OF identity_inchi_fixedh ON public.species "
            "FOR EACH ROW EXECUTE FUNCTION public.tckdb_species_identity_key_hash()"
        )
    )
    op.execute(
        sa.text(
            "CREATE UNIQUE INDEX uq_species_identity ON public.species USING btree "
            "(identity_inchi_fixedh_md5, charge, multiplicity) WHERE (merged_into_species_id IS NULL)"
        )
    )
    for name, definition in definitions.items():
        if name != "uq_species_identity":
            op.execute(sa.text(definition))


def downgrade() -> None:
    has_species = op.get_bind().execute(sa.text("SELECT EXISTS (SELECT 1 FROM species)")).scalar()
    if has_species:
        raise RuntimeError(
            f"{revision} cannot be downgraded: species were renamed and merged and none of that is recorded. "
            "Restore the pg_dump taken before this upgrade instead."
        )
    op.execute(sa.text("DROP TRIGGER trg_species_identity_key_hash ON public.species"))
    op.execute(sa.text("DROP FUNCTION public.tckdb_species_identity_key_hash()"))
    op.execute(sa.text('DROP INDEX public."uq_species_identity"'))
    op.drop_column("species", "identity_inchi_fixedh_md5")
    op.drop_column("species", "identity_inchi_fixedh")
    op.execute(
        sa.text(
            "CREATE UNIQUE INDEX uq_species_identity ON public.species USING btree "
            "(smiles, charge, multiplicity) WHERE (merged_into_species_id IS NULL)"
        )
    )
