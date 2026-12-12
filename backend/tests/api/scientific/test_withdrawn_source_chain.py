"""A rejected source withdraws, under curated, every approved record resting on it through required edges.

A deprecated source withdraws its direct dependents only. A curator stops the chain at a record by resolving its task
``stands``; an identity edge never carries it.
"""

from __future__ import annotations

import json

import pytest

from app.db.models.common import RecordReviewStatus
from app.db.models.network_pdep import NetworkSolveChannelTreatment
from app.services.record_review import set_record_review_status
from tests._approval_sources_world import (
    T,
    approve,
    approve_calculations,
    approve_identities,
    chain_world,
    deep_world,
    entry,
    linked_calculations,
    review_status,
    solve_with_path,
)
from tests.api.scientific.test_withdrawn_source_floor import BASE, _review_holder, marked_statements
from tests.services.scientific_read._factories import make_kinetics, make_statmech, make_thermo_scalar, set_review

S = RecordReviewStatus
TASKS = "/api/v1/record-source-tasks"


@pytest.fixture
def curator(login_as, _api_curator_user):
    return login_as(_api_curator_user)


def _withdraw(session, curator, calculation, status=S.rejected):
    return set_record_review_status(session, record_type=T.calculation, record_id=calculation.id, status=status, actor=curator)


def _thermo_url(world, profile: str, tail: str = "") -> str:
    return f"{BASE}/species-entries/{world.owner.public_ref}/thermo?profile={profile}{tail}"


def _statmech_url(world, profile: str) -> str:
    return f"{BASE}/species-entries/{world.owner.public_ref}/statmech?profile={profile}"


def _roots(record: dict) -> list[dict]:
    return _review_holder(record)["review"]["rests_on"]["withdrawn_roots"]


def _task_of(client, record_ref: str) -> dict:
    items = client.get(f"{TASKS}?state=all&limit=200").json()["items"]
    (task,) = [i for i in items if i["record_ref"] == record_ref]
    return task


def _resolve(client, record_ref: str, outcome: str) -> None:
    response = client.post(f"{TASKS}/{_task_of(client, record_ref)['task_ref']}/resolve", json={"outcome": outcome})
    assert response.status_code == 200, response.text[:500]


def _ref_of(record: dict, key: str) -> str:
    return record[key] if key in record else next(v[key] for v in record.values() if isinstance(v, dict) and key in v)


def _listed(client, url: str, key: str) -> list[str]:
    response = client.get(url)
    assert response.status_code == 200, response.text[:800]
    return [_ref_of(r, key) for r in response.json()["records"]]


def test_rejected_freq_withdraws_statmech_and_thermo_under_curated(client, db_session):
    world = chain_world(db_session)
    set_review(db_session, record_type=T.calculation, record_id=world.freq.id, status=S.rejected)

    thermo = client.get(_thermo_url(world, "curated")).json()
    statmech = client.get(_statmech_url(world, "curated")).json()
    searched = client.get(f"{BASE}/thermo/search?species_ref={world.owner.species.public_ref}&profile=curated").json()
    statmech_searched = client.get(
        f"{BASE}/statmech/search?species_entry_ref={world.owner.public_ref}&profile=curated"
    ).json()

    for body in (thermo, statmech, searched, statmech_searched):
        assert body["records"] == []
    assert thermo["pagination"]["total"] == 0 and thermo["review_summary"]["total"] == 0
    assert statmech["pagination"]["total"] == 0 and statmech["review_summary"]["total"] == 0
    assert review_status(db_session, T.thermo, world.thermo.id) == "approved"
    assert review_status(db_session, T.statmech, world.statmech.id) == "approved"


def test_a_curated_export_drops_the_thermo_resting_through_the_statmech(
    client, db_session, login_as, _api_curator_user
):
    world = chain_world(db_session)
    set_review(db_session, record_type=T.calculation, record_id=world.freq.id, status=S.rejected)
    login_as(_api_curator_user)

    def export(profile):
        response = client.get(
            f"{BASE}/export/ndjson",
            params={"species_ref": world.owner.public_ref, "min_review_status": "not_reviewed", "profile": profile},
        )
        assert response.status_code == 200, response.text[:500]
        return response.text

    assert world.thermo.public_ref in export("exploratory")
    assert world.thermo.public_ref not in export("curated")


