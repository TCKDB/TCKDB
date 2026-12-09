"""With ``include_reference=true`` a list route returns its reference-tier records in a separate ``reference_records``.

The world holds one calculation-backed (scientific) and one reference-tier record of every product type. Under both
profiles: the reference record is in ``reference_records`` exactly once and never in ``records``; each item carries
``tier``, ``reported_as`` and ``evidence_basis``; without the switch the reference keys are absent.
"""

from __future__ import annotations

import json

import pytest
from sqlalchemy import select

from app.db.models.common import (
    EvidenceBasis,
    RecordReviewStatus,
    ScientificOriginKind,
    SubmissionRecordType,
)
from app.db.models.record_review import RecordReview
from tests.api.scientific._reference_routes import (
    ANALYTICS_ROUTES,
    BASE,
    ECHO,
    LIST_ROUTES,
    POST_ROUTES,
    approve_scientific,
    url_for,
)
from tests.services.scientific_read._factories import make_literature, set_review
from tests.services.scientific_read._reference_world import build_reference_world

REFERENCE_KEYS = ("reference_records", "reference_entries", "reference_pagination", "reference_results", "reference_items")
PAGINATION_KEYS = {"offset", "limit", "returned", "total", "mode", "next_cursor"}
BASES = {basis.value for basis in EvidenceBasis}
REPORTED_AS = {"computed", "experimental", "estimated", "reported"}


def _contains(items: list[dict], ref: str) -> int:
    return sum(1 for item in items if ref in json.dumps(item))


@pytest.mark.parametrize(("label", "kind", "template"), LIST_ROUTES, ids=[r[0] for r in LIST_ROUTES])
@pytest.mark.parametrize("profile", ["exploratory", "curated"])
def test_the_switch_lists_reference_records_apart(client, db_session, label, kind, template, profile):
    """Kills: reference records merged into ``records``, left out of the block, or listed twice."""
    world = build_reference_world(db_session)
    approve_scientific(db_session, world)
    response = client.get(url_for(template, world, f"profile={profile}&include_reference=true"))
    assert response.status_code == 200, response.text
    body = response.json()
    ref, sci = world.ref(f"{kind}_r"), world.ref(f"{kind}_s")
    assert _contains(body["records"], sci) == 1, f"{label}: the scientific record is not in records"
    assert _contains(body["records"], ref) == 0, f"{label}: a reference record is in records"
    assert _contains(body["reference_records"], ref) == 1, f"{label}: the reference record is not listed once"
    assert _contains(body["reference_records"], sci) == 0, f"{label}: a scientific record is in the reference block"
    assert body["reference_pagination"]["total"] == 1 and body["reference_pagination"]["returned"] == 1
    assert body["request"]["reference_tier"] == {"not_shown": 1, **ECHO}, label


@pytest.mark.parametrize(("label", "kind", "template"), LIST_ROUTES, ids=[r[0] for r in LIST_ROUTES])
def test_a_reference_item_states_its_tier_origin_and_basis(client, db_session, label, kind, template):
    """Kills: items without ``tier``, ``reported_as`` or ``evidence_basis``, or with values other than the stored ones."""
    world = build_reference_world(db_session)
    body = client.get(url_for(template, world, "include_reference=true")).json()
    (item,) = [i for i in body["reference_records"] if world.ref(f"{kind}_r") in str(i)]
    assert item["tier"] == "reference"
    assert item["reported_as"] in REPORTED_AS
    review_type = {
        "thm": SubmissionRecordType.thermo,
        "kin": SubmissionRecordType.kinetics,
        "sm": SubmissionRecordType.statmech,
        "trn": SubmissionRecordType.transport,
        "nsolve": SubmissionRecordType.network_solve,
    }.get(kind)
    if review_type is not None:
        stored = db_session.scalar(
            select(RecordReview.evidence_basis).where(
                RecordReview.record_type == review_type, RecordReview.record_id == world.records[f"{kind}_r"].id
            )
        )
        assert item["evidence_basis"] == stored.value
    assert item["evidence_basis"] in BASES
    assert PAGINATION_KEYS == set(body["reference_pagination"]), label


def test_reported_as_is_the_stored_origin(client, db_session):
    """Kills: a ``reported_as`` that is not the stored ``scientific_origin`` (a constant, or the wrong column)."""
    world = build_reference_world(db_session)
    world.records["thm_r"].scientific_origin = ScientificOriginKind.experimental
    world.records["kin_r"].scientific_origin = ScientificOriginKind.estimated
    db_session.flush()
    entry = world.extra["species_entry"].public_ref
    thermo = client.get(f"{BASE}/species-entries/{entry}/thermo?include_reference=true").json()
    assert [i["reported_as"] for i in thermo["reference_records"]] == ["experimental"]
    reaction = world.extra["reaction_entry"].public_ref
    kinetics = client.get(f"{BASE}/reaction-entries/{reaction}/kinetics?include_reference=true").json()
    assert [i["reported_as"] for i in kinetics["reference_records"]] == ["estimated"]


def test_a_solve_and_its_fits_report_the_solve_kind(client, db_session):
    """Network solves and network kinetics take ``reported_as`` from the solve's kind."""
    world = build_reference_world(db_session)
    network = world.extra["network"].public_ref
    for path in ("network-solves", "network-kinetics"):
        body = client.get(f"{BASE}/{path}/search?network_ref={network}&include_reference=true").json()
        assert [i["reported_as"] for i in body["reference_records"]] == ["computed"], path


