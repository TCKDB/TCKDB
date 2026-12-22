"""A deposited reaction that consumes a free electron gets its cation family, and the family filter finds it."""

from __future__ import annotations

import pytest

from app.chemistry.reaction_families.derivation import METHOD_VERSION
from app.db.models.reaction_family_derivation import ReactionEntryFamilyDerivation
from app.schemas.reads.scientific_reaction_family import StoredCopyState
from app.services.reaction_family_storage import stored_copies

BASE = "/api/v1/scientific"
FAMILY = "Cation_Li_Abstraction"


def _species(smiles: str, charge: int, multiplicity: int, **extra) -> dict:
    return {"species_entry": {"smiles": smiles, "charge": charge, "multiplicity": multiplicity, **extra}}


ELECTRON = _species("[e-]", -1, 2, molecule_kind="electron")
REACTANTS = [_species("C", 0, 1), _species("[Li+]", 1, 1)]
PRODUCTS = [_species("[CH3]", 0, 2), _species("[Li][H]", 0, 1)]


def _upload(client, reactants: list[dict], products: list[dict], **extra):
    return client.post("/api/v1/uploads/reactions", json={"reactants": reactants, "products": products, **extra})


@pytest.mark.parametrize("flipped", [False, True], ids=["as_written", "written_in_reverse"])
def test_a_deposit_with_an_electron_is_derived_stored_and_found(client, db_session, flipped) -> None:
    left, right = [*REACTANTS, ELECTRON], PRODUCTS
    if flipped:
        left, right = right, left
    response = _upload(client, left, right, reaction_family=FAMILY)
    assert response.status_code == 201, response.text[:400]
    entry_id = response.json()["id"]

    entry = client.get(f"{BASE}/reaction-entries/{entry_id}/full").json()["reaction_entry"]
    derivation = entry["family_derivation"]
    assert derivation["status"] == "derived"
    assert [(m["family"], m["route"], m["direction"]) for m in derivation["matches"]] == [
        (FAMILY, "product_match", "reverse" if flipped else "as_written")
    ]
    assert derivation["declared_family_check"] == "fits" and derivation["warnings"] == []
    assert stored_copies(db_session, [entry_id])[entry_id].state is StoredCopyState.current
    header = db_session.get(ReactionEntryFamilyDerivation, entry_id)
    assert header.method_version == METHOD_VERSION == "9"


def test_the_family_filter_finds_the_entry_from_its_derived_family(client) -> None:
    response = _upload(client, [*REACTANTS, ELECTRON], PRODUCTS)
    assert response.status_code == 201, response.text[:400]
    entry = client.get(f"{BASE}/reaction-entries/{response.json()['id']}/full").json()["reaction_entry"]
    ref = entry["reaction_entry_ref"]
    for path, scope in (("reactions/browse", {}), ("reactions/search", {"reaction_entry_ref": ref})):
        found = client.get(f"{BASE}/{path}", params={"family": FAMILY, **scope})
        assert found.status_code == 200, found.text[:400]
        assert {r["reaction_entry_ref"]: r["family_match"] for r in found.json()["records"]} == {ref: "derived"}


def test_the_same_deposit_without_its_electron_is_refused(client) -> None:
    response = _upload(client, REACTANTS, PRODUCTS)
    assert response.status_code == 422, response.text[:400]
    assert "reaction_charge_not_conserved" in response.text