def test_exploratory_names_the_root_in_withdrawn_roots(client, db_session):
    world = chain_world(db_session)
    set_review(db_session, record_type=T.calculation, record_id=world.freq.id, status=S.rejected)

    (thermo,) = client.get(_thermo_url(world, "exploratory")).json()["records"]
    (statmech,) = client.get(_statmech_url(world, "exploratory")).json()["records"]

    root = {"ref": world.freq.public_ref, "kind": "calculation", "status": "rejected"}
    assert _review_holder(statmech)["review"]["rests_on"]["sources_withdrawn"] is True
    assert _review_holder(thermo)["review"]["rests_on"]["sources_withdrawn"] is True
    assert _roots(statmech) == [{**root, "direct": True}]
    assert _roots(thermo) == [{**root, "direct": False}]


def test_a_root_the_record_cites_and_reaches_through_the_chain_is_direct(client, db_session):
    world = chain_world(db_session, thermo_cites_freq=True)
    set_review(db_session, record_type=T.calculation, record_id=world.freq.id, status=S.rejected)

    (thermo,) = client.get(_thermo_url(world, "exploratory")).json()["records"]

    assert _roots(thermo) == [{"ref": world.freq.public_ref, "kind": "calculation", "status": "rejected", "direct": True}]


def test_deprecated_freq_withdraws_only_the_statmech(client, db_session):
    world = chain_world(db_session)
    set_review(db_session, record_type=T.calculation, record_id=world.freq.id, status=S.deprecated)

    assert _listed(client, _statmech_url(world, "curated"), "statmech_ref") == []
    assert _listed(client, _thermo_url(world, "curated"), "thermo_ref") == [world.thermo.public_ref]
    (thermo,) = client.get(_thermo_url(world, "exploratory")).json()["records"]
    (statmech,) = client.get(_statmech_url(world, "exploratory")).json()["records"]
    assert thermo["review"]["rests_on"]["sources_withdrawn"] is False and _roots(thermo) == []
    assert _roots(statmech) == [
        {"ref": world.freq.public_ref, "kind": "calculation", "status": "deprecated", "direct": True}
    ]


def test_stands_brings_the_chain_back(client, db_session, curator):
    world = chain_world(db_session)
    _withdraw(db_session, curator, world.freq)
    assert _listed(client, _thermo_url(world, "curated"), "thermo_ref") == []

    _resolve(client, world.statmech.public_ref, "stands")

    assert _listed(client, _statmech_url(world, "curated"), "statmech_ref") == [world.statmech.public_ref]
    assert _listed(client, _thermo_url(world, "curated"), "thermo_ref") == [world.thermo.public_ref]
    (thermo,) = client.get(_thermo_url(world, "exploratory")).json()["records"]
    assert thermo["review"]["rests_on"]["sources_withdrawn"] is False and _roots(thermo) == []


def test_affected_keeps_it_withdrawn(client, db_session, curator):
    world = chain_world(db_session)
    _withdraw(db_session, curator, world.freq)

    _resolve(client, world.statmech.public_ref, "affected")

    assert _listed(client, _statmech_url(world, "curated"), "statmech_ref") == []
    assert _listed(client, _thermo_url(world, "curated"), "thermo_ref") == []


def test_stands_on_the_thermo_alone_leaves_the_statmech_withdrawn(client, db_session, curator):
    world = chain_world(db_session)
    _withdraw(db_session, curator, world.freq)

    _resolve(client, world.thermo.public_ref, "stands")

    assert _listed(client, _statmech_url(world, "curated"), "statmech_ref") == []
    assert _listed(client, _thermo_url(world, "curated"), "thermo_ref") == [world.thermo.public_ref]


def test_one_exempted_path_of_two_roots_stays_withdrawn(client, db_session, curator):
    world = chain_world(db_session, thermo_direct=("freq",))
    (other,) = world.direct
    _withdraw(db_session, curator, world.freq)
    _withdraw(db_session, curator, other)

    _resolve(client, world.statmech.public_ref, "stands")

    assert _listed(client, _thermo_url(world, "curated"), "thermo_ref") == []
    (thermo,) = client.get(_thermo_url(world, "exploratory")).json()["records"]
    assert _roots(thermo) == [{"ref": other.public_ref, "kind": "calculation", "status": "rejected", "direct": True}]


