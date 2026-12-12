"""The database refuses an approval whose required sources are not approved, at commit, on a throwaway database.

The rest of the suite runs inside one rolled-back transaction, and a deferred trigger fires only when the outer
transaction commits. These tests commit real rows, so they run on databases of their own that are dropped afterwards.
Approvals here are direct writes to ``record_review``, as a writer that bypasses the service makes them.
"""

from __future__ import annotations

import io
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.models.app_user import AppUser
from app.db.models.common import (
    AppUserRole,
    NetworkEnergyTransferScope,
    RecordReviewStatus,
    SubmissionRecordType,
)
from app.db.models.network_pdep import NetworkSolveEnergyTransfer, NetworkSolveTransport
from app.db.models.record_review import RecordReview
from app.db.models.species import SpeciesEntry
from app.services.archive import restore_archive, write_archive
from app.services.submission import approve_submission, plan_submission_approval
from tests._approval_plan_world import make_submission
from tests._approval_sample import check_required_records
from tests._approval_sources_world import (
    entry,
    linked_calculations,
    solve_with_path,
)
from tests.services.scientific_read._backing import (
    back_before_approval,
    back_with_outputs,
    log_calculations,
    stamped_basis,
    stamped_gaps,
    store_backing_logs,
)
from tests.services.scientific_read._factories import (
    make_statmech,
    make_thermo_scalar,
    make_transport,
    set_review,
)

REPO_BACKEND = Path(__file__).resolve().parents[2]
T = SubmissionRecordType

#: The name the refusal carries as its constraint.
REFUSAL = "tckdb_record_review_requires_approved_sources"

_APPROVE = text(
    "UPDATE record_review SET status = 'approved', reviewed_by = :user, reviewed_at = now() "
    "WHERE record_type = CAST(:type AS submission_record_type) AND record_id = :id"
)
_SET_STATUS = text(
    "UPDATE record_review SET status = CAST(:status AS record_review_status) "
    "WHERE record_type = CAST(:type AS submission_record_type) AND record_id = :id"
)


@contextmanager
def _scratch_database(label: str):
    from conftest import _database_url, _db_env, scratch_database_name

    db_name = scratch_database_name(label)
    admin = create_engine(_database_url("postgres"), isolation_level="AUTOCOMMIT", pool_pre_ping=True)
    with admin.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{db_name}"'))
    engine = create_engine(_database_url(db_name), pool_pre_ping=True)
    try:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=REPO_BACKEND,
            env=_db_env(db_name),
            check=True,
            capture_output=True,
        )
        yield engine
    finally:
        engine.dispose()
        with admin.connect() as conn:
            conn.execute(
                text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :n"), {"n": db_name}
            )
            conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
        admin.dispose()


@pytest.fixture(scope="module")
def committed_engine():
    with _scratch_database("approval_sources_committed") as engine:
        yield engine


@pytest.fixture()
def restore_target():
    with _scratch_database("approval_sources_restore") as engine:
        yield engine


@dataclass
class ThermoWorld:
    thermo_id: int
    thermo_ref: str
    calculations: dict[str, int]
    user_id: int


def _write(engine: Engine, sql, **params) -> None:
    with engine.connect() as conn, conn.begin():
        conn.execute(sql, params)


def _status(engine: Engine, record_type: SubmissionRecordType, record_id: int) -> str | None:
    with engine.connect() as conn:
        return conn.scalar(
            text("SELECT status::text FROM record_review WHERE record_type = CAST(:t AS submission_record_type) AND record_id = :i"),
            {"t": record_type.value, "i": record_id},
        )


def _reviewer(session: Session) -> int:
    user = AppUser(username=f"approval-sources-curator-{id(session)}-{session.scalar(text('SELECT count(*) FROM app_user'))}", role=AppUserRole.curator)
    session.add(user)
    session.flush()
    return user.id


def _thermo_world(engine: Engine, *, freq: RecordReviewStatus) -> ThermoWorld:
    """A thermo, committed, whose sp calculation is approved and whose freq calculation has the status ``freq``."""
    with Session(engine) as session:
        user_id = _reviewer(session)
        thermo = make_thermo_scalar(session, species_entry=entry(session))
        by_role = {role: calculation_id for calculation_id, role in linked_calculations(session, T.thermo, thermo.id)}
        assert set(by_role) == {"sp", "freq"}
        log_calculations(session, list(by_role.values()))
        set_review(session, record_type=T.calculation, record_id=by_role["sp"], status=RecordReviewStatus.approved, reviewed_by=user_id)
        set_review(session, record_type=T.calculation, record_id=by_role["freq"], status=freq, reviewed_by=user_id)
        world = ThermoWorld(thermo.id, thermo.public_ref, by_role, user_id)
        session.commit()
    store_backing_logs()
    return world


