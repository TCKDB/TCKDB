"""The rule of what a record rests on: the edge table, its roles, its order and its reads."""

from __future__ import annotations

from sqlalchemy import event, select, text

from app.db.models.common import (
    KineticsCalculationRole,
    NetworkKineticsModelKind,
    NetworkSolveCalculationRole,
    StatmechCalculationRole,
    ThermoCalculationRole,
    TransportCalculationRole,
)
from app.db.models.network_pdep import NetworkChannel, NetworkSolveTransport
from app.db.models.reaction import ReactionEntry
from app.db.models.species import SpeciesEntry
from app.services import review_sources
from app.services.evidence_basis_recheck import CALCULATION_LINKS
from app.services.review_sources import (
    SOURCE_EDGES,
    dependency_depth,
    required_source_closure,
    required_source_keys,
    required_sources,
    unapproved_required,
)
from app.services.trust import evaluator, rubrics
from tests._approval_sources_world import (
    T,
    approve,
    approve_calculations,
    entry,
    linked_calculations,
    solve_with_hp_kinetics,
)
from tests.services.scientific_read._factories import (
    make_kinetics,
    make_network_kinetics,
    make_thermo_scalar,
    make_transport,
)

_KINETICS_ROLES = frozenset(
    {"reactant_energy", "product_energy", "ts_energy", "freq", "reaction_path_point", "reaction_path_scan"}
)
_NETWORK_ROLES = frozenset({"well_energy", "barrier_energy", "well_freq", "barrier_freq"})

#: ``(product, source, name, role label or None, gating roles or None, class)``.
EXPECTED = {
    (T.thermo, T.calculation, "thermo_source_calculation.calculation_id", None, frozenset({"opt", "freq", "sp", "composite"}), "required"),
    (
        T.statmech,
        T.calculation,
        "statmech_source_calculation.calculation_id",
        None,
        frozenset({"opt", "freq", "sp", "scan", "composite"}),
        "required",
    ),
    (T.kinetics, T.calculation, "kinetics_source_calculation.calculation_id", None, _KINETICS_ROLES, "required"),
    (T.transport, T.calculation, "transport_source_calculation.calculation_id", None, frozenset({"full_transport"}), "required"),
    (T.network_solve, T.calculation, "network_solve_source_calculation.calculation_id", None, _NETWORK_ROLES, "required"),
    (T.network_solve, T.calculation, "network_solve_state_energy.source_calculation_id", "state_energy", None, "required"),
    (T.network_solve, T.calculation, "network_solve_state_energy_source.calculation_id", "state_energy_source", None, "required"),
    (T.network_solve, T.calculation, "network_solve_channel_barrier.source_calculation_id", "channel_barrier", None, "required"),
    (T.statmech, T.calculation, "statmech_torsion.source_scan_calculation_id", "torsion_scan", None, "required"),
    (T.thermo, T.statmech, "thermo.statmech_id", "statmech", None, "required"),
    (
        T.kinetics,
        T.statmech,
        "kinetics_interpretation_assignment.statmech_id",
        "interpretation_statmech",
        None,
        "required",
    ),
    (
        T.kinetics,
        T.transition_state_entry,
        "kinetics_interpretation_assignment.transition_state_entry_id",
        "interpretation_transition_state",
        None,
        "required",
    ),
    (
        T.kinetics,
        T.transition_state_entry,
        "kinetics_determination.target_transition_state_entry_id",
        "determination_transition_state",
        None,
        "required",
    ),
    (
        T.kinetics,
        T.transition_state_entry,
        "kinetics_tunneling_application.transition_state_entry_id",
        "tunneling_transition_state",
        None,
        "required",
    ),
    (
        T.kinetics,
        T.transition_state_entry,
        "calculation.transition_state_entry_id",
        "ts_calculation_transition_state",
        _KINETICS_ROLES,
        "required",
    ),
    (T.statmech, T.transition_state_entry, "statmech.transition_state_entry_id", "transition_state", None, "required"),
    (
        T.network_solve,
        T.transition_state_entry,
        "network_solve_channel_barrier.transition_state_entry_id",
        "barrier_transition_state",
        None,
        "required",
    ),
    (
        T.network_solve,
        T.kinetics,
        "network_solve_channel_treatment.high_pressure_kinetics_id",
        "high_pressure_kinetics",
        None,
        "required",
    ),
    (
        T.kinetics,
        T.kinetics,
        "kinetics_barrierless_treatment.high_pressure_kinetics_id",
        "high_pressure_kinetics",
        None,
        "required",
    ),
    (T.kinetics, T.network_solve, "kinetics.network_kinetics_id", "network_solve", None, "required"),
    (T.network_solve, T.transport, "network_solve_transport.transport_id", "transport", None, "identity"),
    (T.thermo, T.species_entry, "thermo.species_entry_id", "species_entry", None, "identity"),
    (T.statmech, T.species_entry, "statmech.species_entry_id", "species_entry", None, "identity"),
    (T.transport, T.species_entry, "transport.species_entry_id", "species_entry", None, "identity"),
    (T.thermo, T.conformer_group, "thermo.target_conformer_group_id", "conformer_group", None, "identity"),
    (
        T.statmech,
        T.conformer_group,
        "statmech_model_declaration.conformer_group_id",
        "conformer_group",
        None,
        "identity",
    ),
    (T.statmech, T.conformer_group, "statmech_model_member.conformer_group_id", "conformer_group", None, "identity"),
    (T.kinetics, T.reaction_entry, "kinetics.reaction_entry_id", "reaction_entry", None, "identity"),
    (T.network_solve, T.network, "network_solve.network_id", "network", None, "identity"),
}


