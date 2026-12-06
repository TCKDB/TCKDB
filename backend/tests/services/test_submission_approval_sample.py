"""Which records a whole-submission approval requires checked: the rule, the sample, and the flag they share with the queue."""

from __future__ import annotations

import math

import pytest
from sqlalchemy import text
from tckdb_schemas.upload_warning import UploadWarning

from app.db.models.app_user import AppUser
from app.db.models.common import (
    ApprovalSampleReason,
    ApprovalSampleRule,
    AppUserRole,
    SubmissionKind,
    SubmissionRecordType,
)
from app.services.deposit_warnings import insert_record_warning
from app.services.record_review import ensure_record_review
from app.services.review_queue_signals import RecordKey, flagged_among
from app.services.submission import create_submission, link_record
from app.services.submission_approval_sample import (
    FULL_REVIEW_BELOW,
    SAMPLE_FLOOR,
    Candidate,
    approval_sample,
    choose_required,
    order_key,
    sample_size,
)
from tests.services.scientific_read._factories import make_species, make_species_entry, make_thermo_scalar

T = SubmissionRecordType
Reason = ApprovalSampleReason


def _candidates(count: int, *, flagged: int = 0, prefix: str = "sp") -> list[Candidate]:
    return [
        Candidate(T.species, index + 1, f"{prefix}_{index:04d}", flagged=index < flagged) for index in range(count)
    ]


def _reasons(chosen) -> dict[str, Reason]:
    return {candidate.record_ref: reason for candidate, reason in chosen}


@pytest.mark.parametrize(
    ("unflagged", "expected"),
    [(0, 0), (1, 1), (3, 3), (5, 5), (19, 5), (20, 5), (25, 5), (26, 6), (100, 10), (101, 11), (400, 20)],
)
def test_sample_size_formula_at_boundaries(unflagged, expected) -> None:
    assert sample_size(unflagged) == expected
    assert expected == min(unflagged, max(SAMPLE_FLOOR, math.ceil(math.sqrt(unflagged))))


def test_the_rule_switches_between_19_and_20_records() -> None:
    rule, chosen = choose_required("sub_a", _candidates(19))
    assert rule is ApprovalSampleRule.full_review
    assert len(chosen) == 19
    assert set(_reasons(chosen).values()) == {Reason.full_review}

    rule, chosen = choose_required("sub_a", _candidates(FULL_REVIEW_BELOW))
    assert rule is ApprovalSampleRule.flagged_and_sample
    assert len(chosen) == 5
    assert set(_reasons(chosen).values()) == {Reason.sampled}


def test_a_flagged_record_is_always_required_and_the_sample_comes_from_the_rest() -> None:
    candidates = _candidates(25, flagged=3)

    rule, chosen = choose_required("sub_a", candidates)

    reasons = _reasons(chosen)
    assert rule is ApprovalSampleRule.flagged_and_sample
    assert list(reasons.values()).count(Reason.flagged) == 3
    assert list(reasons.values()).count(Reason.sampled) == sample_size(22) == 5
    assert {ref for ref, reason in reasons.items() if reason is Reason.flagged} == {c.record_ref for c in candidates[:3]}
    assert [reason for _, reason in chosen] == [Reason.flagged] * 3 + [Reason.sampled] * 5


def test_nothing_is_flagged_below_the_threshold_still_requires_every_record() -> None:
    _, chosen = choose_required("sub_a", _candidates(10, flagged=2))
    assert len(chosen) == 10
    assert set(_reasons(chosen).values()) == {Reason.full_review}


@pytest.mark.parametrize(("count", "expected"), [(100, 10), (400, 20)])
def test_sample_over_synthetic_keys_for_100_and_400(count, expected) -> None:
    candidates = _candidates(count)

    _, chosen = choose_required("sub_a", candidates)
    _, shuffled = choose_required("sub_a", list(reversed(candidates)))

    assert len(chosen) == expected
    assert [c.record_ref for c, _ in chosen] == [c.record_ref for c, _ in shuffled]


