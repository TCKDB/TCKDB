"""Records whose evidence sits at one named place, run in a chosen program.

Each planter builds one product record and puts a single calculation, run in the
given software release, at one position of the evidence graph. The same planter
run with ORCA and with another program is the pair of cases a licence test needs:
the second proves the first is not read off something else.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.models.calculation import (
    CalculationCompositeInput,
    CalculationIRCPoint,
    CalculationPathSearchPoint,
    CalculationScanPoint,
)
from app.db.models.common import (
    CalculationType,
    CompositeInputSlot,
    EnergyCorrectionConvention,
    EnergyZeroConvention,
    KineticsCalculationRole,
    KineticsDegeneracyInterpretation,
    KineticsDeterminationTargetKind,
    KineticsDirection,
    KineticsEnsemblePolicy,
    KineticsRepresentationRole,
    KineticsStandardStateConvention,
    NetworkKineticsModelKind,
    NetworkSolveCalculationRole,
    NetworkStateKind,
    RateTreatment,
    StatmechModelScopeKind,
    StatmechModelSourceRole,
    StructureDeterminationTargetKind,
    StructureSourceRole,
    TunnelingModel,
)
from app.db.models.kinetics import (
    Kinetics,
    KineticsBarrierlessTreatment,
    KineticsDetermination,
    KineticsInterpretationAssignment,
    KineticsSourceCalculation,
    KineticsTunnelingApplication,
)
from app.db.models.network_pdep import (
    NetworkChannelMicroReaction,
    NetworkSolveChannelBarrier,
    NetworkSolveChannelTreatment,
    NetworkSolveStateEnergy,
    NetworkSolveStateEnergySource,
    NetworkSolveTransport,
    NetworkStateParticipant,
)
from app.db.models.statmech import StatmechTorsion
from app.db.models.statmech_declaration import StatmechModelDeclaration, StatmechModelMember, StatmechModelSource
from app.db.models.structure_determination import StructureDetermination, StructureDeterminationSource
from tests.services.scientific_read._factories import (
    attach_output_geometry,
    attach_statmech_source_calculation,
    attach_thermo_source_calculation,
    attach_transport_source_calculation,
    make_calculation,
    make_calculation_with_conformer,
    make_chem_reaction,
    make_conformer_group,
    make_conformer_observation,
    make_geometry,
    make_network,
    make_network_channel,
    make_network_kinetics,
    make_network_solve,
    make_network_state,
    make_reaction_entry,
    make_software_release,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    make_transition_state,
    make_transition_state_entry,
    make_transport,
    make_workflow_tool_release,
    next_inchi_key,
)

#: ``(record kind, id)``: the pair the licence lookup takes as a root.
Root = tuple[str, int]


def release_of(session: Session, program: str):
    """The software release of one program; ``ORCA`` and ``orca`` name the same program row."""
    return make_software_release(session, name=program, version="1.0")


@dataclass
class World:
    """One reaction with a transition state entry, and a species entry, to hang calculations on."""

    session: Session
    release: object
    reaction_entry: object
    transition_state_entry: object
    species_entry: object

    def calc(self, *, on: str = "species", type: CalculationType = CalculationType.sp):
        """A calculation run in the world's program, on the species entry or on the transition state entry."""
        owner = (
            {"species_entry_id": self.species_entry.id}
            if on == "species"
            else {"transition_state_entry_id": self.transition_state_entry.id}
        )
        return make_calculation(self.session, type=type, software_release_id=self.release.id, **owner)

    def other_ts_entry(self):
        """A second transition state entry, with no calculation of its own."""
        return make_transition_state_entry(
            self.session,
            transition_state=make_transition_state(self.session, reaction_entry=self.reaction_entry),
        )


def make_world(session: Session, program: str) -> World:
    reactant = make_species(session, inchi_key=next_inchi_key())
    product = make_species(session, inchi_key=next_inchi_key())
    reactant_entry = make_species_entry(session, reactant)
    reaction_entry = make_reaction_entry(
        session,
        reaction=make_chem_reaction(session, reactants=[reactant], products=[product]),
        reactant_entries=[reactant_entry],
        product_entries=[make_species_entry(session, product)],
    )
    tse = make_transition_state_entry(
        session, transition_state=make_transition_state(session, reaction_entry=reaction_entry)
    )
    return World(session, release_of(session, program), reaction_entry, tse, reactant_entry)


