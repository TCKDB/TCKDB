"""What a release record says about a reaction's family and a network's surface.

A reaction entry's family is either one of TCKDB's seeded families or text the depositor typed. A released record
carries the seeded name under ``reaction_family`` and the depositor's own text apart, under ``depositor_supplied``,
as the scientific reads do. A network's record carries its ``surface_key``. Both belong to the dataset-release
format version 2; a release frozen under version 1 is refused by name, never read as version 2.
"""

from __future__ import annotations

import hashlib
import io
import json

import pytest
from sqlalchemy import select, text

from app.db.models.common import NetworkStateKind, RecordReviewStatus, SubmissionRecordType
from app.db.models.reaction import ReactionFamily
from app.services.archive import ArchiveCompatibilityError, restore_archive, write_archive
from app.services.document_formats import DATASET_RELEASE, FORMATS
from app.services.record_review import set_record_review_status
from app.services.release.artifacts import render_artifacts
from app.services.release.curation import add_selection, publish_release
from app.services.release.manifest import (
    ReleaseManifestStateConflict,
    freeze_manifest,
    live_divergence,
    load_manifest,
    render_manifest_document,
    snapshot_from_manifest,
    verify_release,
)
from app.services.release.records import subject_identities
from app.services.submission import link_records
from app.versioning import UnknownVersion
from tests.services.archive.test_archive import _empty_archive_tables
from tests.services.release._format_one import refreeze_as_format_one
from tests.services.release._ts_statmech import approve_and_license, make_ts_statmech
from tests.services.scientific_read._backing import back_before_approval, store_backing_logs
from tests.services.scientific_read._factories import (
    attach_network_state_participant,
    make_chem_reaction,
    make_network,
    make_network_solve,
    make_network_state,
    make_reaction_entry,
    make_species,
    make_species_entry,
    make_transition_state,
    make_transition_state_entry,
)

RE = SubmissionRecordType.reaction_entry
TSE = SubmissionRecordType.transition_state_entry
SM = SubmissionRecordType.statmech
NET = SubmissionRecordType.network
FREE_TEXT = "my own H-shift family"
NOTE = "named in the group's 2019 notebook"
SURFACE = "H4N2.q0"


@pytest.fixture
def seeded_family(db_session) -> str:
    return db_session.scalars(select(ReactionFamily.name).order_by(ReactionFamily.id)).first()


def _reaction_entry(session, smiles: tuple[str, str], **family):
    reactant = make_species_entry(session, species=make_species(session, smiles=smiles[0]))
    product = make_species_entry(session, species=make_species(session, smiles=smiles[1]))
    reaction = make_chem_reaction(session, reactants=[reactant.species], products=[product.species])
    entry = make_reaction_entry(session, reaction=reaction, reactant_entries=[reactant], product_entries=[product])
    for column, value in family.items():
        setattr(entry, column, value)
    session.flush()
    return entry


def _ts_entry(session, entry):
    return make_transition_state_entry(session, transition_state=make_transition_state(session, reaction_entry=entry, label="TS0"))


def _family_of(session, entry) -> dict:
    identity = subject_identities(session, subject_type=RE, subject_ids=[entry.id])[entry.id]
    return {key: identity[key] for key in ("reaction_family", "depositor_supplied")}


def test_a_seeded_family_is_named_and_there_is_no_depositor_text(db_session, seeded_family) -> None:
    family = db_session.scalars(select(ReactionFamily).where(ReactionFamily.name == seeded_family)).one()
    entry = _reaction_entry(db_session, ("CC", "C=C"), reaction_family_id=family.id)
    assert _family_of(db_session, entry) == {"reaction_family": seeded_family, "depositor_supplied": None}


def test_free_text_is_the_depositors_and_names_no_family(db_session) -> None:
    entry = _reaction_entry(
        db_session, ("CCC", "C=CC"), reaction_family_raw=FREE_TEXT, reaction_family_source_note=NOTE
    )
    assert _family_of(db_session, entry) == {
        "reaction_family": None,
        "depositor_supplied": {"reaction_family": FREE_TEXT, "reaction_family_source_note": NOTE},
    }


def test_an_entry_with_no_family_states_neither(db_session) -> None:
    entry = _reaction_entry(db_session, ("CCCC", "C=CCC"))
    assert _family_of(db_session, entry) == {"reaction_family": None, "depositor_supplied": None}


