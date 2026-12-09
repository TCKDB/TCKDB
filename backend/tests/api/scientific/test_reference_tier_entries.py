"""Entries that exist only for reference records leave species and reaction browse and search.

A species entry is reference-only when it owns a thermo, statmech or transport record, none of them is scientific, and
no calculation belongs to it. A reaction entry is reference-only when it owns kinetics, none of it is scientific, and
it has no transition state. They are counted (``counted: entries``) and, with the switch, listed under
``reference_entries`` with their own paging.
"""

from __future__ import annotations

import pytest

from tests.api.scientific._reference_routes import BASE
from tests.services.scientific_read._reference_world import build_entry_world

ENTRY_ECHO = {"include_with": "include_reference=true", "counted": "entries"}
PROFILES = ["exploratory", "curated"]


def _species_entry_refs(body: dict, key: str = "records") -> set[str]:
    return {entry["species_entry_ref"] for record in body[key] for entry in record["entries"]}


def _reaction_refs(body: dict, key: str = "records") -> set[str]:
    return {record["reaction_entry_ref"] for record in body[key]}


def _species_browse(client, _world, **params):
    return client.get(f"{BASE}/species/browse", params=params).json()


@pytest.mark.parametrize("profile", PROFILES)
def test_species_browse_leaves_reference_only_entries_out(client, db_session, profile):
    """Kills: browse that still lists an entry whose only product records are reference tier."""
    world = build_entry_world(db_session)
    body = _species_browse(client, world, profile=profile, limit=200)
    listed = {r["species_ref"] for r in body["records"]}
    assert world.species_ref("ref") not in listed
    entries = _species_entry_refs(body)
    assert world.entry_ref("ref") not in entries
    if profile == "exploratory":
        assert {world.entry_ref(k) for k in ("sci", "calc", "mix_sci")} <= entries
        assert world.entry_ref("empty") not in entries  # no data of any kind: left out by the data wall
        assert world.entry_ref("mix_ref") not in entries


def test_species_search_leaves_reference_only_entries_out(client, db_session):
    world = build_entry_world(db_session)
    both = client.get(f"{BASE}/species/search", params={"species_ref": world.species_ref("mix")}).json()
    assert _species_entry_refs(both) == {world.entry_ref("mix_sci")}
    only_ref = client.get(f"{BASE}/species/search", params={"species_ref": world.species_ref("ref")}).json()
    assert _species_entry_refs(only_ref) == set()
    assert only_ref["records"] == [] and only_ref["pagination"]["total"] == 0
    empty = client.get(f"{BASE}/species/search", params={"species_ref": world.species_ref("empty")}).json()
    assert [r["species_ref"] for r in empty["records"]] == [world.species_ref("empty")]


def test_species_search_counts_the_entries_of_a_species_it_leaves_out(client, db_session):
    """Kills: an entry count taken after the wall drops a species whose entries are all reference-only."""
    world = build_entry_world(db_session)
    url = f"{BASE}/species/search"
    only_ref = {"species_ref": world.species_ref("ref")}
    off = client.get(url, params=only_ref).json()
    assert off["records"] == [] and off["request"]["reference_tier"] == {"not_shown": 1, **ENTRY_ECHO}
    on = client.get(url, params={**only_ref, "include_reference": "true"}).json()
    assert on["request"]["reference_tier"] == {"not_shown": 1, **ENTRY_ECHO}
    assert on["request"]["reference_tier"]["not_shown"] == len(_species_entry_refs(on, "reference_entries"))
    assert on["reference_pagination"]["total"] == 1
    mixed = {"species_ref": world.species_ref("mix")}
    assert client.get(url, params=mixed).json()["request"]["reference_tier"]["not_shown"] == 1


def test_species_search_counts_match_what_the_switch_lists(client, db_session):
    """Kills: a search count that differs from the number of entries the reference list holds."""
    world = build_entry_world(db_session)
    for key, expected in (("ref", 1), ("sci", 0), ("mix", 1)):
        params = {"species_ref": world.species_ref(key)}
        off = client.get(f"{BASE}/species/search", params=params).json()
        on = client.get(f"{BASE}/species/search", params={**params, "include_reference": "true"}).json()
        assert off["request"]["reference_tier"]["not_shown"] == expected
        assert on["request"]["reference_tier"]["not_shown"] == expected == len(_species_entry_refs(on, "reference_entries"))