def _hash() -> str:
    return hashlib.sha256(uuid4().bytes).hexdigest()


def _statmech_with_source(w: World):
    sm = make_statmech(w.session, species_entry=w.species_entry, backed=False)
    attach_statmech_source_calculation(w.session, statmech=sm, calculation=w.calc())
    return sm


def _declaration(w: World, host, **kw):
    row = StatmechModelDeclaration(
        statmech_id=host.id,
        schema_version=1,
        scope_kind=kw.pop("scope_kind", StatmechModelScopeKind.explicit_equilibrium_ensemble),
        workflow_tool_release_id=make_workflow_tool_release(w.session).id,
        recipe={"energy_zero": "e0"},
        content_hash=_hash(),
        **kw,
    )
    w.session.add(row)
    w.session.flush()
    return row


def _determination(w: World, calculation) -> StructureDetermination:
    geometry = make_geometry(w.session)
    row = StructureDetermination(
        transition_state_entry_id=w.transition_state_entry.id,
        target_kind=StructureDeterminationTargetKind.saddle_point,
        evaluated_geometry_id=geometry.id,
        workflow_tool_release_id=make_workflow_tool_release(w.session).id,
        determination_key=f"saddle-{uuid4().hex[:8]}",
        identity_hash=_hash(),
        content_hash=_hash(),
    )
    w.session.add(row)
    w.session.flush()
    w.session.execute(text("SELECT set_config('tckdb.structure_determination_writing', :i, true)"), {"i": str(row.id)})
    w.session.add(
        StructureDeterminationSource(
            determination_id=row.id,
            role=StructureSourceRole.geometry_optimization,
            calculation_id=calculation.id,
            transition_state_entry_id=w.transition_state_entry.id,
            geometry_id=geometry.id,
        )
    )
    w.session.flush()
    w.session.execute(text("SELECT set_config('tckdb.structure_determination_writing', '', true)"))
    return row


def _kinetics(w: World) -> Kinetics:
    from tests.services.scientific_read._factories import make_kinetics

    return make_kinetics(w.session, reaction_entry=w.reaction_entry, backed=False)


def _network(w: World):
    """A two-well network with one channel between the wells, one solve, and everything a solve row may cite."""
    session = w.session
    network = make_network(session, name=f"orca-world-{uuid4().hex[:6]}")
    second = make_species_entry(session, make_species(session, inchi_key=next_inchi_key()))
    wells = []
    for entry in (w.species_entry, second):
        state = make_network_state(session, network=network, kind=NetworkStateKind.well, composition_hash=_hash()[:16])
        session.add(NetworkStateParticipant(state_id=state.id, species_entry_id=entry.id, stoichiometry=1))
        session.flush()
        wells.append(state)
    channel = make_network_channel(session, network=network, source_state=wells[0], sink_state=wells[1])
    micro = NetworkChannelMicroReaction(
        channel_id=channel.id,
        reaction_entry_id=w.reaction_entry.id,
        transition_state_entry_id=w.transition_state_entry.id,
    )
    session.add(micro)
    session.flush()
    solve = make_network_solve(session, network=network, backed=False)
    return solve, wells[0], channel, micro


# -- planters: one calculation at one place of the evidence graph --------------------------------------------------


def thermo_own(w: World) -> Root:
    t = make_thermo_scalar(w.session, species_entry=w.species_entry, backed=False)
    attach_thermo_source_calculation(w.session, thermo=t, calculation=w.calc())
    return "thermo", t.id


def thermo_via_statmech(w: World) -> Root:
    sm = _statmech_with_source(w)
    t = make_thermo_scalar(w.session, species_entry=w.species_entry, statmech_id=sm.id, backed=False)
    return "thermo", t.id


def statmech_own(w: World) -> Root:
    return "statmech", _statmech_with_source(w).id


def statmech_torsion_scan(w: World) -> Root:
    sm = make_statmech(w.session, species_entry=w.species_entry, backed=False)
    w.session.add(StatmechTorsion(statmech_id=sm.id, torsion_index=1, source_scan_calculation_id=w.calc().id))
    w.session.flush()
    return "statmech", sm.id


