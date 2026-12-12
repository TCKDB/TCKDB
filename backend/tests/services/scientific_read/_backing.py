"""Back a product record with the calculations and output logs its top evidence basis needs.

Only a record whose basis is ``calculations_with_outputs`` can be approved, so
a test world that needs an approved record deposits the backing first. The
helper adds the rows that are missing and nothing else; rows already there are
kept and given an output log when they are counted.
"""

from __future__ import annotations

import hashlib
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.models.common import (
    ArtifactKind,
    CalculationType,
    EnergyCorrectionConvention,
    EnergyZeroConvention,
    EvidenceBasis,
    KineticsCalculationRole,
    NetworkSolveCalculationRole,
    RecordReviewStatus,
    StatmechCalculationRole,
    SubmissionRecordType,
    ThermoCalculationRole,
    TransportCalculationRole,
)
from app.services.evidence_basis import PRODUCT_RECORD_TYPES, derive_basis, derive_evidence
from app.services.evidence_basis_recheck import CALCULATION_LINKS
from app.services.network_energy_sources import accepted_energy_source_types

TOP = EvidenceBasis.calculations_with_outputs

_ENERGY_TYPES = ("sp", "opt", "composite")

#: Digest -> bytes of every output log this module attached, for a test whose store is asked for them.
BACKING_LOGS: dict[str, bytes] = {}


def _rows(session: Session, sql: str, **params) -> list:
    return list(session.execute(text(sql), params))


def _calc(session: Session, *, type_: CalculationType, entry: int | None = None, ts_entry: int | None = None) -> int:
    from tests.services.scientific_read._factories import make_calculation

    return make_calculation(session, type=type_, species_entry_id=entry, transition_state_entry_id=ts_entry).id


def store_energies(session: Session, calculation_ids) -> None:
    """Give each single point, optimisation and composite among the calculations an energy value unless it has one.

    A calculation that was approved is frozen and is left as it is.
    """
    ids = sorted({i for i in calculation_ids if i is not None})
    if ids:
        frozen = {
            row[0]
            for row in _rows(
                session,
                "SELECT record_id FROM record_review WHERE record_type = 'calculation' AND record_id = ANY(:ids) "
                "AND first_approved_at IS NOT NULL",
                ids=ids,
            )
        }
        ids = [i for i in ids if i not in frozen]
    if not ids:
        return
    session.execute(
        text(
            "INSERT INTO calc_sp_result (calculation_id, electronic_energy_hartree) "
            "SELECT c.id, -1.0 FROM calculation c WHERE c.id = ANY(:ids) AND c.type = 'sp' "
            "ON CONFLICT (calculation_id) DO UPDATE SET electronic_energy_hartree = "
            "COALESCE(calc_sp_result.electronic_energy_hartree, -1.0)"
        ),
        {"ids": ids},
    )
    session.execute(
        text(
            "INSERT INTO calc_opt_result (calculation_id, final_energy_hartree) "
            "SELECT c.id, -1.0 FROM calculation c WHERE c.id = ANY(:ids) AND c.type = 'opt' "
            "ON CONFLICT (calculation_id) DO UPDATE SET final_energy_hartree = "
            "COALESCE(calc_opt_result.final_energy_hartree, -1.0)"
        ),
        {"ids": ids},
    )
    session.execute(
        text(
            "INSERT INTO calc_composite_result (calculation_id, assembly, electronic_energy_hartree) "
            "SELECT c.id, 'program_run', -1.0 FROM calculation c WHERE c.id = ANY(:ids) AND c.type = 'composite' "
            "ON CONFLICT (calculation_id) DO UPDATE SET electronic_energy_hartree = -1.0 "
            "WHERE calc_composite_result.electronic_energy_hartree IS NULL AND calc_composite_result.e0_hartree IS NULL"
        ),
        {"ids": ids},
    )
    session.flush()


def log_calculations(session: Session, calculation_ids, *, energies: bool = True) -> None:
    """Give each calculation an output log and an energy unless it has them; an assembled composite through its inputs.

    ``energies=False`` leaves a calculation without an energy as it is.
    """
    from app.db.models.calculation import CalculationArtifact

    ids = sorted({i for i in calculation_ids if i is not None})
    if not ids:
        return
    inputs = [
        row[0]
        for row in _rows(
            session,
            "SELECT li.input_calculation_id FROM calc_composite_input li "
            "JOIN calc_composite_result lr ON lr.calculation_id = li.calculation_id AND lr.assembly = 'assembled' "
            "WHERE li.calculation_id = ANY(:ids)",
            ids=ids,
        )
    ]
    ids = sorted(set(ids) | set(inputs))
    if energies:
        store_energies(session, ids)
    logged = {
        row[0]
        for row in _rows(
            session,
            "SELECT calculation_id FROM calculation_artifact WHERE calculation_id = ANY(:ids) AND kind = 'output_log'",
            ids=ids,
        )
    }
    for calculation_id in ids:
        if calculation_id in logged:
            continue
        content = f"output log of calculation {calculation_id}\n".encode()
        sha256 = hashlib.sha256(content).hexdigest()
        BACKING_LOGS[sha256] = content
        session.add(
            CalculationArtifact(
                calculation_id=calculation_id,
                kind=ArtifactKind.output_log,
                uri=f"s3://bucket/backing/{calculation_id}/output.log",
                sha256=sha256,
                bytes=len(content),
                filename="output.log",
            )
        )
    session.flush()