def test_reapproving_the_root_clears_the_chain_and_leaves_tasks_open(client, db_session, curator):
    world = chain_world(db_session)
    _withdraw(db_session, curator, world.freq)
    set_record_review_status(db_session, record_type=T.calculation, record_id=world.freq.id, status=S.under_review, actor=curator)
    approve(db_session, T.calculation, world.freq.id)

    assert _listed(client, _statmech_url(world, "curated"), "statmech_ref") == [world.statmech.public_ref]
    assert _listed(client, _thermo_url(world, "curated"), "thermo_ref") == [world.thermo.public_ref]
    assert client.get(f"{TASKS}?state=open").json()["total"] == 2


def test_a_root_status_other_than_the_stood_one_is_not_exempt(client, db_session, curator):
    world = chain_world(db_session)
    _withdraw(db_session, curator, world.freq, S.deprecated)
    _resolve(client, world.statmech.public_ref, "stands")
    assert _listed(client, _statmech_url(world, "curated"), "statmech_ref") == [world.statmech.public_ref]

    set_review(db_session, record_type=T.calculation, record_id=world.freq.id, status=S.rejected)

    assert _listed(client, _statmech_url(world, "curated"), "statmech_ref") == []
    assert _listed(client, _thermo_url(world, "curated"), "thermo_ref") == []


def test_stands_resolved_after_the_root_moved_to_the_other_withdrawn_status_applies(client, db_session, curator):
    world = chain_world(db_session)
    _withdraw(db_session, curator, world.freq, S.rejected)
    _withdraw(db_session, curator, world.freq, S.deprecated)
    assert _listed(client, _statmech_url(world, "curated"), "statmech_ref") == []

    _resolve(client, world.statmech.public_ref, "stands")

    assert _listed(client, _statmech_url(world, "curated"), "statmech_ref") == [world.statmech.public_ref]
    assert _listed(client, _thermo_url(world, "curated"), "thermo_ref") == [world.thermo.public_ref]


def test_stands_resolved_after_a_reopened_deprecated_root_was_rejected_applies(client, db_session, curator):
    world = chain_world(db_session)
    _withdraw(db_session, curator, world.freq, S.deprecated)
    _withdraw(db_session, curator, world.freq, S.under_review)
    _withdraw(db_session, curator, world.freq, S.rejected)
    assert _listed(client, _thermo_url(world, "curated"), "thermo_ref") == []

    _resolve(client, world.statmech.public_ref, "stands")

    assert _listed(client, _statmech_url(world, "curated"), "statmech_ref") == [world.statmech.public_ref]
    assert _listed(client, _thermo_url(world, "curated"), "thermo_ref") == [world.thermo.public_ref]


def test_a_task_follows_the_status_of_its_root_while_it_is_open(client, db_session, curator):
    world = chain_world(db_session)
    _withdraw(db_session, curator, world.freq, S.rejected)
    _withdraw(db_session, curator, world.freq, S.deprecated)

    task = _task_of(client, world.statmech.public_ref)

    assert task["state"] == "open" and task["source_status_at_open"] == "deprecated"
    assert client.get(f"{TASKS}?state=open").json()["total"] == 2


def test_curated_names_no_root_ref(client, db_session):
    world = chain_world(db_session)
    set_review(db_session, record_type=T.calculation, record_id=world.freq.id, status=S.rejected)

    bodies = [
        client.get(_thermo_url(world, "curated")).text,
        client.get(_statmech_url(world, "curated")).text,
        client.get(f"{BASE}/statmech/{world.statmech.public_ref}?profile=curated").text,
    ]

    detail = json.loads(bodies[2])
    holder = _review_holder(detail["record"])["review"]["rests_on"]
    assert holder["sources_withdrawn"] is True and holder["withdrawn_roots"] == []
    for body in bodies:
        assert world.freq.public_ref not in body


def test_the_root_is_named_once_for_a_record_with_several_paths(client, db_session):
    world = chain_world(db_session, thermo_cites_freq=True)
    set_review(db_session, record_type=T.calculation, record_id=world.freq.id, status=S.rejected)

    (thermo,) = client.get(_thermo_url(world, "exploratory")).json()["records"]

    assert [r["ref"] for r in _roots(thermo)] == [world.freq.public_ref]


