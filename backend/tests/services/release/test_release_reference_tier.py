"""A release never holds a reference-tier record.

A record whose stored evidence basis is not a scientific one cannot be pinned, is not a candidate, and is counted under
the manifest's ``reference_tier``. Every test builds reference records beside scientific ones and asserts their stored
basis first, so none of them passes on a world with nothing to leave out.
"""

from __future__ import annotations

import json

import pytest

from app.db.models.common import RecordReviewStatus, SubmissionRecordType
from app.services.record_review import set_record_review_status
from app.services.release.curation import (
    ReleaseCurationError,
    add_selection,
    publish_release,
    supersede_selection,
)
from app.services.release.manifest import freeze_manifest, load_manifest, verify_release
from tests.services.release._reference_tier_world import (
    ReferenceWorld,
    add_reference_records,
    assert_reference,
    assert_scientific,
    reference_records_of_every_pinnable_type,
    turn_reference,
)
from tests.services.scientific_read._backing import back_before_approval
from tests.services.scientific_read._factories import make_thermo_scalar

THERMO = SubmissionRecordType.thermo
SPECIES = SubmissionRecordType.species_entry
KINDS = ["thermo", "transport", "statmech_species", "statmech_ts", "kinetics", "network_solve"]


def _select(db_session, release, curator, record, entry, *, record_type=THERMO, subject_type=SPECIES):
    return add_selection(
        db_session,
        release=release,
        record_type=record_type,
        record_id=record.id,
        subject_type=subject_type,
        subject_id=entry.id,
        rationale="Composite single point; frequencies all real.",
        selected_by=curator.id,
    )


def _lines(manifest, path):
    (artifact,) = [a for a in manifest.artifacts if a.path == path]
    return [json.loads(line) for line in artifact.content.decode().splitlines() if line]


@pytest.fixture
def world(db_session, species_entry, curator, thermo_candidates) -> ReferenceWorld:
    first, second = thermo_candidates
    assert_scientific(db_session, THERMO, first.id)
    assert_scientific(db_session, THERMO, second.id)
    return add_reference_records(db_session, species_entry, curator=curator)


def _publish_and_freeze(db_session, release, curator):
    publish_release(db_session, release)
    return freeze_manifest(db_session, release, created_by=curator.id)


# ---------------------------------------------------------------------------
# Pinning
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_pinning_a_reference_tier_record_is_refused(db_session, draft_release, curator, kind):
    record = reference_records_of_every_pinnable_type(db_session)[kind]
    assert_reference(db_session, record.record_type, record.row.id)

    with pytest.raises(ReleaseCurationError, match="^release_selection_reference_tier:") as info:
        add_selection(
            db_session,
            release=draft_release,
            record_type=record.record_type,
            record_id=record.row.id,
            subject_type=record.subject_type,
            subject_id=record.subject_id,
            rationale="Chosen anyway.",
            selected_by=curator.id,
        )
    assert record.row.public_ref in str(info.value)


def test_superseding_with_a_reference_tier_record_is_refused(
    db_session, draft_release, curator, species_entry, thermo_candidates, world
):
    first, _second = thermo_candidates
    standing = _select(db_session, draft_release, curator, first, species_entry)

    with pytest.raises(ReleaseCurationError, match="^release_selection_reference_tier:"):
        supersede_selection(
            db_session,
            superseded=standing,
            record_id=world.reference_thermo[0].id,
            rationale="A weaker record.",
            selected_by=curator.id,
        )


def test_a_pinned_record_whose_basis_becomes_reference_blocks_publish(
    db_session, draft_release, curator, species_entry, thermo_candidates, world
):
    first, _second = thermo_candidates
    selection = _select(db_session, draft_release, curator, first, species_entry)
    turn_reference(db_session, THERMO, first.id)

    with pytest.raises(ReleaseCurationError, match="^release_selection_reference_tier:") as info:
        publish_release(db_session, draft_release)
    assert selection.public_ref in str(info.value) and first.public_ref in str(info.value)
    assert draft_release.status.value == "draft"


# ---------------------------------------------------------------------------
# Candidates and the count
# ---------------------------------------------------------------------------


def test_candidate_file_leaves_out_reference_records(
    db_session, draft_release, curator, species_entry, thermo_candidates, world
):
    first, second = thermo_candidates
    _select(db_session, draft_release, curator, first, species_entry)
    manifest = _publish_and_freeze(db_session, draft_release, curator)

    scientific = {first.public_ref, second.public_ref}
    shipped = {row["record_ref"] for row in _lines(manifest, "candidate_records.ndjson")}
    history = {row["record_ref"] for row in _lines(manifest, "review_history.ndjson")}
    assert shipped == scientific
    assert history == scientific
    assert manifest.candidate_record_count == 2
    entry = next(a for a in manifest.artifacts if a.path == "candidate_records.ndjson")
    assert entry.record_count == 2
    everything = b"".join(a.content for a in manifest.artifacts).decode()
    for ref in world.reference_thermo_refs | {world.reference_thermo_elsewhere.public_ref}:
        assert ref not in everything


