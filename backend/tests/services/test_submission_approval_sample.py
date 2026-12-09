"""Which records a whole-submission approval requires checked: the rule, the sample, and the flag they share with the queue."""

from __future__ import annotations

import math
from datetime import datetime

import pytest
from sqlalchemy import text
from tckdb_schemas.upload_warning import UploadWarning

from app.db.models.app_user import AppUser
from app.db.models.common import (
    ApprovalSampleReason,
    ApprovalSampleRule,
    AppUserRole,
    RecordReviewEventKind,
    ScientificCheckOutcome,
    SubmissionKind,
    SubmissionRecordType,
)
from app.db.models.record_machine_review import RecordMachineReviewRow
from app.db.models.record_review import RecordReviewEvent
from app.services.deposit_warnings import insert_record_warning
from app.services.evidence_basis import stamp_evidence_basis
from app.services.machine_review.query import SCIENTIFIC_CHECK_PROVIDER
from app.services.record_review import ensure_record_review, get_record_review, mark_record_checked
from app.services.review_queue_signals import RecordKey, flagged_among
from app.services.review_row_locks import lock_reviews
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
from tests.services.scientific_read._factories import bare as bare_factory
from tests.services.scientific_read._factories import make_species, make_species_entry, make_thermo_scalar

make_thermo_scalar = bare_factory(make_thermo_scalar)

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


def test_a_flag_below_the_threshold_still_requires_every_record_and_keeps_its_reason() -> None:
    candidates = _candidates(10, flagged=2)

    _, chosen = choose_required("sub_a", candidates)

    assert len(chosen) == 10
    assert _reasons(chosen) == {c.record_ref: Reason.flagged if c.flagged else Reason.full_review for c in candidates}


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


OLD = datetime(2000, 1, 1)
LATER = datetime(2999, 1, 1)


def _warn(session, submission, record_type, record_id, uploader) -> None:
    assert insert_record_warning(
        session,
        submission_id=submission.id,
        record_type=record_type,
        record_id=record_id,
        warning=UploadWarning.from_code(
            field="species[*]",
            code="level_of_theory_disagrees_with_artifact",
            context={"component": "method", "software": "molpro", "observed_in": "output_log",
                     "depositor_supplied": {"declared_value": "a", "observed_value": "b"}},
        ),
        written_by=uploader.id,
    )


def _finding(session, record_type, record_id) -> None:
    session.add(RecordMachineReviewRow(
        record_type=record_type, record_id=record_id, status="machine_screened_pass", findings_json=[],
        model="gibbs_self_consistency", provider=SCIENTIFIC_CHECK_PROVIDER, context_hash="0" * 64,
        context_schema_version=1, prompt_name="gibbs_self_consistency", prompt_version=1,
        rubric_name="gibbs_self_consistency", rubric_version=1, reviewed_at=datetime(2026, 1, 1),
        check_outcome=ScientificCheckOutcome.finding, check_code="gibbs_point_identity_broken",
    ))
    session.flush()


def _checked_at(session, record_type, record_id, curator, when: datetime) -> None:
    """A ``checked`` event stamped ``when``, as one written at that time would be."""
    review = get_record_review(session, record_type=record_type, record_id=record_id)
    session.add(RecordReviewEvent(
        record_review_id=review.id, event_kind=RecordReviewEventKind.checked, actor_user_id=curator.id, created_at=when,
    ))
    session.flush()


def _curator(session) -> AppUser:
    curator = AppUser(username="sample-curator", role=AppUserRole.curator)
    session.add(curator)
    session.flush()
    return curator


def _thermo_in(session, submission, *, gap: bool = False):
    entry = make_species_entry(session, make_species(session))
    thermo = make_thermo_scalar(session, species_entry=entry, thermodynamic_target_kind=None) if gap else (
        make_thermo_scalar(session, species_entry=entry)
    )
    ensure_record_review(session, record_type=T.thermo, record_id=thermo.id, submission_id=submission.id)
    link_record(session, submission=submission, record_type=T.thermo, record_id=thermo.id)
    session.flush()
    return thermo


def _unchecked(session, submission) -> set[tuple[str, str]]:
    return {(r.record_ref, r.reason.value) for r in approval_sample(session, submission).unchecked}


def test_a_check_older_than_a_warning_does_not_count_for_a_flagged_record(db_session) -> None:
    submission, species, uploader = _submission_of(db_session, 3)
    curator = _curator(db_session)
    for item in species:
        _checked_at(db_session, T.species, item.id, curator, OLD)
    assert _unchecked(db_session, submission) == set()

    _warn(db_session, submission, T.species, species[1].id, uploader)

    assert _unchecked(db_session, submission) == {(species[1].public_ref, "flagged")}
    _checked_at(db_session, T.species, species[1].id, curator, LATER)
    assert _unchecked(db_session, submission) == set()


