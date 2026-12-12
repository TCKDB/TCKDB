"""Record what masking changed on an uploaded artifact.

Adds ``calculation_artifact.original_sha256`` (the digest of the file as uploaded), ``masking_rule`` (enum
``artifact_masking_rule``) and ``masking_rule_version``, with a check that the three are all NULL or all set and that the
original differs from the stored ``sha256``, and a partial index on ``original_sha256``. Existing rows read NULL in all
three; no stored object or row value is changed.

The accepted-science guard on ``calculation_artifact`` is recreated to fire on a write to the three new columns as well.
The function and its arguments are unchanged.

``downgrade`` stops, naming how many, while any row records an original: the digest is lost on downgrade, so the three
columns are cleared by hand once that is accepted.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c2e8a5d7f419"
down_revision: Union[str, Sequence[str], None] = "882e5f6646ca"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_RULE = postgresql.ENUM("gaussian_timing", name="artifact_masking_rule", create_type=False)

#: The columns the guard watches before this revision: every column except the two storage columns.
_GUARDED_BEFORE = (
    "id",
    "calculation_id",
    "kind",
    "uri",
    "sha256",
    "bytes",
    "filename",
    "note",
    "created_by",
    "created_at",
    "public_ref",
)
_NEW_COLUMNS = ("original_sha256", "masking_rule", "masking_rule_version")


def _recreate_guard(columns: Sequence[str]) -> None:
    op.execute("DROP TRIGGER trg_as_child_16 ON public.calculation_artifact")
    op.execute(
        "CREATE TRIGGER trg_as_child_16 BEFORE INSERT OR DELETE OR UPDATE OF "
        + ", ".join(columns)
        + " ON public.calculation_artifact FOR EACH ROW "
        "EXECUTE FUNCTION public.tckdb_guard_accepted_child('calculation', 'calculation_id')"
    )


def upgrade() -> None:
    _RULE.create(op.get_bind(), checkfirst=False)
    op.add_column("calculation_artifact", sa.Column("original_sha256", sa.CHAR(64), nullable=True))
    op.add_column("calculation_artifact", sa.Column("masking_rule", _RULE, nullable=True))
    op.add_column("calculation_artifact", sa.Column("masking_rule_version", sa.SmallInteger(), nullable=True))
    op.create_check_constraint(
        op.f("ck_calculation_artifact_original_sha256_lower_hex"),
        "calculation_artifact",
        "original_sha256 ~ '^[0-9a-f]{64}$'",
    )
    op.create_check_constraint(
        op.f("ck_calculation_artifact_artifact_masking_shape"),
        "calculation_artifact",
        "(original_sha256 IS NULL AND masking_rule IS NULL AND masking_rule_version IS NULL) "
        "OR (original_sha256 IS NOT NULL AND masking_rule IS NOT NULL "
        "AND masking_rule_version IS NOT NULL AND masking_rule_version >= 1 "
        "AND original_sha256 <> sha256)",
    )
    op.create_index(
        op.f("ix_calculation_artifact_original_sha256"),
        "calculation_artifact",
        ["original_sha256"],
        postgresql_where=sa.text("original_sha256 IS NOT NULL"),
    )
    _recreate_guard(_GUARDED_BEFORE + _NEW_COLUMNS)


def downgrade() -> None:
    bind = op.get_bind()
    recorded = bind.scalar(sa.text("SELECT count(*) FROM calculation_artifact WHERE original_sha256 IS NOT NULL"))
    if recorded:
        raise RuntimeError(
            f"{recorded} calculation_artifact row(s) record an original digest that masking replaced; "
            "downgrading drops it. Clear original_sha256, masking_rule and masking_rule_version first "
            "once that loss is accepted"
        )
    _recreate_guard(_GUARDED_BEFORE)
    op.drop_index(op.f("ix_calculation_artifact_original_sha256"), table_name="calculation_artifact")
    op.drop_constraint(op.f("ck_calculation_artifact_artifact_masking_shape"), "calculation_artifact", type_="check")
    op.drop_constraint(op.f("ck_calculation_artifact_original_sha256_lower_hex"), "calculation_artifact", type_="check")
    op.drop_column("calculation_artifact", "masking_rule_version")
    op.drop_column("calculation_artifact", "masking_rule")
    op.drop_column("calculation_artifact", "original_sha256")
    _RULE.drop(bind, checkfirst=False)