def test_candidate_file_keeps_rejected_and_deprecated_scientific_records(
    db_session, draft_release, curator, species_entry, thermo_candidates, world
):
    first, second = thermo_candidates
    _select(db_session, draft_release, curator, first, species_entry)
    set_record_review_status(
        db_session, record_type=THERMO, record_id=second.id, status=RecordReviewStatus.deprecated, actor=curator
    )
    manifest = _publish_and_freeze(db_session, draft_release, curator)
    shipped = {row["record_ref"] for row in _lines(manifest, "candidate_records.ndjson")}
    assert {first.public_ref, second.public_ref} <= shipped


def test_manifest_counts_reference_records_exactly(
    db_session, draft_release, curator, species_entry, thermo_candidates, world
):
    first, _second = thermo_candidates
    _select(db_session, draft_release, curator, first, species_entry)
    manifest = _publish_and_freeze(db_session, draft_release, curator)

    # Two reference thermo on the released subject. The reference transport (another record type) and the reference
    # thermo on a subject the release does not name are not the release's.
    assert manifest.document_json["reference_tier"] == {
        "not_shown": 2,
        "counted": "records",
        "include_reference": "not_applicable",
    }


def test_count_is_zero_when_released_subjects_hold_none(
    db_session, draft_release, curator, species_entry, thermo_candidates
):
    first, _second = thermo_candidates
    # Reference records exist, but none of the type and subject the release names: a transport on the released entry and
    # a thermo on another entry.
    from tests.services.scientific_read._factories import make_species, make_species_entry, make_transport

    transport = make_transport(db_session, species_entry=species_entry, backed=False)
    other = make_species_entry(db_session, species=make_species(db_session, smiles="CCC"))
    elsewhere = make_thermo_scalar(db_session, species_entry=other, backed=False)
    assert_reference(db_session, SubmissionRecordType.transport, transport.id)
    assert_reference(db_session, THERMO, elsewhere.id)

    _select(db_session, draft_release, curator, first, species_entry)
    manifest = _publish_and_freeze(db_session, draft_release, curator)
    assert manifest.document_json["reference_tier"] == {
        "not_shown": 0,
        "counted": "records",
        "include_reference": "not_applicable",
    }


def test_stored_block_rebuilds_the_document(
    db_session, draft_release, curator, species_entry, thermo_candidates, world
):
    first, _second = thermo_candidates
    _select(db_session, draft_release, curator, first, species_entry)
    manifest = _publish_and_freeze(db_session, draft_release, curator)
    assert manifest.reference_tier_json == manifest.document_json["reference_tier"]
    assert verify_release(db_session, draft_release).problems == []
    assert load_manifest(db_session, draft_release) is manifest


# ---------------------------------------------------------------------------
# Rights
# ---------------------------------------------------------------------------


def test_an_unattested_reference_candidate_no_longer_blocks_publish(
    db_session, draft_release, curator, species_entry, thermo_candidates, world
):
    """The reference thermo of the world carry no attestation; they are not shipped, so they need none."""
    first, _second = thermo_candidates
    _select(db_session, draft_release, curator, first, species_entry)
    publish_release(db_session, draft_release)


def test_an_unattested_scientific_candidate_still_blocks_publish(
    db_session, draft_release, curator, species_entry, thermo_candidates, world
):
    first, _second = thermo_candidates
    stray = make_thermo_scalar(db_session, species_entry=species_entry, backed=None)
    back_before_approval(db_session, THERMO, stray.id, RecordReviewStatus.approved)
    set_record_review_status(
        db_session, record_type=THERMO, record_id=stray.id, status=RecordReviewStatus.approved, actor=curator
    )
    assert_scientific(db_session, THERMO, stray.id)
    _select(db_session, draft_release, curator, first, species_entry)
    with pytest.raises(ReleaseCurationError, match="^candidate_rights_basis_missing:"):
        publish_release(db_session, draft_release)


# ---------------------------------------------------------------------------
# The ledger
# ---------------------------------------------------------------------------


def test_superseded_selection_that_turned_reference_is_counted_not_shipped(
    db_session, draft_release, curator, species_entry, thermo_candidates, world
):
    first, second = thermo_candidates
    earlier = _select(db_session, draft_release, curator, first, species_entry)
    supersede_selection(
        db_session, superseded=earlier, record_id=second.id, rationale="The better level.", selected_by=curator.id
    )
    turn_reference(db_session, THERMO, first.id)
    manifest = _publish_and_freeze(db_session, draft_release, curator)

    ledger = {row["record_ref"] for row in _lines(manifest, "selection_ledger.ndjson")}
    assert first.public_ref in ledger
    for path in ("candidate_records.ndjson", "review_history.ndjson"):
        assert first.public_ref not in {row["record_ref"] for row in _lines(manifest, path)}
    assert {row["record_ref"] for row in _lines(manifest, "candidate_records.ndjson")} == {second.public_ref}
    # The two reference thermo of the world and the one that turned.
    assert manifest.document_json["reference_tier"]["not_shown"] == 3
