"""An operator whose database stops the network solve revision can remove the solve and finish the upgrade.

The database is at ``c4a8e1f7d2b6`` and holds a never-approved computed solve with a free-text method and no software
release, which ``e8c4a2f6d1b7`` stops on. The sequence uses only commands the new image carries: ``alembic upgrade
f4b9d2e6a1c8`` (which commits), ``scripts/ops/delete_scientific_record.py``, the preflight, ``alembic upgrade head``.
Every step runs as a subprocess against a scratch database, the way the operator runs it.
"""

from __future__ import annotations

import subprocess
import sys

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.models.app_user import AppUser
from app.db.models.common import (
    AppUserRole,
    KineticsModelKind,
    NetworkKineticsModelKind,
    SubmissionRecordType,
)
from app.db.models.network_pdep import NetworkChannel, NetworkSolve
from app.db.models.reaction_family_derivation import ReactionEntryDerivedFamily, ReactionEntryFamilyDerivation
from app.schemas.workflows.network_pdep_upload import NetworkPDepUploadRequest
from app.services.record_review import ensure_record_review
from app.workflows.network_pdep import persist_network_pdep_upload
from tests.api.test_api_admin_record_deletion import _reaction_entry, _with_overlays
from tests.db._migration_chain import current_head
from tests.db._resonance_seed import REPO_BACKEND, _alembic, scratch_database
from tests.services.scientific_read._factories import (
    attach_network_kinetics_chebyshev,
    make_kinetics,
    make_network_kinetics,
)
from tests.services.scientific_read._factories import bare as bare_factory
from tests.workflows.test_network_pdep_upload import _full_payload

make_kinetics = bare_factory(make_kinetics)

SOLVE_METHOD_REVISION = "e8c4a2f6d1b7"
BEFORE_BOTH = "c4a8e1f7d2b6"
DELETION_REVISION = "f4b9d2e6a1c8"
DELETE_SCRIPT = REPO_BACKEND / "scripts" / "ops" / "delete_scientific_record.py"
PREFLIGHT = REPO_BACKEND / "scripts" / "ops" / "network_solve_requirements_preflight.py"
ADMIN = "ops-admin"


@pytest.fixture
def scratch_db():
    with scratch_database() as value:
        yield value


def _source_task_table(engine, *, present: bool) -> None:
    """Stands in for the table ``9a4e6c2b8d13`` adds, which the deletion lists among a record's rows."""
    with engine.begin() as conn:
        if present:
            conn.execute(
                text(
                    "CREATE TABLE record_source_task (record_type submission_record_type, record_id bigint,"
                    " source_type submission_record_type, source_id bigint, via_type submission_record_type, via_id bigint)"
                )
            )
        else:
            conn.execute(text("DROP TABLE record_source_task"))


def _barrierless_tables(engine, *, present: bool) -> None:
    """Stands in for the tables ``153b3e08e506`` adds, which the deletion lists among a rate's rows and citations."""
    with engine.begin() as conn:
        if present:
            conn.execute(
                text("CREATE TABLE kinetics_barrierless_treatment (kinetics_id bigint, high_pressure_kinetics_id bigint)")
            )
            conn.execute(text("CREATE TABLE kinetics_artifact (kinetics_id bigint)"))
        else:
            conn.execute(text("DROP TABLE kinetics_barrierless_treatment, kinetics_artifact"))


def _fit_error_table(engine, *, present: bool) -> None:
    """Stands in for the table ``f7b3d1a8c2e5`` adds, which the deletion lists among a solve's rows."""
    with engine.begin() as conn:
        if present:
            conn.execute(text("CREATE TABLE network_kinetics_fit_error (fit_kinetics_id bigint)"))
        else:
            conn.execute(text("DROP TABLE network_kinetics_fit_error"))


def _run(script, env, *args):
    return subprocess.run([sys.executable, str(script), *args], cwd=REPO_BACKEND, env=env, capture_output=True, text=True)


