"""A refused approval rolls the request back; the corrected evidence basis must still be stored.

These requests run on the application's own write session over a scratch database, so the rollback a refusal
causes really happens. The shared-session ``client`` fixture cannot show it.
"""

from __future__ import annotations

import base64
import subprocess
import sys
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
from app.db.models.common import (
    AppUserRole,
    KineticsCalculationRole,
    RecordReviewStatus,
    StatmechCalculationRole,
    SubmissionKind,
    SubmissionRecordType,
)
from app.db.models.kinetics import KineticsSourceCalculation
from app.db.models.network import Network
from app.schemas.fragments.artifact import ArtifactIn
from app.services.artifact_persistence import persist_artifact_batch
from app.services.evidence_basis_recheck import recheck_records
from app.services.record_review import (
    RecordRef,
    ReviewPolicy,
    apply_review_policy,
    bulk_set_record_review_status,
    ensure_record_review,
    set_record_review_status,
)
from app.services.scientific_record_supersession import supersede_scientific_record
from app.services.submission import approve_submission, create_submission, link_record
from tests._approval_sample import check_required_records
from tests.api.test_api_reference_approval import _entry, _reaction_entry, _statmech
from tests.services.scientific_read._backing import approve_required_sources, back_with_outputs
from tests.services.scientific_read._factories import (
    attach_artifact,
    attach_statmech_source_calculation,
    make_calculation,
    make_kinetics,
    make_thermo_scalar,
)
from tests.services.scientific_read._factories import bare as bare_factory

make_kinetics = bare_factory(make_kinetics)
make_thermo_scalar = bare_factory(make_thermo_scalar)

BACKEND_ROOT = Path(__file__).resolve().parents[2]
T = SubmissionRecordType


@pytest.fixture(scope="module")
def scratch_engine() -> Iterator:
    db_name = scratch_database_name("reference_approval_committed")
    conftest._recreate_test_database(db_name)
    engine = None
    try:
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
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


# ---------------------------------------------------------------------------
# One lock order for review rows: an approval against a recheck, and two bulk approvals
# ---------------------------------------------------------------------------


def _contend(engine, first, second, stalled: tuple[str, int]) -> list[str]:
    """Run ``first`` then ``second``, each on a connection of its own, while a third holds one row.

    ``stalled`` is ``(record type, record id)`` for a review row, or ``("root:<table>", id)`` for a record root.

    Both reach the held row before it is released, so each already holds whatever its order locks earlier.
    Returns what each ended as: ``done``, a refusal's code, or the name of the error that stopped it.
    """
    results: dict[int, str] = {}

    def run(index: int, call) -> None:
        try:
            with Session(engine) as session:
                session.execute(text("SET LOCAL lock_timeout = '20s'"))
                call(session)
                session.commit()
            results[index] = "done"
        except RecordReviewConflict as exc:
            results[index] = str(exc).split(":")[0]
        except Exception as exc:
            results[index] = type(getattr(exc, "orig", exc)).__name__

    threads = [threading.Thread(target=run, args=(index, call)) for index, call in enumerate((first, second))]
    with engine.connect() as holder:
        held = holder.begin()
        if stalled[0].startswith("root:"):
            holder.execute(text(f"SELECT id FROM {stalled[0][5:]} WHERE id = :i FOR UPDATE"), {"i": stalled[1]})
        else:
            holder.execute(
                text(
                    "SELECT id FROM record_review WHERE record_type = CAST(:t AS submission_record_type) "
                    "AND record_id = :i FOR UPDATE"
                ),
                {"t": stalled[0], "i": stalled[1]},
            )
        for thread in threads:
            thread.start()
            thread.join(timeout=0.8)
        assert all(thread.is_alive() for thread in threads)
        held.rollback()
    for thread in threads:
        thread.join(timeout=40)
    assert not any(thread.is_alive() for thread in threads)
    return [results[0], results[1]]


