"""Submission approval sample: the review event kind ``checked`` and the tables that store what an approval required.

Adds the value ``checked`` to the ``record_review_event_kind`` enum, and the append-only tables
``submission_approval_sample`` (the review rule one submission approval was held to) and
``submission_approval_sample_record`` (each record it required checked, and who checked it when). It also adds
``record_review.gaps_changed_at``, the time the stored gap list last changed, set from ``basis_checked_at`` (or the
row's creation) for each row that holds a gap. No other stored row is changed.

``downgrade`` drops the column, both tables and their enum types and rebuilds ``record_review_event_kind`` without the value.
``record_review_event`` is append-only, so events of the new kind are not deleted or rewritten: while any exists the
downgrade stops and names their number.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "e4a9c2d7b185"
down_revision: Union[str, Sequence[str], None] = "88017c6f1bfb"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_RULE = postgresql.ENUM("full_review", "flagged_and_sample", name="approval_sample_rule", create_type=False)
_REASON = postgresql.ENUM("full_review", "flagged", "sampled", name="approval_sample_reason", create_type=False)
_RECORD_TYPE = postgresql.ENUM(name="submission_record_type", create_type=False)

_TABLES = ("submission_approval_sample", "submission_approval_sample_record")


def _fk(column: str, target: str, name: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [target], name=name, deferrable=True, initially="IMMEDIATE")


def upgrade() -> None:
    op.execute("ALTER TYPE record_review_event_kind ADD VALUE IF NOT EXISTS 'checked'")
    op.add_column("record_review", sa.Column("gaps_changed_at", sa.DateTime(), nullable=True))
    op.execute(
        "UPDATE record_review SET gaps_changed_at = COALESCE(basis_checked_at, created_at) "
        "WHERE coalesce(cardinality(evidence_gaps), 0) > 0"
    )
    bind = op.get_bind()
    _RULE.create(bind, checkfirst=False)
    _REASON.create(bind, checkfirst=False)

    op.create_table(
        "submission_approval_sample",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("submission_id", sa.BigInteger(), nullable=False),
        sa.Column("audit_event_id", sa.BigInteger(), nullable=False),
        sa.Column("rule", _RULE, nullable=False),
        sa.Column("reviewable_count", sa.Integer(), nullable=False),
        sa.Column("flagged_count", sa.Integer(), nullable=False),
        sa.Column("unflagged_count", sa.Integer(), nullable=False),
        sa.Column("sample_size", sa.Integer(), nullable=False),
        sa.Column("full_review_below", sa.Integer(), nullable=False),
        sa.Column("sample_floor", sa.Integer(), nullable=False),
        sa.Column("seed_basis", sa.Text(), nullable=False),
        sa.Column("order_rule", sa.Text(), nullable=False),
        sa.Column("approved_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_submission_approval_sample")),
        _fk("submission_id", "submission.id", op.f("fk_submission_approval_sample_submission_id_submission")),
        _fk(
            "audit_event_id",
            "submission_audit_event.id",
            "fk_submission_approval_sample_audit_event_id",
        ),
        _fk("approved_by", "app_user.id", op.f("fk_submission_approval_sample_approved_by_app_user")),
        sa.UniqueConstraint("audit_event_id", name=op.f("uq_submission_approval_sample_audit_event_id")),
        sa.CheckConstraint(
            "reviewable_count >= 0 AND flagged_count >= 0 AND unflagged_count >= 0 AND sample_size >= 0 "
            "AND full_review_below >= 0 AND sample_floor >= 0",
            name=op.f("ck_submission_approval_sample_counts_not_negative"),
        ),
        sa.CheckConstraint(
            "reviewable_count = flagged_count + unflagged_count",
            name=op.f("ck_submission_approval_sample_counts_add_up"),
        ),
        sa.CheckConstraint(
            "sample_size <= unflagged_count", name=op.f("ck_submission_approval_sample_sample_within_unflagged")
        ),
        sa.CheckConstraint(
            "rule <> 'full_review' OR sample_size = 0",
            name=op.f("ck_submission_approval_sample_full_review_draws_no_sample"),
        ),
        sa.CheckConstraint(
            "(rule = 'full_review') = (reviewable_count < full_review_below)",
            name=op.f("ck_submission_approval_sample_rule_matches_threshold"),
        ),
    )
    op.create_index("ix_submission_approval_sample_submission_id", "submission_approval_sample", ["submission_id"])

    op.create_table(
        "submission_approval_sample_record",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("sample_id", sa.BigInteger(), nullable=False),
        sa.Column("record_type", _RECORD_TYPE, nullable=False),
        sa.Column("record_id", sa.BigInteger(), nullable=False),
        sa.Column("record_ref", sa.Text(), nullable=True),
        sa.Column("reason", _REASON, nullable=False),
        sa.Column("checked_by", sa.BigInteger(), nullable=False),
        sa.Column("checked_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_submission_approval_sample_record")),
        _fk(
            "sample_id",
            "submission_approval_sample.id",
            "fk_submission_approval_sample_record_sample_id",
        ),
        _fk("checked_by", "app_user.id", op.f("fk_submission_approval_sample_record_checked_by_app_user")),
        sa.UniqueConstraint(
            "sample_id",
            "record_type",
            "record_id",
            name=op.f("uq_submission_approval_sample_record_sample_id"),
        ),
    )

    for table in _TABLES:
        op.execute(
            f"CREATE TRIGGER trg_append_only_{table} BEFORE UPDATE OR DELETE ON public.{table} "
            "FOR EACH ROW EXECUTE FUNCTION public.tckdb_reject_mutation()"
        )
        op.execute(
            f"CREATE TRIGGER trg_{table}_no_truncate BEFORE TRUNCATE ON public.{table} "
            "FOR EACH STATEMENT EXECUTE FUNCTION public.tckdb_reject_truncate()"
        )


def downgrade() -> None:
    held = op.get_bind().scalar(
        sa.text("SELECT count(*) FROM record_review_event WHERE event_kind::text = 'checked'")
    )
    if held:
        raise RuntimeError(
            f"{held} record_review_event row(s) of kind 'checked' exist and the table is append-only; "
            "the enum value cannot be removed while they do."
        )
    op.drop_column("record_review", "gaps_changed_at")
    for table in reversed(_TABLES):
        op.execute(f"DROP TRIGGER trg_{table}_no_truncate ON public.{table}")
        op.execute(f"DROP TRIGGER trg_append_only_{table} ON public.{table}")
    op.drop_table("submission_approval_sample_record")
    op.drop_index("ix_submission_approval_sample_submission_id", table_name="submission_approval_sample")
    op.drop_table("submission_approval_sample")
    bind = op.get_bind()
    _REASON.drop(bind, checkfirst=False)
    _RULE.drop(bind, checkfirst=False)
    op.execute("ALTER TYPE record_review_event_kind RENAME TO record_review_event_kind_old")
    op.execute("CREATE TYPE record_review_event_kind AS ENUM ('created', 'status_change', 'basis_change')")
    op.execute(
        "ALTER TABLE record_review_event ALTER COLUMN event_kind TYPE record_review_event_kind "
        "USING event_kind::text::record_review_event_kind"
    )
    op.execute("DROP TYPE record_review_event_kind_old")