def _delete(env, record_type: str, public_ref: str, *args: str, reason: str = "deposited without its software"):
    return _run(
        DELETE_SCRIPT,
        env,
        "--actor",
        ADMIN,
        "--reason",
        reason,
        "--record-type",
        record_type,
        "--public-ref",
        public_ref,
        *args,
    )


def _version(engine) -> str:
    with engine.connect() as conn:
        return conn.scalar(text("SELECT version_num FROM alembic_version"))


def _scalar(engine, sql: str, **params):
    with engine.connect() as conn:
        return conn.scalar(text(sql), params)


def _stopped_world(engine, *, cited: bool = False) -> dict:
    """A network and a never-approved computed solve as the revision before ``e8c4a2f6d1b7`` stored it."""
    # Stands in for the release before the evidence-gaps revision, which wrote this world: the application now reads
    # ``record_review.evidence_gaps``, ``gaps_changed_at``, ``record_review_event.submission_audit_event_id`` and
    # ``network_solve_energy_transfer.scientific_origin`` / ``literature_id``, columns only later revisions add, so
    # they are added here and dropped again below. ``calculation.output_log_absence`` and its type are the same case.
    with engine.begin() as conn:
        conn.execute(text("CREATE TYPE output_log_absence AS ENUM ('not_produced')"))
        conn.execute(text("ALTER TABLE calculation ADD COLUMN output_log_absence output_log_absence"))
        conn.execute(text("ALTER TABLE record_review ADD COLUMN evidence_gaps text[]"))
        conn.execute(text("ALTER TABLE record_review ADD COLUMN gaps_changed_at timestamp"))
        conn.execute(text("ALTER TABLE record_review_event ADD COLUMN submission_audit_event_id bigint"))
        conn.execute(text("ALTER TABLE network_solve_energy_transfer ADD COLUMN scientific_origin scientific_origin_kind"))
        conn.execute(text("ALTER TABLE network_solve_energy_transfer ADD COLUMN literature_id bigint"))
    # The deposit stores the families derived for each reaction entry, in the tables the family-derivation revision adds.
    for table in (ReactionEntryFamilyDerivation.__table__, ReactionEntryDerivedFamily.__table__):
        table.create(engine)
    with Session(engine) as session, session.begin():
        session.add(AppUser(username=ADMIN, role=AppUserRole.admin))
        actor = AppUser(username="ops-depositor", role=AppUserRole.user)
        session.add(actor)
        session.flush()
        network = persist_network_pdep_upload(session, NetworkPDepUploadRequest(**_full_payload()), created_by=actor.id)
        solve_id, solve_ref = session.execute(
            text("SELECT id, public_ref FROM network_solve WHERE network_id = :n"), {"n": network.id}
        ).one()
        network_ref = network.public_ref
        ensure_record_review(session, record_type=SubmissionRecordType.network_solve, record_id=solve_id)
        _with_overlays(session, SubmissionRecordType.network_solve, solve_id)
        kinetics_ref = None
        if cited:
            channel = session.scalars(select(NetworkChannel).where(NetworkChannel.network_id == network.id)).first()
            stored = make_network_kinetics(
                session,
                channel=channel,
                solve=session.get(NetworkSolve, solve_id),
                model_kind=NetworkKineticsModelKind.chebyshev,
            )
            attach_network_kinetics_chebyshev(session, kinetics=stored)
            kinetics = make_kinetics(
                session,
                reaction_entry=_reaction_entry(session),
                model_kind=KineticsModelKind.chebyshev,
                network_kinetics_id=stored.id,
                a=None,
                a_units=None,
                n=None,
                ea_kj_mol=None,
            )
            kinetics_ref = kinetics.public_ref
    # The stored state the revision stops on: the method as free text, and no software release.
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE calculation DROP COLUMN output_log_absence"))
        conn.execute(text("DROP TYPE output_log_absence"))
        conn.execute(text("ALTER TABLE record_review DROP COLUMN evidence_gaps"))
        conn.execute(text("ALTER TABLE record_review DROP COLUMN gaps_changed_at"))
        conn.execute(text("ALTER TABLE record_review_event DROP COLUMN submission_audit_event_id"))
        conn.execute(text("ALTER TABLE network_solve_energy_transfer DROP COLUMN scientific_origin"))
        conn.execute(text("ALTER TABLE network_solve_energy_transfer DROP COLUMN literature_id"))
        conn.execute(text("DROP TABLE reaction_entry_derived_family, reaction_entry_family_derivation"))
        for enum in ("reaction_family_derivation_state", "derived_family_route", "derived_family_direction"):
            conn.execute(text(f"DROP TYPE {enum}"))
        conn.execute(text("SET LOCAL session_replication_role = replica"))
        conn.execute(
            text("UPDATE network_solve SET me_method = 'modified strong collision', software_release_id = NULL")
        )
    return {"solve": solve_ref, "network": network_ref, "kinetics": kinetics_ref}


