"""Lists leave reference-tier records out of ``records`` and report how many they left out.

The world holds one calculation-backed (scientific) and one reference-tier record of every product type. Every list
route that serves a product record must, under both profiles: omit the reference record, show the scientific one, and
say in ``request.reference_tier`` how many it left out. ``include_reference=true`` does not merge them into the list.
"""

from __future__ import annotations

import pytest

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from tests.services.scientific_read._factories import set_review
from tests.services.scientific_read._reference_world import KINDS, build_reference_world

BASE = "/api/v1/scientific"
ECHO = {"include_with": "include_reference=true", "counted": "records"}

#: (route label, kind of the record the route lists, url template). ``{entry}`` / ``{reaction_entry}`` / ``{network}``.
LIST_ROUTES = [
    ("entry thermo", "thm", f"{BASE}/species-entries/{{entry}}/thermo"),
    ("entry statmech", "sm", f"{BASE}/species-entries/{{entry}}/statmech"),
    ("entry transport", "trn", f"{BASE}/species-entries/{{entry}}/transport"),
    ("reaction kinetics", "kin", f"{BASE}/reaction-entries/{{reaction_entry}}/kinetics"),
    ("thermo search", "thm", f"{BASE}/thermo/search?species_entry_ref={{entry}}"),
    ("statmech search", "sm", f"{BASE}/statmech/search?species_entry_ref={{entry}}"),
    ("transport search", "trn", f"{BASE}/transport/search?species_entry_ref={{entry}}"),
    ("kinetics search", "kin", f"{BASE}/kinetics/search?reaction_entry_ref={{reaction_entry}}"),
    ("network solve search", "nsolve", f"{BASE}/network-solves/search?network_ref={{network}}"),
    ("network kinetics search", "nkin", f"{BASE}/network-kinetics/search?network_ref={{network}}"),
]


def _url(template: str, world, extra: str = "") -> str:
    url = template.format(
        entry=world.extra["species_entry"].public_ref,
        reaction_entry=world.extra["reaction_entry"].public_ref,
        network=world.extra["network"].public_ref,
    )
    return url + (("&" if "?" in url else "?") + extra if extra else "")


def _approve_scientific(session, world) -> None:
    types = {
        "thm": SubmissionRecordType.thermo,
        "kin": SubmissionRecordType.kinetics,
        "sm": SubmissionRecordType.statmech,
        "trn": SubmissionRecordType.transport,
        "nsolve": SubmissionRecordType.network_solve,
    }
    for kind, record_type in types.items():
        set_review(
            session,
            record_type=record_type,
            record_id=world.records[f"{kind}_s"].id,
            status=RecordReviewStatus.approved,
        )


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


@pytest.mark.parametrize(("label", "kind", "template"), LIST_ROUTES, ids=[r[0] for r in LIST_ROUTES])
def test_the_switch_does_not_merge_reference_records_into_a_list(client, db_session, label, kind, template):
    """The list itself arrives separately: with the switch the records are the same and the count is still reported."""
    world = build_reference_world(db_session)
    plain = client.get(_url(template, world)).json()
    switched = client.get(_url(template, world, "include_reference=true"))
    assert switched.status_code == 200, switched.text
    assert world.ref(f"{kind}_r") not in switched.text
    body = switched.json()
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
