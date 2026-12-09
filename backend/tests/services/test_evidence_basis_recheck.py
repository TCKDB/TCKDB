"""The stored evidence basis is derived again when a row it rests on changes."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from sqlalchemy import event, select, text

from app.api.errors import RecordReviewConflict
from app.db.models.app_user import AppUser
from app.db.models.calculation import CalculationArtifact, CalculationSPResult
from app.db.models.common import (
    AppUserRole,
    ArtifactKind,
    CalculationType,
    CompositeAssembly,
    EvidenceBasis,
    RecordReviewStatus,
    StatmechCalculationRole,
    SubmissionRecordType,
    ThermoCalculationRole,
    ThermoTargetKind,
)
from app.schemas.fragments.artifact import ArtifactIn
from app.services import artifact_persistence, evidence_basis
from app.services.artifact_persistence import persist_artifact, persist_artifact_batch
from app.services.consistency.evidence_basis import compare_evidence_basis
from app.services.evidence_basis_recheck import (
    dependents_of_calculations,
    dependents_of_record,
    lock_dependents_of_calculations,
    recheck_dependents_of_calculations,
    recheck_dependents_of_observations,
    recheck_records,
)
from app.services.record_deletion import RecordDeletionError, delete_scientific_record
from app.services.record_review import (
    RecordRef,
    ReviewPolicy,
    apply_review_policy,
    bulk_ensure_record_reviews,
    ensure_record_review,
    get_record_review,
    set_record_review_status,
)
from tests.services.scientific_read._factories import (
    attach_artifact,
    attach_statmech_source_calculation,
    attach_thermo_source_calculation,
    attach_transport_source_calculation,
    make_calculation,
    make_statmech,
    make_thermo_scalar,
    make_transport,
)
from tests.services.scientific_read._factories import bare as bare_factory
from tests.services.test_evidence_basis import (
    NO_LOG,
    NO_RESULT,
    STATED,
    _basin,
    _calc,
    _complete,
    _composite,
    _entry,
    _fit,
    _full,
    _on_channel,
    _Reaction,
    _Solve,
)

make_statmech = bare_factory(make_statmech)
make_thermo_scalar = bare_factory(make_thermo_scalar)
make_transport = bare_factory(make_transport)

T = SubmissionRecordType
WITH_OUTPUTS = EvidenceBasis.calculations_with_outputs
CALCULATIONS = EvidenceBasis.calculations

_LOG = b" Entering Gaussian System, Link 0=g16\n Gaussian 16:  ES64L-G16RevC.01 3-Jul-2019\n # hf/sto-3g\n"
_MOLPRO_LOG = (Path(__file__).resolve().parent.parent / "fixtures" / "molpro" / "ch4_closed_shell" / "input.out").read_bytes()
_USERS = iter(range(1, 10_000))


@pytest.fixture(autouse=True)
def _stub_store(monkeypatch):
    monkeypatch.setattr(
        "app.services.artifact_persistence.store_artifact",
        lambda content, sha256: f"s3://test-bucket/{sha256[:2]}/{sha256}",
    )


def _artifact(kind: str = "output_log") -> ArtifactIn:
    filename = {"output_log": "late.log", "input": "late.gjf"}[kind]
    return ArtifactIn(kind=kind, filename=filename, content_base64=base64.b64encode(_LOG).decode())


def _user(session, role: AppUserRole) -> AppUser:
    user = AppUser(username=f"basis-recheck-{role.value}-{next(_USERS)}", role=role)
    session.add(user)
    session.flush()
    return user


def _deposit(session, *targets: tuple[SubmissionRecordType, int]) -> None:
    apply_review_policy(
        session,
        targets=[RecordRef(kind, record_id) for kind, record_id in targets],
        policy=ReviewPolicy(),
        created_by=None,
    )


def _stored(session, record_type, record_id) -> EvidenceBasis | None:
    session.expire_all()
    return get_record_review(session, record_type=record_type, record_id=record_id).evidence_basis


def _events(session, record_type, record_id) -> list[tuple]:
    review = get_record_review(session, record_type=record_type, record_id=record_id)
    return [
        tuple(row)
        for row in session.execute(
            text(
                "SELECT event_kind::text, from_status::text, to_status::text, details_json "
                "FROM record_review_event WHERE record_review_id = :r ORDER BY id"
            ),
            {"r": review.id},
        )
    ]


def _stale(session) -> list:
    return compare_evidence_basis(session).of_state("stale")


def _calculations(session, table: str, column: str, record_column: str, record_id: int) -> list[int]:
    return list(
        session.scalars(
            text(
                f"SELECT {column} FROM {table} WHERE {record_column} = :id AND {column} IS NOT NULL ORDER BY {column}"
            ),
            {"id": record_id},
        )
    )


class _Statmech:
    """A statmech record with an unlogged energy and frequency job, and a thermo record that names it."""

    def __init__(self, session, *, sp_energy=STATED, lot=None):
        self.entry = _entry(session)
        self.statmech = make_statmech(session, species_entry=self.entry)
        self.sp = _calc(
            session, logged=False, type=CalculationType.sp, entry=self.entry, energy=sp_energy, lot=lot
        )
        self.freq = make_calculation(session, type=CalculationType.freq, species_entry_id=self.entry.id)
        attach_statmech_source_calculation(
            session, statmech=self.statmech, calculation=self.sp, role=StatmechCalculationRole.sp
        )
        attach_statmech_source_calculation(
            session, statmech=self.statmech, calculation=self.freq, role=StatmechCalculationRole.freq
        )
        self.thermo = make_thermo_scalar(
            session,
            species_entry=self.entry,
            statmech_id=self.statmech.id,
            thermodynamic_target_kind=ThermoTargetKind.equilibrium_ensemble,
        )
        _deposit(session, (T.statmech, self.statmech.id), (T.thermo, self.thermo.id))


# ---------------------------------------------------------------------------
# dependents
# ---------------------------------------------------------------------------


def test_dependents_of_a_statmech_calculation_are_the_statmech_and_the_thermo_naming_it(db_session) -> None:
    world = _Statmech(db_session)
    stranger = _Statmech(db_session)

    assert dict(dependents_of_calculations(db_session, [world.sp.id])) == {
        T.statmech: {world.statmech.id},
        T.thermo: {world.thermo.id},
    }
    assert dict(dependents_of_calculations(db_session, [world.sp.id, stranger.freq.id])) == {
        T.statmech: {world.statmech.id, stranger.statmech.id},
        T.thermo: {world.thermo.id, stranger.thermo.id},
    }
    assert dict(dependents_of_calculations(db_session, [])) == {}


def test_dependents_of_a_composite_input_are_the_records_citing_the_composite(db_session) -> None:
    entry = _entry(db_session)
    composite = _composite(db_session, entry, assembly=CompositeAssembly.assembled, logged=NO_LOG, inputs=(NO_LOG,))
    statmech = make_statmech(db_session, species_entry=entry)
    attach_statmech_source_calculation(
        db_session, statmech=statmech, calculation=composite, role=StatmechCalculationRole.composite
    )
    (input_id,) = _calculations(
        db_session, "calc_composite_input", "input_calculation_id", "calculation_id", composite.id
    )

    assert dict(dependents_of_calculations(db_session, [input_id])) == {T.statmech: {statmech.id}}


def test_dependents_of_solve_sources_are_the_solve_and_the_kinetics_of_its_fit(db_session) -> None:
    world = _Solve(db_session)
    solve = world.build(_complete(), unlogged=_Solve.COMPLETE)
    kinetics = _on_channel(db_session, world).kinetics([], network_kinetics_id=_fit(db_session, world).id)
    own = _Reaction(db_session).kinetics(_full(unlogged="freq"))
    transport = make_transport(db_session, species_entry=world.well_entry)
    transport_calc = make_calculation(db_session, type=CalculationType.sp, species_entry_id=world.well_entry.id)
    attach_transport_source_calculation(db_session, transport=transport, calculation=transport_calc)

    expected = {T.network_solve: {solve.id}, T.kinetics: {kinetics.id}}
    for table, column in (
        ("network_solve_state_energy", "source_calculation_id"),
        ("network_solve_state_energy_source", "calculation_id"),
        ("network_solve_channel_barrier", "source_calculation_id"),
        ("network_solve_source_calculation", "calculation_id"),
    ):
        calculation_ids = _calculations(db_session, table, column, "solve_id", solve.id)
        assert calculation_ids, table
        for calculation_id in calculation_ids:
            assert dict(dependents_of_calculations(db_session, [calculation_id])) == expected, table
    (own_calc, *_) = _calculations(db_session, "kinetics_source_calculation", "calculation_id", "kinetics_id", own.id)
    assert dict(dependents_of_calculations(db_session, [own_calc])) == {T.kinetics: {own.id}}
    assert dict(dependents_of_calculations(db_session, [transport_calc.id])) == {T.transport: {transport.id}}


def test_dependents_of_a_record_follow_the_record_links(db_session) -> None:
    world = _Solve(db_session)
    solve = world.build(_complete(), unlogged=_Solve.COMPLETE)
    kinetics = _on_channel(db_session, world).kinetics([], network_kinetics_id=_fit(db_session, world).id)
    species = _Statmech(db_session)

    def found(record_type, record_id):
        return dict(dependents_of_record(db_session, record_type, record_id))

    assert found(T.network, world.network.id) == {T.network_solve: {solve.id}, T.kinetics: {kinetics.id}}
    assert found(T.network_solve, solve.id) == {T.kinetics: {kinetics.id}}
    assert found(T.statmech, species.statmech.id) == {T.thermo: {species.thermo.id}}
    assert found(T.calculation, species.freq.id) == {T.statmech: {species.statmech.id}, T.thermo: {species.thermo.id}}
    assert found(T.thermo, species.thermo.id) == {}
    assert found(T.kinetics, kinetics.id) == {}


@pytest.mark.parametrize("dependents", [1, 40])
def test_the_dependents_lookup_runs_a_fixed_number_of_statements(db_session, dependents) -> None:
    entry = _entry(db_session)
    calc = make_calculation(db_session, type=CalculationType.sp, species_entry_id=entry.id)
    for _ in range(dependents):
        statmech = make_statmech(db_session, species_entry=entry)
        attach_statmech_source_calculation(
            db_session, statmech=statmech, calculation=calc, role=StatmechCalculationRole.sp
        )
        make_thermo_scalar(db_session, species_entry=entry, statmech_id=statmech.id)

    statements: list[str] = []
    connection = db_session.connection()

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(connection, "before_cursor_execute", record)
    try:
        found = dependents_of_calculations(db_session, [calc.id])
    finally:
        event.remove(connection, "before_cursor_execute", record)

    assert {kind: len(ids) for kind, ids in found.items()} == {T.statmech: dependents, T.thermo: dependents}
    # The composites, the citing rows, the thermo records of the statmech records; and no lock.
    assert len(statements) == 3
    assert not [statement for statement in statements if "FOR UPDATE" in statement]


@pytest.mark.parametrize("dependents", [1, 40])
def test_the_locking_lookup_runs_a_fixed_number_of_statements(db_session, dependents) -> None:
    entry = _entry(db_session)
    calc = make_calculation(db_session, type=CalculationType.sp, species_entry_id=entry.id)
    for _ in range(dependents):
        statmech = make_statmech(db_session, species_entry=entry)
        attach_statmech_source_calculation(
            db_session, statmech=statmech, calculation=calc, role=StatmechCalculationRole.sp
        )
        make_thermo_scalar(db_session, species_entry=entry, statmech_id=statmech.id)

    statements: list[str] = []
    connection = db_session.connection()

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(" ".join(statement.split()))

    event.listen(connection, "before_cursor_execute", record)
    try:
        found = lock_dependents_of_calculations(db_session, [calc.id])
    finally:
        event.remove(connection, "before_cursor_execute", record)

    assert {kind: len(ids) for kind, ids in found.items()} == {T.statmech: dependents, T.thermo: dependents}
    locked = [
        statement.split(" FROM ", 1)[1].split()[0] for statement in statements if statement.endswith("FOR UPDATE")
    ]
    # One statement per table, by table name, whatever the number of dependents.
    assert locked == ["calculation", "statmech", "thermo"]
    # A walk with its lock-row selects, the three locks, a second walk, and the savepoint and its release.
    assert len(statements) == 13


def test_a_walk_that_finds_more_after_the_locks_starts_again_with_the_larger_set(db_session, monkeypatch) -> None:
    from app.services import evidence_basis_recheck as module

    entry = _entry(db_session)
    calc = make_calculation(db_session, type=CalculationType.sp, species_entry_id=entry.id)
    statmech = make_statmech(db_session, species_entry=entry)
    attach_statmech_source_calculation(db_session, statmech=statmech, calculation=calc, role=StatmechCalculationRole.sp)
    real = module._walk
    calls: list[set | None] = []

    def growing(session, calculation_ids, rows):
        found = real(session, calculation_ids, rows)
        calls.append(None if rows is None else set(rows))
        if rows is not None and len(calls) == 2:
            rows.add(("statmech", statmech.id + 10_000))
        return found

    monkeypatch.setattr(module, "_walk", growing)

    found = lock_dependents_of_calculations(db_session, [calc.id])

    assert dict(found) == {T.statmech: {statmech.id}}
    # Walk and verify, then the larger set is locked and verified again.
    assert len(calls) == 4


def test_a_walk_that_never_settles_is_refused_for_the_caller_to_retry(db_session, monkeypatch) -> None:
    from app.services import evidence_basis_recheck as module

    entry = _entry(db_session)
    calc = make_calculation(db_session, type=CalculationType.sp, species_entry_id=entry.id)
    counter = iter(range(10_000_000, 20_000_000))

    def never(session, calculation_ids, rows):
        if rows is not None:
            rows.add(("statmech", next(counter)))
        return {}

    monkeypatch.setattr(module, "_walk", never)

    with pytest.raises(module.DependentsChanged):
        lock_dependents_of_calculations(db_session, [calc.id])


# ---------------------------------------------------------------------------
# attaching an output log
# ---------------------------------------------------------------------------


def test_a_log_on_each_calculation_raises_the_statmech_and_the_thermo_naming_it(db_session) -> None:
    world = _Statmech(db_session)
    assert _stored(db_session, T.statmech, world.statmech.id) is CALCULATIONS
    assert _stored(db_session, T.thermo, world.thermo.id) is CALCULATIONS

    persist_artifact_batch(db_session, calculation_id=world.sp.id, artifacts=[_artifact()])
    assert _stored(db_session, T.statmech, world.statmech.id) is CALCULATIONS
    assert _stale(db_session) == []

    persist_artifact(db_session, calculation_id=world.freq.id, artifact_in=_artifact())
    assert _stored(db_session, T.statmech, world.statmech.id) is WITH_OUTPUTS
    assert _stored(db_session, T.thermo, world.thermo.id) is WITH_OUTPUTS
    change = ("basis_change", None, None, {"from_basis": "calculations", "to_basis": "calculations_with_outputs"})
    assert _events(db_session, T.statmech, world.statmech.id) == [("created", None, "not_reviewed", None), change]
    assert _events(db_session, T.thermo, world.thermo.id) == [("created", None, "not_reviewed", None), change]
    assert _stale(db_session) == []


def test_an_energy_filled_from_an_attached_log_is_restamped(db_session) -> None:
    from app.services.sp_energy_extraction import try_reconcile_sp_energy_from_output_upload
    from tests.services.scientific_read._factories import make_lot

    lot = make_lot(db_session, method="CCSD(T)-F12", basis="cc-pVTZ-F12")
    world = _Statmech(db_session, sp_energy=NO_RESULT, lot=lot)
    attach_artifact(db_session, calculation=world.freq)
    assert _stored(db_session, T.statmech, world.statmech.id) is EvidenceBasis.partial_calculations

    log = ArtifactIn(
        kind="output_log", filename="sp.out", content_base64=base64.b64encode(_MOLPRO_LOG).decode()
    )
    persist_artifact_batch(db_session, calculation_id=world.sp.id, artifacts=[log])
    try_reconcile_sp_energy_from_output_upload(db_session, world.sp, log)

    assert _stored(db_session, T.statmech, world.statmech.id) is WITH_OUTPUTS
    assert _stored(db_session, T.thermo, world.thermo.id) is WITH_OUTPUTS
    assert _stale(db_session) == []


def test_a_batch_with_an_input_deck_first_and_an_output_log_second_rechecks(db_session) -> None:
    world = _Statmech(db_session)
    attach_artifact(db_session, calculation=world.freq)

    persist_artifact_batch(db_session, calculation_id=world.sp.id, artifacts=[_artifact("input"), _artifact()])

    assert _stored(db_session, T.statmech, world.statmech.id) is WITH_OUTPUTS
    assert _stored(db_session, T.thermo, world.thermo.id) is WITH_OUTPUTS
    assert _stale(db_session) == []


def _unreviewed_statmech(session):
    entry = _entry(session)
    statmech = make_statmech(session, species_entry=entry)
    for kind, role in (
        (CalculationType.sp, StatmechCalculationRole.sp),
        (CalculationType.freq, StatmechCalculationRole.freq),
    ):
        calculation = _calc(session, logged=False, type=kind, entry=entry)
        attach_statmech_source_calculation(session, statmech=statmech, calculation=calculation, role=role)
    assert get_record_review(session, record_type=T.statmech, record_id=statmech.id) is None
    return statmech


def test_approving_a_record_with_no_review_row_stamps_its_basis_and_is_judged_on_it(db_session) -> None:
    statmech = _unreviewed_statmech(db_session)
    curator = _user(db_session, AppUserRole.curator)

    with pytest.raises(RecordReviewConflict) as refused:
        set_record_review_status(
            db_session, record_type=T.statmech, record_id=statmech.id, status=RecordReviewStatus.approved, actor=curator
        )

    assert str(refused.value) == (
        "reference_record_not_approvable: only a record backed by calculations with output files for every "
        "required role can be approved; this record can still be rejected or deprecated."
    )
    assert refused.value.context == {
        "record_type": "statmech",
        "record_ref": statmech.public_ref,
        "evidence_basis": "calculations",
    }
    review = get_record_review(db_session, record_type=T.statmech, record_id=statmech.id)
    assert review.status is RecordReviewStatus.not_reviewed
    assert review.evidence_basis is CALCULATIONS
    assert review.basis_checked_at is not None

    # Rows written under the record since its stamp are read at approval.
    for calculation_id in _calculations(
        db_session, "statmech_source_calculation", "calculation_id", "statmech_id", statmech.id
    ):
        db_session.execute(
            text(
                "INSERT INTO calculation_artifact (calculation_id, kind, uri, sha256, bytes, filename) "
                "VALUES (:c, 'output_log', 's3://bucket/job.log', :h, 1, 'job.log')"
            ),
            {"c": calculation_id, "h": f"{calculation_id:064x}"},
        )
    set_record_review_status(
        db_session, record_type=T.statmech, record_id=statmech.id, status=RecordReviewStatus.approved, actor=curator
    )

    db_session.expire_all()
    review = get_record_review(db_session, record_type=T.statmech, record_id=statmech.id)
    assert review.status is RecordReviewStatus.approved
    assert review.evidence_basis is WITH_OUTPUTS
    assert _events(db_session, T.statmech, statmech.id) == [
        ("created", None, "not_reviewed", None),
        ("basis_change", None, None, {"from_basis": "calculations", "to_basis": "calculations_with_outputs"}),
        ("status_change", "not_reviewed", "approved", None),
    ]
    assert _stale(db_session) == []


def test_ensuring_a_review_row_stamps_its_basis_and_writes_no_basis_event(db_session) -> None:
    statmech = _unreviewed_statmech(db_session)

    review = ensure_record_review(db_session, record_type=T.statmech, record_id=statmech.id)
    (bulk,) = bulk_ensure_record_reviews(
        db_session, targets=[RecordRef(T.statmech, _unreviewed_statmech(db_session).id)]
    )

    assert review.evidence_basis is CALCULATIONS
    assert bulk.evidence_basis is CALCULATIONS
    assert _events(db_session, T.statmech, statmech.id) == [("created", None, "not_reviewed", None)]


def test_an_artifact_of_another_kind_derives_nothing(db_session, monkeypatch) -> None:
    world = _Statmech(db_session)
    monkeypatch.setattr(
        artifact_persistence,
        "recheck_dependents_of_calculations",
        lambda *args, **kwargs: pytest.fail("an input deck is not read by any derivation"),
    )
    persist_artifact_batch(db_session, calculation_id=world.sp.id, artifacts=[_artifact("input")])
    persist_artifact(db_session, calculation_id=world.freq.id, artifact_in=_artifact("input"))

    assert _stored(db_session, T.statmech, world.statmech.id) is CALCULATIONS


def test_a_log_on_a_composite_input_raises_the_record_citing_the_composite(db_session) -> None:
    entry = _entry(db_session)
    composite = _composite(db_session, entry, assembly=CompositeAssembly.assembled, logged=NO_LOG, inputs=(NO_LOG,))
    freq = make_calculation(db_session, type=CalculationType.freq, species_entry_id=entry.id)
    attach_artifact(db_session, calculation=freq)
    statmech = make_statmech(db_session, species_entry=entry)
    attach_statmech_source_calculation(
        db_session, statmech=statmech, calculation=composite, role=StatmechCalculationRole.composite
    )
    attach_statmech_source_calculation(
        db_session, statmech=statmech, calculation=freq, role=StatmechCalculationRole.freq
    )
    _deposit(db_session, (T.statmech, statmech.id))
    assert _stored(db_session, T.statmech, statmech.id) is CALCULATIONS
    (input_id,) = _calculations(
        db_session, "calc_composite_input", "input_calculation_id", "calculation_id", composite.id
    )

    persist_artifact_batch(db_session, calculation_id=input_id, artifacts=[_artifact()])

    assert _stored(db_session, T.statmech, statmech.id) is WITH_OUTPUTS


def test_logs_on_every_source_raise_a_solve_and_the_kinetics_inheriting_its_fit(db_session) -> None:
    world = _Solve(db_session)
    solve = world.build(_complete(), unlogged=_Solve.COMPLETE)
    kinetics = _on_channel(db_session, world).kinetics([], network_kinetics_id=_fit(db_session, world).id)
    own = _Reaction(db_session).kinetics([(role, owner, NO_LOG) for role, owner, _ in _full()])
    transport = make_transport(db_session, species_entry=world.well_entry)
    transport_calc = make_calculation(db_session, type=CalculationType.sp, species_entry_id=world.well_entry.id)
    attach_transport_source_calculation(db_session, transport=transport, calculation=transport_calc)
    records = [
        (T.network_solve, solve.id),
        (T.kinetics, kinetics.id),
        (T.kinetics, own.id),
        (T.transport, transport.id),
    ]
    _deposit(db_session, *records)
    assert [_stored(db_session, *record) for record in records] == [CALCULATIONS] * 4

    unlogged = list(
        db_session.scalars(
            text(
                "SELECT c.id FROM calculation c WHERE NOT EXISTS "
                "(SELECT 1 FROM calculation_artifact a WHERE a.calculation_id = c.id) ORDER BY c.id"
            )
        )
    )
    assert len(unlogged) == 12
    for calculation_id in unlogged:
        persist_artifact(db_session, calculation_id=calculation_id, artifact_in=_artifact())
        assert _stale(db_session) == []

    assert [_stored(db_session, *record) for record in records] == [WITH_OUTPUTS] * 4
    change = ("basis_change", None, None, {"from_basis": "calculations", "to_basis": "calculations_with_outputs"})
    for record in records:
        assert _events(db_session, *record) == [("created", None, "not_reviewed", None), change], record


# ---------------------------------------------------------------------------
# approved records, lowering, failure
# ---------------------------------------------------------------------------


def test_an_approved_record_is_derived_again_and_keeps_its_status(db_session) -> None:
    world = _Statmech(db_session)
    curator = _user(db_session, AppUserRole.curator)
    for calc in (world.sp, world.freq):
        persist_artifact_batch(db_session, calculation_id=calc.id, artifacts=[_artifact()])
    for record in ((T.statmech, world.statmech.id), (T.thermo, world.thermo.id)):
        set_record_review_status(
            db_session, record_type=record[0], record_id=record[1], status=RecordReviewStatus.approved, actor=curator
        )
    approved = get_record_review(db_session, record_type=T.statmech, record_id=world.statmech.id)
    first_approved_at, reviewed_at, checked_at = (
        approved.first_approved_at,
        approved.reviewed_at,
        approved.basis_checked_at,
    )
    assert first_approved_at is not None
    row_before = db_session.execute(
        text("SELECT to_jsonb(s) FROM statmech s WHERE id = :i"), {"i": world.statmech.id}
    ).scalar_one()
    events = [
        ("created", None, "not_reviewed", None),
        ("basis_change", None, None, {"from_basis": "calculations", "to_basis": "calculations_with_outputs"}),
        ("status_change", "not_reviewed", "approved", None),
    ]
    assert _events(db_session, T.statmech, world.statmech.id) == events

    # A recheck that finds the top basis again keeps the status and writes no event.
    persist_artifact_batch(db_session, calculation_id=world.sp.id, artifacts=[_artifact()])

    for record_type, record_id in ((T.statmech, world.statmech.id), (T.thermo, world.thermo.id)):
        db_session.expire_all()
        review = get_record_review(db_session, record_type=record_type, record_id=record_id)
        assert review.evidence_basis is WITH_OUTPUTS
        assert review.status is RecordReviewStatus.approved
    review = get_record_review(db_session, record_type=T.statmech, record_id=world.statmech.id)
    assert (review.first_approved_at, review.reviewed_at) == (first_approved_at, reviewed_at)
    assert review.basis_checked_at > checked_at
    checked_at = review.basis_checked_at
    assert _events(db_session, T.statmech, world.statmech.id) == events
    assert (
        db_session.execute(
            text("SELECT to_jsonb(s) FROM statmech s WHERE id = :i"), {"i": world.statmech.id}
        ).scalar_one()
        == row_before
    )

    # A recheck that would take the basis away is refused and writes nothing.
    db_session.execute(text("DELETE FROM calculation_artifact WHERE calculation_id = :c"), {"c": world.freq.id})
    with pytest.raises(RecordReviewConflict) as refused:
        recheck_dependents_of_calculations(db_session, [world.freq.id])

    assert str(refused.value) == (
        "approved_record_basis_lost: this change would leave an approved record without calculations and "
        "output files for every required role; move the record out of approved first."
    )
    assert refused.value.context == {
        "records": [
            {"record_type": "statmech", "record_ref": world.statmech.public_ref, "evidence_basis": "calculations"},
            {"record_type": "thermo", "record_ref": world.thermo.public_ref, "evidence_basis": "calculations"},
        ]
    }
    db_session.expire_all()
    for record_type, record_id in ((T.statmech, world.statmech.id), (T.thermo, world.thermo.id)):
        review = get_record_review(db_session, record_type=record_type, record_id=record_id)
        assert review.evidence_basis is WITH_OUTPUTS
        assert review.status is RecordReviewStatus.approved
    review = get_record_review(db_session, record_type=T.statmech, record_id=world.statmech.id)
    assert review.basis_checked_at == checked_at
    assert _events(db_session, T.statmech, world.statmech.id) == events


def test_an_approved_row_stored_below_the_top_basis_is_stamped_and_not_refused(db_session) -> None:
    """The row an earlier revision's data step meets, before the approval check exists: nothing is lost."""
    world = _Statmech(db_session)
    curator = _user(db_session, AppUserRole.curator)
    ensure_record_review(db_session, record_type=T.statmech, record_id=world.statmech.id)
    db_session.execute(text("ALTER TABLE record_review DROP CONSTRAINT ck_record_review_approved_has_approvable_basis"))
    db_session.execute(
        text(
            "UPDATE record_review SET status = 'approved', evidence_basis = 'none', reviewed_by = :u, "
            "reviewed_at = now() WHERE record_type = 'statmech' AND record_id = :i"
        ),
        {"u": curator.id, "i": world.statmech.id},
    )
    db_session.expire_all()

    recheck_records(db_session, {T.statmech: [world.statmech.id]})

    db_session.expire_all()
    review = get_record_review(db_session, record_type=T.statmech, record_id=world.statmech.id)
    assert review.evidence_basis is CALCULATIONS
    assert review.status is RecordReviewStatus.approved
    assert _events(db_session, T.statmech, world.statmech.id)[-1] == (
        "basis_change",
        None,
        None,
        {"from_basis": "none", "to_basis": "calculations"},
    )


