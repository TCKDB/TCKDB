"""Network search and browse by surface key and by well species entry."""

from __future__ import annotations

import hashlib

import pytest

from app.db.models.common import NetworkSpeciesRole, NetworkStateKind
from tests.services.scientific_read._factories import (
    attach_network_solve_bath_gas,
    attach_network_species,
    attach_network_state_participant,
    make_network,
    make_network_solve,
    make_network_state,
    make_species,
    make_species_entry,
    next_inchi_key,
)

SEARCH = "/api/v1/scientific/networks/search"
BROWSE = "/api/v1/scientific/networks/browse"


def _entry(db_session):
    return make_species_entry(db_session, make_species(db_session, inchi_key=next_inchi_key("SK")))


def _state(db_session, network, kind, *entries):
    state = make_network_state(
        db_session,
        network=network,
        kind=kind,
        composition_hash=hashlib.sha256(f"{network.id}-{kind}-{[e.id for e in entries]}".encode()).hexdigest(),
    )
    for entry in entries:
        attach_network_state_participant(db_session, state=state, species_entry=entry)
    return state


def _network(db_session, surface_key: str | None):
    return make_network(db_session, name=f"net-{next_inchi_key('NET')}", surface_key=surface_key)


def _refs(response) -> set[str]:
    assert response.status_code == 200, response.text
    return {record["network"]["network_ref"] for record in response.json()["records"]}


@pytest.fixture
def surfaces(db_session):
    """Two networks on ``H4N2.q0``, one on ``CHO2.q-1`` and one with no states."""
    first = _network(db_session, "H4N2.q0")
    second = _network(db_session, "H4N2.q0")
    other = _network(db_session, "CHO2.q-1")
    bare = _network(db_session, None)
    return {"first": first, "second": second, "other": other, "bare": bare}


@pytest.mark.parametrize("url", [SEARCH, BROWSE])
def test_the_surface_filter_returns_every_network_on_that_surface(client, surfaces, url) -> None:
    expected = {surfaces["first"].public_ref, surfaces["second"].public_ref}
    assert _refs(client.get(url, params={"surface_key": "H4N2.q0"})) == expected
    assert _refs(client.post(SEARCH, json={"surface_key": "H4N2.q0"})) == expected
    assert _refs(client.get(url, params={"surface_key": "CHO2.q-1"})) == {surfaces["other"].public_ref}


def test_the_surface_key_is_on_the_network_record_and_echoed(client, surfaces) -> None:
    body = client.get(SEARCH, params={"surface_key": "CHO2.q-1"}).json()
    assert body["request"]["filter"]["surface_key"] == "CHO2.q-1"
    assert [record["network"]["surface_key"] for record in body["records"]] == ["CHO2.q-1"]
    detail = client.get(f"/api/v1/scientific/networks/{surfaces['bare'].public_ref}").json()
    assert detail["record"]["network"]["surface_key"] is None


def test_the_surface_key_is_on_a_solve_s_network_context(client, db_session, surfaces) -> None:
    solve = make_network_solve(db_session, network=surfaces["first"])
    body = client.get(f"/api/v1/scientific/network-solves/{solve.public_ref}").json()
    assert body["record"]["network"]["surface_key"] == "H4N2.q0"


@pytest.fixture
def wells(db_session):
    """One species entry as a well in one network, a fragment in another and a bath gas in a third."""
    entry, partner, well = _entry(db_session), _entry(db_session), _entry(db_session)

    as_well = _network(db_session, None)
    _state(db_session, as_well, NetworkStateKind.well, entry)
    attach_network_species(db_session, network=as_well, species_entry=entry, role=NetworkSpeciesRole.well)

    as_fragment = _network(db_session, None)
    _state(db_session, as_fragment, NetworkStateKind.bimolecular, entry, partner)
    _state(db_session, as_fragment, NetworkStateKind.well, well)
    attach_network_species(db_session, network=as_fragment, species_entry=entry, role=NetworkSpeciesRole.reactant)

    as_bath = _network(db_session, None)
    _state(db_session, as_bath, NetworkStateKind.well, well)
    attach_network_species(db_session, network=as_bath, species_entry=entry, role=NetworkSpeciesRole.bath_gas)
    solve = make_network_solve(db_session, network=as_bath)
    attach_network_solve_bath_gas(db_session, solve=solve, species_entry=entry, mole_fraction=1.0)

    return {"entry": entry, "as_well": as_well, "as_fragment": as_fragment, "as_bath": as_bath}


@pytest.mark.parametrize("url", [SEARCH, BROWSE])
def test_the_well_filter_excludes_bath_gas_and_bimolecular_fragment(client, wells, url) -> None:
    ref = wells["entry"].public_ref
    everywhere = {wells[name].public_ref for name in ("as_well", "as_fragment", "as_bath")}
    assert _refs(client.get(url, params={"species_entry_ref": ref})) == everywhere
    assert _refs(client.get(url, params={"well_species_entry_ref": ref})) == {wells["as_well"].public_ref}
    assert _refs(client.post(SEARCH, json={"well_species_entry_ref": ref})) == {wells["as_well"].public_ref}


def test_an_unknown_well_ref_matches_nothing_and_a_wrong_prefix_is_refused(client, wells) -> None:
    assert _refs(client.get(SEARCH, params={"well_species_entry_ref": "spe_doesnotexist0000"})) == set()
    wrong = client.get(SEARCH, params={"well_species_entry_ref": wells["as_well"].public_ref})
    assert wrong.status_code == 422, wrong.text


def test_each_new_filter_alone_satisfies_the_search_filter_rule(client, wells) -> None:
    assert client.get(SEARCH).status_code == 422
    assert client.get(SEARCH, params={"surface_key": "H4N2.q0"}).status_code == 200
    assert client.get(SEARCH, params={"well_species_entry_ref": wells["entry"].public_ref}).status_code == 200


NOT_A_KEY = ["", " ", "H4N2", "H4N2.q+0", "H4N2.q-0", "H4N2.q0 ", "H4N2 .q0", "%", "H%.q0", "h4n2.q0", ".q0"]


@pytest.mark.parametrize("value", NOT_A_KEY)
def test_a_surface_filter_that_is_not_a_key_is_a_422(client, surfaces, value) -> None:
    for response in (
        client.get(SEARCH, params={"surface_key": value}),
        client.get(BROWSE, params={"surface_key": value}),
        client.post(SEARCH, json={"surface_key": value}),
    ):
        assert response.status_code == 422, (value, response.text)
        assert "surface_key" in response.text


@pytest.mark.parametrize("url", [SEARCH, BROWSE])
def test_a_surface_filter_in_another_element_order_is_normalised_and_echoed(client, surfaces, url) -> None:
    expected = {surfaces["first"].public_ref, surfaces["second"].public_ref}
    response = client.get(url, params={"surface_key": "N2H4.q0"})
    assert _refs(response) == expected
    assert response.json()["request"]["filter"]["surface_key"] == "H4N2.q0"
    posted = client.post(SEARCH, json={"surface_key": "N2H4.q0"})
    assert _refs(posted) == expected
    assert posted.json()["request"]["filter"]["surface_key"] == "H4N2.q0"
    assert _refs(client.get(url, params={"surface_key": "O2CH.q-1"})) == {surfaces["other"].public_ref}
