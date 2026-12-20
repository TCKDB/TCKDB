"""Worlds and an independent source oracle for the tests of the approval source gate.

The oracle reads the link tables directly, so a test that uses it does not depend on
:mod:`app.services.review_sources`, the module under test.
"""

from __future__ import annotations

from types import SimpleNamespace

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.models.common import (
    CalculationType,
    NetworkStateKind,
    RateTreatment,
    RecordReviewStatus,
    SubmissionRecordType,
    ThermoCalculationRole,
)
from app.db.models.network_pdep import NetworkChannelMicroReaction, NetworkSolveChannelTreatment
from tests.services.scientific_read._backing import log_calculations
from tests.services.scientific_read._factories import (
    attach_thermo_source_calculation,
    make_calculation,
    make_chem_reaction,
    make_kinetics,
    make_network,
    make_network_channel,
    make_network_solve,
    make_network_state,
    make_reaction_entry,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    make_transition_state,
    make_transition_state_entry,
    set_review,
)

T = SubmissionRecordType

#: ``(table, record column, calculation column, role SQL)`` per record type: every column a record cites a calculation by.
CALCULATION_COLUMNS: dict[SubmissionRecordType, list[tuple[str, str, str, str]]] = {
    T.thermo: [("thermo_source_calculation", "thermo_id", "calculation_id", "role::text")],
    T.statmech: [("statmech_source_calculation", "statmech_id", "calculation_id", "role::text")],
    T.kinetics: [("kinetics_source_calculation", "kinetics_id", "calculation_id", "role::text")],
    T.transport: [("transport_source_calculation", "transport_id", "calculation_id", "role::text")],
    T.network_solve: [
        ("network_solve_source_calculation", "solve_id", "calculation_id", "role::text"),
        ("network_solve_state_energy", "solve_id", "source_calculation_id", "'state_energy'"),
        ("network_solve_state_energy_source", "solve_id", "calculation_id", "'state_energy_source'"),
        ("network_solve_channel_barrier", "solve_id", "source_calculation_id", "'channel_barrier'"),
    ],
}


def entry(session: Session):
    """A species entry of a species of its own."""
    return make_species_entry(session, make_species(session))


def approve(session: Session, record_type: SubmissionRecordType, record_id: int) -> None:
    """Approve a record by a direct write, as a source that was approved earlier is."""
    set_review(session, record_type=record_type, record_id=record_id, status=RecordReviewStatus.approved)


def review_status(session: Session, record_type: SubmissionRecordType, record_id: int) -> str | None:
    """The stored review status of a record, ``None`` when it has no row."""
    session.expire_all()
    return session.scalar(
        text("SELECT status::text FROM record_review WHERE record_type = CAST(:t AS submission_record_type) AND record_id = :i"),
        {"t": record_type.value, "i": record_id},
    )


def linked_calculations(session: Session, record_type: SubmissionRecordType, record_id: int) -> list[tuple[int, str]]:
    """``(calculation id, role)`` of every calculation the record cites, by every column that cites one."""
    session.flush()
    out: list[tuple[int, str]] = []
    for table, record_column, calculation_column, role in CALCULATION_COLUMNS[record_type]:
        out.extend(
            (row[0], row[1])
            for row in session.execute(
                text(
                    f"SELECT {calculation_column}, {role} FROM {table} "
                    f"WHERE {record_column} = :i AND {calculation_column} IS NOT NULL ORDER BY 1, 2"
                ),
                {"i": record_id},
            )
        )
    return out


def transition_state_entries_of(session: Session, calculation_ids) -> list[int]:
    """The transition-state entries that own the calculations."""
    ids = sorted(set(calculation_ids))
    if not ids:
        return []
    return [
        row[0]
        for row in session.execute(
            text(
                "SELECT DISTINCT transition_state_entry_id FROM calculation "
                "WHERE id = ANY(:ids) AND transition_state_entry_id IS NOT NULL ORDER BY 1"
            ),
            {"ids": ids},
        )
    ]


def approve_calculations(
    session: Session,
    record_type: SubmissionRecordType,
    record_id: int,
    *,
    leave_roles: frozenset[str] = frozenset(),
    leave_ids: frozenset[int] = frozenset(),
    approve_ts: bool = True,
) -> list[int]:
    """Approve every calculation the record cites and the transition-state entries those own, except those left.

    :returns: the calculations left unapproved.
    """
    left: list[int] = []
    approved: list[int] = []
    for calculation_id, role in linked_calculations(session, record_type, record_id):
        if role in leave_roles or calculation_id in leave_ids:
            left.append(calculation_id)
        elif calculation_id not in approved:
            approved.append(calculation_id)
            approve(session, T.calculation, calculation_id)
    for ts_entry in transition_state_entries_of(session, approved) if approve_ts else []:
        approve(session, T.transition_state_entry, ts_entry)
    return left