@pytest.mark.parametrize("profile", PROFILES)
def test_reactions_browse_and_search_leave_reference_only_entries_out(client, db_session, profile):
    world = build_entry_world(db_session)
    browse = client.get(f"{BASE}/reactions/browse", params={"profile": profile, "limit": 200}).json()
    assert world.reaction_ref("ref") not in _reaction_refs(browse)
    if profile == "exploratory":
        assert {world.reaction_ref(k) for k in ("sci", "empty", "ts")} <= _reaction_refs(browse)
    by_reaction = client.get(f"{BASE}/reactions/search", params={"profile": profile, "reaction_ref": world.chem_reactions["ref"].public_ref})
    assert by_reaction.status_code == 200, by_reaction.text
    assert world.reaction_ref("ref") not in _reaction_refs(by_reaction.json())
    posted = client.post(
        f"{BASE}/reactions/search", params={"profile": profile}, json={"reaction_ref": world.chem_reactions["sci"].public_ref}
    )
    assert posted.status_code == 200, posted.text
    if profile == "exploratory":
        assert world.reaction_ref("sci") in _reaction_refs(posted.json())
    ts_search = client.get(f"{BASE}/reactions/search", params={"profile": profile, "reaction_ref": world.chem_reactions["ts"].public_ref})
    if profile == "exploratory":
        assert world.reaction_ref("ts") in _reaction_refs(ts_search.json())


@pytest.mark.parametrize("profile", PROFILES)
def test_browse_counts_reference_only_entries(client, db_session, profile):
    """Kills: an entry count that is always zero, or that counts records instead of entries."""
    world = build_entry_world(db_session)
    species = _species_browse(client, world, profile=profile, limit=200)
    assert species["request"]["reference_tier"] == {"not_shown": 2, **ENTRY_ECHO}  # ref, mix_ref
    reactions = client.get(f"{BASE}/reactions/browse", params={"profile": profile, "limit": 200}).json()
    assert reactions["request"]["reference_tier"] == {"not_shown": 1, **ENTRY_ECHO}  # ref (ts has a transition state)


def test_the_entry_count_is_zero_not_absent_when_nothing_was_left_out(client, db_session):
    world = build_entry_world(db_session)
    body = client.get(f"{BASE}/species/search", params={"species_ref": world.species_ref("sci")}).json()
    assert body["request"]["reference_tier"] == {"not_shown": 0, **ENTRY_ECHO}


@pytest.mark.parametrize("profile", PROFILES)
def test_reference_only_entries_return_under_the_switch(client, db_session, profile):
    """Kills: reference-only entries lost under the switch, or merged into ``records``."""
    world = build_entry_world(db_session)
    body = _species_browse(client, world, profile=profile, limit=200, include_reference="true")
    assert world.entry_ref("ref") not in _species_entry_refs(body)
    assert {world.entry_ref("ref"), world.entry_ref("mix_ref")} <= _species_entry_refs(body, "reference_entries")
    assert all(item["tier"] == "reference" for item in body["reference_entries"])
    assert body["reference_pagination"]["total"] >= 2 and body["reference_pagination"]["mode"] == "offset"
    # A species with one entry of each kind is in both lists, its entries split between them.
    in_records = {e["species_entry_ref"] for r in body["records"] if r["species_ref"] == world.species_ref("mix") for e in r["entries"]}
    in_reference = {e["species_entry_ref"] for r in body["reference_entries"] if r["species_ref"] == world.species_ref("mix") for e in r["entries"]}
    assert (in_records, in_reference) == ({world.entry_ref("mix_sci")} if profile == "exploratory" else set(), {world.entry_ref("mix_ref")})
    reactions = client.get(f"{BASE}/reactions/browse", params={"profile": profile, "limit": 200, "include_reference": "true"}).json()
    assert world.reaction_ref("ref") not in _reaction_refs(reactions)
    assert world.reaction_ref("ref") in _reaction_refs(reactions, "reference_entries")
    assert world.reaction_ref("ts") not in _reaction_refs(reactions, "reference_entries")
    assert all(item["tier"] == "reference" for item in reactions["reference_entries"])


def test_the_entry_keys_are_absent_without_the_switch(client, db_session):
    world = build_entry_world(db_session)
    for body in (
        _species_browse(client, world, limit=200),
        client.get(f"{BASE}/reactions/browse", params={"limit": 200}).json(),
    ):
        assert not [k for k in ("reference_entries", "reference_pagination", "reference_records") if k in body]


def test_an_entry_with_no_product_records_is_not_reference_only(client, db_session):
    """It is left out by the data wall, not this one: the switch for entries without data lists it, never the reference list."""
    world = build_entry_world(db_session)
    empty = world.entry_ref("empty")
    assert empty not in _species_entry_refs(_species_browse(client, world, limit=200))
    assert empty in _species_entry_refs(_species_browse(client, world, limit=200, include_without_data="true"))
    both = _species_browse(client, world, limit=200, include_reference="true", include_without_data="true")
    assert empty not in _species_entry_refs(both, "reference_entries")
    reactions = client.get(f"{BASE}/reactions/browse", params={"limit": 200}).json()
    assert world.reaction_ref("empty") in _reaction_refs(reactions)


def test_an_entry_with_a_calculation_stays_listed(client, db_session):
    """Kills: a species entry that has its own calculation being treated as reference-only."""
    world = build_entry_world(db_session)
    assert world.entry_ref("calc") in _species_entry_refs(_species_browse(client, world, limit=200))


