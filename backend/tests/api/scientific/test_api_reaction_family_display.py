"""Every reaction row says which family it shows: the declared one, the derived ones, or why there is none."""

from __future__ import annotations

from sqlalchemy import select

from app.chemistry.reaction_families.derivation import IMPLEMENTED_FAMILIES
from app.chemistry.reaction_family_display import reaction_family_display_name
from app.db.models.common import DerivedFamilyDirection, DerivedFamilyRoute, ReactionFamilyDerivationState
from app.db.models.reaction import ReactionFamily
from app.db.models.reaction_family_derivation import ReactionEntryDerivedFamily, ReactionEntryFamilyDerivation

BASE = "/api/v1/scientific"
ABSTRACTION = ([("C", 1), ("[OH]", 2)], [("[CH3]", 2), ("O", 1)])
TRIPLET_CARBENE = ([("[CH2]", 3), ("C", 1)], [("CC", 1)])
UNREADABLE = ([("O=O", 3), ("[CH3]", 2)], [("CO[O]", 2)])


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


def _search(client, entry_ref: str) -> dict:
    response = client.get(f"{BASE}/reactions/search", params={"reaction_entry_ref": entry_ref})
    assert response.status_code == 200, response.text[:400]
    (record,) = response.json()["records"]
    return record


def _browse(client, entry_ref: str) -> dict:
    response = client.get(f"{BASE}/reactions/browse", params={"limit": 200})
    assert response.status_code == 200, response.text[:400]
    return next(r for r in response.json()["records"] if r["reaction_entry_ref"] == entry_ref)


def _names(display: dict) -> list[tuple[str, str]]:
    return [(f["family"], f["display_name"]) for f in display["families"]]


def _every_read(client, entry_id: int) -> list[dict]:
    """The ``family_display`` of the entry on each of the three reads."""
    entry = _full(client, entry_id)
    ref = entry["reaction_entry_ref"]
    return [entry["family_display"], _search(client, ref)["family_display"], _browse(client, ref)["family_display"]]


def test_a_declared_family_is_shown_with_its_display_name_and_nothing_else(client) -> None:
    entry_id = _deposit(client, *ABSTRACTION, reaction_family="H_Abstraction")
    entry = _full(client, entry_id)
    record = _search(client, entry["reaction_entry_ref"])
    for row in (entry, record):
        assert row["family"] == "H_Abstraction"
        assert row["family_display_name"] == reaction_family_display_name("H_Abstraction") == "Hydrogen abstraction"
        assert row["family_display"]["source"] == "declared"
        assert _names(row["family_display"]) == [("H_Abstraction", "Hydrogen abstraction")]
        assert row["family_display"]["reason"] is None


def test_a_family_the_depositor_typed_is_declared_and_no_derived_family_is_shown_in_its_place(client) -> None:
    entry_id = _deposit(client, *ABSTRACTION, reaction_family="My Own family", reaction_family_source_note="notes")
    for display in _every_read(client, entry_id):
        assert display["source"] == "declared" and display["families"] == []
    assert _full(client, entry_id)["depositor_supplied"] is not None


def test_one_derived_family_is_shown_when_none_is_declared(client) -> None:
    entry_id = _deposit(client, *ABSTRACTION)
    for display in _every_read(client, entry_id):
        assert display["source"] == "derived"
        assert _names(display) == [("H_Abstraction", "Hydrogen abstraction")]
        assert display["stored_copy"] == "current"
    record = _search(client, _full(client, entry_id)["reaction_entry_ref"])
    assert record["family"] is None and record["family_display_name"] is None


def test_several_derived_families_are_all_listed_ordered_by_display_name(client, db_session) -> None:
    entry_id = _deposit(client, *ABSTRACTION)
    disproportionation = db_session.scalar(select(ReactionFamily.id).where(ReactionFamily.name == "Disproportionation"))
    db_session.add(
        ReactionEntryDerivedFamily(
            reaction_entry_id=entry_id,
            reaction_family_id=disproportionation,
            route=DerivedFamilyRoute.product_match,
            direction=DerivedFamilyDirection.as_written,
        )
    )
    db_session.flush()
    for display in _every_read(client, entry_id):
        assert display["source"] == "derived"
        assert _names(display) == [
            ("H_Abstraction", "Hydrogen abstraction"),
            ("Disproportionation", "Radical disproportionation"),
        ]


