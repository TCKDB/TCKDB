"""A release frozen before the manifest carried ``reference_tier`` still verifies, and a new one is frozen under format 5."""

from __future__ import annotations

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from app.services.record_review import set_record_review_status
from app.services.release.artifacts import release_record_universe, render_artifacts
from app.services.release.curation import add_selection, publish_release
from app.services.release.manifest import (
    freeze_manifest,
    live_divergence,
    render_manifest_document,
    snapshot_from_manifest,
    verify_release,
)
from app.services.release.records import candidate_ids_for_subjects
from tests.services.release._attest import deposit_and_attest
from tests.services.release._earlier_format import freeze_under_format_three
from tests.services.release._reference_tier_world import add_reference_records
from tests.services.release._ts_statmech import make_ts_entry
from tests.services.scientific_read._backing import back_before_approval, store_backing_logs
from tests.services.scientific_read._factories import make_kinetics

THERMO = SubmissionRecordType.thermo
SPECIES = SubmissionRecordType.species_entry


def _select(db_session, release, curator, *, record_type, record, subject_type, subject):
    return add_selection(
        db_session,
        release=release,
        record_type=record_type,
        record_id=record.id,
        subject_type=subject_type,
        subject_id=subject.id,
        rationale="Selected for the release.",
        selected_by=curator.id,
    )


def test_a_release_frozen_before_the_reference_tier_block_still_verifies(
    db_session, draft_release, curator, species_entry, thermo_candidates
):
    first, _second = thermo_candidates
    _select(db_session, draft_release, curator, record_type=THERMO, record=first, subject_type=SPECIES, subject=species_entry)
    publish_release(db_session, draft_release)

    manifest = freeze_under_format_three(db_session, draft_release, created_by=curator.id)

    assert manifest.manifest_format_version == 3
    assert manifest.reference_tier_json is None
    assert "reference_tier" not in manifest.document_json
    report = verify_release(db_session, draft_release)
    assert report.problems == []
    assert report.ok


def test_new_manifests_are_format_five_and_rebuild_from_columns(
    db_session, draft_release, curator, species_entry, thermo_candidates
):
    first, _second = thermo_candidates
    add_reference_records(db_session, species_entry, curator=curator)
    _select(db_session, draft_release, curator, record_type=THERMO, record=first, subject_type=SPECIES, subject=species_entry)
    publish_release(db_session, draft_release)
    manifest = freeze_manifest(db_session, draft_release, created_by=curator.id)

    assert manifest.manifest_format_version == 5
    assert manifest.document_json["format"] == {"name": "tckdb.dataset_release", "version": 5}
    assert manifest.document_json["reference_tier"]["not_shown"] == 2
    assert manifest.reference_tier_json == manifest.document_json["reference_tier"]
    assert render_manifest_document(snapshot_from_manifest(manifest)) == manifest.document_json


def _owned_candidates(db_session, universe):
    """Every record the release's subjects own, split by tier as the candidate rule splits them."""
    scientific: set = set()
    reference: set = set()
    for record_type in sorted({rt for rt, _ in universe.ledger_pairs}, key=lambda t: t.value):
        for subject_type in sorted({st for st, _ in universe.subject_pairs}, key=lambda t: t.value):
            grouped = candidate_ids_for_subjects(
                db_session,
                record_type=record_type,
                subject_type=subject_type,
                subject_ids=sorted(sid for st, sid in universe.subject_pairs if st is subject_type),
            )
            scientific |= {(record_type, rid) for ids in grouped.scientific.values() for rid in ids}
            reference |= {(record_type, rid) for ids in grouped.reference.values() for rid in ids}
    return scientific, reference


def _candidate_file_differs(db_session, release, manifest) -> bool:
    (stored,) = [a for a in manifest.artifacts if a.path == "candidate_records.ndjson"]
    (live,) = [a for a in render_artifacts(db_session, release) if a.path == "candidate_records.ndjson"]
    return live.sha256 != stored.sha256