def extra_calculation(
    session: Session,
    record_type: SubmissionRecordType,
    record_id: int,
    *,
    role: str,
    owner: dict,
    type_: CalculationType = CalculationType.opt,
):
    """Cite one more calculation by ``role`` and return it; ``owner`` is the ``make_calculation`` owner arguments."""
    from app.db.models.kinetics import KineticsSourceCalculation
    from tests.services.scientific_read._factories import (
        attach_network_solve_source_calculation,
        attach_statmech_source_calculation,
        attach_transport_source_calculation,
    )

    owner = owner or {"species_entry_id": entry(session).id}
    calculation = make_calculation(session, type=type_, **owner)
    session.flush()
    if record_type is T.thermo:
        attach_thermo_source_calculation(
            session, thermo=_Ref(record_id), calculation=calculation, role=ThermoCalculationRole(role)
        )
    elif record_type is T.statmech:
        from app.db.models.common import StatmechCalculationRole

        attach_statmech_source_calculation(
            session, statmech=_Ref(record_id), calculation=calculation, role=StatmechCalculationRole(role)
        )
    elif record_type is T.transport:
        from app.db.models.common import TransportCalculationRole

        attach_transport_source_calculation(
            session, transport=_Ref(record_id), calculation=calculation, role=TransportCalculationRole(role)
        )
    elif record_type is T.kinetics:
        from app.db.models.common import KineticsCalculationRole

        session.add(
            KineticsSourceCalculation(
                kinetics_id=record_id, calculation_id=calculation.id, role=KineticsCalculationRole(role)
            )
        )
    else:
        from app.db.models.common import NetworkSolveCalculationRole

        attach_network_solve_source_calculation(
            session, solve=_Ref(record_id), calculation=calculation, role=NetworkSolveCalculationRole(role)
        )
    session.flush()
    log_calculations(session, [calculation.id])
    session.expire_all()
    return calculation


class _Ref:
    """Something with an ``id``, for the factories that take a record only to read it."""

    def __init__(self, id: int) -> None:
        self.id = id


def reaction_world(session: Session):
    """``(reaction entry, transition state, transition state entry)`` of ``A + B -> C``."""
    a, b, c = (entry(session) for _ in range(3))
    reaction = make_chem_reaction(session, reactants=[a.species, b.species], products=[c.species])
    reaction_entry = make_reaction_entry(session, reaction=reaction, reactant_entries=[a, b], product_entries=[c])
    ts = make_transition_state(session, reaction_entry=reaction_entry)
    return reaction_entry, ts, make_transition_state_entry(session, transition_state=ts)


def sources_of(body: dict) -> list[tuple[str, str, str]]:
    """``(record type, role, review status)`` of each source a refusal names, in the order named."""
    return [(s["record_type"], s["role"], s["review_status"]) for s in body["context"]["required_sources"]]


def approval_order(session: Session, keys) -> list[tuple[SubmissionRecordType, int]]:
    """The records among ``keys`` in the order their approval was written."""
    session.flush()
    rows = session.execute(
        text(
            "SELECT r.record_type::text, r.record_id FROM record_review_event e "
            "JOIN record_review r ON r.id = e.record_review_id "
            "WHERE e.to_status = 'approved' ORDER BY e.id"
        )
    )
    wanted = set(keys)
    return [(SubmissionRecordType(t), i) for t, i in rows if (SubmissionRecordType(t), i) in wanted]


def solve_with_path(session):
    """A solve of a network whose one channel has a saddle-point path: ``(solve, channel, transition state entry)``."""
    network = make_network(session)
    well = make_network_state(session, network=network, kind=NetworkStateKind.well, composition_hash="w" * 64)
    other = make_network_state(session, network=network, kind=NetworkStateKind.bimolecular, composition_hash="b" * 64)
    from app.db.models.network_pdep import NetworkStateParticipant

    session.add(NetworkStateParticipant(state_id=well.id, species_entry_id=entry(session).id, stoichiometry=1))
    session.flush()
    channel = make_network_channel(session, network=network, source_state=well, sink_state=other)
    rxe, _ts, tse = reaction_world(session)
    session.add(NetworkChannelMicroReaction(channel_id=channel.id, reaction_entry_id=rxe.id, transition_state_entry_id=tse.id))
    session.flush()
    return make_network_solve(session, network=network), channel, tse


def solve_with_hp_kinetics(session):
    """A solve whose one channel path is an inverse Laplace transform of a kinetics record: ``(solve, kinetics)``."""
    solve, channel, _tse = solve_with_path(session)
    path = session.scalars(select(NetworkChannelMicroReaction).where(NetworkChannelMicroReaction.channel_id == channel.id)).one()
    kinetics = make_kinetics(session, reaction_entry=path.reaction_entry)
    session.add(
        NetworkSolveChannelTreatment(
            solve_id=solve.id,
            channel_microreaction_id=path.id,
            treatment=RateTreatment.inverse_laplace_transform,
            high_pressure_kinetics_id=kinetics.id,
        )
    )
    session.flush()
    return solve, kinetics