def statmech_model_source(w: World) -> Root:
    host = make_statmech(w.session, species_entry=w.species_entry, backed=False)
    declaration = _declaration(w, host)
    w.session.add(
        StatmechModelSource(
            declaration_id=declaration.id,
            source_key="curv",
            role=StatmechModelSourceRole.curvature,
            calculation_id=w.calc(type=CalculationType.freq).id,
        )
    )
    w.session.flush()
    return "statmech", host.id


def statmech_model_member(w: World) -> Root:
    host = make_statmech(w.session, species_entry=w.species_entry, backed=False)
    sibling = _statmech_with_source(w)
    declaration = _declaration(w, host)
    w.session.add(StatmechModelMember(declaration_id=declaration.id, member_key="m1", member_statmech_id=sibling.id))
    w.session.flush()
    return "statmech", host.id


def statmech_model_determination(w: World) -> Root:
    host = make_statmech(w.session, species_entry=w.species_entry, backed=False)
    host.species_entry_id, host.transition_state_entry_id = None, w.transition_state_entry.id
    w.session.flush()
    determination = _determination(w, w.calc(on="ts"))
    _declaration(
        w, host, scope_kind=StatmechModelScopeKind.ts_determination, structure_determination_id=determination.id
    )
    return "statmech", host.id


def transport_own(w: World) -> Root:
    tr = make_transport(w.session, species_entry=w.species_entry, backed=False)
    attach_transport_source_calculation(w.session, transport=tr, calculation=w.calc())
    return "transport", tr.id


def kinetics_own(w: World) -> Root:
    k = _kinetics(w)
    w.session.add(KineticsSourceCalculation(kinetics_id=k.id, calculation_id=w.calc().id, role=KineticsCalculationRole.freq))
    w.session.flush()
    return "kinetics", k.id


def kinetics_tunneling_calculation(w: World) -> Root:
    k = _kinetics(w)
    w.session.add(
        KineticsTunnelingApplication(
            kinetics_id=k.id,
            model=TunnelingModel.eckart,
            transition_state_entry_id=w.other_ts_entry().id,
            source_calculation_id=w.calc().id,
        )
    )
    w.session.flush()
    return "kinetics", k.id


def kinetics_tunneling_ts_entry(w: World) -> Root:
    k = _kinetics(w)
    w.calc(on="ts")
    w.session.add(
        KineticsTunnelingApplication(
            kinetics_id=k.id, model=TunnelingModel.eckart, transition_state_entry_id=w.transition_state_entry.id
        )
    )
    w.session.flush()
    return "kinetics", k.id


def _assignment(w: World, k, *, statmech, ts_entry):
    w.session.add(
        KineticsInterpretationAssignment(
            kinetics_id=k.id,
            subject_key="transition_state",
            role="transition_state",
            statmech_id=statmech.id,
            transition_state_entry_id=ts_entry.id,
            ensemble_policy=KineticsEnsemblePolicy.single_structure,
            standard_state_convention=KineticsStandardStateConvention.ideal_gas_1_bar,
            degeneracy_interpretation=KineticsDegeneracyInterpretation.external_symmetry_number,
        )
    )
    w.session.flush()


def kinetics_interpretation_statmech(w: World) -> Root:
    k = _kinetics(w)
    # the cited statmech carries the calculation; the transition state entry it names carries none
    _assignment(w, k, statmech=_statmech_with_source(w), ts_entry=w.other_ts_entry())
    return "kinetics", k.id


def kinetics_interpretation_ts_entry(w: World) -> Root:
    k = _kinetics(w)
    w.calc(on="ts")
    _assignment(w, k, statmech=make_statmech(w.session, species_entry=w.species_entry, backed=False), ts_entry=w.transition_state_entry)
    return "kinetics", k.id


def kinetics_determination_target(w: World) -> Root:
    w.calc(on="ts")
    determination = KineticsDetermination(
        reaction_entry_id=w.reaction_entry.id,
        direction=KineticsDirection.forward,
        target_kind=KineticsDeterminationTargetKind.resolved_channel,
        target_transition_state_entry_id=w.transition_state_entry.id,
        workflow_tool_release_id=make_workflow_tool_release(w.session).id,
        determination_key="channel-1",
        identity_hash=_hash(),
    )
    w.session.add(determination)
    w.session.flush()
    k = _kinetics(w)
    k.determination_id = determination.id
    k.representation_role = KineticsRepresentationRole.complete
    w.session.flush()
    return "kinetics", k.id


