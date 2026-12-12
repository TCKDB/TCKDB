"""No two lockers of review rows deadlock: every pair of them, in both orders, over one shared world.

The world is committed to a scratch database: a statmech and a kinetics record citing one calculation, a thermo
chain with a supersession edge, a submission and one that supersedes another. Each locker runs on a connection of
its own. The first locker is held after its first lock and again just before its first write while the second runs
up to a lock the first holds, so two lockers that meet in different orders deadlock every time instead of by chance.

A new locker is one entry in :data:`LOCKERS`.
"""

from __future__ import annotations

import base64
import itertools
import threading
import time
import uuid
from collections.abc import Callable

import pytest
from sqlalchemy import event, select, text
from sqlalchemy.orm import Session

from app.api.errors import DomainError, RecordReviewConflict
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
from app.db.models.statmech import StatmechSourceCalculation
from app.schemas.fragments.artifact import ArtifactIn
from app.services.artifact_persistence import persist_artifact_batch
from app.services.evidence_basis_recheck import recheck_records
from app.services.record_deletion import RecordDeletionError, delete_scientific_record
from app.services.record_review import (
    RecordRef,
    bulk_set_record_review_status,
    ensure_record_review,
    set_record_review_status,
)
from app.services.scientific_record_supersession import supersede_scientific_record
from app.services.submission import approve_submission, create_submission, link_record
from tests._approval_sample import check_required_records
from tests.api.test_api_reference_approval import _entry, _reaction_entry, _statmech
from tests.api.test_api_reference_approval_committed import scratch_engine  # noqa: F401 (the module's fixture)
from tests.services.scientific_read._backing import approve_required_sources, back_with_outputs
from tests.services.scientific_read._factories import (
    attach_artifact,
    attach_statmech_source_calculation,
    make_calculation,
    make_kinetics,
    make_thermo_scalar,
)

T = SubmissionRecordType
APPROVED = RecordReviewStatus.approved


# ---------------------------------------------------------------------------
# the world
# ---------------------------------------------------------------------------


def _review(session, record_type, record) -> None:
    ensure_record_review(session, record_type=record_type, record_id=record.id)


def _backed(session, record_type, record):
    back_with_outputs(session, record_type, record.id)
    approve_required_sources(session, record_type, record.id)
    _review(session, record_type, record)
    return record


def _submission(session, uploader: int, records, *, supersedes: int | None = None):
    submission = create_submission(
        session,
        created_by=uploader,
        submission_kind=SubmissionKind.thermo,
        title="sweep",
        supersedes_submission_id=supersedes,
    )
    session.flush()
    for record_type, record in records:
        ensure_record_review(session, record_type=record_type, record_id=record.id, submission_id=submission.id)
        link_record(session, submission=submission, record_type=record_type, record_id=record.id)
    session.flush()
    return submission


