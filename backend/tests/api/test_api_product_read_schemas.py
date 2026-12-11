"""Every read schema nested under a scientific product validates against a stored row.

One row per nested type, built with the ORM and checked with its own read
schema. A required field the table cannot supply, or a write-side rule the
read schema inherited, turns into a 500 on every record that carries one.

Each world below declares the schema classes it builds with ``@covers``; the
guard fails when a nested read type of a product read schema is in no world.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import get_args

import pytest
from pydantic import BaseModel
from tckdb_schemas.kinetics_declarations import (
    StoredKineticsApplicabilityDeclaration,
    StoredKineticsCollider,
    StoredKineticsProtocolCalculationRef,
    StoredKineticsProtocolDeclaration,
)
from tckdb_schemas.thermo_declarations import (
    StoredThermoProtocolCalculationRef,
    StoredThermoProtocolDeclaration,
    ThermoFormationReference,
    ThermoProtocolDeparture,
    ThermoProtocolRecipe,
    ThermoThermalApproximation,
)

from app.db.models.common import (
    AppliedCorrectionComponentKind,
    EnergyCorrectionApplicationRole,
    KineticsCalculationRole,
    KineticsDirection,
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
from app.schemas.entities.kinetics import KineticsRead, KineticsSourceCalculationRead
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
from app.schemas.fragments.rate_orientation import RateOrientation, RateOrientationSpecies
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

#: The read schemas a client receives from the product routes.
PRODUCT_READ_SCHEMAS = (
    StatmechRead,
    ThermoRead,
    KineticsRead,
    TransportRead,
    NetworkRead,
    NetworkSolveRead,
    NetworkKineticsRead,
    EnergyCorrectionSchemeRead,
    FrequencyScaleFactorRead,
    AppliedEnergyCorrectionRead,
)

_WORLDS: list[tuple[Callable, tuple[type, ...]]] = []


def covers(*schemas: type):
    """Register a world: it returns ``{schema: instance}`` for exactly ``schemas``."""

    def register(world: Callable):
        _WORLDS.append((world, schemas))
        return world

    return register


def _nested_models(root: type, seen: set[type]) -> set[type]:
    if root in seen:
        return seen
    seen.add(root)
    for field in root.model_fields.values():
        pending = [field.annotation]
        while pending:
            annotation = pending.pop()
            pending.extend(get_args(annotation))
            if inspect.isclass(annotation) and issubclass(annotation, BaseModel):
                _nested_models(annotation, seen)
    return seen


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


@covers(
    StatmechRead,
    StatmechSourceCalculationRead,
    StatmechTorsionRead,
    StatmechTorsionCoordinateRead,
    StatmechElectronicLevelRead,
)
def _statmech(db_session):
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
    return {
        StatmechRead: StatmechRead.model_validate(row),
        StatmechSourceCalculationRead: StatmechSourceCalculationRead.model_validate(link),
        StatmechTorsionRead: StatmechTorsionRead.model_validate(torsion),
        StatmechTorsionCoordinateRead: StatmechTorsionCoordinateRead.model_validate(torsion.coordinates[0]),
        StatmechElectronicLevelRead: StatmechElectronicLevelRead.model_validate(level),
    }


_THERMO_PROTOCOL = {
    "version": 1,
    "recipe": {"name": "other", "other_name": "CBS-QB3", "recipe_version": "v1"},
    "formation_reference": {
        "derivation": "atomization",
        "reference_data_source": "other",
        "reference_data_detail": "a data set",
    },
    "thermal_approximation": {
        "ensemble_representation": "lowest_conformer",
        "internal_motion": "harmonic",
    },
    "departures": [{"component": "geometry", "description": "a stated departure"}],
    "supporting_calculations": [{"calculation_ref": "calc_0000000000000000"}],
}


@covers(
    ThermoRead,
    ThermoSourceCalculationRead,
    ThermoPointRead,
    ThermoNASARead,
    ThermoNASA9IntervalRead,
    ThermoWilhoitRead,
    StoredThermoProtocolDeclaration,
    StoredThermoProtocolCalculationRef,
    ThermoProtocolRecipe,
    ThermoFormationReference,
    ThermoThermalApproximation,
    ThermoProtocolDeparture,
)
def _thermo(db_session):
    entry = _entry(db_session, "CC", "TH")
    calc = make_calculation(db_session, species_entry_id=entry.id)
    row = make_thermo_scalar(db_session, species_entry=entry)
    row.protocol_declaration = _THERMO_PROTOCOL
    link = attach_thermo_source_calculation(db_session, thermo=row, calculation=calc)
    (point,) = attach_thermo_points(db_session, thermo=row, temperatures_k=[298.15], cp_j_mol_k=[30.0])
    nasa = attach_thermo_nasa(db_session, thermo=row)
    (interval, *_) = attach_thermo_nasa9(db_session, thermo=row)
    wilhoit = attach_thermo_wilhoit(db_session, thermo=row)
    db_session.flush()
    db_session.refresh(row)
    parsed = ThermoRead.model_validate(row)
    protocol = parsed.protocol_declaration
    assert protocol is not None
    assert protocol.recipe is not None
    assert protocol.departures
    return {
        ThermoRead: parsed,
        ThermoSourceCalculationRead: ThermoSourceCalculationRead.model_validate(link),
        ThermoPointRead: ThermoPointRead.model_validate(point),
        ThermoNASARead: ThermoNASARead.model_validate(nasa),
        ThermoNASA9IntervalRead: ThermoNASA9IntervalRead.model_validate(interval),
        ThermoWilhoitRead: ThermoWilhoitRead.model_validate(wilhoit),
        StoredThermoProtocolDeclaration: protocol,
        StoredThermoProtocolCalculationRef: protocol.supporting_calculations[0],
        ThermoProtocolRecipe: protocol.recipe,
        ThermoFormationReference: protocol.formation_reference,
        ThermoThermalApproximation: protocol.thermal_approximation,
        ThermoProtocolDeparture: protocol.departures[0],
    }


_KINETICS_APPLICABILITY = {
    "version": 1,
    "phase": "gas",
    "observable": "rate_coefficient",
    "claim_origin": "source_publication",
    "pressure_dependence": "pressure_dependent",
    "pressure_domain_min_bar": 0.1,
    "pressure_domain_max_bar": 100.0,
    "collider_kind": "specified_collider",
    "colliders": [{"species_ref": "spe_0000000000000000"}],
}

_KINETICS_PROTOCOL = {
    "version": 1,
    "method_kind": "saddle_point_tst",
    "departures": ["geometry"],
    "supporting_calculations": [{"calculation_ref": "calc_0000000000000000", "purpose": "frequency"}],
}


@covers(
    KineticsRead,
    KineticsSourceCalculationRead,
    RateOrientation,
    RateOrientationSpecies,
    StoredKineticsApplicabilityDeclaration,
    StoredKineticsCollider,
    StoredKineticsProtocolDeclaration,
    StoredKineticsProtocolCalculationRef,
)
def _kinetics(db_session):
    reaction, reactant, _ = _reaction_entry(db_session, "KN")
    calc = make_calculation(db_session, species_entry_id=reactant.id)
    row = make_kinetics(db_session, reaction_entry=reaction, direction=KineticsDirection.forward)
    row.applicability_declaration = _KINETICS_APPLICABILITY
    row.protocol_declaration = _KINETICS_PROTOCOL
    link = KineticsSourceCalculation(
        kinetics_id=row.id, calculation_id=calc.id, role=KineticsCalculationRole.freq
    )
    db_session.add(link)
    db_session.flush()
    db_session.refresh(row)
    (parsed,) = kinetics_reads(db_session, [row])
    assert parsed.rate_orientation.consumes
    assert parsed.applicability_declaration is not None
    assert parsed.protocol_declaration is not None
    return {
        KineticsRead: parsed,
        KineticsSourceCalculationRead: KineticsSourceCalculationRead.model_validate(link),
        RateOrientation: parsed.rate_orientation,
        RateOrientationSpecies: parsed.rate_orientation.consumes[0],
        StoredKineticsApplicabilityDeclaration: parsed.applicability_declaration,
        StoredKineticsCollider: parsed.applicability_declaration.colliders[0],
        StoredKineticsProtocolDeclaration: parsed.protocol_declaration,
        StoredKineticsProtocolCalculationRef: parsed.protocol_declaration.supporting_calculations[0],
    }


@covers(TransportRead, TransportSourceCalculationRead)
def _transport(db_session):
    entry = _entry(db_session, "CC", "TR")
    calc = make_calculation(db_session, species_entry_id=entry.id)
    row = make_transport(db_session, species_entry=entry)
    link = attach_transport_source_calculation(
        db_session, transport=row, calculation=calc, role=TransportCalculationRole.full_transport
    )
    db_session.refresh(row)
    return {
        TransportRead: TransportRead.model_validate(row),
        TransportSourceCalculationRead: TransportSourceCalculationRead.model_validate(link),
    }


@covers(
    NetworkRead,
    NetworkReactionRead,
    NetworkSpeciesRead,
    NetworkStateRead,
    NetworkStateParticipantRead,
    NetworkChannelRead,
    NetworkSolveRead,
    NetworkSolveSourceCalculationRead,
    NetworkSolveBathGasRead,
    NetworkSolveEnergyTransferRead,
)
def _network(db_session):
    network, reactant, _, well, channel, solve = _network_world(db_session)
    calc = make_calculation(db_session, species_entry_id=reactant.id)
    source = attach_network_solve_source_calculation(
        db_session, solve=solve, calculation=calc, role=NetworkSolveCalculationRole.well_energy
    )
    bath = attach_network_solve_bath_gas(db_session, solve=solve, species_entry=reactant)
    transfer = NetworkSolveEnergyTransfer(
        solve_id=solve.id, scope="network_wide", model="single_exponential_down", alpha0_cm_inv=200.0
    )
    db_session.add(transfer)
    db_session.flush()
    for row in (network, well, solve):
        db_session.refresh(row)
    return {
        NetworkRead: NetworkRead.model_validate(network),
        NetworkReactionRead: NetworkReactionRead.model_validate(network.reactions[0]),
        NetworkSpeciesRead: NetworkSpeciesRead.model_validate(network.species_links[0]),
        NetworkStateRead: NetworkStateRead.model_validate(well),
        NetworkStateParticipantRead: NetworkStateParticipantRead.model_validate(well.participants[0]),
        NetworkChannelRead: NetworkChannelRead.model_validate(channel),
        NetworkSolveRead: NetworkSolveRead.model_validate(solve),
        NetworkSolveSourceCalculationRead: NetworkSolveSourceCalculationRead.model_validate(source),
        NetworkSolveBathGasRead: NetworkSolveBathGasRead.model_validate(bath),
        NetworkSolveEnergyTransferRead: NetworkSolveEnergyTransferRead.model_validate(transfer),
    }


@covers(
    NetworkKineticsRead,
    NetworkKineticsChebyshevRead,
    NetworkKineticsPlogRead,
    NetworkKineticsPointRead,
)
def _network_kinetics(db_session):
    _, _, _, _, channel, solve = _network_world(db_session)
    row = make_network_kinetics(
        db_session, channel=channel, solve=solve, model_kind=NetworkKineticsModelKind.chebyshev
    )
    chebyshev = attach_network_kinetics_chebyshev(db_session, kinetics=row)
    plog = attach_network_kinetics_plog(db_session, kinetics=row)
    point = attach_network_kinetics_point(
        db_session, kinetics=row, temperature_k=500.0, pressure_bar=1.0, rate_value=1.0
    )
    db_session.refresh(row)
    return {
        NetworkKineticsRead: NetworkKineticsRead.model_validate(row),
        NetworkKineticsChebyshevRead: NetworkKineticsChebyshevRead.model_validate(chebyshev),
        NetworkKineticsPlogRead: NetworkKineticsPlogRead.model_validate(plog),
        NetworkKineticsPointRead: NetworkKineticsPointRead.model_validate(point),
    }


@covers(
    EnergyCorrectionSchemeRead,
    EnergyCorrectionSchemeAtomParamRead,
    EnergyCorrectionSchemeBondParamRead,
    EnergyCorrectionSchemeComponentParamRead,
    FrequencyScaleFactorRead,
)
def _scheme(db_session):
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
    return {
        EnergyCorrectionSchemeRead: EnergyCorrectionSchemeRead.model_validate(scheme),
        EnergyCorrectionSchemeAtomParamRead: EnergyCorrectionSchemeAtomParamRead.model_validate(atom),
        EnergyCorrectionSchemeBondParamRead: EnergyCorrectionSchemeBondParamRead.model_validate(bond),
        EnergyCorrectionSchemeComponentParamRead: EnergyCorrectionSchemeComponentParamRead.model_validate(
            component
        ),
        FrequencyScaleFactorRead: FrequencyScaleFactorRead.model_validate(make_frequency_scale_factor(db_session)),
    }


@covers(AppliedEnergyCorrectionRead, AppliedEnergyCorrectionComponentRead)
def _applied(db_session):
    entry = _entry(db_session, "CC", "AP")
    row = make_applied_energy_correction(
        db_session,
        target_species_entry=entry,
        scheme=make_energy_correction_scheme(db_session),
        components=[(AppliedCorrectionComponentKind.atom, "C", 1, 0.1, 0.1)],
    )
    db_session.refresh(row)
    return {
        AppliedEnergyCorrectionRead: AppliedEnergyCorrectionRead.model_validate(row),
        AppliedEnergyCorrectionComponentRead: AppliedEnergyCorrectionComponentRead.model_validate(
            row.components[0]
        ),
    }


@pytest.mark.parametrize("world", [w for w, _ in _WORLDS], ids=lambda w: w.__name__.strip("_"))
def test_a_world_validates_every_schema_it_declares(db_session, world):
    declared = next(schemas for registered, schemas in _WORLDS if registered is world)
    built = world(db_session)
    assert set(built) == set(declared)
    for schema, instance in built.items():
        assert isinstance(instance, schema)


def test_every_nested_read_type_of_a_product_read_schema_has_a_sweep_case():
    nested: set[type] = set()
    for root in PRODUCT_READ_SCHEMAS:
        _nested_models(root, nested)
    covered = {schema for _, schemas in _WORLDS for schema in schemas}
    assert {s.__name__ for s in nested - covered} == set()


def test_the_guard_sees_the_nested_types_it_exists_for():
    nested: set[type] = set()
    for root in PRODUCT_READ_SCHEMAS:
        _nested_models(root, nested)
    assert {StoredThermoProtocolDeclaration, StoredKineticsCollider, RateOrientationSpecies} <= nested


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
        **kwargs,
    )
    db_session.refresh(row)
    assert AppliedEnergyCorrectionRead.model_validate(row)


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
    assert AppliedEnergyCorrectionRead.model_validate(row)


def test_an_applied_correction_validates_whatever_role_its_source_serves(db_session):
    entry = _entry(db_session, "CC", "AR")
    row = make_applied_energy_correction(
        db_session,
        target_species_entry=entry,
        scheme=make_energy_correction_scheme(db_session),
        application_role=EnergyCorrectionApplicationRole.zpe,
    )
    db_session.refresh(row)
    assert AppliedEnergyCorrectionRead.model_validate(row)


def test_a_torsion_coordinate_with_a_repeated_atom_validates(db_session):
    entry = _entry(db_session, "CC", "RA")
    row = make_statmech(db_session, species_entry=entry)
    torsion = attach_statmech_torsion(db_session, statmech=row, atoms=(1, 1, 2, 3))
    db_session.refresh(row)
    assert StatmechTorsionCoordinateRead.model_validate(torsion.coordinates[0]).atom2_index == 1
    assert StatmechRead.model_validate(row).torsions[0].coordinates[0].atom1_index == 1


def test_the_statmech_route_reads_a_torsion_coordinate_with_a_repeated_atom(client, db_session):
    entry = _entry(db_session, "CC", "RB")
    row = make_statmech(db_session, species_entry=entry)
    attach_statmech_torsion(db_session, statmech=row, atoms=(1, 1, 2, 3))
    set_review(
        db_session,
        record_type=SubmissionRecordType.statmech,
        record_id=row.id,
        status=RecordReviewStatus.approved,
    )
    response = client.get(f"/api/v1/statmech/{row.id}")
    assert response.status_code == 200, response.text
    assert response.json()["torsions"][0]["coordinates"][0]["atom2_index"] == 1


def test_a_thermo_point_at_a_non_positive_temperature_validates(db_session):
    entry = _entry(db_session, "CC", "TP")
    row = make_thermo_scalar(db_session, species_entry=entry)
    (point,) = attach_thermo_points(db_session, thermo=row, temperatures_k=[0.0], cp_j_mol_k=[30.0])
    assert ThermoPointRead.model_validate(point).temperature_k == 0.0


def test_an_energy_transfer_with_a_non_positive_reference_temperature_validates(db_session):
    _, _, _, _, _, solve = _network_world(db_session)
    transfer = NetworkSolveEnergyTransfer(solve_id=solve.id, scope="network_wide", t_ref_k=0.0)
    db_session.add(transfer)
    db_session.flush()
    assert NetworkSolveEnergyTransferRead.model_validate(transfer).t_ref_k == 0.0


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


def test_the_applied_correction_list_filters_by_transition_state_target(client, db_session):
    scheme = make_energy_correction_scheme(db_session)
    wanted, other = _ts_entry(db_session), _ts_entry(db_session)
    rows = {}
    for name, ts_entry in (("wanted", wanted), ("other", other)):
        rows[name] = make_applied_energy_correction(
            db_session,
            target_transition_state_entry=ts_entry,
            scheme=scheme,
            application_role=EnergyCorrectionApplicationRole.bac_total,
        )
        set_review(
            db_session,
            record_type=SubmissionRecordType.applied_energy_correction,
            record_id=rows[name].id,
            status=RecordReviewStatus.approved,
        )
    response = client.get(
        "/api/v1/applied-energy-corrections", params={"target_transition_state_entry_id": wanted.id}
    )
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()["items"]] == [rows["wanted"].id]
