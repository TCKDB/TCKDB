"""Records a network solve cites: Lennard-Jones transport records and per-path rate treatments.

Both are stated by the depositor and stored as stated; neither is inferred from another row. A cited record is
held to the solve's own subject: a transport record to a species of the solve, a high-pressure-limit rate to the
reaction of the path it is transformed for.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.error_contract import CodedValueError
from app.db.models.common import (
    PressureContext,
    RateTreatment,
    RecordReviewStatus,
    SubmissionRecordType,
)
from app.db.models.kinetics import Kinetics
from app.db.models.network_pdep import (
    NetworkChannel,
    NetworkChannelMicroReaction,
    NetworkSolve,
    NetworkSolveChannelTreatment,
    NetworkSolveTransport,
)
from app.db.models.transport import Transport
from app.services.local_key_resolution import (
    resolve_micro_reaction_key,
    resolve_network_channel_key,
    resolve_species_key,
    resolve_transition_state_key,
)
from app.services.record_review import get_record_review
from app.services.upload_reference import (
    W_UNKNOWN_KINETICS_REF,
    W_UNKNOWN_TRANSPORT_REF,
    unknown_reference,
)

__all__ = [
    "W_NETWORK_CHANNEL_ILT_KINETICS_NOT_CITABLE",
    "W_NETWORK_CHANNEL_ILT_KINETICS_NOT_HIGH_PRESSURE_LIMIT",
    "W_NETWORK_CHANNEL_ILT_KINETICS_REACTION_MISMATCH",
    "W_NETWORK_CHANNEL_TREATMENT_INCONSISTENT",
    "W_NETWORK_SOLVE_TRANSPORT_NOT_CITABLE",
    "W_NETWORK_SOLVE_TRANSPORT_NO_LENNARD_JONES",
    "W_NETWORK_SOLVE_TRANSPORT_SPECIES_MISMATCH",
    "W_NETWORK_SOLVE_TRANSPORT_SPECIES_OUTSIDE_SOLVE",
    "W_NETWORK_SOLVE_TRANSPORT_UNDECLARED",
    "assert_high_pressure_limit_rate_of",
    "assert_lennard_jones_of_species",
    "assert_record_citable",
    "persist_solve_channel_treatments",
    "persist_solve_transport_links",
]

#: ``transport_sources[]`` cites the species' own transport block and the upload gives it none.
W_NETWORK_SOLVE_TRANSPORT_UNDECLARED = "network_solve_transport_undeclared"
#: The cited transport record belongs to another species entry.
W_NETWORK_SOLVE_TRANSPORT_SPECIES_MISMATCH = "network_solve_transport_species_mismatch"
#: The cited transport record holds no sigma and epsilon.
W_NETWORK_SOLVE_TRANSPORT_NO_LENNARD_JONES = "network_solve_transport_no_lennard_jones"
#: The species is neither a participant of a state of the network nor a bath gas of the solve.
W_NETWORK_SOLVE_TRANSPORT_SPECIES_OUTSIDE_SOLVE = "network_solve_transport_species_outside_solve"
#: Two paths that are one elementary reaction through one transition state state different treatments.
W_NETWORK_CHANNEL_TREATMENT_INCONSISTENT = "network_channel_treatment_inconsistent"
#: The kinetics record an inverse Laplace transform cites is a rate of another reaction than the path's.
W_NETWORK_CHANNEL_ILT_KINETICS_REACTION_MISMATCH = "network_channel_ilt_kinetics_reaction_mismatch"
#: The kinetics record an inverse Laplace transform cites is not declared a high-pressure-limit rate.
W_NETWORK_CHANNEL_ILT_KINETICS_NOT_HIGH_PRESSURE_LIMIT = "network_channel_ilt_kinetics_not_high_pressure_limit"
#: The cited transport record is rejected or deprecated.
W_NETWORK_SOLVE_TRANSPORT_NOT_CITABLE = "network_solve_transport_not_citable"
#: The kinetics record an inverse Laplace transform cites is rejected or deprecated.
W_NETWORK_CHANNEL_ILT_KINETICS_NOT_CITABLE = "network_channel_ilt_kinetics_not_citable"

#: A record at one of these is withheld from a curated read, so a link to it would not be shown there.
_NOT_CITABLE = (RecordReviewStatus.rejected, RecordReviewStatus.deprecated)


def _refuse(code: str, detail: str, **context: Any) -> CodedValueError:
    return CodedValueError(code, detail, context=context, message_prefix=False)


def _assert_citable(
    session: Session, record_type: SubmissionRecordType, record_id: int, *, code: str, field: str, **context: Any
) -> None:
    """Refuse a cited record whose review status is rejected or deprecated."""
    review = get_record_review(session, record_type=record_type, record_id=record_id)
    if review is not None and review.status in _NOT_CITABLE:
        raise _refuse(
            code,
            f"{field}: the cited {record_type.value} record is {review.status.value}, and a solve cannot cite a "
            "rejected or deprecated record. Cite a record that is not withdrawn.",
            field=field,
            **context,
            review_status=review.status.value,
        )


def assert_record_citable(
    session: Session, record_type: SubmissionRecordType, record_id: int, *, code: str, field: str, **context: Any
) -> None:
    """Refuse a cited record that is rejected or deprecated, with ``code``."""
    _assert_citable(session, record_type, record_id, code=code, field=field, **context)


def assert_lennard_jones_of_species(transport: Transport, species_entry_id: int, *, field: str, species_key: str) -> None:
    """Refuse a transport record of another species entry, or one with no Lennard-Jones pair."""
    if transport.species_entry_id != species_entry_id:
        raise _refuse(
            W_NETWORK_SOLVE_TRANSPORT_SPECIES_MISMATCH,
            f"{field}: the transport record cited for species '{species_key}' is a record of another species "
            "entry. Cite a transport record of that species.",
            field=field,
            species_key=species_key,
            transport_ref=transport.public_ref,
        )
    if transport.sigma_angstrom is None or transport.epsilon_over_k_k is None:
        raise _refuse(
            W_NETWORK_SOLVE_TRANSPORT_NO_LENNARD_JONES,
            f"{field}: the transport record cited for species '{species_key}' holds no sigma_angstrom and "
            "epsilon_over_k_k, so it states no Lennard-Jones parameters for the solve to have used.",
            field=field,
            species_key=species_key,
            transport_ref=transport.public_ref,
        )


def persist_solve_transport_links(
    session: Session,
    *,
    solve: NetworkSolve,
    sources: Sequence[Any],
    species_key_to_entry: Mapping[str, Any],
    transport_by_species_key: Mapping[str, Transport],
    solve_species_entry_ids: Collection[int],
) -> None:
    """Write one ``network_solve_transport`` row per ``solve.transport_sources`` entry.

    :param transport_by_species_key: The transport record this upload created from each species' ``transport``
        block.
    :param solve_species_entry_ids: Species entries of the network's states and of the solve's bath gas.
    """
    linked: set[int] = set()
    for index, source in enumerate(sources):
        field = f"solve.transport_sources[{index}]"
        entry_id = resolve_species_key(source.species_key, species_key_to_entry, field=f"{field}.species_key").id
        if entry_id not in solve_species_entry_ids:
            raise _refuse(
                W_NETWORK_SOLVE_TRANSPORT_SPECIES_OUTSIDE_SOLVE,
                f"{field}: species '{source.species_key}' is neither a participant of a state of the network "
                "nor a bath gas of the solve, so the solve used no collision parameters of it.",
                field=f"{field}.species_key",
                species_key=source.species_key,
            )
        if entry_id in linked:
            raise ValueError(f"{field}: the species of '{source.species_key}' is listed more than once.")
        linked.add(entry_id)
        if source.transport_ref is None:
            transport = transport_by_species_key.get(source.species_key)
            if transport is None:
                raise _refuse(
                    W_NETWORK_SOLVE_TRANSPORT_UNDECLARED,
                    f"{field}: species '{source.species_key}' has no transport block in this upload. Give the "
                    "species a transport block, or cite a stored record with transport_ref.",
                    field=field,
                    species_key=source.species_key,
                )
        else:
            transport = session.scalar(select(Transport).where(Transport.public_ref == source.transport_ref))
            if transport is None:
                raise unknown_reference(
                    code=W_UNKNOWN_TRANSPORT_REF,
                    field=f"{field}.transport_ref",
                    kind="transport",
                    ref=source.transport_ref,
                    remedy="Deposit the transport record first, or correct the ref.",
                )
            _assert_citable(
                session,
                SubmissionRecordType.transport,
                transport.id,
                code=W_NETWORK_SOLVE_TRANSPORT_NOT_CITABLE,
                field=f"{field}.transport_ref",
                transport_ref=transport.public_ref,
            )
        assert_lennard_jones_of_species(transport, entry_id, field=field, species_key=source.species_key)
        session.add(NetworkSolveTransport(solve_id=solve.id, species_entry_id=entry_id, transport_id=transport.id))


def assert_high_pressure_limit_rate_of(kinetics: Kinetics, reaction_id: int, *, field: str) -> None:
    """Refuse a kinetics record of another reaction, or one not declared a high-pressure-limit rate.

    :param reaction_id: The reaction of the path's micro reaction. A rate is held to the reaction, not to one
        entry of it: each deposit writes its own reaction entry.
    """
    if kinetics.reaction_entry.reaction_id != reaction_id:
        raise _refuse(
            W_NETWORK_CHANNEL_ILT_KINETICS_REACTION_MISMATCH,
            f"{field}: the kinetics record is a rate of another reaction than the path's micro reaction. "
            "Cite the high-pressure-limit rate of this path's own reaction.",
            field=field,
            kinetics_ref=kinetics.public_ref,
        )
    if kinetics.pressure_context is not PressureContext.high_p_limit:
        raise _refuse(
            W_NETWORK_CHANNEL_ILT_KINETICS_NOT_HIGH_PRESSURE_LIMIT,
            f"{field}: the kinetics record does not declare pressure_context 'high_p_limit', and an inverse "
            "Laplace transform starts from a high-pressure-limit rate.",
            field=field,
            kinetics_ref=kinetics.public_ref,
            pressure_context=None if kinetics.pressure_context is None else kinetics.pressure_context.value,
        )


def persist_solve_channel_treatments(
    session: Session,
    *,
    solve: NetworkSolve,
    treatments: Sequence[Any],
    channel_key_to_row: Mapping[str, NetworkChannel],
    reaction_key_to_entry: Mapping[str, Any],
    ts_key_to_entry: Mapping[str, Any],
) -> None:
    """Write one ``network_solve_channel_treatment`` row per ``solve.channel_treatments`` entry."""
    #: (reaction entry, transition-state entry or None) -> (treatment, kinetics ref, index of the entry that said so).
    stated: dict[tuple[int, int | None], tuple[RateTreatment, str | None, int]] = {}
    for index, item in enumerate(treatments):
        field = f"solve.channel_treatments[{index}]"
        channel = resolve_network_channel_key(item.channel_key, channel_key_to_row, field=f"{field}.channel_key")
        reaction_entry = resolve_micro_reaction_key(
            item.micro_reaction_key, reaction_key_to_entry, field=f"{field}.micro_reaction_key"
        )
        reaction_entry_id = reaction_entry.id
        ts_entry_id = (
            None
            if item.transition_state_key is None
            else resolve_transition_state_key(
                item.transition_state_key, ts_key_to_entry, field=f"{field}.transition_state_key"
            ).id
        )
        path_id = session.scalar(
            select(NetworkChannelMicroReaction.id).where(
                NetworkChannelMicroReaction.channel_id == channel.id,
                NetworkChannelMicroReaction.reaction_entry_id == reaction_entry_id,
                NetworkChannelMicroReaction.transition_state_entry_id.is_(None)
                if ts_entry_id is None
                else NetworkChannelMicroReaction.transition_state_entry_id == ts_entry_id,
            )
        )
        if path_id is None:
            # The request validator refuses this with its own code; a request built without validators stops here.
            raise ValueError(f"{field} names a path its channel does not declare.")
        treatment = RateTreatment(item.treatment)
        earlier = stated.setdefault(
            (reaction_entry_id, ts_entry_id), (treatment, item.high_pressure_kinetics_ref, index)
        )
        if earlier[:2] != (treatment, item.high_pressure_kinetics_ref):
            raise _refuse(
                W_NETWORK_CHANNEL_TREATMENT_INCONSISTENT,
                f"{field} and solve.channel_treatments[{earlier[2]}] are the same elementary reaction through "
                f"the same transition state and state different treatments ('{treatment.value}' and "
                f"'{earlier[0].value}') or cite different high-pressure-limit rates. One path has one treatment "
                "in both directions.",
                field=field,
                other_field=f"solve.channel_treatments[{earlier[2]}]",
                treatment=treatment.value,
                other_treatment=earlier[0].value,
            )
        kinetics_id: int | None = None
        if item.high_pressure_kinetics_ref is not None:
            kinetics = session.scalar(select(Kinetics).where(Kinetics.public_ref == item.high_pressure_kinetics_ref))
            if kinetics is None:
                raise unknown_reference(
                    code=W_UNKNOWN_KINETICS_REF,
                    field=f"{field}.high_pressure_kinetics_ref",
                    kind="kinetics",
                    ref=item.high_pressure_kinetics_ref,
                    remedy="Deposit the high-pressure-limit rate first, or correct the ref.",
                )
            _assert_citable(
                session,
                SubmissionRecordType.kinetics,
                kinetics.id,
                code=W_NETWORK_CHANNEL_ILT_KINETICS_NOT_CITABLE,
                field=f"{field}.high_pressure_kinetics_ref",
                kinetics_ref=kinetics.public_ref,
            )
            assert_high_pressure_limit_rate_of(
                kinetics, reaction_entry.reaction_id, field=f"{field}.high_pressure_kinetics_ref"
            )
            kinetics_id = kinetics.id
        session.add(
            NetworkSolveChannelTreatment(
                solve_id=solve.id,
                channel_microreaction_id=path_id,
                treatment=treatment,
                high_pressure_kinetics_id=kinetics_id,
            )
        )
