"""A record that was never approved can be deleted through the audited path.

``record_deletion.first_approved_at`` becomes nullable: NULL says the record was never approved. The insert check
``tckdb_validate_record_deletion`` requires the column to equal the record's ``record_review.first_approved_at``, value
for value: NULL when the record has no review row or its review has no approval date, the same date otherwise. An audit
row therefore cannot claim an approval that did not happen, hide one that did, or state another date.

``tckdb_record_deletion_requires_gone`` is a deferred constraint trigger on ``record_deletion``. At commit, every audit
row's record must not exist, so an audit row and a permit cannot be used to remove only the review and overlay
rows and leave the record in place. The archive restore inserts audit rows of records that are gone and passes it.

The accepted-science guards need no change. They refuse only rows of an approved record, so the rows of a record that
was never approved are not guarded. What they stand down for under ``tckdb_record_deletion_permits`` is the
append-only review and overlay rows, which refuse every delete; the permit needs the audit row, and the audit row is
what this revision allows to be written.

No backfill, no data rewritten, and the cost is one lookup per audit insert and per commit that inserts one.

``downgrade()`` refuses, changing nothing, while an audit row has a NULL ``first_approved_at``. Once a never-approved
deletion is recorded the downgrade cannot run: the audit table is append-only, so that row can be neither removed nor
given a date, and the column cannot be NOT NULL while it exists. Restore the pre-deploy dump instead.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "f4b9d2e6a1c8"
down_revision: Union[str, Sequence[str], None] = "c4a8e1f7d2b6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_HEAD = r"""
CREATE OR REPLACE FUNCTION public.tckdb_validate_record_deletion() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'public'
    AS $_$
        DECLARE found_ref text; approved_at timestamp;
        BEGIN
            IF NOT public.tckdb_is_accepted_science_type(NEW.record_type) THEN
                RAISE EXCEPTION USING ERRCODE = '22023',
                    MESSAGE = 'record_deletion names a record type outside accepted science';
            END IF;
            IF coalesce(current_setting('tckdb.record_deletion_restoring', true), '') = 'on' THEN
                -- An archive restore re-creates the audit of records that are already gone. The transaction id it
                -- came from belongs to another cluster, so it is dropped: a NULL never permits a delete.
                NEW.xact_id := NULL;
                RETURN NEW;
            END IF;
            BEGIN
                EXECUTE format('SELECT public_ref FROM public.%I WHERE id = $1 FOR UPDATE', NEW.record_type::text)
                    INTO found_ref USING NEW.record_id;
            EXCEPTION WHEN undefined_column THEN
                found_ref := NULL;
            END;
            IF found_ref IS NULL OR found_ref <> NEW.record_public_ref THEN
                RAISE EXCEPTION USING ERRCODE = '23514',
                    MESSAGE = 'record_deletion names no record under that public reference';
            END IF;
            SELECT r.first_approved_at INTO approved_at FROM public.record_review r
                WHERE r.record_type = NEW.record_type AND r.record_id = NEW.record_id;
            IF NEW.first_approved_at IS DISTINCT FROM approved_at THEN
                RAISE EXCEPTION USING ERRCODE = '23514',
                    MESSAGE = 'record_deletion.first_approved_at must equal the first approval date of the record review';
            END IF;
            NEW.xact_id := ((pg_current_xact_id())::text)::bigint;
            RETURN NEW;
        END;
    $_$;
"""

# The body ``downgrade()`` restores, as ``c8e2a4f6b1d3`` created it.
_PREVIOUS = r"""
CREATE OR REPLACE FUNCTION public.tckdb_validate_record_deletion() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'public'
    AS $_$
        DECLARE found_ref text;
        BEGIN
            IF NOT public.tckdb_is_accepted_science_type(NEW.record_type) THEN
                RAISE EXCEPTION USING ERRCODE = '22023',
                    MESSAGE = 'record_deletion names a record type outside accepted science';
            END IF;
            IF coalesce(current_setting('tckdb.record_deletion_restoring', true), '') = 'on' THEN
                -- An archive restore re-creates the audit of records that are already gone. The transaction id it
                -- came from belongs to another cluster, so it is dropped: a NULL never permits a delete.
                NEW.xact_id := NULL;
                RETURN NEW;
            END IF;
            BEGIN
                EXECUTE format('SELECT public_ref FROM public.%I WHERE id = $1 FOR UPDATE', NEW.record_type::text)
                    INTO found_ref USING NEW.record_id;
            EXCEPTION WHEN undefined_column THEN
                found_ref := NULL;
            END;
            IF found_ref IS NULL OR found_ref <> NEW.record_public_ref THEN
                RAISE EXCEPTION USING ERRCODE = '23514',
                    MESSAGE = 'record_deletion names no record under that public reference';
            END IF;
            IF NOT public.tckdb_record_is_accepted(NEW.record_type, NEW.record_id) THEN
                RAISE EXCEPTION USING ERRCODE = '23514',
                    MESSAGE = 'record_deletion is only for approved records';
            END IF;
            NEW.xact_id := ((pg_current_xact_id())::text)::bigint;
            RETURN NEW;
        END;
    $_$;
"""


_REQUIRES_GONE = r"""
CREATE FUNCTION public.tckdb_record_deletion_requires_gone() RETURNS trigger
    LANGUAGE plpgsql
    SET search_path TO 'pg_catalog', 'public'
    AS $_$
        DECLARE still_there boolean;
        BEGIN
            BEGIN
                EXECUTE format('SELECT EXISTS (SELECT 1 FROM public.%I WHERE id = $1)', NEW.record_type::text)
                    INTO still_there USING NEW.record_id;
            EXCEPTION WHEN undefined_table OR undefined_column THEN
                still_there := false;
            END;
            IF still_there THEN
                RAISE EXCEPTION USING ERRCODE = '23514',
                    MESSAGE = 'record_deletion names a record that still exists';
            END IF;
            RETURN NULL;
        END;
    $_$;
"""

_REQUIRES_GONE_TRIGGER = """
CREATE CONSTRAINT TRIGGER tckdb_record_deletion_requires_gone AFTER INSERT ON public.record_deletion
    DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.tckdb_record_deletion_requires_gone()
"""


def _execute(sql: str) -> None:
    op.get_bind().execution_options(no_parameters=True).exec_driver_sql(sql)


def upgrade() -> None:
    op.alter_column("record_deletion", "first_approved_at", existing_type=sa.DateTime(timezone=False), nullable=True)
    _execute(_HEAD)
    _execute(_REQUIRES_GONE)
    _execute(_REQUIRES_GONE_TRIGGER)


def downgrade() -> None:
    never_approved = op.get_bind().execute(
        sa.text("SELECT count(*) FROM record_deletion WHERE first_approved_at IS NULL")
    ).scalar_one()
    if never_approved:
        raise RuntimeError(
            f"cannot downgrade: {never_approved} record_deletion row(s) record a record that was never approved. "
            "The audit table is append-only, so a recorded never-approved deletion can be neither removed nor given "
            "an approval date, and first_approved_at cannot be NOT NULL while it exists. Restore the pre-deploy dump "
            "instead."
        )
    _execute("DROP TRIGGER tckdb_record_deletion_requires_gone ON public.record_deletion")
    _execute("DROP FUNCTION public.tckdb_record_deletion_requires_gone()")
    _execute(_PREVIOUS)
    op.alter_column("record_deletion", "first_approved_at", existing_type=sa.DateTime(timezone=False), nullable=False)
