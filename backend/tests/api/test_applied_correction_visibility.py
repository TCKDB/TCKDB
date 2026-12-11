"""An applied energy correction is shown with the record it is applied to, under the request's visibility.

A correction names exactly one target. A species entry or a reaction entry is a scoping parent and is never gated; a
transition-state entry is shown only with its transition state, as a conformer observation is shown only with its group.
So a correction on a transition state the profile withholds is withheld too: its detail answers as an id that names
nothing, and no list returns it.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from tests.services.scientific_read._factories import (
    make_applied_energy_correction,
    make_chem_reaction,
    make_energy_correction_scheme,
    make_reaction_entry,
    make_species,
    make_species_entry,
    make_transition_state,
    make_transition_state_entry,
    next_inchi_key,
    set_review,
)

pytestmark = pytest.mark.usefixtures("stamped_scientific")

S = RecordReviewStatus
URL = "/api/v1/applied-energy-corrections"
WITHHELD = [S.rejected, S.deprecated]


@dataclass
class World:
    on_transition_state: object
    on_species_entry: object
    transition_state: object


def _world(db_session, *, ts_status: S) -> World:
    reactant = make_species(db_session, smiles="CC", inchi_key=next_inchi_key("ACV"))
    product = make_species(db_session, smiles="CCC", inchi_key=next_inchi_key("ACW"))
    reactant_entry = make_species_entry(db_session, reactant)
    reaction = make_chem_reaction(db_session, reactants=[reactant], products=[product])
    reaction_entry = make_reaction_entry(
        db_session,
        reaction=reaction,
        reactant_entries=[reactant_entry],
        product_entries=[make_species_entry(db_session, product)],
    )
    transition_state = make_transition_state(db_session, reaction_entry=reaction_entry, label="ts")
    ts_entry = make_transition_state_entry(db_session, transition_state=transition_state)
    scheme = make_energy_correction_scheme(db_session)
    on_ts = make_applied_energy_correction(db_session, target_transition_state_entry=ts_entry, scheme=scheme)
    on_species = make_applied_energy_correction(db_session, target_species_entry=reactant_entry, scheme=scheme)
    for row in (on_ts, on_species):
        set_review(db_session, record_type=SubmissionRecordType.applied_energy_correction, record_id=row.id, status=S.approved)
    set_review(db_session, record_type=SubmissionRecordType.transition_state_entry, record_id=ts_entry.id, status=S.approved)
    set_review(db_session, record_type=SubmissionRecordType.transition_state, record_id=transition_state.id, status=ts_status)
    return World(on_ts, on_species, transition_state)


def _ids(body) -> list[int]:
    return [item["id"] for item in body["items"]]


@pytest.mark.parametrize("ts_status", WITHHELD)
def test_a_correction_on_a_withheld_transition_state_answers_as_an_unknown_id_does(client, db_session, ts_status):
    """Kills: a correction detail that serves a row whose transition-state target the profile withholds."""
    world = _world(db_session, ts_status=ts_status)
    unknown = client.get(f"{URL}/999999999", params={"profile": "curated"})
    response = client.get(f"{URL}/{world.on_transition_state.id}", params={"profile": "curated"})
    assert response.status_code == 404, response.text
    assert response.json() == unknown.json()
    assert "X-TCKDB-Review-Status" not in response.headers


@pytest.mark.parametrize("ts_status", WITHHELD)
def test_a_correction_on_a_withheld_transition_state_is_not_listed_under_curated(client, db_session, ts_status):
    """Kills: a correction list that returns, or counts, a row whose transition-state target the profile withholds."""
    world = _world(db_session, ts_status=ts_status)
    body = client.get(URL, params={"profile": "curated"}).json()
    assert _ids(body) == [world.on_species_entry.id]
    assert body["total"] == 1
    assert body["hidden_by_default"] is None


@pytest.mark.parametrize("ts_status", WITHHELD)
def test_the_default_list_hides_and_counts_a_correction_on_a_withheld_transition_state(client, db_session, ts_status):
    world = _world(db_session, ts_status=ts_status)
    body = client.get(URL).json()
    assert _ids(body) == [world.on_species_entry.id]
    assert body["total"] == 1
    assert body["hidden_by_default"]["counts"] == {"rejected": int(ts_status is S.rejected), "deprecated": int(ts_status is S.deprecated)}
    assert body["hidden_by_default"]["include_with"][ts_status.value] == f"include_{ts_status.value}=true"
    both = {"include_rejected": "true", "include_deprecated": "true"}
    shown = client.get(URL, params=both).json()
    assert sorted(_ids(shown)) == sorted([world.on_transition_state.id, world.on_species_entry.id])
    assert shown["hidden_by_default"] is None
    # The exploratory detail read is addressable, as the record's own sibling reads are.
    assert client.get(f"{URL}/{world.on_transition_state.id}").status_code == 200


def test_a_correction_on_an_approved_transition_state_is_served_and_listed(client, db_session):
    world = _world(db_session, ts_status=S.approved)
    curated = client.get(f"{URL}/{world.on_transition_state.id}", params={"profile": "curated"})
    assert curated.status_code == 200, curated.text
    assert curated.headers["X-TCKDB-Review-Status"] == "approved"
    assert curated.json()["target_transition_state_entry_id"] is not None
    listed = client.get(URL, params={"profile": "curated"}).json()
    assert sorted(_ids(listed)) == sorted([world.on_transition_state.id, world.on_species_entry.id])


def test_a_correction_on_a_transition_state_below_the_floor_is_served_but_not_listed_under_curated(client, db_session):
    """The floor decides the list; a detail read serves what is not withheld (the evidence rule)."""
    world = _world(db_session, ts_status=S.not_reviewed)
    detail = client.get(f"{URL}/{world.on_transition_state.id}", params={"profile": "curated"})
    assert detail.status_code == 200, detail.text
    assert detail.json()["target_transition_state_entry_id"] is not None
    assert _ids(client.get(URL, params={"profile": "curated"}).json()) == [world.on_species_entry.id]


@pytest.mark.parametrize("ts_status", WITHHELD)
def test_a_correction_on_a_species_entry_is_not_gated_by_a_transition_state(client, db_session, ts_status):
    """A species entry is a scoping parent: only the correction's own review state decides."""
    world = _world(db_session, ts_status=ts_status)
    response = client.get(f"{URL}/{world.on_species_entry.id}", params={"profile": "curated"})
    assert response.status_code == 200, response.text
    assert response.headers["X-TCKDB-Review-Status"] == "approved"


@pytest.mark.parametrize("own_status", WITHHELD)
def test_a_withheld_correction_answers_as_an_unknown_id_does(client, db_session, own_status):
    world = _world(db_session, ts_status=S.approved)
    set_review(
        db_session,
        record_type=SubmissionRecordType.applied_energy_correction,
        record_id=world.on_species_entry.id,
        status=own_status,
    )
    unknown = client.get(f"{URL}/999999999", params={"profile": "curated"})
    response = client.get(f"{URL}/{world.on_species_entry.id}", params={"profile": "curated"})
    assert response.status_code == 404
    assert response.json() == unknown.json()
