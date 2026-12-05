"""A release of thermo records alone has the same record bytes under dataset-release format 2 as under format 1.

The new keys of format 2 sit in the identity block of a reaction, transition-state or network subject, so only a release with one of
those subjects changes its record artifacts. For a thermo-only release the live record artifacts still hash to what
was published, whichever format tag its manifest carries.
"""

from __future__ import annotations

from app.services.release.manifest import live_divergence, load_manifest
from tests.services.deposit.test_build import _publish
from tests.services.release._format_one import refreeze_as_format_one


def test_a_thermo_only_release_keeps_its_record_bytes_under_format_two(
    db_session, draft_release, curator, thermo_candidates, species_entry
) -> None:
    _publish(db_session, draft_release, curator, thermo_candidates[0], species_entry)
    refreeze_as_format_one(db_session, draft_release)
    assert load_manifest(db_session, draft_release).manifest_format_version == 1

    report = live_divergence(db_session, draft_release)

    assert not report.diverged, report.differences
