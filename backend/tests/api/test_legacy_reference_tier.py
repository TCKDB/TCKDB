"""The /api/v1 entity routes keep reference-tier records out of lists and detail reads."""

from __future__ import annotations

import pytest

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from tests.services.scientific_read._factories import set_review
from tests.services.scientific_read._reference_world import build_reference_world

KINDS = [("thm", "thermo"), ("kin", "kinetics"), ("sm", "statmech"), ("trn", "transport")]


@pytest.mark.parametrize(("kind", "path"), KINDS)
def test_a_legacy_list_omits_reference_records(client, db_session, kind, path):
    """Kills: removing the wall from the legacy visibility."""
    world = build_reference_world(db_session)
    body = client.get(f"/api/v1/{path}").json()
    ids = {item["id"] for item in body["items"]}
    assert world.records[f"{kind}_s"].id in ids
    assert world.records[f"{kind}_r"].id not in ids


@pytest.mark.parametrize(("kind", "path"), KINDS)
def test_an_envelope_list_lists_reference_items_under_the_switch(client, db_session, kind, path):
    """Kills: the switch that merges reference rows into ``items``, or returns no ``reference_items``."""
    world = build_reference_world(db_session)
    body = client.get(f"/api/v1/{path}?include_reference=true").json()
    assert world.records[f"{kind}_r"].id not in {item["id"] for item in body["items"]}
    assert world.records[f"{kind}_s"].id in {item["id"] for item in body["items"]}
    assert world.records[f"{kind}_r"].id in {item["id"] for item in body["reference_items"]}
    assert world.records[f"{kind}_s"].id not in {item["id"] for item in body["reference_items"]}
    pagination = body["reference_pagination"]
    assert pagination["total"] >= 1 and pagination["skip"] == 0 and pagination["limit"] == 50
    assert body["reference_tier"]["not_shown"] >= 1


@pytest.mark.parametrize(("kind", "path"), KINDS)
def test_an_envelope_list_without_the_switch_counts_and_lists_nothing_more(client, db_session, kind, path):
    world = build_reference_world(db_session)
    body = client.get(f"/api/v1/{path}").json()
    assert "reference_items" not in body and "reference_pagination" not in body
    assert body["reference_tier"] == {"not_shown": 1, "include_with": "include_reference=true", "counted": "records"}
    assert world.records[f"{kind}_r"].id not in {item["id"] for item in body["items"]}


def test_an_envelope_reference_list_pages_on_its_own_parameters(client, db_session):
    world = build_reference_world(db_session)
    del world
    body = client.get("/api/v1/thermo?include_reference=true&reference_limit=1&reference_offset=0").json()
    assert body["reference_pagination"]["limit"] == 1 and len(body["reference_items"]) == 1
    refused = client.get("/api/v1/thermo?reference_limit=1")
    assert refused.status_code == 422 and "reference_paging_requires_include_reference" in refused.text


BARE_LISTS = [
    ("thm", "species-entries/{entry}/thermo", "thermo"),
    ("sm", "species-entries/{entry}/statmech", "statmech"),
    ("trn", "species-entries/{entry}/transport", "transport"),
    ("kin", "reaction-entries/{reaction_entry}/kinetics", "reaction-entries/{reaction_entry}/kinetics"),
    ("nsolve", "networks/{network}/solves", "network-solves/search"),
    ("nkin", "networks/{network}/channels/{channel}/kinetics", "network-kinetics/search"),
]
NOT_SHOWN_HEADER = "x-tckdb-reference-not-shown"


def _bare_url(template: str, world) -> str:
    return "/api/v1/" + template.format(
        entry=world.extra["species_entry"].id,
        reaction_entry=world.extra["reaction_entry"].id,
        network=world.extra["network"].id,
        channel=world.extra["channel"].id,
    )


@pytest.mark.parametrize(("kind", "template", "twin"), BARE_LISTS)
def test_a_bare_array_list_reports_the_count_in_a_header(client, db_session, kind, template, twin):
    """Kills: a bare-array list that says nothing about the reference records it left out."""
    world = build_reference_world(db_session)
    response = client.get(_bare_url(template, world))
    assert response.status_code == 200, response.text
    assert response.headers[NOT_SHOWN_HEADER] == "1"
    assert isinstance(response.json(), list)


