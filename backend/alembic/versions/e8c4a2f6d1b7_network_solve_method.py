"""Network solve method as an enum.

Converts ``network_solve.me_method`` from text to the enum ``network_solve_method`` (``modified_strong_collision``,
``reservoir_state``, ``chemically_significant_eigenvalues``, ``simulation_least_squares``, ``other``). The column
stays nullable and no other column or constraint changes.

A stored text becomes the token it is a spelling of: the token in any letter case, with spaces or hyphens where the
token has underscores (``'Modified strong collision'`` becomes ``modified_strong_collision``). Nothing else maps.

A respelled solve that was ever approved is updated to its token under a repair declared in
``accepted_science_repair``, so the accepted-science trigger records the change, before the column type changes.

``upgrade`` stops before any change, listing solve public refs, when a solve's method text is a spelling of no
token, when its method is ``other`` and it has no note, or when a computed solve has no software release, a
software release with no version, no method or no bath gas
(``app.services.network_solve_requirements.plan_network_solve_requirements``). Run
``scripts/ops/network_solve_requirements_preflight.py`` first to see the list; correct or re-deposit those solves.

``downgrade`` converts the column back to text holding the tokens and drops the enum type. The spelling a row had
before ``upgrade`` is not restored.
"""

from __future__ import annotations

import hashlib
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "e8c4a2f6d1b7"
# After f4b9d2e6a1c8, which commits first, so a solve this revision stops on can be deleted before it runs.
down_revision: Union[str, Sequence[str], None] = "f4b9d2e6a1c8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_REASON = (
    "Network solve method as an enum ({revision}). Respells me_method as the token it is a spelling of; the method "
    "named is unchanged."
)


def upgrade() -> None:
    from app.services.network_solve_requirements import METHOD_TOKENS, plan_network_solve_requirements

    bind = op.get_bind()
    plan = plan_network_solve_requirements(bind)
    if plan.problems:
        raise RuntimeError(
            f"{revision} stops: {len(plan.problems)} network solve(s) do not meet the rules of a deposited solve; "
            "correct or re-deposit them before upgrading:\n  " + "\n  ".join(plan.problems)
        )

    stated = bind.scalar(sa.text("SELECT count(*) FROM network_solve WHERE me_method IS NOT NULL"))
    approved = set(plan.respelled_approved)
    if approved:
        # An accepted solve refuses UPDATE unless the repair is declared in this transaction.
        bind.execute(
            sa.text(
                "INSERT INTO accepted_science_repair (target_table, declared_columns, alembic_revision, reason) "
                "VALUES ('network_solve', CAST('{me_method}' AS text[]), :rev, :reason)"
            ),
            {"rev": revision, "reason": _REASON.format(revision=revision)},
        )
        bind.execute(
            sa.text("UPDATE network_solve SET me_method = :token WHERE public_ref = :ref"),
            [{"ref": ref, "token": token} for ref, _stored, token in plan.respelled if ref in approved],
        )
        # The update queues the deferred triggers of network_solve; ALTER TABLE refuses a table with pending events.
        bind.execute(sa.text("SET CONSTRAINTS ALL IMMEDIATE"))
        bind.execute(sa.text("SET CONSTRAINTS ALL DEFERRED"))
    postgresql.ENUM(*METHOD_TOKENS, name="network_solve_method").create(bind)
    # ALTER TABLE takes no bound parameters. Each stored spelling is matched by its SHA-256, so the statement holds
    # only hex digests and tokens and never a stored text.
    branches = " ".join(
        f"WHEN '{hashlib.sha256(text.encode('utf-8')).hexdigest()}' THEN '{token}'"
        for text, token in sorted({**plan.mapping, **{token: token for token in METHOD_TOKENS}}.items())
    )
    token_of = (
        f"CASE encode(sha256(convert_to(me_method, 'UTF8')), 'hex') {branches} END" if branches else "NULL"
    )
    bind.exec_driver_sql(
        "ALTER TABLE network_solve ALTER COLUMN me_method TYPE network_solve_method "
        f"USING (({token_of})::text::network_solve_method)"
    )
    converted = bind.scalar(sa.text("SELECT count(*) FROM network_solve WHERE me_method IS NOT NULL"))
    if converted != stated:
        raise RuntimeError(f"{revision} stops: {stated} solve(s) stated a method and {converted} hold one after it")
    print(
        f"[{revision}] network solve method: {plan.examined} solve(s) read, {len(plan.mapping)} distinct value(s), "
        f"{len(plan.respelled)} solve(s) respelled, "
        f"{len(approved)} approved solve(s) respelled under a declared repair"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE network_solve ALTER COLUMN me_method TYPE text USING (me_method::text)")
    postgresql.ENUM(name="network_solve_method").drop(op.get_bind())