def ts_entry_own(w: World) -> Root:
    w.calc(on="ts")
    return "transition_state_entry", w.transition_state_entry.id


def solve_source_calculation(w: World) -> Root:
    from app.db.models.network_pdep import NetworkSolveSourceCalculation

    solve, *_ = _network(w)
    w.session.add(
        NetworkSolveSourceCalculation(
            solve_id=solve.id, calculation_id=w.calc().id, role=NetworkSolveCalculationRole.well_energy
        )
    )
    w.session.flush()
    return "network_solve", solve.id


def _state_energy(w: World, solve, state, **kw):
    row = NetworkSolveStateEnergy(
        solve_id=solve.id,
        state_id=state.id,
        energy_kj_mol=0.0,
        energy_zero_convention=EnergyZeroConvention.lowest_state,
        correction_convention=EnergyCorrectionConvention.electronic_plus_zpe,
        **kw,
    )
    w.session.add(row)
    w.session.flush()
    return row


def solve_state_energy_source(w: World) -> Root:
    solve, state, *_ = _network(w)
    _state_energy(w, solve, state, source_calculation_id=w.calc().id)
    return "network_solve", solve.id


def solve_participant_source(w: World) -> Root:
    solve, state, *_ = _network(w)
    _state_energy(w, solve, state)
    w.session.add(
        NetworkSolveStateEnergySource(
            solve_id=solve.id, state_id=state.id, species_entry_id=w.species_entry.id, calculation_id=w.calc().id
        )
    )
    w.session.flush()
    return "network_solve", solve.id


def solve_participant_zpe(w: World) -> Root:
    solve, state, *_ = _network(w)
    _state_energy(w, solve, state)
    plain = make_calculation(w.session, species_entry_id=w.species_entry.id)
    w.session.add(
        NetworkSolveStateEnergySource(
            solve_id=solve.id,
            state_id=state.id,
            species_entry_id=w.species_entry.id,
            calculation_id=plain.id,
            zpe_calculation_id=w.calc(type=CalculationType.freq).id,
        )
    )
    w.session.flush()
    return "network_solve", solve.id


def _barrier(w: World, solve, channel, **kw):
    w.session.add(
        NetworkSolveChannelBarrier(
            solve_id=solve.id,
            channel_id=channel.id,
            reaction_entry_id=w.reaction_entry.id,
            transition_state_entry_id=kw.pop("transition_state_entry_id", w.transition_state_entry.id),
            forward_barrier_kj_mol=10.0,
            reverse_barrier_kj_mol=20.0,
            energy_zero_convention=EnergyZeroConvention.lowest_state,
            correction_convention=EnergyCorrectionConvention.electronic_plus_zpe,
            **kw,
        )
    )
    w.session.flush()


def solve_barrier_calculation(w: World) -> Root:
    solve, _, channel, _ = _network(w)
    _barrier(w, solve, channel, source_calculation_id=w.calc().id)
    return "network_solve", solve.id


def solve_barrier_ts_entry(w: World) -> Root:
    solve, _, channel, _ = _network(w)
    w.calc(on="ts")
    _barrier(w, solve, channel)
    return "network_solve", solve.id


def solve_high_pressure_kinetics(w: World) -> Root:
    solve, _, _, micro = _network(w)
    k = _kinetics(w)
    w.session.add(KineticsSourceCalculation(kinetics_id=k.id, calculation_id=w.calc().id, role=KineticsCalculationRole.freq))
    w.session.add(
        NetworkSolveChannelTreatment(
            solve_id=solve.id,
            channel_microreaction_id=micro.id,
            treatment=RateTreatment.inverse_laplace_transform,
            high_pressure_kinetics_id=k.id,
        )
    )
    w.session.flush()
    return "network_solve", solve.id


def kinetics_high_pressure_kinetics(w: World) -> Root:
    """An inverse Laplace transform record whose numbers come from a rate that carries the calculation."""
    cited = _kinetics(w)
    w.session.add(
        KineticsSourceCalculation(kinetics_id=cited.id, calculation_id=w.calc().id, role=KineticsCalculationRole.freq)
    )
    k = _kinetics(w)
    w.session.add(
        KineticsBarrierlessTreatment(
            kinetics_id=k.id, method=RateTreatment.inverse_laplace_transform, high_pressure_kinetics_id=cited.id
        )
    )
    w.session.flush()
    return "kinetics", k.id


