"""The boundary guard holds both ways: a reference subject in ``records`` and a scientific subject in ``reference_records``
each fail the request."""

from __future__ import annotations

import dataclasses

import pytest

from app.services.scientific_read import ref_guard
from app.services.scientific_read.profile import (
    EXPLORATORY,
    reset_current_read_profile,
    set_current_read_profile,
)
from app.services.scientific_read.thermo_search import search_thermo
from tests.services.scientific_read._reference_world import build_reference_world

BASE = "/api/v1/scientific"


@pytest.fixture
def wall(db_session):
    """A read request's context: the wall on, the switch on, the guard's session set."""
    profile = dataclasses.replace(EXPLORATORY, reference_wall=True, include_reference=True)
    profile_token = set_current_read_profile(profile)
    guard_token = ref_guard.set_ref_guard_context(
        ref_guard.RefGuardContext(session=db_session, route_path=f"{BASE}/thermo/search")
    )
    try:
        yield profile
    finally:
        ref_guard.reset_ref_guard_context(guard_token)
        reset_current_read_profile(profile_token)


def _search(db_session, world):
    from app.schemas.reads.scientific_thermo_search import ThermoSearchRequest

    return search_thermo(db_session, ThermoSearchRequest(species_entry_ref=world.extra["species_entry"].public_ref))


def test_a_scientific_subject_in_reference_records_fails_closed(db_session, wall):
    """Kills: removing the reverse guard (a scientific record served inside the reference block)."""
    world = build_reference_world(db_session)
    payload = _search(db_session, world)
    assert [r.thermo.thermo_ref for r in payload.records] == [world.ref("thm_s")]
    payload.reference_records = list(payload.records)
    payload.records = []
    with pytest.raises(ref_guard.ScientificSubjectInReferenceList):
        ref_guard.withhold_in_model(db_session, payload, profile=wall)


def test_a_reference_subject_in_records_still_fails_closed(db_session, wall):
    world = build_reference_world(db_session)
    payload = _search(db_session, world)
    reference_item = payload.records[0].model_copy(deep=True)
    reference_item.thermo.thermo_ref = world.ref("thm_r")
    payload.records = [reference_item]
    with pytest.raises(ref_guard.ReferenceSubjectShown):
        ref_guard.withhold_in_model(db_session, payload, profile=wall)


def test_a_reference_subject_in_reference_records_is_fine(db_session, wall):
    """The control: the reference record in the reference block passes, and keeps its own ref."""
    world = build_reference_world(db_session)
    payload = _search(db_session, world)
    reference_item = payload.records[0].model_copy(deep=True)
    reference_item.thermo.thermo_ref = world.ref("thm_r")
    payload.reference_records = [reference_item]
    ref_guard.withhold_in_model(db_session, payload, profile=wall)
    assert payload.reference_records[0].thermo.thermo_ref == world.ref("thm_r")


@pytest.fixture
def forgetful_reference_list(monkeypatch):
    """The reference list that puts the scientific records in the reference block."""
    from app.api.routes.scientific import thermo

    def attach(payload, *args, **kwargs):
        payload.reference_records = list(payload.records)
        payload.reference_pagination = payload.pagination
        payload.records = []
        return payload

    monkeypatch.setattr(thermo, "attach_reference_list", attach)


def test_a_route_that_lists_a_scientific_record_as_reference_is_a_500(client, db_session, forgetful_reference_list):
    world = build_reference_world(db_session)
    entry = world.extra["species_entry"]
    with pytest.raises(ref_guard.ScientificSubjectInReferenceList):
        client.get(f"{BASE}/species-entries/{entry.public_ref}/thermo?include_reference=true")