def _species_product(session: Session, record_type: SubmissionRecordType, record_id: int) -> None:
    from app.db.models.statmech import StatmechSourceCalculation
    from app.db.models.thermo import ThermoSourceCalculation

    if record_type is SubmissionRecordType.statmech:
        entry, ts_entry = _rows(
            session, "SELECT species_entry_id, transition_state_entry_id FROM statmech WHERE id = :id", id=record_id
        )[0]
        links = _rows(
            session,
            "SELECT l.role::text, c.id, c.type::text FROM statmech_source_calculation l "
            "JOIN calculation c ON c.id = l.calculation_id WHERE l.statmech_id = :id "
            "AND (c.species_entry_id = :entry OR c.transition_state_entry_id = :ts_entry)",
            id=record_id,
            entry=entry,
            ts_entry=ts_entry,
        )
    else:
        entry, ts_entry = _rows(session, "SELECT species_entry_id FROM thermo WHERE id = :id", id=record_id)[0][0], None
        links = _rows(
            session,
            "SELECT l.role::text, c.id, c.type::text FROM thermo_source_calculation l "
            "JOIN calculation c ON c.id = l.calculation_id "
            "WHERE l.thermo_id = :id AND c.species_entry_id = :entry "
            "UNION ALL "
            "SELECT l.role::text, c.id, c.type::text FROM thermo t "
            "JOIN statmech s ON s.id = t.statmech_id AND s.species_entry_id = t.species_entry_id "
            "JOIN statmech_source_calculation l ON l.statmech_id = s.id "
            "JOIN calculation c ON c.id = l.calculation_id "
            "WHERE t.id = :id AND c.species_entry_id = :entry",
            id=record_id,
            entry=entry,
        )
    energy = [cid for role, cid, type_ in links if role in ("sp", "composite") and type_ in _ENERGY_TYPES]
    freq = [cid for role, cid, type_ in links if role == "freq" and type_ == "freq"]

    def link(calculation_id: int, role: str) -> None:
        if record_type is SubmissionRecordType.statmech:
            session.add(
                StatmechSourceCalculation(
                    statmech_id=record_id, calculation_id=calculation_id, role=StatmechCalculationRole(role)
                )
            )
        else:
            session.add(
                ThermoSourceCalculation(
                    thermo_id=record_id, calculation_id=calculation_id, role=ThermoCalculationRole(role)
                )
            )
        session.flush()

    if not energy:
        energy.append(_calc(session, type_=CalculationType.sp, entry=entry, ts_entry=ts_entry))
        link(energy[-1], "sp")
    log_calculations(session, energy + freq)
    # A single atom needs the energy only.
    if not freq and derive_basis(session, record_type, [record_id])[record_id] is not TOP:
        freq.append(_calc(session, type_=CalculationType.freq, entry=entry, ts_entry=ts_entry))
        link(freq[-1], "freq")
        log_calculations(session, freq)


def _transport(session: Session, record_id: int) -> None:
    from app.db.models.transport import TransportSourceCalculation

    entry = _rows(session, "SELECT species_entry_id FROM transport WHERE id = :id", id=record_id)[0][0]
    owned = [
        row[0]
        for row in _rows(
            session,
            "SELECT c.id FROM transport_source_calculation l JOIN calculation c ON c.id = l.calculation_id "
            "WHERE l.transport_id = :id AND l.role = 'full_transport' AND c.species_entry_id = :entry",
            id=record_id,
            entry=entry,
        )
    ]
    if not owned:
        owned.append(_calc(session, type_=CalculationType.sp, entry=entry))
        session.add(
            TransportSourceCalculation(
                transport_id=record_id, calculation_id=owned[-1], role=TransportCalculationRole.full_transport
            )
        )
        session.flush()
    log_calculations(session, owned)


