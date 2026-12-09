"""Lists leave reference-tier records out of ``records`` and report how many they left out.

The world holds one calculation-backed (scientific) and one reference-tier record of every product type. Every list
route that serves a product record must, under both profiles: omit the reference record, show the scientific one, and
say in ``request.reference_tier`` how many it left out. ``include_reference=true`` does not merge them into the list.
"""

from __future__ import annotations

import json

import pytest

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from tests.api.scientific._reference_routes import (
    ANALYTICS_ROUTES,
    BASE,
    ECHO,
    LIST_ROUTES,
)
from tests.api.scientific._reference_routes import (
    approve_scientific as _approve_scientific,
)
from tests.api.scientific._reference_routes import (
    url_for as _url,
)
from tests.services.scientific_read._factories import make_literature, set_review
from tests.services.scientific_read._reference_world import KINDS, build_reference_world


@pytest.mark.parametrize(("label", "kind", "template"), LIST_ROUTES, ids=[r[0] for r in LIST_ROUTES])
@pytest.mark.parametrize("profile", ["exploratory", "curated"])
def test_a_list_omits_reference_records_and_counts_them(client, db_session, label, kind, template, profile):
    """Kills: a list that still returns the reference record, an echo that is missing or counts the wrong population."""
    world = build_reference_world(db_session)
    _approve_scientific(db_session, world)
    response = client.get(_url(template, world, f"profile={profile}"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert world.ref(f"{kind}_s") in response.text, f"{label}: the scientific record is missing"
    assert world.ref(f"{kind}_r") not in response.text, f"{label}: the reference record is listed"
    assert body["request"]["reference_tier"] == {"not_shown": 1, **ECHO}, label


@pytest.mark.parametrize(("label", "url"), ANALYTICS_ROUTES, ids=[r[0] for r in ANALYTICS_ROUTES])
@pytest.mark.parametrize("profile", ["exploratory", "curated"])
def test_an_analytics_route_counts_the_reference_records_it_left_out(client, db_session, label, url, profile):
    """Kills: an analytics route that aggregates reference records or reports no count."""
    world = build_reference_world(db_session)
    _approve_scientific(db_session, world)
    response = client.get(url, params={"profile": profile})
    assert response.status_code == 200, response.text
    assert response.json()["request"]["reference_tier"] == {"not_shown": 1, **ECHO}, label
    assert not any(ref in response.text for ref in world.reference_refs.values()), label


@pytest.mark.parametrize("profile", ["exploratory", "curated"])
def test_the_literature_inverse_list_counts_the_reference_records_it_left_out(client, db_session, profile):
    """Kills: a record cited by a paper being listed, or going uncounted, because it is reference tier."""
    world = build_reference_world(db_session)
    paper = make_literature(db_session)
    world.records["thm_s"].literature_id = paper.id
    world.records["thm_r"].literature_id = paper.id
    db_session.flush()
    _approve_scientific(db_session, world)
    response = client.get(f"{BASE}/literature/{paper.public_ref}/records", params={"profile": profile})
    assert response.status_code == 200, response.text
    assert world.ref("thm_s") in response.text
    assert world.ref("thm_r") not in response.text
    assert response.json()["request"]["reference_tier"] == {"not_shown": 1, **ECHO}


@pytest.mark.parametrize(
    ("kind", "path", "key"),
    [("thm", "thermo", "species_entry_ref"), ("kin", "kinetics", "reaction_entry_ref")],
)
@pytest.mark.parametrize("profile", ["exploratory", "curated"])
def test_a_post_search_omits_reference_records_and_counts_them(client, db_session, kind, path, key, profile):
    """Kills: a POST search that skips the wall its GET twin applies."""
    world = build_reference_world(db_session)
    _approve_scientific(db_session, world)
    entity = world.extra["species_entry" if key == "species_entry_ref" else "reaction_entry"]
    response = client.post(f"{BASE}/{path}/search", params={"profile": profile}, json={key: entity.public_ref})
    assert response.status_code == 200, response.text
    assert world.ref(f"{kind}_s") in response.text
    assert world.ref(f"{kind}_r") not in response.text
    assert response.json()["request"]["reference_tier"] == {"not_shown": 1, **ECHO}


@pytest.mark.parametrize(("label", "kind", "template"), LIST_ROUTES, ids=[r[0] for r in LIST_ROUTES])
def test_the_switch_does_not_merge_reference_records_into_a_list(client, db_session, label, kind, template):
    """With the switch the reference record is in ``reference_records`` and still not in ``records``; the count holds."""
    world = build_reference_world(db_session)
    plain = client.get(_url(template, world)).json()
    switched = client.get(_url(template, world, "include_reference=true"))
    assert switched.status_code == 200, switched.text
    body = switched.json()
    ref = world.ref(f"{kind}_r")
    outside = {k: v for k, v in body.items() if k not in ("reference_records", "reference_pagination")}
    assert ref not in json.dumps(outside), f"{label}: named outside the reference block"
    assert ref in json.dumps(body["reference_records"]), label
    assert body["records"] == plain["records"], label
    assert body["request"]["include_reference"] is True
    assert body["request"]["reference_tier"] == plain["request"]["reference_tier"]


def test_the_count_is_zero_not_absent_when_nothing_was_left_out(client, db_session):
    """Kills: dropping the echo when the count is zero."""
    world = build_reference_world(db_session)
    entry = world.extra["other_entry"]
    response = client.get(f"{BASE}/species-entries/{entry.public_ref}/thermo")
    assert response.status_code == 200
    assert response.json()["request"]["reference_tier"] == {"not_shown": 0, **ECHO}


def test_the_count_follows_the_requests_own_status_filters(client, db_session):
    """A rejected reference record is counted only when the request would have listed a rejected record."""
    world = build_reference_world(db_session)
    set_review(
        db_session,
        record_type=SubmissionRecordType.thermo,
        record_id=world.records["thm_r"].id,
        status=RecordReviewStatus.rejected,
    )
    template = LIST_ROUTES[0][2]
    default = client.get(_url(template, world)).json()["request"]["reference_tier"]
    with_rejected = client.get(_url(template, world, "include_rejected=true")).json()["request"]["reference_tier"]
    assert default["not_shown"] == 0
    assert with_rejected["not_shown"] == 1


def test_the_world_covers_every_product_type():
    """Kills: a route list that forgot a product type."""
    assert {kind for _label, kind, _template in LIST_ROUTES} == set(KINDS)