def build_world(engine) -> dict:
    """Commit the world and return its ids."""
    with Session(engine) as session:
        tag = uuid.uuid4().hex[:10]
        curator = AppUser(username=f"sweep-curator-{tag}", role=AppUserRole.curator)
        admin = AppUser(username=f"sweep-admin-{tag}", role=AppUserRole.admin)
        uploader = AppUser(username=f"sweep-uploader-{tag}", role=AppUserRole.user)
        session.add_all([curator, admin, uploader])
        session.flush()
        world: dict = {"curator": curator.id, "admin": admin.id}

        # One calculation cited by a statmech and by two kinetics records.
        entry = _entry(session)
        s1 = _statmech(session, entry, logged=True)
        approve_required_sources(session, T.statmech, s1.id)
        _review(session, T.statmech, s1)
        # The shared calculation gates none of the records citing it, so it stays open to the upload.
        shared = make_calculation(session, species_entry_id=entry.id, energy=True)
        attach_artifact(session, calculation=shared)
        attach_statmech_source_calculation(
            session, statmech=s1, calculation=shared, role=StatmechCalculationRole.imported
        )
        calculation = shared.id
        reaction_entry = _reaction_entry(session)
        k1 = _backed(session, T.kinetics, make_kinetics(session, reaction_entry=reaction_entry))
        kd = _backed(session, T.kinetics, make_kinetics(session, reaction_entry=_reaction_entry(session)))
        for kinetics in (k1, kd):
            session.add(
                KineticsSourceCalculation(
                    kinetics_id=kinetics.id, calculation_id=calculation, role=KineticsCalculationRole.irc
                )
            )
        session.flush()
        s2 = _statmech(session, _entry(session), logged=True)
        approve_required_sources(session, T.statmech, s2.id)
        _review(session, T.statmech, s2)
        # The same calculation is also cited by a second statmech, which a submission approves with k1.
        session.add(
            StatmechSourceCalculation(
                statmech_id=s2.id, calculation_id=calculation, role=StatmechCalculationRole.imported
            )
        )
        session.flush()
        set_record_review_status(session, record_type=T.statmech, record_id=s1.id, status=APPROVED, actor=curator)
        # An approved thermo that rests on s1: withdrawing s1 or one of its calculations opens a task for it.
        dependent = _backed(session, T.thermo, make_thermo_scalar(session, species_entry=entry, statmech_id=s1.id))
        set_record_review_status(session, record_type=T.thermo, record_id=dependent.id, status=APPROVED, actor=curator)

        # A thermo chain: an edge from the deprecated old record to the new one, which is under review.
        chain_entry = _entry(session)
        old, new = (
            _backed(session, T.thermo, make_thermo_scalar(session, species_entry=chain_entry)) for _ in range(2)
        )
        for thermo in (new, old):
            set_record_review_status(session, record_type=T.thermo, record_id=thermo.id, status=APPROVED, actor=curator)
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

        # A submission, approved, holding a thermo and a kinetics; and a correction of it holding only a thermo.
        subject = _entry(session)
        xo = _backed(session, T.thermo, make_thermo_scalar(session, species_entry=subject))
        ko = _backed(session, T.kinetics, make_kinetics(session, reaction_entry=_reaction_entry(session)))
        earlier = _submission(session, uploader.id, [(T.thermo, xo), (T.kinetics, ko)])
        check_required_records(session, earlier.id, curator)
        approve_submission(session, submission_id=earlier.id, actor=curator)
        xn = _backed(session, T.thermo, make_thermo_scalar(session, species_entry=subject))
        correction = _submission(session, uploader.id, [(T.thermo, xn)], supersedes=earlier.id)

        # A plain pending submission over records that also meet the others.
        pending = _submission(session, uploader.id, [(T.statmech, s2), (T.kinetics, k1)])
        check_required_records(session, pending.id, curator)
        check_required_records(session, correction.id, curator)
        session.commit()
        world.update(
            {
                "s1": s1.id,
                "s2": s2.id,
                "k1": k1.id,
                "kd": kd.id,
                "kd_ref": kd.public_ref,
                "calculation": calculation,
                "thermo_old": old.id,
                "thermo_new": new.id,
                "xo": xo.id,
                "xn": xn.id,
                "ko": ko.id,
                "pending": pending.id,
                "correction": correction.id,
            }
        )
    return world


# ---------------------------------------------------------------------------
# the lockers
# ---------------------------------------------------------------------------


def _actor(session, world, key: str = "curator") -> AppUser:
    return session.get(AppUser, world[key])


def single_approve(session, world) -> None:
    set_record_review_status(
        session, record_type=T.kinetics, record_id=world["k1"], status=APPROVED, actor=_actor(session, world)
    )


def single_deprecate(session, world) -> None:
    set_record_review_status(
        session,
        record_type=T.statmech,
        record_id=world["s1"],
        status=RecordReviewStatus.deprecated,
        actor=_actor(session, world),
    )


def single_withdraw_source(session, world) -> None:
    """Deprecate a calculation an approved statmech rests on: a status change that opens a task."""
    calculation = session.scalar(
        select(StatmechSourceCalculation.calculation_id).where(
            StatmechSourceCalculation.statmech_id == world["s1"],
            StatmechSourceCalculation.role == StatmechCalculationRole.freq,
        )
    )
    set_record_review_status(
        session,
        record_type=T.calculation,
        record_id=calculation,
        status=RecordReviewStatus.deprecated,
        actor=_actor(session, world),
    )


