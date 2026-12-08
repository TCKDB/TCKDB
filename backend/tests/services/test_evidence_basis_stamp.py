"""``apply_review_policy`` stamps the evidence basis of the product records it is given."""

from __future__ import annotations

from datetime import datetime

import pytest

from app.db.models.common import (
    CalculationType,
    EvidenceBasis,
    StatmechCalculationRole,
    SubmissionRecordType,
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
    make_transport,
)
from tests.services.scientific_read._factories import bare as bare_factory

make_statmech = bare_factory(make_statmech)
make_thermo_scalar = bare_factory(make_thermo_scalar)
make_transport = bare_factory(make_transport)


def _apply(session, *targets: RecordRef, policy: ReviewPolicy | None = ReviewPolicy()):
    return apply_review_policy(session, targets=targets, policy=policy, created_by=None)


def _review(session, record_type, record):
    return get_record_review(session, record_type=record_type, record_id=record.id)


def _backed_statmech(session, entry, *, logged: bool):
    statmech = make_statmech(session, species_entry=entry)
    calcs = []
    for role, type_ in ((StatmechCalculationRole.sp, CalculationType.sp), (StatmechCalculationRole.freq, CalculationType.freq)):
        calc = make_calculation(session, type=type_, species_entry_id=entry.id, energy=True)
        if logged:
            attach_artifact(session, calculation=calc)
        attach_statmech_source_calculation(session, statmech=statmech, calculation=calc, role=role)
        calcs.append(calc)
    return statmech, calcs


def test_product_targets_are_stamped_and_other_targets_are_not(db_session) -> None:
    entry = make_species_entry(db_session, make_species(db_session))
    logged, calcs = _backed_statmech(db_session, entry, logged=True)
    unlogged, _ = _backed_statmech(db_session, entry, logged=False)
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    transport = make_transport(db_session, species_entry=entry)

    _apply(
        db_session,
        RecordRef(SubmissionRecordType.species_entry, entry.id),
        RecordRef(SubmissionRecordType.calculation, calcs[0].id),
        RecordRef(SubmissionRecordType.statmech, logged.id),
        RecordRef(SubmissionRecordType.statmech, unlogged.id),
        RecordRef(SubmissionRecordType.thermo, thermo.id),
        RecordRef(SubmissionRecordType.transport, transport.id),
    )

    stored = {
        "logged": _review(db_session, SubmissionRecordType.statmech, logged),
        "unlogged": _review(db_session, SubmissionRecordType.statmech, unlogged),
        "thermo": _review(db_session, SubmissionRecordType.thermo, thermo),
        "transport": _review(db_session, SubmissionRecordType.transport, transport),
    }
    assert {name: review.evidence_basis for name, review in stored.items()} == {
        "logged": EvidenceBasis.calculations_with_outputs,
        "unlogged": EvidenceBasis.calculations,
        "thermo": EvidenceBasis.none,
        "transport": EvidenceBasis.none,
    }
    assert all(isinstance(review.basis_checked_at, datetime) for review in stored.values())
    for record_type, record in (
        (SubmissionRecordType.species_entry, entry),
        (SubmissionRecordType.calculation, calcs[0]),
    ):
        review = _review(db_session, record_type, record)
        assert review.evidence_basis is None
        assert review.basis_checked_at is None


def test_the_stamp_is_in_the_database_row(db_session) -> None:
    entry = make_species_entry(db_session, make_species(db_session))
    statmech, _ = _backed_statmech(db_session, entry, logged=False)
    _apply(db_session, RecordRef(SubmissionRecordType.statmech, statmech.id))
    db_session.expire_all()
    review = _review(db_session, SubmissionRecordType.statmech, statmech)
    assert review.evidence_basis is EvidenceBasis.calculations


def test_every_derivation_moves_the_checked_time(db_session) -> None:
    entry = make_species_entry(db_session, make_species(db_session))
    statmech, calcs = _backed_statmech(db_session, entry, logged=False)
    target = RecordRef(SubmissionRecordType.statmech, statmech.id)

    _apply(db_session, target)
    review = _review(db_session, SubmissionRecordType.statmech, statmech)
    first_checked = review.basis_checked_at

    _apply(db_session, target)
    second_checked = review.basis_checked_at
    assert review.evidence_basis is EvidenceBasis.calculations
    assert second_checked > first_checked

    for calc in calcs:
        attach_artifact(db_session, calculation=calc)
    _apply(db_session, target)
    assert review.evidence_basis is EvidenceBasis.calculations_with_outputs
    assert review.basis_checked_at > second_checked


def test_no_policy_writes_no_review_row_and_no_stamp(db_session) -> None:
    entry = make_species_entry(db_session, make_species(db_session))
    statmech, _ = _backed_statmech(db_session, entry, logged=True)
    assert _apply(db_session, RecordRef(SubmissionRecordType.statmech, statmech.id), policy=None) == []
    assert _review(db_session, SubmissionRecordType.statmech, statmech) is None


def test_a_derivation_failure_fails_the_deposit(db_session, monkeypatch) -> None:
    entry = make_species_entry(db_session, make_species(db_session))
    statmech, _ = _backed_statmech(db_session, entry, logged=True)

    def broken(session, record_type, ids):
        raise RuntimeError("derivation failed")

    monkeypatch.setattr("app.services.record_review.derive_evidence", broken)
    with pytest.raises(RuntimeError, match="derivation failed"):
        _apply(db_session, RecordRef(SubmissionRecordType.statmech, statmech.id))
