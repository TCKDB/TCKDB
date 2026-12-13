"""Contributor groups, group memberships, account requests and account invites.

Adds ``contributor_group`` (a maintainer-kept list, merged by forwarding), ``contributor_group_membership`` (a row per
join with an end date, never deleted), ``account_request`` (a request for an account, its personal fields nullable so
they can be purged after a decision) and ``account_invite`` (a single-use link, stored as a hash), and the enums they
use. ``app_user`` is not changed and no row is written.

Every foreign key is ``DEFERRABLE INITIALLY IMMEDIATE`` so an archive restore can insert a merged group before the
group it forwards to.

``downgrade`` drops the four tables and the four enums, and every request, invite, group and membership with them.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "e4a7c1d9b358"
down_revision: Union[str, Sequence[str], None] = "c2e8a5d7f419"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_REQUEST_STATUS = postgresql.ENUM("pending", "approved", "declined", name="account_request_status", create_type=False)
_GROUP_STATUS = postgresql.ENUM("active", "merged", "retired", name="contributor_group_status", create_type=False)
_GROUP_OUTCOME = postgresql.ENUM(
    "requested_existing",
    "proposed_accepted",
    "proposed_merged",
    "proposed_declined",
    name="account_request_group_outcome",
    create_type=False,
)
_MEMBERSHIP_END = postgresql.ENUM("removed", "group_merged", name="group_membership_end", create_type=False)
_ENUMS = (_REQUEST_STATUS, _GROUP_STATUS, _GROUP_OUTCOME, _MEMBERSHIP_END)


def _fk(column: str, target: str, name: str | None = None) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [target], name=name, initially="IMMEDIATE", deferrable=True
    )


def _now() -> sa.TextClause:
    return sa.text("now()")


def upgrade() -> None:
    bind = op.get_bind()
    for enum in _ENUMS:
        enum.create(bind, checkfirst=True)
    inspector = sa.inspect(bind)

    if not inspector.has_table("contributor_group"):
        op.create_table(
            "contributor_group",
            sa.Column("id", sa.BigInteger(), nullable=False),
            sa.Column("name", sa.Text(), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            sa.Column("status", _GROUP_STATUS, server_default="active", nullable=False),
            sa.Column("merged_into_group_id", sa.BigInteger(), nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=_now(), nullable=False),
            sa.Column("created_by", sa.BigInteger(), nullable=True),
            sa.Column("public_ref", sa.String(length=40), nullable=False),
            sa.CheckConstraint(
                "(status = 'merged') = (merged_into_group_id IS NOT NULL)",
                name=op.f("ck_contributor_group_merged_iff_target"),
            ),
            sa.CheckConstraint(
                "merged_into_group_id IS NULL OR merged_into_group_id <> id",
                name=op.f("ck_contributor_group_not_merged_into_itself"),
            ),
            sa.CheckConstraint("btrim(name) <> ''", name=op.f("ck_contributor_group_name_not_blank")),
            _fk("merged_into_group_id", "contributor_group.id", op.f("fk_contributor_group_merged_into_group_id_contributor_group")),
            _fk("created_by", "app_user.id", op.f("fk_contributor_group_created_by_app_user")),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_contributor_group")),
        )
        op.create_index(op.f("ix_contributor_group_public_ref"), "contributor_group", ["public_ref"], unique=True)
        op.create_index("uq_contributor_group_lower_name", "contributor_group", [sa.text("lower(name)")], unique=True)
        op.create_index("ix_contributor_group_merged_into_group_id", "contributor_group", ["merged_into_group_id"])

    if not inspector.has_table("contributor_group_membership"):
        op.create_table(
            "contributor_group_membership",
            sa.Column("id", sa.BigInteger(), nullable=False),
            sa.Column("user_id", sa.BigInteger(), nullable=False),
            sa.Column("group_id", sa.BigInteger(), nullable=False),
            sa.Column("added_by", sa.BigInteger(), nullable=True),
            sa.Column("ended_at", sa.DateTime(), nullable=True),
            sa.Column("ended_by", sa.BigInteger(), nullable=True),
            sa.Column("end_reason", _MEMBERSHIP_END, nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=_now(), nullable=False),
            sa.CheckConstraint(
                "(ended_at IS NULL) = (end_reason IS NULL) AND (ended_at IS NULL) = (ended_by IS NULL)",
                name=op.f("ck_contributor_group_membership_ended_together"),
            ),
            _fk("user_id", "app_user.id", op.f("fk_contributor_group_membership_user_id_app_user")),
            _fk("group_id", "contributor_group.id", op.f("fk_contributor_group_membership_group_id_contributor_group")),
            _fk("added_by", "app_user.id", op.f("fk_contributor_group_membership_added_by_app_user")),
            _fk("ended_by", "app_user.id", op.f("fk_contributor_group_membership_ended_by_app_user")),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_contributor_group_membership")),
        )
        live = sa.text("ended_at IS NULL")
        op.create_index(
            "uq_contributor_group_membership_live",
            "contributor_group_membership",
            ["user_id", "group_id"],
            unique=True,
            postgresql_where=live,
        )
        op.create_index(
            "ix_contributor_group_membership_live_user_id",
            "contributor_group_membership",
            ["user_id"],
            postgresql_where=live,
        )
        op.create_index(
            "ix_contributor_group_membership_live_group_id",
            "contributor_group_membership",
            ["group_id"],
            postgresql_where=live,
        )

    if not inspector.has_table("account_request"):
        op.create_table(
            "account_request",
            sa.Column("id", sa.BigInteger(), nullable=False),
            sa.Column("status", _REQUEST_STATUS, server_default="pending", nullable=False),
            sa.Column("requested_username", sa.Text(), nullable=True),
            sa.Column("full_name", sa.Text(), nullable=True),
            sa.Column("email", sa.Text(), nullable=True),
            sa.Column("orcid", sa.CHAR(length=19), nullable=True),
            sa.Column("affiliation", sa.Text(), nullable=True),
            sa.Column("message", sa.Text(), nullable=True),
            sa.Column("requested_group_id", sa.BigInteger(), nullable=True),
            sa.Column("proposed_group_name", sa.Text(), nullable=True),
            sa.Column("submit_count", sa.Integer(), server_default="1", nullable=False),
            sa.Column("last_submitted_at", sa.DateTime(), nullable=True),
            sa.Column("decided_at", sa.DateTime(), nullable=True),
            sa.Column("decided_by", sa.BigInteger(), nullable=True),
            sa.Column("decision_note", sa.Text(), nullable=True),
            sa.Column("group_outcome", _GROUP_OUTCOME, nullable=True),
            sa.Column("created_user_id", sa.BigInteger(), nullable=True),
            sa.Column("personal_data_purged_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=_now(), nullable=False),
            sa.Column("public_ref", sa.String(length=40), nullable=False),
            sa.CheckConstraint(
                "num_nonnulls(requested_group_id, proposed_group_name) = 1",
                name=op.f("ck_account_request_one_group_choice"),
            ),
            sa.CheckConstraint(
                "status <> 'pending' OR email IS NOT NULL", name=op.f("ck_account_request_pending_has_email")
            ),
            sa.CheckConstraint(
                "(status = 'approved') = (created_user_id IS NOT NULL)",
                name=op.f("ck_account_request_approved_iff_created_user"),
            ),
            sa.CheckConstraint(
                "(status = 'pending') = (decided_at IS NULL)", name=op.f("ck_account_request_pending_iff_undecided")
            ),
            sa.CheckConstraint(
                "message IS NULL OR char_length(message) <= 2000", name=op.f("ck_account_request_message_length")
            ),
            _fk("requested_group_id", "contributor_group.id", op.f("fk_account_request_requested_group_id_contributor_group")),
            _fk("decided_by", "app_user.id", op.f("fk_account_request_decided_by_app_user")),
            _fk("created_user_id", "app_user.id", op.f("fk_account_request_created_user_id_app_user")),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_account_request")),
        )
        op.create_index(op.f("ix_account_request_public_ref"), "account_request", ["public_ref"], unique=True)
        op.create_index(
            "uq_account_request_pending_lower_email",
            "account_request",
            [sa.text("lower(email)")],
            unique=True,
            postgresql_where=sa.text("status = 'pending'"),
        )
        op.create_index("ix_account_request_status_created_at", "account_request", ["status", "created_at"])
        op.create_index("ix_account_request_lower_email", "account_request", [sa.text("lower(email)")])
        op.create_index("ix_account_request_orcid", "account_request", ["orcid"])

    if not inspector.has_table("account_invite"):
        op.create_table(
            "account_invite",
            sa.Column("id", sa.BigInteger(), nullable=False),
            sa.Column("user_id", sa.BigInteger(), nullable=False),
            sa.Column("account_request_id", sa.BigInteger(), nullable=True),
            sa.Column("token_hash", sa.CHAR(length=64), nullable=False),
            sa.Column("created_by", sa.BigInteger(), nullable=False),
            sa.Column("expires_at", sa.DateTime(), nullable=False),
            sa.Column("redeemed_at", sa.DateTime(), nullable=True),
            sa.Column("revoked_at", sa.DateTime(), nullable=True),
            sa.Column("created_at", sa.DateTime(), server_default=_now(), nullable=False),
            sa.CheckConstraint(
                "NOT (redeemed_at IS NOT NULL AND revoked_at IS NOT NULL)",
                name=op.f("ck_account_invite_not_redeemed_and_revoked"),
            ),
            _fk("user_id", "app_user.id", op.f("fk_account_invite_user_id_app_user")),
            _fk("account_request_id", "account_request.id", op.f("fk_account_invite_account_request_id_account_request")),
            _fk("created_by", "app_user.id", op.f("fk_account_invite_created_by_app_user")),
            sa.PrimaryKeyConstraint("id", name=op.f("pk_account_invite")),
            sa.UniqueConstraint("token_hash", name=op.f("uq_account_invite_token_hash")),
        )
        op.create_index(
            "uq_account_invite_live_user_id",
            "account_invite",
            ["user_id"],
            unique=True,
            postgresql_where=sa.text("redeemed_at IS NULL AND revoked_at IS NULL"),
        )


def downgrade() -> None:
    op.drop_index(
        "uq_account_invite_live_user_id",
        table_name="account_invite",
        postgresql_where=sa.text("redeemed_at IS NULL AND revoked_at IS NULL"),
    )
    op.drop_table("account_invite")

    op.drop_index("ix_account_request_orcid", table_name="account_request")
    op.drop_index("ix_account_request_lower_email", table_name="account_request")
    op.drop_index("ix_account_request_status_created_at", table_name="account_request")
    op.drop_index(
        "uq_account_request_pending_lower_email",
        table_name="account_request",
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.drop_index(op.f("ix_account_request_public_ref"), table_name="account_request")
    op.drop_table("account_request")

    live = sa.text("ended_at IS NULL")
    op.drop_index(
        "ix_contributor_group_membership_live_group_id", table_name="contributor_group_membership", postgresql_where=live
    )
    op.drop_index(
        "ix_contributor_group_membership_live_user_id", table_name="contributor_group_membership", postgresql_where=live
    )
    op.drop_index(
        "uq_contributor_group_membership_live", table_name="contributor_group_membership", postgresql_where=live
    )
    op.drop_table("contributor_group_membership")

    op.drop_index("ix_contributor_group_merged_into_group_id", table_name="contributor_group")
    op.drop_index("uq_contributor_group_lower_name", table_name="contributor_group")
    op.drop_index(op.f("ix_contributor_group_public_ref"), table_name="contributor_group")
    op.drop_table("contributor_group")

    bind = op.get_bind()
    for enum in reversed(_ENUMS):
        enum.drop(bind, checkfirst=True)
