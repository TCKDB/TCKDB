"""Name the resonance form a species entry's stereo descriptor is written against.

Adds nullable ``species_entry.stereo_frame_smiles`` (``NULL`` when the descriptor is written against the species'
stored form) and adds it to the live-entry unique key ``uq_species_entry_species_id``.

``downgrade()`` drops the column and restores the key without it; restoring the key fails while two live entries would
share it.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "a4d9c2e7b516"
down_revision: Union[str, Sequence[str], None] = "e7a3c9d1b5f2"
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
    op.add_column("species_entry", sa.Column("stereo_frame_smiles", sa.Text(), nullable=True))
    op.drop_index(_KEY, table_name="species_entry")
    _create_key(frame=True)


def downgrade() -> None:
    op.drop_index(_KEY, table_name="species_entry")
    _create_key(frame=False)
    op.drop_column("species_entry", "stereo_frame_smiles")