def _grandfathered_thermo(engine: Engine) -> ThermoWorld:
    """An approved thermo whose freq calculation was approved with it and reopened afterwards."""
    world = _thermo_world(engine, freq=RecordReviewStatus.approved)
    _write(engine, _APPROVE, user=world.user_id, type="thermo", id=world.thermo_id)
    _write(engine, _SET_STATUS, status="under_review", type="calculation", id=world.calculations["freq"])
    assert _status(engine, T.thermo, world.thermo_id) == "approved"
    assert _status(engine, T.calculation, world.calculations["freq"]) == "under_review"
    return world


def test_direct_approval_with_under_review_freq_fails_at_commit(committed_engine) -> None:
    world = _thermo_world(committed_engine, freq=RecordReviewStatus.under_review)

    with committed_engine.connect() as conn:
        transaction = conn.begin()
        conn.execute(_APPROVE, {"user": world.user_id, "type": "thermo", "id": world.thermo_id})
        with pytest.raises(IntegrityError) as raised:
            transaction.commit()

    assert getattr(raised.value.orig, "sqlstate", None) == "23514"
    assert raised.value.orig.diag.constraint_name == REFUSAL
    assert world.thermo_ref in (raised.value.orig.diag.message_detail or "")
    assert _status(committed_engine, T.thermo, world.thermo_id) == "not_reviewed"


@pytest.mark.parametrize("freq_first", [True, False], ids=["freq_before_thermo", "freq_after_thermo"])
def test_same_transaction_approval_passes(committed_engine, freq_first) -> None:
    world = _thermo_world(committed_engine, freq=RecordReviewStatus.under_review)
    thermo = {"user": world.user_id, "type": "thermo", "id": world.thermo_id}
    freq = {"user": world.user_id, "type": "calculation", "id": world.calculations["freq"]}

    with committed_engine.connect() as conn, conn.begin():
        for target in (freq, thermo) if freq_first else (thermo, freq):
            conn.execute(_APPROVE, target)

    assert _status(committed_engine, T.thermo, world.thermo_id) == "approved"
    assert _status(committed_engine, T.calculation, world.calculations["freq"]) == "approved"


def test_solve_with_unapproved_cited_transport_approves(committed_engine) -> None:
    with Session(committed_engine) as session:
        user_id = _reviewer(session)
        solve, _channel, _tse = solve_with_path(session)
        session.add(NetworkSolveEnergyTransfer(solve_id=solve.id, scope=NetworkEnergyTransferScope.network_wide))
        back_before_approval(session, T.network_solve, solve.id, RecordReviewStatus.approved)
        species_entry_id = session.scalar(text("SELECT species_entry_id FROM network_state_participant LIMIT 1"))
        transport = make_transport(session, species_entry=session.get(SpeciesEntry, species_entry_id))
        session.add(NetworkSolveTransport(solve_id=solve.id, species_entry_id=species_entry_id, transport_id=transport.id))
        session.flush()
        solve_id, transport_id = solve.id, transport.id
        session.commit()
    store_backing_logs()
    assert _status(committed_engine, T.transport, transport_id) in (None, "not_reviewed")

    _write(committed_engine, _APPROVE, user=user_id, type="network_solve", id=solve_id)

    assert _status(committed_engine, T.network_solve, solve_id) == "approved"
    assert _status(committed_engine, T.transport, transport_id) in (None, "not_reviewed")


def test_source_resolved_stands_is_judged_by_its_review_status_alone(committed_engine) -> None:
    with Session(committed_engine) as session:
        user_id = _reviewer(session)
        owner = entry(session)
        statmech = make_statmech(session, species_entry=owner)
        set_review(session, record_type=T.statmech, record_id=statmech.id, status=RecordReviewStatus.approved, reviewed_by=user_id)
        root = linked_calculations(session, T.statmech, statmech.id)[0][0]
        thermo = make_thermo_scalar(session, species_entry=owner, statmech_id=statmech.id)
        back_before_approval(session, T.thermo, thermo.id, RecordReviewStatus.approved)
        statmech_id, thermo_id = statmech.id, thermo.id
        session.commit()
    store_backing_logs()
    assert _status(committed_engine, T.statmech, statmech_id) == "approved"

    # The statmech is withdrawn by its rejected calculation; its task is resolved as standing.
    _write(committed_engine, _SET_STATUS, status="rejected", type="calculation", id=root)
    _write(
        committed_engine,
        text(
            "INSERT INTO record_source_task (public_ref, record_type, record_id, source_type, source_id, via_type, via_id, "
            "source_status, state, outcome, resolved_at, resolved_by) "
            "VALUES ('rstk_stands_probe', 'statmech', :statmech, 'calculation', :root, 'calculation', :root, "
            "'rejected', 'resolved', 'stands', now(), :user)"
        ),
        statmech=statmech_id,
        root=root,
        user=user_id,
    )

    _write(committed_engine, _APPROVE, user=user_id, type="thermo", id=thermo_id)

    assert _status(committed_engine, T.thermo, thermo_id) == "approved"
    _write(committed_engine, _SET_STATUS, status="under_review", type="statmech", id=statmech_id)
    _write(committed_engine, _SET_STATUS, status="under_review", type="thermo", id=thermo_id)
    with committed_engine.connect() as conn:
        transaction = conn.begin()
        conn.execute(_APPROVE, {"user": user_id, "type": "thermo", "id": thermo_id})
        with pytest.raises(IntegrityError) as raised:
            transaction.commit()
    assert raised.value.orig.diag.constraint_name == REFUSAL


