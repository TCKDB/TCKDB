"""The family filter matches a declared family, or, for an entry that declares none, a family kept for it."""

from __future__ import annotations

from sqlalchemy import select

from app.db.models.common import DerivedFamilyDirection, DerivedFamilyRoute
from app.db.models.reaction import ReactionFamily
from app.db.models.reaction_family_derivation import ReactionEntryDerivedFamily, ReactionEntryFamilyDerivation
from app.services.reaction_family_storage import store_family_derivations

BASE = "/api/v1/scientific"
ABSTRACTION = ([("C", 1), ("[OH]", 2)], [("[CH3]", 2), ("O", 1)])
ETHANE_ABSTRACTION = ([("CC", 1), ("[OH]", 2)], [("[CH2]C", 2), ("O", 1)])
METHYL_PAIR = ([("[CH3]", 2), ("[CH3]", 2)], [("CC", 1)])


def _side(*specs: tuple[str, int]) -> list[dict]:
    return [{"species_entry": {"smiles": s, "charge": 0, "multiplicity": m}} for s, m in specs]


_IDS: dict[str, int] = {}


def _deposit(client, reactants, products, **family) -> str:
    """Deposit the reaction; its public ref, with the id kept for the test's own row edits."""
    response = client.post(
        "/api/v1/uploads/reactions", json={"reactants": _side(*reactants), "products": _side(*products), **family}
    )
    assert response.status_code == 201, response.text[:400]
    entry = client.get(f"{BASE}/reaction-entries/{response.json()['id']}/full").json()["reaction_entry"]
    _IDS[entry["reaction_entry_ref"]] = response.json()["id"]
    return entry["reaction_entry_ref"]


def _entry_id(client, ref: str) -> int:
    return _IDS[ref]


def _browse(client, **params) -> dict:
    response = client.get(f"{BASE}/reactions/browse", params={"limit": 200, **params})
    assert response.status_code == 200, response.text[:400]
    return response.json()


def _matches(body: dict) -> dict[str, str | None]:
    return {r["reaction_entry_ref"]: r["family_match"] for r in body["records"]}


def _world(client, db_session) -> dict[str, str]:
    refs = {
        "declared": _deposit(client, *ABSTRACTION, reaction_family="H_Abstraction"),
        "derived": _deposit(client, *ABSTRACTION),
        "several": _deposit(client, *METHYL_PAIR),
        "declared_other": _deposit(client, *ETHANE_ABSTRACTION, reaction_family="Disproportionation"),
        "missing": _deposit(client, *ETHANE_ABSTRACTION),
        "stale": _deposit(client, *ETHANE_ABSTRACTION),
    }
    family = db_session.scalar(select(ReactionFamily.id).where(ReactionFamily.name == "H_Abstraction"))
    db_session.add(
        ReactionEntryDerivedFamily(
            reaction_entry_id=_entry_id(client, refs["several"]),
            reaction_family_id=family,
            route=DerivedFamilyRoute.product_match,
            direction=DerivedFamilyDirection.as_written,
        )
    )
    db_session.delete(db_session.get(ReactionEntryFamilyDerivation, _entry_id(client, refs["missing"])))
    db_session.get(ReactionEntryFamilyDerivation, _entry_id(client, refs["stale"])).method_version = "another-version"
    db_session.flush()
    db_session.expire_all()
    return refs


def test_the_filter_matches_declared_derived_and_several_but_not_another_declared_family(client, db_session) -> None:
    refs = _world(client, db_session)

    body = _browse(client, family="H_Abstraction")

    assert _matches(body) == {
        refs["declared"]: "declared",
        refs["derived"]: "derived",
        refs["several"]: "derived",
    }
    assert refs["declared_other"] not in _matches(body)


def test_the_response_counts_what_matched_and_what_it_could_not_consider(client, db_session) -> None:
    _world(client, db_session)

    report = _browse(client, family="H_Abstraction")["family_filter"]

    assert report == {
        "family": "H_Abstraction",
        "display_name": "Hydrogen abstraction",
        "origin": "rmg",
        "matched_declared": 1,
        "matched_derived": 2,
        "not_considered_missing": 1,
        "not_considered_stale": 1,
    }


def test_a_result_of_only_unconsidered_entries_still_reports_them(client, db_session) -> None:
    refs = _world(client, db_session)
    db_session.query(ReactionEntryFamilyDerivation).delete()
    db_session.flush()
    db_session.expire_all()

    body = _browse(client, family="Disproportionation")

    assert set(_matches(body)) == {refs["declared_other"]}
    assert body["family_filter"]["not_considered_missing"] == 4
    assert body["family_filter"]["matched_declared"] == 1


def test_an_unfiltered_listing_has_no_filter_report_and_no_match_marks(client, db_session) -> None:
    _world(client, db_session)
    body = _browse(client)
    assert body["family_filter"] is None
    assert all(r["family_match"] is None for r in body["records"])


def test_the_search_filters_the_same_way(client, db_session) -> None:
    refs = _world(client, db_session)

    response = client.get(f"{BASE}/reactions/search", params={"reactants": ["C"], "family": "H_Abstraction"})

    assert response.status_code == 200, response.text[:400]
    body = response.json()
    assert _matches(body) == {refs["declared"]: "declared", refs["derived"]: "derived"}
    assert body["family_filter"]["matched_declared"] == 1 and body["family_filter"]["matched_derived"] == 1


def test_an_entry_that_declares_a_family_outside_the_vocabulary_is_not_matched_through_a_derived_one(
    client, db_session
) -> None:
    ref = _deposit(client, *ABSTRACTION, reaction_family="My Own family", reaction_family_source_note="notes")
    body = _browse(client, family="H_Abstraction")
    assert ref not in _matches(body)
    assert body["family_filter"]["not_considered_missing"] == 0


def test_the_stored_rows_are_what_the_filter_searches(client, db_session) -> None:
    ref = _deposit(client, *ABSTRACTION)
    entry_id = _entry_id(client, ref)
    db_session.query(ReactionEntryDerivedFamily).filter_by(reaction_entry_id=entry_id).delete()
    db_session.flush()

    assert ref not in _matches(_browse(client, family="H_Abstraction"))

    store_family_derivations(db_session, [entry_id])
    assert _matches(_browse(client, family="H_Abstraction"))[ref] == "derived"
