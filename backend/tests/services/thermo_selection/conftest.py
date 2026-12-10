"""The selection tests build records without calculations behind them; store them as scientific so the wall keeps them."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _scientific_records(stamped_scientific):
    yield
