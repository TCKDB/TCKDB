"""Every read that names a family says whether RMG or TCKDB defines it."""

from __future__ import annotations

from collections import OrderedDict

import pytest

from app.chemistry.reaction_families import derivation, rmg_groups
from app.chemistry.reaction_families.derivation import IMPLEMENTED_FAMILIES
from app.db.models.reaction_family_derivation import ReactionEntryFamilyDerivation
from app.schemas.reads.scientific_reaction_family import StoredCopyState
from app.services import reaction_family_derivation
from app.services.reaction_family_storage import store_family_derivations, stored_copies

BASE = "/api/v1/scientific"
H2_12 = "TCKDB_1,2_H2_elimination"
ETHENE = ([("CC", 1)], [("C=C", 1), ("[H][H]", 1)])
CARBENE = ([("C", 1)], [("[CH2]", 1), ("[H][H]", 1)])
ABSTRACTION = ([("C", 1), ("[OH]", 2)], [("[CH3]", 2), ("O", 1)])
DIHYDRONAPHTHALENE = ([("C1=Cc2ccccc2CC1", 1)], [("c1ccc2ccccc2c1", 1), ("[H][H]", 1)])


def _side(*specs: tuple[str, int]) -> list[dict]:
    return [{"species_entry": {"smiles": s, "charge": 0, "multiplicity": m}} for s, m in specs]


def _deposit(client, reactants, products, **family) -> tuple[int, dict]:
    response = client.post(
        "/api/v1/uploads/reactions", json={"reactants": _side(*reactants), "products": _side(*products), **family}
    )
    assert response.status_code == 201, response.text[:400]
    body = response.json()
    entry = client.get(f"{BASE}/reaction-entries/{body['id']}/full", params={"include": "all"}).json()
    return body["id"], entry["reaction_entry"]


def _get(client, path: str, **params) -> dict:
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text[:400]
    return response.json()


def test_a_derived_tckdb_family_names_tckdb_as_its_origin_on_every_read(client) -> None:
    _, entry = _deposit(client, *ETHENE)
    ref = entry["reaction_entry_ref"]
    search = _get(client, f"{BASE}/reactions/search", reaction_entry_ref=ref)
    (record,) = search["records"]
    browse = next(
        r for r in _get(client, f"{BASE}/reactions/browse", limit=200)["records"] if r["reaction_entry_ref"] == ref
    )
    for display in (entry["family_display"], record["family_display"], browse["family_display"]):
        assert display["source"] == "derived"
        assert [(f["family"], f["origin"], f["display_name"]) for f in display["families"]] == [
            (H2_12, "tckdb", "1,2-Elimination of H2")
        ]
    block = entry["family_derivation"]
    assert [(m["family"], m["origin"]) for m in block["matches"]] == [(H2_12, "tckdb")]
    assert block["family_data"]["source"] == "RMG-database"
    assert block["tckdb_family_data"] == {
        "source": "TCKDB",
        "version": rmg_groups.tckdb_manifest()["version"],
        "digest": rmg_groups.tckdb_family_digest(),
    }
    assert block["checked_families"] == list(IMPLEMENTED_FAMILIES)


def test_an_rmg_family_names_rmg_as_its_origin(client) -> None:
    _, entry = _deposit(client, *ABSTRACTION)
    assert [f["origin"] for f in entry["family_display"]["families"]] == ["rmg"]
    assert [m["origin"] for m in entry["family_derivation"]["matches"]] == ["rmg"]


def test_an_rmg_check_that_could_not_be_completed_is_named_beside_the_tckdb_family(
    client, db_session, monkeypatch
) -> None:
    real = derivation._try_family

    def cut_short(prepared, *args, **kwargs):
        return derivation.ENUMERATION_LIMIT if prepared.name == "Retroene" else real(prepared, *args, **kwargs)

    monkeypatch.setattr(derivation, "_try_family", cut_short)
    monkeypatch.setattr(reaction_family_derivation, "_cache", OrderedDict())
    entry_id, entry = _deposit(client, *DIHYDRONAPHTHALENE)
    display = entry["family_display"]
    assert [f["family"] for f in display["families"]] == [H2_12]
    assert display["stored_copy"] == "current"
    assert ("Retroene", "rmg") in {(f["family"], f["origin"]) for f in display["inconclusive_families"]}
    assert all(f["origin"] == "rmg" for f in display["inconclusive_families"])

    db_session.delete(db_session.get(ReactionEntryFamilyDerivation, entry_id))
    db_session.flush()
    live = _get(client, f"{BASE}/reaction-entries/{entry_id}/full")["reaction_entry"]["family_display"]
    assert live["stored_copy"] == "missing"
    assert live["inconclusive_families"] == display["inconclusive_families"]


