"""A submission that puts a record in every bucket of an approval plan, and helpers the plan tests share."""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.models.app_user import AppUser
from app.db.models.common import (
    RecordReviewStatus,
    SubmissionAuditEventKind,
    SubmissionKind,
    SubmissionRecordType,
)
from app.db.models.network import Network
from app.db.models.submission import Submission, SubmissionAuditEvent
from app.services.record_refs import resolve_record_public_refs
from app.services.record_review import ensure_record_review, set_record_review_status
from app.services.scientific_record_supersession import supersede_scientific_record
from app.services.submission import create_submission, link_record
from tests._approval_sources_world import T, entry, linked_calculations, reaction_world
from tests.services.scientific_read._backing import back_with_outputs
from tests.services.scientific_read._factories import make_kinetics, make_statmech, make_thermo_scalar

Key = tuple[SubmissionRecordType, int]


def ref(session: Session, record_type: SubmissionRecordType, record_id: int) -> str:
    return resolve_record_public_refs(session, [(record_type, record_id)])[(record_type, record_id)]


def calculations_of(session: Session, *records: Key) -> list[Key]:
    return [
        (T.calculation, c)
        for record_type, record_id in records
        for c, _ in linked_calculations(session, record_type, record_id)
    ]


def make_submission(
    session: Session, uploader_id: int, records, *, supersedes: Submission | None = None, unreviewed=()
) -> Submission:
    """A submission linking ``records`` (each ``(type, id)``), each with a not-reviewed review row.

    ``unreviewed`` are linked too, with no review row.
    """
    submission = create_submission(
        session,
        created_by=uploader_id,
        submission_kind=SubmissionKind.thermo,
        title="plan",
        supersedes_submission_id=supersedes.id if supersedes is not None else None,
    )
    session.flush()
    for record_type, record_id in records:
        ensure_record_review(session, record_type=record_type, record_id=record_id, submission_id=submission.id)
        link_record(session, submission=submission, record_type=record_type, record_id=record_id)
    for record_type, record_id in unreviewed:
        link_record(session, submission=submission, record_type=record_type, record_id=record_id)
    session.flush()
    return submission


def approved_network(session: Session, name: str, actor: AppUser) -> Network:
    row = Network(name=name)
    session.add(row)
    session.flush()
    ensure_record_review(session, record_type=T.network, record_id=row.id)
    set_record_review_status(
        session, record_type=T.network, record_id=row.id, status=RecordReviewStatus.approved, actor=actor
    )
    return row


@dataclass
class PlanWorld:
    """The records of one submission and the bucket each belongs in."""

    submission: Submission
    records: list[Key]
    clean_thermo: Key
    statmech: Key
    statmech_thermo: Key
    source_refused_kinetics: Key
    outside_calculation: int
    reference_thermo: Key
    superseded_network: Key
    successor_network: Key
    extra: dict = field(default_factory=dict)


def build_plan_world(session: Session, uploader_id: int, curator: AppUser) -> PlanWorld:
    """One submission with a record in every bucket.

    - an approvable thermo and its calculations, and a statmech with a thermo citing it, both with their calculations;
    - a kinetics citing a calculation outside the submission that is not approved;
    - a thermo no calculation backs (reference tier);
    - a network a later approved network supersedes, and that later network (already approved).
    """
    clean = make_thermo_scalar(session, species_entry=entry(session))
    species_entry = entry(session)
    statmech = make_statmech(session, species_entry=species_entry)
    statmech_thermo = make_thermo_scalar(session, species_entry=species_entry, statmech_id=statmech.id)
    back_with_outputs(session, T.thermo, statmech_thermo.id)

    reaction_entry, _ts, tse = reaction_world(session)
    kinetics = make_kinetics(session, reaction_entry=reaction_entry)
    outside = next(c for c, role in linked_calculations(session, T.kinetics, kinetics.id) if role == "freq")
    kinetics_own = [c for c, _ in linked_calculations(session, T.kinetics, kinetics.id) if c != outside]

    reference = make_thermo_scalar(session, species_entry=entry(session), backed=False)

    old = approved_network(session, "plan-old", curator)
    new = approved_network(session, "plan-new", curator)
    supersede_scientific_record(
        session,
        record_type=T.network,
        superseded_record_id=old.id,
        superseding_record_id=new.id,
        actor=curator,
        reason="corrected topology",
    )

    records: list[Key] = [
        (T.thermo, clean.id),
        *calculations_of(session, (T.thermo, clean.id)),
        (T.thermo, statmech_thermo.id),
        (T.statmech, statmech.id),
        *calculations_of(session, (T.statmech, statmech.id), (T.thermo, statmech_thermo.id)),
        (T.kinetics, kinetics.id),
        (T.transition_state_entry, tse.id),
        *[(T.calculation, c) for c in kinetics_own],
        (T.thermo, reference.id),
        (T.network, old.id),
        (T.network, new.id),
    ]
    records = list(dict.fromkeys(records))
    submission = make_submission(session, uploader_id, records)
    return PlanWorld(
        submission=submission,
        records=records,
        clean_thermo=(T.thermo, clean.id),
        statmech=(T.statmech, statmech.id),
        statmech_thermo=(T.thermo, statmech_thermo.id),
        source_refused_kinetics=(T.kinetics, kinetics.id),
        outside_calculation=outside,
        reference_thermo=(T.thermo, reference.id),
        superseded_network=(T.network, old.id),
        successor_network=(T.network, new.id),
    )


def approval_event(session: Session, submission_id: int) -> SubmissionAuditEvent:
    session.expire_all()
    return session.scalars(
        select(SubmissionAuditEvent).where(
            SubmissionAuditEvent.submission_id == submission_id,
            SubmissionAuditEvent.event_kind == SubmissionAuditEventKind.curator_approved,
        )
    ).one()


def row_counts(session: Session) -> dict[str, int]:
    """The row counts of the tables a dry run must not write."""
    session.flush()
    return {
        table: session.scalar(text(f"SELECT count(*) FROM {table}"))
        for table in ("record_review", "record_review_event", "submission_audit_event", "submission_approval_sample")
    }


def entries(session: Session, keys) -> list[dict[str, str]]:
    """``{record_type, record_ref}`` of each key, in order."""
    keys = list(keys)
    refs = resolve_record_public_refs(session, keys)
    return [{"record_type": k[0].value, "record_ref": refs[k]} for k in keys]


#: The keys a ``curator_approved`` event records about the act itself.
ACT_KEYS = ("scope", "approved_records", "refused_records")


def without_act_keys(details: dict | None) -> dict | None:
    """The ``details_json`` of a ``curator_approved`` event without the keys that describe the act, ``None`` when empty."""
    rest = {key: value for key, value in (details or {}).items() if key not in ACT_KEYS}
    return rest or None
