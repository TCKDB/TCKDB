"""Every read schema nested under a scientific product validates against a stored row.

One row per nested type, built with the ORM and checked with its own read
schema. A required field the table cannot supply, or a write-side rule the
read schema inherited, turns into a 500 on every record that carries one.
"""

from __future__ import annotations

import pytest

from app.db.models.common import (
    AppliedCorrectionComponentKind,
    EnergyCorrectionApplicationRole,
    KineticsCalculationRole,
    MeliusBacComponentKind,
    NetworkKineticsModelKind,
    NetworkSolveCalculationRole,
    NetworkSpeciesRole,
    NetworkStateKind,
    RecordReviewStatus,
    StatmechCalculationRole,
    SubmissionRecordType,
    TransportCalculationRole,
)
from app.db.models.kinetics import KineticsSourceCalculation
from app.db.models.network_pdep import NetworkSolveEnergyTransfer
from app.schemas.entities.energy_correction import (
    AppliedEnergyCorrectionComponentRead,
    AppliedEnergyCorrectionRead,
    EnergyCorrectionSchemeAtomParamRead,
    EnergyCorrectionSchemeBondParamRead,
    EnergyCorrectionSchemeComponentParamRead,
    EnergyCorrectionSchemeRead,
    FrequencyScaleFactorRead,
)
from app.schemas.entities.kinetics import KineticsSourceCalculationRead
from app.schemas.entities.network import (
    NetworkReactionRead,
    NetworkRead,
    NetworkSpeciesRead,
)
from app.schemas.entities.network_pdep import (
    NetworkChannelRead,
    NetworkKineticsChebyshevRead,
    NetworkKineticsPlogRead,
    NetworkKineticsPointRead,
    NetworkKineticsRead,
    NetworkSolveBathGasRead,
    NetworkSolveEnergyTransferRead,
    NetworkSolveRead,
    NetworkSolveSourceCalculationRead,
    NetworkStateParticipantRead,
    NetworkStateRead,
)
from app.schemas.entities.statmech import (
    StatmechElectronicLevelRead,
    StatmechRead,
    StatmechSourceCalculationRead,
    StatmechTorsionCoordinateRead,
    StatmechTorsionRead,
)
from app.schemas.entities.thermo import (
    ThermoNASA9IntervalRead,
    ThermoNASARead,
    ThermoPointRead,
    ThermoRead,
    ThermoSourceCalculationRead,
    ThermoWilhoitRead,
)
from app.schemas.entities.transport import TransportRead, TransportSourceCalculationRead
from app.services.reaction_orientation import kinetics_reads
from tests.services.scientific_read._factories import (
    attach_ecs_atom_param,
    attach_ecs_bond_param,
    attach_ecs_component_param,
    attach_network_kinetics_chebyshev,
    attach_network_kinetics_plog,
    attach_network_kinetics_point,
    attach_network_reaction,
    attach_network_solve_bath_gas,
    attach_network_solve_source_calculation,
    attach_network_species,
    attach_network_state_participant,
    attach_statmech_electronic_level,
    attach_statmech_source_calculation,
    attach_statmech_torsion,
    attach_thermo_nasa,
    attach_thermo_nasa9,
    attach_thermo_points,
    attach_thermo_source_calculation,
    attach_thermo_wilhoit,
    attach_transport_source_calculation,
    make_applied_energy_correction,
    make_calculation,
    make_chem_reaction,
    make_energy_correction_scheme,
    make_frequency_scale_factor,
    make_kinetics,
    make_network,
    make_network_channel,
    make_network_kinetics,
    make_network_solve,
    make_network_state,
    make_reaction_entry,
    make_species,
    make_species_entry,
    make_statmech,
    make_thermo_scalar,
    make_transition_state,
    make_transition_state_entry,
    make_transport,
    next_inchi_key,
    set_review,
)


def _entry(db_session, smiles: str, tag: str):
    return make_species_entry(
        db_session, make_species(db_session, smiles=smiles, inchi_key=next_inchi_key(tag))
    )


def _reaction_entry(db_session, tag: str):
    reactant = _entry(db_session, "C", f"{tag}A")
    product = _entry(db_session, "CO", f"{tag}B")
    reaction = make_reaction_entry(
        db_session,
        reaction=make_chem_reaction(
            db_session, reactants=[reactant.species], products=[product.species]
        ),
        reactant_entries=[reactant],
        product_entries=[product],
    )
    return reaction, reactant, product


def _network_world(db_session):
    reaction, reactant, product = _reaction_entry(db_session, "NW")
    network = make_network(db_session)
    attach_network_species(db_session, network=network, species_entry=reactant, role=NetworkSpeciesRole.well)
    attach_network_reaction(db_session, network=network, reaction_entry=reaction)
    well = make_network_state(db_session, network=network, kind=NetworkStateKind.well, composition_hash="a" * 64)
    sink = make_network_state(db_session, network=network, kind=NetworkStateKind.bimolecular, composition_hash="b" * 64)
    attach_network_state_participant(db_session, state=well, species_entry=reactant)
    channel = make_network_channel(db_session, network=network, source_state=well, sink_state=sink)
    solve = make_network_solve(db_session, network=network)
    return network, reactant, product, well, channel, solve