def test_solve_cited_transport_never_withdraws_or_carries(client, db_session, curator):
    """The calculation behind a transport a solve cites withdraws the transport, never the solve."""
    from app.db.models.common import ScientificOriginKind
    from app.db.models.network_pdep import NetworkSolveTransport
    from tests.services.scientific_read._factories import (
        make_literature,
        make_network,
        make_network_solve,
        make_species,
        make_species_entry,
        make_transport,
        next_inchi_key,
    )

    network = make_network(db_session)
    solve = make_network_solve(db_session, network=network)
    lj_entry = make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("CHN")))
    transport = make_transport(
        db_session,
        species_entry=lj_entry,
        scientific_origin=ScientificOriginKind.computed,
        literature_id=make_literature(db_session, title="Transport source").id,
    )
    db_session.add(NetworkSolveTransport(solve_id=solve.id, species_entry_id=lj_entry.id, transport_id=transport.id))
    db_session.flush()
    left = approve_calculations(db_session, T.transport, transport.id, leave_roles=frozenset({"full_transport"}))
    assert left, "the transport cites a full_transport calculation"
    approve_calculations(db_session, T.network_solve, solve.id)
    approve(db_session, T.transport, transport.id)
    approve(db_session, T.network_solve, solve.id)
    approve(db_session, T.network, network.id)
    approve_identities(db_session, lj_entry)

    set_record_review_status(db_session, record_type=T.calculation, record_id=left[0], status=S.rejected, actor=curator)

    tasks = client.get(f"{TASKS}?state=all&limit=200").json()["items"]
    assert {t["record_type"] for t in tasks} == {"transport"}
    listed = client.get(f"{BASE}/network-solves/search?network_ref={network.public_ref}&profile=curated")
    (record,) = listed.json()["records"]
    assert _review_holder(record)["review"]["rests_on"]["sources_withdrawn"] is False
    assert _listed(client, f"{BASE}/species-entries/{lj_entry.public_ref}/transport?profile=curated", "transport_ref") == []
    assert _roots(record) == []


def test_curated_floor_costs_the_same_statements_for_2_and_10_chains(client, db_session):
    """Records resting through a statmech cost no statement of their own: one floor statement, one roots statement."""
    counts = {}
    for size in (2, 10):
        owner = entry(db_session)
        approve_identities(db_session, owner)
        from tests.services.scientific_read._factories import make_statmech

        for index in range(size):
            statmech = make_statmech(db_session, species_entry=owner)
            thermo = make_thermo_scalar(db_session, species_entry=owner, statmech_id=statmech.id)
            left = approve_calculations(db_session, T.statmech, statmech.id, leave_roles=frozenset({"freq"}))
            approve_calculations(db_session, T.thermo, thermo.id)
            approve(db_session, T.statmech, statmech.id)
            approve(db_session, T.thermo, thermo.id)
            if index % 2:
                set_review(db_session, record_type=T.calculation, record_id=left[0], status=S.rejected)
        url = f"{BASE}/species-entries/{owner.public_ref}/thermo?profile=curated&limit=100"
        for _ in range(2):
            with marked_statements(db_session, "withdrawn_source") as floor, marked_statements(
                db_session, "rests_on_roots"
            ) as roots:
                response = client.get(url)
        assert response.status_code == 200, response.text[:500]
        assert len(response.json()["records"]) == size - size // 2
        counts[size] = (len(floor), len(roots))

    assert counts[2] == counts[10] == (1, 1), counts


def _sound_chains(session, owner, size: int) -> None:
    from tests.services.scientific_read._factories import make_statmech

    for _ in range(size):
        statmech = make_statmech(session, species_entry=owner)
        thermo = make_thermo_scalar(session, species_entry=owner, statmech_id=statmech.id)
        approve_calculations(session, T.statmech, statmech.id)
        approve_calculations(session, T.thermo, thermo.id)
        approve(session, T.statmech, statmech.id)
        approve(session, T.thermo, thermo.id)


