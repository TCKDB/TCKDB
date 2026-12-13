"""Fixtures shared by the API tests that are not in the root conftest."""

from __future__ import annotations

import pytest

# The kinetics selection tests' one reaction entry (H + CH4 -> H2 + CH3), re-exported for the API tests.
from tests.services.kinetics_selection.conftest import world

__all__ = ["backed_deposits", "world"]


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


# Fixtures for the account-request and invite tests.
from tests.api._registration_support import admin, anon, app, group_ref
