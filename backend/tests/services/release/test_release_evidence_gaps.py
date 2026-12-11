"""A release recommends only a record that states what approval needs."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.api.errors import RecordReviewConflict
from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from app.services.record_review import ensure_record_review, set_record_review_status
from app.services.release.curation import ReleaseCurationError, add_selection, publish_release, supersede_selection
from tests.services.release._attest import deposit_and_attest
from tests.services.scientific_read._backing import approve_required_sources, back_with_outputs
from tests.services.scientific_read._factories import make_thermo_scalar

T = SubmissionRecordType


def _approved_gapped_thermo(session, species_entry, curator):
    """An approval from before the gap check: approved in the review row, with no thermodynamic target."""
    thermo = make_thermo_scalar(session, species_entry=species_entry, h298_kj_mol=-9.0, s298_j_mol_k=9.0)
    back_with_outputs(session, T.thermo, thermo.id)
    session.execute(text("UPDATE thermo SET thermodynamic_target_kind = NULL WHERE id = :i"), {"i": thermo.id})
    review = ensure_record_review(session, record_type=T.thermo, record_id=thermo.id)
    session.execute(text("UPDATE record_review SET evidence_gaps = ARRAY['thermo_target_not_stated'] WHERE id = :r"), {"r": review.id})
    session.execute(
        text(
            "UPDATE record_review SET status = 'approved', reviewed_by = :u, reviewed_at = now(), "
            "first_approved_at = now() WHERE id = :r"
        ),
        {"u": curator.id, "r": review.id},
    )
    session.expire_all()
    deposit_and_attest(session, depositor=curator, records=[(T.thermo, thermo.id)])
    return thermo


def _select(session, release, curator, thermo, species_entry):
    return add_selection(
        session,
        release=release,
        record_type=T.thermo,
        record_id=thermo.id,
        subject_type=T.species_entry,
        subject_id=species_entry.id,
        rationale="Selected for the release.",
        selected_by=curator.id,
    )


def test_selecting_an_approved_record_with_a_gap_is_refused(db_session, draft_release, curator, species_entry) -> None:
    gapped = _approved_gapped_thermo(db_session, species_entry, curator)

    with pytest.raises(ReleaseCurationError, match="record_has_evidence_gaps") as refused:
        _select(db_session, draft_release, curator, gapped, species_entry)

    assert "thermo_target_not_stated" in str(refused.value)


def test_selecting_a_record_without_a_gap_is_unchanged(db_session, draft_release, curator, species_entry, thermo_candidates) -> None:
    selection = _select(db_session, draft_release, curator, thermo_candidates[0], species_entry)

    assert selection.record_id == thermo_candidates[0].id


def test_superseding_with_a_gapped_record_is_refused(
    db_session, draft_release, curator, species_entry, thermo_candidates
) -> None:
    original = _select(db_session, draft_release, curator, thermo_candidates[0], species_entry)
    gapped = _approved_gapped_thermo(db_session, species_entry, curator)

    with pytest.raises(ReleaseCurationError, match="record_has_evidence_gaps"):
        supersede_selection(
            db_session,
            superseded=original,
            record_id=gapped.id,
            rationale="A better value.",
            selected_by=curator.id,
        )


def test_publishing_refuses_a_standing_selection_that_has_a_gap(
    db_session, draft_release, curator, species_entry, thermo_candidates
) -> None:
    chosen = thermo_candidates[0]
    _select(db_session, draft_release, curator, chosen, species_entry)
    review = ensure_record_review(db_session, record_type=T.thermo, record_id=chosen.id)
    assert review.status is RecordReviewStatus.approved
    # An approval from before the gap check: the target is cleared under the accepted-science guard.
    db_session.execute(text("SET LOCAL session_replication_role = replica"))
    db_session.execute(text("UPDATE thermo SET thermodynamic_target_kind = NULL WHERE id = :i"), {"i": chosen.id})
    db_session.execute(text("SET LOCAL session_replication_role = origin"))
    db_session.expire_all()

    with pytest.raises(ReleaseCurationError, match="selection_no_longer_approved.*record_has_evidence_gaps"):
        publish_release(db_session, draft_release)


def test_a_record_that_states_the_field_before_approval_can_be_selected(
    db_session, draft_release, curator, second_curator, species_entry
) -> None:
    thermo = make_thermo_scalar(db_session, species_entry=species_entry, h298_kj_mol=-9.0, s298_j_mol_k=9.0)
    back_with_outputs(db_session, T.thermo, thermo.id)
    deposit_and_attest(db_session, depositor=curator, records=[(T.thermo, thermo.id)])
    db_session.execute(text("UPDATE thermo SET thermodynamic_target_kind = NULL WHERE id = :i"), {"i": thermo.id})
    db_session.expire_all()
    with pytest.raises(RecordReviewConflict, match="evidence_gaps_open"):
        set_record_review_status(
            db_session, record_type=T.thermo, record_id=thermo.id, status=RecordReviewStatus.approved, actor=second_curator
        )

    db_session.execute(
        text("UPDATE thermo SET thermodynamic_target_kind = 'equilibrium_ensemble' WHERE id = :i"), {"i": thermo.id}
    )
    db_session.expire_all()
    approve_required_sources(db_session, T.thermo, thermo.id)
    set_record_review_status(
        db_session, record_type=T.thermo, record_id=thermo.id, status=RecordReviewStatus.approved, actor=second_curator
    )

    assert _select(db_session, draft_release, curator, thermo, species_entry).record_id == thermo.id


def test_the_gaps_are_derived_from_the_record_and_not_read_from_the_review_row(
    db_session, draft_release, curator, species_entry, thermo_candidates
) -> None:
    chosen = thermo_candidates[0]
    review = ensure_record_review(db_session, record_type=T.thermo, record_id=chosen.id)
    db_session.execute(
        text("UPDATE record_review SET evidence_gaps = ARRAY['thermo_target_not_stated'] WHERE id = :r"), {"r": review.id}
    )
    db_session.expire_all()

    assert _select(db_session, draft_release, curator, chosen, species_entry).record_id == chosen.id