def test_curated_search_costs_the_same_statements_for_2_and_10_chains(client, db_session):
    """Sound chains add no statement per record, with a withdrawn chain in the same scope."""
    counts = {}
    for size in (2, 10):
        world = chain_world(db_session)
        set_review(db_session, record_type=T.calculation, record_id=world.freq.id, status=S.rejected)
        _sound_chains(db_session, world.owner, size)
        url = f"{BASE}/thermo/search?species_ref={world.owner.species.public_ref}&profile=curated&limit=100"
        for _ in range(2):
            with marked_statements(db_session, "withdrawn_source") as floor, marked_statements(
                db_session, "rests_on_roots"
            ) as roots:
                response = client.get(url)
        assert response.status_code == 200, response.text[:500]
        assert len(response.json()["records"]) == size
        counts[size] = (len(floor), len(roots))

    assert counts[2] == counts[10], counts
    assert counts[2][0] >= 1


def test_thermo_selection_excludes_a_chain_withdrawn_record(db_session, stamped_scientific):
    from app.db.models.common import ThermoTargetKind
    from app.services.scientific_read.profile import reset_current_read_profile
    from app.services.thermo_selection import loader as thermo_loader
    from app.services.thermo_selection.models import H298Request
    from tests.services.structure_selection._support import curated

    world = chain_world(db_session)
    set_review(db_session, record_type=T.calculation, record_id=world.freq.id, status=S.rejected)
    request = H298Request(target_kind=ThermoTargetKind.equilibrium_ensemble)

    token = curated()
    try:
        found = thermo_loader.scan_population(db_session, species_entry_id=world.owner.id, request=request)
    finally:
        reset_current_read_profile(token)

    assert world.thermo.id not in set(found.population_ids)
    assert (world.thermo.id, "required_source_withdrawn") in [(i, reason) for i, _status, reason in found.excluded]
    assert found.considered == 0


def test_a_cycle_of_kinetics_and_solve_terminates(client, db_session):
    """A kinetics record that is the high-pressure limit of a solve and is bridged to a fit of the same solve: the walk ends."""
    from sqlalchemy import select

    from app.db.models.common import NetworkKineticsModelKind
    from app.db.models.network_pdep import NetworkChannelMicroReaction
    from app.services import review_sources
    from tests.services.scientific_read._factories import make_network_kinetics

    solve, channel, _tse = solve_with_path(db_session)
    path = db_session.scalars(
        select(NetworkChannelMicroReaction).where(NetworkChannelMicroReaction.channel_id == channel.id)
    ).one()
    fit = make_network_kinetics(db_session, channel=channel, solve=solve, model_kind=NetworkKineticsModelKind.plog)
    kinetics = make_kinetics(db_session, reaction_entry=path.reaction_entry, network_kinetics_id=fit.id)
    bridged = make_kinetics(db_session, reaction_entry=path.reaction_entry, network_kinetics_id=fit.id)
    db_session.add(
        NetworkSolveChannelTreatment(
            solve_id=solve.id,
            channel_microreaction_id=path.id,
            treatment="inverse_laplace_transform",
            high_pressure_kinetics_id=kinetics.id,
        )
    )
    db_session.flush()
    left = approve_calculations(db_session, T.network_solve, solve.id)
    approve(db_session, T.network_solve, solve.id)
    approve(db_session, T.kinetics, kinetics.id)
    approve(db_session, T.kinetics, bridged.id)
    calculations = [c for c, _ in linked_calculations(db_session, T.network_solve, solve.id)]
    assert not left and calculations
    set_review(db_session, record_type=T.calculation, record_id=calculations[0], status=S.rejected)

    withdrawn = review_sources.withdrawn_products(db_session, T.kinetics, [kinetics.id, bridged.id])
    solves = review_sources.withdrawn_products(db_session, T.network_solve, [solve.id])

    assert withdrawn == {kinetics.id, bridged.id} and solves == {solve.id}
    legacy = client.get("/api/v1/kinetics?profile=curated")
    assert legacy.status_code == 200, legacy.text[:500]
    assert {kinetics.id, bridged.id}.isdisjoint({i["id"] for i in legacy.json()["items"]})