def _validated(schema, row):
    parsed = schema.model_validate(row)
    assert parsed is not None
    return parsed


def test_a_statmech_with_every_nested_row_validates(db_session):
    entry = _entry(db_session, "CC", "SM")
    calc = make_calculation(db_session, species_entry_id=entry.id)
    row = make_statmech(db_session, species_entry=entry)
    link = attach_statmech_source_calculation(
        db_session, statmech=row, calculation=calc, role=StatmechCalculationRole.freq
    )
    torsion = attach_statmech_torsion(db_session, statmech=row)
    level = attach_statmech_electronic_level(
        db_session, statmech=row, level_index=1, energy_cm1=0.0, degeneracy=2
    )
    db_session.refresh(row)
    _validated(StatmechSourceCalculationRead, link)
    _validated(StatmechTorsionRead, torsion)
    _validated(StatmechTorsionCoordinateRead, torsion.coordinates[0])
    _validated(StatmechElectronicLevelRead, level)
    parsed = _validated(StatmechRead, row)
    assert len(parsed.torsions) == 1


def test_a_thermo_with_every_nested_row_validates(db_session):
    entry = _entry(db_session, "CC", "TH")
    calc = make_calculation(db_session, species_entry_id=entry.id)
    row = make_thermo_scalar(db_session, species_entry=entry)
    link = attach_thermo_source_calculation(db_session, thermo=row, calculation=calc)
    (point,) = attach_thermo_points(db_session, thermo=row, temperatures_k=[298.15], cp_j_mol_k=[30.0])
    nasa = attach_thermo_nasa(db_session, thermo=row)
    nasa9 = attach_thermo_nasa9(db_session, thermo=row)
    wilhoit = attach_thermo_wilhoit(db_session, thermo=row)
    db_session.refresh(row)
    _validated(ThermoSourceCalculationRead, link)
    _validated(ThermoPointRead, point)
    _validated(ThermoNASARead, nasa)
    for interval in nasa9 if isinstance(nasa9, list) else [nasa9]:
        _validated(ThermoNASA9IntervalRead, interval)
    _validated(ThermoWilhoitRead, wilhoit)
    _validated(ThermoRead, row)


def test_a_kinetics_with_a_source_calculation_validates(db_session):
    reaction, reactant, _ = _reaction_entry(db_session, "KN")
    calc = make_calculation(db_session, species_entry_id=reactant.id)
    row = make_kinetics(db_session, reaction_entry=reaction)
    link = KineticsSourceCalculation(
        kinetics_id=row.id, calculation_id=calc.id, role=KineticsCalculationRole.freq
    )
    db_session.add(link)
    db_session.flush()
    db_session.refresh(row)
    _validated(KineticsSourceCalculationRead, link)
    (parsed,) = kinetics_reads(db_session, [row])
    assert calc.id in {c.calculation_id for c in parsed.source_calculations}


def test_a_transport_with_a_source_calculation_validates(db_session):
    entry = _entry(db_session, "CC", "TR")
    calc = make_calculation(db_session, species_entry_id=entry.id)
    row = make_transport(db_session, species_entry=entry)
    link = attach_transport_source_calculation(
        db_session, transport=row, calculation=calc, role=TransportCalculationRole.full_transport
    )
    db_session.refresh(row)
    _validated(TransportSourceCalculationRead, link)
    _validated(TransportRead, row)


def test_a_network_with_every_nested_row_validates(db_session):
    network, reactant, _, well, channel, solve = _network_world(db_session)
    calc = make_calculation(db_session, species_entry_id=reactant.id)
    db_session.refresh(network)
    _validated(NetworkRead, network)
    _validated(NetworkReactionRead, network.reactions[0])
    _validated(NetworkSpeciesRead, network.species_links[0])

    participant = well.participants[0]
    db_session.refresh(well)
    _validated(NetworkStateRead, well)
    _validated(NetworkStateParticipantRead, participant)
    _validated(NetworkChannelRead, channel)

    source = attach_network_solve_source_calculation(
        db_session, solve=solve, calculation=calc, role=NetworkSolveCalculationRole.well_energy
    )
    bath = attach_network_solve_bath_gas(db_session, solve=solve, species_entry=reactant)
    transfer = NetworkSolveEnergyTransfer(
        solve_id=solve.id, scope="network_wide", model="single_exponential_down", alpha0_cm_inv=200.0
    )
    db_session.add(transfer)
    db_session.flush()
    db_session.refresh(solve)
    _validated(NetworkSolveSourceCalculationRead, source)
    _validated(NetworkSolveBathGasRead, bath)
    _validated(NetworkSolveEnergyTransferRead, transfer)
    _validated(NetworkSolveRead, solve)


