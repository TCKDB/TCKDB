"""The review badge's ``rests_on`` block, typed from the OpenAPI golden."""

from __future__ import annotations

from typing import Literal, get_args, get_type_hints

import pytest
import tckdb_client
from tckdb_client import scientific_types
from tckdb_client._parity import find_openapi_golden, load_openapi

#: Keys the client types that an older server's golden does not declare yet.
_PINNED_EXTRAS = {"RestsOn": {"withdrawn_roots"}, "RestsOnCounts": set(), "RecordReviewBadge": set()}
_SCHEMAS = {"RestsOn": "RestsOn", "RestsOnCounts": "RestsOnCounts", "RecordReviewBadge": "RecordReviewBadge"}


def _golden(name: str) -> set[str]:
    path = find_openapi_golden()
    assert path is not None, "the OpenAPI golden was not found; this test must not pass vacuously"
    return set(load_openapi(path)["components"]["schemas"][name]["properties"])


@pytest.mark.parametrize("alias", sorted(_SCHEMAS))
def test_a_badge_type_holds_the_golden_keys_and_only_the_pinned_extras(alias):
    hints = set(get_type_hints(getattr(scientific_types, alias)))
    golden = _golden(_SCHEMAS[alias])
    assert golden <= hints
    assert hints - golden <= _PINNED_EXTRAS[alias]


def test_rests_on_names_the_withdrawing_roots():
    hints = get_type_hints(scientific_types.RestsOn)
    assert "withdrawn_roots" in hints
    root = get_type_hints(scientific_types.WithdrawnRoot)
    assert set(root) == {"ref", "kind", "status"}
    assert set(get_args(root["status"])) == {"rejected", "deprecated"}
    assert get_type_hints(scientific_types.RecordReviewBadge)["rests_on"] is not None


def test_the_badge_types_are_exported():
    for name in ("RestsOn", "RestsOnCounts", "WithdrawnRoot", "RecordReviewBadge"):
        assert name in tckdb_client.__all__
        assert getattr(tckdb_client, name) is getattr(scientific_types, name)


def test_status_is_a_literal():
    assert get_type_hints(scientific_types.WithdrawnRoot)["status"] == Literal["rejected", "deprecated"]
