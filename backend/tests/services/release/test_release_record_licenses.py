"""A release states the licence of every record it ships, and carries the notice a licence cites once.

The release's own ``data_license`` is the default. A record derived from ORCA output ships under CC-BY-NC-4.0 with
the ORCA notice, in a release that otherwise publishes under CC-BY-4.0, and a depositor's CC-BY-4.0 attestation covers
both. The frozen manifest counts records per licence and holds each notice text once. A release frozen before the
change still verifies.
"""

from __future__ import annotations

import json

import pytest

from app.db.models.app_user import AppUser
from app.db.models.common import AppUserRole, SubmissionRecordType
from app.services.data_license import NC_LICENSE_ID, ORCA_NOTICE_ID, ORCA_NOTICE_TEXT
from app.services.release.curation import ReleaseCurationError, add_selection, publish_release
from app.services.release.manifest import freeze_manifest, verify_release
from tests.services.release._attest import attest_thermo
from tests.services.scientific_read._factories import (
    attach_thermo_source_calculation,
    make_calculation,
    make_software_release,
    make_species,
    make_species_entry,
)


@pytest.fixture
def depositor(db_session) -> AppUser:
    user = AppUser(username="licence-depositor", role=AppUserRole.user)
    db_session.add(user)
    db_session.flush()
    return user


def _thermo(db_session, entry, curator, *, program: str | None, h298: float = -201.4):
    """An approved thermo whose one source calculation ran in ``program`` (none when ``None``)."""
    from tests.services.scientific_read._factories import make_thermo_scalar

    row = make_thermo_scalar(db_session, species_entry=entry, h298_kj_mol=h298, s298_j_mol_k=260.2)
    if program is not None:
        calc = make_calculation(
            db_session,
            species_entry_id=entry.id,
            software_release_id=make_software_release(db_session, name=program, version="1.0").id,
        )
        attach_thermo_source_calculation(db_session, thermo=row, calculation=calc)
    return _approve(db_session, row, curator)


def _approve(db_session, row, curator):
    from app.db.models.common import RecordReviewStatus
    from app.services.record_review import set_record_review_status
    from tests.services.scientific_read._backing import back_before_approval

    back_before_approval(db_session, SubmissionRecordType.thermo, row.id, RecordReviewStatus.approved)
    set_record_review_status(
        db_session,
        record_type=SubmissionRecordType.thermo,
        record_id=row.id,
        status=RecordReviewStatus.approved,
        actor=curator,
        note="approved for the licence tests",
    )
    return row


@pytest.fixture
def second_entry(db_session):
    return make_species_entry(db_session, make_species(db_session, smiles="CC"))


def _select(db_session, release, curator, thermo, entry):
    return add_selection(
        db_session,
        release=release,
        record_type=SubmissionRecordType.thermo,
        record_id=thermo.id,
        subject_type=SubmissionRecordType.species_entry,
        subject_id=entry.id,
        rationale="Composite single point; frequencies all real.",
        selected_by=curator.id,
    )


def _lines(manifest, path):
    (artifact,) = [a for a in manifest.artifacts if a.path == path]
    return [json.loads(line) for line in artifact.content.decode().splitlines() if line]


@pytest.fixture
def mixed(db_session, draft_release, curator, depositor, species_entry, second_entry):
    """A BY release with an ORCA-derived thermo and a plain one selected, both attested CC-BY-4.0."""
    orca = _thermo(db_session, species_entry, curator, program="ORCA")
    plain = _thermo(db_session, second_entry, curator, program="Gaussian", h298=-150.0)
    attest_thermo(db_session, depositor=depositor, rows=[orca, plain], license_id="CC-BY-4.0")
    _select(db_session, draft_release, curator, orca, species_entry)
    _select(db_session, draft_release, curator, plain, second_entry)
    publish_release(db_session, draft_release)
    manifest = freeze_manifest(db_session, draft_release, created_by=curator.id)
    return orca, plain, manifest


def test_orca_record_attested_by_ships_in_a_by_release(db_session, mixed, draft_release):
    orca, plain, manifest = mixed
    assert draft_release.data_license == "CC-BY-4.0"
    assert {line["record_ref"] for line in _lines(manifest, "selected_records.ndjson")} == {
        orca.public_ref,
        plain.public_ref,
    }
    assert verify_release(db_session, draft_release).ok


def test_mixed_release_lines_state_their_license(mixed):
    orca, plain, manifest = mixed
    for path in ("selected_records.ndjson", "candidate_records.ndjson"):
        by_ref = {line["record_ref"]: line for line in _lines(manifest, path)}
        assert by_ref[orca.public_ref]["license"] == {
            "license_id": NC_LICENSE_ID,
            "notice_id": ORCA_NOTICE_ID,
            "derived_from_programs": ["ORCA"],
        }
        assert by_ref[plain.public_ref]["license"] == {
            "license_id": "CC-BY-4.0",
            "notice_id": None,
            "derived_from_programs": [],
        }
        # The attested licence stays where it was: it is the depositor's statement, not the record's licence.
        assert by_ref[orca.public_ref]["rights"]["license"] == "CC-BY-4.0"


