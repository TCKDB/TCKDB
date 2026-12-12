"""The review badge's ``rests_on`` block, typed from the OpenAPI golden."""

from __future__ import annotations

from typing import Literal, get_args, get_type_hints

import httpx
import pytest
import tckdb_client
from conftest import make_client
from tckdb_client import scientific_types
from tckdb_client._parity import find_openapi_golden, load_openapi

_SCHEMAS = {
    "RestsOn": "RestsOn",
    "RestsOnCounts": "RestsOnCounts",
    "RecordReviewBadge": "RecordReviewBadge",
    "WithdrawnRoot": "WithdrawnRoot",
}


def _golden(name: str) -> set[str]:
    path = find_openapi_golden()
    assert path is not None, "the OpenAPI golden was not found; this test must not pass vacuously"
    return set(load_openapi(path)["components"]["schemas"][name]["properties"])


@pytest.mark.parametrize("alias", sorted(_SCHEMAS))
def test_a_badge_type_holds_exactly_the_golden_keys(alias):
    assert set(get_type_hints(getattr(scientific_types, alias))) == _golden(_SCHEMAS[alias])


def test_rests_on_names_the_withdrawing_roots():
    hints = get_type_hints(scientific_types.RestsOn)
    assert "withdrawn_roots" in hints
    root = get_type_hints(scientific_types.WithdrawnRoot)
    assert set(root) == {"ref", "kind", "status", "direct"}
    assert root["direct"] is bool
    assert set(get_args(root["status"])) == {"rejected", "deprecated"}
    assert get_type_hints(scientific_types.RecordReviewBadge)["rests_on"] is not None


def test_the_badge_types_are_exported():
    for name in ("RestsOn", "RestsOnCounts", "WithdrawnRoot", "RecordReviewBadge"):
        assert name in tckdb_client.__all__
        assert getattr(tckdb_client, name) is getattr(scientific_types, name)


def test_status_is_a_literal():
    assert get_type_hints(scientific_types.WithdrawnRoot)["status"] == Literal["rejected", "deprecated"]


def test_a_curated_detail_with_a_withdrawn_flag_carries_no_roots():
    """Kills: a client that reads an empty ``withdrawn_roots`` as "not withdrawn" or drops the key."""
    rests_on = {
        "required": {"approved": 0, "under_review": 0, "not_reviewed": 0, "rejected": None, "deprecated": None, "withheld": 1},
        "identities": {"approved": 0, "under_review": 0, "not_reviewed": 0, "rejected": None, "deprecated": None, "withheld": 0},
        "not_approved_required": 1,
        "sources_withdrawn": True,
        "withdrawn_roots": [],
    }
    body = {"review": {"status": "approved", "rests_on": rests_on}}
    client, recorder = make_client(lambda request: httpx.Response(200, json=body))

    got = client.get_species_thermo("spe_abc123def456", profile="curated")
    assert "profile=curated" in recorder.requests[0].url
    assert got["review"]["rests_on"]["sources_withdrawn"] is True
    assert got["review"]["rests_on"]["withdrawn_roots"] == []


def test_the_rests_on_docs_say_when_the_roots_are_empty_and_what_stands_does():
    doc = " ".join((scientific_types.RestsOn.__doc__ or "").split())
    assert "curated" in doc and "empty" in doc and "only" in doc
    assert "stands" in doc and "above" in doc
