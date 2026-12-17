"""A species entry's conformer lists leave out groups made only of constrained optimisations.

Shaped like ``test_api_constrained_opt_not_stationary``: ``CH3 + H -> CH4`` with the adduct carrying one real minimum
and one path point per stretch of the forming bond, each path point a conformer group of its own. Those groups are not
conformers of CH4, so every list, count and relative-energy population of the entry leaves them out, says how many it
left out, and still serves each by its own ref.

"Every observation in a group rests on a constrained primary optimisation" means: at least one observation, and each
one of them, whatever its review status, has a primary optimisation that states constraints (see
``app.services.conformer_basin_store``). A group that also holds an unconstrained observation stays listed.
"""

from __future__ import annotations

import pytest
from sqlalchemy import event, text

from tests.api.test_api_barrierless_kinetics import _post
from tests.api.test_api_constrained_opt_not_stationary import _POINTS, _path_bundle, _store  # noqa: F401  (autouse fixture)

API = "/api/v1/scientific"


@pytest.fixture
def world(client, db_session) -> dict:
    """The deposited bundle: the CH4 entry, its real group, its path-point groups and the reaction entry."""
    _post(client, _path_bundle())
    db_session.expire_all()
    entry = db_session.execute(
        text("SELECT e.id, e.public_ref FROM species_entry e JOIN species s ON s.id = e.species_id WHERE s.smiles = 'C'")
    ).one()
    constrained_obs = set(
        db_session.execute(
            text(
                "SELECT DISTINCT c.conformer_observation_id FROM calculation c "
                "JOIN calculation_constraint k ON k.calculation_id = c.id WHERE c.type = 'opt'"
            )
        ).scalars()
    )
    groups = db_session.execute(
        text(
            "SELECT g.id, g.public_ref, array_agg(o.id) AS members FROM conformer_group g "
            "JOIN conformer_observation o ON o.conformer_group_id = g.id "
            "WHERE g.species_entry_id = :e GROUP BY g.id, g.public_ref ORDER BY g.id"
        ),
        {"e": entry.id},
    ).all()
    real = [g for g in groups if not set(g.members) & constrained_obs]
    points = [g for g in groups if set(g.members) & constrained_obs]
    assert len(real) == 1 and len(points) == _POINTS, groups
    reaction_ref = db_session.execute(text("SELECT public_ref FROM reaction_entry ORDER BY id LIMIT 1")).scalar_one()
    return {
        "entry_id": entry.id,
        "entry_ref": entry.public_ref,
        "real": real[0],
        "points": points,
        "reaction_ref": reaction_ref,
    }


def _search(client, world, **params) -> dict:
    response = client.get(f"{API}/conformers/search", params={"species_entry_ref": world["entry_ref"], **params})
    assert response.status_code == 200, response.text[:1500]
    return response.json()


def _refs(body: dict) -> list[str]:
    return [r["conformer_group"]["conformer_group_ref"] for r in body["records"]]


# --- the entry's conformer list ---------------------------------------------------------------------------------


def test_the_conformer_search_lists_only_the_real_group_and_counts_what_it_left_out(client, world) -> None:
    body = _search(client, world)
    assert _refs(body) == [world["real"].public_ref]
    assert body["pagination"]["total"] == 1
    assert body["constrained_groups_omitted"] == _POINTS


def test_include_constrained_lists_every_group_and_omits_none(client, world) -> None:
    body = _search(client, world, include_constrained="true")
    assert len(body["records"]) == _POINTS + 1
    assert body["pagination"]["total"] == _POINTS + 1
    assert body["constrained_groups_omitted"] == 0
    assert body["request"]["filter"]["include_constrained"] is True


def test_a_constrained_group_named_by_ref_is_still_served(client, world) -> None:
    point = world["points"][0]
    body = _search(client, world, conformer_group_ref=point.public_ref)
    assert _refs(body) == [point.public_ref]
    assert body["constrained_groups_omitted"] == 0
    by_ref = client.get(f"{API}/conformer-groups/{point.public_ref}")
    assert by_ref.status_code == 200, by_ref.text[:500]
    assert by_ref.json()["record"]["conformer_group"]["conformer_group_ref"] == point.public_ref


def test_a_constrained_observation_named_by_ref_still_finds_its_group(client, db_session, world) -> None:
    point = world["points"][0]
    observation_ref = db_session.execute(
        text("SELECT public_ref FROM conformer_observation WHERE id = :o"), {"o": point.members[0]}
    ).scalar_one()
    body = client.get(f"{API}/conformers/search", params={"conformer_observation_ref": observation_ref}).json()
    assert _refs(body) == [point.public_ref]