def test_a_record_out_of_approved_is_lowered_by_a_recheck(db_session) -> None:
    world = _Statmech(db_session)
    curator = _user(db_session, AppUserRole.curator)
    for calc in (world.sp, world.freq):
        persist_artifact_batch(db_session, calculation_id=calc.id, artifacts=[_artifact()])
    for status in (RecordReviewStatus.approved, RecordReviewStatus.under_review):
        set_record_review_status(
            db_session, record_type=T.statmech, record_id=world.statmech.id, status=status, actor=curator
        )

    db_session.execute(text("DELETE FROM calculation_artifact WHERE calculation_id = :c"), {"c": world.freq.id})
    recheck_dependents_of_calculations(db_session, [world.freq.id])

    db_session.expire_all()
    review = get_record_review(db_session, record_type=T.statmech, record_id=world.statmech.id)
    assert review.evidence_basis is CALCULATIONS
    assert review.status is RecordReviewStatus.under_review
    assert _events(db_session, T.statmech, world.statmech.id)[-1] == (
        "basis_change",
        None,
        None,
        {"from_basis": "calculations_with_outputs", "to_basis": "calculations"},
    )
    # It cannot go back to approved on what is left.
    with pytest.raises(RecordReviewConflict, match="^reference_record_not_approvable: "):
        set_record_review_status(
            db_session,
            record_type=T.statmech,
            record_id=world.statmech.id,
            status=RecordReviewStatus.approved,
            actor=curator,
        )