def bulk_approve(session, world) -> None:
    bulk_set_record_review_status(
        session,
        targets=[
            RecordRef(T.thermo, world["thermo_new"]),
            RecordRef(T.kinetics, world["k1"]),
            RecordRef(T.statmech, world["s2"]),
        ],
        status=APPROVED,
        actor=_actor(session, world),
    )


def submission_approve(session, world) -> None:
    approve_submission(session, submission_id=world["pending"], actor=_actor(session, world))


def superseding_submission_approve(session, world) -> None:
    approve_submission(session, submission_id=world["correction"], actor=_actor(session, world))


def recheck(session, world) -> None:
    recheck_records(
        session,
        {
            T.kinetics: [world["k1"], world["ko"]],
            T.thermo: [world["xn"], world["thermo_new"], world["thermo_old"]],
            T.statmech: [world["s1"], world["s2"]],
        },
    )


_LOG = " Entering Gaussian System, Link 0=g16\n Gaussian 16:  ES64L-G16RevC.01 3-Jul-2019\n # hf/sto-3g\n"


@pytest.fixture(autouse=True)
def _stub_store(monkeypatch):
    monkeypatch.setattr(
        "app.services.artifact_persistence.store_artifact",
        lambda content, sha256: f"s3://test-bucket/{sha256[:2]}/{sha256}",
    )


def artifact_upload(session, world) -> None:
    content = base64.b64encode(f"{_LOG}! {uuid.uuid4().hex}\n".encode()).decode()
    persist_artifact_batch(
        session,
        calculation_id=world["calculation"],
        artifacts=[ArtifactIn(kind="output_log", filename="late.log", content_base64=content)],
    )


def record_deletion(session, world) -> None:
    delete_scientific_record(
        session,
        record_type=T.kinetics,
        public_ref=world["kd_ref"],
        reason="sweep",
        actor=_actor(session, world, "admin"),
    )


#: Every code path that locks review rows. A new one is one line here.
LOCKERS: dict[str, Callable] = {
    "single_approve": single_approve,
    "single_deprecate": single_deprecate,
    "single_withdraw_source": single_withdraw_source,
    "bulk_approve": bulk_approve,
    "submission_approve": submission_approve,
    "superseding_submission_approve": superseding_submission_approve,
    "recheck": recheck,
    "artifact_upload": artifact_upload,
    "record_deletion": record_deletion,
}

#: Pairs of lockers in both orders, and each locker against itself.
PAIRS = [*itertools.permutations(LOCKERS, 2), *((name, name) for name in LOCKERS)]
#: A refusal is an answer, not a failure: the second locker finds the first one's work.
_REFUSALS = (RecordReviewConflict, DomainError, RecordDeletionError)


def _takes_a_lock_or_writes(statement: str) -> bool:
    return "FOR UPDATE" in statement.upper() or _writes(statement)


def _writes(statement: str) -> bool:
    return statement.lstrip()[:12].upper().startswith(("UPDATE", "INSERT", "DELETE"))


#: Where the first locker is held while the second one starts: after its first statement that locks or writes, just
#: before it locks review rows (it holds the roots it needs and no row), or just before its first write (it holds every
#: lock it takes before writing).
PAUSES = ("after_first_lock", "before_review_rows", "before_first_write")
#: How long the second locker is given to reach a lock the first one holds.
_WAIT_FOR_LOCK = 0.5


