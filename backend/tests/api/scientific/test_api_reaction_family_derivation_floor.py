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