def test_a_recheck_that_changes_nothing_moves_the_time_and_writes_no_event(db_session) -> None:
    world = _Statmech(db_session)
    before = get_record_review(db_session, record_type=T.statmech, record_id=world.statmech.id).basis_checked_at

    assert recheck_records(db_session, {T.statmech: [world.statmech.id, world.statmech.id + 10_000_000]}) == []

    db_session.expire_all()
    review = get_record_review(db_session, record_type=T.statmech, record_id=world.statmech.id)
    assert review.evidence_basis is CALCULATIONS
    assert review.basis_checked_at >= before
    assert _events(db_session, T.statmech, world.statmech.id) == [("created", None, "not_reviewed", None)]


def test_a_recheck_locks_the_calculation_the_statmech_followed_through_and_the_review_rows(db_session) -> None:
    world = _Statmech(db_session)
    statements: list[str] = []
    connection = db_session.connection()

    def record(conn, cursor, statement, parameters, context, executemany):
        statements.append(" ".join(statement.split()))

    event.listen(connection, "before_cursor_execute", record)
    try:
        recheck_dependents_of_calculations(db_session, [world.sp.id])
    finally:
        event.remove(connection, "before_cursor_execute", record)

    locked = [
        statement.split(" FROM ", 1)[1].split()[0]
        for statement in statements
        if statement.endswith(("FOR UPDATE", "FOR UPDATE OF r"))
    ]
    # The calculation, the statmech and the thermo records, by table name; then the same roots again as the review rows are
    # locked, then the review rows.
    assert locked == ["calculation", "statmech", "thermo", "statmech", "thermo", "record_review"]