def test_unrelated_update_of_grandfathered_row_passes(committed_engine) -> None:
    world = _grandfathered_thermo(committed_engine)
    where = {"type": "thermo", "id": world.thermo_id}

    _write(
        committed_engine,
        text(
            "UPDATE record_review SET note = 'rechecked' "
            "WHERE record_type = CAST(:type AS submission_record_type) AND record_id = :id"
        ),
        **where,
    )
    _write(committed_engine, _SET_STATUS, status="approved", **where)

    assert _status(committed_engine, T.thermo, world.thermo_id) == "approved"


def test_reapproving_a_grandfathered_row_fails_at_commit(committed_engine) -> None:
    world = _grandfathered_thermo(committed_engine)
    _write(committed_engine, _SET_STATUS, status="under_review", type="thermo", id=world.thermo_id)

    with committed_engine.connect() as conn:
        transaction = conn.begin()
        conn.execute(_SET_STATUS, {"status": "approved", "type": "thermo", "id": world.thermo_id})
        with pytest.raises(IntegrityError) as raised:
            transaction.commit()

    assert raised.value.orig.diag.constraint_name == REFUSAL
    assert _status(committed_engine, T.thermo, world.thermo_id) == "under_review"


def test_approved_then_reopened_in_one_transaction_commits(committed_engine) -> None:
    world = _thermo_world(committed_engine, freq=RecordReviewStatus.under_review)

    with committed_engine.connect() as conn, conn.begin():
        conn.execute(_APPROVE, {"user": world.user_id, "type": "thermo", "id": world.thermo_id})
        conn.execute(_SET_STATUS, {"status": "under_review", "type": "thermo", "id": world.thermo_id})

    assert _status(committed_engine, T.thermo, world.thermo_id) == "under_review"


def test_submission_approval_act_commits(committed_engine) -> None:
    with Session(committed_engine) as session:
        uploader_id = _reviewer(session)
        curator = AppUser(username=f"approval-sources-act-curator-{uploader_id}", role=AppUserRole.curator)
        session.add(curator)
        session.flush()
        thermo = make_thermo_scalar(session, species_entry=entry(session))
        calculations = [calculation_id for calculation_id, _role in linked_calculations(session, T.thermo, thermo.id)]
        records = [(T.thermo, thermo.id), *((T.calculation, calculation_id) for calculation_id in calculations)]
        submission = make_submission(session, uploader_id, records)
        check_required_records(session, submission.id, curator)
        approve_submission(session, submission_id=submission.id, actor=curator)
        thermo_id = thermo.id
        session.commit()

    assert _status(committed_engine, T.thermo, thermo_id) == "approved"
    assert all(_status(committed_engine, T.calculation, c) == "approved" for c in calculations)


def _approved_superseded_statmech(session: Session, curator: AppUser, uploader_id: int):
    """An approved first submission of one statmech and its calculations, and the species entry."""
    species_entry = entry(session)
    statmech = make_statmech(session, species_entry=species_entry)
    back_with_outputs(session, T.statmech, statmech.id)
    calculations = [calculation_id for calculation_id, _role in linked_calculations(session, T.statmech, statmech.id)]
    records = [(T.statmech, statmech.id), *((T.calculation, calculation_id) for calculation_id in calculations)]
    first = make_submission(session, uploader_id, records)
    check_required_records(session, first.id, curator)
    approve_submission(session, submission_id=first.id, actor=curator)
    return species_entry, statmech, first