@pytest.fixture
def cross_type(scratch_engine) -> dict:
    """Committed: a backed statmech and a backed kinetics, both with review rows, and a curator."""
    with Session(scratch_engine) as session:
        tag = uuid.uuid4().hex[:10]
        curator = AppUser(username=f"lock-curator-{tag}", role=AppUserRole.curator)
        session.add(curator)
        statmech = _statmech(session, _entry(session), logged=True)
        kinetics = make_kinetics(session, reaction_entry=_reaction_entry(session))
        back_with_outputs(session, T.kinetics, kinetics.id)
        approve_required_sources(session, T.kinetics, kinetics.id)
        approve_required_sources(session, T.statmech, statmech.id)
        # Review rows made in the order that separates the two former lock orders.
        for record_type, record in ((T.statmech, statmech), (T.kinetics, kinetics)):
            ensure_record_review(session, record_type=record_type, record_id=record.id)
        session.commit()
        return {"curator_id": curator.id, "statmech": statmech.id, "kinetics": kinetics.id}


@pytest.mark.parametrize("stalled", ["statmech", "kinetics"])
@pytest.mark.parametrize("approval_first", [True, False])
def test_an_approval_and_a_recheck_of_two_record_types_do_not_deadlock(
    scratch_engine, cross_type, stalled, approval_first
) -> None:
    def approve(session) -> None:
        bulk_set_record_review_status(
            session,
            targets=[RecordRef(T.statmech, cross_type["statmech"]), RecordRef(T.kinetics, cross_type["kinetics"])],
            status=RecordReviewStatus.approved,
            actor=session.get(AppUser, cross_type["curator_id"]),
        )

    def recheck(session) -> None:
        recheck_records(session, {T.statmech: [cross_type["statmech"]], T.kinetics: [cross_type["kinetics"]]})

    calls = (approve, recheck) if approval_first else (recheck, approve)

    assert _contend(scratch_engine, *calls, (stalled, cross_type[stalled])) == ["done", "done"]


@pytest.fixture
def same_type(scratch_engine) -> dict:
    """Committed: a thermo chain whose review rows were made in the opposite order to the records."""
    with Session(scratch_engine) as session:
        tag = uuid.uuid4().hex[:10]
        curator = AppUser(username=f"lock-curator-{tag}", role=AppUserRole.curator)
        session.add(curator)
        session.flush()
        entry = _entry(session)
        old, new = (make_thermo_scalar(session, species_entry=entry) for _ in range(2))
        for thermo in (new, old):
            back_with_outputs(session, T.thermo, thermo.id)
            approve_required_sources(session, T.thermo, thermo.id)
            set_record_review_status(
                session, record_type=T.thermo, record_id=thermo.id, status=RecordReviewStatus.approved, actor=curator
            )
        supersede_scientific_record(
            session,
            record_type=T.thermo,
            superseded_record_id=old.id,
            superseding_record_id=new.id,
            actor=curator,
            reason="corrected fit",
        )
        set_record_review_status(
            session, record_type=T.thermo, record_id=new.id, status=RecordReviewStatus.under_review, actor=curator
        )
        session.commit()
        rows = dict(
            session.execute(
                text("SELECT record_id, id FROM record_review WHERE record_type = 'thermo' AND record_id = ANY(:ids)"),
                {"ids": [old.id, new.id]},
            ).all()
        )
        assert old.id < new.id and rows[old.id] > rows[new.id]
        return {"curator_id": curator.id, "old": old.id, "new": new.id}


@pytest.mark.parametrize("stalled", ["old", "new"])
@pytest.mark.parametrize("approval_first", [True, False])
def test_an_approval_on_a_chain_and_a_recheck_of_it_do_not_deadlock(
    scratch_engine, same_type, stalled, approval_first
) -> None:
    def approve(session) -> None:
        set_record_review_status(
            session,
            record_type=T.thermo,
            record_id=same_type["new"],
            status=RecordReviewStatus.approved,
            actor=session.get(AppUser, same_type["curator_id"]),
        )

    def recheck(session) -> None:
        recheck_records(session, {T.thermo: [same_type["old"], same_type["new"]]})

    calls = (approve, recheck) if approval_first else (recheck, approve)

    assert _contend(scratch_engine, *calls, ("thermo", same_type[stalled])) == ["done", "done"]


