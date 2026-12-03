"""A reaction states no reversibility: the field is refused on every reaction block, and no twin exists.

Whether a rate is reversible is stated on the kinetics record. One set of participants is one reaction whichever
way round it is deposited and whatever its rates state.
"""

from __future__ import annotations

import copy

import pytest
from sqlalchemy import func, select

from app.db.models.kinetics import Kinetics
from app.db.models.reaction import ChemReaction, ReactionEntry, ReactionParticipant
from tests.api.test_api_kinetics_declarations import BUNDLE, KINETICS, REACTION, _bundle, _standalone
from tests.api.test_api_uploads import _transition_state_payload

REACTION_ROUTE = "/api/v1/uploads/reactions"
NETWORK_ROUTE = "/api/v1/uploads/networks"
PDEP_ROUTE = "/api/v1/uploads/networks/pdep"
TS_ROUTE = "/api/v1/uploads/transition-states"


def _reaction_body(reaction: dict | None = None) -> dict:
    reaction = reaction or REACTION
    return {"reactants": reaction["reactants"], "products": reaction["products"]}


def _mirror_body() -> dict:
    return {"reactants": REACTION["products"], "products": REACTION["reactants"]}


def _network(**extra) -> dict:
    return {"name": "one reaction", "reactions": [{"reaction": _reaction_body()}], **extra}


def _pdep() -> dict:
    from tests.api.test_api_network_reads import _pdep_payload

    return _pdep_payload()


def _with_reversible(body: dict, *path) -> dict:
    """``body`` with ``reversible: true`` set on the object at ``path``."""
    body = copy.deepcopy(body)
    target = body
    for step in path:
        target = target[step]
    target["reversible"] = True
    return body


def _reaction_count(db_session) -> int:
    return db_session.scalar(select(func.count()).select_from(ChemReaction))


REFUSED = [
    pytest.param(KINETICS, lambda: _with_reversible(_standalone(), "reaction"), ("body", "reaction", "reversible"), id="kinetics"),
    pytest.param(REACTION_ROUTE, lambda: _with_reversible(_reaction_body()), ("body", "reversible"), id="reaction"),
    pytest.param(
        NETWORK_ROUTE,
        lambda: _with_reversible(_network(), "reactions", 0, "reaction"),
        ("body", "reactions", 0, "reaction", "reversible"),
        id="network",
    ),
    pytest.param(
        PDEP_ROUTE,
        lambda: _with_reversible(_pdep(), "micro_reactions", 0),
        ("body", "micro_reactions", 0, "reversible"),
        id="pdep",
    ),
    pytest.param(
        TS_ROUTE,
        lambda: _with_reversible(_transition_state_payload(), "reaction"),
        ("body", "reaction", "reversible"),
        id="transition-state",
    ),
    pytest.param(BUNDLE, lambda: _with_reversible(_bundle()), ("body", "reversible"), id="computed-reaction"),
]


@pytest.mark.parametrize("route,payload,location", REFUSED)
def test_reversible_on_a_reaction_block_is_refused_and_writes_nothing(client, db_session, route, payload, location):
    response = client.post(route, json=payload())
    assert response.status_code == 422, response.text[:800]
    locations = [tuple(error["loc"]) for error in response.json()["detail"]]
    assert location in locations, locations
    assert _reaction_count(db_session) == 0


def test_the_same_payloads_without_the_field_are_accepted(client, db_session):
    for route, body in (
        (KINETICS, _standalone()),
        (REACTION_ROUTE, _reaction_body()),
        (NETWORK_ROUTE, _network()),
        (BUNDLE, _bundle()),
    ):
        response = client.post(route, json=body)
        assert response.status_code == 201, (route, response.text[:800])
    # All four name H + H and H2: one reaction.
    assert _reaction_count(db_session) == 1


def test_a_reaction_deposited_both_ways_round_is_one_reaction_and_each_entry_keeps_its_orientation(client, db_session):
    first = client.post(REACTION_ROUTE, json=_reaction_body())
    second = client.post(REACTION_ROUTE, json=_mirror_body())
    assert first.status_code == 201 and second.status_code == 201, (first.text[:400], second.text[:400])
    assert first.json()["reaction_id"] == second.json()["reaction_id"]
    assert _reaction_count(db_session) == 1

    reaction_id = first.json()["reaction_id"]
    # The graph row keeps the sides of the first deposit: two H on side 1, H2 on side 2.
    sides = db_session.execute(
        select(ReactionParticipant.side, ReactionParticipant.stoichiometry)
        .where(ReactionParticipant.reaction_id == reaction_id)
        .order_by(ReactionParticipant.side)
    ).all()
    assert [tuple(row) for row in sides] == [(1, 2), (2, 1)]

    written = {}
    for entry in db_session.scalars(select(ReactionEntry).where(ReactionEntry.reaction_id == reaction_id)):
        counts = {"reactant": 0, "product": 0}
        for participant in entry.structure_participants:
            counts[participant.role.value] += 1
        written[entry.id] = (counts["reactant"], counts["product"])
    assert sorted(written.values()) == [(1, 2), (2, 1)]


def test_rates_that_state_different_reversibility_share_one_reaction_and_raise_no_warning(client, db_session):
    one_way = client.post(KINETICS, json=_standalone(reversible=False))
    both_ways = client.post(KINETICS, json=_standalone(reversible=True, a=2.0e13))
    unstated = client.post(KINETICS, json=_standalone(a=3.0e13))
    for response in (one_way, both_ways, unstated):
        assert response.status_code == 201, response.text[:800]
        assert [w["code"] for w in response.json().get("warnings", []) if "reversible" in w["code"]] == []
    assert _reaction_count(db_session) == 1
    stated = db_session.execute(select(Kinetics.a, Kinetics.reversible).order_by(Kinetics.id)).all()
    assert [tuple(row) for row in stated] == [(1.0e13, False), (2.0e13, True), (3.0e13, None)]


@pytest.mark.parametrize(
    "route,payload,location",
    [
        (KINETICS, lambda: _standalone(reversible="maybe"), ("body", "reversible")),
        (BUNDLE, lambda: _bundle(reversible="maybe"), ("body", "kinetics", 0, "reversible")),
    ],
    ids=["standalone", "bundle"],
)
def test_reversible_on_the_kinetics_record_has_to_be_a_boolean(client, db_session, route, payload, location):
    response = client.post(route, json=payload())
    assert response.status_code == 422, response.text[:800]
    assert location in [tuple(error["loc"]) for error in response.json()["detail"]]
    assert _reaction_count(db_session) == 0
    assert db_session.scalar(select(func.count()).select_from(Kinetics)) == 0


def test_a_net_direction_is_not_a_direction(client, db_session):
    response = client.post(KINETICS, json=_standalone(direction="net"))
    assert response.status_code == 422, response.text[:800]
    assert ("body", "direction") in [tuple(error["loc"]) for error in response.json()["detail"]]
    assert _reaction_count(db_session) == 0


@pytest.mark.parametrize("route", ["/api/v1/lookup/reaction", "/api/v1/lookup/reaction-kinetics", "/api/v1/reactions"])
@pytest.mark.parametrize("value", ["true", "false"])
def test_the_reversible_query_parameter_is_refused_by_name(client, route, value):
    params = {"reversible": value}
    if "lookup" in route:
        params.update({"reactants": "[H]", "products": "[H][H]"})
    response = client.get(route, params=params)
    assert response.status_code == 422, response.text[:800]
    body = response.json()
    assert body["code"] == "reaction_reversible_parameter_removed"
    assert body["context"] == {"field": "reversible"}
