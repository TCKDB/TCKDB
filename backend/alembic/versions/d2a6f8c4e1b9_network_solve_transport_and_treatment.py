"""Network solve transport links and channel treatments.

Adds two child tables of ``network_solve``:

* ``network_solve_transport``: the transport record whose Lennard-Jones parameters the solve used for one species,
  held to that species entry by a composite foreign key onto the new ``uq_transport_scope_species``;
* ``network_solve_channel_treatment``: how the microcanonical rate of one channel path was obtained, with the enum
  ``network_channel_rate_treatment`` and the high-pressure-limit kinetics record an inverse Laplace transform cites.

Both carry the accepted-science child guard and the truncate guard of the other solve children, and the transport
link refuses a merged species entry. No stored row is changed and nothing is backfilled: a link or a treatment is
stated by a depositor.

``downgrade`` drops both tables with their rows, the enum type and the unique constraint.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "d2a6f8c4e1b9"
down_revision: Union[str, Sequence[str], None] = "b3e7a1d5c9f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TREATMENTS = ("rrkm", "variational_tst", "phase_space_theory", "inverse_laplace_transform")
_TABLES = ("network_solve_transport", "network_solve_channel_treatment")


def _fk(name: str, columns: list[str], target: list[str]) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(columns, target, name=name, deferrable=True, initially="IMMEDIATE")


def upgrade() -> None:
    op.create_unique_constraint("uq_transport_scope_species", "transport", ["id", "species_entry_id"])

    op.create_table(
        "network_solve_transport",
        sa.Column("solve_id", sa.BigInteger(), nullable=False),
        sa.Column("species_entry_id", sa.BigInteger(), nullable=False),
        sa.Column("transport_id", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("solve_id", "species_entry_id", name="pk_network_solve_transport"),
        _fk("fk_network_solve_transport_solve_id_network_solve", ["solve_id"], ["network_solve.id"]),
        _fk("fk_network_solve_transport_species_entry_id_species_entry", ["species_entry_id"], ["species_entry.id"]),
        _fk("fk_network_solve_transport_transport_id_transport", ["transport_id"], ["transport.id"]),
        _fk(
            "fk_network_solve_transport_species_scope",
            ["transport_id", "species_entry_id"],
            ["transport.id", "transport.species_entry_id"],
        ),
    )
    op.create_index("ix_network_solve_transport_species_entry_id", "network_solve_transport", ["species_entry_id"])
    op.create_index("ix_network_solve_transport_transport_id", "network_solve_transport", ["transport_id"])

    treatment = postgresql.ENUM(*_TREATMENTS, name="network_channel_rate_treatment")
    treatment.create(op.get_bind())
    op.create_table(
        "network_solve_channel_treatment",
        sa.Column("solve_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_microreaction_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "treatment",
            postgresql.ENUM(*_TREATMENTS, name="network_channel_rate_treatment", create_type=False),
            nullable=False,
        ),
        sa.Column("high_pressure_kinetics_id", sa.BigInteger(), nullable=True),
        sa.PrimaryKeyConstraint("solve_id", "channel_microreaction_id", name="pk_network_solve_channel_treatment"),
        _fk("fk_network_solve_channel_treatment_solve_id_network_solve", ["solve_id"], ["network_solve.id"]),
        _fk(
            "fk_nsct_channel_microreaction",
            ["channel_microreaction_id"],
            ["network_channel_microreaction.id"],
        ),
        _fk(
            "fk_nsct_high_pressure_kinetics",
            ["high_pressure_kinetics_id"],
            ["kinetics.id"],
        ),
        sa.CheckConstraint(
            "(treatment = 'inverse_laplace_transform') = (high_pressure_kinetics_id IS NOT NULL)",
            name="ilt_cites_kinetics",
        ),
    )
    op.create_index(
        "ix_network_solve_channel_treatment_channel_microreaction_id",
        "network_solve_channel_treatment",
        ["channel_microreaction_id"],
    )
    op.create_index(
        "ix_network_solve_channel_treatment_high_pressure_kinetics_id",
        "network_solve_channel_treatment",
        ["high_pressure_kinetics_id"],
    )

    for table in _TABLES:
        op.execute(
            f"CREATE TRIGGER trg_as_child_{table} BEFORE INSERT OR DELETE OR UPDATE ON public.{table} "
            "FOR EACH ROW EXECUTE FUNCTION public.tckdb_guard_accepted_child('network_solve', 'solve_id')"
        )
        op.execute(
            f"CREATE TRIGGER trg_as_truncate_{table} BEFORE TRUNCATE ON public.{table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION public.tckdb_reject_truncate()"
        )
    op.execute(
        "CREATE TRIGGER trg_mt_network_solve_transport_species_entry_id BEFORE INSERT OR UPDATE OF species_entry_id "
        "ON public.network_solve_transport FOR EACH ROW EXECUTE FUNCTION "
        "public.tckdb_refuse_merged_target('species_entry', 'species_entry_id', 'merged_into_species_entry_id')"
    )


def downgrade() -> None:
    op.drop_table("network_solve_channel_treatment")
    op.execute("DROP TYPE network_channel_rate_treatment")
    op.drop_table("network_solve_transport")
    op.drop_constraint("uq_transport_scope_species", "transport", type_="unique")
