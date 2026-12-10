"""Approving a product record needs every source it rests on approved; identities never gate.

Covers the single-record route for each product type, the roles and edges that gate, and those that do not.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select, text

from app.db.models.common import (
    CalculationType,
    NetworkChannelRateTreatment,
    NetworkKineticsModelKind,
    NetworkStateKind,
    RecordReviewStatus,
    SubmissionRecordType,
)
from app.db.models.kinetics import (
    KineticsDetermination,
    KineticsInterpretationAssignment,
    KineticsTunnelingApplication,
)
from app.db.models.species import SpeciesEntry
from app.db.models.network_pdep import NetworkChannelMicroReaction, NetworkSolveChannelTreatment, NetworkSolveTransport
from app.services.record_refs import resolve_record_public_refs
from tests._approval_sources_world import (
    T,
    approve,
    approve_calculations,
    entry,
    extra_calculation,
    linked_calculations,
    reaction_world,
    solve_with_hp_kinetics,
    solve_with_path,
    review_status,
    sources_of,
)
from tests.services.scientific_read._backing import back_with_outputs, log_calculations
from tests.services.scientific_read._factories import (
    attach_statmech_torsion,
    bare,
    make_calculation,
    make_conformer_group,
    make_kinetics,
    make_literature,
    make_network,
    make_network_channel,
    make_network_kinetics,
    make_network_solve,
    make_network_state,
    make_statmech,
    make_thermo_scalar,
    make_transition_state_entry,
    make_transport,
    set_review,
)


def _patch(client, record_type: SubmissionRecordType, record_id: int, status: str = "approved"):
    return client.patch(f"/api/v1/record-reviews/{record_type.value}/{record_id}", json={"status": status})


def _ref(session, record_type: SubmissionRecordType, record_id: int) -> str:
    return resolve_record_public_refs(session, [(record_type, record_id)])[(record_type, record_id)]


def _unchanged_row(session, record_type: SubmissionRecordType, record_id: int) -> tuple:
    session.expire_all()
    row = session.execute(
        text(
            "SELECT r.status::text, r.reviewed_by, r.first_approved_at, "
            "(SELECT count(*) FROM record_review_event e WHERE e.record_review_id = r.id) "
            "FROM record_review r WHERE r.record_type = CAST(:t AS submission_record_type) AND r.record_id = :i"
        ),
        {"t": record_type.value, "i": record_id},
    ).one()
    return tuple(row)


def _no_row_ids(value) -> bool:
    if isinstance(value, dict):
        return all(_no_row_ids(v) for v in value.values())
    if isinstance(value, list):
        return all(_no_row_ids(v) for v in value)
    return not isinstance(value, int) or isinstance(value, bool)


def _refused(resp, session, record_type: SubmissionRecordType, record_id: int, *, sources: list[tuple]) -> dict:
    """Assert a ``required_sources_not_approved`` refusal naming exactly ``sources`` (type, id, role, status)."""
    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["code"] == "required_sources_not_approved"
    assert body["context"] == {
        "record_type": record_type.value,
        "record_ref": _ref(session, record_type, record_id),
        "required_sources": [
            {
                "record_type": source_type.value,
                "record_ref": _ref(session, source_type, source_id),
                "role": role,
                "review_status": status,
            }
            for source_type, source_id, role, status in sources
        ],
    }
    assert _no_row_ids(body["context"])
    return body


# -- worlds ----------------------------------------------------------------------------------------------------------


def _thermo(session):
    return make_thermo_scalar(session, species_entry=entry(session))


def _kinetics(session):
    reaction_entry, ts, tse = reaction_world(session)
    kinetics = make_kinetics(session, reaction_entry=reaction_entry)
    return kinetics, reaction_entry, ts, tse


def _solve(session):
    return make_network_solve(session, network=make_network(session))


# -- thermo ----------------------------------------------------------------------------------------------------------


def test_thermo_approval_refused_while_freq_not_reviewed(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    thermo = _thermo(db_session)
    (freq,) = approve_calculations(db_session, T.thermo, thermo.id, leave_roles=frozenset({"freq"}))
    before = _unchanged_row(db_session, T.thermo, thermo.id)

    resp = _patch(client, T.thermo, thermo.id)

    _refused(resp, db_session, T.thermo, thermo.id, sources=[(T.calculation, freq, "freq", "not_reviewed")])
    assert _unchanged_row(db_session, T.thermo, thermo.id) == before
    assert before[0:3] == ("not_reviewed", None, None)


def test_thermo_approval_allowed_once_sources_approved(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    thermo = _thermo(db_session)
    (freq,) = approve_calculations(db_session, T.thermo, thermo.id, leave_roles=frozenset({"freq"}))
    assert _patch(client, T.thermo, thermo.id).status_code == 409

    approve(db_session, T.calculation, freq)
    resp = _patch(client, T.thermo, thermo.id)

    assert resp.status_code == 200, resp.text
    assert review_status(db_session, T.thermo, thermo.id) == "approved"


def test_identities_never_gate(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    thermo = _thermo(db_session)
    group = make_conformer_group(db_session, thermo.species_entry)
    db_session.execute(
        text(
            "UPDATE thermo SET thermodynamic_target_kind = 'single_conformer', target_conformer_group_id = :g WHERE id = :i"
        ),
        {"g": group.id, "i": thermo.id},
    )
    approve_calculations(db_session, T.thermo, thermo.id)
    assert review_status(db_session, T.species_entry, thermo.species_entry_id) in (None, "not_reviewed")
    assert review_status(db_session, T.conformer_group, group.id) in (None, "not_reviewed")

    resp = _patch(client, T.thermo, thermo.id)

    assert resp.status_code == 200, resp.text
    assert review_status(db_session, T.species_entry, thermo.species_entry_id) in (None, "not_reviewed")


def test_identities_of_kinetics_and_a_solve_never_gate(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    kinetics, reaction_entry, _ts, _tse = _kinetics(db_session)
    approve_calculations(db_session, T.kinetics, kinetics.id)
    solve = _solve(db_session)
    approve_calculations(db_session, T.network_solve, solve.id)

    assert _patch(client, T.kinetics, kinetics.id).status_code == 200
    assert _patch(client, T.network_solve, solve.id).status_code == 200
    assert review_status(db_session, T.reaction_entry, reaction_entry.id) in (None, "not_reviewed")
    assert review_status(db_session, T.network, solve.network_id) in (None, "not_reviewed")


@pytest.mark.parametrize("status", ["not_reviewed", "under_review", "rejected", "deprecated"])
def test_a_source_in_any_unapproved_status_refuses(client, db_session, login_as, _api_curator_user, status) -> None:
    login_as(_api_curator_user)
    thermo = _thermo(db_session)
    (freq,) = approve_calculations(db_session, T.thermo, thermo.id, leave_roles=frozenset({"freq"}))
    set_review(db_session, record_type=T.calculation, record_id=freq, status=RecordReviewStatus(status))

    resp = _patch(client, T.thermo, thermo.id)

    _refused(resp, db_session, T.thermo, thermo.id, sources=[(T.calculation, freq, "freq", status)])


def test_restamp_not_refused(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    thermo = _thermo(db_session)
    approve_calculations(db_session, T.thermo, thermo.id)
    assert _patch(client, T.thermo, thermo.id).status_code == 200
    freq = next(c for c, role in linked_calculations(db_session, T.thermo, thermo.id) if role == "freq")
    set_review(db_session, record_type=T.calculation, record_id=freq, status=RecordReviewStatus.under_review)

    resp = _patch(client, T.thermo, thermo.id)

    assert resp.status_code == 200, resp.text
    assert review_status(db_session, T.thermo, thermo.id) == "approved"


def test_deprecated_to_approved_refused(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    thermo = _thermo(db_session)
    approve_calculations(db_session, T.thermo, thermo.id)
    assert _patch(client, T.thermo, thermo.id).status_code == 200
    assert _patch(client, T.thermo, thermo.id, "deprecated").status_code == 200
    freq = next(c for c, role in linked_calculations(db_session, T.thermo, thermo.id) if role == "freq")
    set_review(db_session, record_type=T.calculation, record_id=freq, status=RecordReviewStatus.under_review)

    resp = _patch(client, T.thermo, thermo.id)

    _refused(resp, db_session, T.thermo, thermo.id, sources=[(T.calculation, freq, "freq", "under_review")])


def test_imported_link_never_gates_thermo(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    thermo = _thermo(db_session)
    extra_calculation(
        db_session, T.thermo, thermo.id, role="imported", owner={"species_entry_id": thermo.species_entry_id}
    )
    approve_calculations(db_session, T.thermo, thermo.id, leave_roles=frozenset({"imported"}))

    resp = _patch(client, T.thermo, thermo.id)

    assert resp.status_code == 200, resp.text


@pytest.mark.parametrize("role", ["opt", "freq", "sp", "composite"])
def test_every_thermo_role_but_imported_gates(client, db_session, login_as, _api_curator_user, role) -> None:
    login_as(_api_curator_user)
    thermo = _thermo(db_session)
    extra = extra_calculation(
        db_session, T.thermo, thermo.id, role=role, owner={"species_entry_id": thermo.species_entry_id}
    )
    approve_calculations(db_session, T.thermo, thermo.id, leave_ids=frozenset({extra.id}))

    resp = _patch(client, T.thermo, thermo.id)

    _refused(resp, db_session, T.thermo, thermo.id, sources=[(T.calculation, extra.id, role, "not_reviewed")])


def test_composite_inputs_never_gate(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    thermo = _thermo(db_session)
    owner = {"species_entry_id": thermo.species_entry_id}
    composite = extra_calculation(db_session, T.thermo, thermo.id, role="composite", owner=owner)
    part = make_calculation(db_session, **owner)
    db_session.execute(
        text("INSERT INTO calc_composite_input (calculation_id, input_calculation_id, term_position, slot) VALUES (:c, :p, 0, 'value')"),
        {"c": composite.id, "p": part.id},
    )
    approve_calculations(db_session, T.thermo, thermo.id)

    resp = _patch(client, T.thermo, thermo.id)

    assert resp.status_code == 200, resp.text
    assert review_status(db_session, T.calculation, part.id) in (None, "not_reviewed")


def test_cited_statmech_gates_thermo(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    species_entry = entry(db_session)
    statmech = make_statmech(db_session, species_entry=species_entry)
    thermo = make_thermo_scalar(db_session, species_entry=species_entry, statmech_id=statmech.id)
    back_with_outputs(db_session, T.thermo, thermo.id)
    approve_calculations(db_session, T.thermo, thermo.id)

    resp = _patch(client, T.thermo, thermo.id)

    _refused(resp, db_session, T.thermo, thermo.id, sources=[(T.statmech, statmech.id, "statmech", "not_reviewed")])

    approve(db_session, T.statmech, statmech.id)
    assert _patch(client, T.thermo, thermo.id).status_code == 200


# -- statmech --------------------------------------------------------------------------------------------------------


def test_statmech_source_calculations_gate(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    statmech = make_statmech(db_session, species_entry=entry(db_session))
    (freq,) = approve_calculations(db_session, T.statmech, statmech.id, leave_roles=frozenset({"freq"}))

    resp = _patch(client, T.statmech, statmech.id)

    _refused(resp, db_session, T.statmech, statmech.id, sources=[(T.calculation, freq, "freq", "not_reviewed")])
    approve(db_session, T.calculation, freq)
    assert _patch(client, T.statmech, statmech.id).status_code == 200


def test_imported_link_never_gates_statmech(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    statmech = make_statmech(db_session, species_entry=entry(db_session))
    extra_calculation(
        db_session, T.statmech, statmech.id, role="imported", owner={"species_entry_id": statmech.species_entry_id}
    )
    approve_calculations(db_session, T.statmech, statmech.id, leave_roles=frozenset({"imported"}))

    assert _patch(client, T.statmech, statmech.id).status_code == 200


@pytest.mark.parametrize("role", ["opt", "sp", "scan", "composite"])
def test_every_statmech_role_but_imported_gates(client, db_session, login_as, _api_curator_user, role) -> None:
    login_as(_api_curator_user)
    statmech = make_statmech(db_session, species_entry=entry(db_session))
    extra = extra_calculation(
        db_session, T.statmech, statmech.id, role=role, owner={"species_entry_id": statmech.species_entry_id}
    )
    approve_calculations(db_session, T.statmech, statmech.id, leave_ids=frozenset({extra.id}))

    resp = _patch(client, T.statmech, statmech.id)

    _refused(resp, db_session, T.statmech, statmech.id, sources=[(T.calculation, extra.id, role, "not_reviewed")])


def test_statmech_torsion_scan_gates(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    statmech = make_statmech(db_session, species_entry=entry(db_session))
    scan = make_calculation(db_session, species_entry_id=statmech.species_entry_id)
    attach_statmech_torsion(db_session, statmech=statmech, source_scan_calculation=scan)
    approve_calculations(db_session, T.statmech, statmech.id)

    resp = _patch(client, T.statmech, statmech.id)

    _refused(resp, db_session, T.statmech, statmech.id, sources=[(T.calculation, scan.id, "torsion_scan", "not_reviewed")])


def test_ts_statmech_ts_entry_gates(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    _rxe, _ts, tse = reaction_world(db_session)
    statmech = bare(make_statmech)(db_session, species_entry=entry(db_session))
    db_session.execute(
        text("UPDATE statmech SET species_entry_id = NULL, transition_state_entry_id = :t WHERE id = :i"),
        {"t": tse.id, "i": statmech.id},
    )
    db_session.expire_all()
    back_with_outputs(db_session, T.statmech, statmech.id)
    approve_calculations(db_session, T.statmech, statmech.id, approve_ts=False)

    resp = _patch(client, T.statmech, statmech.id)

    _refused(resp, db_session, T.statmech, statmech.id, sources=[(T.transition_state_entry, tse.id, "transition_state", "not_reviewed")])
    approve(db_session, T.transition_state_entry, tse.id)
    assert _patch(client, T.statmech, statmech.id).status_code == 200


# -- transport -------------------------------------------------------------------------------------------------------


def test_transport_full_transport_gates(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    transport = make_transport(db_session, species_entry=entry(db_session))
    (full,) = approve_calculations(db_session, T.transport, transport.id, leave_roles=frozenset({"full_transport"}))

    resp = _patch(client, T.transport, transport.id)

    _refused(resp, db_session, T.transport, transport.id, sources=[(T.calculation, full, "full_transport", "not_reviewed")])
    approve(db_session, T.calculation, full)
    assert _patch(client, T.transport, transport.id).status_code == 200


@pytest.mark.parametrize("role", ["dipole", "polarizability", "supporting_geometry"])
def test_other_transport_roles_do_not_gate(client, db_session, login_as, _api_curator_user, role) -> None:
    login_as(_api_curator_user)
    transport = make_transport(db_session, species_entry=entry(db_session))
    extra_calculation(
        db_session, T.transport, transport.id, role=role, owner={"species_entry_id": transport.species_entry_id}
    )
    approve_calculations(db_session, T.transport, transport.id, leave_roles=frozenset({role}))

    assert _patch(client, T.transport, transport.id).status_code == 200


# -- kinetics --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["reactant_energy", "product_energy", "ts_energy", "freq"])
def test_kinetics_required_role_gates(client, db_session, login_as, _api_curator_user, role) -> None:
    login_as(_api_curator_user)
    kinetics, *_ = _kinetics(db_session)
    left = approve_calculations(db_session, T.kinetics, kinetics.id, leave_roles=frozenset({role}))
    assert left

    resp = _patch(client, T.kinetics, kinetics.id)

    _refused(
        resp,
        db_session,
        T.kinetics,
        kinetics.id,
        sources=sorted(
            [(T.calculation, c, role, "not_reviewed") for c in left], key=lambda s: (s[0].value, _ref(db_session, s[0], s[1]))
        ),
    )


@pytest.mark.parametrize("role", ["irc", "master_equation", "fit_source"])
def test_kinetics_other_roles_do_not_gate(client, db_session, login_as, _api_curator_user, role) -> None:
    login_as(_api_curator_user)
    kinetics, *_ = _kinetics(db_session)
    extra_calculation(db_session, T.kinetics, kinetics.id, role=role, owner={})
    approve_calculations(db_session, T.kinetics, kinetics.id, leave_roles=frozenset({role}))

    assert _patch(client, T.kinetics, kinetics.id).status_code == 200


def test_kinetics_ts_calculation_ts_entry_gates(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    kinetics, _rxe, _ts, tse = _kinetics(db_session)
    approve_calculations(db_session, T.kinetics, kinetics.id, approve_ts=False)

    resp = _patch(client, T.kinetics, kinetics.id)

    _refused(
        resp,
        db_session,
        T.kinetics,
        kinetics.id,
        sources=[(T.transition_state_entry, tse.id, "ts_calculation_transition_state", "not_reviewed")],
    )
    approve(db_session, T.transition_state_entry, tse.id)
    assert _patch(client, T.kinetics, kinetics.id).status_code == 200


def _other_ts_entry(session, ts):
    return make_transition_state_entry(session, transition_state=ts, multiplicity=4)


def _interpretation(session, kinetics, statmech_id: int, ts_entry_id: int) -> None:
    session.add(
        KineticsInterpretationAssignment(
            kinetics_id=kinetics.id,
            subject_key="transition_state",
            role="transition_state",
            statmech_id=statmech_id,
            transition_state_entry_id=ts_entry_id,
            ensemble_policy="lowest_energy_conformer",
            standard_state_convention="ideal_gas_1_bar",
            degeneracy_interpretation="reaction_path_degeneracy",
        )
    )
    session.flush()


def _determination(session, kinetics, reaction_entry, ts_entry_id: int) -> None:
    from app.db.models.common import KineticsDeterminationTargetKind, KineticsDirection, KineticsRepresentationRole

    determination = KineticsDetermination(
        reaction_entry_id=reaction_entry.id,
        direction=KineticsDirection.forward,
        target_kind=KineticsDeterminationTargetKind.resolved_channel,
        target_transition_state_entry_id=ts_entry_id,
        literature_id=make_literature(session).id,
        determination_key=f"approval-sources-{ts_entry_id}",
        identity_hash=f"{ts_entry_id:064d}",
    )
    session.add(determination)
    session.flush()
    kinetics.determination_id = determination.id
    kinetics.representation_role = KineticsRepresentationRole.complete
    session.flush()


def _tunneling(session, kinetics, ts_entry_id: int) -> None:
    session.add(KineticsTunnelingApplication(kinetics_id=kinetics.id, model="wigner", transition_state_entry_id=ts_entry_id))
    session.flush()


@pytest.mark.parametrize("edge", ["interpretation", "determination", "tunneling"])
def test_kinetics_ts_entry_gates(client, db_session, login_as, _api_curator_user, edge) -> None:
    login_as(_api_curator_user)
    kinetics, rxe, ts, _tse = _kinetics(db_session)
    other = _other_ts_entry(db_session, ts)
    statmech = make_statmech(db_session, species_entry=entry(db_session))
    approve(db_session, T.statmech, statmech.id)
    if edge == "interpretation":
        _interpretation(db_session, kinetics, statmech.id, other.id)
    elif edge == "determination":
        _determination(db_session, kinetics, rxe, other.id)
    else:
        _tunneling(db_session, kinetics, other.id)
    approve_calculations(db_session, T.kinetics, kinetics.id)

    resp = _patch(client, T.kinetics, kinetics.id)

    role = {
        "interpretation": "interpretation_transition_state",
        "determination": "determination_transition_state",
        "tunneling": "tunneling_transition_state",
    }[edge]
    _refused(resp, db_session, T.kinetics, kinetics.id, sources=[(T.transition_state_entry, other.id, role, "not_reviewed")])
    approve(db_session, T.transition_state_entry, other.id)
    assert _patch(client, T.kinetics, kinetics.id).status_code == 200


def test_interpretation_statmech_gates_kinetics(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    kinetics, _rxe, _ts, tse = _kinetics(db_session)
    statmech = make_statmech(db_session, species_entry=entry(db_session))
    _interpretation(db_session, kinetics, statmech.id, tse.id)
    approve_calculations(db_session, T.kinetics, kinetics.id)

    resp = _patch(client, T.kinetics, kinetics.id)

    _refused(
        resp,
        db_session,
        T.kinetics,
        kinetics.id,
        sources=[(T.statmech, statmech.id, "interpretation_statmech", "not_reviewed")],
    )


def test_tunneling_source_calculation_does_not_gate(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    kinetics, _rxe, _ts, tse = _kinetics(db_session)
    scan = make_calculation(db_session, transition_state_entry_id=tse.id)
    db_session.add(
        KineticsTunnelingApplication(
            kinetics_id=kinetics.id, model="wigner", transition_state_entry_id=tse.id, source_calculation_id=scan.id
        )
    )
    db_session.flush()
    approve_calculations(db_session, T.kinetics, kinetics.id)

    assert _patch(client, T.kinetics, kinetics.id).status_code == 200
    assert review_status(db_session, T.calculation, scan.id) in (None, "not_reviewed")


# -- network solve ---------------------------------------------------------------------------------------------------


def test_network_solve_state_energy_source_gates(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    solve = _solve(db_session)
    (energy,) = approve_calculations(db_session, T.network_solve, solve.id, leave_roles=frozenset({"state_energy"}))

    resp = _patch(client, T.network_solve, solve.id)

    _refused(resp, db_session, T.network_solve, solve.id, sources=[(T.calculation, energy, "state_energy", "not_reviewed")])
    approve(db_session, T.calculation, energy)
    assert _patch(client, T.network_solve, solve.id).status_code == 200


@pytest.mark.parametrize("role", ["well_energy", "barrier_energy", "well_freq", "barrier_freq"])
def test_network_solve_required_link_gates(client, db_session, login_as, _api_curator_user, role) -> None:
    login_as(_api_curator_user)
    solve, _channel, tse = solve_with_path(db_session)
    owner = {"transition_state_entry_id": tse.id} if role.startswith("barrier") else {}
    if not owner:
        owner = {"species_entry_id": db_session.scalar(text("SELECT species_entry_id FROM network_state_participant LIMIT 1"))}
    type_ = CalculationType.freq if role.endswith("freq") else CalculationType.sp
    extra = extra_calculation(db_session, T.network_solve, solve.id, role=role, owner=owner, type_=type_)
    approve_calculations(db_session, T.network_solve, solve.id, leave_ids=frozenset({extra.id}))

    resp = _patch(client, T.network_solve, solve.id)

    _refused(resp, db_session, T.network_solve, solve.id, sources=[(T.calculation, extra.id, role, "not_reviewed")])


@pytest.mark.parametrize("role", ["master_equation_run", "fit_source"])
def test_network_solve_excluded_roles_do_not_gate(client, db_session, login_as, _api_curator_user, role) -> None:
    login_as(_api_curator_user)
    solve = _solve(db_session)
    extra_calculation(db_session, T.network_solve, solve.id, role=role, owner={})
    approve_calculations(db_session, T.network_solve, solve.id, leave_roles=frozenset({role}))

    assert _patch(client, T.network_solve, solve.id).status_code == 200


def test_network_solve_channel_barrier_source_and_ts_entry_gate(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    solve, _channel, tse = solve_with_path(db_session)
    (barrier,) = approve_calculations(
        db_session, T.network_solve, solve.id, leave_roles=frozenset({"channel_barrier"}), approve_ts=False
    )

    resp = _patch(client, T.network_solve, solve.id)

    body = resp.json()
    assert resp.status_code == 409, resp.text
    assert ("calculation", "channel_barrier", "not_reviewed") in sources_of(body)
    assert ("transition_state_entry", "barrier_transition_state", "not_reviewed") in sources_of(body)
    approve(db_session, T.calculation, barrier)
    approve(db_session, T.transition_state_entry, tse.id)
    assert _patch(client, T.network_solve, solve.id).status_code == 200


def test_network_solve_state_energy_source_row_gates(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    from app.db.models.network_pdep import NetworkSolveStateEnergySource

    solve = _solve(db_session)
    state_id, species_entry_id = db_session.execute(
        text(
            "SELECT e.state_id, p.species_entry_id FROM network_solve_state_energy e "
            "JOIN network_state_participant p ON p.state_id = e.state_id WHERE e.solve_id = :s"
        ),
        {"s": solve.id},
    ).one()
    extra = make_calculation(db_session, type=CalculationType.sp, species_entry_id=species_entry_id, energy=True)
    log_calculations(db_session, [extra.id])
    db_session.add(
        NetworkSolveStateEnergySource(
            solve_id=solve.id, state_id=state_id, species_entry_id=species_entry_id, calculation_id=extra.id
        )
    )
    db_session.flush()
    approve_calculations(db_session, T.network_solve, solve.id, leave_ids=frozenset({extra.id}))

    resp = _patch(client, T.network_solve, solve.id)

    _refused(resp, db_session, T.network_solve, solve.id, sources=[(T.calculation, extra.id, "state_energy_source", "not_reviewed")])


def test_solve_refused_while_high_pressure_kinetics_unapproved(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    solve, kinetics = solve_with_hp_kinetics(db_session)
    approve_calculations(db_session, T.network_solve, solve.id)

    resp = _patch(client, T.network_solve, solve.id)

    _refused(
        resp,
        db_session,
        T.network_solve,
        solve.id,
        sources=[(T.kinetics, kinetics.id, "high_pressure_kinetics", "not_reviewed")],
    )


def test_solve_approved_once_high_pressure_kinetics_is_approved(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    solve, kinetics = solve_with_hp_kinetics(db_session)
    approve_calculations(db_session, T.network_solve, solve.id)
    assert _patch(client, T.network_solve, solve.id).status_code == 409
    approve_calculations(db_session, T.kinetics, kinetics.id)
    approve(db_session, T.kinetics, kinetics.id)

    resp = _patch(client, T.network_solve, solve.id)

    assert resp.status_code == 200, resp.text
    assert review_status(db_session, T.network_solve, solve.id) == "approved"


def test_solve_with_reference_tier_transport_is_approved(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    solve, _channel, _tse = solve_with_path(db_session)
    species_entry_id = db_session.scalar(text("SELECT species_entry_id FROM network_state_participant LIMIT 1"))
    transport = make_transport(db_session, species_entry=db_session.get(SpeciesEntry, species_entry_id), backed=False)
    db_session.add(NetworkSolveTransport(solve_id=solve.id, species_entry_id=species_entry_id, transport_id=transport.id))
    db_session.flush()
    approve_calculations(db_session, T.network_solve, solve.id)
    assert review_status(db_session, T.transport, transport.id) in (None, "not_reviewed")
    basis = db_session.scalar(
        text("SELECT evidence_basis::text FROM record_review WHERE record_type = 'transport' AND record_id = :i"),
        {"i": transport.id},
    )
    assert basis == "none"
    assert _patch(client, T.transport, transport.id).status_code == 409

    resp = _patch(client, T.network_solve, solve.id)

    assert resp.status_code == 200, resp.text
    assert review_status(db_session, T.network_solve, solve.id) == "approved"


def test_bridged_kinetics_refused_while_solve_unapproved(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    kinetics, _rxe, _ts, _tse = _kinetics(db_session)
    solve, channel, _barrier_ts = solve_with_path(db_session)
    fit = make_network_kinetics(
        db_session, channel=channel, solve=solve, model_kind=NetworkKineticsModelKind.chebyshev
    )
    kinetics.network_kinetics_id = fit.id
    db_session.flush()
    approve_calculations(db_session, T.kinetics, kinetics.id)

    resp = _patch(client, T.kinetics, kinetics.id)

    _refused(resp, db_session, T.kinetics, kinetics.id, sources=[(T.network_solve, solve.id, "network_solve", "not_reviewed")])
    approve(db_session, T.network_solve, solve.id)
    assert _patch(client, T.kinetics, kinetics.id).status_code == 200


def test_network_never_gates_solve(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    solve, _channel, tse = solve_with_path(db_session)
    approve_calculations(db_session, T.network_solve, solve.id)
    approve(db_session, T.transition_state_entry, tse.id)
    assert review_status(db_session, T.network, solve.network_id) in (None, "not_reviewed")

    assert _patch(client, T.network_solve, solve.id).status_code == 200


def test_context_carries_no_row_ids(client, db_session, login_as, _api_curator_user) -> None:
    login_as(_api_curator_user)
    kinetics, *_ = _kinetics(db_session)

    resp = _patch(client, T.kinetics, kinetics.id)

    assert resp.status_code == 409, resp.text
    body = resp.json()
    assert body["code"] == "required_sources_not_approved"
    assert body["context"]["required_sources"]
    assert _no_row_ids(body["context"])
    assert all(s["record_ref"] for s in body["context"]["required_sources"])
