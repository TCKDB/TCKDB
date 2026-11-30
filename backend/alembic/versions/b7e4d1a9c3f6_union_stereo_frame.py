"""Species entries name stereo on the species' stored drawing and its partial double bonds; the frame column goes.

Re-reads the stereo of every live species entry on its species' union stereo frame and the derived stereo kind of every
species (``app.services.union_stereo_migration``), then drops ``species_entry.stereo_frame_smiles`` and the column's
part of the live-entry unique key ``uq_species_entry_species_id``. Stops before any write, listing the public refs, when
an entry's geometries and marks contradict, when a stated letter would be lost on its element, or when entries would
share a key.

``downgrade()`` restores the column (empty) and the key with it, and only on a database where nothing depends on the
union reading: it raises while a live entry has a stereo descriptor or belongs to a species with a stereo kind, or a
species has a stereo kind derived from the union frame. A populated database goes back by restoring the dump taken before the upgrade.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.orm import Session

from alembic import op

revision: str = "b7e4d1a9c3f6"
down_revision: Union[str, Sequence[str], None] = "f2c8a5d3b7e1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_KEY = "uq_species_entry_species_id"
_COLUMNS = "species_id, stereo_descriptor, {frame}electronic_state_kind, electronic_state_label, term_symbol, isotope_key"


def _create_key(*, frame: bool) -> None:
    op.execute(
        sa.text(
            f"CREATE UNIQUE INDEX {_KEY} ON public.species_entry USING btree "
            f"({_COLUMNS.format(frame='stereo_frame_smiles, ' if frame else '')}) NULLS NOT DISTINCT "
            "WHERE (merged_into_species_entry_id IS NULL)"
        )
    )


def upgrade() -> None:
    # Imported here: importing the app at module level would run for every alembic command.
    from app.services.union_stereo_migration import apply_union_stereo

    session = Session(bind=op.get_bind())
    plan = apply_union_stereo(session, revision=revision)
    session.flush()
    print(
        f"[{revision}] union stereo: entries_examined={plan.examined}, entries_rewritten={len(plan.changes)}, "
        f"species_kinds_changed={len(plan.kind_changes)}"
    )
    for kind in plan.kind_changes:
        print(f"[{revision}]   species {kind.public_ref}: stereo_kind {kind.old_kind} -> {kind.kind}")
    op.drop_index(_KEY, table_name="species_entry")
    op.drop_column("species_entry", "stereo_frame_smiles")
    _create_key(frame=False)


def downgrade() -> None:
    from app.services.union_stereo_migration import downgrade_blockers

    blockers = downgrade_blockers(Session(bind=op.get_bind()))
    if blockers:
        raise RuntimeError(
            f"{revision} cannot be downgraded faithfully: the dropped frames and rewritten values are not recorded "
            f"({len(blockers)}: {', '.join(blockers)}). Restore the database dump taken before the upgrade."
        )
    op.drop_index(_KEY, table_name="species_entry")
    op.add_column("species_entry", sa.Column("stereo_frame_smiles", sa.Text(), nullable=True))
    _create_key(frame=True)