def test_a_record_without_a_review_row_is_left_alone(db_session) -> None:
    entry = _entry(db_session)
    statmech = make_statmech(db_session, species_entry=entry)
    calc = make_calculation(db_session, type=CalculationType.sp, species_entry_id=entry.id)
    attach_statmech_source_calculation(db_session, statmech=statmech, calculation=calc, role=StatmechCalculationRole.sp)

    persist_artifact_batch(db_session, calculation_id=calc.id, artifacts=[_artifact()])

    assert get_record_review(db_session, record_type=T.statmech, record_id=statmech.id) is None


@pytest.mark.parametrize("persist", ["batch", "single"])
def test_a_failed_derivation_fails_the_attach(db_session, monkeypatch, persist) -> None:
    world = _Statmech(db_session)

    def refuse(*args, **kwargs):
        raise RuntimeError("derivation failed")

    monkeypatch.setattr(evidence_basis, "derive_basis", refuse)
    savepoint = db_session.begin_nested()
    with pytest.raises(RuntimeError, match="derivation failed"):
        if persist == "batch":
            persist_artifact_batch(db_session, calculation_id=world.sp.id, artifacts=[_artifact()])
        else:
            persist_artifact(db_session, calculation_id=world.sp.id, artifact_in=_artifact())
    savepoint.rollback()

    assert db_session.scalars(select(CalculationArtifact.id)).all() == []
    assert _stored(db_session, T.statmech, world.statmech.id) is CALCULATIONS


