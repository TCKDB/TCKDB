"""Test helper: mark every record a submission's approval requires as checked."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.db.models.app_user import AppUser
from app.db.models.submission import Submission
from app.services.record_review import mark_record_checked
from app.services.submission_approval_sample import approval_sample


def check_required_records(session: Session, submission_id: int, actor: AppUser | int) -> int:
    """Mark every unchecked required record of the submission checked by ``actor``; return how many it marked."""
    curator = session.get(AppUser, actor) if isinstance(actor, int) else actor
    submission = session.get(Submission, submission_id)
    unchecked = approval_sample(session, submission).unchecked
    for record in unchecked:
        mark_record_checked(session, record_type=record.record_type, record_id=record.record_id, actor=curator)
    session.flush()
    return len(unchecked)


def check_required_as_logged_in_user(client, session: Session, submission_id: int) -> int:
    """As :func:`check_required_records`, by the user the test client is logged in as."""
    from app.api.deps import get_current_user

    return check_required_records(session, submission_id, client.app.dependency_overrides[get_current_user]())