def _kinetics(session: Session, record_id: int) -> None:
    from app.db.models.kinetics import KineticsSourceCalculation
    from app.db.models.transition_state import TransitionState, TransitionStateEntry

    reaction_entry = _rows(session, "SELECT reaction_entry_id FROM kinetics WHERE id = :id", id=record_id)[0][0]
    sides: dict[str, set[int]] = {"reactant": set(), "product": set()}
    for role, entry in _rows(
        session,
        "SELECT role::text, species_entry_id FROM reaction_entry_structure_participant WHERE reaction_entry_id = :id",
        id=reaction_entry,
    ):
        sides[role].add(entry)
    assert sides["reactant"] and sides["product"], (
        "a kinetics record on a reaction entry without stored reactants and products cannot be backed"
    )
    links = _rows(
        session,
        "SELECT l.role::text, c.id, c.type::text, c.species_entry_id, c.transition_state_entry_id, "
        "ts.reaction_entry_id FROM kinetics_source_calculation l JOIN calculation c ON c.id = l.calculation_id "
        "LEFT JOIN transition_state_entry tse ON tse.id = c.transition_state_entry_id "
        "LEFT JOIN transition_state ts ON ts.id = tse.transition_state_id WHERE l.kinetics_id = :id",
        id=record_id,
    )
    counted: list[int] = []

    def link(calculation_id: int, role: str) -> None:
        session.add(
            KineticsSourceCalculation(
                kinetics_id=record_id, calculation_id=calculation_id, role=KineticsCalculationRole(role)
            )
        )
        session.flush()
        counted.append(calculation_id)

    energy_of: dict[int, int] = {}
    freq_of: dict[int, int] = {}
    covered: dict[str, set[int]] = {"reactant": set(), "product": set()}
    for role, cid, type_, entry, ts_entry, ts_reaction_entry in links:
        if ts_entry is not None and ts_reaction_entry == reaction_entry:
            if role == "ts_energy" and type_ in ("sp", "composite"):
                energy_of[ts_entry] = cid
                counted.append(cid)
            if role == "freq" and type_ == "freq":
                freq_of[ts_entry] = cid
                counted.append(cid)
        for side in ("reactant", "product"):
            if role == f"{side}_energy" and type_ in ("sp", "composite") and entry in sides[side]:
                covered[side].add(entry)
                counted.append(cid)
    ts_entries = sorted(set(energy_of) | set(freq_of))
    if ts_entries:
        ts_entry = next((i for i in ts_entries if i in energy_of and i in freq_of), ts_entries[0])
    else:
        found = _rows(
            session,
            "SELECT tse.id FROM transition_state_entry tse JOIN transition_state ts ON ts.id = tse.transition_state_id "
            "WHERE ts.reaction_entry_id = :id ORDER BY tse.id LIMIT 1",
            id=reaction_entry,
        )
        if found:
            ts_entry = found[0][0]
        else:
            ts = TransitionState(reaction_entry_id=reaction_entry)
            session.add(ts)
            session.flush()
            row = TransitionStateEntry(transition_state_id=ts.id, charge=0, multiplicity=2)
            session.add(row)
            session.flush()
            ts_entry = row.id
    if ts_entry not in energy_of:
        link(_calc(session, type_=CalculationType.sp, ts_entry=ts_entry), "ts_energy")
    if ts_entry not in freq_of:
        link(_calc(session, type_=CalculationType.freq, ts_entry=ts_entry), "freq")
    for side in ("reactant", "product"):
        for entry in sorted(sides[side] - covered[side]):
            link(_calc(session, type_=CalculationType.sp, entry=entry), f"{side}_energy")
    log_calculations(session, counted)


def _energy_type(convention: str) -> CalculationType:
    accepted = accepted_energy_source_types(EnergyCorrectionConvention(convention))
    return CalculationType.sp if CalculationType.sp in accepted else sorted(accepted, key=lambda kind: kind.value)[0]