def test_the_deep_chain_withdraws_every_level_under_rejection_and_the_first_under_deprecation(db_session):
    from app.services import review_sources

    world = deep_world(db_session)
    set_review(db_session, record_type=T.calculation, record_id=world.freq.id, status=S.rejected)

    assert review_sources.withdrawn_products(db_session, T.statmech, [world.statmech.id]) == {world.statmech.id}
    assert review_sources.withdrawn_products(db_session, T.thermo, [world.thermo.id]) == {world.thermo.id}
    assert review_sources.withdrawn_products(db_session, T.kinetics, [world.kinetics.id]) == {world.kinetics.id}
    assert review_sources.withdrawn_products(db_session, T.network_solve, [world.solve.id]) == {world.solve.id}

    set_review(db_session, record_type=T.calculation, record_id=world.freq.id, status=S.deprecated)

    assert review_sources.withdrawn_products(db_session, T.statmech, [world.statmech.id]) == {world.statmech.id}
    assert review_sources.withdrawn_products(db_session, T.thermo, [world.thermo.id]) == set()
    assert review_sources.withdrawn_products(db_session, T.kinetics, [world.kinetics.id]) == set()
    assert review_sources.withdrawn_products(db_session, T.network_solve, [world.solve.id]) == set()


def test_the_predicate_and_the_batch_read_agree(db_session):
    """The correlated predicate, the batch read and the roots read hold the same rule."""
    from sqlalchemy import select

    from app.db.models.statmech import Statmech
    from app.db.models.thermo import Thermo
    from app.services import review_sources

    world = deep_world(db_session)
    set_review(db_session, record_type=T.calculation, record_id=world.freq.id, status=S.rejected)
    for model, record_type, ids in (
        (Thermo, T.thermo, [world.thermo.id]),
        (Statmech, T.statmech, [world.statmech.id]),
    ):
        predicate = review_sources.withdrawn_predicate(model.id, record_type)
        by_predicate = set(db_session.scalars(select(model.id).where(model.id.in_(ids), predicate)))
        roots = review_sources.withdrawn_roots(db_session, record_type, ids)
        assert by_predicate == review_sources.withdrawn_products(db_session, record_type, ids) == set(roots)
        assert roots[ids[0]] == [(T.calculation, world.freq.id, S.rejected, record_type is T.statmech)]


@pytest.mark.parametrize("status", [S.rejected, S.deprecated], ids=lambda s: s.value)
@pytest.mark.parametrize("stood", [(), ("statmech",), ("thermo",), ("statmech", "thermo")])
def test_the_predicate_the_batch_read_and_the_roots_read_agree_under_exemptions(db_session, curator, status, stood):
    """Every read of the rule gives one answer, whichever records a curator found unaffected."""
    from sqlalchemy import select

    from app.db.models.common import RecordSourceTaskOutcome
    from app.db.models.record_source_task import RecordSourceTask
    from app.db.models.statmech import Statmech
    from app.db.models.thermo import Thermo
    from app.services import record_source_tasks, review_sources

    world = chain_world(db_session)
    _withdraw(db_session, curator, world.freq, status)
    for task in db_session.scalars(select(RecordSourceTask)):
        if task.record_type.value in stood:
            record_source_tasks.resolve_task(
                db_session, task.public_ref, actor=curator, outcome=RecordSourceTaskOutcome.stands, note=None
            )
    db_session.flush()

    expected = {
        T.statmech: set() if "statmech" in stood else {world.statmech.id},
        T.thermo: {world.thermo.id} if status is S.rejected and "statmech" not in stood and "thermo" not in stood else set(),
    }
    for model, record_type, record_id in (
        (Statmech, T.statmech, world.statmech.id),
        (Thermo, T.thermo, world.thermo.id),
    ):
        predicate = review_sources.withdrawn_predicate(model.id, record_type)
        by_predicate = set(db_session.scalars(select(model.id).where(model.id == record_id, predicate)))
        by_batch = review_sources.withdrawn_products(db_session, record_type, [record_id])
        by_roots = set(review_sources.withdrawn_roots(db_session, record_type, [record_id]))
        assert by_predicate == by_batch == by_roots == expected[record_type], (record_type, stood, status)