# ---------------------------------------------------------------------------
# deletion
# ---------------------------------------------------------------------------


def _approve(session, curator, record_type, record_id) -> None:
    set_record_review_status(
        session, record_type=record_type, record_id=record_id, status=RecordReviewStatus.approved, actor=curator
    )


def _delete(session, admin, record_type, record) -> None:
    delete_scientific_record(
        session, record_type=record_type, public_ref=record.public_ref, reason="withdrawn by its depositor", actor=admin
    )


def test_deposit_attach_and_delete_sequences_leave_no_stale_basis(db_session) -> None:
    world = _Statmech(db_session)
    other = _Statmech(db_session)
    curator, admin = _user(db_session, AppUserRole.curator), _user(db_session, AppUserRole.admin)
    for calc in (world.sp, world.freq, other.sp):
        _deposit(db_session, (T.calculation, calc.id))
        persist_artifact_batch(db_session, calculation_id=calc.id, artifacts=[_artifact()])
        assert _stale(db_session) == []
    assert _stored(db_session, T.thermo, world.thermo.id) is WITH_OUTPUTS
    assert _stored(db_session, T.thermo, other.thermo.id) is CALCULATIONS
    for record_type, record in (
        (T.calculation, world.sp),
        (T.calculation, world.freq),
        (T.statmech, world.statmech),
        (T.thermo, world.thermo),
    ):
        _approve(db_session, curator, record_type, record.id)

    # A calculation a record cites, and a statmech a thermo names, stay: the citing record is deleted first.
    for record_type, record in ((T.calculation, world.freq), (T.statmech, world.statmech)):
        with pytest.raises(RecordDeletionError) as refused:
            _delete(db_session, admin, record_type, record)
        assert refused.value.code == "record_deletion_cited"
    assert _stored(db_session, T.thermo, world.thermo.id) is WITH_OUTPUTS
    assert _stale(db_session) == []

    for record_type, record in (
        (T.thermo, world.thermo),
        (T.statmech, world.statmech),
        (T.calculation, world.freq),
        (T.calculation, world.sp),
    ):
        _delete(db_session, admin, record_type, record)
        assert _stale(db_session) == []

    report = compare_evidence_basis(db_session)
    assert report.counts() == {
        "checked": 2,
        "agreeing": 2,
        "no_review_row": 0,
        "stale": 0,
        "approved_basis_lost": 0,
    }
    assert _stored(db_session, T.statmech, other.statmech.id) is CALCULATIONS


