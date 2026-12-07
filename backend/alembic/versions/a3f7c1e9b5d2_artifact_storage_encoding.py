"""Artifact storage encoding: how each artifact's object is held, and the queue of objects awaiting compression.

Adds ``calculation_artifact.storage_encoding`` (``identity`` or ``zstd``, default ``identity``) and
``calculation_artifact.stored_bytes`` (the stored object's size, NULL while ``identity``), with a check tying the two
together, and the table ``artifact_compression_queue``. Every existing row reads ``identity``; no stored object is
touched.

The accepted-science guard on ``calculation_artifact`` is recreated to fire only when a column other than the two storage
columns is written, so switching how an object is stored does not need a declared repair. The function and its arguments
are unchanged.

``downgrade`` stops, naming how many, while any row is ``zstd``: run ``compress_stored_artifacts.py --to-raw`` first.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "a3f7c1e9b5d2"
down_revision: Union[str, Sequence[str], None] = "e4a9c2d7b185"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ENCODING = postgresql.ENUM("identity", "zstd", name="artifact_storage_encoding", create_type=False)

#: Every column of ``calculation_artifact`` except the two storage columns.
_GUARDED_COLUMNS = (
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


def upgrade() -> None:
    _ENCODING.create(op.get_bind(), checkfirst=False)
    op.add_column(
        "calculation_artifact",
        sa.Column("storage_encoding", _ENCODING, server_default="identity", nullable=False),
    )
    op.add_column("calculation_artifact", sa.Column("stored_bytes", sa.BigInteger(), nullable=True))
    op.create_check_constraint(
        op.f("ck_calculation_artifact_storage_encoding_shape"),
        "calculation_artifact",
        "(storage_encoding = 'identity' AND stored_bytes IS NULL) OR (storage_encoding = 'zstd' AND stored_bytes IS NOT NULL AND stored_bytes > 0)",
    )
    op.create_table(
        "artifact_compression_queue",
        sa.Column("sha256", sa.CHAR(64), nullable=False),
        sa.Column("enqueued_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("sha256", name=op.f("pk_artifact_compression_queue")),
        sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name=op.f("ck_artifact_compression_queue_sha256_lower_hex")),
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_artifact_compression_queue_attempts_not_negative")),
    )
    op.execute("DROP TRIGGER trg_as_child_16 ON public.calculation_artifact")
    op.execute(
        "CREATE TRIGGER trg_as_child_16 BEFORE INSERT OR DELETE OR UPDATE OF "
        + ", ".join(_GUARDED_COLUMNS)
        + " ON public.calculation_artifact FOR EACH ROW "
        "EXECUTE FUNCTION public.tckdb_guard_accepted_child('calculation', 'calculation_id')"
    )


def downgrade() -> None:
    bind = op.get_bind()
    compressed = bind.scalar(sa.text("SELECT count(*) FROM calculation_artifact WHERE storage_encoding = 'zstd'"))
    if compressed:
        raise RuntimeError(
            f"{compressed} calculation_artifact row(s) are stored zstd-compressed; run "
            "backend/scripts/ops/compress_stored_artifacts.py --to-raw --apply first"
        )
    op.execute("DROP TRIGGER trg_as_child_16 ON public.calculation_artifact")
    op.execute(
        "CREATE TRIGGER trg_as_child_16 BEFORE INSERT OR DELETE OR UPDATE ON public.calculation_artifact "
        "FOR EACH ROW EXECUTE FUNCTION public.tckdb_guard_accepted_child('calculation', 'calculation_id')"
    )
    op.drop_table("artifact_compression_queue")
    op.drop_constraint(op.f("ck_calculation_artifact_storage_encoding_shape"), "calculation_artifact", type_="check")
    op.drop_column("calculation_artifact", "stored_bytes")
    op.drop_column("calculation_artifact", "storage_encoding")
    _ENCODING.drop(bind, checkfirst=False)