def test_same_ref_same_sample_and_different_ref_different_sample() -> None:
    candidates = _candidates(100)

    first = [c.record_ref for c, _ in choose_required("sub_one", candidates)[1]]
    again = [c.record_ref for c, _ in choose_required("sub_one", candidates)[1]]
    other = [c.record_ref for c, _ in choose_required("sub_two", candidates)[1]]

    assert first == again
    assert set(first) != set(other)


def test_the_order_key_is_a_stable_hash_of_the_ref_the_type_and_the_record_key() -> None:
    assert order_key("sub_a", T.species, "sp_1") == order_key("sub_a", T.species, "sp_1")
    assert len({order_key("sub_a", T.species, "sp_1"), order_key("sub_b", T.species, "sp_1"),
                order_key("sub_a", T.thermo, "sp_1"), order_key("sub_a", T.species, "sp_2")}) == 4
    assert len(order_key("sub_a", T.species, "sp_1")) == 64


def test_a_record_without_a_public_ref_is_keyed_by_its_id() -> None:
    assert Candidate(T.applied_energy_correction, 41, None, flagged=False).record_key == "#41"
    assert Candidate(T.species, 41, "sp_x", flagged=False).record_key == "sp_x"


def _submission_of(session, count: int):
    uploader = AppUser(username="sample-uploader", role=AppUserRole.user)
    session.add(uploader)
    session.flush()
    submission = create_submission(session, created_by=uploader.id, submission_kind=SubmissionKind.thermo, title="s")
    session.flush()
    species = [make_species(session) for _ in range(count)]
    for item in species:
        ensure_record_review(session, record_type=T.species, record_id=item.id, submission_id=submission.id)
        link_record(session, submission=submission, record_type=T.species, record_id=item.id)
    session.flush()
    return submission, species, uploader


@pytest.mark.parametrize(("count", "rule", "required"), [
    (19, ApprovalSampleRule.full_review, 19),
    (20, ApprovalSampleRule.flagged_and_sample, 5),
    (25, ApprovalSampleRule.flagged_and_sample, 5),
])
def test_db_population_19_20_25(db_session, count, rule, required) -> None:
    submission, _, _ = _submission_of(db_session, count)

    sample = approval_sample(db_session, submission)

    assert (sample.rule, len(sample.required), sample.reviewable_count) == (rule, required, count)
    assert (sample.flagged_count, sample.unflagged_count) == (0, count)
    assert (sample.seed_basis, sample.recorded) == (submission.public_ref, False)
    assert all(record.record_ref and not record.checked for record in sample.required)
    again = approval_sample(db_session, submission)
    assert [r.record_ref for r in again.required] == [r.record_ref for r in sample.required]


def test_flag_matches_the_stored_signals(db_session) -> None:
    submission, species, uploader = _submission_of(db_session, 3)
    entry = make_species_entry(db_session, species[0])
    thermo = make_thermo_scalar(db_session, species_entry=entry)
    ensure_record_review(db_session, record_type=T.thermo, record_id=thermo.id)
    db_session.execute(
        text("UPDATE record_review SET evidence_gaps = ARRAY['thermo_target_not_stated'] "
             "WHERE record_type = 'thermo' AND record_id = :i"),
        {"i": thermo.id},
    )
    insert_record_warning(
        db_session,
        submission_id=submission.id,
        record_type=T.species,
        record_id=species[1].id,
        warning=UploadWarning.from_code(
            field="species[*]", code="level_of_theory_disagrees_with_artifact",
            context={"component": "method", "software": "molpro", "observed_in": "output_log",
                     "depositor_supplied": {"declared_value": "a", "observed_value": "b"}},
        ),
        written_by=uploader.id,
    )
    db_session.expire_all()
    keys: list[RecordKey] = [(T.species, s.id) for s in species] + [(T.thermo, thermo.id)]

    assert flagged_among(db_session, keys) == {(T.species, species[1].id), (T.thermo, thermo.id)}