def test_a_deletion_stamps_again_the_records_that_read_the_deleted_one(db_session, monkeypatch) -> None:
    """With the citation that refuses it taken away, deleting a statmech lowers the thermo that names it."""
    from app.services import record_deletion

    world = _Statmech(db_session)
    curator, admin = _user(db_session, AppUserRole.curator), _user(db_session, AppUserRole.admin)
    for calc in (world.sp, world.freq):
        attach_artifact(db_session, calculation=calc)
    recheck_dependents_of_calculations(db_session, [world.sp.id, world.freq.id])
    assert _stored(db_session, T.thermo, world.thermo.id) is WITH_OUTPUTS
    _approve(db_session, curator, T.statmech, world.statmech.id)
    monkeypatch.setattr(
        record_deletion,
        "CITATIONS",
        tuple(c for c in record_deletion.CITATIONS if (c.table, c.column) != ("thermo", "statmech_id")),
    )
    db_session.execute(text("UPDATE thermo SET statmech_id = NULL WHERE id = :t"), {"t": world.thermo.id})
    seen: list[dict] = []
    real = record_deletion.dependents_of_record

    def with_the_thermo(session, record_type, record_id):
        found = real(session, record_type, record_id)
        found[T.thermo].add(world.thermo.id)
        seen.append(dict(found))
        return found

    monkeypatch.setattr(record_deletion, "dependents_of_record", with_the_thermo)

    _delete(db_session, admin, T.statmech, world.statmech)

    assert seen == [{T.thermo: {world.thermo.id}}]
    assert _stored(db_session, T.thermo, world.thermo.id) is EvidenceBasis.none
    assert _events(db_session, T.thermo, world.thermo.id)[-1] == (
        "basis_change",
        None,
        None,
        {"from_basis": "calculations_with_outputs", "to_basis": "none"},
    )
    assert _stale(db_session) == []