def test_a_bare_array_list_reports_zero_when_nothing_was_left_out(client, db_session):
    world = build_reference_world(db_session)
    response = client.get(f"/api/v1/species-entries/{world.extra['other_entry'].id}/thermo")
    assert response.headers[NOT_SHOWN_HEADER] == "0"


@pytest.mark.parametrize(("kind", "template", "twin"), BARE_LISTS)
def test_a_bare_array_list_refuses_the_switch(client, db_session, kind, template, twin):
    """Kills: a switch that is accepted on a route that has nowhere to put the reference list."""
    world = build_reference_world(db_session)
    response = client.get(_bare_url(template, world) + "?include_reference=true")
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == "include_reference_needs_scientific_route"
    assert body["context"]["scientific_route"].startswith("/api/v1/scientific/"), twin


def test_the_header_is_declared_and_exposed(client):
    spec = client.app.openapi()
    declared = [
        path
        for path, item in spec["paths"].items()
        for operation in item.values()
        if isinstance(operation, dict)
        and "X-TCKDB-Reference-Not-Shown" in operation.get("responses", {}).get("200", {}).get("headers", {})
    ]
    assert len(declared) == len(BARE_LISTS), declared
    from app.api.app import EXPOSED_RESPONSE_HEADERS

    assert "X-TCKDB-Reference-Not-Shown" in EXPOSED_RESPONSE_HEADERS


@pytest.mark.parametrize(("kind", "path"), KINDS)
def test_a_legacy_detail_of_a_reference_record_is_404_with_the_code(client, db_session, kind, path):
    world = build_reference_world(db_session)
    response = client.get(f"/api/v1/{path}/{world.records[f'{kind}_r'].id}")
    assert response.status_code == 404
    assert response.json()["code"] == "record_is_reference_tier"
    assert "x-tckdb-record-tier" not in response.headers


@pytest.mark.parametrize(("kind", "path"), KINDS)
def test_a_legacy_reference_tier_404_says_the_record_exists(client, db_session, kind, path):
    """Kills: a legacy detail that says "not found" for a record that exists and is only withheld by the tier."""
    world = build_reference_world(db_session)
    response = client.get(f"/api/v1/{path}/{world.records[f'{kind}_r'].id}")
    assert response.status_code == 404
    detail = response.json()["detail"]
    assert "not found" not in detail.lower(), detail
    assert "exists" in detail and "reference tier" in detail and "include_reference=true" in detail, detail


@pytest.mark.parametrize(("kind", "path"), KINDS)
def test_a_legacy_detail_with_the_switch_says_it_served_the_reference_tier(client, db_session, kind, path):
    world = build_reference_world(db_session)
    response = client.get(f"/api/v1/{path}/{world.records[f'{kind}_r'].id}?include_reference=true")
    assert response.status_code == 200
    assert response.headers["x-tckdb-record-tier"] == "reference"


@pytest.mark.parametrize(("kind", "path"), KINDS)
def test_a_legacy_detail_of_a_scientific_record_has_no_tier_header(client, db_session, kind, path):
    world = build_reference_world(db_session)
    response = client.get(f"/api/v1/{path}/{world.records[f'{kind}_s'].id}")
    assert response.status_code == 200
    assert "x-tckdb-record-tier" not in response.headers


@pytest.mark.parametrize("profile", ["exploratory", "curated"])
@pytest.mark.parametrize("switch", ["", "&include_reference=true"])
@pytest.mark.parametrize("path", ["thermo", "kinetics", "statmech", "transport", "networks/{network}/solves"])
def test_a_legacy_detail_of_an_id_that_names_nothing_is_not_found(client, db_session, path, switch, profile):
    """Kills: deciding reference tier for an id with no row (a missing review row reads as reference tier)."""
    world = build_reference_world(db_session)
    url = path.format(network=world.extra["network"].id)
    response = client.get(f"/api/v1/{url}/99999999?profile={profile}{switch}")
    assert response.status_code == 404
    assert response.json()["code"] == "resource_not_found"


