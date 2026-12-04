"""A refused approval rolls the request back; the corrected evidence basis must still be stored.

These requests run on the application's own write session over a scratch database, so the rollback a refusal
causes really happens. The shared-session ``client`` fixture cannot show it.
"""

from __future__ import annotations

import subprocess
import threading
import uuid
from pathlib import Path
from typing import Iterator

import conftest
import pytest
from conftest import scratch_database_name
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api import deps as api_deps
from app.api.app import create_app
from app.api.deps import get_current_user
from app.api.errors import RecordReviewConflict
from app.db.models.app_user import AppUser
from app.db.models.common import AppUserRole, RecordReviewStatus, SubmissionKind, SubmissionRecordType
from app.db.models.network import Network
from app.services.record_review import (
    RecordRef,
    bulk_set_record_review_status,
    ensure_record_review,
    set_record_review_status,
)
from app.services.scientific_record_supersession import supersede_scientific_record
from app.services.submission import create_submission, link_record
from tests.api.test_api_reference_approval import _entry, _statmech

BACKEND_ROOT = Path(__file__).resolve().parents[2]
T = SubmissionRecordType


@pytest.fixture(scope="module")
def scratch_engine() -> Iterator:
    db_name = scratch_database_name("reference_approval_committed")
    conftest._recreate_test_database(db_name)
    engine = None
    try:
        subprocess.run(
            ["conda", "run", "-n", "tckdb_env", "alembic", "upgrade", "head"],
            cwd=BACKEND_ROOT,
            env=conftest._db_env(db_name),
            check=True,
            capture_output=True,
            text=True,
        )
        engine = api_deps.create_app_engine(conftest._database_url(db_name), future=True, pool_pre_ping=False)
        yield engine
    finally:
        if engine is not None:
            engine.dispose()
        conftest._drop_test_database(db_name)


@pytest.fixture
def world(scratch_engine) -> Iterator[dict]:
    """A committed statmech stamped at the top basis whose logs are gone, in a pending submission, and a curator."""
    previous = api_deps.bind_ambient_session_factory(scratch_engine)
    try:
        with Session(scratch_engine) as session:
            tag = uuid.uuid4().hex[:10]
            curator = AppUser(username=f"committed-curator-{tag}", role=AppUserRole.curator)
            depositor = AppUser(username=f"committed-depositor-{tag}", role=AppUserRole.user)
            session.add_all([curator, depositor])
            session.flush()
            statmech = _statmech(session, _entry(session), logged=True)
            ensure_record_review(session, record_type=T.statmech, record_id=statmech.id)
            submission = create_submission(session, created_by=depositor.id, submission_kind=SubmissionKind.statmech)
            link_record(session, submission=submission, record_type=T.statmech, record_id=statmech.id)
            session.execute(
                text(
                    "DELETE FROM calculation_artifact WHERE calculation_id IN "
                    "(SELECT calculation_id FROM statmech_source_calculation WHERE statmech_id = :id)"
                ),
                {"id": statmech.id},
            )
            session.commit()
            state = {
                "engine": scratch_engine,
                "curator_id": curator.id,
                "statmech_id": statmech.id,
                "statmech_ref": statmech.public_ref,
                "submission_id": submission.id,
            }
        assert _stored(state) == ("not_reviewed", "calculations_with_outputs", [])
        yield state
    finally:
        api_deps.bind_ambient_session_factory(previous)


def _client(state) -> TestClient:
    """The application with its real write session; only the caller is supplied."""
    app = create_app()

    def curator() -> AppUser:
        with Session(state["engine"], expire_on_commit=False) as session:
            return session.get(AppUser, state["curator_id"])

    app.dependency_overrides[get_current_user] = curator
    return TestClient(app)


def _stored(state) -> tuple[str, str, list[tuple]]:
    """``(status, evidence basis, events after creation)`` of the statmech, read on a connection of its own."""
    with Session(state["engine"]) as session:
        status, basis, review_id = session.execute(
            text(
                "SELECT status::text, evidence_basis::text, id FROM record_review "
                "WHERE record_type = 'statmech' AND record_id = :id"
            ),
            {"id": state["statmech_id"]},
        ).one()
        events = [
            tuple(row)
            for row in session.execute(
                text(
                    "SELECT event_kind::text, to_status::text, details_json FROM record_review_event "
                    "WHERE record_review_id = :r AND event_kind <> 'created' ORDER BY id"
                ),
                {"r": review_id},
            )
        ]
    return status, basis, events


CORRECTED = (
    RecordReviewStatus.not_reviewed.value,
    "calculations",
    [("basis_change", None, {"from_basis": "calculations_with_outputs", "to_basis": "calculations"})],
)


def test_a_refused_single_approval_keeps_the_corrected_basis_and_nothing_else(world) -> None:
    with _client(world) as client:
        response = client.patch(f"/api/v1/record-reviews/statmech/{world['statmech_id']}", json={"status": "approved"})
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "reference_record_not_approvable"
        assert response.json()["context"]["evidence_basis"] == "calculations"
        assert _stored(world) == CORRECTED

        # The queue no longer offers it as approvable.
        queue = client.get("/api/v1/record-reviews/queue", params={"include_reference": "true"}).json()
        assert world["statmech_ref"] not in str(queue["subjects"])
        assert world["statmech_ref"] in str(queue["reference_subjects"])

        # A second refusal changes nothing more.
        again = client.patch(f"/api/v1/record-reviews/statmech/{world['statmech_id']}", json={"status": "approved"})
        assert again.status_code == 409
        assert _stored(world) == CORRECTED