def test_depositor_text_that_repeats_the_seeded_name_is_not_stated_twice(db_session, seeded_family) -> None:
    family = db_session.scalars(select(ReactionFamily).where(ReactionFamily.name == seeded_family)).one()
    entry = _reaction_entry(
        db_session,
        ("CCCCC", "C=CCCC"),
        reaction_family_id=family.id,
        reaction_family_raw=seeded_family,
        reaction_family_source_note=NOTE,
    )
    assert _family_of(db_session, entry) == {"reaction_family": seeded_family, "depositor_supplied": None}


@pytest.mark.parametrize("variant", [str.swapcase, str.upper, lambda name: name + " ", lambda name: " " + name])
def test_depositor_text_is_dropped_only_when_it_is_the_seeded_name_exactly(db_session, seeded_family, variant) -> None:
    family = db_session.scalars(select(ReactionFamily).where(ReactionFamily.name == seeded_family)).one()
    raw = variant(seeded_family)
    assert raw != seeded_family
    entry = _reaction_entry(
        db_session,
        ("CCCCCC", "C=CCCCC"),
        reaction_family_id=family.id,
        reaction_family_raw=raw,
        reaction_family_source_note=NOTE,
    )
    assert _family_of(db_session, entry) == {
        "reaction_family": seeded_family,
        "depositor_supplied": {"reaction_family": raw, "reaction_family_source_note": NOTE},
    }


def test_a_networks_identity_carries_its_surface_key(db_session) -> None:
    with_key = make_network(db_session, surface_key=SURFACE)
    without = make_network(db_session, name="no states")
    found = subject_identities(db_session, subject_type=NET, subject_ids=[with_key.id, without.id])
    assert found[with_key.id]["surface_key"] == SURFACE
    assert found[without.id]["surface_key"] is None


# ---------------------------------------------------------------------------
# A published release
# ---------------------------------------------------------------------------


@pytest.fixture
def released(db_session, draft_release, curator, attested_submission, seeded_family):
    """A release selecting a statmech of a TS whose reaction names a seeded family, one whose family is free text,
    and a network solve of a network with a surface key."""
    family = db_session.scalars(select(ReactionFamily).where(ReactionFamily.name == seeded_family)).one()
    seeded_entry = _reaction_entry(db_session, ("CC", "C=C"), reaction_family_id=family.id)
    free_entry = _reaction_entry(db_session, ("CCC", "C=CC"), reaction_family_raw=FREE_TEXT, reaction_family_source_note=NOTE)
    subjects = []
    for entry in (seeded_entry, free_entry):
        ts_entry = _ts_entry(db_session, entry)
        row = make_ts_statmech(db_session, ts_entry)
        approve_and_license(db_session, curator, attested_submission, [row])
        add_selection(
            db_session,
            release=draft_release,
            record_type=SM,
            record_id=row.id,
            subject_type=TSE,
            subject_id=ts_entry.id,
            rationale="RRHO treatment at the reported level.",
            selected_by=curator.id,
        )
        subjects.append(ts_entry)

    network = make_network(db_session, surface_key=SURFACE)
    state = make_network_state(
        db_session, network=network, kind=NetworkStateKind.well, composition_hash="d" * 64, label="well"
    )
    attach_network_state_participant(
        db_session, state=state, species_entry=make_species_entry(db_session, make_species(db_session, smiles="NN"))
    )
    solve = make_network_solve(db_session, network=network)
    back_before_approval(db_session, SubmissionRecordType.network_solve, solve.id, RecordReviewStatus.approved)
    set_record_review_status(
        db_session,
        record_type=SubmissionRecordType.network_solve,
        record_id=solve.id,
        status=RecordReviewStatus.approved,
        actor=curator,
    )
    link_records(
        db_session,
        submission=attested_submission,
        records=[(SubmissionRecordType.network_solve, solve.id, None)],
    )
    add_selection(
        db_session,
        release=draft_release,
        record_type=SubmissionRecordType.network_solve,
        record_id=solve.id,
        subject_type=NET,
        subject_id=network.id,
        rationale="The reported solve.",
        selected_by=curator.id,
    )
    store_backing_logs()
    publish_release(db_session, draft_release)
    manifest = freeze_manifest(db_session, draft_release, created_by=curator.id)
    return {"release": draft_release, "manifest": manifest, "subjects": subjects, "network": network}


