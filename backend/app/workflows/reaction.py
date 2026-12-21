from __future__ import annotations

from sqlalchemy.orm import Session
from tckdb_schemas.upload_warning import UploadWarning

from app.db.models.common import ReactionRole, SubmissionRecordType
from app.db.models.reaction import ReactionEntry, ReactionEntryStructureParticipant
from app.schemas.workflows.reaction_upload import (
    ReactionParticipantUpload,
    ReactionUploadRequest,
)
from app.services.reaction_resolution import (
    compress_species_stoichiometry,
    reaction_family_columns,
    refuse_null_reaction_entry,
    resolve_chem_reaction,
)
from app.services.record_review import (
    RecordRef,
    ReviewPolicy,
    apply_review_policy,
)
from app.services.species_resolution import resolve_species_entry_reference


def _resolve_participant_upload(
    session: Session,
    participant: ReactionParticipantUpload,
    *,
    created_by: int | None = None,
):
    """Resolve one workflow participant slot into a stored species entry.

    :param session: Active SQLAlchemy session.
    :param participant: Workflow-facing participant reference.
    :param created_by: Optional application user id for newly created rows.
    :returns: Resolved ``SpeciesEntry`` row for the participant slot.
    :raises ValueError: If the participant reference is missing or invalid.
    """

    return resolve_species_entry_reference(
        session,
        species_entry_id=participant.species_entry_id,
        payload=participant.species_entry,
        created_by=created_by,
    )


def _store_family_derivations(session: Session, entry_ids: list[int]) -> None:
    """Keep the families derived for the entries. Imported here: the derivation reaches the scientific-check registry."""
    from app.services.reaction_family_storage import store_family_derivations

    store_family_derivations(session, entry_ids)


def persist_reaction_upload(
    session: Session,
    request: ReactionUploadRequest,
    *,
    created_by: int | None = None,
    review_policy: ReviewPolicy | None = ReviewPolicy(),
    warnings: list[UploadWarning] | None = None,
    has_transition_state: bool = False,
    has_kinetics: bool = False,
) -> ReactionEntry:
    """Persist a complete reaction upload workflow.

    :param session: Active SQLAlchemy session.
    :param request: Workflow-facing reaction upload payload.
    :param has_transition_state: The same deposit carries a transition state for this reaction. With
        ``has_kinetics`` it is the evidence that lets identical reactant and product entries through
        (``reaction_entry_null_reaction`` otherwise).
    :param has_kinetics: The same deposit carries a kinetics record for this reaction.
    :param created_by: Optional application user id for newly created rows.
    :param warnings: Optional sink for non-blocking warnings.
    :returns: Newly created ``ReactionEntry`` row linked to a resolved graph reaction.
    :raises ValueError: If any participant reference cannot be resolved.
    """

    reactant_entries = [
        _resolve_participant_upload(session, participant, created_by=created_by)
        for participant in request.reactants
    ]
    product_entries = [
        _resolve_participant_upload(session, participant, created_by=created_by)
        for participant in request.products
    ]

    # Equal species on both sides is a legal graph reaction (a stereo isomerisation); equal
    # *entries* on both sides is a null reaction unless the deposit carries a transition state or
    # kinetics.
    refuse_null_reaction_entry(
        reactant_entries,
        product_entries,
        has_transition_state=has_transition_state,
        has_kinetics=has_kinetics,
    )

    chem_reaction = resolve_chem_reaction(
        session,
        reactant_stoichiometry=compress_species_stoichiometry(reactant_entries),
        product_stoichiometry=compress_species_stoichiometry(product_entries),
    )

    reaction_entry = ReactionEntry(
        reaction_id=chem_reaction.id,
        created_by=created_by,
        **reaction_family_columns(session, request.reaction_family, request.reaction_family_source_note),
    )
    session.add(reaction_entry)
    session.flush()

    for participant_index, participant in enumerate(request.reactants, start=1):
        species_entry = reactant_entries[participant_index - 1]
        session.add(
            ReactionEntryStructureParticipant(
                reaction_entry_id=reaction_entry.id,
                species_entry_id=species_entry.id,
                role=ReactionRole.reactant,
                participant_index=participant_index,
                note=participant.note,
                created_by=created_by,
            )
        )

    for participant_index, participant in enumerate(request.products, start=1):
        species_entry = product_entries[participant_index - 1]
        session.add(
            ReactionEntryStructureParticipant(
                reaction_entry_id=reaction_entry.id,
                species_entry_id=species_entry.id,
                role=ReactionRole.product,
                participant_index=participant_index,
                note=participant.note,
                created_by=created_by,
            )
        )

    session.flush()
    _store_family_derivations(session, [reaction_entry.id])

    targets: list[RecordRef] = [
        RecordRef(SubmissionRecordType.reaction_entry, reaction_entry.id),
    ]
    targets.extend(
        RecordRef(SubmissionRecordType.species_entry, e.id)
        for e in (*reactant_entries, *product_entries)
    )
    apply_review_policy(
        session, targets=targets, policy=review_policy, created_by=created_by
    )

    return reaction_entry
