"""A detail read of a reference-tier record answers 404 ``record_is_reference_tier`` unless the switch is on."""

from __future__ import annotations

import pytest

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from tests.services.scientific_read._factories import set_review
from tests.services.scientific_read._reference_world import build_reference_world

BASE = "/api/v1/scientific"

#: (kind, url template, name of the reference slot in the response).
DETAIL_ROUTES = [
    ("sm", f"{BASE}/statmech/{{handle}}"),
    ("trn", f"{BASE}/transport/{{handle}}"),
    ("nsolve", f"{BASE}/network-solves/{{handle}}"),
    ("nkin", f"{BASE}/network-kinetics/{{handle}}"),
    ("nkin", f"{BASE}/network-kinetics/{{handle}}/evaluate?temperature_k=500&pressure_bar=1"),
]
IDS = [f"{kind}:{'evaluate' if '/evaluate' in template else 'detail'}" for kind, template in DETAIL_ROUTES]
CODE = "record_is_reference_tier"


def _with(url: str, query: str) -> str:
    return url + ("&" if "?" in url else "?") + query


def _handle(world, key: str, by: str) -> str:
    row = world.records[key]
    return row.public_ref if by == "ref" else str(row.id)


@pytest.mark.parametrize("by", ["ref", "id"])
@pytest.mark.parametrize(("kind", "template"), DETAIL_ROUTES, ids=IDS)
def test_a_reference_record_detail_is_404_without_the_switch(client, db_session, kind, template, by):
    """Kills: removing the detail gate."""
    world = build_reference_world(db_session)
    response = client.get(template.format(handle=_handle(world, f"{kind}_r", by)))
    assert response.status_code == 404, response.text
    body = response.json()
    assert body["code"] == CODE
    assert set(body["context"]) == {"record_type", "include_with"}
    assert body["context"]["include_with"] == "include_reference=true"


def assert_says_the_record_exists(detail: str) -> None:
    """The text of a ``record_is_reference_tier`` 404 tells the reader the record exists and how to read it."""
    assert "not found" not in detail.lower(), detail
    assert "exists" in detail and "reference tier" in detail, detail
    assert "include_reference=true" in detail, detail


@pytest.mark.parametrize("by", ["ref", "id"])
@pytest.mark.parametrize(("kind", "template"), DETAIL_ROUTES, ids=IDS)
def test_the_reference_tier_404_says_the_record_exists(client, db_session, kind, template, by):
    """Kills: a detail that says "not found" for a record that exists and is only withheld by the tier."""
    world = build_reference_world(db_session)
    response = client.get(template.format(handle=_handle(world, f"{kind}_r", by)))
    assert response.status_code == 404, response.text
    assert response.json()["code"] == CODE
    assert_says_the_record_exists(response.json()["detail"])


def test_the_reference_tier_detail_keeps_the_ref_and_never_a_row_id(client, db_session):
    world = build_reference_world(db_session)
    row = world.records["sm_r"]
    body = client.get(f"{BASE}/statmech/{row.public_ref}").json()
    assert row.public_ref in body["detail"]
    by_id = client.get(f"{BASE}/statmech/{row.id}").json()
    assert str(row.id) not in by_id["detail"]


@pytest.mark.parametrize(("kind", "template"), DETAIL_ROUTES[:4], ids=IDS[:4])
def test_the_switch_serves_it_under_reference_record(client, db_session, kind, template):
    world = build_reference_world(db_session)
    ref = world.ref(f"{kind}_r")
    response = client.get(_with(template.format(handle=ref), "include_reference=true"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["record"] is None
    assert ref in str(body["reference_record"])


@pytest.mark.parametrize(("kind", "template"), DETAIL_ROUTES, ids=IDS)
def test_a_scientific_record_is_served_under_record(client, db_session, kind, template):
    world = build_reference_world(db_session)
    ref = world.ref(f"{kind}_s")
    response = client.get(template.format(handle=ref))
    assert response.status_code == 200, response.text
    body = response.json()
    if "record" in body and body["record"] is not None:
        assert body.get("reference_record") is None
    assert ref in response.text


def test_the_switch_does_not_serve_a_reference_record_under_the_curated_profile_floor(client, db_session):
    """Reference tier lifts for the switch only: a withheld (rejected) record is still the generic 404."""
    world = build_reference_world(db_session)
    row = world.records["sm_r"]
    set_review(db_session, record_type=SubmissionRecordType.statmech, record_id=row.id, status=RecordReviewStatus.rejected)
    response = client.get(f"{BASE}/statmech/{row.public_ref}?profile=curated&include_reference=true")
    assert response.status_code == 404
    assert response.json()["code"] != CODE


def test_evaluating_a_reference_fit_on_request_says_so_in_a_header(client, db_session):
    """The evaluate body has no place for a tier marker, so the header carries it; a scientific fit has none."""
    world = build_reference_world(db_session)
    query = "temperature_k=500&pressure_bar=1"
    url = f"{BASE}/network-kinetics/{{ref}}/evaluate?{query}"
    reference = client.get(_with(url.format(ref=world.ref("nkin_r")), "include_reference=true"))
    assert reference.status_code == 200, reference.text
    assert reference.headers["x-tckdb-record-tier"] == "reference"
    scientific = client.get(url.format(ref=world.ref("nkin_s")))
    assert scientific.status_code == 200, scientific.text
    assert "x-tckdb-record-tier" not in scientific.headers
