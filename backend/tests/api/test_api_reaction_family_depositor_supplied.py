"""A family TCKDB does not seed is depositor text: every read keeps it out of ``family`` and under ``depositor_supplied``."""

from __future__ import annotations

from tests.services.scientific_read._factories import (
    make_kinetics,
    make_transition_state,
    make_transition_state_entry,
)

_SIDES = {
    "reactants": [
        {"species_entry": {"smiles": "CC", "charge": 0, "multiplicity": 1}},
        {"species_entry": {"smiles": "[OH]", "charge": 0, "multiplicity": 2}},
    ],
    "products": [
        {"species_entry": {"smiles": "C[CH2]", "charge": 0, "multiplicity": 2}},
        {"species_entry": {"smiles": "O", "charge": 0, "multiplicity": 1}},
    ],
}
_RAW = {"reaction_family": "My Own family", "reaction_family_source_note": "named in our group notes"}
_LOOKUP = {
    "reactants": ["CC", "[OH]"],
    "products": ["C[CH2]", "O"],
    "reactant_multiplicities": [1, 2],
    "product_multiplicities": [2, 1],
}


def _deposit(client, **family) -> int:
    response = client.post("/api/v1/uploads/reactions", json={**_SIDES, **family})
    assert response.status_code == 201, response.text[:400]
    return response.json()["id"]


def _entry(db_session, entry_id):
    from app.db.models.reaction import ReactionEntry

    return db_session.get(ReactionEntry, entry_id)


def test_lookup_reaction_keeps_depositor_family_text_out_of_the_family_fields(client):
    raw_id = _deposit(client, **_RAW)
    seeded_id = _deposit(client, reaction_family="H_Abstraction")
    none_id = _deposit(client)

    response = client.get("/api/v1/lookup/reaction", params=_LOOKUP)
    assert response.status_code == 200, response.text[:400]
    summaries = {
        item["id"]: item["summary"] for item in response.json()["results"] if item["resource_type"] == "reaction_entry"
    }
    assert set(summaries) == {raw_id, seeded_id, none_id}

    def family_fields(entry_id):
        summary = summaries[entry_id]
        return summary["reaction_family"], summary["reaction_family_display"], summary["depositor_supplied"]

    assert family_fields(raw_id) == (None, None, _RAW)
    assert family_fields(seeded_id) == ("H_Abstraction", "Hydrogen Abstraction", None)
    assert family_fields(none_id) == (None, None, None)


def test_search_and_browse_state_the_raw_family_under_depositor_supplied(client, db_session):
    raw = _entry(db_session, _deposit(client, **_RAW))
    seeded = _entry(db_session, _deposit(client, reaction_family="H_Abstraction"))

    search = client.post(
        "/api/v1/scientific/reactions/search", json={"reaction_ref": raw.reaction.public_ref, "include_rejected": True}
    )
    browse = client.get("/api/v1/scientific/reactions/browse", params={"reactant_smiles": ["CC", "[OH]"]})
    for response in (search, browse):
        assert response.status_code == 200, response.text[:400]
        records = {r["reaction_entry_ref"]: r for r in response.json()["records"]}
        assert (records[raw.public_ref]["family"], records[raw.public_ref]["depositor_supplied"]) == (None, _RAW)
        assert (records[seeded.public_ref]["family"], records[seeded.public_ref]["depositor_supplied"]) == (
            "H_Abstraction",
            None,
        )


def test_entry_full_states_the_raw_family_under_depositor_supplied(client, db_session):
    raw = _entry(db_session, _deposit(client, **_RAW))
    seeded = _entry(db_session, _deposit(client, reaction_family="H_Abstraction"))

    def summary(entry):
        response = client.get(f"/api/v1/scientific/reaction-entries/{entry.public_ref}/full")
        assert response.status_code == 200, response.text[:400]
        return response.json()["reaction_entry"]

    assert (summary(raw)["family"], summary(raw)["depositor_supplied"]) == (None, _RAW)
    assert (summary(seeded)["family"], summary(seeded)["depositor_supplied"]) == ("H_Abstraction", None)


def test_transition_state_reads_state_the_raw_family_under_depositor_supplied(client, db_session):
    raw = _entry(db_session, _deposit(client, **_RAW))
    ts_entry = make_transition_state_entry(
        db_session, transition_state=make_transition_state(db_session, reaction_entry=raw)
    )
    db_session.flush()

    detail = client.get(f"/api/v1/scientific/transition-state-entries/{ts_entry.public_ref}")
    assert detail.status_code == 200, detail.text[:400]
    listed = client.get("/api/v1/scientific/transition-states/browse", params={"include_rejected": True})
    assert listed.status_code == 200, listed.text[:400]
    (row,) = [r for r in listed.json()["records"] if r["transition_state_entry"]["transition_state_entry_ref"] == ts_entry.public_ref]
    for reaction in (detail.json()["record"]["reaction"], row["reaction"]):
        assert (reaction["family"], reaction["depositor_supplied"]) == (None, _RAW)


def test_kinetics_search_states_the_raw_family_under_depositor_supplied(client, db_session):
    raw = _entry(db_session, _deposit(client, **_RAW))
    make_kinetics(db_session, reaction_entry=raw)
    db_session.flush()

    response = client.post(
        "/api/v1/scientific/kinetics/search",
        json={"reactants": ["CC", "[OH]"], "products": ["C[CH2]", "O"], "include_rejected": True},
    )
    assert response.status_code == 200, response.text[:400]
    (record,) = response.json()["records"]
    assert (record["reaction"]["family"], record["reaction"]["depositor_supplied"]) == (None, _RAW)