class _OnStatmechs:
    """A hook for the world builders: rest each kinetics record on an approved statmech citing a freq calculation.

    Every other freq calculation is rejected, so every other kinetics record is withdrawn at depth 2 (freq, statmech,
    kinetics) and the rest are sound; with ``reject_every_other`` false every one is sound.
    """

    def __init__(self, reject_every_other: bool = True) -> None:
        self.count = 0
        self.reject_every_other = reject_every_other

    def __call__(self, session, kinetics) -> None:
        from app.db.models.kinetics import KineticsInterpretationAssignment
        from tests.services.scientific_read._factories import (
            attach_conformer_selection,
            make_conformer_group,
            make_statmech,
        )

        owner = entry(session)
        statmech = make_statmech(session, species_entry=owner)
        selection = attach_conformer_selection(session, conformer_group=make_conformer_group(session, owner))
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
        (freq,) = approve_calculations(session, T.statmech, statmech.id, leave_roles=frozenset({"freq"}))
        approve(session, T.statmech, statmech.id)
        approve_identities(session, owner)
        self.count += 1
        if self.reject_every_other and self.count % 2 == 0:
            set_review(session, record_type=T.calculation, record_id=freq, status=S.rejected)


def test_a_curated_kinetics_search_costs_the_same_statements_for_2_and_10_chains_of_depth_2(
    client, db_session, login_as, _api_curator_user
):
    from tests.api.scientific.test_withdrawn_source_floor import _OneReaction

    login_as(_api_curator_user)
    world = _OneReaction(db_session)
    hook = _OnStatmechs()
    counts = {}
    for size in (2, 8):
        world.grow(size, hook)
        url = f"{BASE}/kinetics/search?reaction_ref={world.reaction.public_ref}&profile=curated&limit=100"
        for _ in range(2):
            with marked_statements(db_session, "withdrawn_source") as floor, marked_statements(
                db_session, "rests_on_roots"
            ) as roots:
                response = client.get(url)
        assert response.status_code == 200, response.text[:500]
        counts[world.count] = (len(floor), len(roots))
        assert len(response.json()["records"]) == world.count // 2

    assert counts[2] == counts[10], counts
    assert counts[2][0] >= 1


def _withdrawn_chain_elsewhere(session) -> None:
    """An approved statmech and thermo of a species of their own, resting on a rejected freq calculation."""
    from tests.api.scientific.test_withdrawn_source_floor import next_inchi_key
    from tests.services.scientific_read._factories import make_species, make_species_entry

    owner = make_species_entry(session, make_species(session, smiles="NNNNN", inchi_key=next_inchi_key("ELSE")))
    statmech = make_statmech(session, species_entry=owner)
    thermo = make_thermo_scalar(session, species_entry=owner, statmech_id=statmech.id)
    (freq,) = approve_calculations(session, T.statmech, statmech.id, leave_roles=frozenset({"freq"}))
    approve_calculations(session, T.thermo, thermo.id)
    approve(session, T.statmech, statmech.id)
    approve(session, T.thermo, thermo.id)
    set_review(session, record_type=T.calculation, record_id=freq, status=S.rejected)


def test_a_curated_chemkin_export_costs_the_same_extra_statements_for_2_and_10_chains_of_depth_2(
    client, db_session, login_as, _api_curator_user
):
    """Curated minus exploratory is the same for 2 and 10 reactions whose kinetics rest through a statmech."""
    from tests.api.scientific.test_withdrawn_source_floor import _mechanism_world

    login_as(_api_curator_user)
    extra = {}
    for size in (2, 10):
        refs = _mechanism_world(db_session, size, _OnStatmechs(reject_every_other=False))
        # A withdrawn chain outside the export: the floor walks it, the export's records are the same under both profiles.
        _withdrawn_chain_elsewhere(db_session)
        body = {"seed": {"reaction_refs": refs}, "min_review_status": "not_reviewed"}
        counts = {}
        for profile in ("curated", "exploratory"):
            warm = client.post(f"{BASE}/export/chemkin", params={"profile": profile}, json=body)
            assert warm.status_code == 200, warm.text[:2500]
            with marked_statements(db_session, "SELECT") as seen:
                response = client.post(f"{BASE}/export/chemkin", params={"profile": profile}, json=body)
            assert response.status_code == 200, response.text[:500]
            counts[profile] = len(seen)
        extra[size] = counts["curated"] - counts["exploratory"]

    assert extra[2] == extra[10], extra