def test_a_refused_submission_approval_keeps_the_corrected_basis_and_the_submission_pending(world) -> None:
    with _client(world) as client:
        response = client.post(f"/api/v1/submissions/{world['submission_id']}/approve")
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "submission_has_no_approvable_record"
        assert _stored(world) == CORRECTED
        with Session(world["engine"]) as session:
            status = session.scalar(
                text("SELECT status::text FROM submission WHERE id = :id"), {"id": world["submission_id"]}
            )
            audit = session.scalar(
                text(
                    "SELECT count(*) FROM submission_audit_event WHERE submission_id = :id "
                    "AND event_kind = 'curator_approved'"
                ),
                {"id": world["submission_id"]},
            )
        assert status == "pending"
        assert audit == 0


# ---------------------------------------------------------------------------
# Two approvals on one supersession chain, on two connections
# ---------------------------------------------------------------------------

NETWORK = SubmissionRecordType.network


@pytest.fixture
def chain(scratch_engine) -> dict:
    """Committed: an old network deprecated by its supersession, and its successor back under review."""
    with Session(scratch_engine) as session:
        tag = uuid.uuid4().hex[:10]
        curator = AppUser(username=f"chain-curator-{tag}", role=AppUserRole.curator)
        old, new = Network(name=f"old-{tag}"), Network(name=f"new-{tag}")
        session.add_all([curator, old, new])
        session.flush()
        for row in (old, new):
            set_record_review_status(
                session, record_type=NETWORK, record_id=row.id, status=RecordReviewStatus.approved, actor=curator
            )
        supersede_scientific_record(
            session,
            record_type=NETWORK,
            superseded_record_id=old.id,
            superseding_record_id=new.id,
            actor=curator,
            reason="corrected topology",
        )
        set_record_review_status(
            session, record_type=NETWORK, record_id=new.id, status=RecordReviewStatus.under_review, actor=curator
        )
        session.commit()
        state = {"engine": scratch_engine, "curator_id": curator.id, "old": old.id, "new": new.id}
    assert _chain_statuses(state) == {"old": "deprecated", "new": "under_review"}
    return state


def _chain_statuses(state) -> dict[str, str]:
    with Session(state["engine"]) as session:
        return {
            name: session.scalar(
                text("SELECT status::text FROM record_review WHERE record_type = 'network' AND record_id = :id"),
                {"id": state[name]},
            )
            for name in ("old", "new")
        }


def _approve_in(session, state, *names) -> None:
    actor = session.get(AppUser, state["curator_id"])
    if len(names) == 1:
        set_record_review_status(
            session, record_type=NETWORK, record_id=state[names[0]], status=RecordReviewStatus.approved, actor=actor
        )
    else:
        bulk_set_record_review_status(
            session,
            targets=[RecordRef(NETWORK, state[name]) for name in names],
            status=RecordReviewStatus.approved,
            actor=actor,
        )
    session.flush()


def _second_approval(state, name: str, outcome: dict) -> threading.Thread:
    """Approve ``name`` on a connection of its own and commit; ``outcome`` gets ``done`` or the refusal's code."""

    def run() -> None:
        try:
            with Session(state["engine"]) as session:
                session.execute(text("SET LOCAL lock_timeout = '20s'"))
                _approve_in(session, state, name)
                session.commit()
            outcome["result"] = "done"
        except RecordReviewConflict as exc:
            outcome["result"] = str(exc).split(":")[0]
        except Exception as exc:  # a deadlock or a lock timeout fails the test by its name
            outcome["result"] = type(exc).__name__

    thread = threading.Thread(target=run)
    thread.start()
    return thread


@pytest.mark.parametrize(
    ("first", "second", "second_outcome", "final"),
    [
        ("old", "new", "done", {"old": "deprecated", "new": "approved"}),
        ("new", "old", "superseded_record_not_approvable", {"old": "deprecated", "new": "approved"}),
    ],
)
def test_two_sessions_approving_on_one_chain_leave_one_approved(chain, first, second, second_outcome, final) -> None:
    outcome: dict = {}
    with Session(chain["engine"]) as session:
        _approve_in(session, chain, first)
        thread = _second_approval(chain, second, outcome)
        thread.join(timeout=1.5)
        # The second approval waits for the first to finish before it judges the chain.
        assert thread.is_alive()
        assert outcome == {}
        session.commit()
    thread.join(timeout=30)

    assert not thread.is_alive()
    assert outcome == {"result": second_outcome}
    assert _chain_statuses(chain) == final


def test_a_bulk_approval_of_both_chain_members_leaves_the_successor_approved(chain) -> None:
    for names in (("old", "new"), ("new", "old")):
        with Session(chain["engine"]) as session:
            _approve_in(session, chain, *names)
            session.commit()
        assert _chain_statuses(chain) == {"old": "deprecated", "new": "approved"}
        with Session(chain["engine"]) as session:
            set_record_review_status(
                session,
                record_type=NETWORK,
                record_id=chain["new"],
                status=RecordReviewStatus.under_review,
                actor=session.get(AppUser, chain["curator_id"]),
            )
            session.commit()


def test_a_bulk_approval_and_a_single_one_on_one_chain_do_not_deadlock(chain) -> None:
    outcome: dict = {}
    with Session(chain["engine"]) as session:
        _approve_in(session, chain, "new", "old")
        thread = _second_approval(chain, "old", outcome)
        thread.join(timeout=1.5)
        assert thread.is_alive()
        session.commit()
    thread.join(timeout=30)

    assert outcome == {"result": "superseded_record_not_approvable"}
    assert _chain_statuses(chain) == {"old": "deprecated", "new": "approved"}