def _network_solve(session: Session, record_id: int) -> None:
    from app.db.models.network_pdep import (
        NetworkSolveChannelBarrier,
        NetworkSolveSourceCalculation,
        NetworkSolveStateEnergy,
        NetworkSolveStateEnergySource,
    )

    network, kind = _rows(session, "SELECT network_id, kind::text FROM network_solve WHERE id = :id", id=record_id)[0]
    assert kind == "computed", "a reported network solve cannot be backed"
    state_sql = "SELECT id, kind::text FROM network_state WHERE network_id = :id ORDER BY id"
    states = _rows(session, state_sql, id=network)
    if not states:
        # The smallest network a solve can state an energy for: one well of one species.
        from app.db.models.common import NetworkStateKind
        from app.db.models.network_pdep import NetworkState, NetworkStateParticipant
        from tests.services.scientific_read._factories import make_species, make_species_entry

        entry = make_species_entry(session, make_species(session))
        well = NetworkState(network_id=network, kind=NetworkStateKind.well, composition_hash=f"backing-{entry.id}")
        session.add(well)
        session.flush()
        session.add(NetworkStateParticipant(state_id=well.id, species_entry_id=entry.id, stoichiometry=1))
        session.flush()
        states = _rows(session, state_sql, id=network)
    counted: list[int] = []
    for state, state_kind in states:
        participants = [
            row[0]
            for row in _rows(
                session,
                "SELECT species_entry_id FROM network_state_participant WHERE state_id = :id ORDER BY species_entry_id",
                id=state,
            )
        ]
        if not participants:
            from app.db.models.network_pdep import NetworkStateParticipant
            from tests.services.scientific_read._factories import make_species, make_species_entry

            added = make_species_entry(session, make_species(session))
            session.add(NetworkStateParticipant(state_id=state, species_entry_id=added.id, stoichiometry=1))
            session.flush()
            participants = [added.id]
        energy = session.get(NetworkSolveStateEnergy, (record_id, state))
        if energy is None:
            energy = NetworkSolveStateEnergy(
                solve_id=record_id,
                state_id=state,
                energy_kj_mol=0.0,
                energy_zero_convention=EnergyZeroConvention.entrance_channel,
                correction_convention=EnergyCorrectionConvention.electronic_plus_zpe,
            )
            session.add(energy)
            session.flush()
        type_ = _energy_type(energy.correction_convention.value)
        accepted = {kind.value for kind in accepted_energy_source_types(energy.correction_convention)}
        direct = _rows(
            session,
            "SELECT c.id, c.species_entry_id, c.type::text FROM calculation c WHERE c.id = :id",
            id=energy.source_calculation_id,
        )
        if len(participants) == 1 and direct and direct[0][1] == participants[0] and direct[0][2] in accepted:
            counted.append(direct[0][0])
        else:
            sourced = {
                entry: cid
                for entry, cid, owner, calc_type in _rows(
                    session,
                    "SELECT x.species_entry_id, c.id, c.species_entry_id, c.type::text "
                    "FROM network_solve_state_energy_source x JOIN calculation c ON c.id = x.calculation_id "
                    "WHERE x.solve_id = :solve AND x.state_id = :state",
                    solve=record_id,
                    state=state,
                )
                if owner == entry and calc_type in accepted
            }
            if len(participants) == 1 and not sourced and energy.source_calculation_id is None:
                energy.source_calculation_id = _calc(session, type_=type_, entry=participants[0])
                session.flush()
                counted.append(energy.source_calculation_id)
            else:
                for entry in participants:
                    if entry not in sourced:
                        sourced[entry] = _calc(session, type_=type_, entry=entry)
                        session.add(
                            NetworkSolveStateEnergySource(
                                solve_id=record_id, state_id=state, species_entry_id=entry, calculation_id=sourced[entry]
                            )
                        )
                        session.flush()
                counted.extend(sourced.values())
        if state_kind == "well":
            freq = _rows(
                session,
                "SELECT c.id FROM network_solve_source_calculation l JOIN calculation c ON c.id = l.calculation_id "
                "WHERE l.solve_id = :solve AND l.role = 'well_freq' AND c.type = 'freq' "
                "AND c.species_entry_id = ANY(:entries)",
                solve=record_id,
                entries=participants,
            )
            if freq:
                counted.extend(row[0] for row in freq)
            else:
                counted.append(_calc(session, type_=CalculationType.freq, entry=participants[0]))
                session.add(
                    NetworkSolveSourceCalculation(
                        solve_id=record_id, calculation_id=counted[-1], role=NetworkSolveCalculationRole.well_freq
                    )
                )
                session.flush()
    for channel, reaction_entry, ts_entry in _rows(
        session,
        "SELECT m.channel_id, m.reaction_entry_id, m.transition_state_entry_id FROM network_channel ch "
        "JOIN network_channel_microreaction m ON m.channel_id = ch.id "
        "WHERE ch.network_id = :id AND m.transition_state_entry_id IS NOT NULL",
        id=network,
    ):
        if session.get(NetworkSolveChannelBarrier, (record_id, channel, reaction_entry, ts_entry)) is None:
            session.add(
                NetworkSolveChannelBarrier(
                    solve_id=record_id,
                    channel_id=channel,
                    reaction_entry_id=reaction_entry,
                    transition_state_entry_id=ts_entry,
                    forward_barrier_kj_mol=100.0,
                    reverse_barrier_kj_mol=70.0,
                    energy_zero_convention=EnergyZeroConvention.entrance_channel,
                    correction_convention=EnergyCorrectionConvention.electronic_plus_zpe,
                )
            )
            session.flush()
    session.expire_all()
    for barrier in session.query(NetworkSolveChannelBarrier).filter_by(solve_id=record_id):
        accepted = {kind.value for kind in accepted_energy_source_types(barrier.correction_convention)}
        source = _rows(
            session,
            "SELECT c.transition_state_entry_id, c.type::text FROM calculation c WHERE c.id = :id",
            id=barrier.source_calculation_id,
        )
        if not (source and source[0][0] == barrier.transition_state_entry_id and source[0][1] in accepted):
            barrier.source_calculation_id = _calc(
                session,
                type_=_energy_type(barrier.correction_convention.value),
                ts_entry=barrier.transition_state_entry_id,
            )
            session.flush()
        counted.append(barrier.source_calculation_id)
        freq = _rows(
            session,
            "SELECT c.id FROM network_solve_source_calculation l JOIN calculation c ON c.id = l.calculation_id "
            "WHERE l.solve_id = :solve AND l.role = 'barrier_freq' AND c.type = 'freq' "
            "AND c.transition_state_entry_id = :ts_entry",
            solve=record_id,
            ts_entry=barrier.transition_state_entry_id,
        )
        if freq:
            counted.extend(row[0] for row in freq)
        else:
            counted.append(_calc(session, type_=CalculationType.freq, ts_entry=barrier.transition_state_entry_id))
            session.add(
                NetworkSolveSourceCalculation(
                    solve_id=record_id, calculation_id=counted[-1], role=NetworkSolveCalculationRole.barrier_freq
                )
            )
            session.flush()
    # Every calculation a solve names for an energy needs its log, whether or not it is the one that sources it.
    counted.extend(
        row[0]
        for row in _rows(
            session,
            "SELECT source_calculation_id FROM network_solve_state_energy "
            "WHERE solve_id = :id AND source_calculation_id IS NOT NULL "
            "UNION SELECT calculation_id FROM network_solve_state_energy_source WHERE solve_id = :id "
            "UNION SELECT source_calculation_id FROM network_solve_channel_barrier "
            "WHERE solve_id = :id AND source_calculation_id IS NOT NULL",
            id=record_id,
        )
    )
    counted.extend(
        row[0]
        for row in _rows(
            session,
            "SELECT i.input_calculation_id FROM calc_composite_input i "
            "JOIN calc_composite_result r ON r.calculation_id = i.calculation_id AND r.assembly = 'assembled' "
            "WHERE i.calculation_id = ANY(:ids)",
            ids=sorted(set(counted)),
        )
    )
    log_calculations(session, counted)


