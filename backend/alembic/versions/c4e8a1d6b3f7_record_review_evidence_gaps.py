"""Store a product record's named evidence gaps on its review row.

Adds ``record_review.evidence_gaps``, a ``text[]`` that is NULL for a record that is not a product record and a list
of gap codes (possibly empty) for one that is. Every product row is stamped from its own columns: a thermo row names
``thermo_target_not_stated`` when it states no thermodynamic target and ``thermo_enthalpy_reference_not_stated`` when it
carries enthalpy values and no enthalpy reference. No status is changed and no event is written.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "c4e8a1d6b3f7"
down_revision: Union[str, Sequence[str], None] = "b8d4f2a6c1e3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_PRODUCT_CHECK = "ck_record_review_product_has_evidence_gaps"
_KNOWN_CHECK = "ck_record_review_evidence_gaps_known"

_PRODUCT_HAS_GAPS = (
    "(record_type IN ('statmech', 'thermo', 'kinetics', 'transport', 'network_solve')) = (evidence_gaps IS NOT NULL)"
)
_GAPS_KNOWN = "evidence_gaps <@ ARRAY['thermo_target_not_stated', 'thermo_enthalpy_reference_not_stated']::text[]"

_STAMP_PRODUCTS = """
UPDATE record_review
SET evidence_gaps = '{}'::text[]
WHERE record_type IN ('statmech', 'thermo', 'kinetics', 'transport', 'network_solve')
"""

_STAMP_THERMO = """
UPDATE record_review r
SET evidence_gaps = ARRAY(
    SELECT v.code
    FROM (VALUES
        (1, 'thermo_target_not_stated', t.thermodynamic_target_kind IS NULL),
        (2, 'thermo_enthalpy_reference_not_stated', t.enthalpy_reference_kind IS NULL AND (
            t.h298_kj_mol IS NOT NULL
            OR EXISTS (SELECT 1 FROM thermo_nasa g WHERE g.thermo_id = t.id)
            OR EXISTS (SELECT 1 FROM thermo_nasa9_interval g WHERE g.thermo_id = t.id)
            OR EXISTS (SELECT 1 FROM thermo_wilhoit g WHERE g.thermo_id = t.id AND g.h0_kj_mol IS NOT NULL)
            OR EXISTS (SELECT 1 FROM thermo_point g WHERE g.thermo_id = t.id
                       AND (g.h_kj_mol IS NOT NULL OR g.g_kj_mol IS NOT NULL))
        ))
    ) AS v(position, code, present)
    WHERE v.present
    ORDER BY v.position
)
FROM thermo t
WHERE r.record_type = 'thermo' AND r.record_id = t.id
"""


def upgrade() -> None:
    op.add_column("record_review", sa.Column("evidence_gaps", postgresql.ARRAY(sa.Text()), nullable=True))
    op.execute(_STAMP_PRODUCTS)
    op.execute(_STAMP_THERMO)
    op.create_check_constraint(op.f(_PRODUCT_CHECK), "record_review", _PRODUCT_HAS_GAPS)
    op.create_check_constraint(op.f(_KNOWN_CHECK), "record_review", _GAPS_KNOWN)


def downgrade() -> None:
    op.drop_constraint(op.f(_KNOWN_CHECK), "record_review", type_="check")
    op.drop_constraint(op.f(_PRODUCT_CHECK), "record_review", type_="check")
    op.drop_column("record_review", "evidence_gaps")
