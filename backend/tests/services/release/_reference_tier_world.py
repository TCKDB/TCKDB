"""Reference-tier records beside scientific ones, for the release tests.

Every record built here has its stored evidence basis checked before it is returned, so a world that did not make a
record the tier it claims fails here and not as a vacuous pass.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

from app.db.models.common import (
    EvidenceBasis,
    NetworkSolveKind,
    RecordReviewStatus,
    SubmissionRecordType,
)
from app.db.models.record_review import RecordReview
from app.services.evidence_basis import SCIENTIFIC_RECORD_BASES
from tests.services.release._ts_statmech import make_ts_entry, make_ts_statmech
from tests.services.scientific_read._factories import (
    make_kinetics,
    make_literature,
    make_network,
    make_network_solve,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    make_transport,
    set_review,
    stamp_not_reviewed,
)

THERMO = SubmissionRecordType.thermo
SPECIES = SubmissionRecordType.species_entry


def stored_basis(session, record_type: SubmissionRecordType, record_id: int) -> EvidenceBasis | None:
    return session.scalar(
        select(RecordReview.evidence_basis).where(
            RecordReview.record_type == record_type, RecordReview.record_id == record_id
        )
    )


def assert_reference(session, record_type: SubmissionRecordType, record_id: int) -> None:
    assert stored_basis(session, record_type, record_id) not in SCIENTIFIC_RECORD_BASES


def assert_scientific(session, record_type: SubmissionRecordType, record_id: int) -> None:
    assert stored_basis(session, record_type, record_id) in SCIENTIFIC_RECORD_BASES


def turn_reference(session, record_type: SubmissionRecordType, record_id: int, *, basis=EvidenceBasis.none) -> None:
    """Store the record as reference tier, whatever it was: not reviewed, with ``basis``."""
    row = session.scalar(
        select(RecordReview).where(RecordReview.record_type == record_type, RecordReview.record_id == record_id)
    )
    row.status = RecordReviewStatus.not_reviewed
    row.reviewed_at = None
    row.reviewed_by = None
    row.evidence_basis = basis
    session.flush()
    assert_reference(session, record_type, record_id)


@dataclass
class ReferenceWorld:
    entry: Any
    other_entry: Any
    #: Reference thermo records on ``entry``: stored basis ``none`` / not reviewed, and ``partial_calculations`` / rejected.
    reference_thermo: list[Any] = field(default_factory=list)
    reference_transport: Any = None
    reference_thermo_elsewhere: Any = None

    @property
    def reference_thermo_refs(self) -> set[str]:
        return {row.public_ref for row in self.reference_thermo}


def add_reference_records(session, entry, *, curator) -> ReferenceWorld:
    """Add reference-tier records beside the scientific thermo candidates of ``entry``.

    * two reference thermo on ``entry`` (basis ``none`` not reviewed; basis ``partial_calculations`` rejected);
    * a reference transport on ``entry``, which a thermo-only release does not count;
    * a reference thermo on a second species entry no release names.
    """
    none_row = make_thermo_scalar(session, species_entry=entry, h298_kj_mol=-100.0, s298_j_mol_k=200.0, backed=False)
    assert_reference(session, THERMO, none_row.id)
    assert stored_basis(session, THERMO, none_row.id) is EvidenceBasis.none

    partial_row = make_thermo_scalar(session, species_entry=entry, h298_kj_mol=-101.0, s298_j_mol_k=201.0, backed=False)
    set_review(session, record_type=THERMO, record_id=partial_row.id, status=RecordReviewStatus.rejected, reviewed_by=curator.id)
    review = session.scalar(
        select(RecordReview).where(RecordReview.record_type == THERMO, RecordReview.record_id == partial_row.id)
    )
    review.evidence_basis = EvidenceBasis.partial_calculations
    session.flush()
    assert_reference(session, THERMO, partial_row.id)
    assert review.status is RecordReviewStatus.rejected

    transport = make_transport(session, species_entry=entry, backed=False)
    assert_reference(session, SubmissionRecordType.transport, transport.id)

    other_entry = make_species_entry(session, species=make_species(session, smiles="CCC"))
    elsewhere = make_thermo_scalar(session, species_entry=other_entry, h298_kj_mol=-50.0, s298_j_mol_k=150.0, backed=False)
    assert_reference(session, THERMO, elsewhere.id)

    return ReferenceWorld(
        entry=entry,
        other_entry=other_entry,
        reference_thermo=[none_row, partial_row],
        reference_transport=transport,
        reference_thermo_elsewhere=elsewhere,
    )


@dataclass
class ReferenceRecord:
    record_type: SubmissionRecordType
    row: Any
    subject_type: SubmissionRecordType
    subject_id: int


def reference_records_of_every_pinnable_type(session) -> dict[str, ReferenceRecord]:
    """One reference-tier record of each product type a release can pin, each on its own subject."""
    out: dict[str, ReferenceRecord] = {}

    entry = make_species_entry(session, species=make_species(session, smiles="CC"))
    thermo = make_thermo_scalar(session, species_entry=entry, backed=False)
    out["thermo"] = ReferenceRecord(THERMO, thermo, SPECIES, entry.id)
    transport = make_transport(session, species_entry=entry, backed=False)
    out["transport"] = ReferenceRecord(SubmissionRecordType.transport, transport, SPECIES, entry.id)
    statmech = make_statmech(session, species_entry=entry, backed=False)
    out["statmech_species"] = ReferenceRecord(SubmissionRecordType.statmech, statmech, SPECIES, entry.id)

    ts_entry = make_ts_entry(session)
    ts_statmech = make_ts_statmech(session, ts_entry)
    stamp_not_reviewed(session, SubmissionRecordType.statmech, ts_statmech.id, backed=False)
    out["statmech_ts"] = ReferenceRecord(
        SubmissionRecordType.statmech, ts_statmech, SubmissionRecordType.transition_state_entry, ts_entry.id
    )

    reaction_entry = ts_entry.transition_state.reaction_entry
    kinetics = make_kinetics(session, reaction_entry=reaction_entry, backed=False)
    out["kinetics"] = ReferenceRecord(
        SubmissionRecordType.kinetics, kinetics, SubmissionRecordType.reaction_entry, reaction_entry.id
    )

    network = make_network(session)
    solve = make_network_solve(
        session,
        network=network,
        kind=NetworkSolveKind.reported,
        literature_id=make_literature(session).id,
        me_method=None,
    )
    out["network_solve"] = ReferenceRecord(
        SubmissionRecordType.network_solve, solve, SubmissionRecordType.network, network.id
    )

    for name, rec in out.items():
        assert_reference(session, rec.record_type, rec.row.id)
    return out