def test_only_an_output_log_is_a_kind_the_derivation_reads() -> None:
    assert evidence_basis.BASIS_ARTIFACT_KINDS == frozenset({ArtifactKind.output_log})


# ---------------------------------------------------------------------------
# moving an observation to another conformer group
# ---------------------------------------------------------------------------


class _TwoBasins:
    """A thermo record whose energy is of one conformer group and whose frequencies are of another."""

    def __init__(self, session):
        self.entry = _entry(session)
        (self.group_a, self.obs_a), (self.group_b, self.obs_b) = _basin(session, self.entry), _basin(session, self.entry)
        self.thermo = make_thermo_scalar(
            session, species_entry=self.entry, thermodynamic_target_kind=ThermoTargetKind.equilibrium_ensemble
        )
        for type_, observation, role in (
            (CalculationType.sp, self.obs_a, ThermoCalculationRole.sp),
            (CalculationType.freq, self.obs_b, ThermoCalculationRole.freq),
        ):
            attach_thermo_source_calculation(
                session,
                thermo=self.thermo,
                calculation=_calc(session, logged=True, type=type_, entry=self.entry, observation=observation),
                role=role,
            )
        _deposit(session, (T.thermo, self.thermo.id))

    def move_b_into_a(self, session) -> None:
        session.execute(
            text("UPDATE conformer_observation SET conformer_group_id = :a WHERE id = :o"),
            {"a": self.group_a.id, "o": self.obs_b.id},
        )


