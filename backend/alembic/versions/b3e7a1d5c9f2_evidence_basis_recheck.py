"""Evidence basis recheck: review event kind ``basis_change`` and indexes on the calculation links.

Adds the value ``basis_change`` to the ``record_review_event_kind`` enum, and an index on each column through which a
product record cites a calculation, plus ``network_kinetics.solve_id`` and ``network_solve.network_id``, so the records
that rest on a calculation or on another record are found without scanning a link table. No stored row is changed.

``downgrade`` drops the indexes and rebuilds the enum without the value. ``record_review_event`` is append-only, so
events of the new kind are not deleted or rewritten: while any exists the downgrade stops and names their number.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "b3e7a1d5c9f2"
down_revision: Union[str, Sequence[str], None] = "f6b2d8e4a1c7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: ``(index, table, column)``.
_INDEXES: tuple[tuple[str, str, str], ...] = (
    ("ix_statmech_source_calculation_calculation_id", "statmech_source_calculation", "calculation_id"),
    ("ix_thermo_source_calculation_calculation_id", "thermo_source_calculation", "calculation_id"),
    ("ix_kinetics_source_calculation_calculation_id", "kinetics_source_calculation", "calculation_id"),
    ("ix_transport_source_calculation_calculation_id", "transport_source_calculation", "calculation_id"),
    ("ix_network_solve_source_calculation_calculation_id", "network_solve_source_calculation", "calculation_id"),
    ("ix_network_solve_state_energy_source_calculation_id", "network_solve_state_energy", "source_calculation_id"),
    ("ix_nsse_source_calculation_id", "network_solve_state_energy_source", "calculation_id"),
    ("ix_network_solve_channel_barrier_source_calculation_id", "network_solve_channel_barrier", "source_calculation_id"),
    ("ix_network_kinetics_solve_id", "network_kinetics", "solve_id"),
    ("ix_network_solve_network_id", "network_solve", "network_id"),
)


def upgrade() -> None:
    op.execute("ALTER TYPE record_review_event_kind ADD VALUE IF NOT EXISTS 'basis_change'")
    for name, table, column in _INDEXES:
        op.create_index(name, table, [column])


def downgrade() -> None:
    held = op.get_bind().scalar(
        sa.text("SELECT count(*) FROM record_review_event WHERE event_kind::text = 'basis_change'")
    )
    if held:
        raise RuntimeError(
            f"{held} record_review_event row(s) of kind 'basis_change' exist and the table is append-only; "
            "the enum value cannot be removed while they do."
        )
    for name, table, _column in reversed(_INDEXES):
        op.drop_index(name, table_name=table)
    op.execute("ALTER TYPE record_review_event_kind RENAME TO record_review_event_kind_old")
    op.execute("CREATE TYPE record_review_event_kind AS ENUM ('created', 'status_change')")
    op.execute(
        "ALTER TABLE record_review_event ALTER COLUMN event_kind TYPE record_review_event_kind "
        "USING event_kind::text::record_review_event_kind"
    )
    op.execute("DROP TYPE record_review_event_kind_old")
