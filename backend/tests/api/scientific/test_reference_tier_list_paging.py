"""``reference_records`` pages on its own parameters, without moving ``records``."""

from __future__ import annotations

import pytest

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from tests.api.scientific._reference_routes import BASE
from tests.services.scientific_read._factories import (
    make_species,
    make_species_entry,
    make_thermo_scalar,
    next_inchi_key,
    set_review,
)


def _entry_with(session, *, reference: int, scientific: int):
    entry = make_species_entry(session, make_species(session, inchi_key=next_inchi_key("RPG")))
    refs = {"reference": [], "scientific": []}
    for _ in range(reference):
        refs["reference"].append(make_thermo_scalar(session, species_entry=entry, backed=False, h298_kj_mol=-1.0 - _))
    for _ in range(scientific):
        refs["scientific"].append(make_thermo_scalar(session, species_entry=entry, backed=True))
    session.flush()
    return entry, refs


def _refs(items: list[dict]) -> list[str]:
    return [item["thermo_ref"] for item in items]


@pytest.mark.parametrize("mode", ["cursor", "offset"])
def test_reference_records_page_across_a_boundary_independently_of_records(client, db_session, mode):
    """Kills: a reference list that repeats or skips a record at a page boundary, or that moves ``records``."""
    entry, rows = _entry_with(db_session, reference=3, scientific=2)
    url = f"{BASE}/species-entries/{entry.public_ref}/thermo"
    first = client.get(url, params={"include_reference": "true", "reference_limit": 2, "limit": 1}).json()
    assert first["reference_pagination"]["total"] == 3
    assert first["reference_pagination"]["returned"] == 2
    assert first["reference_pagination"]["limit"] == 2
    assert first["reference_pagination"]["next_cursor"] is not None
    seen = _refs(first["reference_records"])
    pages = [first]
    if mode == "cursor":
        follow = {"reference_cursor": first["reference_pagination"]["next_cursor"]}
    else:
        follow = {"reference_offset": 2}
    second = client.get(
        url, params={"include_reference": "true", "reference_limit": 2, "limit": 1, **follow}
    ).json()
    pages.append(second)
    seen += _refs(second["reference_records"])
    expected = {row.public_ref for row in rows["reference"]}
    assert sorted(seen) == sorted(expected) and len(seen) == 3
    assert second["reference_pagination"]["next_cursor"] is None
    assert second["reference_pagination"]["mode"] == mode
    # The records are the same bytes on every reference page.
    assert pages[0]["records"] == pages[1]["records"]
    assert pages[0]["pagination"] == pages[1]["pagination"]


def test_reference_pagination_defaults_and_its_own_total(client, db_session):
    entry, _rows = _entry_with(db_session, reference=2, scientific=1)
    body = client.get(f"{BASE}/species-entries/{entry.public_ref}/thermo", params={"include_reference": "true"}).json()
    assert body["reference_pagination"] == {
        "offset": 0, "limit": 50, "returned": 2, "total": 2, "mode": "offset", "next_cursor": None,
    }
    assert body["pagination"]["total"] == 1


def test_the_reference_order_is_the_routes_own_order_and_stable(client, db_session):
    """Kills: an unstable or interleaved order: two reads of the same list agree, and no scientific record is in it."""
    entry, rows = _entry_with(db_session, reference=3, scientific=2)
    url = f"{BASE}/species-entries/{entry.public_ref}/thermo"
    one = client.get(url, params={"include_reference": "true"}).json()
    two = client.get(url, params={"include_reference": "true"}).json()
    assert _refs(one["reference_records"]) == _refs(two["reference_records"])
    assert not {r.public_ref for r in rows["scientific"]} & set(_refs(one["reference_records"]))


def test_a_reference_cursor_is_bound_to_the_reference_list(client, db_session):
    """A cursor of one list is refused by the other, in both directions."""
    entry, _rows = _entry_with(db_session, reference=3, scientific=3)
    url = f"{BASE}/species-entries/{entry.public_ref}/thermo"
    body = client.get(url, params={"include_reference": "true", "limit": 1, "reference_limit": 1}).json()
    reference_cursor, record_cursor = body["reference_pagination"]["next_cursor"], body["next_cursor"]
    assert reference_cursor and record_cursor and reference_cursor != record_cursor
    as_record = client.get(url, params={"include_reference": "true", "cursor": reference_cursor})
    assert as_record.status_code == 422 and "cursor_query_mismatch" in as_record.text
    as_reference = client.get(url, params={"include_reference": "true", "reference_cursor": record_cursor})
    assert as_reference.status_code == 422 and "cursor_query_mismatch" in as_reference.text


def test_a_records_cursor_is_unchanged_by_the_reference_list(client, db_session):
    """Kills: a records cursor that stops working, or changes, because the request also asked for the reference list."""
    entry, rows = _entry_with(db_session, reference=2, scientific=3)
    url = f"{BASE}/species-entries/{entry.public_ref}/thermo"
    plain = client.get(url, params={"limit": 2}).json()
    both = client.get(url, params={"limit": 2, "include_reference": "true"}).json()
    assert plain["next_cursor"] is not None and both["next_cursor"] is not None
    assert plain["records"] == both["records"]
    follow = client.get(url, params={"limit": 2, "cursor": plain["next_cursor"], "include_reference": "true"})
    assert follow.status_code == 200, follow.text
    assert len(follow.json()["records"]) == 1


@pytest.mark.parametrize(
    "params",
    [{"reference_offset": 1}, {"reference_limit": 5}, {"reference_cursor": "abc"}],
    ids=["offset", "limit", "cursor"],
)
def test_reference_paging_needs_the_switch(client, db_session, params):
    """Kills: reference paging parameters that are accepted and ignored without the switch."""
    entry, _rows = _entry_with(db_session, reference=1, scientific=1)
    response = client.get(f"{BASE}/species-entries/{entry.public_ref}/thermo", params=params)
    assert response.status_code == 422, response.text
    assert "reference_paging_requires_include_reference" in response.text


def test_a_reference_cursor_with_an_offset_is_refused(client, db_session):
    entry, _rows = _entry_with(db_session, reference=3, scientific=1)
    url = f"{BASE}/species-entries/{entry.public_ref}/thermo"
    cursor = client.get(url, params={"include_reference": "true", "reference_limit": 1}).json()["reference_pagination"]["next_cursor"]
    response = client.get(url, params={"include_reference": "true", "reference_cursor": cursor, "reference_offset": 1})
    assert response.status_code == 422 and "cursor_offset_conflict" in response.text


def test_reference_paging_is_declared_on_a_post_search_too(client, db_session):
    entry, rows = _entry_with(db_session, reference=3, scientific=1)
    response = client.post(
        f"{BASE}/thermo/search",
        params={"include_reference": "true", "reference_limit": 2},
        json={"species_entry_ref": entry.public_ref},
    )
    assert response.status_code == 200, response.text
    assert response.json()["reference_pagination"]["returned"] == 2


def test_a_hidden_status_does_not_enter_the_reference_total(client, db_session):
    entry, rows = _entry_with(db_session, reference=2, scientific=0)
    set_review(
        db_session,
        record_type=SubmissionRecordType.thermo,
        record_id=rows["reference"][0].id,
        status=RecordReviewStatus.rejected,
    )
    body = client.get(f"{BASE}/species-entries/{entry.public_ref}/thermo", params={"include_reference": "true"}).json()
    assert body["reference_pagination"]["total"] == 1
    assert body["request"]["reference_tier"]["not_shown"] == 1