def test_the_filter_finds_declared_and_derived_entries_of_a_tckdb_family(client) -> None:
    _, derived = _deposit(client, *ETHENE)
    _, declared = _deposit(client, *ETHENE, reaction_family=H2_12)
    for path, scope in ((f"{BASE}/reactions/search", {"reactants": ["CC"]}), (f"{BASE}/reactions/browse", {})):
        body = _get(client, path, family=H2_12, limit=200, **scope)
        found = {r["reaction_entry_ref"]: r["family_match"] for r in body["records"]}
        assert found == {derived["reaction_entry_ref"]: "derived", declared["reaction_entry_ref"]: "declared"}
        assert body["family_filter"]["origin"] == "tckdb"
        assert body["family_filter"]["display_name"] == "1,2-Elimination of H2"


def test_the_vocabulary_says_who_defines_each_family_and_counts_derived_entries(client) -> None:
    _deposit(client, *ETHENE)
    _deposit(client, *ETHENE, reaction_family=H2_12)
    rows = {r["value"]: r for r in _get(client, f"{BASE}/meta/reaction-families")["results"]}
    assert len(rows) == 137
    assert sorted(v for v, r in rows.items() if r["origin"] == "tckdb") == [
        "TCKDB_1,1_H2_elimination",
        H2_12,
        "TCKDB_1,2_H_shift",
    ]
    assert {r["origin"] for r in rows.values()} == {"rmg", "tckdb"}
    assert (rows[H2_12]["declared_count"], rows[H2_12]["derived_count"]) == (1, 1)


def test_lookup_names_the_origin_beside_the_declared_family(client) -> None:
    _deposit(client, *ETHENE, reaction_family=H2_12)
    body = _get(client, "/api/v1/lookup/reaction", reactants=["CC"], products=["C=C", "[H][H]"])
    (result,) = [r for r in body["results"] if r["resource_type"] == "reaction_entry"]
    assert result["summary"]["reaction_family"] == H2_12
    assert result["summary"]["reaction_family_origin"] == "tckdb"
    assert result["summary"]["reaction_family_display"] == "1,2-Elimination of H2"


@pytest.mark.parametrize("spelling", [H2_12, "tckdb 1,2 h2 elimination"])
def test_a_depositor_may_declare_a_tckdb_family(client, spelling) -> None:
    _, entry = _deposit(client, *ETHENE, reaction_family=spelling)
    assert entry["family"] == H2_12
    assert entry["family_display"]["source"] == "declared"
    assert [f["origin"] for f in entry["family_display"]["families"]] == ["tckdb"]
    assert entry["family_derivation"]["declared_family_check"] == "fits"


def test_a_declared_tckdb_family_fits_where_an_rmg_family_is_derived_too(client) -> None:
    _, entry = _deposit(client, *CARBENE, reaction_family="TCKDB_1,1_H2_elimination")
    block = entry["family_derivation"]
    assert [m["family"] for m in block["matches"]] == ["1,2_Insertion_carbene"]
    assert block["declared_family_check"] == "fits"
    assert block["warnings"] == []
    assert entry["family_display"]["source"] == "declared"


def test_a_change_to_the_tckdb_definitions_makes_a_kept_copy_stale(client, db_session, monkeypatch) -> None:
    entry_id, _ = _deposit(client, *ETHENE)
    header = db_session.get(ReactionEntryFamilyDerivation, entry_id)
    assert header.tckdb_family_data_digest == rmg_groups.tckdb_family_digest()
    assert stored_copies(db_session, [entry_id])[entry_id].state is StoredCopyState.current

    header.tckdb_family_data_digest = None
    db_session.flush()
    assert stored_copies(db_session, [entry_id])[entry_id].state is StoredCopyState.stale

    header.tckdb_family_data_digest = "0" * 64
    db_session.flush()
    assert stored_copies(db_session, [entry_id])[entry_id].state is StoredCopyState.stale

    assert store_family_derivations(db_session, [entry_id]) == 1
    db_session.expire_all()
    assert stored_copies(db_session, [entry_id])[entry_id].state is StoredCopyState.current