@pytest.mark.parametrize(("label", "kind", "template"), LIST_ROUTES, ids=[r[0] for r in LIST_ROUTES])
@pytest.mark.parametrize("profile", ["exploratory", "curated"])
def test_without_the_switch_the_reference_keys_are_absent(client, db_session, label, kind, template, profile):
    """Kills: a reference key that is null or empty (not absent) when the switch was not asked for."""
    world = build_reference_world(db_session)
    approve_scientific(db_session, world)
    body = client.get(url_for(template, world, f"profile={profile}")).json()
    assert not [key for key in REFERENCE_KEYS if key in body], label
    assert body["request"]["reference_tier"]["not_shown"] == 1


@pytest.mark.parametrize(("label", "kind", "path", "key", "world_key"), POST_ROUTES, ids=[r[0] for r in POST_ROUTES])
@pytest.mark.parametrize("profile", ["exploratory", "curated"])
def test_a_post_search_lists_reference_records_apart(client, db_session, label, kind, path, key, world_key, profile):
    """Kills: a POST search that lacks the reference list its GET twin has."""
    world = build_reference_world(db_session)
    approve_scientific(db_session, world)
    entity = world.extra[world_key]
    url = f"{BASE}/{path}"
    switched = client.post(url, params={"profile": profile, "include_reference": "true"}, json={key: entity.public_ref})
    assert switched.status_code == 200, switched.text
    body = switched.json()
    assert _contains(body["records"], world.ref(f"{kind}_r")) == 0
    assert _contains(body["reference_records"], world.ref(f"{kind}_r")) == 1
    assert body["reference_pagination"]["total"] == 1
    plain = client.post(url, params={"profile": profile}, json={key: entity.public_ref}).json()
    assert not [k for k in REFERENCE_KEYS if k in plain]
    assert plain["records"] == body["records"]


@pytest.mark.parametrize(("label", "url"), ANALYTICS_ROUTES, ids=[r[0] for r in ANALYTICS_ROUTES])
@pytest.mark.parametrize("profile", ["exploratory", "curated"])
def test_an_analytics_route_lists_reference_records_apart(client, db_session, label, url, profile):
    """Kills: an analytics route that merges reference records into its rows or aggregates, or has no reference list."""
    world = build_reference_world(db_session)
    approve_scientific(db_session, world)
    plain = client.get(url, params={"profile": profile}).json()
    switched = client.get(url, params={"profile": profile, "include_reference": "true"})
    assert switched.status_code == 200, switched.text
    body = switched.json()
    kind = {"thermo": "thm", "kinetics": "kin", "statmech": "sm"}[label.split()[1]]
    assert body["reference_pagination"]["total"] == 1, label
    assert _contains(body["reference_records"], world.ref(f"{kind}_r")) == 1, label
    outside = {k: v for k, v in body.items() if k not in ("reference_records", "reference_pagination", "request")}
    assert world.ref(f"{kind}_r") not in str(outside), label
    assert {k: v for k, v in body.items() if k not in ("reference_records", "reference_pagination", "request")} == {
        k: v for k, v in plain.items() if k != "request"
    }, f"{label}: the switch changed the scientific part of the read"


@pytest.mark.parametrize("profile", ["exploratory", "curated"])
def test_the_literature_list_lists_reference_records_apart(client, db_session, profile):
    """Kills: a paper's record list that serves a reference record in ``records`` or has no reference list."""
    world = build_reference_world(db_session)
    paper = make_literature(db_session)
    world.records["thm_s"].literature_id = paper.id
    world.records["thm_r"].literature_id = paper.id
    db_session.flush()
    approve_scientific(db_session, world)
    response = client.get(
        f"{BASE}/literature/{paper.public_ref}/records", params={"profile": profile, "include_reference": "true"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert world.ref("thm_s") in str(body["records"])
    assert world.ref("thm_r") not in str(body["records"])
    assert _contains(body["reference_records"], world.ref("thm_r")) == 1
    assert body["reference_pagination"]["total"] == 1


def test_a_rejected_reference_record_follows_the_requests_own_status_filters(client, db_session):
    """The block lists what the count counts: a rejected reference record only when the request asks for rejected."""
    world = build_reference_world(db_session)
    set_review(
        db_session,
        record_type=SubmissionRecordType.thermo,
        record_id=world.records["thm_r"].id,
        status=RecordReviewStatus.rejected,
    )
    url = f"{BASE}/species-entries/{world.extra['species_entry'].public_ref}/thermo"
    plain = client.get(url, params={"include_reference": "true"}).json()
    assert plain["reference_records"] == [] and plain["reference_pagination"]["total"] == 0
    wide = client.get(url, params={"include_reference": "true", "include_rejected": "true"}).json()
    assert _contains(wide["reference_records"], world.ref("thm_r")) == 1
    assert wide["request"]["reference_tier"]["not_shown"] == 1


@pytest.mark.parametrize("profile", ["exploratory", "curated"])
def test_a_reference_item_shows_the_reference_records_it_points_to(client, db_session, profile):
    """A reference fit names its reference solve: inside the reference list the view is the reference one, as under
    ``reference_record``. The same pointer is withheld from a scientific record (``test_reference_tier_nested_pointers``)."""
    world = build_reference_world(db_session)
    approve_scientific(db_session, world)
    network = world.extra["network"].public_ref
    body = client.get(
        f"{BASE}/network-kinetics/search", params={"network_ref": network, "profile": profile, "include_reference": "true"}
    ).json()
    (item,) = [i for i in body["reference_records"] if world.ref("nkin_r") in json.dumps(i)]
    assert world.ref("nsolve_r") in json.dumps(item)
    assert world.ref("nsolve_r") not in json.dumps(body["records"])