def back_with_outputs(
    session: Session, record_type: SubmissionRecordType, record_id: int, *, expire: bool = True
) -> EvidenceBasis:
    """Add what the record lacks to be backed by calculations with output logs for every required role.

    Call before the record is approved: a record that was ever approved is frozen.

    Evidence gaps are left as the record states them: a thermo with no target stays gapped, so a test can approve one.

    ``expire`` expires every loaded object afterwards, so relationships read the added rows.

    :returns: the derived basis, always the top value.
    :raises AssertionError: the record cannot be backed, or is not at the top basis afterwards.
    """
    assert record_type in PRODUCT_RECORD_TYPES, f"{record_type.value} records carry no evidence basis"
    session.flush()
    last = _rows(session, "SELECT coalesce(max(id), 0) FROM calculation")[0][0]
    if derive_basis(session, record_type, [record_id]).get(record_id) is not TOP:
        if record_type in (SubmissionRecordType.statmech, SubmissionRecordType.thermo):
            _species_product(session, record_type, record_id)
        elif record_type is SubmissionRecordType.transport:
            _transport(session, record_id)
        elif record_type is SubmissionRecordType.kinetics:
            _kinetics(session, record_id)
        else:
            _network_solve(session, record_id)
        if expire:
            # ``expire=False`` keeps the objects a test holds loaded, so half-set pairs of columns do not flush early.
            session.expire_all()
        ADDED.setdefault((record_type.value, record_id), []).extend(
            row[0] for row in _rows(session, "SELECT id FROM calculation WHERE id > :last ORDER BY id", last=last)
        )
    basis = derive_basis(session, record_type, [record_id]).get(record_id)
    assert basis is TOP, f"{record_type.value} record is backed to {basis}, not to {TOP.value}"
    return basis


def withhold_added(
    session: Session,
    record_type: SubmissionRecordType,
    record_id: int,
    status: RecordReviewStatus = RecordReviewStatus.rejected,
) -> list[int]:
    """Reject the calculations :func:`back_with_outputs` added to a record, as a curator can after approving it.

    The record keeps its basis: the derivation does not read a calculation's review status. A curated read
    then shows only the world's own calculations.

    :returns: the ids of the calculations given the status.
    """
    from tests.services.scientific_read._factories import set_review

    added = ADDED.get((record_type.value, record_id), [])
    for calculation_id in added:
        set_review(session, record_type=SubmissionRecordType.calculation, record_id=calculation_id, status=status)
    release_from_gate(session, record_type, record_id, added)
    return list(added)


