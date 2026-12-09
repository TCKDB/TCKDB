"""The product factories deposit calculation-backed records by default, with the review row a deposit writes."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db.models.common import EvidenceBasis, RecordReviewStatus, SubmissionRecordType
from app.db.models.record_review import RecordReview
from app.services.evidence_basis import SCIENTIFIC_RECORD_BASES
from tests.services.scientific_read._backing import stamped_basis
from tests.services.scientific_read._factories import set_review
from tests.services.scientific_read._reference_world import build_reference_world

TYPES = {
    "thm": SubmissionRecordType.thermo,
    "kin": SubmissionRecordType.kinetics,
    "sm": SubmissionRecordType.statmech,
    "trn": SubmissionRecordType.transport,
    "nsolve": SubmissionRecordType.network_solve,
}


def _review(session, record_type, record_id) -> RecordReview:
    return session.scalar(
        select(RecordReview).where(RecordReview.record_type == record_type, RecordReview.record_id == record_id)
    )


@pytest.mark.parametrize("kind", sorted(TYPES))
def test_a_default_record_is_calculation_backed_and_not_reviewed(db_session, kind):
    world = build_reference_world(db_session)
    row = world.records[f"{kind}_s"]
    review = _review(db_session, TYPES[kind], row.id)
    assert review.status is RecordReviewStatus.not_reviewed
    assert review.evidence_basis in SCIENTIFIC_RECORD_BASES
    assert review.evidence_basis is stamped_basis(db_session, TYPES[kind], row.id)


@pytest.mark.parametrize("kind", sorted(TYPES))
def test_an_unbacked_record_is_stamped_as_deposited(db_session, kind):
    world = build_reference_world(db_session)
    row = world.records[f"{kind}_r"]
    review = _review(db_session, TYPES[kind], row.id)
    assert review.evidence_basis not in SCIENTIFIC_RECORD_BASES
    assert review.evidence_basis is stamped_basis(db_session, TYPES[kind], row.id)


def test_setting_a_review_after_the_factory_updates_the_one_row(db_session):
    world = build_reference_world(db_session)
    row = world.records["sm_s"]
    set_review(db_session, record_type=SubmissionRecordType.statmech, record_id=row.id, status=RecordReviewStatus.approved)
    rows = db_session.scalars(
        select(RecordReview).where(
            RecordReview.record_type == SubmissionRecordType.statmech, RecordReview.record_id == row.id
        )
    ).all()
    assert len(rows) == 1
    assert rows[0].status is RecordReviewStatus.approved
    assert rows[0].evidence_basis is EvidenceBasis.calculations_with_outputs
