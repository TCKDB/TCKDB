"""The family derivation reads an atom map only as the entry's own ``has_atom_map`` does: under the review floor."""

from __future__ import annotations

BASE = "/api/v1/scientific"


def test_a_map_of_a_withheld_transition_state_contributes_nothing(client, login_as, sweep_world_withheld) -> None:
    """The map is evidence of its entry; one whose transition-state entry is rejected or deprecated is left out.

    Kills: reading the maps of an entry without the withheld-evidence rule the entry's own map badge follows.
    """
    world = sweep_world_withheld
    login_as(world.extra["curator"].id)
    ref = world.extra["reaction_entry_all_hidden"].public_ref

    def derivation(profile: str) -> dict:
        rows = client.get(f"{BASE}/reactions/browse", params={"profile": profile, "limit": 100}).json()["records"]
        return next(r for r in rows if r["reaction_entry_ref"] == ref)["family_derivation"]

    assert len(derivation("exploratory")["atom_maps"]) == 1
    withheld = derivation("curated")
    assert withheld["atom_maps"] == []
    assert all(m["route"] != "atom_map" for m in withheld["matches"])


def test_a_map_of_a_transition_state_the_floor_hides_contributes_nothing_and_the_flag_agrees(
    client, login_as, sweep_world
) -> None:
    """The transition-state entry is unreviewed, not rejected: the curated floor hides it, nothing withholds it.

    Kills: reading maps under the withheld-evidence rule, which lists a map whose ``has_atom_map`` flag reads false.
    """
    login_as(sweep_world.extra["curator"].id)
    ref = sweep_world.extra["reaction_entry_all_hidden"].public_ref

    def record(profile: str) -> dict:
        rows = client.get(f"{BASE}/reactions/browse", params={"profile": profile, "limit": 100}).json()["records"]
        return next(r for r in rows if r["reaction_entry_ref"] == ref)

    assert record("exploratory")["availability"]["has_atom_map"] is True
    assert len(record("exploratory")["family_derivation"]["atom_maps"]) == 1
    floored = record("curated")
    assert floored["availability"]["has_atom_map"] is False
    assert floored["family_derivation"]["atom_maps"] == []
    assert all(m["route"] != "atom_map" for m in floored["family_derivation"]["matches"])


def _keep_only_a_map_match(db_session, entry, tse, family: str) -> None:
    """Leave the entry's kept derivation with one match, found at the map of ``tse``."""
    from sqlalchemy import select

    from app.db.models.common import DerivedFamilyDirection, DerivedFamilyRoute, ReactionFamilyDerivationState
    from app.db.models.reaction import ReactionFamily
    from app.db.models.reaction_family_derivation import ReactionEntryDerivedFamily, ReactionEntryFamilyDerivation
    from app.services.reaction_family_storage import store_family_derivations

    store_family_derivations(db_session, [entry.id])
    header = db_session.get(ReactionEntryFamilyDerivation, entry.id)
    header.status, header.reason = ReactionFamilyDerivationState.derived, None
    db_session.query(ReactionEntryDerivedFamily).filter_by(reaction_entry_id=entry.id).delete()
    db_session.add(
        ReactionEntryDerivedFamily(
            reaction_entry_id=entry.id,
            reaction_family_id=db_session.scalar(select(ReactionFamily.id).where(ReactionFamily.name == family)),
            route=DerivedFamilyRoute.atom_map,
            direction=DerivedFamilyDirection.as_written,
            transition_state_entry_id=tse.id,
        )
    )
    db_session.flush()
    db_session.expire_all()


def test_a_family_found_only_at_the_map_of_a_hidden_transition_state_is_neither_shown_nor_matched(
    client, login_as, sweep_world, db_session
) -> None:
    """The kept rows follow the rule the read-time derivation follows: a map counts where its entry is visible.

    Kills: showing or filtering by a kept atom-map match without asking whether its transition-state entry is visible.
    """
    login_as(sweep_world.extra["curator"].id)
    entry = sweep_world.extra["reaction_entry_all_hidden"]
    _keep_only_a_map_match(db_session, entry, sweep_world.hidden["tse_hw"], "H_Abstraction")

    def row(profile: str, **params) -> tuple[dict | None, dict]:
        body = client.get(
            f"{BASE}/reactions/browse", params={"profile": profile, "limit": 200, **params}
        ).json()
        return next((r for r in body["records"] if r["reaction_entry_ref"] == entry.public_ref), None), body

    shown, _ = row("exploratory")
    assert shown["family_display"]["source"] == "derived"
    assert [f["family"] for f in shown["family_display"]["families"]] == ["H_Abstraction"]
    matched, _ = row("exploratory", family="H_Abstraction")
    assert matched is not None and matched["family_match"] == "derived"

    hidden, _ = row("curated")
    assert hidden["family_display"]["source"] == "none"
    assert hidden["family_display"]["reason"] == "no_family_fits"
    unmatched, _ = row("curated", family="H_Abstraction")
    assert unmatched is None
