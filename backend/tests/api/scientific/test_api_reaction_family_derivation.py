"""The reaction entry reads carry the families the server derives, beside the declared one."""

from __future__ import annotations

import json
from pathlib import Path

BASE = "/api/v1/scientific"
ARC_RUNS = Path(__file__).resolve().parents[2] / "fixtures" / "arc_runs"
MAPPED = ARC_RUNS / "reaction_1/tckdb_payloads/computed_reaction/CHO-CH4-CH2O-CH3.payload.json"


def _side(*specs: tuple[str, int]) -> list[dict]:
    return [{"species_entry": {"smiles": s, "charge": 0, "multiplicity": m}} for s, m in specs]


def _deposit(client, reactants, products, **family) -> int:
    response = client.post(
        "/api/v1/uploads/reactions", json={"reactants": _side(*reactants), "products": _side(*products), **family}
    )
    assert response.status_code == 201, response.text[:400]
    return response.json()["id"]


def _full(client, entry_id: int) -> dict:
    response = client.get(f"{BASE}/reaction-entries/{entry_id}/full")
    assert response.status_code == 200, response.text[:400]
    return response.json()["reaction_entry"]


def _search_record(client, entry_ref: str) -> dict:
    response = client.get(f"{BASE}/reactions/search", params={"reaction_entry_ref": entry_ref})
    assert response.status_code == 200, response.text[:400]
    (record,) = response.json()["records"]
    return record


def _families(derivation: dict) -> set[tuple[str, str, str]]:
    return {(m["family"], m["route"], m["direction"]) for m in derivation["matches"]}


METHYL_PAIR = ([("[CH3]", 2), ("[CH3]", 2)], [("CC", 1)])
ABSTRACTION = ([("C", 1), ("[OH]", 2)], [("[CH3]", 2), ("O", 1)])


def test_a_mapped_reaction_is_found_by_both_routes_on_the_entry_read(client) -> None:
    payload = json.loads(MAPPED.read_text(encoding="utf-8"))
    response = client.post("/api/v1/uploads/computed-reaction", json=payload)
    assert response.status_code == 201, response.text[:400]
    entry = _full(client, response.json()["reaction_entry_id"])
    derivation = entry["family_derivation"]
    assert derivation["status"] == "derived"
    routes = {(m["route"]) for m in derivation["matches"] if m["family"] == "H_Abstraction"}
    assert routes == {"atom_map", "product_match"}
    mapped = next(m for m in derivation["matches"] if m["route"] == "atom_map" and m["family"] == "H_Abstraction")
    assert mapped["transition_state_entry_ref"] == entry["atom_maps"][0]["transition_state_entry_ref"]
    assert mapped["evidence"] and ">>" in mapped["evidence"]
    assert [m["status"] for m in derivation["atom_maps"]] == ["used"]
    assert derivation["declared_family_check"] == "fits" and derivation["warnings"] == []
    assert derivation["family_data"] == {
        "source": "RMG-database",
        "release": "4.0.0",
        "commit": "fc7bb138f9380f1274cc9645ef6586c83dda450e",
    }


def test_a_family_that_does_not_fit_is_flagged_in_tckdb_words(client) -> None:
    entry_id = _deposit(client, *METHYL_PAIR, reaction_family="H_Abstraction")
    entry = _full(client, entry_id)
    derivation = entry["family_derivation"]
    assert _families(derivation) == {("R_Recombination", "product_match", "as_written")}
    assert derivation["declared_family_check"] == "not_derived"
    (warning,) = derivation["warnings"]
    assert warning["code"] == "reaction_family_declared_not_derived"
    assert warning["context"] == {"declared_family": "H_Abstraction"}
    assert "resonance form" in warning["message"]
    record = _search_record(client, entry["reaction_entry_ref"])
    assert record["family_derivation"]["warnings"] == derivation["warnings"]


def test_the_search_record_is_compact_and_the_entry_read_carries_the_evidence(client) -> None:
    entry_id = _deposit(client, *ABSTRACTION, reaction_family="H_Abstraction")
    entry = _full(client, entry_id)
    assert entry["family_derivation"]["matches"][0]["evidence"]
    record = _search_record(client, entry["reaction_entry_ref"])
    assert [m["evidence"] for m in record["family_derivation"]["matches"]] == [None]
    assert record["family_derivation"]["declared_family_check"] == "fits"


def test_an_entry_without_a_declared_family_still_shows_what_it_fits(client) -> None:
    derivation = _full(client, _deposit(client, *ABSTRACTION))["family_derivation"]
    assert derivation["declared_family_check"] == "no_declared_family"
    assert _families(derivation) == {("H_Abstraction", "product_match", "as_written")}


def test_a_family_the_depositor_typed_is_not_compared(client) -> None:
    entry_id = _deposit(client, *ABSTRACTION, reaction_family="My Own family", reaction_family_source_note="notes")
    derivation = _full(client, entry_id)["family_derivation"]
    assert derivation["declared_family_check"] == "declared_outside_vocabulary"
    assert derivation["warnings"] == []
    assert "My Own family" not in json.dumps(derivation)


def test_a_declared_family_the_derivation_does_not_apply_reads_not_checked(client) -> None:
    entry_id = _deposit(client, *ABSTRACTION, reaction_family="Surface_Abstraction")
    derivation = _full(client, entry_id)["family_derivation"]
    assert derivation["declared_family_check"] == "not_checked"
    assert derivation["warnings"] == []
    assert "Surface_Abstraction" not in derivation["checked_families"]


def test_a_declared_cation_family_on_a_reaction_without_an_electron_reads_not_derived(client) -> None:
    entry_id = _deposit(client, *ABSTRACTION, reaction_family="Cation_R_Recombination")
    derivation = _full(client, entry_id)["family_derivation"]
    assert derivation["declared_family_check"] == "not_derived"
    assert "Cation_R_Recombination" in derivation["checked_families"]
    assert [w["code"] for w in derivation["warnings"]] == ["reaction_family_declared_not_derived"]


def test_a_declared_family_the_reaction_does_not_fit_reads_not_derived(client) -> None:
    entry_id = _deposit(client, *ABSTRACTION, reaction_family="Retroene")
    derivation = _full(client, entry_id)["family_derivation"]
    assert derivation["declared_family_check"] == "not_derived"
    assert "Retroene" in derivation["checked_families"]


def test_unreadable_structures_are_stated(client) -> None:
    derivation = _full(client, _deposit(client, [("O=O", 3), ("[CH3]", 2)], [("CO[O]", 2)]))["family_derivation"]
    assert (derivation["status"], derivation["reason"], derivation["matches"]) == (
        "structures_unreadable",
        "multiplicity_disagrees_with_drawn_radicals",
        [],
    )