def approve_identities(session: Session, owner) -> None:
    """Approve the identities a curated read of a product record needs to reach it."""
    approve(session, T.species_entry, owner.id)
    approve(session, T.species, owner.species_id)


def chain_world(
    session: Session, *, thermo_direct: tuple[str, ...] = (), thermo_cites_freq: bool = False
) -> SimpleNamespace:
    """A freq calculation, an approved statmech citing it, and an approved thermo resting on the statmech.

    The thermo cites no calculation of the statmech unless ``thermo_cites_freq``. ``freq`` is never approved.
    ``thermo_direct`` cites one more unapproved calculation by each role; they are returned as ``direct``.
    """
    from app.db.models.calculation import Calculation

    owner = entry(session)
    statmech = make_statmech(session, species_entry=owner)
    thermo = make_thermo_scalar(session, species_entry=owner, statmech_id=statmech.id)
    left = approve_calculations(session, T.statmech, statmech.id, leave_roles=frozenset({"freq"}))
    assert left, "the statmech cites a freq calculation"
    approve_calculations(session, T.thermo, thermo.id)
    assert not set(left) & {c for c, _ in linked_calculations(session, T.thermo, thermo.id)}
    freq = session.get(Calculation, left[0])
    if thermo_cites_freq:
        attach_thermo_source_calculation(session, thermo=thermo, calculation=freq, role=ThermoCalculationRole.freq)
    direct = [
        extra_calculation(session, T.thermo, thermo.id, role=role, owner={"species_entry_id": owner.id})
        for role in thermo_direct
    ]
    approve(session, T.statmech, statmech.id)
    approve(session, T.thermo, thermo.id)
    approve_identities(session, owner)
    return SimpleNamespace(owner=owner, statmech=statmech, thermo=thermo, freq=freq, freqs=left, direct=direct)


def deep_world(session: Session) -> SimpleNamespace:
    """``freq`` -> statmech -> {thermo, kinetics} -> network solve: a chain of depth 3, every record approved."""
    from app.db.models.calculation import Calculation
    from app.db.models.kinetics import KineticsInterpretationAssignment
    from tests.services.scientific_read._factories import attach_conformer_selection, make_conformer_group

    solve, kinetics = solve_with_hp_kinetics(session)
    owner = entry(session)
    statmech = make_statmech(session, species_entry=owner)
    thermo = make_thermo_scalar(session, species_entry=owner, statmech_id=statmech.id)
    group = make_conformer_group(session, owner)
    selection = attach_conformer_selection(session, conformer_group=group)
    session.add(
        KineticsInterpretationAssignment(
            kinetics_id=kinetics.id,
            subject_key="reactant:1",
            role="reactant",
            statmech_id=statmech.id,
            conformer_selection_id=selection.id,
            ensemble_policy="lowest_energy_conformer",
            standard_state_convention="ideal_gas_1_bar",
            degeneracy_interpretation="reaction_path_degeneracy",
        )
    )
    session.flush()
    left = approve_calculations(session, T.statmech, statmech.id, leave_roles=frozenset({"freq"}))
    assert left
    approve_calculations(session, T.thermo, thermo.id)
    approve_calculations(session, T.kinetics, kinetics.id)
    approve_calculations(session, T.network_solve, solve.id)
    for key in ((T.statmech, statmech.id), (T.thermo, thermo.id), (T.kinetics, kinetics.id), (T.network_solve, solve.id)):
        approve(session, *key)
    approve_identities(session, owner)
    return SimpleNamespace(
        owner=owner, statmech=statmech, thermo=thermo, kinetics=kinetics, solve=solve, freq=session.get(Calculation, left[0])
    )


def stand(
    session: Session,
    record_type: SubmissionRecordType,
    record_id: int,
    source_type: SubmissionRecordType,
    source_id: int,
    status: RecordReviewStatus,
) -> None:
    """Record that a curator found the record unaffected by the source while it holds ``status``."""
    from datetime import UTC, datetime

    from app.db.models.app_user import AppUser
    from app.db.models.common import AppUserRole, RecordSourceTaskOutcome, RecordSourceTaskState
    from app.db.models.record_source_task import PUBLIC_REF_PREFIX, RecordSourceTask
    from app.services.public_refs import make_opaque_ref

    curator = AppUser(
        username=f"stand-curator-{record_type.value}-{record_id}-{source_type.value}-{source_id}",
        role=AppUserRole.curator,
    )
    session.add(curator)
    session.flush()
    session.add(
        RecordSourceTask(
            public_ref=make_opaque_ref(PUBLIC_REF_PREFIX),
            record_type=record_type,
            record_id=record_id,
            source_type=source_type,
            source_id=source_id,
            via_type=source_type,
            via_id=source_id,
            source_status=status,
            state=RecordSourceTaskState.resolved,
            outcome=RecordSourceTaskOutcome.stands,
            resolved_at=datetime.now(UTC).replace(tzinfo=None),
            resolved_by=curator.id,
        )
    )
    session.flush()
