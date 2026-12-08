"""Fixtures shared by the API tests that are not in the root conftest."""

from __future__ import annotations

import pytest

# The kinetics selection tests' one reaction entry (H + CH4 -> H2 + CH3), re-exported for the API tests.
from tests.services.kinetics_selection.conftest import world

__all__ = ["backed_deposits", "stamped_scientific", "world"]


@pytest.fixture
def backed_deposits(client, db_session):
    """Make every deposit calculation-backed before a read, as a scientific deposit is.

    A deposit with no output files is reference tier and a read leaves it out. A test about something other than the
    tier uses this so its reads still find what it deposited. A test of the tier itself does not.
    """
    from tests.services.scientific_read._backing import back_deposited_records

    original = client.request

    def request(method, url, *args, **kwargs):
        if str(method).upper() == "GET":
            back_deposited_records(db_session)
        return original(method, url, *args, **kwargs)

    client.request = request
    yield
    client.request = original


@pytest.fixture
def stamped_scientific(db_session):
    """Store every product record's basis as the scientific one, without adding calculations to it.

    For a test that attaches its own evidence and reads it through the API: what it asserts is about that evidence, so
    the records must not be left out as reference tier, and adding calculations would change what it counts. It stamps
    each review row as it is written (and writes the not-reviewed row a product record built without one lacks), so it
    adds no statement of its own. A test of the tier itself does not use it.

    The stored basis then differs from what ``derive_basis`` returns for these records (they have no output logs), a state
    the deposit writer never produces. Without it 30 of its former 32 users fail on records the wall leaves out, so a
    test that can use a backed factory or ``back_with_outputs`` should, and a test of the stored basis must not use this.
    """
    from datetime import datetime, timezone

    from sqlalchemy import event

    from app.db.models.common import EvidenceBasis, RecordReviewStatus, SubmissionRecordType
    from app.db.models.kinetics import Kinetics
    from app.db.models.network_pdep import NetworkSolve
    from app.db.models.record_review import RecordReview
    from app.db.models.statmech import Statmech
    from app.db.models.thermo import Thermo
    from app.db.models.transport import Transport
    from app.services.evidence_basis import PRODUCT_RECORD_TYPES

    record_types = {
        Statmech: SubmissionRecordType.statmech,
        Thermo: SubmissionRecordType.thermo,
        Kinetics: SubmissionRecordType.kinetics,
        Transport: SubmissionRecordType.transport,
        NetworkSolve: SubmissionRecordType.network_solve,
    }
    inserted: list = []

    def stamp(session, _context, _instances):
        for obj in [*session.new, *session.dirty]:
            if (
                isinstance(obj, RecordReview)
                and obj.record_type in PRODUCT_RECORD_TYPES
                and obj.evidence_basis is not EvidenceBasis.calculations_with_outputs
            ):
                obj.evidence_basis = EvidenceBasis.calculations_with_outputs
        inserted.extend(obj for obj in session.new if type(obj) in record_types)

    def write_missing_reviews(session, _context):
        pending, inserted[:] = list(inserted), []
        for obj in pending:
            session.add(
                RecordReview(
                    record_type=record_types[type(obj)],
                    record_id=obj.id,
                    status=RecordReviewStatus.not_reviewed,
                    evidence_basis=EvidenceBasis.calculations_with_outputs,
                    evidence_gaps=[],
                    basis_checked_at=datetime.now(timezone.utc),
                )
            )

    event.listen(db_session, "before_flush", stamp)
    event.listen(db_session, "after_flush_postexec", write_missing_reviews)
    yield
    event.remove(db_session, "before_flush", stamp)
    event.remove(db_session, "after_flush_postexec", write_missing_reviews)
