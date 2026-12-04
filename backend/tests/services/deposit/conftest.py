"""The deposit tests publish a real release, so they reuse the release fixtures."""

from __future__ import annotations

import pytest

from tests.services.release.conftest import (  # re-exported fixtures
    attested_submission,
    curator,
    draft_release,
    policy,
    second_curator,
    species_entry,
    thermo_candidates,
)
from tests.services.scientific_read._backing import store_backing_logs


@pytest.fixture(autouse=True)
def _stored_candidate_logs(request):
    """A deposit build reads every output log of the release back from the artifact store."""
    if "thermo_candidates" in request.fixturenames:
        request.getfixturevalue("thermo_candidates")
        store_backing_logs()