#: Per link table, a role no approval waits for: a link in it does not make the record rest on its calculation.
_UNGATED_ROLE = {
    "thermo_source_calculation": "imported",
    "statmech_source_calculation": "imported",
    "kinetics_source_calculation": "irc",
    "transport_source_calculation": "supporting_geometry",
    "network_solve_source_calculation": "master_equation_run",
}


#: Off while a test reads without the withdrawn-source floor (``evidence_rule_only``): the calculations then stay in their roles.
RELEASE_ENABLED = True

#: Link tables without a role whose calculation column is not null: the row goes instead.
_NOT_NULL_LINKS = frozenset({"network_solve_state_energy_source"})


def release_from_gate(session: Session, record_type: SubmissionRecordType, record_id: int, calculation_ids) -> None:
    """Move the links of ``calculation_ids`` on a record to a role no approval waits for.

    Withholding the calculations an approval added would otherwise take the record below the curated floor, since each
    sits in a role the approval waited for. A link that has no role (a solve's state energy, state energy source and
    channel barrier) cites no calculation afterwards, or is gone. The record keeps its stored basis. The links of an approved
    record are frozen, so the update runs with the table triggers off, as the constraint tests do.
    """
    ids = sorted(set(calculation_ids))
    if not RELEASE_ENABLED:
        return
    links = [edge for edge in CALCULATION_LINKS if edge.record_type is record_type]
    if not links or not ids:
        return
    session.flush()
    session.execute(text("SET LOCAL session_replication_role = replica"))
    try:
        for link in links:
            where = f"WHERE {link.record_column} = :record_id AND {link.calculation_column} = ANY(:ids)"
            params: dict = {"record_id": record_id, "ids": ids}
            if link.table in _UNGATED_ROLE:
                statement = f"UPDATE {link.table} SET role = :role {where}"
                params["role"] = _UNGATED_ROLE[link.table]
            elif link.table in _NOT_NULL_LINKS:
                statement = f"DELETE FROM {link.table} {where}"
            else:
                statement = f"UPDATE {link.table} SET {link.calculation_column} = NULL {where}"
            session.execute(text(statement), params)
    finally:
        session.execute(text("SET LOCAL session_replication_role = DEFAULT"))
    session.expire_all()


def back_if_product(session: Session, record_type: SubmissionRecordType, record_id: int) -> None:
    """:func:`back_with_outputs` for a record type that carries an evidence basis; nothing for any other."""
    if record_type in PRODUCT_RECORD_TYPES:
        back_with_outputs(session, record_type, record_id)


def stamped_basis(session: Session, record_type: SubmissionRecordType, record_id: int) -> EvidenceBasis | None:
    """The basis a review row of the record holds: derived for a product record, ``none`` when it does not exist."""
    if record_type not in PRODUCT_RECORD_TYPES:
        return None
    session.flush()
    return derive_basis(session, record_type, [record_id]).get(record_id, EvidenceBasis.none)


def stamped_gaps(session: Session, record_type: SubmissionRecordType, record_id: int) -> list[str] | None:
    """The gap list a review row of the record holds: derived for a product record, none for any other."""
    if record_type not in PRODUCT_RECORD_TYPES:
        return None
    session.flush()
    found = derive_evidence(session, record_type, [record_id]).get(record_id)
    return [gap.value for gap in found.gaps] if found else []


def review_basis(
    session: Session, record_type: SubmissionRecordType, record_id: int, *, backed: bool = True
) -> dict:
    """Keyword arguments that give a directly constructed review row its evidence basis.

    Empty for a record type that carries none. A product record is backed
    first (``backed=False`` leaves it as deposited), and the value is derived.
    """
    if record_type not in PRODUCT_RECORD_TYPES:
        return {}
    if backed:
        back_with_outputs(session, record_type, record_id)
    return {
        "evidence_basis": stamped_basis(session, record_type, record_id),
        "evidence_gaps": stamped_gaps(session, record_type, record_id),
        "basis_checked_at": datetime.now(),
    }


_SOURCES_REVIEWER = "approval_sources_reviewer"


def _sources_reviewer(session: Session):
    """The admin that approves the sources of a record under test: it deposits nothing, so the self-approval rule never fires."""
    from sqlalchemy import select

    from app.db.models.app_user import AppUser
    from app.db.models.common import AppUserRole

    user = session.scalar(select(AppUser).where(AppUser.username == _SOURCES_REVIEWER))
    if user is None:
        user = AppUser(username=_SOURCES_REVIEWER, role=AppUserRole.admin)
        session.add(user)
        session.flush()
    return user


