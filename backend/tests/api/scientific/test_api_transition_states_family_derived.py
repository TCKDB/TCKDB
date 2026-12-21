"""Transition-state reads show the family of their reaction, and the family filter reaches the derived ones."""

from __future__ import annotations

from sqlalchemy import select

from app.db.models.common import DerivedFamilyDirection, DerivedFamilyRoute
from app.db.models.reaction import ReactionFamily
from app.db.models.reaction_family_derivation import ReactionEntryDerivedFamily, ReactionEntryFamilyDerivation
from app.services.reaction_family_storage import store_family_derivations
from tests.services.scientific_read._factories import (
    make_chem_reaction,
    make_reaction_entry,
    make_species,
    make_species_entry,
    make_transition_state,
    make_transition_state_entry,
)

BASE = "/api/v1/scientific"


def _abstraction(db_session, *, declared: str | None = None, reactant: str = "C", product: str = "[CH3]"):
    """Reactant + OH -> product + water, with a transition state and its kept derivation."""
    return _reaction(db_session, [reactant, "[OH]"], [product, "O"], declared=declared)


def _reaction(db_session, left: list[str], right: list[str], *, declared: str | None = None):
    """A reaction entry with a transition state, and its kept derivation."""
    reactants = [make_species(db_session, smiles=smiles) for smiles in left]
    products = [make_species(db_session, smiles=smiles) for smiles in right]
    chem = make_chem_reaction(db_session, reactants=reactants, products=products)
    entry = make_reaction_entry(
        db_session,
        reaction=chem,
        reactant_entries=[make_species_entry(db_session, s) for s in reactants],
        product_entries=[make_species_entry(db_session, s) for s in products],
    )
    if declared is not None:
        entry.reaction_family_id = db_session.scalar(select(ReactionFamily.id).where(ReactionFamily.name == declared))
        db_session.flush()
    store_family_derivations(db_session, [entry.id])
    ts_entry = make_transition_state_entry(
        db_session, transition_state=make_transition_state(db_session, reaction_entry=entry, label="TS0")
    )
    return entry, ts_entry


def _browse(client, **params) -> dict:
    response = client.get(f"{BASE}/transition-states/browse", params={"limit": 200, **params})
    assert response.status_code == 200, response.text[:400]
    return response.json()


def _by_ref(body: dict) -> dict[str, dict]:
    return {r["transition_state_entry"]["transition_state_entry_ref"]: r for r in body["records"]}


def test_a_transition_state_shows_the_derived_family_of_its_reaction_from_the_kept_rows(client, db_session) -> None:
    _, ts_entry = _abstraction(db_session)

    row = _by_ref(_browse(client))[ts_entry.public_ref]

    display = row["reaction"]["family_display"]
    assert display["source"] == "derived" and display["stored_copy"] == "current"
    assert [(f["family"], f["display_name"]) for f in display["families"]] == [("H_Abstraction", "Hydrogen abstraction")]


def test_a_declared_family_is_shown_with_its_display_name(client, db_session) -> None:
    _, ts_entry = _abstraction(db_session, declared="H_Abstraction")
    reaction = _by_ref(_browse(client))[ts_entry.public_ref]["reaction"]
    assert reaction["family"] == "H_Abstraction" and reaction["family_display_name"] == "Hydrogen abstraction"
    assert reaction["family_display"]["source"] == "declared"


def test_a_reaction_without_kept_rows_reads_not_derived_yet_and_no_chemistry_runs_for_it(client, db_session) -> None:
    entry, ts_entry = _abstraction(db_session)
    db_session.delete(db_session.get(ReactionEntryFamilyDerivation, entry.id))
    db_session.flush()
    db_session.expire_all()

    display = _by_ref(_browse(client))[ts_entry.public_ref]["reaction"]["family_display"]

    assert display["source"] == "none" and display["reason"] == "not_derived_yet" and display["stored_copy"] == "missing"


def test_a_stale_kept_copy_reads_not_derived_yet_and_is_not_served(client, db_session) -> None:
    entry, ts_entry = _abstraction(db_session)
    db_session.get(ReactionEntryFamilyDerivation, entry.id).method_version = "another-version"
    db_session.flush()

    display = _by_ref(_browse(client))[ts_entry.public_ref]["reaction"]["family_display"]

    assert display["reason"] == "not_derived_yet" and display["stored_copy"] == "stale" and display["families"] == []


def test_the_family_filter_matches_a_derived_family_and_counts_what_it_could_not_consider(client, db_session) -> None:
    _, derived = _abstraction(db_session)
    other, other_ts = _abstraction(db_session, reactant="CC", product="[CH2]C")
    _, declared = _abstraction(db_session, declared="H_Abstraction", reactant="CCC", product="[CH2]CC")
    unconsidered, _ = _abstraction(db_session, reactant="CCCC", product="[CH2]CCC")
    disproportionation = db_session.scalar(select(ReactionFamily.id).where(ReactionFamily.name == "Disproportionation"))
    db_session.query(ReactionEntryDerivedFamily).filter_by(reaction_entry_id=other.id).delete()
    db_session.add(
        ReactionEntryDerivedFamily(
            reaction_entry_id=other.id,
            reaction_family_id=disproportionation,
            route=DerivedFamilyRoute.product_match,
            direction=DerivedFamilyDirection.as_written,
        )
    )
    db_session.delete(db_session.get(ReactionEntryFamilyDerivation, unconsidered.id))
    db_session.flush()
    db_session.expire_all()

    body = _browse(client, family="H_Abstraction")

    rows = _by_ref(body)
    assert set(rows) == {derived.public_ref, declared.public_ref}
    assert rows[derived.public_ref]["reaction"]["family_match"] == "derived"
    assert rows[declared.public_ref]["reaction"]["family_match"] == "declared"
    assert body["family_filter"] == {
        "family": "H_Abstraction",
        "display_name": "Hydrogen abstraction",
        "origin": "rmg",
        "matched_declared": 1,
        "matched_derived": 1,
        "not_considered_missing": 1,
        "not_considered_stale": 0,
    }
    assert other_ts.public_ref not in rows


def test_the_family_filter_finds_declared_and_derived_entries_of_a_tckdb_family(client, db_session) -> None:
    family = "TCKDB_1,2_H2_elimination"
    _, derived = _reaction(db_session, ["CC"], ["C=C", "[H][H]"])
    _, declared = _reaction(db_session, ["CCC"], ["CC=C", "[H][H]"], declared=family)
    _abstraction(db_session)

    body = _browse(client, family=family)

    matches = {ref: row["reaction"]["family_match"] for ref, row in _by_ref(body).items()}
    assert matches == {derived.public_ref: "derived", declared.public_ref: "declared"}
    assert body["family_filter"]["origin"] == "tckdb"