def _run(engine, world, names: tuple[str, ...], pause: str | None = None) -> list[str]:
    """Run the named lockers, each on a connection of its own; return how each ended.

    With ``pause``, the first locker is stopped where it names, the second starts and is given
    :data:`_WAIT_FOR_LOCK` seconds to meet a lock the first holds (it is read from ``pg_stat_activity``), and then the
    first goes on. Two lockers that take their locks in different orders deadlock on every run, not by chance.
    """
    results: dict[int, str] = {}
    first_ident: list[int] = []
    held = threading.Event()
    go = threading.Event()
    pids: dict[int, int] = {}
    finished = [threading.Event() for _ in names]
    counted = [0]

    def run(index: int, name: str) -> None:
        try:
            with Session(engine) as session:
                session.execute(text("SET LOCAL lock_timeout = '30s'"))
                pids[index] = session.scalar(text("SELECT pg_backend_pid()"))
                if index == 0:
                    first_ident.append(threading.get_ident())
                LOCKERS[name](session, world)
                session.commit()
            results[index] = "done"
        except _REFUSALS as exc:
            results[index] = f"refused: {str(exc).split(':')[0]}"
        except Exception as exc:  # the name of the failure is the result
            results[index] = type(getattr(exc, "orig", exc)).__name__ + f": {exc}"[:300]
        finally:
            finished[index].set()
            if index == 0:
                held.set()

    def hold_before_write(conn, cursor, statement, parameters, context, executemany) -> None:
        if first_ident and threading.get_ident() == first_ident[0] and _writes(statement) and not held.is_set():
            held.set()
            go.wait(timeout=20)

    def hold_after_lock(conn, cursor, statement, parameters, context, executemany) -> None:
        if first_ident and threading.get_ident() == first_ident[0] and _takes_a_lock_or_writes(statement):
            counted[0] += 1
            if counted[0] == 1 and not held.is_set():
                held.set()
                go.wait(timeout=20)

    def hold_before_review_rows(conn, cursor, statement, parameters, context, executemany) -> None:
        if (
            first_ident
            and threading.get_ident() == first_ident[0]
            and "FOR UPDATE OF r" in statement
            and not held.is_set()
        ):
            held.set()
            go.wait(timeout=20)

    if pause == "before_first_write":
        event.listen(engine, "before_cursor_execute", hold_before_write)
    elif pause == "before_review_rows":
        event.listen(engine, "before_cursor_execute", hold_before_review_rows)
    elif pause == "after_first_lock":
        event.listen(engine, "after_cursor_execute", hold_after_lock)
    try:
        threads = [threading.Thread(target=run, args=(i, name)) for i, name in enumerate(names)]
        threads[0].start()
        if pause is None:
            for thread in threads[1:]:
                thread.start()
        else:
            held.wait(timeout=20)
            for thread in threads[1:]:
                thread.start()
            with engine.connect() as monitor:
                monitor.execution_options(isolation_level="AUTOCOMMIT")
                deadline = time.monotonic() + _WAIT_FOR_LOCK
                while time.monotonic() < deadline and not all(done.is_set() for done in finished[1:]):
                    waiting = monitor.scalar(
                        text("SELECT bool_or(wait_event_type = 'Lock') FROM pg_stat_activity WHERE pid = ANY(:p)"),
                        {"p": [pids[i] for i in range(1, len(names)) if i in pids]},
                    )
                    if waiting:
                        break
                    time.sleep(0.02)
            go.set()
        for thread in threads:
            thread.join(timeout=120)
        assert not any(thread.is_alive() for thread in threads)
    finally:
        go.set()
        for hook, name in (
            (hold_before_write, "before_cursor_execute"),
            (hold_before_review_rows, "before_cursor_execute"),
            (hold_after_lock, "after_cursor_execute"),
        ):
            if event.contains(engine, name, hook):
                event.remove(engine, name, hook)
    return [results[i] for i in range(len(names))]


@pytest.mark.parametrize("name", list(LOCKERS))
def test_each_locker_does_its_work_alone_on_the_world(scratch_engine, name) -> None:  # noqa: F811
    """The sweep is not vacuous: the world gives every locker something to do."""
    world = build_world(scratch_engine)

    assert _run(scratch_engine, world, (name,)) == ["done"]


@pytest.mark.parametrize("pause", PAUSES)
@pytest.mark.parametrize("first,second", PAIRS, ids=[f"{a}-then-{b}" for a, b in PAIRS])
def test_two_lockers_of_review_rows_do_not_deadlock(scratch_engine, first, second, pause) -> None:  # noqa: F811
    world = build_world(scratch_engine)

    results = _run(scratch_engine, world, (first, second), pause)

    failures = [result for result in results if result != "done" and not result.startswith("refused")]
    assert not failures, results
    assert "done" in results, results