def test_a_family_found_by_two_routes_is_listed_once(client, db_session) -> None:
    entry_id = _deposit(client, *ABSTRACTION)
    family_id = db_session.scalar(select(ReactionFamily.id).where(ReactionFamily.name == "H_Abstraction"))
    db_session.add(
        ReactionEntryDerivedFamily(
            reaction_entry_id=entry_id,
            reaction_family_id=family_id,
            route=DerivedFamilyRoute.product_match,
            direction=DerivedFamilyDirection.reverse,
        )
    )
    db_session.flush()
    assert _names(_every_read(client, entry_id)[0]) == [("H_Abstraction", "Hydrogen abstraction")]


def test_no_fitting_family_says_how_many_were_checked(client) -> None:
    entry_id = _deposit(client, *TRIPLET_CARBENE)
    derivation = _full(client, entry_id)["family_derivation"]
    for display in _every_read(client, entry_id):
        assert display["source"] == "none" and display["families"] == []
        assert display["reason"] == "no_family_fits"
        assert display["checked_family_count"] == len(derivation["checked_families"]) == len(IMPLEMENTED_FAMILIES)
        assert display["inconclusive_families"] == []


def test_a_family_whose_search_was_cut_short_is_named_beside_the_absence(client, db_session) -> None:
    entry_id = _deposit(client, *TRIPLET_CARBENE)
    db_session.get(ReactionEntryFamilyDerivation, entry_id).inconclusive_families = ["H_Abstraction"]
    db_session.flush()
    display = _full(client, entry_id)["family_display"]
    assert display["reason"] == "no_family_fits"
    assert [(f["family"], f["display_name"]) for f in display["inconclusive_families"]] == [
        ("H_Abstraction", "Hydrogen abstraction")
    ]


def test_structures_that_cannot_be_read_are_the_reason_when_nothing_is_declared(client) -> None:
    entry_id = _deposit(client, *UNREADABLE)
    for display in _every_read(client, entry_id):
        assert display["source"] == "none" and display["reason"] == "structures_unreadable"


def test_structures_that_are_missing_are_the_reason_when_nothing_is_declared(client, db_session) -> None:
    entry_id = _deposit(client, *ABSTRACTION)
    header = db_session.get(ReactionEntryFamilyDerivation, entry_id)
    header.status, header.reason = ReactionFamilyDerivationState.structures_missing, "participant_has_no_structure"
    db_session.flush()
    display = _full(client, entry_id)["family_display"]
    assert display["source"] == "none" and display["reason"] == "structures_missing"


def test_a_missing_stored_copy_is_reported_and_the_family_is_still_shown(client, db_session) -> None:
    entry_id = _deposit(client, *ABSTRACTION)
    db_session.delete(db_session.get(ReactionEntryFamilyDerivation, entry_id))
    db_session.flush()
    db_session.expire_all()
    for display in _every_read(client, entry_id):
        assert display["stored_copy"] == "missing"
        assert display["source"] == "derived" and _names(display) == [("H_Abstraction", "Hydrogen abstraction")]


def test_a_stale_stored_copy_is_reported_and_is_not_served(client, db_session) -> None:
    entry_id = _deposit(client, *ABSTRACTION)
    header = db_session.get(ReactionEntryFamilyDerivation, entry_id)
    header.method_version = "another-version"
    # The stale copy names a family the structures do not fit; the response must not show it.
    family_id = db_session.scalar(select(ReactionFamily.id).where(ReactionFamily.name == "R_Recombination"))
    db_session.add(
        ReactionEntryDerivedFamily(
            reaction_entry_id=entry_id,
            reaction_family_id=family_id,
            route=DerivedFamilyRoute.product_match,
            direction=DerivedFamilyDirection.as_written,
        )
    )
    db_session.flush()
    for display in _every_read(client, entry_id):
        assert display["stored_copy"] == "stale"
        assert _names(display) == [("H_Abstraction", "Hydrogen abstraction")]


def test_the_derivation_names_the_families_with_the_names_the_display_uses(client) -> None:
    derivation = _full(client, _deposit(client, *ABSTRACTION))["family_derivation"]
    assert [(m["family"], m["display_name"]) for m in derivation["matches"]] == [("H_Abstraction", "Hydrogen abstraction")]