def _owned_rows(engine) -> dict[str, int]:
    """Row counts a solve deletion removes: the solve, what it owns, and its review, link and warning rows."""
    counts = {
        table: _scalar(engine, f"SELECT count(*) FROM {table}")
        for table in ("network_solve", "network_solve_energy_transfer", "network_solve_source_calculation")
    }
    for table in ("record_review", "submission_record_link", "deposit_warning"):
        counts[table] = _scalar(engine, f"SELECT count(*) FROM {table} WHERE record_type = 'network_solve'")
    return counts


def test_the_world_has_what_a_real_stopped_solve_has(scratch_db) -> None:
    engine, env = scratch_db
    _alembic("upgrade", BEFORE_BOTH, env)
    _stopped_world(engine)

    owned = _owned_rows(engine)

    assert owned["network_solve"] == 1
    assert owned["network_solve_energy_transfer"] >= 1
    assert owned["network_solve_source_calculation"] >= 1
    assert owned["record_review"] >= 1 and owned["submission_record_link"] >= 1 and owned["deposit_warning"] >= 1
    assert _scalar(engine, "SELECT me_method FROM network_solve") == "modified strong collision"


def test_the_operator_removes_the_solve_the_revision_stops_on_and_finishes_the_upgrade(scratch_db) -> None:
    engine, env = scratch_db
    _alembic("upgrade", BEFORE_BOTH, env)
    world = _stopped_world(engine)

    stopped = _alembic("upgrade", "head", env, check=False)
    assert stopped.returncode != 0
    assert world["solve"] in stopped.stdout + stopped.stderr
    assert _version(engine) == BEFORE_BOTH
    assert _scalar(engine, "SELECT is_nullable FROM information_schema.columns "
                           "WHERE table_name = 'record_deletion' AND column_name = 'first_approved_at'") == "NO"

    _alembic("upgrade", DELETION_REVISION, env)
    _fit_error_table(engine, present=True)
    _barrierless_tables(engine, present=True)
    _source_task_table(engine, present=True)
    assert _version(engine) == DELETION_REVISION
    assert _run(PREFLIGHT, env).returncode == 2

    planned = _delete(env, "network_solve", world["solve"])
    assert planned.returncode == 0, planned.stdout + planned.stderr
    assert "dry run" in planned.stdout.lower() and world["solve"] in planned.stdout
    assert _scalar(engine, "SELECT count(*) FROM network_solve") == 1
    assert _scalar(engine, "SELECT count(*) FROM record_deletion") == 0

    applied = _delete(env, "network_solve", world["solve"], "--apply")
    assert applied.returncode == 0, applied.stdout + applied.stderr
    assert _scalar(engine, "SELECT count(*) FROM network_solve") == 0
    assert _owned_rows(engine) == {
        "network_solve": 0,
        "network_solve_energy_transfer": 0,
        "network_solve_source_calculation": 0,
        "record_review": 0,
        "submission_record_link": 0,
        "deposit_warning": 0,
    }
    assert _scalar(engine, "SELECT count(*) FROM network WHERE public_ref = :r", r=world["network"]) == 1
    assert _scalar(
        engine,
        "SELECT first_approved_at IS NULL FROM record_deletion WHERE record_public_ref = :r",
        r=world["solve"],
    )
    assert _run(PREFLIGHT, env).returncode == 0

    _fit_error_table(engine, present=False)

    _barrierless_tables(engine, present=False)
    _source_task_table(engine, present=False)
    _alembic("upgrade", "head", env)
    assert _version(engine) == current_head()
    assert _scalar(engine, "SELECT udt_name FROM information_schema.columns "
                           "WHERE table_name = 'network_solve' AND column_name = 'me_method'") == "network_solve_method"
    assert _scalar(engine, "SELECT count(*) FROM record_deletion WHERE first_approved_at IS NULL") == 1


