"""API tests never reach Crossref or an ISBN provider (the autouse stub in ``tests/api/conftest.py``)."""

from __future__ import annotations

from app.services import literature_metadata


def test_a_doi_or_isbn_lookup_finds_nothing_without_a_network_call(monkeypatch):
    def _network(*args, **kwargs):
        raise AssertionError("an API test reached the network for literature metadata")

    monkeypatch.setattr("requests.get", _network)
    assert literature_metadata.fetch_doi_metadata("10.1000/xyz123") is None
    assert literature_metadata.fetch_isbn_metadata("9780306406157") is None


def test_the_stub_replaces_the_uncached_fetchers_the_cache_calls():
    assert literature_metadata._fetch_doi_metadata_uncached("10.1000/xyz123") is None
    assert literature_metadata._fetch_isbn_metadata_uncached("9780306406157") is None
