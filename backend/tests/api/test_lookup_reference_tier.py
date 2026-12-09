"""The lookup routes list no reference-tier record and fail closed if a query forgets to."""

from __future__ import annotations

import pytest

from app.api.routes import lookup
from app.services.scientific_read.ref_guard import ReferenceSubjectShown
from tests.services.scientific_read._reference_world import build_reference_world

KINDS = [("thm", "thermo"), ("sm", "statmech"), ("trn", "transport")]


@pytest.mark.parametrize(("kind", "path"), KINDS)
def test_a_lookup_lists_scientific_records_only(client, db_session, kind, path):
    world = build_reference_world(db_session)
    entry = world.extra["species_entry"]
    body = client.get(f"/api/v1/lookup/{path}?species_entry_id={entry.id}").json()
    ids = {item["id"] for item in body["results"] if item["resource_type"] == path}
    assert world.records[f"{kind}_s"].id in ids
    assert world.records[f"{kind}_r"].id not in ids


def test_a_lookup_that_returns_a_reference_record_fails_closed(db_session):
    """Kills: removing the boundary check in the lookup response builder."""
    import dataclasses

    from app.services.scientific_read import ref_guard
    from app.services.scientific_read.profile import (
        EXPLORATORY,
        reset_current_read_profile,
        set_current_read_profile,
    )

    world = build_reference_world(db_session)
    profile_token = set_current_read_profile(dataclasses.replace(EXPLORATORY, reference_wall=True))
    context_token = ref_guard.set_ref_guard_context(
        ref_guard.RefGuardContext(session=db_session, route_path="/api/v1/lookup/thermo")
    )
    try:
        shown = lookup.LookupResultItem(
            resource_type="thermo", id=world.records["thm_s"].id, links=lookup.ResourceLink(self="x"), summary={}
        )
        lookup._refuse_reference_results([shown])
        leaked = lookup.LookupResultItem(
            resource_type="thermo", id=world.records["thm_r"].id, links=lookup.ResourceLink(self="x"), summary={}
        )
        with pytest.raises(ReferenceSubjectShown):
            lookup._refuse_reference_results([leaked])
    finally:
        ref_guard.reset_ref_guard_context(context_token)
        reset_current_read_profile(profile_token)