def test_a_cited_solve_is_refused_with_its_citing_record_until_that_is_removed(scratch_db) -> None:
    engine, env = scratch_db
    _alembic("upgrade", BEFORE_BOTH, env)
    world = _stopped_world(engine, cited=True)
    _alembic("upgrade", DELETION_REVISION, env)
    _fit_error_table(engine, present=True)
    _barrierless_tables(engine, present=True)
    _source_task_table(engine, present=True)

    refused = _delete(env, "network_solve", world["solve"], "--apply")

    assert refused.returncode == 1
    output = refused.stdout + refused.stderr
    assert "record_deletion_cited" in output
    assert world["kinetics"] in output and "kinetics.network_kinetics_id" in output
    assert _scalar(engine, "SELECT count(*) FROM network_solve") == 1
    assert _scalar(engine, "SELECT count(*) FROM record_deletion") == 0
    stopped = _alembic("upgrade", "head", env, check=False)
    assert stopped.returncode != 0 and _version(engine) == DELETION_REVISION

    assert _delete(env, "kinetics", world["kinetics"], "--apply", reason="cites a solve being removed").returncode == 0
    assert _delete(env, "network_solve", world["solve"], "--apply").returncode == 0
    _fit_error_table(engine, present=False)
    _barrierless_tables(engine, present=False)
    _source_task_table(engine, present=False)
    _alembic("upgrade", "head", env)

    assert _version(engine) == current_head()


def _admins(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO app_user (username, role) VALUES (:u, CAST('admin' AS app_user_role))"), {"u": ADMIN})
        conn.execute(text("INSERT INTO app_user (username, role) VALUES ('ops-user', CAST('user' AS app_user_role))"))


def test_the_script_refuses_to_apply_to_a_database_that_is_not_a_test_one_without_the_deployed_flag(scratch_db) -> None:
    engine, env = scratch_db
    _alembic("upgrade", DELETION_REVISION, env)
    _admins(engine)

    refused = _delete({**env, "DB_NAME": "tckdb_production_like"}, "network_solve", "anything", "--apply")

    assert refused.returncode == 2
    assert "--i-know-this-is-deployed" in refused.stderr


def test_the_script_names_an_unknown_actor_a_non_admin_and_a_missing_record(scratch_db) -> None:
    engine, env = scratch_db
    _alembic("upgrade", DELETION_REVISION, env)
    _admins(engine)
    common = ["--reason", "r", "--record-type", "network_solve", "--public-ref", "x"]

    missing = _delete(env, "network_solve", "NS-does-not-exist", "--apply")
    unknown = _run(DELETE_SCRIPT, env, "--actor", "nobody", *common)
    plain_user = _run(DELETE_SCRIPT, env, "--actor", "ops-user", *common)

    assert missing.returncode == 1 and "handle_not_found" in missing.stderr
    assert unknown.returncode == 2 and "not an active admin" in unknown.stderr
    assert plain_user.returncode == 2 and "not an active admin" in plain_user.stderr
    assert _scalar(engine, "SELECT count(*) FROM record_deletion") == 0