def test_demo_shaped_release_still_verifies(db_session, draft_release, curator, species_entry, thermo_candidates):
    """Thermo, kinetics and one transition-state entry, all approved and backed by output logs: no reference-tier record.

    Frozen under the earlier candidate rule, the stored files are what a release published then holds. The new rule
    must render them again byte for byte, which holds only because nothing here is reference tier, so the test first
    states that.
    """
    first, _second = thermo_candidates
    ts_entry = make_ts_entry(db_session)
    reaction_entry = ts_entry.transition_state.reaction_entry
    kinetics = make_kinetics(db_session, reaction_entry=reaction_entry, backed=None)
    back_before_approval(db_session, SubmissionRecordType.kinetics, kinetics.id, RecordReviewStatus.approved)
    for record_type, record in ((SubmissionRecordType.kinetics, kinetics), (SubmissionRecordType.transition_state_entry, ts_entry)):
        set_record_review_status(
            db_session,
            record_type=record_type,
            record_id=record.id,
            status=RecordReviewStatus.approved,
            actor=curator,
            note="approved for release fixture",
        )
    deposit_and_attest(
        db_session,
        depositor=curator,
        records=[(SubmissionRecordType.kinetics, kinetics.id), (SubmissionRecordType.transition_state_entry, ts_entry.id)],
    )
    store_backing_logs()

    _select(db_session, draft_release, curator, record_type=THERMO, record=first, subject_type=SPECIES, subject=species_entry)
    _select(
        db_session,
        draft_release,
        curator,
        record_type=SubmissionRecordType.kinetics,
        record=kinetics,
        subject_type=SubmissionRecordType.reaction_entry,
        subject=reaction_entry,
    )
    _select(
        db_session,
        draft_release,
        curator,
        record_type=SubmissionRecordType.transition_state_entry,
        record=ts_entry,
        subject_type=SubmissionRecordType.transition_state,
        subject=ts_entry.transition_state,
    )
    publish_release(db_session, draft_release)

    universe = release_record_universe(db_session, draft_release)
    scientific, reference = _owned_candidates(db_session, universe)
    assert reference == set()
    assert universe.reference_pairs == set()
    assert scientific >= universe.selected_pairs
    assert universe.candidate_pairs == scientific | reference

    manifest = freeze_under_format_three(db_session, draft_release, created_by=curator.id)

    assert verify_release(db_session, draft_release).problems == []
    assert not _candidate_file_differs(db_session, draft_release, manifest)
    divergence = live_divergence(db_session, draft_release)
    assert not [line for line in divergence.differences if ".ndjson" in line], divergence.differences


def test_a_release_holding_a_reference_candidate_still_verifies_but_would_render_differently(
    db_session, draft_release, curator, species_entry, thermo_candidates
):
    """Where a subject owns a reference-tier record, the new candidate rule is not a no-op.

    A release frozen before the change stored that record as a candidate. Its bytes are re-hashed, not re-rendered, so
    it verifies; rendering it again now leaves the record out, and the live comparison says so.
    """
    first, _second = thermo_candidates
    world = add_reference_records(db_session, species_entry, curator=curator)
    _select(db_session, draft_release, curator, record_type=THERMO, record=first, subject_type=SPECIES, subject=species_entry)
    publish_release(db_session, draft_release)

    universe = release_record_universe(db_session, draft_release)
    scientific, reference = _owned_candidates(db_session, universe)
    assert reference >= {(THERMO, row.id) for row in world.reference_thermo}
    assert universe.reference_pairs == reference
    assert universe.candidate_pairs == scientific | universe.selected_pairs
    assert not universe.candidate_pairs & reference

    manifest = freeze_under_format_three(db_session, draft_release, created_by=curator.id)

    (stored,) = [a for a in manifest.artifacts if a.path == "candidate_records.ndjson"]
    stored_text = stored.content.decode()
    assert all(row.public_ref in stored_text for row in world.reference_thermo)
    report = verify_release(db_session, draft_release)
    assert report.problems == []
    assert report.ok
    assert _candidate_file_differs(db_session, draft_release, manifest)
    divergence = live_divergence(db_session, draft_release)
    assert any(line.startswith("candidate_records.ndjson: live content differs") for line in divergence.differences)
    (live,) = [a for a in render_artifacts(db_session, draft_release) if a.path == "candidate_records.ndjson"]
    assert not any(row.public_ref in live.content.decode() for row in world.reference_thermo)
