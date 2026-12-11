"""The reference list is paged on its own parameters, and the client can walk it past its first page.

Which routes page their reference list is read from the OpenAPI golden: a route that gains ``reference_offset`` without
a client argument fails here.
"""

from __future__ import annotations

import inspect

import httpx
import pytest
from conftest import make_client
from tckdb_client import TCKDBClient
from tckdb_client.errors import TCKDBPaginationError
from test_reference_tier import _OK_BODY, SPE, SWITCH, _drive, _golden, _query, _switch_entries

PAGING = ("reference_offset", "reference_limit", "reference_cursor")


def _paged_entries() -> list:
    spec = _golden()
    return [
        e
        for e in _switch_entries()
        if "reference_offset" in {p["name"] for p in spec["paths"][e.path][e.method.lower()].get("parameters", [])}
    ]


def _paged_methods() -> list[str]:
    return sorted({e.client_method for e in _paged_entries() if e.client_method})


def _paged_iterators() -> list[str]:
    return sorted({e.iterator for e in _paged_entries() if e.iterator})


def _plain_iterators() -> list[str]:
    paged = set(_paged_iterators())
    return sorted({e.iterator for e in _switch_entries() if e.iterator} - paged)


def test_there_are_paged_routes_to_check():
    """Kills: a sweep that passes because the golden gave it no paged route."""
    assert len(_paged_methods()) >= 15
    assert len(_paged_iterators()) >= 12
    assert len(_plain_iterators()) >= 8


# ---------------------------------------------------------------------------
# The arguments
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", _paged_methods())
def test_a_method_over_a_paged_route_takes_the_three_paging_arguments(name):
    """Kills: a method that lists reference records and gives no way to ask for the second page."""
    parameters = inspect.signature(getattr(TCKDBClient, name)).parameters
    for argument in PAGING:
        assert argument in parameters, f"{name} has no {argument} argument"
        assert parameters[argument].default is None


@pytest.mark.parametrize("name", _paged_methods())
def test_the_paging_arguments_are_sent_only_when_set(name):
    """Kills: sending a paging parameter nobody asked for, or dropping one that was set."""
    assert all(not set(PAGING) & set(_query(r)) for r in _drive(name, include_reference=True)), name
    sent = _query(_drive(name, include_reference=True, reference_offset=50, reference_limit=10)[-1])
    assert sent["reference_offset"] == ["50"] and sent["reference_limit"] == ["10"]
    assert "reference_cursor" not in sent
    cursor = _query(_drive(name, include_reference=True, reference_cursor="tok")[-1])
    assert cursor["reference_cursor"] == ["tok"] and "reference_offset" not in cursor


# ---------------------------------------------------------------------------
# A server that pages its reference list
# ---------------------------------------------------------------------------


