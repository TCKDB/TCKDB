"""``search_networks`` and ``browse_networks`` send the surface key and the well species entry."""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlsplit

import httpx

from conftest import make_client

_ENVELOPE = {"records": [], "pagination": {"offset": 0, "limit": 50, "returned": 0, "total": 0}}


def _capture():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_ENVELOPE)

    return handler, seen


def test_search_networks_posts_both_filters() -> None:
    handler, seen = _capture()
    client, _ = make_client(handler)

    client.search_networks(surface_key="CHO2.q-1", well_species_entry_ref="spe_a")

    body = json.loads(seen[0].content)
    assert seen[0].url.path.endswith("/scientific/networks/search")
    assert body["surface_key"] == "CHO2.q-1"
    assert body["well_species_entry_ref"] == "spe_a"


def test_browse_networks_sends_both_filters_in_the_query_string() -> None:
    handler, seen = _capture()
    client, _ = make_client(handler)

    client.browse_networks(surface_key="CHO2.q-1", well_species_entry_ref="spe_a")

    query = parse_qs(urlsplit(str(seen[0].url)).query)
    assert seen[0].url.path.endswith("/scientific/networks/browse")
    assert query == {"surface_key": ["CHO2.q-1"], "well_species_entry_ref": ["spe_a"]}


def test_an_empty_surface_key_is_sent_so_the_server_refuses_it() -> None:
    handler, seen = _capture()
    client, _ = make_client(handler)

    client.search_networks(surface_key="")
    client.browse_networks(surface_key="")

    assert json.loads(seen[0].content)["surface_key"] == ""
    assert parse_qs(urlsplit(str(seen[1].url)).query, keep_blank_values=True) == {"surface_key": [""]}
