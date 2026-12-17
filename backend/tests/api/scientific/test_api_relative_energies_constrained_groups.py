"""Relative conformer energies leave out the groups made only of constrained optimisations.

A constrained group (a point along a reaction path) is not a conformer of the molecule, so it is no member of the
population, whatever determinations it has, and it does not count toward the population bound. The response and the
manifest say how many were left out. A caller that names a group (the reference, or a member) gets it.
"""

from __future__ import annotations

import copy

import pytest

from app.db.models.calculation import CalculationConstraint
from app.db.models.common import ConstraintKind, StructureDeterminationTargetKind
from app.services.relative_conformer_energy import replay_matches, replay_relative_energies
from app.services.structure_selection.manifest import ReplayError, digest
from tests.api.scientific.test_api_relative_conformer_energies import body, conformer, url
from tests.services.scientific_read._factories import attach_output_geometry, make_calculation
from tests.services.structure_selection._support import make_world
from tests.services.structure_selection.test_service import build_basin


def constrained(world, energy):
    """A conformer group whose one observation rests on a constrained optimisation (and, when given, has an energy)."""
    group, obs = conformer(world, None)
    calc = make_calculation(
        world.session,
        species_entry_id=world.entry.id,
        conformer_observation_id=obs.id,
        lot_id=world.lot.id,
    )
    attach_output_geometry(world.session, calculation=calc, geometry=world.geometry)
    world.session.add(
        CalculationConstraint(
            calculation_id=calc.id, constraint_index=1, constraint_kind=ConstraintKind.bond, atom1_index=1, atom2_index=2
        )
    )
    if energy is not None:
        build_basin(world, energy=energy, observation=obs, target=StructureDeterminationTargetKind.conformer_basin)
    world.session.flush()
    return group, obs


@pytest.fixture
def entry(db_session):
    world = make_world(db_session)
    real, _ = conformer(world, -76.400)
    other, _ = conformer(world, -76.401)
    points = [constrained(world, -76.3 + i * 0.01)[0] for i in range(3)]
    world.settle()
    return world, real, other, points


def _refs(out):
    return [m["conformer_ref"] for m in out["members"]]


def test_the_members_are_the_real_groups_and_the_response_counts_the_rest(client, entry):
    world, real, other, points = entry
    response = client.post(url(world.entry), json=body(world, real))
    assert response.status_code == 200, response.text
    out = response.json()
    assert sorted(_refs(out)) == sorted([real.public_ref, other.public_ref])
    assert out["constrained_groups_omitted"] == 3


def test_the_manifest_lists_the_left_out_groups_and_replays(client, entry):
    world, real, _, points = entry
    manifest = client.post(url(world.entry, manifest=True), json=body(world, real)).json()
    assert manifest["population"]["constrained_groups_omitted"] == sorted(p.public_ref for p in points)
    assert not set(manifest["population"]["groups"]) & {p.public_ref for p in points}
    assert replay_matches(manifest)


def test_a_manifest_made_before_the_field_existed_replays_as_if_it_omitted_none(client, entry):
    world, real, *_ = entry
    manifest = client.post(url(world.entry, manifest=True), json=body(world, real)).json()
    old = copy.deepcopy(manifest)
    del old["population"]["constrained_groups_omitted"]
    old["integrity"]["manifest_sha256"] = digest({k: v for k, v in old.items() if k != "integrity"})
    assert replay_matches(old)


def test_a_manifest_that_both_compares_and_omits_a_group_is_refused(client, entry):
    world, real, _, points = entry
    manifest = client.post(url(world.entry, manifest=True), json=body(world, real)).json()
    forged = copy.deepcopy(manifest)
    forged["population"]["constrained_groups_omitted"] = [real.public_ref]
    forged["integrity"]["manifest_sha256"] = digest({k: v for k, v in forged.items() if k != "integrity"})
    with pytest.raises(ReplayError) as raised:
        replay_relative_energies(forged)
    assert raised.value.code == "inconsistent_manifest"


def test_a_constrained_reference_stays_the_reference(client, entry):
    world, real, other, points = entry
    out = client.post(url(world.entry), json=body(world, points[0])).json()
    assert points[0].public_ref in _refs(out)
    assert out["constrained_groups_omitted"] == 2
    assert out["reference"]["conformer_ref"] == points[0].public_ref


def test_a_named_member_is_compared_even_when_constrained(client, entry):
    world, real, other, points = entry
    out = client.post(
        url(world.entry), json=body(world, real, member_refs=[points[1].public_ref])
    )
    assert out.status_code == 200, out.text
    refs = _refs(out.json())
    assert sorted(refs) == sorted([real.public_ref, points[1].public_ref])
    assert out.json()["constrained_groups_omitted"] == 0


def test_constrained_groups_do_not_count_toward_the_population_bound(client, entry, monkeypatch):
    world, real, other, points = entry
    monkeypatch.setattr("app.services.relative_conformer_energy.bounds.MAX_MEMBERS", 2)
    response = client.post(url(world.entry), json=body(world, real))
    assert response.status_code == 200, response.text
    assert response.json()["constrained_groups_omitted"] == 3
