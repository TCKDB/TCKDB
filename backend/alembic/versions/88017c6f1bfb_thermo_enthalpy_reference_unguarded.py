"""Accept a thermo row with an enthalpy and no enthalpy reference.

Drops ``trg_guard_thermo_enthalpy_reference`` and its function. The trigger refused ``h298_kj_mol`` with no
``enthalpy_reference_kind``; that row is now stored, named by the evidence gap
``thermo_enthalpy_reference_not_stated`` and warned about on deposit. A declaration without enthalpy content, a
quantity not storable here and an unrecognised kind are refused by the upload rule and the enum type, not by this
trigger. No data changes.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "88017c6f1bfb"
down_revision: Union[str, Sequence[str], None] = "d7a1c5e9b3f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_FUNCTION = """
CREATE FUNCTION public.tckdb_guard_thermo_enthalpy_reference() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'public'
    AS $$
        BEGIN
            IF TG_OP = 'UPDATE'
               AND NEW.h298_kj_mol IS NOT DISTINCT FROM OLD.h298_kj_mol
               AND NEW.enthalpy_reference_kind IS NOT DISTINCT FROM OLD.enthalpy_reference_kind
            THEN
                RETURN NEW;
            END IF;
            IF NEW.h298_kj_mol IS NOT NULL AND NEW.enthalpy_reference_kind IS NULL THEN
                RAISE EXCEPTION USING ERRCODE = '23514',
                    MESSAGE = 'thermo.h298_kj_mol requires enthalpy_reference_kind to be declared';
            END IF;
            RETURN NEW;
        END;
        $$
"""

_TRIGGER = """
CREATE TRIGGER trg_guard_thermo_enthalpy_reference BEFORE INSERT OR UPDATE ON public.thermo
    FOR EACH ROW EXECUTE FUNCTION public.tckdb_guard_thermo_enthalpy_reference()
"""


def upgrade() -> None:
    op.execute("DROP TRIGGER trg_guard_thermo_enthalpy_reference ON public.thermo")
    op.execute("DROP FUNCTION public.tckdb_guard_thermo_enthalpy_reference()")


def downgrade() -> None:
    op.execute(_FUNCTION)
    op.execute(_TRIGGER)
