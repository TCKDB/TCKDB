"""One level of theory for the spellings of an MRCI method.

``MRCISD`` is ``MRCI``; the Davidson correction is written ``+Q``, ``(Q)``, ``+Q(Davidson)`` or ``+Davidson`` after
``MRCI`` or ``MRCISD``, and the same four after ``MRCI-F12``; whitespace is not significant. The spellings of one method
hash to one level of theory from this revision on (``tckdb_schemas.method_names``). This revision merges the levels
already stored under more than one of them (``app.services.mrci_level_merge``):

* in each group the level that holds the group's hash is kept, or the oldest when none does, and it takes the hash;
* the others stay as merged rows with their public refs, recorded in ``level_of_theory_merge``, and their
  references (calculations, the energy level of thermo, statmech and kinetics records, energy correction schemes,
  frequency scale factors, composite scheme inputs) move to the kept level. Accepted calculations, thermo, statmech and
  kinetics records move under a declared repair in ``accepted_science_repair``;
* a level that is alone and holds another hash takes the group's hash;
* a declared composite scheme that cites a level changed this way is reunited with the scheme its re-derived hash
  names (a new scheme and declared level, the stale declared level merged into it, the old scheme row kept).

The reproducibility assessment of a record whose level is merged or rehashed reads ``stale`` (``inputs_changed``) on a
public read until it is evaluated again.

``upgrade`` stops before any change, listing public refs, when a group cannot be merged: a merged level cited by a
composite scheme's geometry or binding, a scheme or scale factor the move would repeat, the group's hash held by another
level, or a composite scheme that cannot be reunited. ``scripts/ops/mrci_level_merge_preflight.py`` prints the same plan
without writing.

``downgrade`` raises once a level stored under any spelling other than the four method keys exists: merges and rehashes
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

#: Copy of the spellings (lower-case, no whitespace) and of the method keys of ``app.services.mrci_level_merge``.
_SPELLINGS = (
    "mrci",
    "mrcisd",
    "mrci+q",
    "mrci+davidson",
    "mrci(q)",
    "mrci+q(davidson)",
    "mrcisd+q",
    "mrcisd+davidson",
    "mrcisd(q)",
    "mrcisd+q(davidson)",
    "mrci-f12",
    "mrci-f12+q",
    "mrci-f12+davidson",
    "mrci-f12(q)",
    "mrci-f12+q(davidson)",
)
_OWN_KEYS = ("mrci", "mrci+davidson", "mrci-f12", "mrci-f12+davidson")


def upgrade() -> None:
    from app.services.mrci_level_merge import merge_mrci_levels

    report = merge_mrci_levels(op.get_bind(), revision=revision, apply=True)
    if report.problems:
        raise RuntimeError(
            f"{revision} stops: {len(report.problems)} problem(s) merging levels of theory. Nothing was "
            "changed. Correct or merge them by hand before upgrading (scripts/ops/mrci_level_merge_preflight.py "
            "prints this list):\n  " + "\n  ".join(report.problems)
        )
    print(f"[{revision}] MRCI levels: {report.summary()}")


def downgrade() -> None:
    bind = op.get_bind()
    respelled = bind.scalar(
        sa.text(
            "SELECT EXISTS (SELECT 1 FROM level_of_theory "
            "WHERE regexp_replace(lower(method), '\\s+', '', 'g') = ANY(:spellings) "
            "AND lower(btrim(method)) <> ALL(:own_keys))"
        ),
        {"spellings": list(_SPELLINGS), "own_keys": list(_OWN_KEYS)},
    )
    if respelled:
        raise RuntimeError(
            f"{revision} cannot be downgraded: levels of theory spelled MRCISD, MRCI+Q, MRCI(Q), MRCI+Q(Davidson), "
            "MRCI-F12+Q or with spaces in the name exist, and merging them and rehashing the kept level is not "
            "recorded in a form that can be undone. Restore the pg_dump taken before this upgrade instead."
        )