def solve_transport(w: World) -> Root:
    solve, *_ = _network(w)
    tr = make_transport(w.session, species_entry=w.species_entry, backed=False)
    attach_transport_source_calculation(w.session, transport=tr, calculation=w.calc())
    w.session.add(NetworkSolveTransport(solve_id=solve.id, species_entry_id=w.species_entry.id, transport_id=tr.id))
    w.session.flush()
    return "network_solve", solve.id


def network_kinetics_via_solve(w: World) -> Root:
    solve, _, channel, _ = _network(w)
    _barrier(w, solve, channel, source_calculation_id=w.calc().id)
    nk = make_network_kinetics(w.session, channel=channel, solve=solve, model_kind=NetworkKineticsModelKind.plog)
    return "network_kinetics", nk.id


def kinetics_via_network_kinetics(w: World) -> Root:
    solve, _, channel, _ = _network(w)
    _barrier(w, solve, channel, source_calculation_id=w.calc().id)
    nk = make_network_kinetics(w.session, channel=channel, solve=solve, model_kind=NetworkKineticsModelKind.plog)
    k = _kinetics(w)
    k.network_kinetics_id = nk.id
    w.session.flush()
    return "kinetics", k.id


def composite_input(w: World) -> Root:
    """A thermo that cites an assembled composite with no program of its own, built on a calculation in the world's program."""
    composite = make_calculation(w.session, type=CalculationType.composite, species_entry_id=w.species_entry.id)
    w.session.add(
        CalculationCompositeInput(
            calculation_id=composite.id,
            term_position=0,
            slot=CompositeInputSlot.value,
            input_calculation_id=w.calc().id,
        )
    )
    w.session.flush()
    t = make_thermo_scalar(w.session, species_entry=w.species_entry, backed=False)
    attach_thermo_source_calculation(w.session, thermo=t, calculation=composite)
    return "thermo", t.id


def calculation_itself(w: World) -> Root:
    return "calculation", w.calc().id


# -- planters: the record's own program, with no calculation anywhere ----------------------------------------------


def thermo_own_release(w: World) -> Root:
    t = make_thermo_scalar(w.session, species_entry=w.species_entry, software_release_id=w.release.id, backed=False)
    return "thermo", t.id


def statmech_own_release(w: World) -> Root:
    sm = make_statmech(w.session, species_entry=w.species_entry, software_release_id=w.release.id, backed=False)
    return "statmech", sm.id


def kinetics_own_release(w: World) -> Root:
    k = _kinetics(w)
    k.software_release_id = w.release.id
    w.session.flush()
    return "kinetics", k.id


def transport_own_release(w: World) -> Root:
    tr = make_transport(w.session, species_entry=w.species_entry, software_release_id=w.release.id, backed=False)
    return "transport", tr.id


def solve_own_release(w: World) -> Root:
    solve, *_ = _network(w)
    solve.software_release_id = w.release.id
    w.session.flush()
    return "network_solve", solve.id


def thermo_via_statmech_own_release(w: World) -> Root:
    """A thermo with no program of its own that cites a statmech run in the world's program, with no calculation."""
    sm = make_statmech(w.session, species_entry=w.species_entry, software_release_id=w.release.id, backed=False)
    t = make_thermo_scalar(w.session, species_entry=w.species_entry, statmech_id=sm.id, backed=False)
    return "thermo", t.id


# -- planters: calculations, geometries and conformers as the record -----------------------------------------------


def calculation_composite_input(w: World) -> Root:
    """A composite calculation with no program of its own, assembled from one in the world's program."""
    composite = make_calculation(w.session, type=CalculationType.composite, species_entry_id=w.species_entry.id)
    w.session.add(
        CalculationCompositeInput(
            calculation_id=composite.id,
            term_position=0,
            slot=CompositeInputSlot.value,
            input_calculation_id=w.calc().id,
        )
    )
    w.session.flush()
    return "calculation", composite.id


def geometry_output(w: World) -> Root:
    geometry = make_geometry(w.session)
    attach_output_geometry(w.session, calculation=w.calc(type=CalculationType.opt), geometry=geometry)
    return "geometry", geometry.id


