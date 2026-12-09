"""A read that forgets the wall fails the request; it does not leak a reference-tier record."""

from __future__ import annotations

import pytest

from app.services.scientific_read import ref_guard
from tests.services.scientific_read._reference_world import build_reference_world

BASE = "/api/v1/scientific"


@pytest.fixture
def forgetful_statmech_search(monkeypatch):
    """The statmech search with the wall's filter taken out of its row loop."""
    from app.services.scientific_read import statmech_search

    monkeypatch.setattr(statmech_search, "shown_in_list", lambda badge, visible, record_type: badge.status in visible)


def test_a_search_that_lists_a_reference_record_is_a_500_not_a_leak(client, db_session, forgetful_statmech_search):
    """Kills: removing the fail-closed boundary guard."""
    world = build_reference_world(db_session)
    entry = world.extra["species_entry"]
    with pytest.raises(ref_guard.ReferenceSubjectShown):
        client.get(f"{BASE}/statmech/search?species_entry_ref={entry.public_ref}")


def test_the_same_search_without_the_fault_is_clean(client, db_session):
    world = build_reference_world(db_session)
    entry = world.extra["species_entry"]
    response = client.get(f"{BASE}/statmech/search?species_entry_ref={entry.public_ref}")
    assert response.status_code == 200
    assert world.ref("sm_r") not in response.text