@pytest.mark.parametrize("kind", list(NetworkKineticsModelKind))
def test_a_network_kinetics_with_every_nested_row_validates(db_session, kind):
    _, _, _, _, channel, solve = _network_world(db_session)
    row = make_network_kinetics(db_session, channel=channel, solve=solve, model_kind=kind)
    children = [
        attach_network_kinetics_chebyshev(db_session, kinetics=row),
        attach_network_kinetics_plog(db_session, kinetics=row),
        attach_network_kinetics_point(
            db_session, kinetics=row, temperature_k=500.0, pressure_bar=1.0, rate_value=1.0
        ),
    ]
    db_session.refresh(row)
    for child, schema in zip(
        children,
        (NetworkKineticsChebyshevRead, NetworkKineticsPlogRead, NetworkKineticsPointRead),
        strict=True,
    ):
        _validated(schema, child)
    _validated(NetworkKineticsRead, row)


def test_an_energy_correction_scheme_with_every_nested_row_validates(db_session):
    scheme = make_energy_correction_scheme(db_session)
    atom = attach_ecs_atom_param(db_session, scheme=scheme, element="C", value=0.1)
    bond = attach_ecs_bond_param(db_session, scheme=scheme, bond_key="C-H", value=0.1)
    component = attach_ecs_component_param(
        db_session,
        scheme=scheme,
        component_kind=MeliusBacComponentKind.atom_corr,
        key="C",
        value=0.1,
    )
    db_session.refresh(scheme)
    _validated(EnergyCorrectionSchemeAtomParamRead, atom)
    _validated(EnergyCorrectionSchemeBondParamRead, bond)
    _validated(EnergyCorrectionSchemeComponentParamRead, component)
    _validated(EnergyCorrectionSchemeRead, scheme)
    _validated(FrequencyScaleFactorRead, make_frequency_scale_factor(db_session))


def _ts_entry(db_session):
    reaction, _, _ = _reaction_entry(db_session, "TS")
    return make_transition_state_entry(db_session, transition_state=make_transition_state(db_session, reaction_entry=reaction))


@pytest.mark.parametrize("target", ["species", "reaction", "transition_state"])
def test_an_applied_correction_validates_for_every_kind_of_target(db_session, target):
    reaction, reactant, _ = _reaction_entry(db_session, "AC")
    kwargs = {
        "species": {"target_species_entry": reactant},
        "reaction": {"target_reaction_entry": reaction},
        "transition_state": {"target_transition_state_entry": _ts_entry(db_session)},
    }[target]
    row = make_applied_energy_correction(
        db_session,
        scheme=make_energy_correction_scheme(db_session),
        application_role=EnergyCorrectionApplicationRole.bac_total,
        components=[(AppliedCorrectionComponentKind.atom, "C", 1, 0.1, 0.1)],
        **kwargs,
    )
    db_session.refresh(row)
    _validated(AppliedEnergyCorrectionComponentRead, row.components[0])
    _validated(AppliedEnergyCorrectionRead, row)


@pytest.mark.parametrize("with_source_calculation", [True, False])
def test_an_applied_correction_validates_with_a_scale_factor_source(db_session, with_source_calculation):
    entry = _entry(db_session, "CC", "AF")
    calc = make_calculation(db_session, species_entry_id=entry.id) if with_source_calculation else None
    row = make_applied_energy_correction(
        db_session,
        target_species_entry=entry,
        frequency_scale_factor=make_frequency_scale_factor(db_session),
        application_role=EnergyCorrectionApplicationRole.zpe,
        source_calculation=calc,
    )
    db_session.refresh(row)
    _validated(AppliedEnergyCorrectionRead, row)


def test_an_applied_correction_validates_whatever_role_its_source_serves(db_session):
    entry = _entry(db_session, "CC", "AR")
    row = make_applied_energy_correction(
        db_session,
        target_species_entry=entry,
        scheme=make_energy_correction_scheme(db_session),
        application_role=EnergyCorrectionApplicationRole.zpe,
    )
    db_session.refresh(row)
    _validated(AppliedEnergyCorrectionRead, row)


def test_the_applied_correction_route_reads_a_transition_state_target(client, db_session):
    ts_entry = _ts_entry(db_session)
    row = make_applied_energy_correction(
        db_session,
        target_transition_state_entry=ts_entry,
        scheme=make_energy_correction_scheme(db_session),
    )
    set_review(
        db_session,
        record_type=SubmissionRecordType.applied_energy_correction,
        record_id=row.id,
        status=RecordReviewStatus.approved,
    )
    response = client.get("/api/v1/applied-energy-corrections")
    assert response.status_code == 200, response.text
    (item,) = [i for i in response.json()["items"] if i["id"] == row.id]
    assert item["target_transition_state_entry_id"] == ts_entry.id