@pytest.mark.parametrize(("kind", "path"), KINDS)
def test_a_withheld_reference_record_keeps_the_generic_404_under_curated(client, db_session, kind, path):
    """The withheld set has priority: a rejected reference record is not said to exist, with or without the switch."""
    world = build_reference_world(db_session)
    row = world.records[f"{kind}_r"]
    record_type = {"thm": "thermo", "kin": "kinetics", "sm": "statmech", "trn": "transport"}[kind]
    set_review(
        db_session, record_type=SubmissionRecordType(record_type), record_id=row.id, status=RecordReviewStatus.rejected
    )
    missing = client.get(f"/api/v1/{path}/99999999?profile=curated").json()
    for switch in ("", "&include_reference=true"):
        response = client.get(f"/api/v1/{path}/{row.id}?profile=curated{switch}")
        assert response.status_code == 404
        assert response.json()["code"] == missing["code"] != "record_is_reference_tier"


def test_a_legacy_network_solve_list_and_detail(client, db_session):
    world = build_reference_world(db_session)
    network = world.extra["network"]
    listed = {row["id"] for row in client.get(f"/api/v1/networks/{network.id}/solves").json()}
    assert world.records["nsolve_s"].id in listed
    assert world.records["nsolve_r"].id not in listed
    gone = client.get(f"/api/v1/networks/{network.id}/solves/{world.records['nsolve_r'].id}")
    assert gone.status_code == 404
    assert gone.json()["code"] == "record_is_reference_tier"


def test_a_fit_of_a_reference_solve_is_not_listed_under_its_channel(client, db_session):
    """A network kinetics fit is judged by its solve."""
    world = build_reference_world(db_session)
    channel = world.extra["channel"]
    body = client.get(f"/api/v1/networks/{channel.network_id}/channels/{channel.id}/kinetics").json()
    solves = {row["solve_id"] for row in body}
    assert world.records["nsolve_s"].id in solves
    assert world.records["nsolve_r"].id not in solves


def test_a_legacy_answer_that_returns_a_reference_record_fails_closed(db_session):
    """Kills: removing the boundary check in the legacy response walk."""
    import dataclasses

    from app.api.routes import _legacy_reads
    from app.schemas.entities.thermo import ThermoRead
    from app.services.scientific_read import ref_guard
    from app.services.scientific_read.profile import (
        EXPLORATORY,
        reset_current_read_profile,
        set_current_read_profile,
    )
    from app.services.scientific_read.ref_guard import ReferenceSubjectShown

    world = build_reference_world(db_session)
    profile_token = set_current_read_profile(dataclasses.replace(EXPLORATORY, reference_wall=True))
    context_token = ref_guard.set_ref_guard_context(
        ref_guard.RefGuardContext(session=db_session, route_path="/api/v1/thermo")
    )
    try:
        _legacy_reads._refuse_reference_subjects(db_session, [ThermoRead.model_validate(world.records["thm_s"])])
        with pytest.raises(ReferenceSubjectShown):
            _legacy_reads._refuse_reference_subjects(db_session, [ThermoRead.model_validate(world.records["thm_r"])])
    finally:
        ref_guard.reset_ref_guard_context(context_token)
        reset_current_read_profile(profile_token)


def test_a_legacy_reference_list_that_holds_a_scientific_row_fails_closed(db_session):
    """Kills: removing the reverse check from the legacy response walk."""
    import dataclasses

    from app.api.routes import _legacy_reads
    from app.schemas.entities.thermo import ThermoRead
    from app.services.scientific_read import ref_guard
    from app.services.scientific_read.profile import EXPLORATORY, reset_current_read_profile, set_current_read_profile
    from app.services.scientific_read.ref_guard import ScientificSubjectInReferenceList

    world = build_reference_world(db_session)
    profile_token = set_current_read_profile(dataclasses.replace(EXPLORATORY, reference_wall=True, include_reference=True))
    context_token = ref_guard.set_ref_guard_context(
        ref_guard.RefGuardContext(session=db_session, route_path="/api/v1/thermo")
    )
    try:
        page = _legacy_reads.entity_page([], total=0, skip=0, limit=50)
        page.reference_items = [ThermoRead.model_validate(world.records["thm_r"])]
        _legacy_reads._refuse_reference_subjects(db_session, page)
        page.reference_items = [ThermoRead.model_validate(world.records["thm_s"])]
        with pytest.raises(ScientificSubjectInReferenceList):
            _legacy_reads._refuse_reference_subjects(db_session, page)
    finally:
        ref_guard.reset_ref_guard_context(context_token)
        reset_current_read_profile(profile_token)