def _reference_server(
    total: int,
    *,
    key: str = "reference_records",
    ref: str = "thermo_ref",
    prefix: str = "thm",
    repeat_cursor: bool = False,
    max_calls: int = 40,
):
    """A mock server holding ``total`` reference records, paged by offset or by the cursor it issued."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert len(seen) <= max_calls, "the walk did not stop: a check that should have ended it is missing"
        query = dict(request.url.params)
        if query.get(SWITCH) != "true":
            return httpx.Response(422, json={"code": "reference_paging_requires_include_reference", "detail": "x"})
        limit = int(query.get("reference_limit", 50))
        cursor = query.get("reference_cursor")
        offset = int(cursor.split(":")[1]) if cursor else int(query.get("reference_offset", 0))
        items = [{ref: f"{prefix}_{i}"} for i in range(offset, min(offset + limit, total))]
        following = offset + limit
        token = None if following >= total else ("c:0" if repeat_cursor else f"c:{following}")
        body = {
            **_OK_BODY,
            key: items,
            "reference_pagination": {
                "offset": offset,
                "limit": limit,
                "returned": len(items),
                "total": total,
                "next_cursor": token,
            },
        }
        return httpx.Response(200, json=body)

    return seen, handler


def test_paging_past_the_first_page_reaches_record_51_through_a_typed_method():
    """Kills: a typed method that lists reference records and cannot reach any past the first 50."""
    seen, handler = _reference_server(120)
    client, _ = make_client(handler)
    first = client.search_thermo(species_entry_ref=SPE, include_reference=True)
    assert [r["thermo_ref"] for r in first["reference_records"]][-1] == "thm_49"
    second = client.search_thermo(species_entry_ref=SPE, include_reference=True, reference_offset=50)
    assert second["reference_records"][0]["thermo_ref"] == "thm_50"
    third = client.search_thermo(
        species_entry_ref=SPE, include_reference=True, reference_cursor=second["reference_pagination"]["next_cursor"]
    )
    assert third["reference_records"][0]["thermo_ref"] == "thm_100"
    assert _query(seen[-1])["reference_cursor"] == ["c:100"]


def test_the_reference_iterator_walks_the_cursor_to_the_last_record():
    """Kills: an iterator that stops after the first page of the reference list, or yields the main list."""
    seen, handler = _reference_server(120)
    client, _ = make_client(handler)
    found = [r["thermo_ref"] for r in client.iter_thermo(species_entry_ref=SPE, reference=True)]
    assert found == [f"thm_{i}" for i in range(120)]
    assert [_query(r).get("reference_cursor") for r in seen] == [None, ["c:50"], ["c:100"]]
    assert all(_query(r)[SWITCH] == ["true"] for r in seen)
    assert all("reference_offset" not in _query(r) for r in seen)


def test_the_reference_iterator_passes_the_page_size_and_a_starting_offset():
    """Kills: dropping ``reference_limit``, or ignoring the offset the caller started at."""
    seen, handler = _reference_server(120)
    client, _ = make_client(handler)
    found = [r["thermo_ref"] for r in client.iter_thermo(reference=True, reference_offset=50, reference_limit=25)]
    assert found == [f"thm_{i}" for i in range(50, 120)]
    assert _query(seen[0])["reference_offset"] == ["50"]
    assert all(_query(r)["reference_limit"] == ["25"] for r in seen)
    assert all("reference_offset" not in _query(r) for r in seen[1:])


def test_an_entry_list_iterates_reference_entries():
    """Kills: the iterator looking for ``reference_records`` on a species search that serves ``reference_entries``."""
    _, handler = _reference_server(3, key="reference_entries", ref="spc_ref", prefix="spc")
    client, _ = make_client(handler)
    assert [r["spc_ref"] for r in client.iter_species(reference=True)] == ["spc_0", "spc_1", "spc_2"]


def test_the_default_iterator_still_yields_records_and_sends_no_switch():
    """Kills: an iterator that asks for the reference list nobody wanted."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_OK_BODY)

    client, _ = make_client(handler)
    assert list(client.iter_thermo()) == [] and list(client.iter_thermo(reference=False)) == []
    assert seen and all(SWITCH not in _query(r) and not set(PAGING) & set(_query(r)) for r in seen)


def test_a_repeated_cursor_is_refused_not_looped():
    """Kills: a reference walk that loops on a server that repeats a cursor (the stub fails after 40 calls, not hangs)."""
    seen, handler = _reference_server(500, repeat_cursor=True, max_calls=40)
    client, _ = make_client(handler)
    with pytest.raises(TCKDBPaginationError):
        list(client.iter_thermo(reference=True))
    assert len(seen) <= 3