@pytest.fixture
def two_chains(scratch_engine) -> dict:
    """Committed: two network chains, each with its old record deprecated and its successor under review."""
    state: dict = {}
    with Session(scratch_engine) as session:
        tag = uuid.uuid4().hex[:10]
        curator = AppUser(username=f"lock-curator-{tag}", role=AppUserRole.curator)
        session.add(curator)
        session.flush()
        state["curator_id"] = curator.id
        for name in ("x", "y"):
            old, new = Network(name=f"{name}-old-{tag}"), Network(name=f"{name}-new-{tag}")
            session.add_all([old, new])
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
            state[f"{name}_old"], state[f"{name}_new"] = old.id, new.id
        session.commit()
    return state


@pytest.mark.parametrize("stalled", ["x_old", "x_new", "y_old", "y_new"])
def test_two_bulk_approvals_over_two_chains_in_opposite_orders_do_not_deadlock(
    scratch_engine, two_chains, stalled
) -> None:
    def bulk(*names):
        def call(session) -> None:
            bulk_set_record_review_status(
                session,
                targets=[RecordRef(NETWORK, two_chains[name]) for name in names],
                status=RecordReviewStatus.approved,
                actor=session.get(AppUser, two_chains["curator_id"]),
            )

        return call

    # Disjoint targets, so the record roots do not serialize the two calls; only the review rows meet.
    results = _contend(scratch_engine, bulk("x_old", "y_old"), bulk("y_new", "x_new"), ("network", two_chains[stalled]))

    assert set(results) <= {"done", "superseded_record_not_approvable"}
    with Session(scratch_engine) as session:
        statuses = dict(
            session.execute(
                text(
                    "SELECT record_id, status::text FROM record_review "
                    "WHERE record_type = 'network' AND record_id = ANY(:ids)"
                ),
                {"ids": [two_chains[name] for name in ("x_old", "x_new", "y_old", "y_new")]},
            ).all()
        )
    for name in ("x", "y"):
        pair = [statuses[two_chains[f"{name}_old"]], statuses[two_chains[f"{name}_new"]]]
        assert pair.count("approved") == 1, pair


@pytest.fixture
def approved_thermo(scratch_engine) -> dict:
    """Committed: an approved thermo, and a curator."""
    with Session(scratch_engine) as session:
        tag = uuid.uuid4().hex[:10]
        curator = AppUser(username=f"lock-curator-{tag}", role=AppUserRole.curator)
        session.add(curator)
        session.flush()
        thermo = make_thermo_scalar(session, species_entry=_entry(session))
        back_with_outputs(session, T.thermo, thermo.id)
        approve_required_sources(session, T.thermo, thermo.id)
        set_record_review_status(
            session, record_type=T.thermo, record_id=thermo.id, status=RecordReviewStatus.approved, actor=curator
        )
        session.commit()
        return {"curator_id": curator.id, "thermo": thermo.id}


@pytest.mark.parametrize("status", [RecordReviewStatus.deprecated, RecordReviewStatus.rejected])
def test_a_status_change_other_than_approval_and_a_recheck_do_not_deadlock(
    scratch_engine, approved_thermo, status
) -> None:
    def change(session) -> None:
        set_record_review_status(
            session,
            record_type=T.thermo,
            record_id=approved_thermo["thermo"],
            status=status,
            actor=session.get(AppUser, approved_thermo["curator_id"]),
        )

    def recheck(session) -> None:
        recheck_records(session, {T.thermo: [approved_thermo["thermo"]]})

    results = _contend(scratch_engine, change, recheck, ("thermo", approved_thermo["thermo"]))

    assert "DeadlockDetected" not in results, results


