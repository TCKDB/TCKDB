"""Fixtures shared by the API tests that are not in the root conftest."""

from __future__ import annotations

import pytest

from app.services import literature_metadata

# The kinetics selection tests' one reaction entry (H + CH4 -> H2 + CH3), re-exported for the API tests.
from tests.services.kinetics_selection.conftest import world

__all__ = ["backed_deposits", "no_crossref_lookup", "world"]


@pytest.fixture(autouse=True)
def no_crossref_lookup(monkeypatch):
    """No API test reaches Crossref or an ISBN provider; a lookup finds nothing.

    A live lookup is a network call whose answer varies: a timeout on one request and a success on the next gave the
    same payload two different warning lists. The stub replaces the uncached fetchers, because the resolvers import the
    public ones by name and the cache sits in between. A test that needs a title patches the fetcher itself, as the
    bundle tests do.
    """
    monkeypatch.setattr(literature_metadata, "_fetch_doi_metadata_uncached", lambda doi: None)
    monkeypatch.setattr(literature_metadata, "_fetch_isbn_metadata_uncached", lambda isbn: None)
    literature_metadata.clear_metadata_cache()
    yield
    literature_metadata.clear_metadata_cache()


@pytest.fixture
def backed_deposits(client, db_session):
    """Make every deposit calculation-backed before a read, as a scientific deposit is.

    A deposit with no output files is reference tier and a read leaves it out. A test about something other than the
    tier uses this so its reads still find what it deposited. A test of the tier itself does not.
    """
    from tests.services.scientific_read._backing import back_deposited_records

    original = client.request

    def request(method, url, *args, **kwargs):
        if str(method).upper() == "GET":
            back_deposited_records(db_session)
        return original(method, url, *args, **kwargs)

    client.request = request
    yield
    client.request = original