def test_mixed_release_manifest_carries_notice_once(mixed):
    *_, manifest = mixed
    rights = manifest.document_json["rights"]
    assert rights["notices"] == {ORCA_NOTICE_ID: ORCA_NOTICE_TEXT}
    assert json.dumps(manifest.document_json).count("Studiengesellschaft") == 1
    for artifact in manifest.artifacts:
        assert b"Studiengesellschaft" not in artifact.content, artifact.path


def test_release_summary_counts_records_per_license(mixed):
    *_, manifest = mixed
    assert manifest.document_json["rights"]["license_counts"] == {
        "selected_records": {"CC-BY-4.0": 1, NC_LICENSE_ID: 1},
        "candidate_records": {"CC-BY-4.0": 1, NC_LICENSE_ID: 1},
    }
    assert manifest.rights_summary_json == manifest.document_json["rights"]
    assert manifest.document_json["rights"]["data_license"] == "CC-BY-4.0"


def test_a_release_without_orca_records_holds_no_notice(
    db_session, draft_release, curator, depositor, species_entry
):
    plain = _thermo(db_session, species_entry, curator, program="Gaussian")
    attest_thermo(db_session, depositor=depositor, rows=[plain])
    _select(db_session, draft_release, curator, plain, species_entry)
    publish_release(db_session, draft_release)
    manifest = freeze_manifest(db_session, draft_release, created_by=curator.id)
    rights = manifest.document_json["rights"]
    assert rights["notices"] == {}
    assert rights["license_counts"] == {
        "selected_records": {"CC-BY-4.0": 1},
        "candidate_records": {"CC-BY-4.0": 1},
    }


def test_orca_record_attested_cc0_is_refused_naming_by_nc(
    db_session, draft_release, curator, depositor, species_entry
):
    orca = _thermo(db_session, species_entry, curator, program="ORCA")
    attest_thermo(db_session, depositor=depositor, rows=[orca], license_id="CC0-1.0")
    with pytest.raises(ReleaseCurationError, match="^rights_basis_incompatible:") as info:
        _select(db_session, draft_release, curator, orca, species_entry)
    message = str(info.value)
    assert "'CC0-1.0'" in message and NC_LICENSE_ID in message and "ORCA" in message


def test_orca_record_attested_by_nc_ships_and_a_plain_one_does_not(
    db_session, draft_release, curator, depositor, species_entry, second_entry
):
    """A CC-BY-NC-4.0 attestation covers CC-BY-NC-4.0 only: not the plain record of a CC-BY-4.0 release."""
    orca = _thermo(db_session, species_entry, curator, program="ORCA")
    plain = _thermo(db_session, second_entry, curator, program="Gaussian", h298=-150.0)
    attest_thermo(db_session, depositor=depositor, rows=[orca, plain], license_id=NC_LICENSE_ID)
    _select(db_session, draft_release, curator, orca, species_entry)
    with pytest.raises(ReleaseCurationError, match="^rights_basis_incompatible:") as info:
        _select(db_session, draft_release, curator, plain, second_entry)
    assert "'CC-BY-4.0'" in str(info.value)


def test_candidate_orca_record_is_checked_with_its_effective_license(
    db_session, draft_release, curator, depositor, species_entry
):
    chosen = _thermo(db_session, species_entry, curator, program="Gaussian")
    attest_thermo(db_session, depositor=depositor, rows=[chosen])
    _select(db_session, draft_release, curator, chosen, species_entry)
    latecomer = _thermo(db_session, species_entry, curator, program="ORCA", h298=-199.0)
    attest_thermo(db_session, depositor=depositor, rows=[latecomer], license_id="CC0-1.0")
    with pytest.raises(ReleaseCurationError, match="^candidate_rights_basis_incompatible:") as info:
        publish_release(db_session, draft_release)
    assert NC_LICENSE_ID in str(info.value)


def test_a_release_frozen_in_the_earlier_format_still_verifies(
    db_session, draft_release, curator, depositor, species_entry, monkeypatch
):
    """Format 2 of the release manifest has no ``license_counts`` or ``notices``; a release frozen in it is read as it was."""
    from tckdb_schemas.fragments.version import VersionRef

    from app.services.release import manifest as manifest_module

    plain = _thermo(db_session, species_entry, curator, program="Gaussian")
    attest_thermo(db_session, depositor=depositor, rows=[plain])
    _select(db_session, draft_release, curator, plain, species_entry)
    publish_release(db_session, draft_release)

    real = manifest_module.rights_summary

    def earlier_shape(*args, **kwargs):
        block = real(*args, **kwargs)
        return {k: v for k, v in block.items() if k not in {"license_counts", "notices"}}

    monkeypatch.setattr(manifest_module, "rights_summary", earlier_shape)
    monkeypatch.setattr(manifest_module.versions, "MANIFEST_FORMAT", VersionRef(name="tckdb.dataset_release", version=2))
    manifest = freeze_manifest(db_session, draft_release, created_by=curator.id)
    monkeypatch.undo()

    assert manifest.manifest_format_version == 2
    assert set(manifest.document_json["rights"]) == {"data_license", "attestation_count", "basis_kinds"}
    report = verify_release(db_session, draft_release)
    assert report.problems == []
    assert report.ok