def _unguarded(session, statement: str, params: dict) -> None:
    """Run a statement past the append-only triggers, inside the test transaction."""
    session.execute(text("SET LOCAL session_replication_role = replica"))
    session.execute(text(statement), params)
    session.execute(text("SET LOCAL session_replication_role = origin"))


def _selected(db_session, release) -> dict[str, dict]:
    artifact = next(a for a in render_artifacts(db_session, release) if a.path == "selected_records.ndjson")
    return {line["subject"].get("transition_state_entry_ref") or line["subject"].get("network_ref"): line
            for line in map(json.loads, artifact.content.decode().splitlines()) if line}


def test_released_records_state_the_family_the_depositor_text_and_the_surface_key(db_session, released, seeded_family) -> None:
    lines = _selected(db_session, released["release"])
    seeded_ts, free_ts = released["subjects"]
    seeded = lines[seeded_ts.public_ref]["subject"]["reaction"]
    free = lines[free_ts.public_ref]["subject"]["reaction"]
    assert (seeded["reaction_family"], seeded["depositor_supplied"]) == (seeded_family, None)
    assert (free["reaction_family"], free["depositor_supplied"]) == (
        None,
        {"reaction_family": FREE_TEXT, "reaction_family_source_note": NOTE},
    )
    assert lines[released["network"].public_ref]["subject"]["surface_key"] == SURFACE


def test_the_frozen_release_is_the_current_format_and_its_bytes_match_their_checksums(db_session, released) -> None:
    manifest = load_manifest(db_session, released["release"])
    assert (manifest.manifest_format_name, manifest.manifest_format_version) == (DATASET_RELEASE, 4)
    assert manifest.document_json["format"] == {"name": DATASET_RELEASE, "version": 4}
    assert FORMATS.current(DATASET_RELEASE).version == 4
    for row in manifest.artifacts:
        assert hashlib.sha256(row.content).hexdigest() == row.sha256
    report = verify_release(db_session, released["release"])
    assert report.ok, report.problems
    assert not live_divergence(db_session, released["release"]).diverged


def test_a_release_restored_from_an_archive_verifies_with_the_same_bytes(db_session, released) -> None:
    before = {row.path: (row.sha256, bytes(row.content)) for row in load_manifest(db_session, released["release"]).artifacts}
    frozen = io.BytesIO()
    write_archive(db_session, frozen)
    _empty_archive_tables(db_session)
    assert db_session.scalar(text("SELECT count(*) FROM release_artifact")) == 0
    restore_archive(db_session, io.BytesIO(frozen.getvalue()))
    db_session.expunge_all()

    from app.db.models.dataset_release import DatasetRelease

    release = db_session.scalars(select(DatasetRelease)).one()
    after = {row.path: (row.sha256, bytes(row.content)) for row in load_manifest(db_session, release).artifacts}
    assert after == before
    assert verify_release(db_session, release).ok


def test_a_release_frozen_under_format_one_is_refused_by_name_and_its_bytes_still_hash(db_session, released) -> None:
    release = released["release"]
    manifest = load_manifest(db_session, release)
    _unguarded(db_session, "UPDATE release_manifest SET manifest_format_version = 1 WHERE id = :id", {"id": manifest.id})
    db_session.expire_all()
    manifest = load_manifest(db_session, release)
    assert manifest.manifest_format_version == 1

    with pytest.raises(ReleaseManifestStateConflict, match="unknown_manifest_schema"):
        verify_release(db_session, release)
    with pytest.raises(ReleaseManifestStateConflict, match="unknown_manifest_schema"):
        render_manifest_document(snapshot_from_manifest(manifest))
    with pytest.raises(UnknownVersion):
        FORMATS.get(DATASET_RELEASE, 1)
    # What the stored bytes say is unchanged: each still hashes to the digest recorded at publication.
    for row in manifest.artifacts:
        assert hashlib.sha256(row.content).hexdigest() == row.sha256


def test_records_written_before_the_new_keys_read_as_diverged_from_the_live_corpus(db_session, released) -> None:
    """Dropping the two new keys from a stored artifact is what an earlier release holds."""
    release = released["release"]
    manifest = load_manifest(db_session, release)
    row = next(a for a in manifest.artifacts if a.path == "selected_records.ndjson")
    old_lines = []
    for line in row.content.decode().splitlines():
        record = json.loads(line)
        subject = record["subject"]
        subject.pop("surface_key", None)
        subject.get("reaction", {}).pop("depositor_supplied", None)
        old_lines.append(json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False))
    old = ("\n".join(old_lines) + "\n").encode()
    assert old != bytes(row.content)
    _unguarded(
        db_session,
        "UPDATE release_artifact SET content = :c, sha256 = :s, byte_count = :n WHERE id = :id",
        {"c": old, "s": hashlib.sha256(old).hexdigest(), "n": len(old), "id": row.id},
    )
    db_session.expire_all()

    report = live_divergence(db_session, release)
    assert report.diverged
    assert any(d.startswith("selected_records.ndjson: live content differs") for d in report.differences)