def test_a_check_older_than_a_finding_does_not_count_for_a_flagged_record(db_session) -> None:
    submission, _, _ = _submission_of(db_session, 1)
    curator = _curator(db_session)
    thermo = _thermo_in(db_session, submission)
    _checked_at(db_session, T.thermo, thermo.id, curator, OLD)
    assert (thermo.public_ref, "full_review") not in _unchecked(db_session, submission)

    _finding(db_session, T.thermo, thermo.id)

    assert (thermo.public_ref, "flagged") in _unchecked(db_session, submission)
    _checked_at(db_session, T.thermo, thermo.id, curator, LATER)
    assert (thermo.public_ref, "flagged") not in _unchecked(db_session, submission)


def test_a_check_older_than_an_evidence_gap_does_not_count_for_a_flagged_record(db_session) -> None:
    submission, _, _ = _submission_of(db_session, 1)
    curator = _curator(db_session)
    thermo = _thermo_in(db_session, submission, gap=True)
    assert get_record_review(db_session, record_type=T.thermo, record_id=thermo.id).evidence_gaps
    db_session.execute(
        text("UPDATE record_review SET gaps_changed_at = :t WHERE record_type = 'thermo' AND record_id = :i"),
        {"t": datetime(2020, 6, 1), "i": thermo.id},
    )
    db_session.expire_all()

    _checked_at(db_session, T.thermo, thermo.id, curator, datetime(2020, 1, 1))
    assert (thermo.public_ref, "flagged") in _unchecked(db_session, submission)

    _checked_at(db_session, T.thermo, thermo.id, curator, datetime(2021, 1, 1))
    assert (thermo.public_ref, "flagged") not in _unchecked(db_session, submission)


@pytest.mark.parametrize(("count", "rule"), [(3, ApprovalSampleRule.full_review), (25, ApprovalSampleRule.flagged_and_sample)])
def test_an_old_check_still_counts_for_an_unflagged_record(db_session, count, rule) -> None:
    submission, _, _ = _submission_of(db_session, count)
    curator = _curator(db_session)
    sample = approval_sample(db_session, submission)
    assert sample.rule is rule
    for record in sample.required:
        _checked_at(db_session, record.record_type, record.record_id, curator, OLD)

    assert _unchecked(db_session, submission) == set()


def test_below_the_threshold_a_flagged_record_keeps_its_reason_and_no_sample_is_drawn(db_session) -> None:
    submission, species, uploader = _submission_of(db_session, 4)
    _warn(db_session, submission, T.species, species[2].id, uploader)

    sample = approval_sample(db_session, submission)

    assert sample.rule is ApprovalSampleRule.full_review
    assert {r.record_ref: r.reason for r in sample.required} == {
        s.public_ref: Reason.flagged if s is species[2] else Reason.full_review for s in species
    }
    assert (sample.flagged_count, sample.unflagged_count, sample.sample_size) == (1, 3, 0)


def test_at_the_threshold_the_sample_size_is_the_formula_output(db_session) -> None:
    submission, _, _ = _submission_of(db_session, 20)

    assert approval_sample(db_session, submission).sample_size == 5


def test_a_finding_flags_a_record_of_a_large_submission(db_session) -> None:
    submission, _, _ = _submission_of(db_session, 1)
    things = [_thermo_in(db_session, submission) for _ in range(20)]
    _finding(db_session, T.thermo, things[4].id)

    sample = approval_sample(db_session, submission)

    assert sample.rule is ApprovalSampleRule.flagged_and_sample
    assert (sample.reviewable_count, sample.flagged_count) == (21, 1)
    assert [(r.record_ref, r.reason) for r in sample.required[:1]] == [(things[4].public_ref, Reason.flagged)]
    assert [r.reason for r in sample.required[1:]] == [Reason.sampled] * 5


def test_a_check_after_a_gap_stays_valid_across_a_restamp_and_goes_stale_when_the_gaps_change(db_session) -> None:
    submission, _, _ = _submission_of(db_session, 1)
    curator = _curator(db_session)
    thermo = _thermo_in(db_session, submission, gap=True)
    review = get_record_review(db_session, record_type=T.thermo, record_id=thermo.id)
    named = review.gaps_changed_at
    assert review.evidence_gaps and named is not None
    mark_record_checked(db_session, record_type=T.thermo, record_id=thermo.id, actor=curator)
    assert (thermo.public_ref, "flagged") not in _unchecked(db_session, submission)

    stamp_evidence_basis(db_session, lock_reviews(db_session, [(T.thermo, thermo.id)]))
    db_session.refresh(review)

    assert review.gaps_changed_at == named
    assert (thermo.public_ref, "flagged") not in _unchecked(db_session, submission)

    db_session.execute(
        text("UPDATE record_review SET evidence_gaps = ARRAY[]::text[] WHERE id = :i"), {"i": review.id}
    )
    db_session.refresh(review)
    stamp_evidence_basis(db_session, lock_reviews(db_session, [(T.thermo, thermo.id)]))
    db_session.refresh(review)

    assert review.gaps_changed_at > named
    assert (thermo.public_ref, "flagged") in _unchecked(db_session, submission)
