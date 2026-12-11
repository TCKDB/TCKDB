"""Review events: the submission approval that made the change.

Adds the nullable ``record_review_event.submission_audit_event_id``, a foreign key to the ``curator_approved``
``submission_audit_event`` of the approval that wrote the event. It is NULL for every event written by a single-record
review, a bulk review or a rejection, and for every event that exists now. No row is changed.

``downgrade`` drops the column; the events stay.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "c3d9a5e1f7b4"
down_revision: Union[str, Sequence[str], None] = "b8e4a2c6d1f7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_FK = "fk_record_review_event_submission_audit_event_id"
_INDEX = "ix_record_review_event_submission_audit_event_id"


def upgrade() -> None:
    op.add_column("record_review_event", sa.Column("submission_audit_event_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        _FK,
        "record_review_event",
        "submission_audit_event",
        ["submission_audit_event_id"],
        ["id"],
        deferrable=True,
        initially="IMMEDIATE",
    )
    op.create_index(_INDEX, "record_review_event", ["submission_audit_event_id"])


def downgrade() -> None:
    op.drop_index(_INDEX, table_name="record_review_event")
    op.drop_constraint(_FK, "record_review_event", type_="foreignkey")
    op.drop_column("record_review_event", "submission_audit_event_id")
