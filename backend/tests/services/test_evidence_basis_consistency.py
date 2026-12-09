"""The stored-against-derived evidence basis comparison."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import text

from app.db.models.common import (
    CalculationType,
    EvidenceBasis,
    RecordReviewStatus,
    StatmechCalculationRole,
    SubmissionRecordType,
)
from app.services.consistency.evidence_basis import (
    APPROVED_BASIS_LOST,
    NO_REVIEW_ROW,
    STALE,
    BasisDifference,
    compare_evidence_basis,
    restamp_evidence_basis,
)
from app.services.record_review import (
    RecordRef,
    ReviewPolicy,
    apply_review_policy,
    get_record_review,
)
from tests.services.scientific_read._factories import (
    attach_artifact,
    attach_statmech_source_calculation,
    make_calculation,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    set_review,
)
from tests.services.scientific_read._factories import bare as bare_factory

make_statmech = bare_factory(make_statmech)
make_thermo_scalar = bare_factory(make_thermo_scalar)

STATMECH = SubmissionRecordType.statmech


def _statmech(session, entry):
    statmech = make_statmech(session, species_entry=entry)
    calcs = []
    for role, type_ in ((StatmechCalculationRole.sp, CalculationType.sp), (StatmechCalculationRole.freq, CalculationType.freq)):
        calc = make_calculation(session, type=type_, species_entry_id=entry.id, energy=True)
        attach_statmech_source_calculation(session, statmech=statmech, calculation=calc, role=role)
        calcs.append(calc)
    return statmech, calcs


def _deposit(session, statmech) -> None:
    apply_review_policy(session, targets=[RecordRef(STATMECH, statmech.id)], policy=ReviewPolicy(), created_by=None)


def _drop_logs(session, calcs) -> None:
    session.execute(
        text("DELETE FROM calculation_artifact WHERE calculation_id = ANY(:ids)"), {"ids": [calc.id for calc in calcs]}
    )


class _World:
    """Four statmech records, one in each state the comparison tells apart."""

    def __init__(self, session):
        entry = make_species_entry(session, make_species(session))
        self.agreeing, _ = _statmech(session, entry)
        _deposit(session, self.agreeing)
        # Approved on its output logs, which are then taken away.
        self.lost, lost_calcs = _statmech(session, entry)
        set_review(session, record_type=STATMECH, record_id=self.lost.id, status=RecordReviewStatus.approved)
        _drop_logs(session, lost_calcs)
        self.rowless, _ = _statmech(session, entry)
        self.stale, calcs = _statmech(session, entry)
        _deposit(session, self.stale)
        for calc in calcs:
            attach_artifact(session, calculation=calc)
        session.flush()
        self.expected = [
            BasisDifference(
                STATMECH,
                self.lost.id,
                APPROVED_BASIS_LOST,
                EvidenceBasis.calculations_with_outputs,
                EvidenceBasis.calculations,
            ),
            BasisDifference(STATMECH, self.rowless.id, NO_REVIEW_ROW, None, EvidenceBasis.calculations),
            BasisDifference(
                STATMECH,
                self.stale.id,
                STALE,
                EvidenceBasis.calculations,
                EvidenceBasis.calculations_with_outputs,
            ),
        ]


@pytest.mark.parametrize("batch_size", [1, 3, 1000])
def test_rowless_stale_and_approved_records_that_lost_their_basis_are_reported_apart(db_session, batch_size) -> None:
    world = _World(db_session)
    report = compare_evidence_basis(db_session, record_types=[STATMECH], batch_size=batch_size)
    assert report.differences == world.expected
    assert report.counts() == {
        "checked": 4,
        "agreeing": 1,
        NO_REVIEW_ROW: 1,
        STALE: 1,
        APPROVED_BASIS_LOST: 1,
    }


def test_the_comparison_writes_nothing(db_session) -> None:
    world = _World(db_session)
    compare_evidence_basis(db_session)
    db_session.expire_all()
    lost = get_record_review(db_session, record_type=STATMECH, record_id=world.lost.id)
    assert lost.evidence_basis is EvidenceBasis.calculations_with_outputs
    assert lost.status is RecordReviewStatus.approved
    assert get_record_review(db_session, record_type=STATMECH, record_id=world.rowless.id) is None
    stale = get_record_review(db_session, record_type=STATMECH, record_id=world.stale.id)
    assert stale.evidence_basis is EvidenceBasis.calculations


def test_every_product_type_is_read_by_default(db_session) -> None:
    entry = make_species_entry(db_session, make_species(db_session))
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    statmech, _ = _statmech(db_session, entry)
    report = compare_evidence_basis(db_session)
    assert report.differences == [
        BasisDifference(STATMECH, statmech.id, NO_REVIEW_ROW, None, EvidenceBasis.calculations),
        BasisDifference(SubmissionRecordType.thermo, thermo.id, NO_REVIEW_ROW, None, EvidenceBasis.none),
    ]


def test_a_type_without_a_basis_is_refused(db_session) -> None:
    with pytest.raises(ValueError, match="calculation"):
        compare_evidence_basis(db_session, record_types=[SubmissionRecordType.calculation])


def test_a_batch_size_below_one_is_refused(db_session) -> None:
    with pytest.raises(ValueError, match="batch_size"):
        compare_evidence_basis(db_session, batch_size=0)


@pytest.fixture
def cli(db_session, monkeypatch):
    from app.api import deps
    from scripts import check_evidence_basis

    class SessionProxy:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def __getattr__(self, name):
            return getattr(db_session, name)

        def commit(self):
            raise AssertionError("the comparison must not commit")

        def rollback(self):
            pass

    monkeypatch.setattr(deps, "SessionLocal", SessionProxy)
    return check_evidence_basis


def test_cli_passes_on_records_without_a_review_row(db_session, cli, capsys) -> None:
    entry = make_species_entry(db_session, make_species(db_session))
    agreeing, _ = _statmech(db_session, entry)
    _deposit(db_session, agreeing)
    _statmech(db_session, entry)

    assert cli.main(["--record-type", "statmech", "--fail-on-stale", "--list"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["counts"] == {"checked": 2, "agreeing": 1, NO_REVIEW_ROW: 1, STALE: 0, APPROVED_BASIS_LOST: 0}
    assert [row["state"] for row in output["differences"]] == [NO_REVIEW_ROW]


def test_cli_fails_on_an_approved_record_that_lost_its_basis_when_asked(db_session, cli, capsys) -> None:
    entry = make_species_entry(db_session, make_species(db_session))
    lost, calcs = _statmech(db_session, entry)
    set_review(db_session, record_type=STATMECH, record_id=lost.id, status=RecordReviewStatus.approved)
    _drop_logs(db_session, calcs)

    assert cli.main(["--record-type", "statmech"]) == 0
    capsys.readouterr()
    assert cli.main(["--record-type", "statmech", "--fail-on-stale", "--list"]) == 1
    output = json.loads(capsys.readouterr().out)
    assert output["counts"] == {"checked": 1, "agreeing": 0, NO_REVIEW_ROW: 0, STALE: 0, APPROVED_BASIS_LOST: 1}
    assert output["differences"] == [
        {
            "record_type": "statmech",
            "record_id": lost.id,
            "state": APPROVED_BASIS_LOST,
            "stored": "calculations_with_outputs",
            "derived": "calculations",
        }
    ]


@pytest.mark.parametrize("size", ["0", "-5", "many"])
def test_cli_refuses_a_batch_size_below_one(cli, capsys, size) -> None:
    with pytest.raises(SystemExit) as refused:
        cli.main(["--batch-size", size])
    assert refused.value.code == 2
    assert "--batch-size" in capsys.readouterr().err


def test_cli_fails_on_a_stale_stamp_only_when_asked(db_session, cli, capsys) -> None:
    world = _World(db_session)
    assert cli.main(["--record-type", "statmech"]) == 0
    assert "differences" not in json.loads(capsys.readouterr().out)
    assert cli.main(["--record-type", "statmech", "--fail-on-stale", "--list"]) == 1
    listed = json.loads(capsys.readouterr().out)["differences"]
    assert {
        "record_type": "statmech",
        "record_id": world.stale.id,
        "state": STALE,
        "stored": "calculations",
        "derived": "calculations_with_outputs",
    } in listed


# ---------------------------------------------------------------------------
# the repair
# ---------------------------------------------------------------------------


def _basis_events(session, statmech) -> list[dict]:
    review = get_record_review(session, record_type=STATMECH, record_id=statmech.id)
    return list(
        session.execute(
            text(
                "SELECT details_json FROM record_review_event "
                "WHERE record_review_id = :r AND event_kind::text = 'basis_change' ORDER BY id"
            ),
            {"r": review.id},
        ).scalars()
    )


@pytest.mark.parametrize("batch_size", [1, 3, 1000])
def test_the_repair_stamps_stale_rows_leaves_a_lost_approval_and_a_second_run_changes_nothing(
    db_session, batch_size
) -> None:
    world = _World(db_session)
    batches: list[int] = []

    first = restamp_evidence_basis(
        db_session, record_types=[STATMECH], batch_size=batch_size, after_batch=lambda: batches.append(1)
    )

    assert first.as_dict() == {
        "by_record_type": {"statmech": {"rechecked": 3, "changed": 1, NO_REVIEW_ROW: 1, APPROVED_BASIS_LOST: 1}},
        "by_transition": {"statmech": {"calculations->calculations_with_outputs": 1}},
    }
    assert len(batches) == {1: 4, 3: 2, 1000: 1}[batch_size]
    db_session.expire_all()

    def stored(statmech):
        return get_record_review(db_session, record_type=STATMECH, record_id=statmech.id).evidence_basis

    # The approved record that lost its logs keeps its stamp and its status.
    assert stored(world.lost) is EvidenceBasis.calculations_with_outputs
    assert (
        get_record_review(db_session, record_type=STATMECH, record_id=world.lost.id).status
        is RecordReviewStatus.approved
    )
    assert stored(world.stale) is EvidenceBasis.calculations_with_outputs
    assert stored(world.agreeing) is EvidenceBasis.calculations
    assert get_record_review(db_session, record_type=STATMECH, record_id=world.rowless.id) is None
    assert _basis_events(db_session, world.lost) == []
    assert _basis_events(db_session, world.agreeing) == []
    assert _basis_events(db_session, world.stale) == [
        {"from_basis": "calculations", "to_basis": "calculations_with_outputs"}
    ]
    assert compare_evidence_basis(db_session, record_types=[STATMECH]).counts() == {
        "checked": 4,
        "agreeing": 2,
        NO_REVIEW_ROW: 1,
        STALE: 0,
        APPROVED_BASIS_LOST: 1,
    }

    second = restamp_evidence_basis(db_session, record_types=[STATMECH], batch_size=batch_size)

    assert second.as_dict() == {
        "by_record_type": {"statmech": {"rechecked": 3, "changed": 0, NO_REVIEW_ROW: 1, APPROVED_BASIS_LOST: 1}},
        "by_transition": {},
    }
    assert _basis_events(db_session, world.stale) == [
        {"from_basis": "calculations", "to_basis": "calculations_with_outputs"}
    ]


def test_the_repair_refuses_a_type_without_a_basis_and_a_batch_below_one(db_session) -> None:
    with pytest.raises(ValueError, match="calculation"):
        restamp_evidence_basis(db_session, record_types=[SubmissionRecordType.calculation])
    with pytest.raises(ValueError, match="batch_size"):
        restamp_evidence_basis(db_session, batch_size=0)


@pytest.fixture
def stamping_cli(db_session, monkeypatch):
    from app.api import deps
    from scripts import check_evidence_basis

    commits: list[int] = []

    class SessionProxy:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def __getattr__(self, name):
            return getattr(db_session, name)

        def commit(self):
            db_session.flush()
            commits.append(1)

        def rollback(self):
            pass

    monkeypatch.setattr(deps, "SessionLocal", SessionProxy)
    return check_evidence_basis, commits


def test_cli_without_stamp_writes_nothing_and_prints_counts_only(db_session, cli, capsys) -> None:
    world = _World(db_session)

    assert cli.main(["--record-type", "statmech"]) == 0

    assert json.loads(capsys.readouterr().out) == {
        "counts": {"checked": 4, "agreeing": 1, NO_REVIEW_ROW: 1, STALE: 1, APPROVED_BASIS_LOST: 1}
    }
    db_session.expire_all()
    stale = get_record_review(db_session, record_type=STATMECH, record_id=world.stale.id)
    assert stale.evidence_basis is EvidenceBasis.calculations


def test_cli_stamp_repairs_commits_each_batch_and_prints_what_moved(db_session, stamping_cli, capsys) -> None:
    cli, commits = stamping_cli
    world = _World(db_session)

    # The approved record that lost its logs is not repaired, so the run still fails when asked to.
    assert cli.main(["--record-type", "statmech", "--stamp", "--batch-size", "3", "--fail-on-stale"]) == 1

    assert json.loads(capsys.readouterr().out) == {
        "counts": {"checked": 4, "agreeing": 2, NO_REVIEW_ROW: 1, STALE: 0, APPROVED_BASIS_LOST: 1},
        "stamp": {
            "by_record_type": {"statmech": {"rechecked": 3, "changed": 1, NO_REVIEW_ROW: 1, APPROVED_BASIS_LOST: 1}},
            "by_transition": {"statmech": {"calculations->calculations_with_outputs": 1}},
        },
    }
    assert len(commits) == 2
    db_session.expire_all()
    stale = get_record_review(db_session, record_type=STATMECH, record_id=world.stale.id)
    assert stale.evidence_basis is EvidenceBasis.calculations_with_outputs

    assert cli.main(["--record-type", "statmech", "--stamp"]) == 0
    assert json.loads(capsys.readouterr().out)["stamp"] == {
        "by_record_type": {"statmech": {"rechecked": 3, "changed": 0, NO_REVIEW_ROW: 1, APPROVED_BASIS_LOST: 1}},
        "by_transition": {},
    }