def test_moving_an_observation_into_the_group_of_the_other_completes_a_record(db_session) -> None:
    world = _TwoBasins(db_session)
    assert _stored(db_session, T.thermo, world.thermo.id) is EvidenceBasis.partial_calculations

    world.move_b_into_a(db_session)
    changed = recheck_dependents_of_observations(db_session, [world.obs_b.id])

    assert [row.record_id for row in changed] == [world.thermo.id]
    assert _stored(db_session, T.thermo, world.thermo.id) is WITH_OUTPUTS
    assert _stale(db_session) == []


def test_an_observation_that_no_calculation_belongs_to_derives_nothing(db_session, monkeypatch) -> None:
    world = _TwoBasins(db_session)
    monkeypatch.setattr(evidence_basis, "derive_basis", lambda *a, **k: pytest.fail("derived"))
    assert recheck_dependents_of_observations(db_session, []) == []
    unused = _basin(db_session, world.entry)[1]
    assert recheck_dependents_of_observations(db_session, [unused.id]) == []


def test_an_approved_record_is_not_refused_when_an_observation_move_would_lower_its_basis(db_session) -> None:
    world = _TwoBasins(db_session)
    world.move_b_into_a(db_session)
    recheck_dependents_of_observations(db_session, [world.obs_b.id])
    curator = _user(db_session, AppUserRole.curator)
    set_record_review_status(
        db_session, record_type=T.thermo, record_id=world.thermo.id, status=RecordReviewStatus.approved, actor=curator
    )
    # The observation goes back to its own group: the record would rest on two conformers again.
    db_session.execute(
        text("UPDATE conformer_observation SET conformer_group_id = :b WHERE id = :o"),
        {"b": world.group_b.id, "o": world.obs_b.id},
    )

    assert recheck_dependents_of_observations(db_session, [world.obs_b.id]) == []

    review = get_record_review(db_session, record_type=T.thermo, record_id=world.thermo.id)
    assert (review.status, review.evidence_basis) == (RecordReviewStatus.approved, WITH_OUTPUTS)


def test_an_energy_that_names_a_second_conformer_is_stored_and_the_approval_kept(db_session) -> None:
    from app.services.sp_energy_extraction import try_reconcile_sp_energy_from_output_upload
    from tests.services.scientific_read._factories import make_lot

    world = _TwoBasins(db_session)
    world.move_b_into_a(db_session)
    recheck_dependents_of_observations(db_session, [world.obs_b.id])
    other = _basin(db_session, world.entry)[1]
    lot = make_lot(db_session, method="CCSD(T)-F12", basis="cc-pVTZ-F12")
    sp = _calc(db_session, logged=False, type=CalculationType.sp, entry=world.entry, energy=NO_RESULT, lot=lot,
               observation=other)
    attach_thermo_source_calculation(db_session, thermo=world.thermo, calculation=sp, role=ThermoCalculationRole.sp)
    curator = _user(db_session, AppUserRole.curator)
    set_record_review_status(
        db_session, record_type=T.thermo, record_id=world.thermo.id, status=RecordReviewStatus.approved, actor=curator
    )

    log = ArtifactIn(
        kind="output_log", filename="sp.out", content_base64=base64.b64encode(_MOLPRO_LOG).decode()
    )
    persist_artifact_batch(db_session, calculation_id=sp.id, artifacts=[log])
    assert try_reconcile_sp_energy_from_output_upload(db_session, sp, log) is not None

    db_session.expire_all()
    assert db_session.get(CalculationSPResult, sp.id).electronic_energy_hartree is not None
    review = get_record_review(db_session, record_type=T.thermo, record_id=world.thermo.id)
    assert (review.status, review.evidence_basis) == (RecordReviewStatus.approved, WITH_OUTPUTS)


def test_merging_conformer_groups_inline_derives_again_the_records_of_the_moved_observations(db_session) -> None:
    from app.services.conformer_resolution import _merge_inline

    world = _TwoBasins(db_session)
    assert _stored(db_session, T.thermo, world.thermo.id) is EvidenceBasis.partial_calculations

    _merge_inline(db_session, world.group_a.id, [world.group_b.id], scheme_id=None)

    assert _stored(db_session, T.thermo, world.thermo.id) is WITH_OUTPUTS
    assert _stale(db_session) == []