# ---------------------------------------------------------------------------
# An archive that holds a release this build cannot render
# ---------------------------------------------------------------------------


def _archive_of_a_format_one_release(db_session, released, tmp_path):
    refreeze_as_format_one(db_session, released["release"])
    path = tmp_path / "format-one.archive.tar"
    write_archive(db_session, path)
    _empty_archive_tables(db_session)
    return path


def test_restoring_an_archive_with_a_format_one_release_is_refused_before_anything_is_written(
    db_session, released, tmp_path, monkeypatch
) -> None:
    tag = released["release"].tag
    path = _archive_of_a_format_one_release(db_session, released, tmp_path)
    stored: list[str] = []
    monkeypatch.setattr("app.services.archive.core.store_artifact", lambda content, sha: stored.append(sha) or sha)

    with pytest.raises(ArchiveCompatibilityError) as refused:
        restore_archive(db_session, path)

    message = str(refused.value)
    assert repr(tag) in message and DATASET_RELEASE in message and "version 1" in message
    assert "unknown_manifest_schema" in message
    assert stored == [], "no blob is written for a refused restore"
    for table in ("release_manifest", "release_artifact", "species", "calculation_artifact"):
        assert db_session.scalar(text(f"SELECT count(*) FROM {table}")) == 0, table


def test_the_archive_command_reports_the_refusal_and_exits_non_zero(db_session, released, tmp_path, monkeypatch, capsys) -> None:
    from contextlib import contextmanager

    from scripts import tckdb_archive

    tag = released["release"].tag
    path = _archive_of_a_format_one_release(db_session, released, tmp_path)

    class _Factory:
        @contextmanager
        def begin(self):
            yield db_session

    monkeypatch.setattr(tckdb_archive, "SessionLocal", _Factory())

    assert tckdb_archive.main(["restore", str(path)]) == 1
    error = capsys.readouterr().err
    assert error.startswith("error: ") and repr(tag) in error and "version 1" in error
    assert db_session.scalar(text("SELECT count(*) FROM release_manifest")) == 0


def test_a_format_one_release_after_a_readable_one_is_still_refused_before_anything_is_written(
    db_session, released, policy, curator, tmp_path, monkeypatch
) -> None:
    from app.db.models.dataset_release import ReleaseSelection
    from app.services.release.curation import create_release

    first = released["release"]
    first_tag = first.tag
    second = create_release(
        db_session,
        tag="2026.08.0",
        title="A second release",
        curation_policy=policy,
        data_license=first.data_license,
        code_license=first.code_license,
        citation_text="TCKDB curated dataset release 2026.08.0.",
        contact=first.contact,
        changelog_entry="Second release.",
        created_by=curator.id,
    )
    chosen = db_session.scalars(
        select(ReleaseSelection).where(ReleaseSelection.dataset_release_id == first.id).order_by(ReleaseSelection.id)
    ).first()
    add_selection(
        db_session,
        release=second,
        record_type=chosen.record_type,
        record_id=chosen.record_id,
        subject_type=chosen.subject_type,
        subject_id=chosen.subject_id,
        rationale="Kept for the second release.",
        selected_by=curator.id,
    )
    publish_release(db_session, second)
    freeze_manifest(db_session, second, created_by=curator.id)
    refreeze_as_format_one(db_session, second)
    path = tmp_path / "two-releases.archive.tar"
    write_archive(db_session, path)
    _empty_archive_tables(db_session)
    stored: list[str] = []
    monkeypatch.setattr("app.services.archive.core.store_artifact", lambda content, sha: stored.append(sha) or sha)

    with pytest.raises(ArchiveCompatibilityError) as refused:
        restore_archive(db_session, path)

    assert repr("2026.08.0") in str(refused.value) and "version 1" in str(refused.value)
    assert repr(first_tag) not in str(refused.value)
    assert stored == []
    assert db_session.scalar(text("SELECT count(*) FROM release_manifest")) == 0