def _row(edge):
    return (
        edge.product_type,
        edge.source_type,
        edge.name,
        edge.role,
        None if edge.roles is None else frozenset(edge.roles),
        edge.kind,
    )


def test_source_edges_match_expected_table() -> None:
    assert {_row(edge) for edge in SOURCE_EDGES} == EXPECTED
    assert len(SOURCE_EDGES) == len(EXPECTED)


def test_every_calculation_link_is_classified() -> None:
    names = {(edge.product_type, edge.name) for edge in SOURCE_EDGES}
    for link in CALCULATION_LINKS:
        assert (link.record_type, f"{link.table}.{link.calculation_column}") in names


def test_role_filters_name_every_enum_member_except_the_excluded() -> None:
    by_name = {edge.name: edge for edge in SOURCE_EDGES}

    def left_out(name: str, enum) -> set[str]:
        return {member.value for member in enum} - set(by_name[name].roles)

    assert left_out("thermo_source_calculation.calculation_id", ThermoCalculationRole) == {"imported"}
    assert left_out("statmech_source_calculation.calculation_id", StatmechCalculationRole) == {"imported"}
    assert left_out("network_solve_source_calculation.calculation_id", NetworkSolveCalculationRole) == {
        "master_equation_run",
        "fit_source",
    }
    assert left_out("kinetics_source_calculation.calculation_id", KineticsCalculationRole) == {
        "irc",
        "master_equation",
        "fit_source",
    }
    assert left_out("transport_source_calculation.calculation_id", TransportCalculationRole) == {
        "dipole",
        "polarizability",
        "supporting_geometry",
    }


def test_evaluator_constants_are_the_ones_used() -> None:
    by_name = {edge.name: edge for edge in SOURCE_EDGES}
    assert review_sources.THERMO_REQUIRED_SOURCE_ROLES is evaluator.THERMO_REQUIRED_SOURCE_ROLES
    assert review_sources.STATMECH_REQUIRED_SOURCE_ROLES is evaluator.STATMECH_REQUIRED_SOURCE_ROLES
    assert review_sources.KINETICS_REQUIRED_SOURCE_ROLES is evaluator.KINETICS_REQUIRED_SOURCE_ROLES
    assert {r.value for r in evaluator.THERMO_REQUIRED_SOURCE_ROLES} <= set(
        by_name["thermo_source_calculation.calculation_id"].roles
    )
    assert {r.value for r in evaluator.STATMECH_REQUIRED_SOURCE_ROLES} <= set(
        by_name["statmech_source_calculation.calculation_id"].roles
    )
    assert {r.value for r in evaluator.KINETICS_REQUIRED_SOURCE_ROLES} == set(
        by_name["kinetics_source_calculation.calculation_id"].roles
    )


def test_rubrics_keeps_no_role_copies() -> None:
    assert not hasattr(rubrics, "_THERMO_REQUIRED_SOURCE_ROLES")
    assert not hasattr(rubrics, "_STATMECH_REQUIRED_SOURCE_ROLES")


