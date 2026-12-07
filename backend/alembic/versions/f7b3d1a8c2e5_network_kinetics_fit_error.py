"""The computed error of a fit against a table of its determination.

Adds ``network_kinetics_fit_error``: one row for each (fit, table) pair of a determination, with the maximum and root
mean square of ``|log10(k_fit / k_table)|``, the maximum of ``|k_fit / k_table - 1|``, the number of table points used
and the number outside the fit's range. It carries the accepted-science child guard through the fit's solve and the
truncate guard of the other solve children. No stored row is changed and nothing is backfilled: an error is measured
when a table is deposited.

``downgrade`` drops the table with its rows.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "f7b3d1a8c2e5"
down_revision: Union[str, Sequence[str], None] = "e4a9c2d7b185"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "network_kinetics_fit_error"


def _fk(name: str, column: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], ["network_kinetics.id"], name=name, deferrable=True, initially="IMMEDIATE"
    )


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("fit_kinetics_id", sa.BigInteger(), nullable=False),
        sa.Column("table_kinetics_id", sa.BigInteger(), nullable=False),
        sa.Column("points_used", sa.Integer(), nullable=False),
        sa.Column("points_outside_range", sa.Integer(), nullable=False),
        sa.Column("max_log10_error", sa.Double(), nullable=False),
        sa.Column("rms_log10_error", sa.Double(), nullable=False),
        sa.Column("max_relative_error", sa.Double(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("fit_kinetics_id", "table_kinetics_id", name="pk_network_kinetics_fit_error"),
        _fk("fk_nkfe_fit_kinetics_id", "fit_kinetics_id"),
        _fk("fk_nkfe_table_kinetics_id", "table_kinetics_id"),
        sa.CheckConstraint("fit_kinetics_id <> table_kinetics_id", name=op.f("ck_network_kinetics_fit_error_fit_is_not_table")),
        sa.CheckConstraint("points_used >= 1", name=op.f("ck_network_kinetics_fit_error_points_used_ge_1")),
        sa.CheckConstraint(
            "points_outside_range >= 0", name=op.f("ck_network_kinetics_fit_error_points_outside_range_ge_0")
        ),
        sa.CheckConstraint(
            "max_log10_error >= 0 AND rms_log10_error >= 0 AND max_relative_error >= 0",
            name=op.f("ck_network_kinetics_fit_error_errors_not_negative"),
        ),
    )
    op.create_index(
        "ix_network_kinetics_fit_error_table_kinetics_id", _TABLE, ["table_kinetics_id"]
    )
    op.execute(
        f"CREATE TRIGGER trg_as_via_{_TABLE} BEFORE INSERT OR DELETE OR UPDATE ON public.{_TABLE} "
        "FOR EACH ROW EXECUTE FUNCTION "
        "public.tckdb_guard_accepted_via_child('network_solve', 'fit_kinetics_id', 'network_kinetics', 'id', 'solve_id')"
    )
    op.execute(
        f"CREATE TRIGGER trg_as_truncate_{_TABLE} BEFORE TRUNCATE ON public.{_TABLE} "
        "FOR EACH STATEMENT EXECUTE FUNCTION public.tckdb_reject_truncate()"
    )


def downgrade() -> None:
    op.drop_table(_TABLE)
