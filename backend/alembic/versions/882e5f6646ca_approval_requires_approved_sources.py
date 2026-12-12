"""A deferred database check that an approved product record rests on approved sources.

Adds ``tckdb_record_review_requires_approved_sources`` and two deferred constraint triggers on ``record_review``, one
after an insert and one after an update of ``status``. When a thermo, statmech, kinetics, transport or network solve
review row moves into approved, the commit is refused (SQLSTATE 23514) unless every required source of the record is
approved by then. A source approved in the same transaction counts, in either order. Identity edges, such as the
transport a solve cites, never gate.

It is the rule of the service gate for a writer that bypasses the service. The function text is generated from the
required edges of ``review_sources.SOURCE_EDGES`` and is pasted here, so this revision imports nothing from the app.

Rows that are already approved are not checked, and no data is scanned or changed. A write that leaves a row
approved, or changes another column of it, queues nothing. The insert trigger stands down while the transaction-local
setting ``tckdb.record_review_restoring`` is ``on``, which an archive restore sets around its insert of review rows.

``downgrade`` drops both triggers and the function.
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "882e5f6646ca"
down_revision: Union[str, Sequence[str], None] = "b7d3f1a9c5e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_DDL = r"""
CREATE OR REPLACE FUNCTION public.tckdb_record_review_requires_approved_sources() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'public'
    AS $_$
        DECLARE current_status public.record_review_status; open_source boolean; product_ref text;
        BEGIN
            IF NEW.record_type::text NOT IN ('kinetics', 'network_solve', 'statmech', 'thermo', 'transport') THEN
                RETURN NULL;
            END IF;
            SELECT r.status INTO current_status FROM public.record_review r WHERE r.id = NEW.id;
            IF current_status IS DISTINCT FROM 'approved' THEN
                RETURN NULL;
            END IF;
            IF NEW.record_type = 'kinetics' THEN
                SELECT EXISTS (
                    SELECT 1 FROM (SELECT l.calculation_id AS source_id, 'calculation' AS source_type FROM kinetics_source_calculation l WHERE l.kinetics_id = NEW.record_id AND l.calculation_id IS NOT NULL AND l.role::text IN ('freq', 'product_energy', 'reactant_energy', 'ts_energy') UNION ALL SELECT a.statmech_id AS source_id, 'statmech' AS source_type FROM kinetics_interpretation_assignment a WHERE a.kinetics_id = NEW.record_id UNION ALL SELECT a.transition_state_entry_id AS source_id, 'transition_state_entry' AS source_type FROM kinetics_interpretation_assignment a WHERE a.kinetics_id = NEW.record_id AND a.transition_state_entry_id IS NOT NULL UNION ALL SELECT d.target_transition_state_entry_id AS source_id, 'transition_state_entry' AS source_type FROM kinetics k JOIN kinetics_determination d ON d.id = k.determination_id WHERE k.id = NEW.record_id AND d.target_transition_state_entry_id IS NOT NULL UNION ALL SELECT a.transition_state_entry_id AS source_id, 'transition_state_entry' AS source_type FROM kinetics_tunneling_application a WHERE a.kinetics_id = NEW.record_id UNION ALL SELECT c.transition_state_entry_id AS source_id, 'transition_state_entry' AS source_type FROM kinetics_source_calculation l JOIN calculation c ON c.id = l.calculation_id WHERE l.kinetics_id = NEW.record_id AND l.role::text IN ('freq', 'product_energy', 'reactant_energy', 'ts_energy') AND c.transition_state_entry_id IS NOT NULL UNION ALL SELECT nk.solve_id AS source_id, 'network_solve' AS source_type FROM kinetics k JOIN network_kinetics nk ON nk.id = k.network_kinetics_id WHERE k.id = NEW.record_id) e
                    LEFT JOIN public.record_review sr ON sr.record_type = e.source_type::public.submission_record_type
                        AND sr.record_id = e.source_id
                    WHERE sr.status IS DISTINCT FROM 'approved'
                ) INTO open_source;
            ELSIF NEW.record_type = 'network_solve' THEN
                SELECT EXISTS (
                    SELECT 1 FROM (SELECT l.calculation_id AS source_id, 'calculation' AS source_type FROM network_solve_source_calculation l WHERE l.solve_id = NEW.record_id AND l.calculation_id IS NOT NULL AND l.role::text IN ('barrier_energy', 'barrier_freq', 'well_energy', 'well_freq') UNION ALL SELECT l.source_calculation_id AS source_id, 'calculation' AS source_type FROM network_solve_state_energy l WHERE l.solve_id = NEW.record_id AND l.source_calculation_id IS NOT NULL UNION ALL SELECT l.calculation_id AS source_id, 'calculation' AS source_type FROM network_solve_state_energy_source l WHERE l.solve_id = NEW.record_id AND l.calculation_id IS NOT NULL UNION ALL SELECT l.source_calculation_id AS source_id, 'calculation' AS source_type FROM network_solve_channel_barrier l WHERE l.solve_id = NEW.record_id AND l.source_calculation_id IS NOT NULL UNION ALL SELECT b.transition_state_entry_id AS source_id, 'transition_state_entry' AS source_type FROM network_solve_channel_barrier b WHERE b.solve_id = NEW.record_id UNION ALL SELECT t.high_pressure_kinetics_id AS source_id, 'kinetics' AS source_type FROM network_solve_channel_treatment t WHERE t.solve_id = NEW.record_id AND t.high_pressure_kinetics_id IS NOT NULL) e
                    LEFT JOIN public.record_review sr ON sr.record_type = e.source_type::public.submission_record_type
                        AND sr.record_id = e.source_id
                    WHERE sr.status IS DISTINCT FROM 'approved'
                ) INTO open_source;
            ELSIF NEW.record_type = 'statmech' THEN
                SELECT EXISTS (
                    SELECT 1 FROM (SELECT l.calculation_id AS source_id, 'calculation' AS source_type FROM statmech_source_calculation l WHERE l.statmech_id = NEW.record_id AND l.calculation_id IS NOT NULL AND l.role::text IN ('composite', 'freq', 'opt', 'scan', 'sp') UNION ALL SELECT t.source_scan_calculation_id AS source_id, 'calculation' AS source_type FROM statmech_torsion t WHERE t.statmech_id = NEW.record_id AND t.source_scan_calculation_id IS NOT NULL UNION ALL SELECT s.transition_state_entry_id AS source_id, 'transition_state_entry' AS source_type FROM statmech s WHERE s.id = NEW.record_id AND s.transition_state_entry_id IS NOT NULL) e
                    LEFT JOIN public.record_review sr ON sr.record_type = e.source_type::public.submission_record_type
                        AND sr.record_id = e.source_id
                    WHERE sr.status IS DISTINCT FROM 'approved'
                ) INTO open_source;
            ELSIF NEW.record_type = 'thermo' THEN
                SELECT EXISTS (
                    SELECT 1 FROM (SELECT l.calculation_id AS source_id, 'calculation' AS source_type FROM thermo_source_calculation l WHERE l.thermo_id = NEW.record_id AND l.calculation_id IS NOT NULL AND l.role::text IN ('composite', 'freq', 'opt', 'sp') UNION ALL SELECT t.statmech_id AS source_id, 'statmech' AS source_type FROM thermo t WHERE t.id = NEW.record_id AND t.statmech_id IS NOT NULL) e
                    LEFT JOIN public.record_review sr ON sr.record_type = e.source_type::public.submission_record_type
                        AND sr.record_id = e.source_id
                    WHERE sr.status IS DISTINCT FROM 'approved'
                ) INTO open_source;
            ELSIF NEW.record_type = 'transport' THEN
                SELECT EXISTS (
                    SELECT 1 FROM (SELECT l.calculation_id AS source_id, 'calculation' AS source_type FROM transport_source_calculation l WHERE l.transport_id = NEW.record_id AND l.calculation_id IS NOT NULL AND l.role::text IN ('full_transport')) e
                    LEFT JOIN public.record_review sr ON sr.record_type = e.source_type::public.submission_record_type
                        AND sr.record_id = e.source_id
                    WHERE sr.status IS DISTINCT FROM 'approved'
                ) INTO open_source;
            END IF;
            IF open_source THEN
                EXECUTE format('SELECT public_ref FROM public.%I WHERE id = $1', NEW.record_type::text)
                    INTO product_ref USING NEW.record_id;
                RAISE EXCEPTION 'required_sources_not_approved: a required source is not approved'
                    USING ERRCODE = '23514', CONSTRAINT = 'tckdb_record_review_requires_approved_sources',
                        DETAIL = format('record_type=%s;record_ref=%s', NEW.record_type, coalesce(product_ref, ''));
            END IF;
            RETURN NULL;
        END;
    $_$;
CREATE CONSTRAINT TRIGGER tckdb_record_review_requires_approved_sources_on_insert AFTER INSERT ON public.record_review
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    WHEN (NEW.status = 'approved' AND coalesce(current_setting('tckdb.record_review_restoring', true), '') <> 'on')
    EXECUTE FUNCTION public.tckdb_record_review_requires_approved_sources();
CREATE CONSTRAINT TRIGGER tckdb_record_review_requires_approved_sources_on_update AFTER UPDATE OF status ON public.record_review
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
    WHEN (NEW.status = 'approved' AND OLD.status IS DISTINCT FROM 'approved')
    EXECUTE FUNCTION public.tckdb_record_review_requires_approved_sources();
"""


def _execute(sql: str) -> None:
    op.get_bind().execution_options(no_parameters=True).exec_driver_sql(sql)


def upgrade() -> None:
    _execute(_DDL)


def downgrade() -> None:
    _execute("DROP TRIGGER IF EXISTS tckdb_record_review_requires_approved_sources_on_insert ON public.record_review")
    _execute("DROP TRIGGER IF EXISTS tckdb_record_review_requires_approved_sources_on_update ON public.record_review")
    _execute("DROP FUNCTION IF EXISTS public.tckdb_record_review_requires_approved_sources()")