def scan_point_geometry(w: World) -> Root:
    """A geometry the world's program wrote only as a scan point: no output-geometry row names it."""
    geometry = make_geometry(w.session)
    w.session.add(CalculationScanPoint(calculation_id=w.calc(type=CalculationType.scan).id, point_index=1, geometry_id=geometry.id))
    w.session.flush()
    return "geometry", geometry.id


def irc_point_geometry(w: World) -> Root:
    geometry = make_geometry(w.session)
    w.session.add(
        CalculationIRCPoint(calculation_id=w.calc(on="ts", type=CalculationType.irc).id, point_index=1, geometry_id=geometry.id)
    )
    w.session.flush()
    return "geometry", geometry.id


def path_search_point_geometry(w: World) -> Root:
    geometry = make_geometry(w.session)
    w.session.add(
        CalculationPathSearchPoint(
            calculation_id=w.calc(on="ts", type=CalculationType.path_search).id, point_index=0, geometry_id=geometry.id
        )
    )
    w.session.flush()
    return "geometry", geometry.id


def conformer_in_world(w: World):
    """A conformer group with one observation and a calculation in the world's program held by that observation."""
    group = make_conformer_group(w.session, w.species_entry)
    observation = make_conformer_observation(w.session, conformer_group=group)
    calc = make_calculation_with_conformer(w.session, species_entry=w.species_entry, conformer_observation=observation)
    calc.software_release_id = w.release.id
    w.session.flush()
    return group, observation


def conformer_group_calculation(w: World) -> Root:
    group, _ = conformer_in_world(w)
    return "conformer_group", group.id


def conformer_observation_calculation(w: World) -> Root:
    _, observation = conformer_in_world(w)
    return "conformer_observation", observation.id


#: Every place the evidence of a product record can sit, by name.
PLANTERS: dict[str, Callable[[World], Root]] = {
    "thermo_own": thermo_own,
    "thermo_via_statmech": thermo_via_statmech,
    "statmech_own": statmech_own,
    "statmech_torsion_scan": statmech_torsion_scan,
    "statmech_model_source": statmech_model_source,
    "statmech_model_member": statmech_model_member,
    "statmech_model_determination": statmech_model_determination,
    "transport_own": transport_own,
    "kinetics_own": kinetics_own,
    "kinetics_tunneling_calculation": kinetics_tunneling_calculation,
    "kinetics_tunneling_ts_entry": kinetics_tunneling_ts_entry,
    "kinetics_interpretation_statmech": kinetics_interpretation_statmech,
    "kinetics_interpretation_ts_entry": kinetics_interpretation_ts_entry,
    "kinetics_determination_target": kinetics_determination_target,
    "ts_entry_own": ts_entry_own,
    "solve_source_calculation": solve_source_calculation,
    "solve_state_energy_source": solve_state_energy_source,
    "solve_participant_source": solve_participant_source,
    "solve_participant_zpe": solve_participant_zpe,
    "solve_barrier_calculation": solve_barrier_calculation,
    "solve_barrier_ts_entry": solve_barrier_ts_entry,
    "solve_high_pressure_kinetics": solve_high_pressure_kinetics,
    "kinetics_high_pressure_kinetics": kinetics_high_pressure_kinetics,
    "solve_transport": solve_transport,
    "network_kinetics_via_solve": network_kinetics_via_solve,
    "kinetics_via_network_kinetics": kinetics_via_network_kinetics,
    "composite_input": composite_input,
    "calculation_itself": calculation_itself,
    "thermo_own_release": thermo_own_release,
    "statmech_own_release": statmech_own_release,
    "kinetics_own_release": kinetics_own_release,
    "transport_own_release": transport_own_release,
    "solve_own_release": solve_own_release,
    "thermo_via_statmech_own_release": thermo_via_statmech_own_release,
    "calculation_composite_input": calculation_composite_input,
    "geometry_output": geometry_output,
    "scan_point_geometry": scan_point_geometry,
    "irc_point_geometry": irc_point_geometry,
    "path_search_point_geometry": path_search_point_geometry,
    "conformer_group_calculation": conformer_group_calculation,
    "conformer_observation_calculation": conformer_observation_calculation,
}
