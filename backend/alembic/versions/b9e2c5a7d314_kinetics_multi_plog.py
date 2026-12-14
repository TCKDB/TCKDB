"""Store a sum of PLOG tables as one kinetics record.

Adds the ``multi_plog`` value to ``kinetics_model_kind`` and ``kinetics_plog.term_index`` (``INTEGER NOT NULL DEFAULT
0``, checked ``>= 0``). Stored PLOG entries become term 0, the one table of a plain ``plog`` record; the terms of a
``multi_plog`` record are numbered from 1. The entry key ``uq_kinetics_plog_entry`` widens from
``(kinetics_id, entry_index)`` to ``(kinetics_id, term_index, entry_index)``.

``downgrade`` refuses while a ``multi_plog`` record or an entry in a term other than 0 exists, since removing either
would delete or merge stored rates; otherwise it restores the two-column key, drops the column and rebuilds the enum
without the value.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "b9e2c5a7d314"
down_revision: Union[str, Sequence[str], None] = "e7a3c9b1d548"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_KEY = "uq_kinetics_plog_entry"
_CHECK = "ck_kinetics_plog_plog_term_index_ge_0"
_KINDS_WITHOUT_VALUE = (
    "arrhenius",
    "modified_arrhenius",
    "lindemann",
    "troe",
    "sri",
    "plog",
    "chebyshev",
    "multi_arrhenius",
)


def upgrade() -> None:
    op.execute("ALTER TYPE kinetics_model_kind ADD VALUE IF NOT EXISTS 'multi_plog' AFTER 'multi_arrhenius'")
    op.add_column(
        "kinetics_plog", sa.Column("term_index", sa.Integer(), server_default=sa.text("0"), nullable=False)
    )
    op.create_check_constraint(op.f(_CHECK), "kinetics_plog", "term_index >= 0")
    op.drop_constraint(_KEY, "kinetics_plog", type_="unique")
    op.create_unique_constraint(_KEY, "kinetics_plog", ["kinetics_id", "term_index", "entry_index"])


def downgrade() -> None:
    bind = op.get_bind()
    records = bind.scalar(sa.text("SELECT count(*) FROM kinetics WHERE model_kind::text = 'multi_plog'"))
    entries = bind.scalar(sa.text("SELECT count(*) FROM kinetics_plog WHERE term_index <> 0"))
    if records or entries:
        raise RuntimeError(
            f"{records} kinetics record(s) of model_kind 'multi_plog' and {entries} kinetics_plog entr(ies) with "
            "term_index other than 0 exist; delete those records before downgrading, as dropping the column or the "
            "enum value would delete or merge their terms."
        )
    op.drop_constraint(_KEY, "kinetics_plog", type_="unique")
    op.create_unique_constraint(_KEY, "kinetics_plog", ["kinetics_id", "entry_index"])
    op.drop_constraint(op.f(_CHECK), "kinetics_plog", type_="check")
    op.drop_column("kinetics_plog", "term_index")
    op.execute("ALTER TABLE kinetics ALTER COLUMN model_kind DROP DEFAULT")
    op.execute("ALTER TYPE kinetics_model_kind RENAME TO kinetics_model_kind_old")
    labels = ", ".join(f"'{label}'" for label in _KINDS_WITHOUT_VALUE)
    op.execute(f"CREATE TYPE kinetics_model_kind AS ENUM ({labels})")
    op.execute(
        "ALTER TABLE kinetics ALTER COLUMN model_kind TYPE kinetics_model_kind "
        "USING model_kind::text::kinetics_model_kind"
    )
    op.execute("ALTER TABLE kinetics ALTER COLUMN model_kind SET DEFAULT 'modified_arrhenius'")
    op.execute("DROP TYPE kinetics_model_kind_old")
