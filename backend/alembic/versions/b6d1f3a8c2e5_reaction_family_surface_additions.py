"""Seed the nine surface reaction families that RMG-database lists and ``reaction_family`` did not.

``upgrade`` inserts one ``reaction_family`` row for each of the names below and leaves a row that already exists as it
is, so running it twice, or after a hand-made insert, changes nothing the second time. Nothing else changes: no column,
no constraint, no existing row.

``downgrade`` deletes those nine rows. It stops, changing nothing, when any reaction entry still points at one of them:
those entries would lose their family, and a listed family is not something to drop from under a record.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "b6d1f3a8c2e5"
down_revision: Union[str, Sequence[str], None] = "e8c4a2f6d1b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ADDED_FAMILIES = (
    "Surface_Abstraction_Charge_Separation",
    "Surface_Abstraction_Charge_Single",
    "Surface_Abstraction_vdWBidentate_Beta",
    "Surface_Dissociation_Charge_Separation",
    "Surface_Dissociation_Charge_Single",
    "Surface_Dissociation_vdWBidentate",
    "Surface_Dissociation_vdWBidentate_Beta",
    "Surface_Dissociation_vdW_to_vdWBidentate",
    "Surface_Monodentate_to_vdWBidentate",
)


def upgrade() -> None:
    bind = op.get_bind()
    for name in _ADDED_FAMILIES:
        bind.execute(
            sa.text("INSERT INTO reaction_family (name) VALUES (:name) ON CONFLICT (name) DO NOTHING"),
            {"name": name},
        )


def downgrade() -> None:
    bind = op.get_bind()
    in_use = bind.scalar(
        sa.text(
            "SELECT count(*) FROM reaction_entry WHERE reaction_family_id IN "
            "(SELECT id FROM reaction_family WHERE name = ANY(:names))"
        ),
        {"names": list(_ADDED_FAMILIES)},
    )
    if in_use:
        raise RuntimeError(
            f"{revision} cannot be downgraded: {in_use} reaction entr{'y' if in_use == 1 else 'ies'} "
            "still use one of the families it added. Nothing was changed."
        )
    bind.execute(sa.text("DELETE FROM reaction_family WHERE name = ANY(:names)"), {"names": list(_ADDED_FAMILIES)})
