"""Record where a network's energy-transfer model came from.

Adds ``network_solve_energy_transfer.scientific_origin`` (enum ``scientific_origin_kind``) and ``literature_id``
(foreign key to ``literature``, indexed). Both are nullable and existing rows stay NULL, meaning not stated.

``downgrade`` drops the index, the foreign key and both columns; the shared enum type stays.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "e7a3c9b1d548"
down_revision: Union[str, Sequence[str], None] = "c2e8a5d7f419"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ORIGIN = postgresql.ENUM(name="scientific_origin_kind", create_type=False)


def upgrade() -> None:
    op.add_column("network_solve_energy_transfer", sa.Column("scientific_origin", _ORIGIN, nullable=True))
    op.add_column("network_solve_energy_transfer", sa.Column("literature_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f("fk_network_solve_energy_transfer_literature_id_literature"),
        "network_solve_energy_transfer",
        "literature",
        ["literature_id"],
        ["id"],
        deferrable=True,
        initially="IMMEDIATE",
    )
    op.create_index(
        op.f("ix_network_solve_energy_transfer_literature_id"), "network_solve_energy_transfer", ["literature_id"]
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_network_solve_energy_transfer_literature_id"), table_name="network_solve_energy_transfer")
    op.drop_constraint(
        op.f("fk_network_solve_energy_transfer_literature_id_literature"),
        "network_solve_energy_transfer",
        type_="foreignkey",
    )
    op.drop_column("network_solve_energy_transfer", "literature_id")
    op.drop_column("network_solve_energy_transfer", "scientific_origin")