def _scripted(*pages: dict):
    """A mock server that answers each request with the next scripted reference page, and fails when they run out."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert len(seen) <= len(pages), "the walk asked for more pages than the script has"
        return httpx.Response(200, json=pages[len(seen) - 1])

    return seen, handler


def _page(items: list, *, returned: int | None = None, **paging) -> dict:
    block = {"offset": 0, "limit": 50, "returned": len(items) if returned is None else returned, "total": 9}
    return {**_OK_BODY, "reference_records": items, "reference_pagination": {**block, **paging}}


def test_a_resumed_cursor_the_server_echoes_is_caught_at_once():
    """Kills: a walk resumed from a cursor that does not remember it, so an echoed cursor costs another request."""
    seen, handler = _scripted(_page([{"thermo_ref": "a"}], next_cursor="c:50"), _page([{"thermo_ref": "b"}], next_cursor=None))
    client, _ = make_client(handler)
    with pytest.raises(TCKDBPaginationError):
        list(client.iter_thermo(reference=True, reference_cursor="c:50"))
    assert len(seen) == 1


def test_an_empty_page_that_promises_more_is_refused_even_when_its_cursor_is_new():
    """Kills: dropping the empty-page check (a repeated cursor would still stop a stub that always answers alike)."""
    _, handler = _scripted(_page([], next_cursor="c:never-seen"), _page([], next_cursor=None))
    client, _ = make_client(handler)
    with pytest.raises(TCKDBPaginationError):
        list(client.iter_thermo(reference=True))


def test_a_paging_block_without_next_cursor_is_refused():
    """Kills: reading a block with no ``next_cursor`` key as the last page, which hands back a truncated list."""
    page = _page([{"thermo_ref": "a"}])
    assert "next_cursor" not in page["reference_pagination"]
    _, handler = _scripted(page)
    client, _ = make_client(handler)
    with pytest.raises(TCKDBPaginationError):
        list(client.iter_thermo(reference=True))


def test_a_returned_count_that_disagrees_with_the_list_is_refused():
    """Kills: dropping the ``returned`` check, so a page that lost items on the way is accepted."""
    _, handler = _scripted(_page([{"thermo_ref": "a"}], returned=3, next_cursor=None))
    client, _ = make_client(handler)
    with pytest.raises(TCKDBPaginationError):
        list(client.iter_thermo(reference=True))


@pytest.mark.parametrize("body", [_OK_BODY, {**_OK_BODY, "reference_records": [{"a": 1}]}], ids=["no list", "no paging block"])
def test_a_page_with_no_reference_list_or_paging_block_is_refused(body):
    """Kills: silently reading a server that predates the reference list as an empty reference list."""
    client, _ = make_client(lambda request: httpx.Response(200, json=body))
    with pytest.raises(TCKDBPaginationError):
        list(client.iter_thermo(reference=True))


# ---------------------------------------------------------------------------
# The iterators' signatures
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", _paged_iterators())
def test_an_iterator_over_a_paged_route_takes_reference(name):
    """Kills: a reference list the iterator style cannot reach."""
    parameter = inspect.signature(getattr(TCKDBClient, name)).parameters.get("reference")
    assert parameter is not None, f"{name} has no reference argument"
    assert parameter.default is False and "bool" in str(parameter.annotation)


@pytest.mark.parametrize("name", sorted({*_paged_iterators(), *_plain_iterators()}))
def test_no_iterator_takes_the_switch_itself(name):
    """Kills: an iterator that costs a second query for a switch that adds nothing to what it yields."""
    assert SWITCH not in inspect.signature(getattr(TCKDBClient, name)).parameters


@pytest.mark.parametrize("name", _plain_iterators())
def test_an_iterator_over_a_route_with_no_reference_list_refuses_reference(name):
    """Kills: ``reference=True`` reaching the server as an unknown filter on a route that lists no reference record."""
    client, _ = make_client(lambda request: httpx.Response(200, json=_OK_BODY))
    required = {"literature_ref_or_id": "lit_x"} if name == "iter_literature_records" else {}
    assert SWITCH not in inspect.signature(getattr(TCKDBClient, name)).parameters
    with pytest.raises(TypeError):
        getattr(client, name)(**required, reference=True)


@pytest.mark.parametrize("name", sorted({*_paged_iterators(), *_plain_iterators()}))
def test_an_iterator_refuses_the_switch_passed_through_its_filters(name):
    """Kills: ``include_reference=True`` slipping through ``**parameters`` into a records-only walk."""
    client, _ = make_client(lambda request: httpx.Response(200, json=_OK_BODY))
    required = {"literature_ref_or_id": "lit_x"} if name == "iter_literature_records" else {}
    with pytest.raises(TypeError):
        getattr(client, name)(**required, include_reference=True)