def test_dependency_depth_puts_every_source_before_the_record_resting_on_it(db_session) -> None:
    solve, hp = solve_with_hp_kinetics(db_session)
    bridged = make_kinetics(db_session, reaction_entry=db_session.get(ReactionEntry, hp.reaction_entry_id))
    fit = make_network_kinetics(
        db_session,
        channel=db_session.scalars(select(NetworkChannel).where(NetworkChannel.network_id == solve.network_id)).one(),
        solve=solve,
        model_kind=NetworkKineticsModelKind.chebyshev,
    )
    bridged.network_kinetics_id = fit.id
    db_session.flush()
    keys = [(T.kinetics, bridged.id), (T.network_solve, solve.id), (T.kinetics, hp.id)]
    sources = [c for k in keys for c, _ in linked_calculations(db_session, *k)]

    depth, blocked = dependency_depth(db_session, [*keys, *((T.calculation, c) for c in sources)])

    assert blocked == set()

    assert depth[(T.kinetics, hp.id)] < depth[(T.network_solve, solve.id)] < depth[(T.kinetics, bridged.id)]
    for key in keys:
        for calculation, _role in linked_calculations(db_session, *key):
            assert depth[(T.calculation, calculation)] < depth[key]


def test_a_solve_cites_transport_as_an_identity_and_high_pressure_kinetics_as_a_requirement(db_session) -> None:
    solve, kinetics = solve_with_hp_kinetics(db_session)
    species_entry_id = db_session.scalar(text("SELECT species_entry_id FROM network_state_participant LIMIT 1"))
    transport = make_transport(db_session, species_entry=db_session.get(SpeciesEntry, species_entry_id))
    db_session.add(NetworkSolveTransport(solve_id=solve.id, species_entry_id=species_entry_id, transport_id=transport.id))
    db_session.flush()

    found = required_sources(db_session, [(T.network_solve, solve.id)])[(T.network_solve, solve.id)]

    assert (T.kinetics, kinetics.id, "high_pressure_kinetics") in found
    assert T.transport not in {source_type for source_type, _, _ in found}


def test_unapproved_required_reports_ref_role_status_and_missing_row_as_not_reviewed(db_session) -> None:
    thermo = make_thermo_scalar(db_session, species_entry=entry(db_session))
    key = (T.thermo, thermo.id)
    calculations = linked_calculations(db_session, T.thermo, thermo.id)
    assert {role for _, role in calculations} == {"sp", "freq"}

    found = unapproved_required(db_session, [key])[key]

    assert sorted((s["role"], s["review_status"]) for s in found) == [("freq", "not_reviewed"), ("sp", "not_reviewed")]
    assert all(s["record_type"] == "calculation" and s["record_ref"].startswith("calc_") for s in found)
    assert found == sorted(found, key=lambda s: (s["record_type"], s["record_ref"], s["role"]))
    assert set(found[0]) == {"record_type", "record_ref", "role", "review_status"}

    approve_calculations(db_session, T.thermo, thermo.id)
    assert unapproved_required(db_session, [key]) == {}


def test_required_sources_lists_calculations_and_never_identities(db_session) -> None:
    thermo = make_thermo_scalar(db_session, species_entry=entry(db_session))
    key = (T.thermo, thermo.id)

    found = required_sources(db_session, [key])

    assert {source_type for source_type, _, _ in found[key]} == {T.calculation}
    assert required_source_keys(db_session, [key]) == {(T.calculation, c) for c, _ in linked_calculations(db_session, T.thermo, thermo.id)}


def test_required_source_closure_follows_sources_of_sources(db_session) -> None:
    solve, hp = solve_with_hp_kinetics(db_session)
    solve_key, hp_key = (T.network_solve, solve.id), (T.kinetics, hp.id)

    assert hp_key in required_source_keys(db_session, [solve_key])
    closure = required_source_closure(db_session, [solve_key])
    assert required_source_keys(db_session, [hp_key]) <= closure
    assert required_source_keys(db_session, [hp_key])
    assert required_source_closure(db_session, []) == set()


def test_a_record_that_is_not_a_product_has_no_required_sources(db_session) -> None:
    species_entry = entry(db_session)
    approve(db_session, T.species_entry, species_entry.id)

    assert required_sources(db_session, [(T.species_entry, species_entry.id)]) == {}


def test_required_sources_is_one_statement_per_batch(db_session) -> None:
    thermos = [make_thermo_scalar(db_session, species_entry=entry(db_session)) for _ in range(6)]
    db_session.flush()
    statements: list[str] = []

    def count(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", count)
    try:
        required_sources(db_session, [(T.thermo, thermos[0].id)])
        one = len(statements)
        statements.clear()
        found = required_sources(db_session, [(T.thermo, t.id) for t in thermos])
        many = len(statements)
    finally:
        event.remove(engine, "before_cursor_execute", count)

    assert one == many == 1
    assert len(found) == 6
