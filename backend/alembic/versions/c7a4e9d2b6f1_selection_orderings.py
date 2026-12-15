"""Stored, versioned selection orderings and the seeded default.

Adds ``selection_ordering`` (one published version of a named ordering: its rules from the closed rule vocabulary, their
digest, an author) and ``selection_ordering_default`` (the ordering a selection applies when its request names none).
``selection_ordering`` is append-only: a trigger rejects ``UPDATE``, ``DELETE`` and ``TRUNCATE``, so a published version
never changes and a change is a new version.

Seeds ``tckdb_default`` version 1 (review rank, method group of the energy level, newest first) and points the instance
default at it. The digest and public ref are literals: the digest is the SHA-256 of the canonical JSON of the rules, the
ref is derived from name, version and digest.

``downgrade`` drops both tables and the enum with their data.
"""

from __future__ import annotations

import json
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c7a4e9d2b6f1"
down_revision: Union[str, Sequence[str], None] = "b9e2c5a7d314"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SEED_NAME = "tckdb_default"
_SEED_VERSION = 1
_SEED_DIGEST = "ec61409f95f0b1c44b86727eea555eb6dd554d0e53a9c669047165bafa24759b"
_SEED_REF = "ord_v4ubocvwhznhfhyepcdrb6ovt4"
_SEED_RULES = [
    {"kind": "review_rank"},
    {
        "kind": "method_group",
        "tiers": [
            ["cc_benchmark", "cc_standard"],
            ["multireference"],
            ["coupled_cluster_high_t1"],
            ["composite"],
            ["composite_unvalidated"],
            ["dft_bac"],
            ["dft", "correlated_wavefunction"],
            ["semiempirical"],
            ["unclassified"],
        ],
    },
    {"kind": "deposited_at", "direction": "newest_first"},
]


def upgrade() -> None:
    author_kind = postgresql.ENUM("instance", "user", name="selection_ordering_author_kind", create_type=False)
    author_kind.create(op.get_bind(), checkfirst=True)

    op.create_table(
        "selection_ordering",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("author_kind", author_kind, nullable=False),
        sa.Column("rule_vocabulary_version", sa.Integer(), nullable=False),
        sa.Column("rules", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("rules_digest", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("public_ref", sa.String(length=40), nullable=False),
        sa.CheckConstraint("name ~ '^[a-z][a-z0-9_]{0,63}$'", name=op.f("ck_selection_ordering_name_token")),
        sa.CheckConstraint("version >= 1", name=op.f("ck_selection_ordering_version_positive")),
        sa.CheckConstraint(
            "rule_vocabulary_version >= 1", name=op.f("ck_selection_ordering_rule_vocabulary_version_positive")
        ),
        sa.CheckConstraint(
            "jsonb_typeof(rules) = 'array' AND jsonb_array_length(rules) >= 1",
            name=op.f("ck_selection_ordering_rules_nonempty_array"),
        ),
        sa.CheckConstraint("rules_digest ~ '^[0-9a-f]{64}$'", name=op.f("ck_selection_ordering_rules_digest_hex")),
        sa.CheckConstraint(
            "(author_kind = 'user') = (created_by IS NOT NULL)",
            name=op.f("ck_selection_ordering_author_kind_matches_created_by"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["app_user.id"],
            name=op.f("fk_selection_ordering_created_by_app_user"),
            deferrable=True,
            initially="IMMEDIATE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_selection_ordering")),
        sa.UniqueConstraint("name", "version", name="uq_selection_ordering_name_version"),
    )
    op.create_index(op.f("ix_selection_ordering_public_ref"), "selection_ordering", ["public_ref"], unique=True)

    op.create_table(
        "selection_ordering_default",
        sa.Column("scope", sa.String(length=16), nullable=False),
        sa.Column("ordering_id", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("scope = 'instance'", name=op.f("ck_selection_ordering_default_scope_instance")),
        sa.ForeignKeyConstraint(
            ["ordering_id"],
            ["selection_ordering.id"],
            name=op.f("fk_selection_ordering_default_ordering_id_selection_ordering"),
            deferrable=True,
            initially="IMMEDIATE",
        ),
        sa.PrimaryKeyConstraint("scope", name=op.f("pk_selection_ordering_default")),
    )

    op.execute(
        "CREATE TRIGGER trg_append_only_selection_ordering BEFORE UPDATE OR DELETE ON public.selection_ordering "
        "FOR EACH ROW EXECUTE FUNCTION public.tckdb_reject_mutation()"
    )
    op.execute(
        "CREATE TRIGGER trg_selection_ordering_no_truncate BEFORE TRUNCATE ON public.selection_ordering "
        "FOR EACH STATEMENT EXECUTE FUNCTION public.tckdb_reject_truncate()"
    )

    bind = op.get_bind()
    ordering_id = bind.execute(
        sa.text(
            "INSERT INTO selection_ordering "
            "(name, version, author_kind, rule_vocabulary_version, rules, rules_digest, public_ref) "
            "VALUES (:name, :version, 'instance', 1, CAST(:rules AS jsonb), :digest, :ref) RETURNING id"
        ),
        {
            "name": _SEED_NAME,
            "version": _SEED_VERSION,
            "rules": json.dumps(_SEED_RULES),
            "digest": _SEED_DIGEST,
            "ref": _SEED_REF,
        },
    ).scalar_one()
    bind.execute(
        sa.text("INSERT INTO selection_ordering_default (scope, ordering_id) VALUES ('instance', :ordering_id)"),
        {"ordering_id": ordering_id},
    )


def downgrade() -> None:
    op.drop_table("selection_ordering_default")
    op.drop_index(op.f("ix_selection_ordering_public_ref"), table_name="selection_ordering")
    op.drop_table("selection_ordering")
    postgresql.ENUM(name="selection_ordering_author_kind").drop(op.get_bind(), checkfirst=True)
