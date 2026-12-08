"""The /api/v1 entity routes keep reference-tier records out of lists and detail reads."""

from __future__ import annotations

import pytest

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
def test_a_legacy_list_with_the_switch_still_omits_them(client, db_session, kind, path):
    world = build_reference_world(db_session)
    ids = {item["id"] for item in client.get(f"/api/v1/{path}?include_reference=true").json()["items"]}
    assert world.records[f"{kind}_r"].id not in ids


@pytest.mark.parametrize(("kind", "path"), KINDS)
def test_a_legacy_detail_of_a_reference_record_is_404_with_the_code(client, db_session, kind, path):
    world = build_reference_world(db_session)
    response = client.get(f"/api/v1/{path}/{world.records[f'{kind}_r'].id}")
    assert response.status_code == 404
    assert response.json()["code"] == "record_is_reference_tier"
    assert "x-tckdb-record-tier" not in response.headers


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