@pytest.fixture
def shared_calculation(scratch_engine) -> dict:
    """Committed: one calculation cited by a statmech and by a kinetics record, both with review rows."""
    with Session(scratch_engine) as session:
        tag = uuid.uuid4().hex[:10]
        curator = AppUser(username=f"lock-curator-{tag}", role=AppUserRole.curator)
        session.add(curator)
        entry = _entry(session)
        statmech = _statmech(session, entry, logged=True)
        kinetics = make_kinetics(session, reaction_entry=_reaction_entry(session))
        back_with_outputs(session, T.kinetics, kinetics.id)
        approve_required_sources(session, T.kinetics, kinetics.id)
        approve_required_sources(session, T.statmech, statmech.id)
        # The shared calculation gates neither record, so it stays open to the upload.
        shared = make_calculation(session, species_entry_id=entry.id, energy=True)
        attach_artifact(session, calculation=shared)
        attach_statmech_source_calculation(
            session, statmech=statmech, calculation=shared, role=StatmechCalculationRole.imported
        )
        calculation = shared.id
        session.add(
            KineticsSourceCalculation(
                kinetics_id=kinetics.id, calculation_id=calculation, role=KineticsCalculationRole.irc
            )
        )
        for record_type, record in ((T.statmech, statmech), (T.kinetics, kinetics)):
            ensure_record_review(session, record_type=record_type, record_id=record.id)
        session.commit()
        return {
            "curator_id": curator.id,
            "statmech": statmech.id,
            "kinetics": kinetics.id,
            "calculation": calculation,
        }


@pytest.mark.parametrize("upload_first", [True, False])
def test_an_upload_on_a_calculation_two_record_types_cite_and_their_approval_do_not_deadlock(
    scratch_engine, shared_calculation, monkeypatch, upload_first
) -> None:
    monkeypatch.setattr(
        "app.services.artifact_persistence.store_artifact",
        lambda content, sha256: f"s3://test-bucket/{sha256[:2]}/{sha256}",
    )
    log = " Entering Gaussian System, Link 0=g16\n Gaussian 16:  ES64L-G16RevC.01 3-Jul-2019\n # hf/sto-3g\n"

    def upload(session) -> None:
        persist_artifact_batch(
            session,
            calculation_id=shared_calculation["calculation"],
            artifacts=[
                ArtifactIn(
                    kind="output_log",
                    filename="late.log",
                    content_base64=base64.b64encode(f"{log}! {uuid.uuid4().hex}\n".encode()).decode(),
                )
            ],
        )

    def approve(session) -> None:
        bulk_set_record_review_status(
            session,
            targets=[
                RecordRef(T.statmech, shared_calculation["statmech"]),
                RecordRef(T.kinetics, shared_calculation["kinetics"]),
            ],
            status=RecordReviewStatus.approved,
            actor=session.get(AppUser, shared_calculation["curator_id"]),
        )

    calls = (upload, approve) if upload_first else (approve, upload)

    results = _contend(scratch_engine, *calls, ("root:kinetics", shared_calculation["kinetics"]))

    assert results == ["done", "done"]


