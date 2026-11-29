"""Species entries name stereo on the species' stored drawing and its partial double bonds; the frame column goes.

Re-reads the stereo of every live entry of a species whose connected resonance set has a stereogenic bond that is
single in the stored drawing (``app.services.union_stereo_migration``), then drops ``species_entry.stereo_frame_smiles``
and the column's part of the live-entry unique key ``uq_species_entry_species_id``. Stops before any write, listing the
public refs, when an entry's geometries and marks contradict, when a stated letter would be lost, or when entries would
share a key.

``downgrade()`` restores the column (empty) and the key with it. It raises while a live entry has a descriptor with
more tokens than the stored drawing has elements, which the previous reading cannot interpret.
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
    print(f"[{revision}] union stereo: entries_examined={plan.examined}, entries_rewritten={len(plan.changes)}")
    op.drop_index(_KEY, table_name="species_entry")
    op.drop_column("species_entry", "stereo_frame_smiles")
    _create_key(frame=False)


def downgrade() -> None:
    from app.services.union_stereo_migration import entries_with_partial_tokens

    longer = entries_with_partial_tokens(Session(bind=op.get_bind()))
    if longer:
        raise RuntimeError(f"{revision} cannot be downgraded: species entries carry partial-bond stereo ({', '.join(longer)})")
    op.drop_index(_KEY, table_name="species_entry")
    op.add_column("species_entry", sa.Column("stereo_frame_smiles", sa.Text(), nullable=True))
    _create_key(frame=True)