def test_a_reaction_entry_with_a_transition_state_stays_listed(client, db_session):
    world = build_entry_world(db_session)
    reactions = client.get(f"{BASE}/reactions/browse", params={"limit": 200}).json()
    assert world.reaction_ref("ts") in _reaction_refs(reactions)


def test_a_named_entry_ref_is_not_entry_walled(client, db_session):
    """The entry page reads its identity by ``species_entry_ref``: a reference-only entry must still answer."""
    world = build_entry_world(db_session)
    body = client.get(f"{BASE}/species/search", params={"species_entry_ref": world.entry_ref("ref")}).json()
    assert _species_entry_refs(body) == {world.entry_ref("ref")}
    reaction = client.get(f"{BASE}/reactions/search", params={"reaction_entry_ref": world.reaction_ref("ref")}).json()
    assert _reaction_refs(reaction) == {world.reaction_ref("ref")}


def test_product_search_on_a_reference_only_entry_still_counts_its_records(client, db_session):
    """Kills: an entry wall that leaks into the product searches built on species search (no records counted)."""
    world = build_entry_world(db_session)
    entry = world.entry_ref("ref")
    body = client.get(f"{BASE}/thermo/search", params={"species_entry_ref": entry, "include_reference": "true"}).json()
    assert body["request"]["reference_tier"] == {"not_shown": 1, "include_with": "include_reference=true", "counted": "records"}
    assert [r["thermo"]["thermo_ref"] for r in body["reference_records"]] == [world.records["thm_ref"].public_ref]


@pytest.mark.parametrize("surface", ["species", "reactions"])
def test_entry_keyset_paging_across_a_boundary(client, db_session, surface):
    """Records and reference entries each walk to exactly their own set, across page boundaries, with matching totals."""
    world = build_entry_world(db_session, extra=3)
    url = f"{BASE}/{surface}/browse"
    wanted_sci = {world.entry_ref(f"x{i}_sci") if surface == "species" else world.reaction_ref(f"x{i}_sci") for i in range(3)}
    wanted_ref = {world.entry_ref(f"x{i}_ref") if surface == "species" else world.reaction_ref(f"x{i}_ref") for i in range(3)}
    pull = _species_entry_refs if surface == "species" else _reaction_refs

    def walk(key: str, cursor_key: str, base: dict):
        seen: set[str] = set()
        params = {**base}
        totals = set()
        for _ in range(60):
            body = client.get(url, params=params).json()
            block = body["pagination"] if key == "records" else body["reference_pagination"]
            totals.add(block["total"])
            seen |= pull(body, key)
            cursor = block["next_cursor"] if key == "reference_entries" else body["next_cursor"]
            if cursor is None:
                break
            params = {**base, cursor_key: cursor}
        return seen, totals

    base = {"limit": 2, "include_reference": "true", "reference_limit": 2}
    records_seen, record_totals = walk("records", "cursor", base)
    reference_seen, reference_totals = walk("reference_entries", "reference_cursor", base)
    assert wanted_sci <= records_seen and not wanted_ref & records_seen
    assert wanted_ref <= reference_seen and not wanted_sci & reference_seen
    assert len(record_totals) == 1 and len(reference_totals) == 1


@pytest.mark.parametrize(
    ("route", "params"),
    [
        ("browse", {"family": "H_Abstraction"}),
        ("browse", {"family": "R_Recombination"}),
        ("browse", {"has_kinetics": "true"}),
        ("browse", {"has_kinetics": "false"}),
        ("browse", {"has_transition_state": "true"}),
        ("browse", {"has_transition_state": "false"}),
        ("search", {"family": "H_Abstraction"}),
        ("search", {"family": "R_Recombination"}),
    ],
)
@pytest.mark.parametrize("profile", PROFILES)
def test_reaction_entry_counts_match_what_the_switch_lists_under_every_filter(client, db_session, route, params, profile):
    """Kills: counting reference-only reaction entries before the family or availability filters."""
    from sqlalchemy import select

    from app.db.models.reaction import ReactionFamily

    world = build_entry_world(db_session)
    entry = world.reactions["ref"]
    entry.reaction_family_id = db_session.scalar(select(ReactionFamily.id).where(ReactionFamily.name == "H_Abstraction"))
    db_session.flush()
    if route == "search":
        params = {**params, "reaction_ref": world.chem_reactions["ref"].public_ref}
    params = {**params, "profile": profile}
    counted = client.get(f"{BASE}/reactions/{route}", params={**params, "limit": 200}).json()
    listed = client.get(f"{BASE}/reactions/{route}", params={**params, "limit": 200, "include_reference": "true"}).json()
    not_shown = counted["request"]["reference_tier"]["not_shown"]
    assert not_shown == listed["request"]["reference_tier"]["not_shown"]
    assert not_shown == len(listed["reference_entries"]) == listed["reference_pagination"]["total"], params
    expected = 0 if params.get("family") == "R_Recombination" or "true" in (
        params.get("has_kinetics"), params.get("has_transition_state")
    ) else 1
    assert not_shown == expected, params