@pytest.fixture
def correction(scratch_engine) -> dict:
    """Committed: an approved submission holding a thermo and a kinetics, and one that replaces it with a thermo."""
    with Session(scratch_engine) as session:
        tag = uuid.uuid4().hex[:10]
        curator = AppUser(username=f"lock-curator-{tag}", role=AppUserRole.curator)
        uploader = AppUser(username=f"lock-uploader-{tag}", role=AppUserRole.user)
        session.add_all([curator, uploader])
        session.flush()
        subject = _entry(session)
        old_thermo = make_thermo_scalar(session, species_entry=subject)
        old_kinetics = make_kinetics(session, reaction_entry=_reaction_entry(session))
        new_thermo = make_thermo_scalar(session, species_entry=subject)
        for record_type, record in ((T.thermo, old_thermo), (T.kinetics, old_kinetics), (T.thermo, new_thermo)):
            back_with_outputs(session, record_type, record.id)
            approve_required_sources(session, record_type, record.id)

        def deposit(records, supersedes=None):
            submission = create_submission(
                session,
                created_by=uploader.id,
                submission_kind=SubmissionKind.thermo,
                title="correction",
                supersedes_submission_id=supersedes,
            )
            session.flush()
            for record_type, record in records:
                ensure_record_review(session, record_type=record_type, record_id=record.id, submission_id=submission.id)
                link_record(session, submission=submission, record_type=record_type, record_id=record.id)
            session.flush()
            return submission

        earlier = deposit([(T.thermo, old_thermo), (T.kinetics, old_kinetics)])
        check_required_records(session, earlier.id, curator)
        approve_submission(session, submission_id=earlier.id, actor=curator)
        later = deposit([(T.thermo, new_thermo)], supersedes=earlier.id)
        check_required_records(session, later.id, curator)
        session.commit()
        return {
            "curator_id": curator.id,
            "later": later.id,
            "old_kinetics": old_kinetics.id,
            "new_thermo": new_thermo.id,
        }


@pytest.mark.parametrize("approval_first", [True, False])
def test_approving_a_correction_and_a_recheck_of_the_record_it_deprecates_do_not_deadlock(
    scratch_engine, correction, approval_first
) -> None:
    def approve(session) -> None:
        approve_submission(
            session, submission_id=correction["later"], actor=session.get(AppUser, correction["curator_id"])
        )

    def recheck(session) -> None:
        recheck_records(session, {T.kinetics: [correction["old_kinetics"]], T.thermo: [correction["new_thermo"]]})

    calls = (approve, recheck) if approval_first else (recheck, approve)

    results = _contend(scratch_engine, *calls, ("root:kinetics", correction["old_kinetics"]))

    assert "DeadlockDetected" not in results, results
    assert "done" in results


def test_a_deposit_policy_on_an_approved_record_and_a_recheck_of_it_do_not_deadlock(
    scratch_engine, approved_thermo
) -> None:
    def policy(session) -> None:
        apply_review_policy(
            session,
            targets=[RecordRef(T.thermo, approved_thermo["thermo"])],
            policy=ReviewPolicy(),
            created_by=approved_thermo["curator_id"],
        )

    def recheck(session) -> None:
        recheck_records(session, {T.thermo: [approved_thermo["thermo"]]})

    results = _contend(scratch_engine, policy, recheck, ("thermo", approved_thermo["thermo"]))

    assert results == ["done", "done"], results


def test_the_locks_of_a_walk_that_started_over_are_released_before_it_locks_again(
    scratch_engine, shared_calculation, monkeypatch
) -> None:
    from app.services import evidence_basis_recheck as module

    calculation = shared_calculation["calculation"]
    real = module._walk
    calls: list[int] = []
    free_before_the_retry: list[bool] = []

    def growing(session, calculation_ids, rows):
        found = real(session, calculation_ids, rows)
        calls.append(1)
        if rows is not None and len(calls) == 2:
            rows.add(("statmech", shared_calculation["statmech"] + 10_000))
        if len(calls) == 3:
            # The second attempt has begun and has not locked anything: the first attempt's locks are gone.
            with scratch_engine.connect() as other:
                try:
                    other.execute(
                        text("SELECT id FROM calculation WHERE id = :i FOR UPDATE NOWAIT"), {"i": calculation}
                    )
                    free_before_the_retry.append(True)
                except Exception:
                    free_before_the_retry.append(False)
                finally:
                    other.rollback()
        return found

    monkeypatch.setattr(module, "_walk", growing)

    with Session(scratch_engine) as session:
        module.lock_dependents_of_calculations(session, [calculation])
        session.rollback()

    assert len(calls) >= 3
    assert free_before_the_retry == [True]
