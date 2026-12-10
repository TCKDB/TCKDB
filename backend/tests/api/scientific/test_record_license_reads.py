"""Calculation, geometry and conformer reads state the licence they are shared under, as product reads do.

A calculation is ORCA-derived when it ran in ORCA (or an input of its composite did); a geometry when a calculation
that produced it did; a conformer group or observation when a calculation it holds did. A calculation's dependency
edges are not followed.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.db.models.calculation import Calculation, CalculationDependency, CalculationInputGeometry
from app.db.models.common import CalculationDependencyRole, CalculationType
from app.db.models.species import SpeciesEntry
from app.services.data_license import DEFAULT_DATA_LICENSE, NC_LICENSE, ORCA_NOTICE_KEY, ORCA_NOTICE_TEXT
from tests.api.scientific.test_record_license_block import ORCA_BLOCK, PLAIN_BLOCK, _blocks, _Statements
from tests.services._orca_world import PLANTERS, conformer_in_world, make_world, release_of
from tests.services.scientific_read._factories import attach_output_geometry, make_geometry

pytestmark = pytest.mark.usefixtures("stamped_scientific")

BASE = "/api/v1/scientific"
NOTICES = {ORCA_NOTICE_KEY: ORCA_NOTICE_TEXT}


def _worlds(db_session):
    """One ORCA world and one Gaussian world on the same species entry."""
    orca = make_world(db_session, "ORCA")
    return orca, replace(orca, release=release_of(db_session, "Gaussian"))


def _entry_ref(db_session, world) -> str:
    return db_session.get(SpeciesEntry, world.species_entry.id).public_ref


def _notices(body):
    return body["license_notices"]


@pytest.mark.parametrize(("program", "block"), [("ORCA", ORCA_BLOCK), ("Gaussian", PLAIN_BLOCK)])
def test_calculation_detail_carries_license_block(client, db_session, program, block):
    calc = make_world(db_session, program).calc()
    resp = client.get(f"{BASE}/calculations/{calc.public_ref}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["record"]["calculation"]["license"] == block
    assert _notices(body) == (NOTICES if program == "ORCA" else None)


def test_a_calculation_that_only_depends_on_orca_reads_the_default(client, db_session):
    orca, gaussian = _worlds(db_session)
    parent = orca.calc(type=CalculationType.opt)
    child = gaussian.calc(type=CalculationType.freq)
    db_session.add(
        CalculationDependency(
            parent_calculation_id=parent.id,
            child_calculation_id=child.id,
            dependency_role=CalculationDependencyRole.freq_on,
        )
    )
    db_session.flush()
    resp = client.get(f"{BASE}/calculations/{child.public_ref}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["record"]["calculation"]["license"] == PLAIN_BLOCK
    assert _notices(resp.json()) is None


def test_a_composite_calculation_reads_the_licence_of_its_inputs(client, db_session):
    _, composite_id = PLANTERS["calculation_composite_input"](make_world(db_session, "ORCA"))
    ref = db_session.get(Calculation, composite_id).public_ref
    resp = client.get(f"{BASE}/calculations/{ref}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["record"]["calculation"]["license"] == ORCA_BLOCK


@pytest.mark.parametrize("path", ["calculations", "species-calculations"])
def test_calculation_search_carries_license_blocks(client, db_session, path):
    orca, gaussian = _worlds(db_session)
    orca_calc, plain_calc = orca.calc(), gaussian.calc()
    resp = client.get(f"{BASE}/{path}/search", params={"species_entry_ref": _entry_ref(db_session, orca), "limit": 50})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    blocks = _blocks(body, "calculation_ref")
    assert blocks[orca_calc.public_ref] == ORCA_BLOCK
    assert blocks[plain_calc.public_ref] == PLAIN_BLOCK
    assert _notices(body) == NOTICES


@pytest.mark.parametrize("path", ["calculations", "species-calculations"])
def test_calculation_search_without_orca_carries_no_notice(client, db_session, path):
    world = make_world(db_session, "Gaussian")
    calc = world.calc()
    resp = client.get(f"{BASE}/{path}/search", params={"species_entry_ref": _entry_ref(db_session, world)})
    assert resp.status_code == 200, resp.text
    assert _blocks(resp.json(), "calculation_ref")[calc.public_ref] == PLAIN_BLOCK
    assert _notices(resp.json()) is None


@pytest.mark.parametrize(("program", "block"), [("ORCA", ORCA_BLOCK), ("Gaussian", PLAIN_BLOCK)])
def test_geometry_detail_carries_license_block(client, db_session, program, block):
    world = make_world(db_session, program)
    geometry = make_geometry(db_session)
    attach_output_geometry(db_session, calculation=world.calc(type=CalculationType.opt), geometry=geometry)
    resp = client.get(f"{BASE}/geometries/{geometry.public_ref}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["license"] == block
    assert _notices(body) == (NOTICES if program == "ORCA" else None)


@pytest.mark.parametrize("planter", ["scan_point_geometry", "irc_point_geometry", "path_search_point_geometry"])
@pytest.mark.parametrize(("program", "block"), [("ORCA", ORCA_BLOCK), ("Gaussian", PLAIN_BLOCK)])
def test_a_point_geometry_carries_the_licence_of_the_calculation_that_wrote_it(client, db_session, planter, program, block):
    """A geometry written only as a scan, IRC or path-search point has no output-geometry row."""
    from app.db.models.geometry import Geometry

    _, geometry_id = PLANTERS[planter](make_world(db_session, program))
    resp = client.get(f"{BASE}/geometries/{db_session.get(Geometry, geometry_id).public_ref}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["license"] == block


def test_a_geometry_only_consumed_by_orca_reads_the_default(client, db_session):
    """An input geometry is not a produced one: only an output geometry makes the calculation a producer."""
    world = make_world(db_session, "ORCA")
    geometry = make_geometry(db_session)
    db_session.add(
        CalculationInputGeometry(calculation_id=world.calc(type=CalculationType.opt).id, geometry_id=geometry.id, input_order=1)
    )
    db_session.flush()
    resp = client.get(f"{BASE}/geometries/{geometry.public_ref}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["license"] == PLAIN_BLOCK


@pytest.mark.parametrize(("program", "block"), [("ORCA", ORCA_BLOCK), ("Gaussian", PLAIN_BLOCK)])
def test_conformer_detail_carries_license_blocks(client, db_session, program, block):
    group, observation = conformer_in_world(make_world(db_session, program))
    expected_notices = NOTICES if program == "ORCA" else None

    resp = client.get(f"{BASE}/conformer-groups/{group.public_ref}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["record"]["conformer_group"]["license"] == block
    assert _notices(resp.json()) == expected_notices

    resp = client.get(f"{BASE}/conformer-observations/{observation.public_ref}")
    assert resp.status_code == 200, resp.text
    record = resp.json()["record"]
    assert record["conformer_observation"]["license"] == block
    assert record["conformer_group"]["license"] == block
    assert _notices(resp.json()) == expected_notices


def test_a_group_reads_nc_while_its_gaussian_observation_reads_the_default(client, db_session):
    orca, gaussian = _worlds(db_session)
    group, _ = conformer_in_world(orca)
    _, gaussian_observation = conformer_in_world(gaussian)
    gaussian_observation.conformer_group_id = group.id
    db_session.flush()
    resp = client.get(f"{BASE}/conformer-observations/{gaussian_observation.public_ref}")
    assert resp.status_code == 200, resp.text
    record = resp.json()["record"]
    assert record["conformer_observation"]["license"] == PLAIN_BLOCK
    assert record["conformer_group"]["license"] == ORCA_BLOCK


def test_conformers_search_carries_license_blocks(client, db_session):
    orca, gaussian = _worlds(db_session)
    orca_group, orca_observation = conformer_in_world(orca)
    plain_group, plain_observation = conformer_in_world(gaussian)
    resp = client.get(
        f"{BASE}/conformers/search",
        params={"species_entry_ref": _entry_ref(db_session, orca), "include": ["observations", "observation_details"], "limit": 50},
    )
    body = resp.json()
    groups = _blocks(body, "conformer_group_ref")
    observations = _blocks(body, "conformer_observation_ref")
    assert groups[orca_group.public_ref] == ORCA_BLOCK
    assert groups[plain_group.public_ref] == PLAIN_BLOCK
    assert observations[orca_observation.public_ref] == ORCA_BLOCK
    assert observations[plain_observation.public_ref] == PLAIN_BLOCK
    assert _notices(body) == NOTICES


@pytest.mark.parametrize(("program", "block", "notices"), [("ORCA", ORCA_BLOCK, NOTICES), ("Gaussian", PLAIN_BLOCK, None)])
def test_reaction_full_conformers_carry_license_blocks(client, db_session, program, block, notices):
    world = make_world(db_session, program)
    group, _ = conformer_in_world(world)
    resp = client.get(f"{BASE}/reaction-entries/{world.reaction_entry.public_ref}/full?include=conformers")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    items = [item for participant in body["conformers"] for item in participant["conformer_groups"]]
    assert [item["conformer_group"]["conformer_group_ref"] for item in items] == [group.public_ref]
    assert items[0]["conformer_group"]["license"] == block
    assert _notices(body) == notices


@pytest.mark.parametrize("limit", [1, 6])
def test_calculation_and_conformer_pages_cost_one_licence_statement(client, db_session, limit):
    world = make_world(db_session, "ORCA")
    for _ in range(6):
        world.calc()
        conformer_in_world(world)
    scope = {"species_entry_ref": _entry_ref(db_session, world), "limit": limit}
    bind = db_session.get_bind()
    for path in ("calculations", "species-calculations", "conformers"):
        with _Statements(bind) as seen:
            resp = client.get(f"{BASE}/{path}/search", params=scope)
        assert resp.status_code == 200, resp.text
        assert len(resp.json()["records"]) == min(limit, 6)
        assert seen.licence == 1, path


def test_every_calculation_geometry_conformer_model_is_licensed():
    from app.schemas.reads import (
        scientific_calculation,
        scientific_conformer,
        scientific_geometry,
        scientific_species_calculations,
    )
    from app.services.scientific_read.record_license import LICENSED_MODELS

    named = set(LICENSED_MODELS)
    assert {
        scientific_calculation.CalculationCoreBlock,
        scientific_species_calculations.CalculationCoreBlock,
        scientific_geometry.ScientificGeometryResponse,
        scientific_conformer.ConformerGroupCoreBlock,
        scientific_conformer.ConformerObservationCoreBlock,
    } <= named
    assert NC_LICENSE != DEFAULT_DATA_LICENSE