def approve_required_sources(
    session: Session,
    record_type: SubmissionRecordType,
    record_id: int,
    *,
    skip: frozenset[tuple[SubmissionRecordType, int]] = frozenset(),
) -> list[tuple[SubmissionRecordType, int]]:
    """Approve every source a record rests on that is not approved, sources before the records resting on them.

    A product source is backed first, and a calculation is given its output log: an approved calculation is
    frozen. A source the service refuses to approve (rejected, or resting on a rejected identity) is left as it
    is. Those in ``skip`` are left for the caller's own act, and their sources with them.

    :returns: the records approved, in the order they were.
    """
    from app.api.errors import RecordReviewConflict
    from app.services.record_review import set_record_review_status
    from app.services.review_sources import required_sources, review_statuses

    session.flush()
    order: list[tuple[SubmissionRecordType, int]] = []
    seen: set[tuple[SubmissionRecordType, int]] = set(skip)

    def visit(key: tuple[SubmissionRecordType, int]) -> None:
        for source_type, source_id, _role in sorted(required_sources(session, [key]).get(key, ()), key=repr):
            source = (source_type, source_id)
            if source in seen:
                continue
            seen.add(source)
            if source_type in PRODUCT_RECORD_TYPES:
                back_with_outputs(session, source_type, source_id)
            visit(source)
            order.append(source)

    visit((record_type, record_id))
    open_statuses = {RecordReviewStatus.not_reviewed, RecordReviewStatus.under_review, RecordReviewStatus.deprecated}
    status = review_statuses(session, order)
    todo = [key for key in order if status.get(key, RecordReviewStatus.not_reviewed) in open_statuses]
    log_calculations(session, [i for t, i in todo if t is SubmissionRecordType.calculation])
    reviewer = _sources_reviewer(session)
    approved: list[tuple[SubmissionRecordType, int]] = []
    for source_type, source_id in todo:
        try:
            with session.begin_nested():
                set_record_review_status(
                    session,
                    record_type=source_type,
                    record_id=source_id,
                    status=RecordReviewStatus.approved,
                    actor=reviewer,
                )
        except RecordReviewConflict:
            continue
        approved.append((source_type, source_id))
    return approved


def approve_sources_of_approved_products(session: Session) -> list[tuple[SubmissionRecordType, int]]:
    """Approve every source that an approved product record in the session rests on.

    For a fixture that commits: the database refuses, at commit, an approved record over an unapproved source.
    """
    from sqlalchemy import select

    from app.db.models.record_review import RecordReview

    session.flush()
    products = session.execute(
        select(RecordReview.record_type, RecordReview.record_id)
        .where(
            RecordReview.status == RecordReviewStatus.approved,
            RecordReview.record_type.in_(PRODUCT_RECORD_TYPES),
        )
        .order_by(RecordReview.record_type, RecordReview.record_id)
    ).all()
    approved: list[tuple[SubmissionRecordType, int]] = []
    for record_type, record_id in products:
        approved.extend(approve_required_sources(session, record_type, record_id))
    return approved


def approve_with_open_sources(
    session: Session, record_type: SubmissionRecordType, record_id: int, actor
) -> list[tuple[SubmissionRecordType, int]]:
    """Approve a record through the service, approving its sources for that call alone.

    Each source goes back to the status it had, so a test can change one after the approval, as a record approved
    before the gate can.

    :returns: the sources approved and put back.
    """
    from sqlalchemy import select

    from app.db.models.record_review import RecordReview
    from app.services.record_review import set_record_review_status
    from tests.services.scientific_read._factories import set_review

    session.flush()
    before = {(row.record_type, row.record_id): row.status for row in session.scalars(select(RecordReview))}
    sources = approve_required_sources(session, record_type, record_id)
    set_record_review_status(
        session, record_type=record_type, record_id=record_id, status=RecordReviewStatus.approved, actor=actor
    )
    for source_type, source_id in sources:
        status = before.get((source_type, source_id), RecordReviewStatus.not_reviewed)
        set_review(session, record_type=source_type, record_id=source_id, status=status)
    session.expire_all()
    return sources


def approve_in_the_database(session: Session, record_type: SubmissionRecordType, record_id: int, actor) -> None:
    """Approve a record by writing its review row, as an approval made before the source gate stands.

    Its sources keep the status they have, so a test can change one afterwards. The record's review row is made
    first and its basis derived again; no status event is written.
    """
    from sqlalchemy import text as sql

    from app.services.evidence_basis_recheck import recheck_records
    from app.services.record_review import ensure_record_review

    review = ensure_record_review(session, record_type=record_type, record_id=record_id)
    if record_type in PRODUCT_RECORD_TYPES:
        recheck_records(session, {record_type: [record_id]})
    session.execute(
        sql(
            "UPDATE record_review SET status = 'approved', reviewed_by = :u, reviewed_at = now(), "
            "first_approved_at = now() WHERE id = :r"
        ),
        {"u": getattr(actor, "id", actor), "r": review.id},
    )
    session.expire_all()


