from __future__ import annotations

import pytest

from tests.services.network_selection._world import build_world


@pytest.fixture
def world(db_session):
    return build_world(db_session)


@pytest.fixture(autouse=True)
def _scientific_records(stamped_scientific):
    """The selection tests build records without calculations behind them; store them as scientific so the wall keeps them."""
    yield
