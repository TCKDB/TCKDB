"""One level of theory for the spellings of Davidson-corrected MRCI.

``MRCI+Q``, ``MRCI+Davidson``, ``MRCI(Q)`` and ``MRCI+Q(Davidson)`` hash to one level of theory from this revision on
(``tckdb_schemas.method_names``). This revision merges the levels already stored under more than one of them
(``app.services.mrci_level_merge``):

* in each group the level that holds the group's hash is kept, or the oldest when none does, and it takes the hash;
* the others stay as merged rows with their public refs, recorded in ``level_of_theory_merge``, and their
  references (calculations, the energy level of thermo, statmech and kinetics records, energy correction schemes,
  frequency scale factors) move to the kept level. Accepted calculations, thermo, statmech and kinetics records move
  under a declared repair in ``accepted_science_repair``;
* a level that is alone and holds another hash takes the group's hash.

``upgrade`` stops before any change, listing public refs, when a group cannot be merged: a merged level cited by a
composite scheme or its binding, a scheme or scale factor the move would repeat, or the group's hash held by a level
that is not one of these spellings. ``scripts/ops/mrci_level_merge_preflight.py`` prints the same plan without writing.

``downgrade`` raises once a level with one of the spellings other than ``MRCI+Davidson`` exists: merges and rehashes
are not recorded in a form that can be undone. Restore the pre-upgrade ``pg_dump`` instead.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "b8d4f2a6c1e3"
down_revision: Union[str, Sequence[str], None] = "f1a7c3e9b5d4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: Copy of the spellings of ``app.services.mrci_level_merge``, minus the one the hash is taken over.
_OTHER_SPELLINGS = ("mrci+q", "mrci(q)", "mrci+q(davidson)")


def upgrade() -> None:
    from app.services.mrci_level_merge import merge_mrci_levels

    report = merge_mrci_levels(op.get_bind(), revision=revision, apply=True)
    if report.problems:
        raise RuntimeError(
            f"{revision} stops: {len(report.problems)} group(s) of levels of theory cannot be merged. Nothing was "
            "changed. Correct or merge them by hand before upgrading (scripts/ops/mrci_level_merge_preflight.py "
            "prints this list):\n  " + "\n  ".join(report.problems)
        )
    print(f"[{revision}] MRCI levels: {report.summary()}")


def downgrade() -> None:
    bind = op.get_bind()
    merged_or_respelled = bind.scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM level_of_theory WHERE lower(btrim(method)) = ANY(:spellings))"
        ),
        {"spellings": list(_OTHER_SPELLINGS)},
    )
    if merged_or_respelled:
        raise RuntimeError(
            f"{revision} cannot be downgraded: levels of theory spelled MRCI+Q, MRCI(Q) or MRCI+Q(Davidson) exist, and "
            "merging them and rehashing the kept level is not recorded in a form that can be undone. Restore the "
            "pg_dump taken before this upgrade instead."
        )