def test_a_group_mixing_constrained_and_unconstrained_observations_stays_listed(client, db_session, world) -> None:
    point = world["points"][0]
    db_session.execute(
        text("UPDATE conformer_observation SET conformer_group_id = :g WHERE id = :o"),
        {"g": world["real"].id, "o": point.members[0]},
    )
    db_session.expire_all()
    body = _search(client, world)
    # the emptied group has no observation, so it is not constrained-only either: it stays listed
    assert set(_refs(body)) == {world["real"].public_ref, point.public_ref}
    assert body["constrained_groups_omitted"] == _POINTS - 1


def test_the_search_costs_the_same_number_of_statements_for_few_and_many_constrained_groups(
    client, db_session, world
) -> None:
    def statements() -> int:
        seen: list[str] = []
        connection = db_session.connection()

        def count(_conn, _cursor, statement, *_rest):
            seen.append(statement)

        event.listen(connection, "before_cursor_execute", count)
        try:
            body = _search(client, world)
        finally:
            event.remove(connection, "before_cursor_execute", count)
        assert _refs(body) == [world["real"].public_ref]
        return len(seen)

    statements()  # the first read warms the per-process caches; count the second
    many = statements()
    # fold five path points into the real group and drop their emptied groups: two constrained groups are left
    gone = [p.id for p in world["points"][2:]]
    for point in world["points"][2:]:
        db_session.execute(
            text("UPDATE conformer_observation SET conformer_group_id = :g WHERE id = :o"),
            {"g": world["real"].id, "o": point.members[0]},
        )
    db_session.execute(text("DELETE FROM conformer_group WHERE id = ANY(:g)"), {"g": gone})
    db_session.expire_all()
    few = statements()
    assert few == many, (few, many)


# --- the species search ---------------------------------------------------------------------------------------


def test_the_species_search_lists_the_real_group_only_and_says_how_many_were_left_out(client, world) -> None:
    response = client.get(
        f"{API}/species/search", params={"species_entry_ref": world["entry_ref"], "include": "conformers"}
    )
    assert response.status_code == 200, response.text[:1500]
    entries = [e for r in response.json()["records"] for e in r["entries"]]
    entry = next(e for e in entries if e["species_entry_ref"] == world["entry_ref"])
    assert entry["conformers_summary"]["refs"] == [world["real"].public_ref]
    assert entry["conformers_summary"]["constrained_groups_omitted"] == _POINTS
    assert entry["availability"]["has_conformers"] is True


# --- the legacy entry reads ---------------------------------------------------------------------------------


def test_the_entry_summary_and_group_list_agree_and_leave_the_constrained_groups_out(client, world) -> None:
    entry = client.get(f"/api/v1/species-entries/{world['entry_id']}").json()
    summary = entry["conformer_summary"]
    assert summary["conformer_group_count"] == 1
    assert summary["conformer_observation_count"] == 1
    assert summary["constrained_groups_omitted"] == _POINTS
    listing = client.get(f"/api/v1/species-entries/{world['entry_id']}/conformer-groups").json()
    assert len(listing["groups"]) == 1
    assert listing["conformer_group_count"] == summary["conformer_group_count"]
    assert listing["conformer_observation_count"] == summary["conformer_observation_count"]
    assert listing["constrained_groups_omitted"] == _POINTS


# --- the reaction document ------------------------------------------------------------------------------------


def test_the_reaction_document_lists_the_real_group_of_the_adduct(client, world) -> None:
    response = client.get(f"{API}/reaction-entries/{world['reaction_ref']}/full", params={"include": "conformers"})
    assert response.status_code == 200, response.text[:1500]
    participants = response.json()["conformers"]
    adduct = next(p for p in participants if p["species_entry_ref"] == world["entry_ref"])
    assert [g["conformer_group_ref"] for g in adduct["conformer_groups"]] == [world["real"].public_ref]
    assert adduct["constrained_groups_omitted"] == _POINTS


# --- the kinetics record's path points ---------------------------------------------------------------------


def test_a_kinetics_record_still_links_its_path_point_calculations(client, db_session, world) -> None:
    linked = db_session.execute(
        text(
            "SELECT k.path_ordinal, c.public_ref FROM kinetics_source_calculation k "
            "JOIN calculation c ON c.id = k.calculation_id WHERE k.role::text = 'reaction_path_point' "
            "ORDER BY k.path_ordinal"
        )
    ).all()
    assert len(linked) == _POINTS
    # The kinetics read still shows every path point of the variational rate ...
    response = client.get(f"{API}/reaction-entries/{world['reaction_ref']}/kinetics")
    assert response.status_code == 200, response.text[:1500]
    shown = [
        point["ordinal"]
        for record in response.json()["records"]
        if record["barrierless"] is not None
        for point in record["barrierless"]["path_points"]
    ]
    assert shown == [ordinal for ordinal, _ in linked]
    # ... and each linked calculation is still readable by its own ref.
    for _, ref in linked:
        assert client.get(f"{API}/calculations/{ref}").status_code == 200