def test_correction_citing_a_superseded_source_commits_and_keeps_it(committed_engine) -> None:
    with Session(committed_engine) as session:
        uploader_id = _reviewer(session)
        curator = AppUser(username=f"approval-sources-correction-curator-{uploader_id}", role=AppUserRole.curator)
        session.add(curator)
        session.flush()
        species_entry, statmech, first = _approved_superseded_statmech(session, curator, uploader_id)
        thermo = make_thermo_scalar(session, species_entry=species_entry, statmech_id=statmech.id)
        back_with_outputs(session, T.thermo, thermo.id)
        calculations = [calculation_id for calculation_id, _role in linked_calculations(session, T.thermo, thermo.id)]
        records = [(T.thermo, thermo.id), *((T.calculation, calculation_id) for calculation_id in calculations)]
        second = make_submission(session, uploader_id, records, supersedes=first)
        check_required_records(session, second.id, curator)
        kept: list[dict[str, str]] = []
        approve_submission(session, submission_id=second.id, actor=curator, kept_out=kept)
        thermo_id, statmech_id = thermo.id, statmech.id
        statmech_ref = statmech.public_ref
        session.commit()
    store_backing_logs()

    assert _status(committed_engine, T.thermo, thermo_id) == "approved"
    assert _status(committed_engine, T.statmech, statmech_id) == "approved"
    assert {"record_type": "statmech", "record_ref": statmech_ref} in kept


def test_correction_replacing_and_citing_a_source_commits_and_the_plan_matches(committed_engine) -> None:
    with Session(committed_engine) as session:
        uploader_id = _reviewer(session)
        curator = AppUser(username=f"approval-sources-replacing-curator-{uploader_id}", role=AppUserRole.curator)
        session.add(curator)
        session.flush()
        species_entry, statmech, first = _approved_superseded_statmech(session, curator, uploader_id)
        replacement = make_statmech(session, species_entry=species_entry)
        back_with_outputs(session, T.statmech, replacement.id)
        thermo = make_thermo_scalar(session, species_entry=species_entry, statmech_id=statmech.id)
        back_with_outputs(session, T.thermo, thermo.id)
        calculations = [
            calculation_id
            for record in ((T.statmech, replacement.id), (T.thermo, thermo.id))
            for calculation_id, _role in linked_calculations(session, *record)
        ]
        records = [
            (T.statmech, replacement.id),
            (T.thermo, thermo.id),
            *((T.calculation, calculation_id) for calculation_id in calculations),
        ]
        second = make_submission(session, uploader_id, records, supersedes=first)
        check_required_records(session, second.id, curator)
        plan = plan_submission_approval(session, second)
        planned_kept = {(entry_["record_type"], entry_["record_ref"]) for entry_ in plan.kept}
        planned_deprecated = {
            (target.record_type, target.record_id) for target in plan.would_deprecate
        }
        kept: list[dict[str, str]] = []
        approve_submission(session, submission_id=second.id, actor=curator, kept_out=kept)
        thermo_id, statmech_id, replacement_id = thermo.id, statmech.id, replacement.id
        statmech_ref = statmech.public_ref
        session.commit()
    store_backing_logs()

    assert _status(committed_engine, T.thermo, thermo_id) == "approved"
    assert _status(committed_engine, T.statmech, replacement_id) == "approved"
    assert ("statmech", statmech_ref) in planned_kept
    assert (T.statmech, statmech_id) not in planned_deprecated
    assert _status(committed_engine, T.statmech, statmech_id) == "approved"
    assert {"record_type": "statmech", "record_ref": statmech_ref} in kept


def _write_archive(engine: Engine) -> bytes:
    store_backing_logs()
    buffer = io.BytesIO()
    with Session(engine) as session:
        write_archive(session, buffer)
    return buffer.getvalue()


def test_archive_round_trip_with_grandfathered_row_restores(committed_engine, restore_target) -> None:
    world = _grandfathered_thermo(committed_engine)
    archive = _write_archive(committed_engine)

    with Session(restore_target) as session:
        restore_archive(session, io.BytesIO(archive))
        session.commit()

    assert _status(restore_target, T.thermo, world.thermo_id) == "approved"
    assert _status(restore_target, T.calculation, world.calculations["freq"]) == "under_review"


def test_restore_exemption_ends_with_the_review_insert(committed_engine, restore_target) -> None:
    _grandfathered_thermo(committed_engine)
    archive = _write_archive(committed_engine)

    with Session(restore_target) as session:
        restore_archive(session, io.BytesIO(archive))
        user_id = _reviewer(session)
        thermo = make_thermo_scalar(session, species_entry=entry(session), backed=None)
        back_with_outputs(session, T.thermo, thermo.id)
        session.add(
            RecordReview(
                record_type=T.thermo,
                record_id=thermo.id,
                status=RecordReviewStatus.approved,
                reviewed_by=user_id,
                reviewed_at=datetime.now(timezone.utc),
                evidence_basis=stamped_basis(session, T.thermo, thermo.id),
                evidence_gaps=stamped_gaps(session, T.thermo, thermo.id),
                basis_checked_at=datetime.now(timezone.utc),
            )
        )
        with pytest.raises(IntegrityError) as raised:
            session.commit()

    assert raised.value.orig.diag.constraint_name == REFUSAL
