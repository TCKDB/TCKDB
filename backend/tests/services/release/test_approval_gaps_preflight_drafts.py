"""The preflight counts the standing selections of draft releases whose record has a named gap."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

from sqlalchemy import text

from app.db.models.common import SubmissionRecordType
from app.services.release.curation import add_selection, supersede_selection

T = SubmissionRecordType
_SCRIPT = Path(__file__).parents[3] / "scripts" / "ops" / "approval_gaps_preflight.py"


def _load():
    spec = importlib.util.spec_from_file_location("approval_gaps_preflight", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _select(session, release, curator, thermo, species_entry):
    return add_selection(
        session,
        release=release,
        record_type=T.thermo,
        record_id=thermo.id,
        subject_type=T.species_entry,
        subject_id=species_entry.id,
        rationale="Selected for the release.",
        selected_by=curator.id,
    )


def _clear_target(session, thermo) -> None:
    # An approval from before the gap check: the target is cleared under the accepted-science guard.
    session.execute(text("SET LOCAL session_replication_role = replica"))
    session.execute(text("UPDATE thermo SET thermodynamic_target_kind = NULL WHERE id = :i"), {"i": thermo.id})
    session.execute(text("SET LOCAL session_replication_role = origin"))
    session.expire_all()


def test_a_standing_draft_selection_with_a_gap_is_counted_and_named(
    db_session, draft_release, curator, species_entry, thermo_candidates
) -> None:
    gapped, clean = thermo_candidates
    _select(db_session, draft_release, curator, gapped, species_entry)
    assert _load().build_report(db_session)["draft_selections"] == []
    _clear_target(db_session, gapped)

    drafts = _load().build_report(db_session)["draft_selections"]

    assert drafts == [
        {
            "release_tag": draft_release.tag,
            "record_type": "thermo",
            "record_ref": gapped.public_ref,
            "evidence_gaps": ["thermo_target_not_stated"],
        }
    ]
    assert clean.public_ref not in {row["record_ref"] for row in drafts}


def test_a_superseded_draft_selection_is_not_counted(
    db_session, draft_release, curator, species_entry, thermo_candidates
) -> None:
    gapped, clean = thermo_candidates
    original = _select(db_session, draft_release, curator, gapped, species_entry)
    supersede_selection(
        db_session, superseded=original, record_id=clean.id, rationale="A better value.", selected_by=curator.id
    )
    _clear_target(db_session, gapped)

    assert _load().build_report(db_session)["draft_selections"] == []