def back_before_approval(session: Session, record_type: SubmissionRecordType, record_id: int, status) -> None:
    """Back a product record that is about to be approved and approve what it rests on; nothing for another status or type."""
    if getattr(status, "value", status) == "approved":
        back_if_product(session, record_type, record_id)
        if record_type in PRODUCT_RECORD_TYPES:
            approve_required_sources(session, record_type, record_id)


_STORED: set[str] = set()
#: The calculations added per backed record, keyed by record type value and id.
ADDED: dict[tuple[str, int], list[int]] = {}


def store_backing_logs(since: frozenset[str] | None = None) -> None:
    """Put the bytes of the output logs attached so far in the artifact store, for a test that reads them back.

    With ``since``, a snapshot of :data:`BACKING_LOGS` keys, only the logs attached after it are stored.
    """
    from app.services.artifact_storage import store_artifact

    for sha256, content in list(BACKING_LOGS.items()):
        if since is not None and sha256 in since:
            continue
        if sha256 not in _STORED:
            store_artifact(content, sha256)
            _STORED.add(sha256)


def back_submission(session: Session, submission_id: int, *, link_calculations: bool = False) -> None:
    """Back every product record a submission links, so that approving the submission approves them.

    The sources of those records that the submission does not link are approved here, as another submission's are.
    With ``link_calculations`` the added calculations are linked to the submission too, as a deposit's own are, and
    are approved by its approval.
    """
    from app.db.models.submission import SubmissionRecordLink

    rows = _rows(
        session,
        "SELECT record_type::text, record_id FROM submission_record_link WHERE submission_id = :id ORDER BY 1, 2",
        id=submission_id,
    )
    last = _rows(session, "SELECT coalesce(max(id), 0) FROM calculation")[0][0]
    for record_type, record_id in rows:
        back_if_product(session, SubmissionRecordType(record_type), record_id)
    if link_calculations:
        for (calculation_id,) in _rows(session, "SELECT id FROM calculation WHERE id > :last ORDER BY id", last=last):
            session.add(
                SubmissionRecordLink(
                    submission_id=submission_id,
                    record_type=SubmissionRecordType.calculation,
                    record_id=calculation_id,
                )
            )
        session.flush()
    linked = {(SubmissionRecordType(record_type), record_id) for record_type, record_id in _rows(
        session,
        "SELECT record_type::text, record_id FROM submission_record_link WHERE submission_id = :id",
        id=submission_id,
    )}
    for record_type, record_id in sorted(linked, key=lambda key: (key[0].value, key[1])):
        if record_type in PRODUCT_RECORD_TYPES:
            approve_required_sources(session, record_type, record_id, skip=frozenset(linked))


def withhold_added_if_product(session: Session, record_type: SubmissionRecordType, record_id: int) -> None:
    """Reject the calculations added to back an approved product record; other record types have none."""
    if record_type in PRODUCT_RECORD_TYPES:
        withhold_added(session, record_type, record_id)


def back_deposited_records(session: Session) -> int:
    """Back every product record in the database that is not calculation-backed yet, and re-derive its stored basis.

    For a test that deposits through the API and then reads: a deposit with no output files is reference tier, which is
    not what such a test is about. An approved record is left as it is. Returns how many records were backed.
    """
    from app.services.evidence_basis_recheck import recheck_records

    session.flush()
    rows = _rows(
        session,
        "SELECT record_type::text, record_id FROM record_review WHERE record_type IN "
        "('statmech','thermo','kinetics','transport','network_solve') AND status <> 'approved' "
        "AND evidence_basis IS DISTINCT FROM 'calculations_with_outputs' ORDER BY 1, 2",
    )
    by_type: dict[SubmissionRecordType, list[int]] = {}
    for record_type, record_id in rows:
        kind = SubmissionRecordType(record_type)
        back_with_outputs(session, kind, record_id, expire=False)
        by_type.setdefault(kind, []).append(record_id)
    if by_type:
        session.expire_all()
        recheck_records(session, by_type)
    return len(rows)


def stamp_all_scientific(session: Session) -> int:
    """Set the stored basis of every product record that is not approved to the scientific one, adding nothing.

    For a test that builds its own evidence and reads it through the API: what it asserts is about that evidence, so
    the records must not be left out as reference tier, and adding calculations would change what it counts. The
    stored value then differs from the derived one, so a test of the stored basis does not use this.
    """
    session.flush()
    result = session.execute(
        text(
            "UPDATE record_review SET evidence_basis = 'calculations_with_outputs' "
            "WHERE record_type IN ('statmech','thermo','kinetics','transport','network_solve') "
            "AND status <> 'approved' AND evidence_basis IS DISTINCT FROM 'calculations_with_outputs'"
        )
    )
    session.expire_all()
    return result.rowcount
